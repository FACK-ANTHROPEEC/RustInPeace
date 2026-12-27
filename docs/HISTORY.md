# Earlier RustInPeace milestones

These are the original implementation notes through the v0.9.0 roadmap.
Version numbers, test counts and limitations below describe those milestones.
See the [current development guide](DEVELOPMENT.md) and
[compatibility notes](COMPATIBILITY.md) for the working tree.

## v0.2.0 — Language foundations (P0) — implemented

All six items are done: examples `if_let.rs`, `question_mark.rs`, `match_enhance.rs`,
`tuples.rs`, `value_positions.rs`; tests in `tests/test_rustinpeace.py`; README lists updated.


| # | Item | Scope | Acceptance |
|---|------|-------|------------|
| 1 ✅ | `if let` / `while let` | `if let Some(x) = opt { … } else { … }`, `while let Some(x) = v.pop()`; pattern bindings participate in checking | example runs; non-match takes `else`; exhaustiveness/type errors still caught |
| 2 ✅ | `?` operator | in functions returning `Result`/`Option`, `expr?` early-returns `Err`/`None` | `examples/question_mark.rs` runs; using `?` in a non-Result/Option fn is a compile error |
| 3 ✅ | Block / if / match in any value position | drop the "if-as-value needs single-expression branches" and "match-as-value only at fn tail" restrictions; lower through helpers/temporaries | the three old restriction errors disappear from the suite; no regressions |
| 4 ✅ | `match` enhancements | guards (`pat if cond =>`), `|` or-patterns, `@` bindings, nested patterns (`Some(Some(x))`) | new example passes; exhaustiveness still accurate |
| 5 ✅ | Tuples, unit, destructuring `let` | `(i64, String)` type, `let (a, b) = pair;`, tuple returns, `()` value | `fn divmod(a, b) -> (i64, i64)` example runs |
| 6 ✅ | Flow-analysis gaps | missing-return analysis, moves inside loops flow back, `match` scrutinee / `String +` move semantics | previously-missed programs now fail with E0308 / E0382 |

## v0.3.0 — Rust-y features (P1) — all six items (7–12) done

Item 7: generics — generic fns (`fn id<T>`, `fn largest<T: Copy + PartialOrd>`),
generic structs (`struct Pair<T>`) and enums (`enum List<T>`, `enum Either<L, R>`),
generic impls (`impl<T> Pair<T>` with bounds inherited from the type declaration),
`Self`, inference from arguments/annotations/return hints, and the five builtin
bounds `Copy`, `Clone`, `PartialOrd`, `Ord`, `Eq` checked at use sites.
`examples/generics.rs`.

Item 8: traits — `trait Name { fn m(&self) -> T; ... }` declarations,
`impl Trait for Type` (signature/method-set validation: E0046, E0407, E0053,
E0119), `T: Trait` bounds (combined with builtin bounds), static dispatch from
generic fns/impls (`shape.area()` on `T: Area`), concrete trait-method calls,
and trait bounds on generic structs. `examples/traits.rs` is a trait-flavoured
rewrite of `enum_match.rs` (Circle / Rect / Empty structs implementing `Area`).

Item 9: `examples/nll.rs`; tests cover last-use acceptance, unused-borrow acceptance,
`borrow_fail.rs` still rejected, and `let s = r;` carrying the borrow.

Item 10: closures (`|x| x * 2`, typed, pattern params, block bodies, `|| ...`,
`fn(...)->...` types) and lazy iterator adapters (`map`, `filter`, `enumerate`,
`sum`, `collect`, `count`, `take`, `skip`, `rev`) on `Iter<T>` / `Chars`, plus
`for (i, x) in ...` destructuring. `examples/iterators.rs`.

Item 11: slicing — `v[1..3]`, `&v[..]`, open-ended/inclusive ranges inside
`[...]`, `&s[1..3]` (character indices), bounds-checked single indexing and
assignment. `examples/slicing.rs`; out-of-bounds cases panic with exit code 101.

