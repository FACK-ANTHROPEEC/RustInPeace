"""rustc-flavoured diagnostics for rustinpeace.

We don't have rustc's colours or its 30k-line error index, but we do have the
vibes: error codes, `-->` file:line:col, underlines, notes and help lines.
"""
from dataclasses import dataclass
import unicodedata
from typing import Optional

from .ast_nodes import Span


def name_hint(name, candidates):
    """Suggest a unique near spelling without exposing internal symbols."""
    if not 3 <= len(name) <= 96:
        return None
    # Keep the work linear per candidate even for large generated modules.
    def close(other):
        if name.casefold() == other.casefold():
            return True
        a, b = (name, other) if len(name) <= len(other) else (other, name)
        i = 0
        while i < len(a) and a[i] == b[i]:
            i += 1
        if len(a) != len(b):
            return a[i:] == b[i + 1:]
        return (a[i + 1:] == b[i + 1:] or
                (a[i:i + 2] == b[i:i + 2][::-1] and a[i + 2:] == b[i + 2:]))

    match = None
    for other in candidates:
        if (abs(len(name) - len(other)) > 1 or other == name
                or not other.isidentifier() or other.startswith(("_rp_", "_rpmod_"))):
            continue
        if close(other):
            if match and other != match:
                return None
            match = other
    return f"did you mean `{match}`?" if match else None


@dataclass
class Label:
    span: Span
    message: str = ""
    primary: bool = True


def _span_to_dict(span: Optional[Span], default_file: str = "") -> Optional[dict]:
    if span is None:
        return None
    return {
        "file": getattr(span, "file", "") or default_file,
        "line": int(span.line),
        "col": int(span.col),
        "end_line": int(span.end_line),
        "end_col": int(span.end_col),
    }


def _as_str_list(value) -> list[str]:
    if not value:
        return []
    if isinstance(value, str):
        return [value]
    return [str(v) for v in value]


class CompileError(Exception):
    """A compile-time error, formatted like rustc (but slower)."""

    def __init__(self, title, span=None, code=None, labels=None, note=None,
                 help=None):
        self.title = title
        self.code = code
        self.span = span
        self.labels = labels or ([] if span is None else [Label(span, "", True)])
        self.note = note
        self.help = help
        super().__init__(title)

    @property
    def primary_span(self):
        """Use the same location for JSON, source selection and sort order."""
        if self.span is not None:
            return self.span
        spans = [lab for lab in self.labels if lab.span is not None]
        return next((lab.span for lab in spans if lab.primary), spans[0].span if spans else None)

    @property
    def level(self) -> str:
        return "warning" if getattr(self, "is_warning", False) else "error"

    def to_dict(self, source: str = "", filename: str = "", sources=None) -> dict:
        """Return a JSON-serializable representation of this diagnostic."""
        sources = sources or getattr(self, "sources", None)
        _, fname = _source_for(self, source, filename, sources)
        return {
            "code": self.code,
            "level": self.level,
            "message": self.title,
            "span": _span_to_dict(self.primary_span, fname),
            "labels": [
                {
                    "span": _span_to_dict(lab.span, fname),
                    "message": lab.message,
                    "primary": bool(lab.primary),
                }
                for lab in (self.labels or [])
            ],
            "notes": _as_str_list(self.note),
            "helps": _as_str_list(self.help),
            "rendered": render(self, source, filename, sources),
        }


class Warning(CompileError):
    """A non-fatal diagnostic: rendered with `warning:` and a lint name as title."""
    is_warning = True


class CompileErrors(CompileError):
    """Several compile errors collected in one run (the checker keeps going)."""

    def __init__(self, errors):
        self.errors = list(errors)
        first = self.errors[0]
        super().__init__(first.title, span=first.span, code=first.code,
                         labels=first.labels, note=first.note, help=first.help)

    def to_dict(self, source: str = "", filename: str = "", sources=None) -> dict:
        data = super().to_dict(source, filename, sources)
        data["rendered"] = render_all(self, source, filename, sources)
        data["children"] = [
            e.to_dict(source, filename, sources) for e in self.errors
        ]
        return data


def render_all(err, source: str, filename: str, sources=None) -> str:
    """Render one error, or all collected errors plus rustc's abort summary."""
    sources = sources or getattr(err, "sources", None)
    errors = getattr(err, "errors", None)
    if not errors:
        return render(err, source, filename, sources)
    parts = [render(e, source, filename, sources) for e in errors]
    n = len(errors)
    parts.append(f"error: aborting due to {n} previous error{'s' if n != 1 else ''}")
    return "\n\n".join(parts)


def diagnostics_to_list(err, source: str = "", filename: str = "", sources=None) -> list[dict]:
    """Return a flat list of `to_dict()` dicts for one or more diagnostics."""
    sources = sources or getattr(err, "sources", None)
    errors = getattr(err, "errors", None)
    if not errors:
        return [err.to_dict(source, filename, sources)]
    return [e.to_dict(source, filename, sources) for e in errors]


def _source_for(err, source: str, filename: str, sources):
    if not sources:
        return source, filename
    sp = err.primary_span
    if sp is not None and getattr(sp, "file", "") and sp.file in sources:
        return sources[sp.file], sp.file
    return source, filename


def _label_source_for(lab: Label, default_source: str, default_filename: str, sources):
    lab_file = getattr(lab.span, "file", "")
    if sources and lab_file and lab_file in sources:
        return sources[lab_file], lab_file
    return default_source, default_filename


