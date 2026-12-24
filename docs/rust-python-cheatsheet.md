# Rust → Python cheatsheet

What `rustinpeace` actually emits for each Rust construct. Open
`target/debug/<name>.py` after `python -m rustinpeace build <file.rs>` to see the
real thing: a self-contained Python file with a small `_rp_*` runtime at the top.

| Rust | lowered to |
|---|---|
| `fn add(a: i64, b: i64) -> i64 { a + b }` | `def add(a: int, b: int) -> int:` … `return (a + b)` |
| `let x = 1;` / `let mut x = 1;` | `x = 1` (no annotation needed; Python is dynamic) |
| `let (a, b) = pair;` | `a, b = pair` |
| `println!("{} = {}", x, y)` | `_rp_println("{} = {}", x, y)` |
| `println!("{x:?}")` | `_rp_println("{:?}", x)` (inline captures expanded) |
| `format!("{:.2}", v)` | `_rp_format("{:.2}", v)` |
| `v.len()` / `v.push(1)` / `v.pop()` | `len(v)` / `v.append(1)` / `_rp_vec_pop(v)` |
| `a / b` on `i64` | `_rp_idiv(a, b, loc)` (Rust truncation toward zero + divide-by-zero panic) |
| `a % b` on `i64` | `_rp_imod(a, b, loc)` |
| `a + b` / `a - b` / `a * b` / `-a` on `i64` | `_rp_iadd/_rp_isub/_rp_imul/_rp_ineg(a, ..., "file:line:col")` (overflow panic in dev, wrap under `-O`) |
| `x as i64` / `x as f64` | `_rp_f2i(x)` (f64), `ord(x)` (char), `(1 if x else 0)` (bool), `float(x)` (i64→f64), or `x` |
| `x.clone()` | `_rp_clone(x)` (`copy.deepcopy` for user values) |
| `[1, 2, 3]` / `[0; 4]` | `[1, 2, 3]` / `[_rp_cp(_rp_arr1) for _ in range(4)]` (arrays are Python lists) |
| `arr[i]` / `arr[i] = x` / `arr.len()` | `_rp_index(arr, i, loc)` / `_rp_set_index(arr, i, x, loc)` / `len(arr)` |
| `s.push_str("!")` | `s += "!"` |
| `v[i]` / `v[i] = x` | `_rp_index(v, i, loc)` / `_rp_set_index(v, i, x, loc)` (bounds panic, exit 101) |
| `v[1..3]` / `&s[1..3]` | `_rp_slice(v, 1, 3, False, loc)` / `_rp_slice_str(s, 1, 3, False, loc)` (copies, not views) |
| `Some(x)` / `None` | `_RpSome(x)` / `None` |
| `Ok(x)` / `Err(e)` | `_RpOk(x)` / `_RpErr(e)` |
| `x?` | temp + `isinstance(tmp, _RpErr)` / `is None` early `return`, then `tmp.value` |
| `if` / `match` in value position | `_rp_v1 = None`, then lowered `if`/`elif` assigning `_rp_v1` |
| `#[derive(Copy)]` on a type | `_rp_copy = True` class attr; copies happen via `_rp_cp(x)` at bindings/args/returns/fields/arrays/loops |
| `panic!("msg")` | `_rp_panic(_rp_format("msg"), "file:line:col")` (modern panic text, exit 101, `RUST_BACKTRACE` aware) |
| `matches!(x, Some(_))` | temp `_rp_mch1 = x` + generated pattern condition (a Python boolean expression) |
| `assert_ne!(a, b, "msg")` / `eprintln!("x")` | `_rp_assert_ne(a, b, _rp_format("msg"), loc)` / `_rp_eprintln("x")` |
| `#[allow(unused)]` on a fn | compile-time only (suppresses warnings; no runtime code) |
| `struct Point { x: i64 }` | `class Point:` with `__slots__ = ("x",)`, `__init__`, `__repr__` |
| `#[derive(PartialEq)]` on a struct | plus field-wise `__eq__` (enum variants: per-variant `__eq__`) |
| `enum Shape { Circle(f64), Empty }` | base `class Shape:` plus `Shape_Circle`, `Shape_Empty` subclasses |
| `impl Point { fn norm(&self) -> i64 }` | `def Point_norm(self): …` then `Point.norm = Point_norm` |
| `impl Area for Circle { fn area(&self) }` | `def Circle_Area_area(self): …` then `Circle._rp_t4_Area_area = Circle_Area_area` |
| `impl<T> Pair<T>` | same Python class; type parameters are erased |
| `fn report<T: Area>(s: &T)` | plain `def report(s)`; the bound is compile-time only |
| `x.area()` on `T: Area` | `x._rp_t4_Area_area()` (trait attribute, Python dynamic lookup) |
| `\|x\| x * 2` | nested `def _rp_closure1(x): return (x * 2)` emitted before the statement |
| `v.iter().map(\|x\| x * 2).sum()` | `_rp_sum(_rp_map(_rp_iter(v), _rp_closure1), loc)` (lazy iterator objects until consumed) |
| `impl Iterator for Counter { fn next(&mut self) -> Option<i64> }` | method `Counter_Iterator_next`, plus `Counter.__next__`/`__iter__` bridging `Some(v)` → `v`, `None` → `StopIteration` |
| `for x in counter` / `arr` | `for x in counter:` (Python iteration via `__iter__`) / `for x in arr:` (array elements copied via `_rp_cp` when Copy) |
| `use std::cmp::max;` | nothing (compile-time import); `max(3, 7)` → `max(3, 7)` |
| `Vec::from(v)` | `_rp_clone(v)` |
| `assert_eq!(a, b, "msg")` | `_rp_assert_eq(a, b, _rp_format("msg"))` (prints `left` / `right`, exit 101) |
| `trait Area { fn area(&self) -> f64; }` | nothing at runtime (signatures only) |
| ownership / borrow errors | compile-time only: E0382, E0502, E0499, E0505, E0506, E0596 … |

