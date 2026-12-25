# RustInPeace — Development Guide & Roadmap

This is the developer-facing document: how the compiler is put together, how to add a
language feature to it, what it deliberately does *not* do yet, and the ordered
plan for expanding it toward the full language.

Status line: `rustinpeace 0.7.0` — Rust subset → Python source → CPython.
Everything here is stdlib-only Python. The v0.2.0 (P0), v0.3.0 (P1) and v0.4.0 (P2) roadmap items,
the release/outreach work, and the v0.5.0 "Rust-ness hardening" items are implemented, and CI runs
the suite on every push.

---

## 1. Getting started

Requirements: Python 3.9+ (tested on CPython 3.13). Nothing else. `rustc` is
optional and only used by `benchmarks/bench.py` for the "slowdown" number.

```bash
git clone https://github.com/FACK-ANTHROPEEC/RustInPeace
cd RustInPeace

python -m unittest discover -s tests -v      # 385+ tests across 15 test files, ~45s on modern Python
python benchmarks/bench.py                    # fib(32)/hello/loop/string: rustc -O vs us
python -m rustinpeace run examples/fib.rs
```

No install step. `pip install -e .` only adds a `rustinpeace` console script.

## 2. Repository layout

```
rustinpeace/
  ast_nodes.py       dataclass AST nodes (every node carries a Span; expr nodes get .ty set by the checker)
  lexer.py           hand-written lexer: tokens with 1-based line/col spans
  parser.py          hand-written recursive-descent parser → AST
  checker.py         Checker facade: __init__, check() driver, lookup + shared error helpers
  checker_types.py   Var/FnInfo/Borrow records + pure type/format helpers (re-exported by checker.py)
  checker_collect.py CollectMixin: item collection (structs/enums/traits/impls/uses), bounds, unify
  checker_borrow.py  BorrowMixin: moves, borrows, snapshots, NLL-lite last-use expiry
  checker_stmt.py    StmtMixin: fns, blocks, statements, loops
  checker_pattern.py PatternMixin: pattern checking (let / for / match / if-let / while-let)
  checker_expr.py    ExprMixin: expressions, macros, closures/adapters, if/match/try, assignment
  checker_call.py    CallMixin: calls, generic inference, methods, trait dispatch, mini-std
  diagnostics.py     CompileError + Label, rustc-style render(), to_dict(), EXPLANATIONS (47 codes)
  types.py           immutable structured Type IR & InferCtx unification engine (occurs check, cycle-safe)
  hir.py             frozen HirProgram snapshot decoupling Checker from CodeGen (validate_hir, side-tables)
  trait_resolve.py   unified TraitResolver (ImplRecord, ResolvedMethod, bound & method lookup)
  cfg.py             simplified MIR-style CFG & dataflow (liveness, definite return, unreachability, may-move)
  macro_expand.py    pure-stdlib declarative `macro_rules!` pattern matcher, transcriber & hygiene gensym
  codegen.py         AST → self-contained Python source (target/debug/<name>.py)
  runtime_source.py  the runtime shim embedded at the top of every generated .py
  cli.py             check / build / run / explain, --error-format json, --explain, Cargo.toml sniffing
  modules.py         `mod` file loading + module flattening/renaming for multi-file crates
examples/            runnable .rs programs (fib, fizzbuzz, enum_match, struct_impl, vec, option_result,
                     if_let, question_mark, match_enhance, tuples, value_positions, nll, strings,
                     iterators, iter_trait (custom `impl Iterator`), slicing, arrays, copy_semantics,
                     generics, traits, derive, asserts, mini_std, bench_fib, bench_hello, bench_loop,
                     bench_string)
                     plus intentional failure cases: ownership_fail.rs (E0382), borrow_fail.rs
                     (E0502), multi_error.rs (three E0308s)
tests/               unittest suite (12 files, 340 tests): test_rustinpeace.py, test_checker_units.py,
                     test_types_ir.py, test_runtime_std.py, test_parser_upgrades.py, test_borrow_unit.py,
                     test_diagnostics_cli.py, test_macro_rules.py, test_macro_expand.py,
                     test_macro_pipeline.py, test_generic_trait_impl.py, test_real_programs.py
corpus/              real-world Rust kept unmodified (Benchmarks Game + Rosetta Code) + provenance
benchmarks/bench.py  real measurement harness (median of 5)
docs/                this file
```

## 3. The pipeline