def _char_width(ch: str) -> int:
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def _display_width(text: str) -> int:
    return sum(_char_width(ch) for ch in text)


def _expand_tabs(text: str, tab_width: int = 4) -> tuple[str, list[int]]:
    """Expand tabs to spaces and map 0-based raw char index -> display column."""
    out = []
    col_map = []
    disp_col = 0
    for ch in text:
        col_map.append(disp_col)
        if ch == "\t":
            pad = tab_width - (disp_col % tab_width)
            out.append(" " * pad)
            disp_col += pad
        else:
            out.append(ch)
            disp_col += _char_width(ch)
    col_map.append(disp_col)
    return "".join(out), col_map


def _raw_col_to_disp(col_map: list[int], col_1based: int) -> int:
    """Convert a 1-based character column to a 0-based display column."""
    idx = max(0, int(col_1based) - 1)
    if idx < len(col_map):
        return col_map[idx]
    return col_map[-1] + (idx - (len(col_map) - 1))


def _gutter(width: int) -> str:
    return f"{' ' * width} |"


def _append_note_help(out: list[str], prefix: str, kind: str, items: list[str]):
    for text in items:
        sublines = text.splitlines() or [""]
        out.append(f"{prefix} = {kind}: {sublines[0]}")
        pad = " " * (len(kind) + 5)
        for extra in sublines[1:]:
            out.append(f"{prefix}{pad}{extra}")


def _render_single_line_label(
    out: list[str],
    width: int,
    ln: int,
    raw_src: str,
    lab: Label,
):
    disp_src, col_map = _expand_tabs(raw_src)
    out.append(f"{str(ln).rjust(width)} | {disp_src}")
    start_col = _raw_col_to_disp(col_map, lab.span.col)
    if lab.span.end_line == ln and lab.span.end_col > lab.span.col:
        end_col = _raw_col_to_disp(col_map, lab.span.end_col)
        length = max(1, end_col - start_col)
    else:
        length = 1
    max_len = max(1, _display_width(disp_src) - start_col)
    if lab.span.end_line == ln and lab.span.end_col > lab.span.col:
        length = max(1, min(length, max_len))
    mark = "^" if lab.primary else "-"
    underline = " " * start_col + mark * length
    msg = (" " + lab.message) if lab.message else ""
    out.append(f"{' ' * width} | {underline}{msg}".rstrip())


def _render_multiline_label(
    out: list[str],
    width: int,
    lines: list[str],
    lab: Label,
):
    start_ln = lab.span.line
    end_ln = lab.span.end_line
    mark = "^" if lab.primary else "-"
    bar = " | "

    # Start line
    start_raw = lines[start_ln - 1] if 1 <= start_ln <= len(lines) else ""
    start_disp, start_map = _expand_tabs(start_raw)
    start_col = _raw_col_to_disp(start_map, lab.span.col)
    start_width = _display_width(start_disp)
    out.append(f"{str(start_ln).rjust(width)}{bar}{start_disp}")
    span_len = max(1, start_width - start_col)
    out.append(f"{' ' * width}{bar}{' ' * start_col}{mark * span_len}".rstrip())

    # Intermediate lines (show up to 3 lines verbatim, otherwise ellipsis)
    gap = end_ln - start_ln - 1
    if 0 < gap <= 3:
        for mid_ln in range(start_ln + 1, end_ln):
            mid_raw = lines[mid_ln - 1] if 1 <= mid_ln <= len(lines) else ""
            mid_disp, _ = _expand_tabs(mid_raw)
            out.append(f"{str(mid_ln).rjust(width)} | {mark} {mid_disp}".rstrip())
    elif gap > 3:
        out.append(f"{'.' * min(width, 3)}".rjust(width))

    # End line
    end_raw = lines[end_ln - 1] if 1 <= end_ln <= len(lines) else ""
    end_disp, end_map = _expand_tabs(end_raw)
    end_col = _raw_col_to_disp(end_map, lab.span.end_col) if lab.span.end_col > 1 else _display_width(end_disp)
    end_width = max(1, min(end_col, max(1, _display_width(end_disp))))
    out.append(f"{str(end_ln).rjust(width)}{bar}{end_disp}")
    msg = (" " + lab.message) if lab.message else ""
    out.append(f"{' ' * width}{bar}{mark * end_width}{msg}".rstrip())


