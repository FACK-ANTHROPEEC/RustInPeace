# Real-world Rust corpus

Programs in this folder are **not written for rustinpeace** and are kept
**unmodified**. They are the honest test: if the compiler can run code it did
not author, it is a compiler; if it only runs its own examples, it is a demo.

## The Computer Language Benchmarks Game

Source: <https://benchmarksgame-team.pages.debian.net/benchmarksgame/>

| File | Program | Status |
|---|---|---|
| `benchmarks-game/nbody.rs` | n-body, Rust #1 (contributed by the Rust Project Developers, TeXitoi) | compiles unmodified; stdout matches `rustc 1.98.1` |

`nbody.rs` was fetched 2026-12-24 from
<https://benchmarksgame-team.pages.debian.net/benchmarksgame/program/nbody-rust-1.html>
(sha256 `d6328640326e42cd71d02589923da88fbe7adeb97a6b86a40a0a9767ded29363`).

Reference output (rustc 1.98.1):

```
$ nbody            # default 1000 cycles
-0.169075164
-0.169087605
$ nbody 5000
-0.169075164
-0.169020000
```

`tests/test_rustinpeace.py::CorpusBenchmarksGameTest` runs this file through
the normal CLI and asserts the exact bytes.

What the compiler had to grow to run it unmodified: `const` / `static` items
(with const expressions as array lengths), lifetime syntax erased, `usize` /
`i32` aliased to `i64`, `&[T]` / `&mut [T]` slice references, `&mut &mut T`
(one-element box with write-back at call sites), `*r = value`, `std::mem::replace`,
`std::env::args_os()` + `OsString::into_string` + `Option::and_then` + `Result::ok`,
`split_at_mut`, `iter_mut`, iterator `clone()`, `f64::sqrt`, compound assignment
`-= +=`, and `break` / `return` as expression-position diverging values.

Next targets: `fannkuch-redux`, `spectral-norm`, `binary-trees` (needs `Box`).