```
source → lex() → tokens → Parser → AST → Checker → (annotated AST) → CodeGen → Python source → CPython
```

Rules that keep it simple:

- **The checker is the only place that knows about Rust semantics.** Codegen
  never re-derives types; it reads annotations the checker left on nodes:
  `expr.ty`, `call.call_kind` (`fn` / `some` / `ok` / `err` / `string_from` /
  `vec_new` / `enum_variant` / `assoc` / `method`), by-name dispatch for builtin
  methods (`len`, `push`, `unwrap`, …), plus `variant_cls` / `struct_py` maps.
- **Every diagnostic is a `CompileError`** with an optional rustc error code,
  primary/secondary `Label`s with spans, `note` and `help`. Non-fatal diagnostics are
  `Warning(CompileError)` (`is_warning=True`); `cli._compile_checked` returns
  `(python_source, warnings)`, `diagnostics.render_warning` renders them, and the CLI prints
  them before `Finished` plus a `generated N warnings` summary. `cli.py` renders errors
  with `diagnostics.render(err, source, filename)`.
- **Every runtime panic carries a source location.** Codegen passes `loc(node)` =
  `"file:line:col"` to `_rp_panic` / `_rp_index` / `_rp_unwrap` / `_rp_iadd` / `_rp_assert*` /
  `_rp_panic*` calls; `_rp_panic(msg, loc)` prints the modern rustc shape and honours
  `RUST_BACKTRACE`. `i64` arithmetic lowers to `_rp_iadd/_rp_isub/_rp_imul/_rp_ineg/_rp_idiv/_rp_imod`
  (overflow checks on unless `RUSTINPEACE_RELEASE` is set; `run -O` sets it for the child process,
  so release wraps).
- **Codegen emits readable Python** (sanitized identifiers, real `def`, `if`,
  `for`). No bytecode tricks. `target/debug/x.py` is meant to be opened and read.
- **The generated file is self-contained.** `runtime_source.RUNTIME` is prepended
  verbatim; no import of the `rustinpeace` package from generated code.
- **The checker is split by concern.** `checker.py` is a thin facade; the logic
  lives in mixins (`checker_collect`, `checker_borrow`, `checker_stmt`,
  `checker_pattern`, `checker_expr`, `checker_call`) composed into one `Checker`
  so cross-cutting state (`self.scopes`, `self.errors`, `self.borrows`, …) stays
  shared. Pure type/format helpers live in `checker_types.py` and are re-exported
  from `checker.py` for codegen. When adding a feature, put it in the mixin that
  owns that pass, not back into the facade.

### Data model quick reference (`checker_types.py` + the `checker_*.py` mixins)

- Types are plain strings: `i64`, `f64`, `bool`, `char`, `str`, `String`, `()`,
  `(T,U)` tuples (normalised, no spaces), `Vec<T>`, `[T;N]` fixed-size arrays,
  `Option<T>`, `Result<T,E>`, `&T`, `&mut T`, `Iter<T>`, `Chars`, `fn(T,U)->R` closures,
  struct/enum names, `?` for "unknown, needs a hint", and `!` for "never / diverges"
  (coerces to anything). `array_parts("[T;N]")` splits arrays (`is_array`), and
  `subst_type`/`compat`/`is_copy` understand them (`[T;N]` is Copy iff `T` is).
- `is_copy(t)` decides move semantics (refs, primitives, all-Copy tuples/arrays,
  Copy-derived structs/enums via `CollectMixin.type_is_copy` are Copy; structs, enums,
  `Vec`, `String`, non-Copy `Option`/`Result` are not). `#[derive(Copy)]` is checked by
  `_validate_derives` (E0204 if any field is not Copy; parser makes `Copy` imply `Clone`).
- `compat(expected, actual)` is deliberately loose: auto-deref refs, `str` ↔
  `String` interchangeable.
- Per-variable state: `Var(type, mutable, moved, moved_at)`; active borrows:
  `Borrow(name, kind, depth, span, holder)`. `holder` is the reference variable
  that carries the borrow (`let r = &x;` → holder `r`). At the end of each
  statement in a block, `_expire_borrows` drops borrows whose holder's last
  mention (precomputed per block by `_block_uses` / `_names_in`) is at or before
  that statement — that is NLL-lite. Copying a reference (`let s = r;`) clones
  the borrow with the new holder. Call/println argument borrows are truncated
  after the call (`_check_call`, `_check_method`, `_check_macro` wrappers), and
  block `finally` drops anything whose `depth` reached the block end.