Item 12: `char` literals/types, String methods (`trim`, `to_uppercase`, `to_lowercase`,
`contains`, `starts_with`, `ends_with`, `split`, `replace`, `push(char)`, `parse`), and
inline format captures. `examples/strings.rs`; format parsing lives in
`checker_types.parse_format` (re-exported by `checker.py`) and is shared with codegen.


| # | Item | Scope | Acceptance |
|---|------|-------|------------|
| 7 ✅ | Generics | generic fns, `struct Pair<T>`, payload-carrying enums with type params, simple bounds (`T: Copy`) via type variables in the checker | `examples/generics.rs` runs; mismatches report E0308 |
| 8 ✅ | Traits | `trait` decl, `impl Trait for Type`, `T: Trait` bounds, static dispatch | a trait-flavoured rewrite of `enum_match` runs |
| 9 ✅ | NLL-lite borrow checking | a borrow ends at its last use: record use positions, compare live ranges at conflict points | `let r = &v; println!("{}", r); v.push(1);` now compiles; `borrow_fail.rs` still rejected |
| 10 ✅ | Closures + iterator adapters | `|x| x * 2`, `.map().filter().sum().collect()`, `.enumerate()`, `(i, x)` destructuring | `examples/iterators.rs` runs |
| 11 ✅ | Slicing | `v[1..3]`, `&v[..]`, simplified `&s[1..3]` | example runs; out-of-bounds panics with a Rust-ish message |
| 12 ✅ | `char` + String methods | `'a'` literals, `trim/split/contains/starts_with/parse/to_uppercase`, inline format captures `{x}` | char + string-method examples pass |

## v0.4.0 — Diagnostics & polish (P2) — implemented

Item 13: `#[derive(Debug, Clone, PartialEq)]` / `Eq` and ignored `#[allow(...)]`
(`examples/derive.rs`; generated `__eq__`, Clone gating, derive error tests).
Item 14: `assert!` / `assert_eq!` with format messages and readable panics
(`examples/asserts.rs`). Item 15: `use` declarations + mini-std
`std::cmp::max/min` and `Vec::from` (`examples/mini_std.rs`).
Item 16: multiple diagnostics per run with abort summary (`examples/multi_error.rs`).
Item 17: `run -O` passes `-OO` to CPython; `benchmarks/bench.py` now measures
fib(32), hello world, a 2M loop and 20k string pushes.
Item 18: `--emit tokens` / `--emit ast` dumps (also `check --emit ...`).

| # | Item | Scope | Acceptance |
|---|------|-------|------------|
| 13 ✅ | `#[derive(…)]` | parse `#[derive(Debug, Clone, PartialEq)]` (auto `__repr__`/`__eq__`); ignore `#[allow(…)]` | structs work with `{:?}` and `==` without hand-written impls |
| 14 ✅ | `assert!` / `assert_eq!` | macros + panic message showing both sides, exit code 101 | failing-assert example prints a readable message |
| 15 ✅ | Mini-std + `use` | `use …;` stops being an error; `std::cmp::max/min`, `Vec::from` | `use std::cmp::max;` works |
| 16 ✅ | Multiple errors per run | collect all diagnostics in `checker`, sort by line, end with `aborting due to N previous errors` | a file with 3 bugs prints all 3 |
| 17 ✅ | `-O` joke + wider benchmark | `rustinpeace run -O` (calls CPython with `-OO`, "removes docstrings, can't get slower"); bench adds hello / loop / string cases | README table refreshed with real numbers |
| 18 ✅ | `--emit` debug switch | `--emit tokens`, `--emit ast` | `fib.rs` token stream / AST dumps |

## Release & outreach (P3) — done (tagged `v0.4.0`)

| # | Item | Scope | Acceptance |
|---|------|-------|------------|
| 19 ✅ | CI + release | GitHub Actions: unittest + bench; tag `v0.2.0`, `v0.4.0` with Release Notes ("what we did not optimize") | Actions green |
| 20 ✅ | Sharing material | terminal screenshot/GIF in README (`docs/demo.svg`), `docs/rust-python-cheatsheet.md` mapping, ASCII banner | repo front page has visuals |