def render(err: CompileError, source: str, filename: str, sources=None) -> str:
    """Render a CompileError the way rustc would (roughly)."""
    sources = sources or getattr(err, "sources", None)
    source, filename = _source_for(err, source, filename, sources)
    lines = source.splitlines()
    out = []
    sev = "warning" if getattr(err, "is_warning", False) else "error"
    if err.code:
        out.append(f"{sev}[{err.code}]: {err.title}")
    else:
        out.append(f"{sev}: {err.title}")

    labels = [lab for lab in err.labels if lab.span is not None]
    if not labels and err.span is not None:
        labels = [Label(err.span, "", True)]

    notes = _as_str_list(err.note)
    helps = _as_str_list(err.help)

    if labels:
        labels.sort(
            key=lambda l: (
                0 if _label_source_for(l, source, filename, sources)[1] == filename else 1,
                _label_source_for(l, source, filename, sources)[1],
                l.span.line,
                l.span.col,
                not l.primary,
            )
        )
        maxline = max(max(l.span.line, l.span.end_line) for l in labels)
        width = max(1, len(str(maxline)))
        prev_file = None
        prev_end_line = None
        for lab in labels:
            lab_src, lab_file = _label_source_for(lab, source, filename, sources)
            lab_lines = lab_src.splitlines() if lab_file != filename else lines
            ln = lab.span.line
            col = max(int(lab.span.col), 1)
            if prev_file is None:
                # The heading is a jump target for editors. Source excerpts
                # below remain in line order, including earlier secondary labels.
                anchor = err.primary_span
                out.append(f"{' ' * width}--> {lab_file}:{anchor.line}:{max(anchor.col, 1)}")
                out.append(_gutter(width))
            elif lab_file != prev_file:
                out.append(f"{' ' * width}::: {lab_file}:{ln}:{col}")
                out.append(_gutter(width))
            elif prev_end_line is not None and ln > prev_end_line + 1:
                out.append(f"{' ' * width} |")
                out.append(f"{'.' * min(width, 3)}".rjust(width))

            if lab.span.end_line > ln and 1 <= ln <= len(lab_lines) and lab.span.end_line <= len(lab_lines):
                _render_multiline_label(out, width, lab_lines, lab)
                prev_end_line = lab.span.end_line
            else:
                raw_src = lab_lines[ln - 1] if 1 <= ln <= len(lab_lines) else ""
                _render_single_line_label(out, width, ln, raw_src, lab)
                prev_end_line = ln
            prev_file = lab_file

        if notes or helps:
            out.append(_gutter(width))
            prefix = " " * width
            _append_note_help(out, prefix, "note", notes)
            _append_note_help(out, prefix, "help", helps)
    else:
        _append_note_help(out, "", "note", notes)
        _append_note_help(out, "", "help", helps)
    return "\n".join(out)


def render_warning(w, source: str, filename: str, sources=None) -> str:
    return render(w, source, filename, sources)


def render_short(err, filename):
    """One editor-friendly line per diagnostic, including the primary label."""
    def line(item):
        span = item.primary_span
        prefix = ""
        if span is not None:
            prefix = f"{getattr(span, 'file', '') or filename}:{span.line}:{span.col}: "
        code = f"[{item.code}]" if item.code else ""
        detail = next((lab.message for lab in item.labels if lab.primary and lab.message), "")
        pieces = [item.title]
        if detail and detail != item.title:
            pieces.append(detail)
        pieces.extend("help: " + text for text in _as_str_list(item.help))
        message = " ".join(": ".join(pieces).splitlines())
        return f"{prefix}{item.level}{code}: {message}"

    return "\n".join(line(item) for item in getattr(err, "errors", [err]))


# ------------------------------------------------------------------ explain