- `if`/`else` and `if let` merge moved-state with `snapshot_moved` /
  `restore_moved` / `merge_moved`. Loops go through `_loop_two_passes`: pass 1
  runs normally, pass 2 runs with the moved-state pass 1 left behind (so
  "moved in a previous iteration" is caught) while resetting bindings that are
  fresh per iteration; after the loop the entry/body states are merged.
- Divergence (`!`): `check_block` returns `!` when the block ends in `return`,
  `break`, `panic!`/`unreachable!`, a diverging `if`/`match`/block, or a `loop`
  without `break`; `check_fn` requires a non-`()` return type to be covered by a
  tail expression or by divergence (`block_diverges` / `expr_diverges` /
  `stmt_diverges` / `has_break`).
- Patterns: `_check_pattern` returns `(refutable, coverage_keys)` and binds into
  the current scope; `_pat_moves` says whether a pattern binds by value (used to
  move the scrutinee of `match` / `if let`). Guards are checked after the
  pattern bindings and do not count towards exhaustiveness.
- Checker annotations consumed by codegen: `expr.ty`, `call.call_kind`,
  `try_expr.try_kind` (`option` / `result`), `expr.call_kind` for builtins,
  `For.elem_ty` (used for Copy-aware loop bindings), `MethodCall.recv_copy`
  (Copy value receiver for by-value `self` methods), `ArrayLit.repeat`/`items`.
  Array bounds checks reuse `_rp_index` / `_rp_set_index` (arrays are Python lists at runtime).
  Warnings are collected on `Checker.warnings` (deduped by `(category, line, col, title)`),
  with `#[allow(...)]` state on each `FnDecl` (`expand_allows`: `unused` group, `warnings`/`all`
  → `*`; `bind_var` records vars for `emit_fn_warnings`; `_warn_unused_imports` and
  `_warn_dead_code` run at the end of `check`; unreachable code is detected in `check_block`
  via `stmt_diverges`).
  Closures carry `param_types` and `ret_ty`; `call_kind` may also be
  `closure_call` (calling a variable of type `fn(...)->...`).
- Closures: parameter types come from an explicit annotation, a `fn(...)->...`
  hint (let annotation or function parameter), or the adapter element type
  (`map`/`filter`). No context and no annotation → E0282. Captured outer
  variables are read-only from inside the closure (`move_if_needed` skips
  moving outer bindings while `closure_outer` is non-empty); closures are
  lowered to nested Python `def`s emitted before the enclosing statement, so
  block bodies and value-position `if`/`match` work inside them.
- Iterator adapters (`map`, `filter`, `enumerate`, `sum`, `collect`, `count`,
  `take`, `skip`, `rev`) live in `_check_adapter` / `gen_method` and lower to **lazy**
  pull-based runtime objects (`_RpIterBase`, `_RpListIter`, `_RpMap`, `_RpFilter`,
  `_RpEnumerate`, `_RpTake`, `_RpSkip`, `_RpRev`) created by `_rp_iter`/`_rp_chars`/...;
  `.collect()` calls `_rp_collect` (a list), `.next()` calls `_rp_next` (Option).
  `Iterator` is pre-seeded in `Checker.traits`; `impl Iterator for T` with
  `fn next(&mut self) -> Option<E>` records `E` in `Checker.iter_items`, which drives
  `for x in t`, `.next()` and adapters; `gen_trait_impl` attaches `__iter__`/`__next__`
  to the generated class so Python's `for` and the runtime adapters consume it directly.
  `for (i, x) in ...` uses `For.pat` + `codegen.py_target`.
- Generics: type parameters are part of the type string (`Pair<i64>`,
  `List<i64>`, `Either<i64,String>`); `type_head` / `subst_type` split a head
  from its args and replace type variables (and `Self`). `FnDecl`,
  `StructDecl`, `EnumDecl` and `ImplBlock` carry `tparams` (`List[TypeParam]`
  with `bounds`); `ImplBlock.args` holds the parameters of `impl<T> Pair<T>`.
  `BUILTIN_BOUNDS = Copy, Clone, PartialOrd, Ord, Eq`; `satisfies_bound` checks
  type variables against `cur_tbounds` and concrete types against the hardcoded
  table, `check_tp_bounds` runs it at construction / generic call / struct
  literal / method call sites, `unify` fills in type variables from argument
  types (plus expected-return hint), and missing inference is E0282. `compat`
  compares `Head<args>` argument-wise. Generic code is erased: codegen emits
  Python classes without type parameters; `method_attr[(target, name)]` maps a
  method to a Python attribute (adding `__method` when it collides with a field
  or a reserved attribute name).