Notes: `v0.2.0`, `v0.3.0` and `v0.4.0` are tagged and released (`v0.3.0` is
back-tagged at `f13f392`; its items 7–12 are also summarised in the `v0.4.0`
notes). CI runs `unittest` (Python 3.10 + 3.13) and a `fib.rs` smoke run on every push.

## v0.5.0 — Rust-ness hardening (P4) — implemented

The "does it actually feel like Rust?" pass: modern panics with locations, real `i64`
with overflow checks and release wrapping, `as` casts, compiler warnings with working
`#[allow(...)]`, lazy iterators + a built-in `Iterator` trait, fixed-size arrays,
`#[derive(Copy)]` value semantics, `matches!`, `assert_ne!` and `eprintln!`.

| # | Item | Scope | Acceptance |
|---|------|-------|------------|
| 21 ✅ | Modern panic | `_rp_panic(msg, loc)` prints `thread 'main' panicked at file:line:col:` + note; `RUST_BACKTRACE=1` prints a pretend backtrace; every runtime panic site passes `loc`; `panic!()`/`unreachable!()` default messages; exit 101 | `examples/panic`-style tests assert file:line and backtrace note; `RUST_BACKTRACE` env test |
| 22 ✅ | Real `i64` + `as` | literal range check (E0308-style compile error), overflow checks on `+ - * / % -x` (panic in dev, wrap under `run -O` via `RUSTINPEACE_RELEASE`), `Cast` AST node + `as` casts (`f64→i64` via `_rp_f2i`, `bool`/`char→i64`, `i64→f64`, identity), E0054/E0605 for invalid casts | tests: out-of-range literal, `x + 1` overflow panic, `-O` wraps to `-9223372036854775808`, cast output and errors |
| 23 ✅ | Warnings + `#[allow]` | `Warning` diagnostics, `render_warning`, CLI warning summary `generated N warnings`; lints `unused_variables`, `unused_mut`, `unused_imports`, `dead_code`, `unreachable_code`; `#[allow(...)]` works incl. `unused`/`warnings`/`all` | `test_warnings_and_allow` checks all five lints, suppression, and CLI summary |
| 24 ✅ | Lazy iterators + `Iterator` trait | pull-based `_RpListIter/_RpChars/_RpMap/_RpFilter/_RpEnumerate/_RpTake/_RpSkip/_RpRev`, `_rp_iter/_rp_next/_rp_sum/_rp_collect`; built-in `Iterator` signature in `Checker.traits`; `impl Iterator for T` records `iter_items`, `for`/`.next()`/adapters work, codegen bridges `__iter__`/`__next__` | `examples/iter_trait.rs` (`manual next`, `mapped`, `for total`, `evens`, `count`) |
| 25 ✅ | Arrays + macro fill-in | `[T; N]` types (nested), `ArrayLit` `[a, b]` / `[v; n]` (Copy + literal count), indexing/assignment, `len/is_empty/iter/into_iter/clone`, `for x in arr`, E0277 repeat bound, E0435 non-const count; `matches!(expr, pat)` (E0061 arity, pattern type checks); `assert_ne!`, `eprintln!`, `eprint!` | `examples/arrays.rs`; `test_array_errors_and_runtime_bounds`, `test_matches_macro`, `test_assert_ne_assert_msg_and_eprintln` |
| 26 ✅ | `Copy` derive semantics | parser `Copy` ⇒ `Clone`; `_validate_derives` E0204; `_is_copy_deep` arrays; codegen `_rp_copy` marker, `CodeGen.needs_cp`/`gen_typed_value`, runtime `_rp_cp`; copies at let/assign/args/returns/struct fields/array+vec elements/pattern+for bindings/by-value method receivers | `examples/copy_semantics.rs` proves mutating a copy never changes the original (structs, enums, arrays, functions, loops) |
| 27 ✅ | Tests, docs, bench | new examples + tests (140 total), README/DEVELOPMENT/cheatsheet refresh, benchmark re-run | `unittest` green; bench table updated from real numbers |

