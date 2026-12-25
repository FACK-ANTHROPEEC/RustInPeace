"""rustc-flavoured diagnostics for rustinpeace.

We don't have rustc's colours or its 30k-line error index, but we do have the
vibes: error codes, `-->` file:line:col, underlines, notes and help lines.
"""
from dataclasses import dataclass
import unicodedata
from typing import Optional

from .ast_nodes import Span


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
    def level(self) -> str:
        return "warning" if getattr(self, "is_warning", False) else "error"

    def to_dict(self, source: str = "", filename: str = "", sources=None) -> dict:
        """Return a JSON-serializable representation of this diagnostic."""
        src, fname = _source_for(self, source, filename, sources)
        return {
            "code": self.code,
            "level": self.level,
            "message": self.title,
            "span": _span_to_dict(self.span, fname),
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
    errors = getattr(err, "errors", None)
    if not errors:
        return render(err, source, filename, sources)
    parts = [render(e, source, filename, sources) for e in errors]
    n = len(errors)
    parts.append(f"error: aborting due to {n} previous error{'s' if n != 1 else ''}")
    return "\n\n".join(parts)


def diagnostics_to_list(err, source: str = "", filename: str = "", sources=None) -> list[dict]:
    """Return a flat list of `to_dict()` dicts for one or more diagnostics."""
    errors = getattr(err, "errors", None)
    if not errors:
        return [err.to_dict(source, filename, sources)]
    return [e.to_dict(source, filename, sources) for e in errors]


def _source_for(err, source: str, filename: str, sources):
    if not sources:
        return source, filename
    sp = getattr(err, "span", None)
    if sp is None and getattr(err, "labels", None):
        sp = err.labels[0].span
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
    source, filename = _source_for(err, source, filename, sources)
    lines = source.splitlines()
    out = []
    sev = "warning" if getattr(err, "is_warning", False) else "error"
    if err.code:
        out.append(f"{sev}[{err.code}]: {err.title}")
    else:
        out.append(f"{sev}: {err.title}")

    labels = list(err.labels)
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
                out.append(f"{' ' * width}--> {lab_file}:{ln}:{col}")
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


# ------------------------------------------------------------------ explain

EXPLANATIONS = {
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
    "E0433": """\
error[E0433]: failed to resolve: use of undeclared type or module

A path like `Foo::Bar` references a type or module that has not been declared
in scope. Define the enum/struct/module or fix the path prefix.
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