- Traits (static dispatch): `TraitDecl` holds `FnDecl` signatures with
  `body=None`; `_collect_traits` (a pre-pass in `collect`) fills
  `self.traits[trait][method] = FnInfo` (params excluding `self`, `self_kind`,
  return type). `impl Trait for Type` lives in
  `self.trait_impls[trait][target][method] = FnInfo`; `_collect_trait_impl`
  validates method sets (E0046 / E0407), receiver and argument types (E0053),
  return types (E0308), duplicate/conflicting impls (E0119) and rejects generic
  targets. Trait method calls are resolved in `_trait_method_candidates`: a type
  variable consults `cur_tbounds` → trait signatures, a concrete type consults
  `trait_impls`; multiple hits are E0034. The call node gets
  `call_kind="trait_method"` + `trait_name`, and codegen emits
  `recv.<trait_attr(trait, name)>(...)`. `trait_attr` (in `checker_types.py`,
  re-exported by `checker.py`, shared with codegen) returns `_rp_t<len>_<Trait>_<method>` — a reserved `_rp_` name
  that user fields/methods can never collide with (sanitize suffixes `_rp_`
  identifiers). `gen_trait_impl` emits each method as a class attribute under
  that name; dispatch is Python's dynamic attribute lookup. `satisfies_bound`
  treats a bound that names a declared trait as `base(ty) in trait_impls[bound]`
  (or membership in `cur_tbounds`), so `T: Area` works in fn/struct/impl bounds
  and is checked at generic call sites, struct literals and constructors.
- Attributes/derives: `parse_attrs` handles `#[derive(...)]` (Debug, Clone, Copy, PartialEq,
  Eq -> also adds PartialEq; Copy -> also adds Clone) and `#[allow(...)]` (lints are collected
  on the item and inherited by functions). Structs/enums store `derives` and `allows`.
  Codegen emits `__eq__` for PartialEq on structs (field-wise) and per enum variant
  (`type(other) is type(self)`); `clone()` on a user struct/enum is only accepted by the
  checker when `Clone` is derived (E0599 with a help line). For `Copy`, codegen marks the class
  with `_rp_copy = True` and `CodeGen.needs_cp(t)` / `gen_typed_value(expr)` wrap values of
  Copy-containing types in `_rp_cp(...)` at bindings, assignments, call/method arguments,
  returns, struct-literal fields, array/`vec!` elements, pattern bindings and Copy-typed `for`
  variables; `_rp_cp` recursively copies `_rp_copy` objects and passes everything else through.
  `Debug` is effectively always on (`__repr__` is emitted for every struct/enum).
- Multi-error checking: `Checker.errors` accumulates recoverable `CompileError`s.
  `collect` wraps each item, `check` wraps each fn/method, and `check_block`
  catches per statement plus the tail expression (returning `?` on error), so
  independent bugs in a file are all reported. `cli._compile` sorts by primary
  label span, dedupes identical `(code, title, position, first label)`, raises
  the single error directly or `CompileErrors` (a `CompileError` whose `.errors`
  holds all of them). `diagnostics.render_all` renders each and appends
  `error: aborting due to N previous errors`.
- Macros: `assert!` / `assert_eq!` / `assert_ne!` store the condition(s) first in
  `Macro.args` and format args after; codegen `_format_parts` expands inline captures for all
  format macros (`println!`, `print!`, `eprintln!`, `eprint!`, `format!`) and emits
  `_rp_assert(cond, msg, loc)` / `_rp_assert_eq(l, r, msg, loc)` / `_rp_assert_ne(...)`
  (runtime `_rp_panic(msg, loc)` -> modern panic text, exit 101; assert_eq/ne show
  `left` / `right`). `panic!`/`unreachable!` default to "explicit panic" / "internal error:
  entered unreachable code" and carry the call-site location. `matches!(expr, pat)` is parsed
  with a real pattern (`e.args = [expr, pattern]`), checked against a temporary scope, and
  lowered by `gen_pattern` to a boolean condition. `assert` macros enforce arity at parse
  time (E0061).
