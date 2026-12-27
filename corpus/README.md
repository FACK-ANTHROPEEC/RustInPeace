# Third-party Rust regression corpus

These 100 third-party Rust programs are kept **unmodified**. The Python suite
exercises the corpus against expected results. To compile and run both
implementations on your machine, use the following command from the repository root.

```sh
python tools/differential.py --count 0 --corpus -v
```

The reference uses Rust 2021 except for the N-queens program, which calls
a function named `try` and is compiled in edition 2015. File I/O runs with a
temporary UTF-8 fixture. For the hash map example, the runner compares the
parsed entries independently of output order. Other text comparisons normalize
line endings and check both output streams and the exit status.

## Rust By Example

The [85 programs](rust-by-example) come from the English edition of
[Rust By Example](https://doc.rust-lang.org/rust-by-example/) included with
`rustc 1.98.1 (48a229cea 2026-09-01)`. Copyright 2014 Jorge Aparicio and
The Rust Project Developers ([contributors](https://thanks.rust-lang.org)).
Distributed here under the [MIT option](rust-by-example/LICENSE-MIT) of
the upstream dual license.

Each file contains one complete Rust 2021 playground program. Extraction
decodes HTML entities and includes the lines hidden in the rendered book.
The [manifest](rust-by-example/cases.json) gives the relative HTML page,
one-based playground block, SHA-256 of the UTF-8 source with LF line endings
and the stdout captured from native Rust. Expected exit status is zero
with empty stderr. Some examples use assertions without printing.
The unit suite compares both debug and release scripts with these snapshots.

With the same toolchain and its `rust-docs` component installed, check every
file against the local documentation without downloading or executing code.

```sh
python tools/verify_examples.py
```

The initial selection tried to compile candidate programs first and skipped
rejected candidates before native comparison. This biases the pass rate.
Use the [independent survey protocol](../docs/BLIND.md) for comparisons on
previously unseen programs. The selected examples exercise repeatable
behaviour across different language features. They include [custom iteration](rust-by-example/trait_iter_1.rs),
[mutation through a reference](rust-by-example/flow_control_for_7.rs),
[associated types](rust-by-example/generics_assoc_items_types_2.rs) and
[nested Debug output](rust-by-example/primitives_tuples_1.rs).
These are teaching programs. The corpus does not sample Cargo packages
at random or estimate the share of the Rust ecosystem that will work.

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

This program exercises constant array lengths, distinct `usize` and `i32`
types, lifetime parameters, mutable slice reborrows, `std::mem::replace`,
`std::env::args_os`, `split_at_mut`, iterator cloning and floating-point math.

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

## Adding a program

Keep provenance, contributor credit and licensing information alongside
the file. Record the Rust edition and any input fixture. Add it to the
offline tests and compare its output using the differential runner. Keep
source changes in the compiler or harness so the upstream program remains
a useful independent check.