## v0.6.0 — Real-world Rust (in progress)

Direction: stop growing the subset from our own wish list; take unmodified programs
from outside the repo and make them compile and match `rustc` byte-for-byte.

- `corpus/benchmarks-game/nbody.rs` (Benchmarks Game n-body, Rust #1, unmodified):
  compiles and matches `rustc 1.98.1` output for default / `5000` / invalid arg.
  Added along the way: `const`/`static`, numeric width aliases, erased lifetimes,
  `&[T]`/`&mut [T]` slice references, `&mut &mut T` box + write-back + `*r = v`,
  `std::mem::replace`, `std::env::args_os()` chain, `split_at_mut`, `iter_mut`,
  iterator `clone()`, `f64` methods, compound assignment, `break`/`return` as
  expressions, lexer `+=` tokens.
- Multi-file/Cargo (`modules.py`): `mod name;` loads `name.rs` / `name/mod.rs` relative to the
  declaring file (nested `mod` included), inline `mod name { ... }` works; `use crate::/self::/super::`,
  aliases and globs are resolved; every module item is flattened to `_rpmod_<path>__<name>` with
  references, types, struct literals and enum variant paths rewritten. Cargo directory entry
  (`src/main.rs`) names the build from `Cargo.toml`; declared `[dependencies]` are rejected with a
  clear "external crates are not supported" error. Visibility (`pub`, `pub(crate/super/self/in)`,
  private items/fields/methods) and `pub use` re-exports are enforced; `lib.rs` crates are
  still not modelled. `Span.file` + source maps give per-file diagnostics.
- Rosetta Code guests (`corpus/rosettacode/`, from `acmeism/RosettaCodeData`):
  `sieve-of-eratosthenes.rs`, `100-doors.rs`, `n-queens-problem.rs` all compile unmodified
  and match `rustc 1.98.1`. Added along the way: pattern references (`&pat`, `|&x|`,
  `for (i, &is_open)`), `filter_map`, method turbofish (`collect::<Vec<String>>()` checked
  against the inferred type), `Vec<String>::join`, const names as array repeat counts,
  scalar `&mut i64` / `&mut f64` / `&mut bool` boxed values + write-back, reborrow `&mut r`
  coercion in calls, `*count += 1`, nested array index assignment.
- Second Rosetta batch: `string-case.rs`, `towers-of-hanoi.rs`, `sum-of-squares.rs`,
  `count-occurrences-of-a-substring.rs`, `read-entire-file.rs` all compile unmodified and
  match `rustc 1.98.1`. Added: `Iterator::fold`, `str::matches` (lazy `Iter<str>`), trailing-dot
  float literals (`0.`), Rust `f64` `Display` (`0` instead of `0.0`; exponent-expanded otherwise),
  `std::fs::File` / `std::io::Read` mini-std imports, `File::open`, `read_to_end(&mut Vec<u8>)`,
  `String::from_utf8`.
- Third Rosetta batch: `run-length-encoding.rs`, `look-and-say-sequence.rs`, `tokenize-a-string.rs`,
  `happy-numbers.rs`, `sum-digits-of-an-integer.rs` compile unmodified and
  match `rustc 1.98.1`. Added: numeric literal suffixes (`0usize`, `1u8`, `2.5f64`), tuple field access
  (`x.1`), match ergonomics through `&mut` references (tuple destructuring binds `&mut` fields),
  `Vec::new()` deferred element type, `[T]` slice indexing/iteration (`&seq[1..]`), `for x in &slice`,
  `String::new`, `str::repeat`, `char::is_ascii_digit` / `to_digit`, `Option::expect`,
  `Iterator::chain` / `scan` / `std::iter::once`, `.map(Some)`, `collect()` into `String`,
  `split(...)` returning a lazy `Iter<str>` (`Vec<&str>::join` works too), `where` clauses and
  `Display` / `Fn(...)->...` bounds, function items as values, lazy range expressions (`(1..)`),
  tuple structs, and `type Item = ...` / `Self::Item` in trait impls.
- **Wave 1–9 hardening highlights** (`69e8b5c`, 340/340 tests passing):
  - **Type IR & inference (`types.py`)**: frozen `Type` hierarchy + `InferCtx` with occurs check and cycle-safe resolution; automatic unification on `BTreeMap`/`HashMap`/`HashSet`/`Entry` methods and `let` wildcard annotations (`HashSet<_>`, `&mut [_]`).
  - **Standard I/O & error model**: real `_RpIoError` (`io::Error` with `raw_os_error()`), `io::Result<T>` -> `Result<T, io::Error>`, `Stdout`/`Stderr`/`File` `.flush()`, `File::read_to_string`, `Stdin::read_line`, `write!`/`writeln!`, `try!` desugaring, `env::args()` returning `Iter<String>`, `process::exit(code)` diverging as `!`.
  - **Semantics & fidelity**: `E0601` missing `fn main()` (with `require_main=False` for library snippets), IEEE 754 float div/mod by zero (`_rp_fdiv`/`_rp_fmod`), UTF-8 byte `str::len()`, `for x in &mut v` writeback (`try/finally`), `BTreeMap::get`, `HashMap`/`BTreeMap`/`HashSet` iteration, `str::parse` with sized target types, generic trait impl parsing/collection with `where` clauses, NLL-lite self/cross-shadow borrow fixes.
  - **Declarative macros (`macro_expand.py`)**: pure-stdlib `macro_rules!` parser/expander supporting all 8 fragment specifiers, `*`/`+`/`?` repetitions, multi-arm dispatch, recursion limits, and gensym hygiene (`__rip_m{id}_{name}`) for template-local `let` bindings — wired into `cli.py`.
  - **Diagnostics & CLI**: aligned multi-line/tab/Unicode/multi-file rendering, `to_dict()`, `--error-format json`, `--explain E0xxx`, and `EXPLANATIONS` covering all 60 emitted `E0xxx` codes.
  - **Real-world parity**: `caesar-cipher.rs` matches `rustc --edition 2015`; `palindrome-detection-1.rs` and `letter-frequency.rs` compile and run end-to-end.
- **Wave 10–14 highlights** (364+ tests passing):
  - **Wave 10**: `Box::new`/`Box::into_inner` + deref coercion, integer `wrapping_{add,sub,mul}`/`saturating_{add,sub}`, `ref`/`ref mut` binding patterns, and `#[cfg(...)]` attributes.
  - **Wave 11**: `@` subpattern bindings (`PatIdent.subpat`), `#[test]` attribute, `mem::swap`, `iter::once`/`Once<T>`, `vec::IntoIter<T>`, `IntoIterator`, and local enum glob imports (`use Enum::*;`).
  - **Wave 13**: Retired `parser.py:PRIM_ALIASES`; all 12 integer widths + `f32`/`f64` are preserved end-to-end with `IntLit.suffix`/`FloatLit.suffix`, strict width checking, real `Vec<u8>` / `u8 as char`, and `Iterator::enumerate() -> (usize, T)`.
  - **Wave 14**: Added `rustinpeace/hir.py` (`HirProgram`, `lower_to_hir`, `validate_hir`) and `Checker.build_hir()` wired into `cli.py` -> `CodeGen(program, filename=filename, hir=...)` for clean `Checker`/`CodeGen` decoupling.
- **Wave 15–16 highlights** (`v0.7.0`, 385+ tests across 15 files):
  - **Wave 15**: Added `rustinpeace/trait_resolve.py` (`ImplRecord`, `ResolvedMethod`, `TraitResolver`), `rustinpeace/cfg.py` (`build_cfg`, `liveness_analysis`, `definite_return_check`, `find_unreachable_blocks`, `may_move_errors`), `io::Error::raw_os_error() -> Option<i32>`, and receiver hint propagation on `unwrap_or`/`unwrap_or_else`/`unwrap`/`expect`.
  - **Wave 16**: Wired `Checker.build_trait_resolver()`, `hir.cfgs`, and `hir.trait_resolver` into `HirProgram`; bumped version to `0.7.0` and synced docs.
- Next corpus guests: more self-contained Rosetta Code tasks, plus multi-file test crates. The remaining Benchmarks Game
  entries need threads/`rayon`/`typed_arena`/`Box`, so they are not single-file guests yet.

## v0.9.0 — Rust-ness, the second pass (P5) — implemented

Direction: every item is "something you know Rust must do even without a reference
program", verified by differential parity against real `rustc` (`tools/parity.py`,
43 cases in `tests/parity/*.rs` with `golden.json` recorded from rustc, run by
`test_parity.py` and CI). Current status: 43/43 parity cases pass.