- Mini-std: `UseDecl(path, alias)`; `Checker.uses` maps the local name to a
  path tuple. Allowed paths: `std::cmp::max`, `std::cmp::min`, `std::vec::Vec`
  (anything else E0432). Calls by imported name or by full path go through
  `_check_mini_std_call` -> `call_kind="builtin_fn"`; `Vec::from(vec)` ->
  `call_kind="vec_from"` (`_rp_clone`); `String::from` unchanged.

## 4. How to add a language feature

Worked recipe — the same order every time:

1. **Lexer**: add any new keyword/operator to `KEYWORDS` / `MULTI` in `lexer.py`.
2. **AST**: add a node dataclass in `ast_nodes.py` (field `span` last, default).
3. **Parser**: parse it in `parser.py`; keep spans from the tokens; prefer a
   specific `CompileError("... is not supported yet")` over a generic
   "expected X" when something is out of scope.
4. **Checker**: give it a type in `_check_expr` (set `e.call_kind` / `e.ty` if
   codegen needs it). Use existing helpers: `type_mismatch`, `move_if_needed`,
   `borrow_shared`, `borrow_mut`, `require_mut_borrow`, `_check_call_args`,
   `_arity`. Error codes should be the real rustc ones where possible.
5. **Codegen**: handle the node in `gen_expr` / `gen_stmt` / `gen_pattern`.
   Anything runtime-ish goes into `runtime_source.RUNTIME` as `_rp_*` helpers.
   Keep generated Python readable; use `self.declare(...)` for new bindings and
   `self.fresh(...)` for temporaries. To produce a *value* from control flow,
   allocate a temp, emit `temp = None`, lower the control flow into it
   (`gen_if_into`, `gen_match(..., target)`, `gen_block_into`), then return the
   temp from `gen_expr`; the prelude lines are emitted before the enclosing
   statement line, which is what makes nested value positions work (and keeps
   `return` inside arms returning from the real function). `gen_pattern` returns
   `(condition, [(name, accessor_expr)])`, which `gen_match` also uses to inline
   pattern bindings into guard expressions.
6. **Runtime**: add `_rp_*` helper to `RUNTIME` if needed (remember: it is a raw
   string; write real backslashes, the generated file needs them).
7. **Example + test**: add `examples/<feature>.rs`, a test in
   `tests/test_rustinpeace.py`; for error paths call `_compile` inline and
   assert the error code.
8. **Docs**: update the Supported subset / Not supported lists in `README.md`
   and tick the item in §6 below.

## 5. Known limitations (honest list, 0.9.0)

Language / checker:

- Slices are views (`_RpSlice`): `v[a..b]` / `&mut v[a..b]` / `split_at_mut`
  alias the original `Vec` (writes through the view hit the source), and
  `to_vec()` clones an owned copy. `&s[a..b]` slices UTF-8 **bytes** and panics
  on non-char boundaries or out-of-range indices like `rustc`. `vec[i]`
  reads/writes and slices go through `_rp_index` / `_rp_set_index` /
  `_rp_slice` / `_rp_slice_str` and panic with Rust-ish messages.
- `&mut` scalars (`&mut i64`, `&mut f64`, `&mut bool`) are boxed and written
  back after calls; `&mut &mut T` uses the same box mechanism and `*r = v`
  writes `r[0]`.
- Lifetimes (`<'a>`, `&'a mut T`, `'static`) are lexed, parsed and erased; a
  block returning a reference to its own local is rejected with `E0597`, but
  there is no full region inference (no `E0716` temporary lifetime, no
  `'static` outlives checks, no cross-function borrow signatures).
- All 12 integer widths (`i8`/`u8`..`i128`/`u128`/`isize`/`usize`) plus
  `f32`/`f64` are preserved end-to-end with literal suffixes and strict width
  checking; unsuffixed integer literals default to `i32` with rustc-style hint
  propagation. `const` items evaluate literal arithmetic and references to other
  consts; `static` items are initialised at module load. `[value; n]` repeat
  counts accept integer literals and const names; const generics
  (`struct S<const N: usize>`) and `const fn` are not supported.
- Compound assignment (`+= -= *= /= %=`) is lowered like the corresponding binary
  operator (overflow checks apply to sized ints).
- Borrow checking is NLL-lite, not full NLL: liveness is approximated per
  block by the last statement that mentions the holder's name (shadowing or a
  macro/closure reference over-approximates; a borrow hidden in a struct field
  or returned by a function is not tracked). Overlapping shared/mutable
  borrows, double mutable borrows, moves while borrowed and assignment while
  borrowed are reported (`E0499`, `E0502`, `E0505`, `E0506`), but a plain read
  through an indexed place while the variable is mutably borrowed
  (`let r = &mut v; let x = v[0]; r.push(1);`) is not flagged. Borrows inside
  `if`/`match` branches share the enclosing block's statement index.
