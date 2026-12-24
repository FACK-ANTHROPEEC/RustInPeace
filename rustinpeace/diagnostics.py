"""rustc-flavoured diagnostics for rustinpeace.

We don't have rustc's colours or its 30k-line error index, but we do have the
vibes: error codes, `-->` file:line:col, underlines, notes and help lines.
"""
from dataclasses import dataclass, field
from typing import Optional

from .ast_nodes import Span


@dataclass
class Label:
    span: Span
    message: str = ""
    primary: bool = True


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


def render_all(err, source: str, filename: str, sources=None) -> str:
    """Render one error, or all collected errors plus rustc's abort summary."""
    errors = getattr(err, "errors", None)
    if not errors:
        return render(err, source, filename, sources)
    parts = [render(e, source, filename, sources) for e in errors]
    n = len(errors)
    parts.append(f"error: aborting due to {n} previous error{'s' if n != 1 else ''}")
    return "\n\n".join(parts)


def _source_for(err, source: str, filename: str, sources):
    if not sources:
        return source, filename
    sp = getattr(err, "span", None)
    if sp is None and getattr(err, "labels", None):
        sp = err.labels[0].span
    if sp is not None and getattr(sp, "file", "") and sp.file in sources:
        return sources[sp.file], sp.file
    return source, filename


def _gutter(width):
    return " " * width + " |"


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

    if labels:
        labels.sort(key=lambda l: (l.span.line, l.span.col, not l.primary))
        maxline = max(l.span.line for l in labels)
        width = len(str(maxline))
        first = True
        for lab in labels:
            ln = lab.span.line
            src = lines[ln - 1] if 1 <= ln <= len(lines) else ""
            if first:
                out.append(f"{' ' * width}--> {filename}:{ln}:{lab.span.col}")
                out.append(f"{' ' * width} |")
                first = False
            out.append(f" {str(ln).rjust(width)} | {src}")
            col = max(int(lab.span.col), 1)
            if lab.span.end_line == ln and lab.span.end_col > col:
                length = lab.span.end_col - col
            else:
                length = 1
            length = max(1, min(length, max(1, len(src) - col + 1)))
            mark = "^" if lab.primary else "-"
            underline = " " * (col - 1) + mark * length
            msg = (" " + lab.message) if lab.message else ""
            out.append(f" {' ' * width} | {underline}{msg}".rstrip().rstrip())
        if err.note:
            out.append(f"{_gutter(width)}")
            out.append(f"{' ' * width} = note: {err.note}")
        if err.help:
            out.append(f"{' ' * width} = help: {err.help}")
    else:
        if err.note:
            out.append(f" = note: {err.note}")
        if err.help:
            out.append(f" = help: {err.help}")
    return "\n".join(out)


def render_warning(w, source: str, filename: str, sources=None) -> str:
    return render(w, source, filename, sources)


# ------------------------------------------------------------------ explain