## Things that are compile-time only (no runtime cost, because no runtime)

- Generics, trait bounds, trait declarations, `where`-less bounds: erased.
- Move semantics and the NLL-lite borrow checker: only diagnostics, no code.
- Exhaustiveness checking, or-pattern binding checks, closure arity: diagnostics.

## Things that are runtime checks in the generated Python

- `_rp_index` / `_rp_set_index` / `_rp_slice` / `_rp_slice_str` bounds.
- `_rp_iadd` / `_rp_isub` / `_rp_imul` / `_rp_ineg` overflow (wrap when `RUSTINPEACE_RELEASE=1`,
  which `run -O` sets); `_rp_idiv` / `_rp_imod` divide-by-zero.
- `_rp_unwrap` on `None` / `_RpErr`, `unwrap_or` fallback.
- `_rp_assert` / `_rp_assert_eq` / `_rp_assert_ne` / `_rp_panic` / `!` panics (modern
  `panicked at file:line:col:` text, exit code 101, `RUST_BACKTRACE` note/backtrace).
- `_rp_cp` copy-on-value for `#[derive(Copy)]` types (non-Copy values pass through).
- Formatting (`_rp_fmt`, `_rp_debug`), `{x:?}` debug output.

## Error codes emitted by the checker

`E0004` non-exhaustive patterns · `E0023` pattern field count · `E0034` ambiguous trait
method · `E0046` missing trait item · `E0053` trait signature mismatch · `E0054` invalid cast
to `bool` · `E0061` arity · `E0062` duplicate field · `E0063` missing field · `E0119`
conflicting trait impls · `E0204` `Copy` with non-Copy field · `E0277` unsatisfied bound /
`?` misuse / not an iterator / cannot be sliced · `E0282` type annotations needed · `E0308`
mismatch · `E0317` missing `else` · `E0369` operator on a type parameter · `E0382` moved
value · `E0384` assign immutable · `E0405` unknown trait · `E0407` not a trait member ·
`E0408` or-pattern bindings · `E0412` unknown type · `E0422` unknown struct · `E0424`
`self` outside a method · `E0425` cannot find value/function · `E0428` duplicate ·
`E0432` unresolved import · `E0433` path not found · `E0435` array repeat count not a
constant · `E0499` two mutable borrows · `E0502` borrow conflict · `E0505` move while
borrowed · `E0506` assign while borrowed · `E0560` no such field · `E0593` closure arity ·
`E0594` immutable field assign · `E0596` need `mut` · `E0599` no method · `E0605` invalid
cast · `E0609` no field · `E0614` deref non-ref · `E0618` not callable.

Warnings (not errors, exit code stays 0): `unused_variables`, `unused_mut`, `unused_imports`,
`dead_code`, `unreachable_code` — suppress with `#[allow(...)]` (`unused`, `warnings`, `all`
groups also work).

Run `python -m rustinpeace explain E0382` for the compiler's explanation of a code.