- Loop move analysis is a two-pass approximation, not rustc's dataflow: moves
  are treated conservatively (after a `while`/`for` a variable moved in the body
  counts as moved even if the body may not have run), and borrows created in a
  loop body are dropped at the end of each pass.
- `?` converts the error with `From` (`impl From<A> for B`) when the operand's
  error type differs from the function's error type. `?` on `Option` inside a
  `Result` function (and vice versa) is still rejected.
- No field-level move tracking; field reads are treated as Copy.
- `Copy` is derive-only (no manual `impl Copy for T`); `#[derive(Copy)]` is
  rejected (E0204) unless every field is already Copy, and `#[derive(Copy)]`
  implies `Clone`. Value semantics are implemented by `_rp_cp` at bindings,
  arguments, returns, struct-literal fields, array/`vec!` elements, pattern
  bindings and Copy-typed `for` variables; raw references (`&`/`&mut`) and
  values already inside a Python list/map reached through an alias are not
  cloned until they cross one of those boundaries.
- `Drop`: `impl Drop for T { fn drop(&mut self) }` runs at scope exit in reverse
  declaration order (including on `break`/`continue` and early returns),
  `std::mem::drop` drops eagerly, and `drop()`/use-after-drop are rejected
  (`E0040`, `E0382`). `Drop` is lowered to explicit runtime calls, not CPython
  refcounting, so values still alive at process exit are not dropped and panics
  do not unwind-and-drop.
- Loops over a `Copy` type copy each iteration variable; loops over `&T`/`Vec<T>` alias
  elements (as in Rust, where iterating `&v` yields references). Closures capturing a Copy
  variable by reference still observe later mutations of the original (no capture-by-copy).
- Exhaustiveness (`E0004`) uses a pattern matrix with witness construction over
  bools, unit, tuples, `Option`, `Result` and enums (nested constructors and
  or-patterns included; guards never count). Integers, strings and other
  unbounded types still require a wildcard arm.
- Value-position lowering emits a temp + prelude before the enclosing statement:
  a control-flow value inside a short-circuited `&&`/`||` operand (or a
  later `elif` guard) is evaluated eagerly. Don't put `match` inside `&&` and
  expect laziness.
- `let` only destructures tuples (flat, no nesting) and `_`; refutable `let`
  patterns and `let-else` are not supported.
- `if let` with an irrefutable pattern is accepted silently (rustc warns).
- A value-producing `if`/`match`/block is lowered inline into a temporary, so
  `return`/`break`/`continue` inside its branches still target the enclosing
  function/loop (matching Rust), not a helper.
- Or-pattern codegen binds from the first alternative; alternatives that bind
  the same name at different payload positions are not supported.
- Closures + iterators are simplified: adapters are lazy pull-based runtime objects, but
  `rev` materializes its input and there are no infinite iterator constructors.
  `move` closures snapshot captured values; non-`move` closures capture by Python
  late-binding reference (reassigning a captured variable is visible to an existing
  closure). Bodies infer `Fn`/`FnMut`/`FnOnce` (`e.closure_kind`: mutating captures ->
  `mut`, value-taking captures -> `once`), `F: Fn(A) -> B` / `FnMut` / `FnOnce` bounds
  are parsed and drive closure-argument inference, calling a mutating closure through
  a shared binding is `E0596`, and calling a `move`-out closure twice is `E0382`.
  Closures still cannot be stored in struct fields or returned from functions, and
  nothing tracks borrows captured by a closure.
- Generics are simplified: no function turbofish (`id::<i64>(x)` is a parse error;
  method turbofish like `collect::<Vec<String>>()` is checked against the inferred
  return type), no generic methods (the parser says so: put type parameters on the
  `impl`), no generic traits, no const generics, and type parameters are erased at
  runtime. `where` clauses, associated types (`type Item = ...` / `Self::Item`) and
  generic trait impls (`impl<T> Trait for Type<T>`) work. A type parameter is opaque:
  no moves out of `T` without `T: Copy`, no `+ - * / %` on `T` (E0369), comparisons
  need `T: PartialOrd`. Bounds are checked where concrete types are plugged in, not
  inside the generic body. Inference only uses arguments, annotations and expected
  return types; unconstrained parameters are E0282.
