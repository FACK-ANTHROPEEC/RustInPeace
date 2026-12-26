# RustInPeace

```text
██████╗  ██╗   ██╗ ███████╗ ████████╗ ██╗ ███╗   ██╗ ██████╗  ███████╗  █████╗   ██████╗ ███████╗
██╔══██╗ ██║   ██║ ██╔════╝ ╚══██╔══╝ ██║ ████╗  ██║ ██╔══██╗ ██╔════╝ ██╔══██╗ ██╔════╝ ██╔════╝
██████╔╝ ██║   ██║ ███████╗    ██║    ██║ ██╔██╗ ██║ ██████╔╝ █████╗   ███████║ ██║      █████╗
██╔══██╗ ██║   ██║ ╚════██║    ██║    ██║ ██║╚██╗██║ ██╔═══╝  ██╔══╝   ██╔══██║ ██║      ██╔══╝
██║  ██║ ╚██████╔╝ ███████║    ██║    ██║ ██║ ╚████║ ██║      ███████╗ ██║  ██║ ╚██████╗ ███████╗
╚═╝  ╚═╝  ╚═════╝  ╚══════╝    ╚═╝    ╚═╝ ╚═╝  ╚═══╝ ╚═╝      ╚══════╝ ╚═╝  ╚═╝  ╚═════╝ ╚══════╝
```

> **Rust, rewritten in Python.** 
> **RustInPython.** 

