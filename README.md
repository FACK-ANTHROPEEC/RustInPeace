# RustInPeace

```text
  ____            _   ____  _
 |  _ \ _   _ ___| |_|  _ \()_ __   ___  __ _  ___ ___
 | |_) | | | / __| __| |_) | | '_ \ / _ \/ _` |/ __/ _ \
 |  _ <| |_| \__ \ |_|  __/| | | | |  __/ (_| | (_|  __/
 |_| \_\__,_|___/\__|_|   |_|_| |_|\___|\__,_|\___\___|
```

> **Rust, rewritten in Python. Rest in peace, performance.** 🦀 → 🐍

![terminal demo](docs/demo.svg)

![blazingly slow](https://img.shields.io/badge/blazingly%20slow-%F0%9F%90%A2-yellow)
![written in](https://img.shields.io/badge/written%20in-100%25%20Python-ffd43b)
![dependencies](https://img.shields.io/badge/dependencies-none*%20(except%20Python)-brightgreen)
![unsafe-free*](https://img.shields.io/badge/unsafe--free*-ish-blue)
![status](https://img.shields.io/badge/status-honest-orange)

`rustinpeace` is a small, complete Rust toolchain — lexer, parser, type checker,
borrow checker, code generator — written in Python. It compiles a useful subset
of Rust into **Python source files**, which are then run by CPython.

That's it. That's the backend. It's the only backend that matters.

It is not fast. It was never going to be fast. It was rewritten in Python.

## Why?

- **Rust promises zero-cost abstractions. We promise abstractions at zero cost.**
- **Memory safety**: every value is managed by CPython's garbage collector. The
  borrow checker is still here, purely for the vibes.
- **Blazingly slow 🔥**: see the benchmark below. Real numbers, measured on this
  machine, nothing made up.
- **Drop-in replacement** (70%): `alias rustc='python -m rustinpeace'`. The
  remaining 30% is performance.
- **Zero dependencies***: except Python. And CPython's stdlib. So, one dependency.

## Blazingly slow 🔥

`python benchmarks/bench.py` measures four tiny programs (`examples/bench_fib.rs`
recursive fib(32), hello world, a 2M-iteration `while` loop, 20,000 `push_str`
calls), median of 5 runs, on rustc 1.98.1 vs CPython 3.13.14:

| Implementation | fib(32) | hello world | loop 2M | string 20k |
|---|---|---|---|---|
| `rustc -O` | 0.0320 s | 0.0227 s | 0.0227 s | 0.0231 s |
| `rustinpeace` (CPython backend) | 1.7723 s | 0.5088 s | 0.9113 s | 0.5129 s |
| **slowdown** | **55x** | **22x** | **40x** | **22x** |

Machine: Windows 10, AMD64. Total compile time for the whole program: **0.001 s**.
We compile 100x faster because we're not doing very much. Pick your battles.

Since v0.5.0 every `i64` `+ - *` goes through an overflow-checked runtime helper (just like
Rust's dev profile), so fib and tight loops got measurably slower. We consider that a feature.

## Real Rust, not our own examples

`corpus/` holds real programs **nobody wrote for this compiler**, kept unmodified, and
checked against `rustc` byte-for-byte: the Benchmarks Game's **n-body** (Rust #1, by the
Rust Project Developers / TeXitoi) and Rosetta Code's **sieve of Eratosthenes**,
**100 doors**, **N-queens problem**, **sum of squares**, **string case**, **towers of Hanoi**,
**count occurrences of a substring**, and **read entire file**.

```
$ python -m rustinpeace run corpus/benchmarks-game/nbody.rs
-0.169075164
-0.169087605
$ ./nbody.rust_run            # same source, built by rustc 1.98.1
-0.169075164
-0.169087605
```

It needed `const`/`static` items, `&[T]`/`&mut [T]` slices, `&mut &mut T` indirection,
`std::mem::replace`, `std::env::args_os()`, iterator `clone()`, `f64::sqrt`, compound
assignment and `break` in expression position. The Rosetta Code guests added pattern
references (`|&x|`, `&(a, b)`), `filter_map`, method turbofish (`collect::<Vec<String>>()`),
`join`, const array repeat counts, scalar `&mut` boxes with reborrow, and `*count += 1`.
See `corpus/README.md` for the full wall list.

```
$ python -m rustinpeace run examples/fib.rs
   Compiling fib v0.1.0
    Finished `dev` profile [unoptimized + debuginfo] target(s) in 0.001s
fib(0) = 0
fib(1) = 1
fib(2) = 1
fib(3) = 2
fib(4) = 3
fib(5) = 5
fib(6) = 8
fib(7) = 13
fib(8) = 21
fib(9) = 34
fib(10) = 55
```

## Quick start

```bash
git clone https://github.com/FACK-ANTHROPEEC/RustInPeace
cd RustInPeace

python -m rustinpeace run examples/fib.rs
python -m rustinpeace run path/to/crate/        # Cargo dir: src/main.rs + mod files
python -m rustinpeace build examples/fib.rs    # -> target/debug/fib.py
python target/debug/fib.py                     # it's just Python; it runs
python -m unittest discover -s tests           # 168 tests, all passing (slowly)
```

No install needed. If you insist: `pip install -e .` gives you a `rustinpeace` command.

Commands:

```
python -m rustinpeace check <file.rs>    # type-check + borrow-check, build nothing
python -m rustinpeace build <file.rs>    # "compile" to target/debug/<name>.py
python -m rustinpeace run <file.rs>      # build, then run with CPython
python -m rustinpeace run -O <file.rs>   # run with CPython -OO ("optimizations")
python -m rustinpeace --emit tokens <file.rs>   # token stream dump
python -m rustinpeace --emit ast <file.rs>      # AST dump
python -m rustinpeace explain E0382     # explain an error code
python -m rustinpeace --version          # rustinpeace 0.6.0 (blazingly slow)
```

## The borrow checker (yes, really)

The whole point:

```
$ python -m rustinpeace check examples/ownership_fail.rs
   Checking ownership_fail v0.1.0
error[E0382]: use of moved value: `s`
 --> examples/ownership_fail.rs:4:13
  |
 4 |     let t = s;              // `s` is moved here
   |             - value moved here
 5 |     println!("{}", s);      // error[E0382]: use of moved value: `s`
   |                    ^ value used here after move
  |
  = note: move occurs because `s` has type `String`, which does not implement the `Copy` trait
  = help: consider cloning the value if the performance cost is acceptable: `...clone()`

error: could not compile `ownership_fail` (bin "ownership_fail") due to 1 previous error
```

```
$ python -m rustinpeace check examples/borrow_fail.rs
   Checking borrow_fail v0.1.0
error[E0502]: cannot borrow `v` as mutable because it is also borrowed as immutable
 --> examples/borrow_fail.rs:4:13
  |
 4 |     let r = &v;
   |             - immutable borrow occurs here
 5 |     v.push(1);
   |     ^ mutable borrow occurs here

error: could not compile `borrow_fail` (bin "borrow_fail") due to 1 previous error
```

Error codes implemented (each with rustc-flavoured diagnostics):

`E0004` non-exhaustive patterns · `E0023` pattern field count · `E0061` wrong argument count ·
`E0062` duplicate field · `E0063` missing field · `E0277` `?` misuse / not an iterator / cannot be sliced ·
`E0282` type annotations needed · `E0308` mismatched types · `E0317` `if` may be missing an `else` clause ·
`E0382` use/borrow of moved value · `E0384` cannot assign twice to immutable variable ·
`E0412` unknown type · `E0422` unknown struct · `E0424` `self` outside a method ·
`E0425` cannot find value/function · `E0428` duplicate definition · `E0433` path not found ·
`E0499` cannot borrow as mutable more than once · `E0502` cannot borrow as immutable (also borrowed as mutable) ·
`E0505` cannot move out because borrowed · `E0506` cannot assign because borrowed ·
`E0560` no such field in struct literal · `E0594` cannot assign to immutable field ·
`E0596` cannot borrow as mutable (not declared mut) · `E0599` no method ·
`E0609` no field · `E0614` cannot dereference · `E0618` not callable ·
`E0593` closure arity mismatch · `E0405` unknown trait in a bound · `E0369` operator on a type parameter ·
`E0408` or-pattern bindings differ · `E0034` multiple applicable trait methods ·
`E0046` not all trait items implemented · `E0407` method is not a member of trait ·
`E0053` trait method signature mismatch · `E0119` conflicting trait impls.

`python -m rustinpeace explain E0382` (also: E0502, E0499, E0505, E0506, E0596, E0004, E0277, E0408, E0593, E0405, E0369, E0046, E0407, E0034, E0053, E0119).

### What "borrow checking" means here (honesty section)

- **NLL-lite**: a borrow held by a variable (`let r = &v;`) ends after the last
  statement of the block that uses `r`, so `let r = &v; println!("{}", r); v.push(1);`
  compiles while `let r = &v; v.push(1); println!("{}", r);` is still rejected.
  It is a forward last-use approximation (not rustc's full dataflow): a
  reference variable over-approximates its borrows by name, and borrows not
  bound to a variable (`f(&v)` arguments) are temporaries that end with the call.
- Moves are tracked flow-sensitively through `let`, by-value calls, constructor
  arguments, `return`, and merged after `if`/`else`.
- **Loops**: the body is checked twice — the second pass runs with the moved-state
  left by the first, so a value moved in one iteration and used again is caught
  (`value moved here, in previous iteration of loop`). Loop-local bindings are
  fresh per iteration. After the loop, a variable moved in the body is treated as
  moved (conservatively).
- **Scrutinee moves**: `match s { Some(x) => ... }` moves a non-Copy `s` when an
  arm binds by value; `String + &str` moves the left-hand `String`.
- **`unsafe { ... }`** disables move/borrow checking inside the block. On purpose.
  For the memes.
- Field-level move semantics, returning references, and lifetimes are not modelled.

## Supported Rust subset

`let` / `let mut` (inferred or annotated) · tuple destructuring `let (a, b) = pair;` ·
`fn` (typed params, optional return type) ·
`if` / `else if` / `else` · `if let` / `else if let` / `else` · `while` · `while let` ·
block / `if` / `if let` / `match` in any value position (arguments, operators, `let` bindings) ·
`loop` · `break` · `continue` · `for x in 0..n` / `0..=n` / `&v` / `v.iter()` / `s.chars()` /
arrays / custom `Iterator` types ·
`for (i, x) in v.iter().enumerate()` tuple destructuring (also `_` targets) ·
`return` and tail expressions · `?` operator in functions returning `Result` or `Option` ·
operators `+ - * / % == != < > <= >= && || !` · compound assignment `+= -= *= /= %=`
(routed through the same i64 overflow helpers) · `const` and `static` items (compile-time
integer/float const expressions; consts usable as array lengths like `[Planet; N_BODIES]`
and as array repeat counts like `[[false; N]; N]`) ·
integer widths `usize` / `isize` / `i32` … aliased to `i64`, `f32` to `f64` ·
lifetime parameters (`fn f<'a, T>(r: &'a mut [T])`) parsed and erased (no lifetime checking) ·
`&[T]` / `&mut [T]` slice references (arrays and `Vec` coerce to them): indexing through the
reference, `len`, `is_empty`, `iter`, `iter_mut`, `split_at_mut`, `for x in slice.iter_mut()` ·
`&mut &mut T` is a real indirection (one-element box + write-back at call sites), so
`*r = value` and `std::mem::replace(r, value)` work; scalar `&mut i64` / `&mut f64` / `&mut bool`
parameters are boxed too, `*count += 1` mutates the caller's value, and `&mut r` reborrows
instead of adding a reference layer · `break` / `continue` / `return` are
expressions too (e.g. `None => break` match arms) ·
true `i64` literals with range checking (`-9223372036854775808..=9223372036854775807`; out-of-range is a
compile error), overflow checks on `+ - * / % -x` that panic in dev and wrap in `run -O` (release) ·
`as` casts: `f64`→`i64` (truncate/saturate), `bool`/`char`→`i64`, `i64`→`f64`, identity `bool`/`char`
(wrong casts are E0054 / E0605) ·
`struct` + `impl` (`&self`, `&mut self`, associated functions) · `enum` (unit and payload variants) ·
`match` with literal / identifier / `_` / `Some(v)` / `None` / `Ok(v)` / `Err(e)` / `Enum::Variant(x, y)` /
nested patterns (`Some(Some(x))`) / or-patterns (`1 | 2`, `A(x) | B(x)`) / `@` bindings / guards
(`pat if cond =>`), plus exhaustiveness checking (guarded arms don't count) ·
fixed-size arrays `[T; N]`: type syntax (nested too), `[a, b, c]`, `[value; n]` (requires `Copy`; count is a literal or `const`),
indexing/assignment (including nested `board[row][i] = true`), `len`, `is_empty`, `iter` / `into_iter`, `clone`, `for x in arr` ·
tuples `(i64, String)` and unit `()` (types, values, returns, tuple patterns, tuple field access `x.1`) ·
tuple structs `struct Meter(i64, i64);` (positional constructor + `.0` fields + `Self::Item` associated types in trait impls) ·
range expressions as lazy `Iter<i64>` values (`(1..)`, `(0..n)`), not just `for` loops ·
`Option<T>` (`Some`, `None`, `unwrap`, `unwrap_or`, `expect`, `is_some`, `is_none`, `and_then`, `clone`) ·
`Result<T, E>` (`Ok`, `Err`, `unwrap`, `unwrap_or`, `is_ok`, `is_err`, `ok`, `clone`) ·
`f64` methods `sqrt`, `abs`, `floor`, `ceil`, `round`, `powi` · `Display` of `f64` matches Rust (`0`, not `0.0`) · trailing-dot float literals (`0.`) ·
`std::env::args_os()` (`.nth(i)` → `Option<OsString>`, `into_string()` → `Result<String, OsString>`) ·
`std::mem::replace(&mut dst, value)` · `std::fs::File` (`File::open`, `read_to_end(&mut Vec<u8>)`) ·
`String::from_utf8` · `std::io::Read` / `std::io::Write::flush` imports · iterator `clone()` (copies the current position) ·
`String::new` · `str::repeat` · `char::is_ascii_digit` / `to_digit` · `Option::expect` · integer/float literal suffixes (`0usize`, `1u8`, `2.5f64`) ·
`Vec<T>` (`Vec::new`, `vec![]`, `vec![x; n]`, `push`, `pop`, `len`, `is_empty`, `clear`, `iter`, `join`, `clone`, indexing) ·
slicing `v[1..3]` / `&v[1..3]` / `&v[..]` / `&v[1..]` / `&v[..2]` / `&v[1..=3]` and `&s[1..3]` on strings
(slices are copies; single-index reads/writes and slices panic with Rust-ish messages when out of bounds) ·
`String` (`String::from`, `push_str`, `push(char)`, `len`, `is_empty`, `chars`, `to_string`, `clone`, `+`,
`trim`, `to_uppercase`, `to_lowercase`, `contains`, `starts_with`, `ends_with`, `split` → `Iter<str>`, `matches`, `replace`, `parse`) ·
`char` literals (`'a'`, `'\n'`, `'\''` …), `chars()` yields `char`, pattern literals like `'0' | '1'` ·
closures `|x| x * 2`, typed `|x: i64|`, pattern params `|(i, x)|` / `|&x|` / `&(a, b)` patterns, block bodies, zero-arg `|| ...`,
`fn(i64) -> i64` types (closures stored in variables, called, passed to functions) ·
**lazy** iterator adapters on `Iter<T>` / `Chars` / arrays / types implementing `Iterator`: `map`, `filter`,
`filter_map`, `chain`, `scan`, `fold`, `enumerate`, `take`, `skip`, `rev`, `sum`, `collect`, `count` (pull-based Python iterators chained lazily;
`collect()` → `Vec<T>` or `String` when the expected type is `String`, `sum()` → number, `count()` → `i64`; method turbofish like `collect::<Vec<String>>()` checks the type argument) ·
`std::iter::once(x)`, `.map(Some)` function-item arguments · `scan` closure state is `&mut T` (tuple destructuring binds `&mut` fields) ·
built-in `Iterator` trait (`fn next(&mut self) -> Option<Self::Item>` written as `-> Option<T>`):
`impl Iterator for Counter { fn next(&mut self) -> Option<i64> { ... } }`, then `.next()`, adapters, `collect()`
and `for x in counter` all work; `while let Some(v) = it.next()` too ·
generics: `fn id<T>(x: T) -> T`, bounds `T: Copy` / `Clone` / `PartialOrd` / `Ord` / `Eq` / `PartialEq` / `Display`
/ `F: Fn(T) -> T` (inline or `where` clause), function items as values (`f(g)`), generic structs
`struct Pair<T>` and enums `enum List<T>` / `Either<L, R>`, generic impls
`impl<T> Pair<T>` (methods + associated fns, `Self` works), type inference from arguments,
annotations and expected return types ·
traits: `trait Name { fn m(&self) -> T; }` signatures, `impl Trait for Type`, `T: Trait` bounds
(mixable with builtin bounds, e.g. `T: Area + Copy`), static dispatch through type parameters,
trait methods on generic structs/impls, `&self` / `&mut self` receivers, requirement checks
(missing/extra methods, signature mismatches, conflicting impls, ambiguous methods) ·
`#[derive(Debug, Clone, Copy, PartialEq)]` (and `Eq`; `Eq` implies `PartialEq`, `Copy` implies `Clone`) on
structs/enums: generated `__eq__`, `.clone()`, `copy` value semantics (independent copies on binding, passing,
returning, struct fields, arrays, `for` loops, pattern bindings), `{:?}` formatting; `#[derive(Copy)]` on a
type with non-Copy fields is E0204 ·
`#[allow(...)]` actually works (`unused_variables`, `unused_mut`, `unused_imports`, `dead_code`,
`unreachable_code`; groups `unused`, `warnings`, `all`) ·
warnings with spans + help: unused variable / unused `mut` / unused import / dead code / unreachable code,
deduplicated and summarised (`warning: \`crate\` (bin "crate") generated N warnings`) ·
`assert!(cond)` / `assert_eq!(a, b)` / `assert_ne!(a, b)` with optional format message, readable panic showing
`left` / `right`, exit code 101 ·
`panic!` modern rustc-style output: `thread 'main' panicked at file.rs:line:col:` with message, exit 101,
and `RUST_BACKTRACE=1` adds a (pretend) `stack backtrace:`; `panic!()` → "explicit panic",
`unreachable!()` → "internal error: entered unreachable code" ·
`matches!(expr, pattern)` → `bool` ·
mini-std + `use`: `use std::cmp::max;`, `use std::cmp::{max, min};`, `std::cmp::max/min`
(also `f64`/`char`/strings), `Vec::from(vec)` ·
multiple diagnostics per run (sorted by line, `aborting due to N previous errors`) ·
`i64`, `f64`, `bool`, `char`, `str`, `clone()` on everything ·
`println!`, `print!`, `eprintln!`, `eprint!`, `format!`, `panic!`, `unreachable!` (with `{}`, `{:?}`, `{:.2}`-style precision and
inline captures `{x}` / `{x:?}` / `{x:.2}` mixing freely with positional args) ·
`&x`, `&mut x`, `*x` · `unsafe { ... }` · `pub` (ignored, respectfully) · `//` and `/* */` comments ·
**multi-file / Cargo-style crates**: `mod foo;` loads `foo.rs` or `foo/mod.rs` relative to the
declaring file (nested `mod` supported), `mod inner { ... }` inline modules, `use crate::foo::{bar, baz as qux};`,
`use self::...` / `use super::...` / glob `use crate::foo::*;`, qualified calls `foo::bar()`,
qualified types `foo::Point`, qualified struct literals `foo::Point { ... }`, and
`python -m rustinpeace run <crate-dir>` reads `Cargo.toml` name/version and `src/main.rs`.
Modules are flattened to unique names before checking; visibility (`pub`) is accepted but not enforced.
External crates (`[dependencies]` in Cargo.toml) are rejected with a clear message.

Not supported (a non-exhaustive list, ironically): lifetime *checking* (lifetimes are parsed
and erased), slice *views* (slicing copies into a new `Vec`/`str`; `&[T]`/`&mut [T]`
references alias the original array/Vec but cannot be produced by slicing or from arrays with
`&arr[a..b]`), array repeat counts that are not integer literals or `const` names,
`let-else`, refutable `let` patterns, struct update
syntax, positional index arguments (`{0}`), casts outside the i64/f64/bool/char table, and any macro
that isn't one of the eleven above.
`?` only keeps compatible error types (no `From`). `matches!` takes patterns only (no guards, as in std).

Mini-std is tiny: only `std::cmp::max`, `std::cmp::min` and `std::vec::Vec` can be imported
(or called by path); `use std::...` aliases (`as`) are supported but glob/brace aliases and
other std paths are E0432. `#[derive(...)]` knows only `Debug`, `Clone`, `Copy`, `PartialEq`, `Eq`
(no `Hash`, no `Default`, no custom derives, no manual `impl Copy`); `#[allow(...)]` suppresses the
built-in lints above (unknown lint names are accepted and ignored); other attributes are rejected.
`assert!` / `assert_eq!` / `assert_ne!` type-check like normal calls; the message must be a string literal.
Multi-error checking recovers at statement and item boundaries, so an error in one expression can produce
follow-up errors in later statements, and lex/parse errors still abort at the first one.

Generics are simplified: no function turbofish (`id::<i64>(x)` — annotate the binding or the
parameter instead; *method* turbofish such as `collect::<Vec<String>>()` works), no generic methods (`impl<T> Pair<T>` may only hold methods on
`Pair<T>` itself, and the impl must be written `impl<T> Pair<T>`), no `where` clauses,
associated types or const generics, and types are erased to Python at runtime. A
type parameter `T` is opaque: without `T: Copy` it can't be moved out of, without
`T: PartialOrd` it can't be compared, and arithmetic on `T` is rejected (E0369) —
this is deliberate. Bounds are checked where concrete types are plugged in
(construction, generic call, struct literal, method call). Inference only comes from
arguments, annotations and expected return types; if a type parameter is never
constrained the compiler asks for an annotation (E0282).

Traits are static dispatch only: no trait objects (`dyn Trait`, `Box<dyn Trait>`), no default
method bodies (a trait is a list of signatures ending in `;`, and every `impl` writes every
method), no supertraits (`trait A: B`), no associated types or consts, no generic traits or
generic trait methods, and no generic trait impls (`impl<T> Trait for Pair<T>` is rejected —
only plain structs/enums can implement traits, so `Vec`/`String`/`i64` can't either). One impl
per `(trait, type)`; a trait method must take `self` / `&self` / `&mut self`. Inherent methods
shadow trait methods; two trait methods with the same name on one type are ambiguous (E0034,
no `Trait::method` UFCS disambiguation). At runtime trait impl methods are attached as
`_rp_t...` class attributes, so the "static dispatch" genuinely is Python's dynamic lookup.

Iterator chains are lazy pull-based Python iterators (`_RpListIter`, `_RpMap`, `_RpFilter`,
`_RpTake`, `_RpSkip`, `_RpRev`, `_RpEnumerate`); `rev` materializes its input, and `split`
returns a lazy `Iter<str>` (call `.collect()` for a `Vec`). Closures capture variables by Python reference (a later
reassignment is visible to an already-created closure; `move` closures are not modelled).
`&mut &mut T` parameters are boxed and written back after the call; scalar `&mut i64` /
`&mut f64` / `&mut bool` parameters are boxed too, `&mut r` reborrows without adding a layer, and
`std::mem::replace` / `*r = value` / `*count += 1` work. Multi-file crates do not model `pub`
visibility, re-exports (`pub use`), `#[path]`, `lib.rs` crates, or external dependencies; module
items are flattened into one namespace before checking. `const` items are compile-time literals only (no `const fn`), and
`static` items are initialised once at module load. Numeric width aliases mean `x: i32` and
`x: i64` are the same type. `parse()` only targets `i64`, and `{:?}` prints a `char` like a
short string. There is no full stdlib; the mini-std is a handful of paths and vibes.

`#[derive(Copy)]` gives real value semantics at the boundaries that matter: bindings, arguments,
returns, struct-literal fields, array/`vec!` elements and pattern/`for` bindings are copied with
`_rp_cp` (which passes non-Copy values through unchanged), so mutating a copy never changes the
original. Copy types still live on the Python heap; interior references taken with `&`/`&mut`
are not copied. `#[allow(...)]` covers the five built-in lints (`unused_variables`, `unused_mut`,
`unused_imports`, `dead_code`, `unreachable_code`); warnings are printed during `check`/`run`
and count towards the `generated N warnings` summary.

## How it works

```
 examples/fib.rs
      │  rustinpeace/lexer.py      hand-written lexer (with spans)
      ▼
   tokens
      │  rustinpeace/parser.py     hand-written recursive-descent parser
      ▼
   AST  (rustinpeace/ast_nodes.py)
      │  rustinpeace/checker.py    type checker + borrow checker (facade over checker_*.py mixins)
      ▼
  typed AST
      │  rustinpeace/codegen.py    lowers everything to Python source
      ▼
 target/debug/fib.py  ──────►  CPython (the only backend that matters)
```

The generated `.py` is **self-contained**: a small runtime (`_RpSome`, `_RpOk`,
`_RpErr`, lazy iterator classes, `println!` formatting, integer division and overflow
helpers, `_rp_cp` for `Copy` values, `Vec` helpers) is embedded at
the top, so `python target/debug/fib.py` runs with nothing installed.

Try it: `python -m rustinpeace build examples/fib.rs && head -50 target/debug/fib.py`
— yes, it's Python. We know.

## Development

See [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) for architecture notes, how to
add a language feature, the honest list of limitations, and the roadmap
(v0.2.0 → v0.6.0).

## FAQ

**Is this fast?** No.
**Is it a drop-in replacement for `rustc`?** It understands `.rs` files, `target/debug/`,
`Cargo.toml` package names, and `alias rustc='python -m rustinpeace'` gets you 70% of
the way. The remaining 30% is performance.
**Why?** Because every other week someone rewrites a Python tool in Rust. We believe
in balance. 🦀 → 🐍
**Does the borrow checker actually catch bugs?** It catches the classic cases (see
`examples/`). It does not catch all of them, and it says so, which is more than most
of us do.
**Can I use this in production?** Production of what?
**Is it really written in Python?** 100% Python, stdlib only. No Rust shipped in the wheel.
**License?** MIT. See [LICENSE](LICENSE).