- Traits: `trait` declarations support signatures, default method bodies (`fn m(&self)
  { ... }`), supertraits (`trait A: B + C`) and associated types (`type Item;`), but
  not associated consts, generic traits or generic methods. `impl Trait for Type`
  targets plain or generic structs/enums, with one impl per `(trait, type)` (E0119);
  missing required methods are E0046, missing supertrait impls E0277, trait methods
  must take `self`/`&self`/`&mut self`. Trait objects: `dyn Trait`, `Box<dyn Trait>`
  and `&dyn Trait` work for method calls (including supertrait methods) and coerce
  from concrete types; object safety is checked (`E0038` for `Self` in signatures,
  `E0191` for associated types). There is no `dyn` for traits with associated types,
  no UFCS (`Trait::method` / `<T as Trait>::m`) and no trait upcasting beyond method
  lookup; two traits with the same method name on one type is E0034. Inherent methods
  shadow trait methods. At runtime impl methods become `_rp_t...` class attributes and
  `dyn` dispatch goes through Python attributes.
- Slices are views and lifetimes are erased: `v[a..b]` / `&mut v[a..b]` return an
  `_RpSlice` aliasing the source `Vec` (writes reach it), `to_vec()` clones an owned
  copy, `split_at_mut` yields two views, and arrays `[T; N]` are values that coerce to
  `&[T]`/`&mut [T]`. `'a` parameters (`fn first<'a>(x: &'a Vec<i64>) -> &'a i64`,
  `Holder<'a>`, `impl<'a> Holder<'a>`) are parsed and erased; a block returning a
  reference to its own local is E0597, but there is no full region inference.
  `as` covers the numeric/bool/char table (E0054/E0604/E0605). Mutable scalar references
  (`&mut i64` etc.) are boxed and write back after calls; they do not alias through
  struct fields or returned references (`&mut` escaping a function is still only
  supported for slices/large values passed by shared Python object).
- Strings and chars: `split` returns a lazy `Iter<str>` like Rust and string
  indices/lengths are UTF-8 **bytes** (slicing at a non-char boundary panics);
  `parse::<T>()` accepts sized integer/float/bool targets via turbofish or expected
  type; `{:?}` on a `char` prints `'a'` via `_RpChar`.
- Format strings: positional `{}`, `{:?}`, `{:.N}`, inline captures `{x}` /
  `{x:?}` / `{x:.N}` (identifier captures only; `{self.x}` and positional index
  arguments like `{0}` are not supported).
- Multiple errors: lexer/parser errors still stop at the first problem (one
  `CompileError`); the checker recovers per statement/item and keeps going, so
  an error in one statement can cause follow-up errors (e.g. an unbound `let`
  name used later). There is no rustc-style 100-error cap.
- Derives: only `Debug`, `Clone`, `Copy`, `PartialEq`, `Eq`; no `Hash`, `Default`,
  `PartialOrd`, `Ord`, or custom derive macros. `#[allow(...)]` suppresses the built-in
  lints (`unused_variables`, `unused_mut`, `unused_imports`, `dead_code`, `unreachable_code`;
  groups `unused`, `warnings`, `all`); unknown lint names are accepted and ignored, and
  `#[deny]`/`#[warn]`/`#[forbid]` are not attributes this compiler recognizes (error). `Debug` output is
  the always-generated `__repr__`. Warnings are only the five built-in lints; `unused_mut`
  is tracked via `Var.mut_used`, `unused_variables` skips `_`-prefixed names and `self`.
- Visibility: `pub`, `pub(crate)`, `pub(super)`, `pub(self)` and `pub(in path)` are
  parsed and enforced for modules, items, struct fields and inherent methods/associated
  functions (`E0603`, `E0616`, `E0451`, `E0624`); `pub use` re-exports work (re-exporting
  a private item is `E0364`) and glob imports only bring in visible items. `lib.rs`
  library crates are still not modelled.