| # | Item | What landed | Parity cases |
|---|------|-------------|--------------|
| 1 | Integer widths & default `i32` | width-suffixed literals, hint propagation through `let`/vec/array/`Some`/match/if-let/assign/chains; unsuffixed ints default to `i32`, containers inferred from `i32` refine to the required integer type | 001–020, 041 |
| 2 | `Drop` | `impl Drop for T { fn drop(&mut self) }` lowered to explicit `_rp_drop` calls at scope exit (reverse order), `break`/`continue`/early return, `std::mem::drop`, `E0040` explicit call, use-after-drop `E0382` | 039 |
| 3 | References & lifetimes | `_RpSlice` views for `v[a..b]`/`&mut v[..]`/`split_at_mut`/`to_vec()`, `&mut [T]` arguments, lifetime params parsed & erased (`Holder<'a>`, `impl<'a> ...`), NLL cases, `E0502`/`E0499`, dangling reference `E0597` | 060–066 |
| 4 | Closures as values | `move` closures, `Fn`/`FnMut`/`FnOnce` bound parsing and inference, closure kind inference (`mut`/`once`), `E0596` mut closure via shared binding, `E0382` calling a once closure twice | 041–044 |
| 5 | Exhaustiveness | pattern-matrix witness construction over bools/unit/tuples/`Option`/`Result`/enums incl. nested constructors and or-patterns; guards never count; `E0004` names the missing witness | 037–038 |
| 6 | Traits, full form | default method bodies, supertraits (`trait A: B`), `impl` inherits defaults, missing required methods `E0046`, unimplemented supertrait `E0277`, `dyn Trait`/`Box<dyn Trait>` dispatch with object-safety checks `E0038`/`E0191` | 055–059 |
| 7 | Visibility | `pub`/`pub(crate/super/self/in path)` on items, fields, modules; `pub use` re-exports (`E0364`); privacy errors `E0603`, `E0616`, `E0451`, `E0624` across `mod` trees | 050–054 |
| 8 | `?` with `From` | `?` converts the error via `impl From<A> for B` before returning `Err` | 030–031 |
| 9 | UTF-8 bytes & `char` | byte-based `str::len`/slicing, char-boundary panics, out-of-range panics, `char` scalar methods | 034–036 |
| 10 | `const` evaluation | arithmetic/string/bool const expressions over literals and other consts, usable as array lengths | 032 |

Diagnostics: 60 `E0xxx` codes in `EXPLANATIONS` (all emitted codes covered by
`test_diagnostics_cli.test_explanations_cover_all_emitted_codes`).

Explicitly refused (with a clear compile error rather than a Python traceback):
threads, `async`/`.await`, `extern crate` dependencies, proc macros / custom derives,
`unsafe fn` and raw-pointer semantics, const generics / `const fn`, generic methods
and generic traits, `trait` associated consts, UFCS (`Trait::method`), unit structs
written `struct X;` (use `struct X {}`), uninitialized `let x;`.