EXPLANATIONS = {
    "E0049": "error[E0049]: incompatible generic method\n"
             "Declare the same number of type parameters as the corresponding trait method.",
    "E0201": "error[E0201]: duplicate associated item\n"
             "Each associated type or method has a single definition in an impl.",
    "E0207": "error[E0207]: unconstrained type parameter\n"
             "Use the parameter in the implementing type or trait, or declare it on the method that uses it.",
    "E0259": "error[E0259]: duplicate extern crate name\n"
             "Remove the second declaration or import the crate with a distinct alias.",
    "E0260": "error[E0260]: crate name collides with another definition\n"
             "Use a distinct local alias for an external crate that shares a name with an item.",
    "E0262": "error[E0262]: reserved lifetime name\n"
             "Use a named lifetime such as 'a. Rust reserves 'static and '_ for special uses.",
    "E0276": "error[E0276]: impl has stricter requirements than the trait\n"
             "A method must accept every type allowed by the trait declaration. Remove the extra bound.",
    "E0468": "error[E0468]: macro import outside the crate root\n"
             "Place the extern crate declaration carrying #[macro_use] at the root of the crate.",
    "E0469": "error[E0469]: requested macro is missing\n"
             "Check the spelling in #[macro_use(...)] and whether the dependency exports the macro.",
    "E0521": "error[E0521]: borrowed data escapes its scope\n"
             "A reference must live long enough for its destination. Review the lifetime required by the call.",
    "E0005": """\
error[E0005]: refutable pattern in local binding

A plain `let` binding must work for every possible value. For example,
`let Some(n) = value;` cannot bind `n` when `value` is `None`.

Use `let Some(n) = value else { return; };` when the failure case
leaves the current scope. Use `if let` or `match` for other control flow.
""",
    "E0416": """\
error[E0416]: identifier bound more than once in the same pattern

Each binding in a pattern introduces a distinct variable. Use two
different names, or replace an unused binding with `_`. To compare the
two fields for equality, add a match guard such as `(a, b) if a == b`.
""",
    "E0107": """\
error[E0107]: wrong number of generic arguments

Supply the declared number of type arguments, or omit them and let the
compiler infer them. For `fn pair<T, U>(a: T, b: U)`, use `pair::<i32, _>`
to choose the first type and infer the second. In `Vec::<i32>::new()` the
type argument belongs to Vec, while new takes no type arguments.
""",
    "E0109": """\
error[E0109]: type arguments are not allowed on this value

A local value already has a type. Supply the type arguments when creating
it, or annotate the binding instead of using `value::<T>`.
""",
    "E0403": """\
error[E0403]: the name is already used for a generic parameter

Generic names in an impl are in scope in its methods. Choose a different
name for an independent method parameter, or reuse the existing type
without declaring it again.
""",
    "E0748": """\
error[E0748]: unterminated raw string

A raw string must end with a quote followed by the same number of hashes
as in its opening delimiter. For example, r##"quoted text"## uses two.
""",
    "E0758": """\
error[E0758]: unterminated block comment

Each opening /* needs its own closing */. Rust block comments can nest.
""",
    "E0765": """\
error[E0765]: unterminated double quote string

Add the closing double quote and check that a backslash did not escape it.
""",
    "E0768": """\
error[E0768]: no valid digits found for number

A radix prefix such as 0x, 0b or 0o must be followed by at least one
digit from the specified base. Underscores alone do not count.
""",
    "E0106": """\
error[E0106]: missing lifetime specifier

A returned reference must have a lifetime tied to an input, or a named
lifetime such as `'static`. With one input reference the relationship can
usually be inferred. With several, state it explicitly, for example
`fn first<'a>(x: &'a str, y: &str) -> &'a str { x }`.
""",
    "E0261": """\
error[E0261]: use of undeclared lifetime name

Declare a lifetime on the item before using it. For example,
`fn identity<'a>(x: &'a str) -> &'a str { x }` names the same lifetime
on the argument and the returned reference.
""",
    "E0631": """\
error[E0631]: type mismatch in function arguments

A callback has incompatible argument types. For example, a comparator
passed to `sort_by` takes two shared references to elements and returns
`std::cmp::Ordering`. Borrow the inputs or wrap the function in a closure.
""",
    "E0621": """\
error[E0621]: explicit lifetime required in the type of a parameter

The body returns a reference derived from a parameter whose lifetime
does not match the declared return lifetime. Name that lifetime on the
parameter too, or return data from an input that already carries it.
""",
    "E0716": """\
error[E0716]: temporary value dropped while borrowed

The borrowed temporary would be destroyed at the end of this statement.
Bind the owner to a local first, then borrow it in the next statement.
""",
    "E0030": """\
error[E0030]: the lower bound of a range pattern must not exceed its upper bound

An inclusive pattern such as `3..=3` matches one value. An exclusive range
needs a strictly larger endpoint. Swap the endpoints or remove the empty arm.
""",
    "E0579": """\
error[E0579]: exclusive upper bound cannot be the minimum value

For example, the pattern `..0` cannot match any unsigned integer. Use
`..=0` to include the endpoint or remove the empty arm.
""",
    "E0133": """\
error[E0133]: call to unsafe function requires an unsafe block

Check the function's safety requirements at the call site. Prefer a checked
operation when the required invariant cannot be established.
""",
    "E0131": """\
error[E0131]: main function is not allowed to have generic parameters

The program starts without any type arguments. Move the type parameters
to a helper function and choose concrete types when calling it from main.
""",
    "E0580": """\
error[E0580]: main function has wrong type

The entry point takes no parameters. Use `std::env::args()` to access
the program's command line. A typical entry point is `fn main() {}`.
""",
    "E0004": """\
error[E0004]: non-exhaustive patterns

A `match` did not cover every possibility: for an enum, all variants must be
covered; for bool, `true` and `false`; for Option, `Some` and `None`; for
Result, `Ok` and `Err`; anything else needs a `_` arm.

Bad:
    match flag {
        true => 1,
    }

Good:
    match flag {
        true => 1,
        false => 0,
    }
""",
    "E0025": """\
error[E0025]: field bound multiple times in the pattern

Mention each field once. Use `field: local_name` to choose a different
local binding for that field.
""",
    "E0026": """\
error[E0026]: pattern refers to an unknown field

Check the field names on the struct or enum variant being matched.
The name before a colon selects the field.
""",
    "E0027": """\
error[E0027]: pattern does not mention all fields

Bind each field, ignore one using `field: _`, or add `..` at the end
to ignore all remaining fields.
""",
    "E0436": """\
error[E0436]: functional record update syntax requires a struct

Use `..base` with an instance of the same struct. Enum variant fields
must be written explicitly.
""",
    "E0528": """\
error[E0528]: an array pattern requires more elements than the array holds

Reduce the number of required fields on either side of `..`.
""",
    "E0527": """\
error[E0527]: an array pattern has the wrong number of elements

Match every element or use `..` to skip the remaining elements.
""",
    "E0529": """\
error[E0529]: expected an array or slice for a slice pattern

For a vector, match its slice view with `v.as_slice()`.
""",
    "E0023": """\
error[E0023]: this pattern has the wrong number of fields

An enum variant or tuple pattern was matched with a different number of
sub-patterns than the definition declares.

Bad:
    enum Pair { Both(i64, i64) }
    match p { Pair::Both(x) => x }

Good:
    match p { Pair::Both(x, y) => x + y }
""",
    "E0034": """\
error[E0034]: multiple applicable items in scope

Two traits implemented for the same type both declare a method with this name
(and no inherent method shadows them). Rust requires disambiguating syntax;
this compiler simply refuses -- rename one of the trait methods, or add an
inherent method with that name to the type to pick it.
""",
    "E0046": """\
error[E0046]: not all trait items implemented

`impl Trait for Type` must provide every method the trait declares. Trait
methods in this compiler have no default bodies, so each one needs a `fn` in
the impl with a matching signature (`&self` / `&mut self` / `self`, same
argument types, same return type).
""",
    "E0053": """\
error[E0053]: method has an incompatible type for trait

The `fn` in `impl Trait for Type` does not match the trait's signature: wrong
receiver (`&self` vs `&mut self` vs `self`), wrong argument count, or an
argument type that differs from the trait declaration (after substituting
`Self` with the target type).
""",
    "E0054": """\
error[E0054]: cannot cast as `bool`

Rust does not allow casting integers, floats, or other types directly to `bool`
with `as bool`.

Bad:
    let b = 1 as bool;

Good:
    let b = 1 != 0;
""",
    "E0061": """\
error[E0061]: this function takes N arguments but M were supplied

A function or method call passed the wrong number of arguments. Check the
parameter list at the definition site and pass all required arguments.

Bad:
    fn add(a: i64, b: i64) -> i64 { a + b }
    add(1);

Good:
    add(1, 2);
""",
    "E0062": """\
error[E0062]: field specified more than once

A struct literal initialized the same field name twice. Remove the duplicate
field initializer.

Bad:
    Point { x: 1, x: 2, y: 3 }

Good:
    Point { x: 1, y: 3 }
""",
    "E0063": """\
error[E0063]: missing field in initializer of struct

A struct literal did not specify every field declared on the struct. Add the
missing field(s) to the initializer.

Bad:
    struct Point { x: i64, y: i64 }
    let p = Point { x: 1 };

Good:
    let p = Point { x: 1, y: 2 };
""",
    "E0119": """\
error[E0119]: conflicting implementations of trait for type

The same trait is implemented for the same type twice. Each `(trait, type)`
pair may only have one `impl Trait for Type` block in this compiler.
""",
    "E0204": """\
error[E0204]: the trait `Copy` cannot be implemented for this type

A struct or enum can only derive or implement `Copy` when all of its fields
are also `Copy` (for example, `i64`, `f64`, `bool`, `char`). Types containing
`String` or `Vec<T>` cannot be `Copy`.
""",
    "E0284": """\
error[E0284]: type annotations needed

An operation did not provide enough information to determine the operand
or result type. Add a concrete type to a closure parameter or a local binding.
""",
    "E0271": """\
error[E0271]: type mismatch resolving an associated type

A trait method requires a different associated type. For example, copied()
needs an iterator yielding shared references. An owning iterator over a
Vec already yields values, so it does not need copied().
""",
    "E0525": """\
error[E0525]: a closure does not implement the required call trait

Fn allows shared calls. FnMut can also modify captured variables. FnOnce
allows consuming a captured value and may only be callable once. Choose a
bound that permits the capture mode and the number of calls, or change
the closure to borrow the value instead of consuming it.
""",
    "E0277": """\
error[E0277]: the trait bound / `?` usage is not satisfied

Common ways to hit this here:

1. `expr?` needs the enclosing function to return `Option<T>` or `Result<T, E>`
   (and for `Result`, the error types must be compatible, because this compiler
   has no `From` conversions).
2. A `for` loop needs an iterable: a range, `Vec<T>`, `&v`, `v.iter()`, a
   string, `s.chars()`, or an iterator adapter chain.
3. An iterator adapter expects a closure: `.map` / `.filter` take `|x| ...`,
   and `.sum()` only works on `i64` / `f64` elements.
4. A generic bound is not satisfied: e.g. `fn dup<T: Copy>` called with a
   `String`, or a user-declared trait bound without a matching `impl`.
""",
    "E0283": """\
error[E0283]: type annotations needed

More than one trait implementation can satisfy this call. Give the
result an explicit type so the compiler can select a single conversion.
""",
    "E0310": """\
error[E0310]: the parameter type may not live long enough

The callee needs a type whose contained references remain valid for
a longer lifetime. Add a matching outlives bound to the caller's type
parameter or pass an owned value without short-lived references.
""",
    "E0719": """\
error[E0719]: associated type specified more than once

A trait bound assigns the same associated type twice. Keep a single
binding for each associated name in the bound.
""",
    "E0282": """\
error[E0282]: type annotations needed

The type checker could not infer a concrete type from context (for example,
`let v = Vec::new();` or `s.parse()` without a target type). Add an explicit
type annotation or turbofish.

Bad:
    let v = Vec::new();

Good:
    let v: Vec<i64> = Vec::new();
""",
    "E0184": """\
error[E0184]: cannot implement Copy on a type with a destructor

A Copy value can be duplicated implicitly, while a destructor needs one
owner for each resource. Remove Copy and pass a reference, move the value
or implement an explicit clone operation.
""",
    "E0320": """\
error[E0320]: overflow while adding drop-check rules

The checker must determine how to destroy every owned field. A recursive
type whose type arguments keep growing can require infinitely many distinct
destructors. For example, a Node<T> that owns a Box<Node<Vec<T>>> grows one
more Vec at every level. Reuse the same type arguments along the cycle.
""",
    "E0268": """\
error[E0268]: break or continue outside of a loop

A jump must target a loop in the same function or closure. To leave a
function early, use return instead.
""",
    "E0381": """\
error[E0381]: used binding isn't initialized

Every path reaching a read must have initialized the variable. Assign a
value in each branch, return from the other branches, or initialize it
when declaring it. A while or for loop may run zero times.
""",
    "E0571": """\
error[E0571]: break with value from a while or for loop

Only a loop expression can produce a value via break in this subset.
Use a plain break to exit while, while let or for.
""",
    "E0503": """\
error[E0503]: cannot use a value while it is mutably borrowed

Finish using the exclusive reference before accessing the original place.
""",
    "E0508": """\
error[E0508]: cannot move out of a non-Copy array by indexing

Borrow the indexed element or clone it if an owned value is required.
""",
    "E0509": """\
error[E0509]: cannot move out of a type that implements Drop

The destructor must see the whole value. Borrow the field instead or use
std::mem::replace to leave a valid value in its place.
""",
    "E0308": """\
error[E0308]: mismatched types

An expression evaluated to a type different from the one expected by a `let`
annotation, function parameter, return type, `if`/`else` branch, or `match`
arm.

Bad:
    let x: i64 = "hello";

Good:
    let x: i64 = 42;
""",
    "E0317": """\
error[E0317]: `if` may be missing an `else` clause

An `if` expression without an `else` branch always evaluates to `()`. When a
non-unit value is expected, provide an `else` branch returning the same type.

Bad:
    let x: i64 = if cond { 1 };

Good:
    let x: i64 = if cond { 1 } else { 0 };
""",
    "E0369": """\
error[E0369]: binary operation cannot be applied to this type

Inside `fn f<T>(...)`, `T` is opaque: you cannot `+` it (operator bounds don't
exist here), and you can only compare it with `<` / `>` if the declaration says
`T: PartialOrd` or `T: Ord`. Declare the bound or use a concrete type.
""",
    "E0382": """\
error[E0382]: use of moved value

A variable of a non-Copy type (String, Vec, structs, enums...) is *moved* when
it is assigned to another binding or passed by value. Using it afterwards is an
error, because the old binding no longer owns the value.

Bad:
    let s = String::from("hello");
    let t = s;              // s is moved here
    println!("{}", s);      // error[E0382]: use of moved value: `s`

Good:
    let s = String::from("hello");
    let t = s.clone();
    println!("{}", s);
""",
    "E0384": """\
error[E0384]: cannot assign twice to immutable variable

Variables declared with `let` are immutable by default. Add `mut` to the
binding if you intend to reassign it.

Bad:
    let x = 1;
    x = 2;

Good:
    let mut x = 1;
    x = 2;
""",
    "E0405": """\
error[E0405]: cannot find trait in this scope

A type parameter bound or an `impl Foo for Type` names a trait that was not
declared. Declare it first with `trait Foo { ... }`, or use one of the built-in
bounds (`Copy`, `Clone`, `PartialOrd`, `Ord`, `Eq`).
""",
    "E0407": """\
error[E0407]: method is not a member of trait

An `impl Trait for Type` block contains a method that the trait never
declared. Trait impls may only implement the trait's methods; inherent methods
belong in a separate `impl Type { ... }` block.
""",
    "E0408": """\
error[E0408]: variable bindings differ between alternatives of an or-pattern

In `A(x) | B(x)`, every alternative must bind the same set of names with
compatible types, because the arm body only sees one set of bindings.
`A(x) | B(y)` is therefore rejected: rename `y` to `x`.
""",
    "E0412": """\
error[E0412]: cannot find type in this scope

A type annotation, struct field, or signature references a type name that has
not been declared in this file or built into the compiler. Check spelling or
define the struct/enum/type alias.
""",
    "E0422": """\
error[E0422]: cannot find struct, variant or union type in this scope

A struct literal `Foo { ... }` names a type that does not exist or is not a
struct. Check the name or define `struct Foo { ... }` first.
""",
    "E0424": """\
error[E0424]: expected value, found module `self` this usage is not allowed

The `self` value is only available inside methods whose parameter list starts
with `self`, `&self`, or `&mut self`.
""",
    "E0425": """\
error[E0425]: cannot find value in this scope

A variable, function, or constant name was used without being declared in the
current scope. Check for typos, missing `let` bindings, or function order.

Bad:
    println!("{}", missing);

Good:
    let missing = 1;
    println!("{}", missing);
""",
    "E0428": """\
error[E0428]: the name is defined multiple times

Two items (functions, structs, enums, traits, or constants) in the same scope
share the same name. Rename one of the definitions.
""",
    "E0432": """\
error[E0432]: unresolved import

A `use` statement refers to a module or item that does not exist or is not
supported by this compiler.
""",
    "E0252": """\
error[E0252]: a name was imported more than once

Two imports in the same module introduce the same name. Rename one
with `as` or refer to it through its module path.
""",
    "E0255": """\
error[E0255]: an import conflicts with a local declaration

The imported name is already defined in this module. Use a distinct
alias for the import or qualify its uses.
""",
    "E0433": """\
error[E0433]: failed to resolve: use of undeclared type or module

A path like `Foo::Bar` references a type or module that has not been declared
in scope. Define the enum/struct/module or fix the path prefix.
""",
    "E0434": """\
error[E0434]: can't capture dynamic environment in a fn item

A nested function can refer to other items but cannot capture variables
from its enclosing function. Pass the values as arguments or use a closure.
""",
    "E0435": """\
error[E0435]: attempt to use a non-constant value in a constant

A `const` item or fixed-size array length must be a compile-time constant
expression, not a runtime variable.
""",
    "E0437": """\
error[E0437]: type is not a member of trait

An `impl Trait for Type` block declared an associated type that does not belong
to the trait definition.
""",
    "E0463": """\
error[E0463]: can't find crate

An `extern crate` declaration named a crate that is not available in this
compiler.

Bad:
    extern crate serde;

Good:
    extern crate std;
""",
    "E0499": """\
error[E0499]: cannot borrow as mutable more than once at a time

Two `&mut` borrows of the same value overlap, or a `&mut` is taken while a
shared borrow is still alive. Shorten the first borrow's scope before taking
another mutable borrow.
""",
    "E0502": """\
error[E0502]: cannot borrow as immutable because it is also borrowed as mutable

Something is borrowed with `&mut`, and while that borrow is alive you try to
borrow it again as shared (`&`). Note that rustinpeace uses lexical borrow
checking, so borrows live until the end of the enclosing block.
""",
    "E0505": """\
error[E0505]: cannot move out of a value because it is borrowed

You have an active `&x` / `&mut x` borrow, and you try to move the value
(`let y = x;` or pass it by value). Clone the value or end the borrow first.
""",
    "E0506": """\
error[E0506]: cannot assign to a value because it is borrowed

You are assigning to a variable while a borrow of it is still alive. End the
borrow's scope before mutating the binding directly.
""",
    "E0507": """\
error[E0507]: cannot move out of a shared reference or borrowed value

You tried to move a non-Copy value out of `&T`, `&mut T`, or a borrowed path.
Clone the value or borrow it instead of moving it.

Bad:
    fn take(s: &String) -> String {
        *s
    }

Good:
    fn take(s: &String) -> String {
        s.clone()
    }
""",
    "E0515": """\
error[E0515]: cannot return value referencing local variable

A function attempted to return a reference (`&x` or `&mut x`) to a local
variable that will be dropped when the function returns. Return the owned
value instead.

Bad:
    fn bad() -> &i64 {
        let x = 42;
        &x
    }

Good:
    fn good() -> i64 {
        42
    }
""",
    "E0560": """\
error[E0560]: struct has no field named this

A struct literal tried to initialize a field that is not declared on the
struct. Check the struct definition for the correct field name.
""",
    "E0583": """\
error[E0583]: file not found for module

A `mod foo;` declaration requires either `foo.rs` or `foo/mod.rs` relative to
the declaring file. Create the missing file or fix the module name.
""",
    "E0761": """\
error[E0761]: file for module found at two paths

The same module has both a sibling source file and a directory containing
mod.rs. Keep one definition so the module loader can resolve it uniquely.
""",
    "E0593": """\
error[E0593]: closure is expected to take N arguments, but it takes M

An adapter such as `.map` / `.filter` calls your closure once per element, so
it must take exactly one argument. Pattern parameters count as one argument
too: `.enumerate().map(|(i, x)| ...)` is fine.
""",
    "E0594": """\
error[E0594]: cannot assign to value, as it is not declared as mutable

You tried to mutate a field, index, or dereference through an immutable binding
or shared reference (`&T`). Declare the binding `let mut` or take `&mut T`.
""",
    "E0596": """\
error[E0596]: cannot borrow as mutable, as it is not declared as mutable

A `&mut` borrow (or a `&mut self` method) needs the variable to be `let mut`.

Bad:
    let mut_me = Vec::new();
    mut_me.push(1);

Good:
    let mut mut_me = Vec::new();
    mut_me.push(1);
""",
    "E0599": """\
error[E0599]: no method named this found for type

A method call could not be resolved on the receiver type (neither as an
inherent method, a built-in method, nor a trait method in scope). Check the
method name and receiver type.
""",
    "E0601": """\
error[E0601]: `main` function not found in crate

A binary crate requires a `fn main()` entry point, but none was found at the
top level of this program.

Bad:
    fn helper() -> i64 { 42 }

Good:
    fn helper() -> i64 { 42 }
    fn main() {
        println!("{}", helper());
    }
""",
    "E0604": """\
error[E0604]: only `u8` can be cast as `char`

Integer-to-character `as` casts are only defined for `u8`, which maps the byte
value to the Unicode scalar value with the same code point. Use
`char::from_u32` for a checked conversion from a wider integer.
""",
    "E0605": """\
error[E0605]: non-primitive cast

The `as` operator only supports primitive conversions (such as integers,
floats, `char`, and `bool as i64`). Use a method or constructor for other types.
""",
    "E0609": """\
error[E0609]: no field on type

A field access `x.field` referenced a field that does not exist on the type of
`x`. Check the struct definition or tuple index.
""",
    "E0614": """\
error[E0614]: type cannot be dereferenced

The unary `*` operator was applied to a value that is not a reference (`&T`
or `&mut T`).
""",
    "E0618": """\
error[E0618]: expected function, found another type

You tried to call a value with `(...)` that is not a function or closure.
Check the expression before the parentheses.
""",
    "E0072": """\
error[E0072]: recursive type has infinite size

A value would have to contain another value of its own type inline. Put the
recursive field behind a Box, a reference or a collection such as Vec.
""",
    "E0124": """\
error[E0124]: a field is already declared

Every named field within a struct or enum variant must have a unique name.
""",
    "E0121": """\
error[E0121]: the placeholder `_` is not allowed in item signatures

Choose an explicit parameter or return type. Use a generic type parameter
when the caller should choose the type.
""",
    "E0392": """\
error[E0392]: a type parameter is never used

A struct or enum must use each of its type parameters in a field. Remove
the unused parameter or give the type a field that uses it.
""",
    "E0415": """\
error[E0415]: an identifier is bound more than once in a parameter list

Give each parameter a distinct name. Use `_` to ignore a parameter.
""",
    "E0573": """\
error[E0573]: expected a type

This position requires a type. Check the name and whether it refers to a
module or a value.
""",
    "E0592": """\
error[E0592]: duplicate definitions with the same name

An inherent method and an associated function share a namespace across impl
blocks for a type. Rename one of the items.
""",
    "E0080": """\
error[E0080]: evaluation of a constant value failed

A constant initializer or array length must evaluate successfully at compile
time. Check for arithmetic overflow, division by zero, out-of-bounds indexing
and panics in `const fn` calls. Optimization does not disable these checks.
""",
    "E0391": """\
error[E0391]: cycle detected

A constant needs its own value or a type alias expands to itself. Move a
shared calculation into a separate constant. For a recursive data type use
a named struct or enum and put recursive fields behind indirection.
""",
    "E0665": """\
error[E0665]: deriving Default for an enum requires a default variant

Mark exactly one unit variant with `#[default]` or implement Default yourself.
""",
    "E0790": """\
error[E0790]: cannot call an associated function on a trait without an implementation type

Specify which type should supply the function, or annotate the expected result.
For example, use `let s: String = Default::default();`.
""",
    "E0185": """\
error[E0185]: a method has a receiver in an impl but not in the trait

Use the same signature as the trait. An associated function such as
`Default::default` takes no self argument.
""",
    "E0091": """\
error[E0091]: unused type parameter in a type alias

Each generic parameter of a type alias must appear in its definition.
Remove the unused parameter or use it in the aliased type.
""",
    "E0423": """\
error[E0423]: expected a value, found a type

Aliases name types. Use the original tuple struct or unit struct name when
constructing a value, or use the named fields of a record.
""",
    "E0572": """\
error[E0572]: return statement outside of a function body

A constant initializer is an expression. Use its final expression for the
value, or move the return into a `const fn`.
""",
    "E0608": """\
error[E0608]: cannot index into a value of this type

Use a collection such as an array or slice with an integer index.
Tuple fields use dot syntax, for example `pair.0`.
""",
    "E0600": """\
error[E0600]: cannot apply a unary operator to this type

For example, `usize` and unsigned integer types cannot represent negative
values. Choose a signed type for negative values or use an explicit wrapping
operation when that is the intended behavior.
""",
    "E0015": """\
error[E0015]: cannot call non-const fn in constants

A `const` / `static` initializer may only call functions marked `const fn`
and evaluate at compile time.
""",
    "E0040": """\
error[E0040]: explicit destructor calls not allowed

`Drop::drop` is called automatically when a value goes out of scope; use
`std::mem::drop(value)` to drop it early instead of calling `.drop()`.
""",
    "E0364": """\
error[E0364]: private item cannot be re-exported

A `pub use` re-export cannot expose an item that is private in its defining
module. Mark the item `pub` (or use a wider visibility) first.
""",
    "E0393": """\
error[E0393]: type parameter of trait is not specified

`impl From for T` must name the source type as a type argument:
`impl From<Src> for Dst { ... }`.
""",
    "E0451": """\
error[E0451]: field of struct is private

A struct literal in another module tried to initialize a field that is not
visible there. Construct the value through a constructor function instead.
""",
    "E0603": """\
error[E0603]: item or module is private

An item or module was referenced from a module where it is not visible.
Private items are visible only in their defining module and its descendants;
use `pub`, `pub(crate)` or `pub(super)` to widen the visibility.
""",
    "E0616": """\
error[E0616]: field of struct is private

A field access `x.field` outside the field's defining module touched a field
that is not visible there.
""",
    "E0624": """\
error[E0624]: method or associated function is private

An inherent method or associated function was called from outside the module
where it is defined. Mark it `pub` to make it visible.
""",
    "E0038": """\
error[E0038]: the trait is not dyn compatible

A trait can only be used as `dyn Trait` if its methods are dispatchable:
no method may mention `Self` in its parameter or return type (other than the
receiver), and any associated type must be specified on the trait object.
""",
    "E0220": """\
error[E0220]: associated type not found

A type parameter may name an associated type only through a trait bound
that declares it. Check the spelling and the bounds on the parameter.
""",
    "E0221": """\
error[E0221]: ambiguous associated type

Two bounds on the same type parameter declare the same associated name.
Remove the unnecessary bound or use distinct associated type names.
""",
    "E0191": """\
error[E0191]: associated type must be specified for trait object

Writing `dyn Store` requires naming the associated type, because different
implementations may use different concrete types.
""",
    "E0597": """\
error[E0597]: borrowed value does not live long enough

A reference to a local value escaped the block or scope where that value is
dropped. Keep the owner alive longer than the reference, or return an owned
value instead.
""",
}



# Backward-compatible alias used by older callers/tests.
EXPLAIN = EXPLANATIONS


def explain(code: str) -> str:
    code = (code or "").strip().upper()
    if code in EXPLANATIONS:
        return EXPLANATIONS[code]
    known = ", ".join(sorted(EXPLANATIONS.keys()))
    return (
        f"error: no explanation for `{code}`\n"
        f"note: this compiler knows {known}.\n"
        "      Try `rustc --explain` for the rest."
    )