EXPLAIN = {
    "E0382": """\
error[E0382]: use of moved value

A variable of a non-Copy type (String, Vec, structs, enums...) is *moved* when
it is assigned to another binding or passed by value. Using it afterwards is an
error, because the old binding no longer owns the value.

rustc's solution: track ownership precisely and require `clone()` or references.
our solution: the same diagnostics you just saw, with none of the safety --
    wait, no, we do the check. We just do it slower.

Example that triggers it:

    let s = String::from("hello");
    let t = s;              // s is moved here
    println!("{}", s);      // error[E0382]: use of moved value: `s`

Fix: use `let t = s.clone();` or pass `&s`.
""",
    "E0502": """\
error[E0502]: cannot borrow as immutable because it is also borrowed as mutable

Something is borrowed with `&mut`, and while that borrow is alive you try to
borrow it again as shared (`&`). Pick one. rustc's borrow checker says no;
ours says no (it's the one part we did not skip).

Note: rustinpeace uses *lexical* borrow checking (circa 2015). Your borrow
lives until the end of the enclosing block. NLL is left as an exercise.
""",
    "E0499": """\
error[E0499]: cannot borrow as mutable more than once at a time

Two `&mut` borrows of the same value overlap, or a `&mut` is taken while a
shared borrow is still alive. This is the classic aliasing rule from Rust's
"fearless concurrency" chapter... except we are single-threaded and it can
still bite you.
""",
    "E0505": """\
error[E0505]: cannot move out of a value because it is borrowed

You have an active `&x` / `&mut x` borrow, and you try to move the value
(`let y = x;` or pass it by value). In Rust this is a hard error; in Python
nobody would notice. We notice. Slowly.
""",
    "E0506": """\
error[E0506]: cannot assign to a value because it is borrowed

You are assigning to a variable while a borrow of it is still alive. Same rule
as E0505, but for assignment.
""",
    "E0596": """\
error[E0596]: cannot borrow as mutable, as it is not declared as mutable

A `&mut` borrow (or a `&mut self` method) needs the variable to be `let mut`.
Add `mut` to the binding -- or, you know, use Python where everything is `let
mut` by default.
""",
    "E0004": """\
error[E0004]: non-exhaustive patterns

A `match` did not cover every possibility: for an enum, all variants must be
covered; for bool, `true` and `false`; for Option, `Some` and `None`; for
Result, `Ok` and `Err`; anything else needs a `_` arm.

Exhaustiveness in this compiler is checked syntactically (variants by name), not by
rustc's full pattern-matching usefulness machinery.
""",
    "E0277": """\
error[E0277]: the trait bound / `?` usage is not satisfied

Two common ways to hit this here:

1. `expr?` needs the enclosing function to return `Option<T>` or `Result<T, E>`
   (and for `Result`, the error types must be compatible, because this compiler has
   no `From` conversions). In a function returning `i64`, `?` is a hard error.
   It also only works on `Option`/`Result` values, not plain ones.
2. A `for` loop needs an iterable: a range, `Vec<T>`, `&v`, `v.iter()`, a
   string, `s.chars()`, or an iterator adapter chain (`.map` / `.filter` / ...).
3. An iterator adapter expects a closure: `.map` / `.filter` take `|x| ...`
   (not a plain value), and `.sum()` only works on `i64` / `f64` elements.
4. A generic bound is not satisfied: `fn dup<T: Copy>` called with a `String`, a
   `Pair<String>` used where the impl requires `T: Copy`, or `fn report<T: Area>`
   called with a type that has no `impl Area for ...` (a declared trait bound).

rustc checks real trait impls here; we check a hard-coded list plus the trait
impls declared in the file, and call it a day.
""",
    "E0593": """\
error[E0593]: closure is expected to take N arguments, but it takes M

An adapter such as `.map` / `.filter` calls your closure once per element, so it
must take exactly one argument. Pattern parameters count as one argument too:
`.enumerate().map(|(i, x)| ...)` is fine. Give the closure the arity the
adapter expects.
""",
    "E0405": """\
error[E0405]: cannot find trait `Foo` in this scope

A type parameter bound or an `impl Foo for Type` names a trait that was not
declared. Declare it first with `trait Foo { ... }`, or use one of the built-in
bounds (`Copy`, `Clone`, `PartialOrd`, `Ord`, `Eq`). Traits must be declared at
the top level; `use` does not exist here.
""",
    "E0046": """\
error[E0046]: not all trait items implemented

`impl Trait for Type` must provide every method the trait declares. Trait
methods in this compiler have no default bodies, so each one needs a `fn` in the
impl with a matching signature (`&self` / `&mut self` / `self`, same argument
types, same return type).
""",
    "E0407": """\
error[E0407]: method is not a member of trait

An `impl Trait for Type` block contains a method that the trait never
declared. Trait impls may only implement the trait's methods; inherent methods
have to go in a separate `impl Type { ... }` block.
""",
    "E0034": """\
error[E0034]: multiple applicable items in scope

Two traits implemented for the same type both declare a method with this name
(and no inherent method shadows them). Rust requires disambiguating syntax;
this compiler simply refuses -- rename one of the trait methods, or add an inherent
method with that name to the type to pick it.
""",
    "E0053": """\
error[E0053]: method has an incompatible type for trait

The `fn` in `impl Trait for Type` does not match the trait's signature: wrong
receiver (`&self` vs `&mut self` vs `self`), wrong argument count, or an
argument type that differs from the trait declaration (after substituting
`Self` with the target type).
""",
    "E0119": """\
error[E0119]: conflicting implementations of trait for type

The same trait is implemented for the same type twice. Each `(trait, type)`
pair may only have one `impl Trait for Type` block in this compiler.
""",
    "E0369": """\
error[E0369]: binary operation cannot be applied to a type parameter

Inside `fn f<T>(...)`, `T` is opaque: you cannot `+` it (operator bounds don't
exist here), and you can only compare it with `<` / `>` if the declaration says
`T: PartialOrd` or `T: Ord`. Declare the bound or use a concrete type.
""",
    "E0408": """\
error[E0408]: variable bindings differ between alternatives of an or-pattern

In `A(x) | B(x)`, every alternative must bind the same set of names with
compatible types, because the arm body only sees one set of bindings.
`A(x) | B(y)` is therefore rejected: rename `y` to `x`.
""",
}


def explain(code: str) -> str:
    code = code.upper()
    if code in EXPLAIN:
        return EXPLAIN[code]
    return (
        f"error: no explanation for `{code}`\n"
        "note: this compiler knows E0382, E0502, E0499, E0505, E0506, E0596, E0004,\n"
        "      E0277, E0405, E0408, E0593, E0369, E0046, E0407, E0034, E0053 and E0119.\n"
        "      rustc knows all of them, and also every other one.\n"
        "      Try `rustc --explain`."
    )
