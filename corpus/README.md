# Real-world Rust corpus

Programs in this folder are **not written for rustinpeace** and are kept
**unmodified**. They are the honest test: if the compiler can run code it did
not author, it is a compiler; if it only runs its own examples, it is a demo.
Every file is run through the normal CLI and its stdout is compared with
`rustc 1.98.1` output.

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

## Rosetta Code

Source: <https://github.com/acmeism/RosettaCodeData> (`Task/<task>/Rust/*.rs`).

| File | Rosetta task | Status |
|---|---|---|
| `rosettacode/sieve-of-eratosthenes.rs` | Sieve of Eratosthenes (task `Sieve-of-Eratosthenes`, Rust #2) | compiles unmodified; stdout matches `rustc 1.98.1` |
| `rosettacode/100-doors.rs` | 100 doors (task `100-doors`, Rust #1) | compiles unmodified; 100 lines match `rustc 1.98.1` |
| `rosettacode/n-queens-problem.rs` | N-queens problem (task `N-queens-problem`, Rust #1) | compiles unmodified; 829 lines (all 92 solutions) match `rustc 1.98.1` |
| `rosettacode/string-case.rs` | String case (task `String-case`) | compiles unmodified; stdout matches `rustc 1.98.1` |
| `rosettacode/towers-of-hanoi.rs` | Towers of Hanoi (task `Towers-of-Hanoi`) | compiles unmodified; stdout matches `rustc 1.98.1` |
| `rosettacode/sum-of-squares.rs` | Sum of squares (task `Sum-of-squares`) | compiles unmodified; stdout matches `rustc 1.98.1` |
| `rosettacode/count-occurrences-of-a-substring.rs` | Count occurrences of a substring (task `Count-occurrences-of-a-substring`) | compiles unmodified; stdout matches `rustc 1.98.1` |
| `rosettacode/read-entire-file.rs` | Read entire file (task `Read-entire-file`) | compiles unmodified; reads `somefile.txt` and stdout matches `rustc 1.98.1` |
| `rosettacode/run-length-encoding.rs` | Run-length encoding (task `Run-length-encoding`) | compiles unmodified; 3 lines match `rustc 1.98.1` |
| `rosettacode/look-and-say-sequence.rs` | Look-and-say sequence (task `Look-and-say-sequence`) | compiles unmodified; 10 lines match `rustc 1.98.1` |
| `rosettacode/tokenize-a-string.rs` | Tokenize a string (task `Tokenize-a-string`) | compiles unmodified; stdout matches `rustc 1.98.1` |
| `rosettacode/happy-numbers.rs` | Happy numbers (task `Happy-numbers`) | compiles unmodified; stdout matches `rustc 1.98.1` |
| `rosettacode/sum-digits-of-an-integer.rs` | Sum digits of an integer (task `Sum-digits-of-an-integer`) | compiles unmodified; stdout matches `rustc 1.98.1` |
| `rosettacode/hash-from-two-arrays.rs` | Hash from two arrays (task `Hash-from-two-arrays`) | compiles unmodified; zero warnings; dict contents match `rustc 1.98.1` |

Reference outputs (rustc 1.98.1):

```
$ sieve-of-eratosthenes
[2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47, 53, 59, 61, 67, 71, 73, 79, 83, 89, 97]

$ 100-doors            # first / last lines
Door 1 is open.
...
Door 100 is open.

$ n-queens-problem     # 829 lines; last line
Found 92 solutions
```

`tests/test_rustinpeace.py::CorpusRosettaCodeTest` runs all of these and asserts the
exact rustc output (line-by-line, or by line count + sha256 for the long ones).

What the compiler had to grow for these three:

- `sieve-of-eratosthenes.rs`: iterator `filter_map`, pattern references in closure
  parameters (`|(pr, &is_pr)|`), `Vec<usize>` collecting through `enumerate`.
- `100-doors.rs`: pattern references in `for` (`for (i, &is_open) in ...enumerate()`).
- `n-queens-problem.rs`: method turbofish `collect::<Vec<String>>()`, `Vec<String>::join`,
  pattern references in closures (`|&x|`), nested array repeat counts from a `const`
  (`[[false; N]; N]`), mutable scalar references (`&mut i64`) as boxed values with
  write-back at call sites, `*count += 1`, reborrow `&mut r` without adding a reference
  layer, nested array index assignment (`board[row][i] = true`), `&mut &mut` reborrow
  compatibility in calls.
- `sum-of-squares.rs`: `Iterator::fold` (pull-based, with closure pattern `|&num|`),
  trailing-dot float literal `0.`, Rust `Display` formatting for `f64` (`0`, not `0.0`).
- `count-occurrences-of-a-substring.rs`: `str::matches` returning a lazy `Iter<str>`.
- `read-entire-file.rs`: `std::fs::File`, `std::io::Read`, `File::open` →
  `Result<File, _>`, `File::read_to_end(&mut Vec<u8>)`, `String::from_utf8`.

## Next targets

The other Benchmarks Game Rust entries (`fannkuch-redux`, `spectral-norm`,
`binary-trees`) depend on threads, `rayon`, `typed_arena`, or `Box`, so they are not
single-file guests yet. Continue with self-contained Rosetta Code tasks instead.