- Mini-std: imports cover `std::cmp::{max, min}`, `std::vec::Vec`, `std::collections::{HashMap,
  BTreeMap, HashSet}`, `std::io::{Read, Write, stdin, stdout, stderr}`, `std::fs::File`,
  `std::env::{args, args_os}`, `std::mem::{replace, drop}`, `std::iter::once`,
  `std::process::exit` and the `From` trait for `?`. Path-called builtins:
  `std::mem::replace`/`drop`, `std::env::args_os` → `Option<OsString>` with `.nth(i)`,
  `OsString::into_string()` → `Result<String, OsString>`, `str::parse::<T>()` →
  `Result<T, String>` for sized integer/float/bool targets, `Option::and_then`, `Result::ok`, iterator `clone()`. `args_os()`
  index 0 is the generated script path, like argv[0]; `max`/`min` take two values of the
  same orderable type (`i64`/`f64`/`char`/`str`/`String`); `Vec::from` only accepts another
  `Vec` (deep copy); slices copy with `to_vec()`. `assert!` / `assert_eq!` / `assert_ne!`
  take either no message or a string-literal message with format args. The built-in
  `Iterator` trait is always in scope (no `use std::iter::Iterator` needed); `matches!` accepts patterns only (no guards, consistent
  with std); `eprintln!`/`eprint!` write to stderr.

## 6. Roadmap

Order is priority order. Every item ships with: code + example + test + README
list update. Milestones are suggestions, not promises: this compiler grows by
shipping one honest slice at a time.

### v0.2.0 — Language foundations (P0) — implemented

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

### v0.3.0 — Rust-y features (P1) — all six items (7–12) done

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

### v0.4.0 — Diagnostics & polish (P2) — implemented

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

### Release & outreach (P3) — done (tagged `v0.4.0`)

| # | Item | Scope | Acceptance |
|---|------|-------|------------|
| 19 ✅ | CI + release | GitHub Actions: unittest + bench; tag `v0.2.0`, `v0.4.0` with Release Notes ("what we did not optimize") | Actions green |
| 20 ✅ | Sharing material | terminal screenshot/GIF in README (`docs/demo.svg`), `docs/rust-python-cheatsheet.md` mapping, ASCII banner | repo front page has visuals |

Notes: `v0.2.0`, `v0.3.0` and `v0.4.0` are tagged and released (`v0.3.0` is
back-tagged at `f13f392`; its items 7–12 are also summarised in the `v0.4.0`
notes). CI runs `unittest` (Python 3.10 + 3.13) and a `fib.rs` smoke run on every push.

### v0.5.0 — Rust-ness hardening (P4) — implemented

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

### v0.6.0 — Real-world Rust (in progress)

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

### v0.9.0 — Rust-ness, the second pass (P5) — implemented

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

## 7. Testing & benchmarks

- `python -m unittest discover -s tests -v` — covers all examples, every error
  code branch through inline `_compile` calls, warnings/`#[allow]`, modern panic and
  `RUST_BACKTRACE`, i64 overflow + release wrapping, casts, arrays, `Copy` value
  semantics, lazy iterators/custom `Iterator`, and CLI behaviour (build creates
  `target/debug/<name>.py`, `--version` says "blazingly slow", `unsafe` disables
  the borrow checker). `tests/test_checker_units.py` adds fast in-process tests
  for the pure helpers in `checker_types.py` (including array helpers) and the mixin
  layout of `Checker`.
- `python tools/parity.py` — differential parity against system `rustc` for every
  `tests/parity/*.rs` case (stdout, exit code, error codes, panic text);
  `--rp-only` compares against `golden.json` without rustc, `--record` refreshes
  the golden from rustc. `tests/test_parity.py` wraps the same comparison in
  unittest so CI without rustc still checks every case.
- When adding a diagnostic: add an `inline_error(source, "E0xxx")` test.
- `python benchmarks/bench.py` — prints the real table used in the README.
  Numbers in the README must come from this script; never hand-edit them.

## 8. Release checklist

1. Bump `__version__` in `rustinpeace/__init__.py` and `version` in `pyproject.toml`.
2. `python -m unittest discover -s tests` green.
3. `python benchmarks/bench.py` — update the README table.
4. Update README "Supported Rust subset" + tick roadmap items here.
5. `git tag vX.Y.Z && git push --tags`, write Release Notes that are 20% changelog,
   80% apology.

## 9. Conventions

- Standard library only; no third-party deps in `rustinpeace/` (tests too).
- Error codes: real rustc codes; if rustc has none for the situation, omit `code`.
- New runtime helper → `_rp_` prefix; user identifiers that collide with Python
  builtins/keywords get a trailing `_` via `codegen.sanitize`.
- Keep generated Python importable/inspectable: no `exec`, no string-built code.
- Documentation of limitations is a feature. If something is not supported,
  say so in README §"Not supported" and in §5 above — and make the compiler say
  so with a clear message instead of a Python traceback.