![blazingly slow](https://img.shields.io/badge/blazingly%20slow-%F0%9F%90%A2-yellow)
![written in](https://img.shields.io/badge/written%20in-100%25%20Python-ffd43b)
![dependencies](https://img.shields.io/badge/dependencies-stdlib%20only-brightgreen)
![tests](https://img.shields.io/badge/tests-390%2B%20passing-brightgreen)
![license](https://img.shields.io/badge/license-MIT-lightgrey)

## Benchmarks

Every other week someone rewrites a Python tool in Rust. This is the opposite.

Median of 5 runs via `python benchmarks/bench.py` (`rustc 1.98.1 -O` vs CPython 3.13.14 backend, Windows 10 AMD64):

| Implementation | fib(32) | hello world | loop 2M | string 20k |
|---|---|---|---|---|
| `rustc -O` | 0.0320 s | 0.0227 s | 0.0227 s | 0.0231 s |
| `rustinpeace` (CPython backend) | 1.7723 s | 0.5088 s | 0.9113 s | 0.5129 s |
| **Slowdown** | **55x** | **22x** | **40x** | **22x** |

Compile time for small programs is ~0.001 s — largely because we are not doing very much. Default mode executes overflow-checked `i64` helpers matching Rust's dev profile, which made tight loops measurably slower. We consider that a feature.

## Overview

`rustinpeace` is a pure-Python, zero-dependency compiler for a substantial subset of Rust. It implements a complete toolchain — lexer, recursive-descent parser, declarative `macro_rules!` expander, structured type IR with Hindley–Milner-style local inference, borrow checker, code generator, embedded Python runtime, and `rustc`-style diagnostics — and lowers Rust source files into standalone executable Python scripts.

Every module in `rustinpeace/` uses only the Python standard library (~18k lines of compiler code plus ~5.5k lines of tests). It is not a full replacement for `rustc`, `std`, or `Cargo`, but it genuinely type-checks, borrow-checks, macro-expands, and runs unmodified external Rust programs.

## Quick Start

```bash
git clone https://github.com/FACK-ANTHROPEEC/RustInPeace.git
cd RustInPeace

# Type-check and borrow-check
python -m rustinpeace check examples/fib.rs

# Compile to a standalone Python script (target/debug/fib.py)
python -m rustinpeace build examples/fib.rs

# Compile and run
python -m rustinpeace run examples/fib.rs

# Run a multi-file Cargo-style directory (reads Cargo.toml + src/main.rs)
python -m rustinpeace run path/to/crate/

# Run the test suite (390+ tests, stdlib unittest)
python -m unittest discover -s tests
```

Optional editable install (`rustinpeace` CLI entrypoint):

```bash
pip install -e .
```

### CLI Reference

```text
python -m rustinpeace check <file.rs>                 # type-check + borrow-check
python -m rustinpeace check --error-format json <f>  # machine-readable JSON diagnostics
python -m rustinpeace build <file.rs>                 # emit target/debug/<name>.py (yes, it's Python)
python -m rustinpeace run <file.rs> [-- args...]      # build and execute on CPython
python -m rustinpeace run -O <file.rs>                # run with CPython -OO ("optimizations")
python -m rustinpeace --emit tokens <file.rs>         # dump lexer token stream
python -m rustinpeace --emit ast <file.rs>            # dump parsed AST
python -m rustinpeace --explain E0382                 # print explanation for an error code
python -m rustinpeace --version                       # print compiler version
```

## Architecture

```text
input.rs
  │  rustinpeace/macro_expand.py   declarative macro_rules! preprocessor (fast-path skipped when absent)
  ▼
  │  rustinpeace/lexer.py          hand-written lexer with source spans
  ▼
tokens
  │  rustinpeace/parser.py         recursive-descent parser (generics, traits, patterns, macros)
  ▼
AST (rustinpeace/ast_nodes.py)
  │  rustinpeace/modules.py        multi-file Cargo/mod loader and path flattening
  │  rustinpeace/types.py          immutable frozen Type IR + unification engine (InferCtx)
  │  rustinpeace/checker.py        facade over checker_collect / _types / _stmt / _expr / _call / _borrow / _pattern
  ▼
typed AST
  │  rustinpeace/codegen.py        Python source backend
  │  rustinpeace/runtime_source.py embedded pure-stdlib runtime
  ▼
target/debug/<name>.py  ──►  CPython
```

Errors and warnings are rendered by `rustinpeace/diagnostics.py` with aligned source gutters, multi-line spans, tab/Unicode display-width handling, `note:`/`help:` suggestions, structured `to_dict()` JSON output, and an `EXPLANATIONS` index covering all 60 emitted `E0xxx` error codes.

## Key Capabilities

### Language & Type System
- **Structured Type IR (`types.py`)**: immutable dataclasses covering primitives, unit `()`, never `!`, wildcards `_`, inference vars `?k`, generic params, references (`&T`, `&mut T`), tuples, arrays `[T; N]`, slices `[T]`, named generics, associated types (`Self::Item`, `<T as Trait>::Item`), and function types `fn(...) -> R`, bridged to the checker's `InferCtx` with occurs check and cycle-safe resolution.
- **Functions, generics, traits**: `fn`, function items as values, generic structs/enums/impls, `where` clauses, trait definitions with associated types (`type Item;`), default method bodies, supertraits (`trait A: B`), generic trait impls (`impl<T> Trait for Type<T>`), and `dyn Trait` trait objects (`Box<dyn Trait>`, `&dyn Trait`, arguments/returns, supertrait method lookup) with object-safety checks (`E0038`, `E0191`, `E0405`). Missing/extraneous methods and associated types are reported as `E0046`, `E0407`, `E0437`, `E0053`, `E0119`, `E0034`.
- **Closures as values**: `|x| ...`, `|(a, b)|`, `|&x|`, `move |...|`; closure bodies infer `Fn`/`FnMut`/`FnOnce` (calling a `mut`-capturing closure through a shared binding is `E0596`, calling a `move`-out closure twice is `E0382`), `F: Fn(A) -> B` / `FnMut` / `FnOnce` bounds drive inference for closure arguments, and `move` snapshots captured values.
- **Control flow & patterns**: `if` / `else`, `if let`, `while`, `while let`, `loop`, `break`/`continue`/`return` as expressions, `for` over ranges/slices/arrays/iterators/maps/sets, `match` with nested patterns, or-patterns, `@` bindings, guards, and witness-based exhaustiveness checking (`E0004`) over bools, tuples, `Option`, `Result`, and enums (nested constructors included; guards never count).
- **Ownership, borrows & lifetimes**: flow-sensitive move tracking (including loop two-pass detection), NLL-lite last-use borrow expiry with shadowing/self-shadow/cross-shadow precision, `E0382`, `E0499`, `E0502`, `E0505`, `E0506`, `E0507`, `E0515`, `E0594`, `E0596`, and dangling-reference detection (`E0597`). Slicing produces real views (`v[a..b]`, `&mut v[..]`, `split_at_mut`) that write back to the source; lifetimes (`'a`, `Holder<'a>`, `impl<'a> ...`) are parsed and erased.
- **`Drop` and destructors**: `impl Drop for T { fn drop(&mut self) }` runs at scope exit in reverse declaration order, on `break`/`continue` and early returns; `std::mem::drop(v)` drops eagerly, and explicit drop calls / use-after-drop are rejected (`E0040`, `E0382`).
- **Visibility & modules**: `pub`, `pub(crate)`, `pub(super)`, `pub(self)`, `pub(in path)` on items, struct fields and modules; `pub use` re-exports; private access is `E0603` / `E0616` / `E0451` / `E0624` / `E0364`, enforced across multi-file Cargo-style `mod` trees.
- **`const` evaluation, casts and `?`**: `const` items evaluate integer/float/string/bool expressions over literals and other consts (including array lengths); `?` applies `From` conversions (`impl From<A> for B`) when bubbling errors.
- **UTF-8 strings & `char`**: `str::len()`/slicing use byte offsets, `char` is a Unicode scalar value (`chars()`, `char_indices()`, `as_bytes()`, `bytes()`), slicing at a non-char boundary panics like `rustc`, and out-of-range byte indices panic instead of silently truncating.
- **Attributes & lints**: generic `#[name]`, `#[name(...)]`, `#[name = "..."]` parsing; `#[derive(Debug, Clone, Copy, PartialEq, Eq)]` with real `Copy` value semantics (`E0204` on non-Copy fields); working `#[allow(...)]` lints for unused variables, unused `mut`, unused imports, dead code, and unreachable code.
- **Declarative macros**: `macro_rules!` parsing and token-level expansion supporting `expr`/`ident`/`ty`/`literal`/`stmt`/`block`/`pat`/`tt` fragments, `$(...)*`/`+`/`?` repetitions with separators, multi-arm dispatch, nested delimiters, gensym hygiene (`__rip_m{id}_{name}`), and recursion limits. Built-in macros: `println!`, `print!`, `eprintln!`, `eprint!`, `format!`, `write!`, `writeln!`, `vec!`, `assert!`, `assert_eq!`, `assert_ne!`, `panic!`, `unreachable!`, `matches!`, and legacy `try!`.
- **Standard library subset & runtime**:
  - Collections: `Vec<T>` (`push`, `pop`, `dedup`, `drain`, `extend`, `sort_unstable`, `sort_unstable_by_key`, `split_at_mut`, `from`), `HashMap<K, V>`, `BTreeMap<K, V>` (sorted iteration, `Entry` API with `or_insert`/`or_insert_with`/`and_modify` returning synced mutable ref boxes), and `HashSet<T>` (`new`, `insert`, `contains`, `FromIterator`, `IntoIterator`).
  - Iterators: lazy pull-based `map`, `filter`, `filter_map`, `chain`, `zip`, `scan`, `fold`, `enumerate`, `take`, `skip`, `rev`, `all`, `any`, `last`, `eq`, `for_each`, `nth`, `sum`, `count`, `collect` (with `FromIterator` and turbofish).
  - Strings & chars: `String`, `str`, `char` (with Rust-style `{:?}` debug formatting via `_RpChar`), `is_alphabetic`/`is_alphanumeric`/`is_numeric`/`is_uppercase`/`is_lowercase`, `as_bytes`/`bytes`, general `str::parse::<T>()` via bounds-checked `_rp_parse_int`.
  - I/O, env & process: `std::io::{stdin, stdout, stderr, Read, Write, Error}` (real `_RpIoError` with `raw_os_error()`), `std::fs::File` (`open`, `read_to_end`, `read_to_string`), `std::env::{args, args_os}`, `std::process::exit`, `std::mem::{replace, drop}`, `Option`/`Result` combinators (`ok_or`, `unwrap_or_else`, `expect`, `?`).
  - Checked arithmetic: `i64` `+ - * / % -x` overflow checks that panic in default mode and wrap under `run -O`; default integer literals infer `i32` with hint propagation like rustc.

### Real-World Verification

- **Differential parity (`tests/parity/`, `tools/parity.py`)**: 44 focused cases covering the Rust-ness checklist (closures, traits/`dyn`, visibility, `Drop`, slices, lifetimes, `?`/`From`, UTF-8, const eval, exhaustiveness) are compiled and run through both `rustc` and `rustinpeace`; stdout, exit codes, panic text and error codes must match. `golden.json` is recorded from real `rustc`, so CI without rustc still checks all 44.
- **Corpus (`corpus/`)**: unmodified external Rust programs (Benchmarks Game `nbody.rs` and 14 Rosetta Code programs) verified against `rustc` output. See [corpus/README.md](corpus/README.md).
- **Additional real programs**: `tests/test_real_programs.py` covers 5 end-to-end utilities written from scratch (character frequency counter with `BTreeMap::entry`, deduplicate-and-sort pipeline with `HashSet<_>`, enum/match arithmetic evaluator, text stats processor, and ASCII Caesar shift).
- **Expanded candidate probes (`target/candidates/`)**: `palindrome-detection-1.rs` matches `rustc` byte-for-byte across ASCII, CJK, Cyrillic, and Hangul; `remove-duplicate-elements.rs`, `letter-frequency.rs`, `caesar-cipher.rs`, and `flatten-a-list.rs` compile and run end-to-end.

## Diagnostics Example

The borrow checker still runs and enforces ownership rules, even though CPython's garbage collector has zero need for it:

```text
$ python -m rustinpeace check examples/ownership_fail.rs
   Checking ownership_fail v0.1.0
error[E0382]: use of moved value: `s`
 --> examples/ownership_fail.rs:4:13
  |
 4 |     let t = s;
   |             - value moved here
 5 |     println!("{}", s);
   |                    ^ value used here after move
  |
  = note: move occurs because `s` has type `String`, which does not implement the `Copy` trait
  = help: consider cloning the value if the performance cost is acceptable: `...clone()`
```

Pass `--error-format json` to emit structured diagnostic arrays for tooling and editor integration.

## Current Limitations

- **Lifetimes are parsed and erased, not fully checked**: `'a` parameters, `Holder<'a>`, `impl<'a> ...` are accepted and erased, and a block returning a reference to one of its own locals is rejected with `E0597`. There is no full region inference (no `E0716` temporary dropped while borrowed, no `'static` outlives analysis, no cross-function borrow signatures), and field-level partial moves are not modeled.
- **Borrow checking is NLL-lite**: overlapping shared/mutable borrows, double mutable borrows, moves out of borrowed values and assignment while borrowed are caught (`E0499`, `E0502`, `E0505`, `E0506`). A plain read through an indexed place while the same variable is mutably borrowed (`let r = &mut v; let x = v[0]; r.push(1);`) is not flagged; use-after-move through loops is a conservative two-pass approximation.
- **No `async`/`.await`, `const fn`, `unsafe` pointer semantics, threads, or external crates**: `unsafe { ... }` disables move/borrow checks inside the block; `unsafe fn` and raw-pointer deref are not supported. No `std` ecosystem, no `proc_macro` / custom derives, and `[dependencies]` in `Cargo.toml` are rejected with a clear error. Cargo-style `mod` trees work, but `lib.rs` library crates are not modeled.
- **Trait objects and dispatch**: `dyn Trait` / `Box<dyn Trait>` support method calls, supertrait method lookup and object-safety checks (`E0038` for `Self` in signatures / non-object-safe methods, `E0191` for associated types). There are no associated types/consts on `dyn Trait`, no trait upcasting coercions beyond method lookup, no UFCS disambiguation (`<T as Trait>::m` is not callable), and dynamic dispatch runs through Python attributes at runtime.
- **Const generics and advanced const eval**: `const` expressions cover integer/float/bool/string arithmetic and references to other consts (including array lengths); there are no const generics (`struct S<const N: usize>`), no `const fn` evaluation, and array repeat counts must be literals or const names.
- **Closures**: `Fn`/`FnMut`/`FnOnce` inference, `move` capture and `Fn`-bound argument inference are implemented; closures still cannot be stored in struct fields or returned from functions, and non-`move` closures capture by Python late-binding reference (nothing tracks borrows captured by a closure).
- **Small syntax gaps**: unit structs must be written `struct X {}` (not `struct X;`), uninitialized `let x;` declarations are rejected, and generic function turbofish (`fn::<T>()`) is not parsed (method turbofish such as `collect::<Vec<_>>()` works).
- **Python backend**: generated code runs under CPython with garbage collection rather than native machine code. `Drop` is implemented as explicit calls at scope exit / `mem::drop`, not tied to refcounting, and `run -O` merely passes `-OO` to CPython.

## Repository Layout

| Path | Description |
|---|---|
| `rustinpeace/` | Compiler package (22 modules, ~18k lines, stdlib only) |
| `tests/` | Unit, borrow, parser, macro, HIR, CFG, trait, runtime, CLI, parity and corpus tests (17 files, 390+ tests, plus 44 rustc-parity cases) |
| `corpus/` | Unmodified real-world Rust programs checked against `rustc` |
| `examples/` | Small demonstration and diagnostic examples |
| `benchmarks/` | Benchmark runner comparing against `rustc -O` |
| `tools/` | Differential parity runner (`parity.py`) comparing compiler output with real `rustc` |
| `docs/` | Architecture and development notes ([docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)) |

## FAQ

**Is this fast?** Yes.

**Why?** Because every other week someone rewrites something in Rust. We believe in balance.

**Is it really written in Python?** 100% Python, stdlib only. Zero Rust shipped in the package.

**Can I use this in production?** You can run `python target/debug/fib.py` anywhere CPython runs. Whether you should is between you and your team.

## License

MIT. See [LICENSE](LICENSE).
