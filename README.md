# RustInPeace

```text
██████╗  ██╗   ██╗ ███████╗ ████████╗ ██╗ ███╗   ██╗ ██████╗  ███████╗  █████╗   ██████╗ ███████╗
██╔══██╗ ██║   ██║ ██╔════╝ ╚══██╔══╝ ██║ ████╗  ██║ ██╔══██╗ ██╔════╝ ██╔══██╗ ██╔════╝ ██╔════╝
██████╔╝ ██║   ██║ ███████╗    ██║    ██║ ██╔██╗ ██║ ██████╔╝ █████╗   ███████║ ██║      █████╗
██╔══██╗ ██║   ██║ ╚════██║    ██║    ██║ ██║╚██╗██║ ██╔═══╝  ██╔══╝   ██╔══██║ ██║      ██╔══╝
██║  ██║ ╚██████╔╝ ███████║    ██║    ██║ ██║ ╚████║ ██║      ███████╗ ██║  ██║ ╚██████╗ ███████╗
╚═╝  ╚═╝  ╚═════╝  ╚══════╝    ╚═╝    ╚═╝ ╚═╝  ╚═══╝ ╚═╝      ╚══════╝ ╚═╝  ╚═╝  ╚═════╝ ╚══════╝
```

> **Rust, rewritten in Python.** Rest in peace, performance.
> **RustInPython.**

![blazingly slow](https://img.shields.io/badge/blazingly%20slow-%F0%9F%90%A2-yellow)
![Python](https://img.shields.io/badge/Python-3.9%2B-ffd43b)
![dependencies](https://img.shields.io/badge/dependencies-stdlib%20only-brightgreen)
![license](https://img.shields.io/badge/license-MIT-lightgrey)

Every other week someone rewrites a Python tool in Rust. We believe in balance.

RustInPeace is a compiler for a subset of Rust. It reads `.rs` files, expands
declarative macros, resolves modules, checks types and ownership, then writes
a **standalone Python program**. The compiler and the generated code use only
the Python standard library. You can inspect the output, copy it to another
machine and run it without RustInPeace, Cargo or a Rust installation.

## Try it

Run these commands from the checkout with Python 3.9 or newer. An optional
`python -m pip install -e .` also installs the `rustinpeace` command.

```sh
python -m rustinpeace check examples/leaderboard.rs
python -m rustinpeace build examples/leaderboard.rs
python -I -S target/debug/leaderboard.py
```

```text
Rank  Player   Score Games
   1  Mira        24     2
   2  Ada         20     2
   2  Lin         20     2
   4  Zoë         17     1
   4  Ken         17     2
```

[The source](examples/leaderboard.rs) embeds [a score sheet](examples/data/scores.tsv)
with `include_str!`, parses it into a `BTreeMap`, sorts by three criteria and
shares ranks between tied scores. Its tests exercise ties, blank input and
the line number in a parse error.

```sh
python -m rustinpeace test examples/leaderboard.rs
python -m rustinpeace run examples/readings -- 10 -2 5 -4
python -m rustinpeace test examples/readings -- --include-ignored
```

### Take the compiler with you

```sh
python tools/bundle.py
python -I -S target/rustinpeace.pyz --version
python -I -S target/rustinpeace.pyz run examples/railboard -- 08:15
```

Copy `target/rustinpeace.pyz` to any machine with a compatible Python
installation. The archive contains the compiler, runtime sources, test driver
and license. Supply your own Rust files or copy the examples alongside it.
To distribute a **compiled** program, just take the emitted `.py` file.

Use `python tools/bundle.py --demo` to create `target/rustinpeace-demo.zip`
with the compiler, four Rust projects, five standalone programs and
[offline instructions](docs/PORTABLE.md).

### A package with two binaries

[Word Index](examples/word-index) contains a library, two binaries, local
features and integration tests. The default binary prints the line numbers
where each word appears. Try `-` as the input path to read standard input.

```sh
python -m rustinpeace run examples/word-index -- examples/word-index/sample.txt
python -m rustinpeace run examples/word-index --bin summary -- examples/word-index/sample.txt
python -m rustinpeace test examples/word-index --no-default-features
python -m rustinpeace test examples/word-index --test public_api -- --list
```

The summary for the supplied sample is `bytes=57 lines=3 words=5 word_lines=8`
with LF line endings. The default `lowercase` feature groups `Rust` with `rust`.
Builds work offline. The compiler reads a subset of Cargo manifests and never
invokes Cargo to build the program.

### Four local packages, one Python file

[Railboard](examples/railboard) shows the next three departures for one day.
The main program imports a schedule reader and a display library. Both depend
on the same `rail-time` package, under different names. A `Time` parsed in the
reader can be passed directly to the display library.

```sh
python -m rustinpeace run examples/railboard -- 08:15
python -m rustinpeace build examples/railboard --features compact,clock12
python -I -S target/debug/railboard.py 12:00
python -m rustinpeace --emit deps examples/railboard --features clock12
```

The standalone script from the second command contains all four crates and
the [timetable](examples/railboard/schedule/src/departures.txt). At noon it prints

```text
12:00 pm Airport
6:30 pm North Station
8:55 pm Harbour
```

Local dependencies use `path` in `Cargo.toml`. Package renames, optional
libraries, default features and forwarding such as `screen/clock12` are
supported. Compilation does not contact a registry or execute build scripts.

## Command line

Paths can name a single file, a package directory or its `Cargo.toml`.
The default is the current directory. Build output goes under the **working
directory**. Use `--` to pass the remaining arguments to the generated program.

| Command or option | Effect |
| --- | --- |
| `check` | Resolve, type-check and borrow-check without generating a script |
| `build`, `run` | Write `target/debug/<name>.py`, optionally run it with the current Python |
| `test` | Build and run test drivers, including library and integration targets |
| `-O`, `--release` | Use `target/release/`, wrapping integer arithmetic, disabled debug assertions and CPython `-OO` when running |
| `--lib`, `--bin NAME`, `--test NAME` | Select a library, binary or integration test |
| `--tests` | Include test code when checking or building |
| `--manifest-path PATH` | Select a package explicitly |
| `--features a,b`, `--all-features`, `--no-default-features` | Control local features |
| `--emit tokens`, `--emit ast` | Inspect the entry file's tokens or parsed syntax |
| `--emit hir`, `--emit cfg` | Inspect a checked target's types, source locations or control flow as JSON |
| `--emit deps` | Inspect active crates, features, import aliases, manifests, source files and embedded assets as JSON |
| `--emit python` | Write a standalone program to stdout without a build artifact |
| `--error-format json` | Emit machine-readable diagnostics on stderr |
| `explain E0382` | Read the local explanation for a diagnostic code |

The test driver accepts a name filter, `--exact`, repeatable `--skip`,
`--list`, `--ignored`, `--include-ignored` and `--nocapture`.
It understands `#[ignore]`, `#[should_panic(expected = "...")]` and tests
that return `Result<(), E>`. Tests run sequentially.

### Watch ownership fail before Python runs

```sh
python -m rustinpeace check examples/ownership_fail.rs
python -m rustinpeace explain E0382
python -m rustinpeace --emit hir examples/leaderboard.rs
python -m rustinpeace --emit cfg examples/fib.rs
```

```text
error[E0382]: use of moved value: `s`
 --> examples/ownership_fail.rs:5:20
  |
4 |     let t = s;              // `s` is moved here
  |             - value moved here
5 |     println!("{}", s);      // error[E0382]: use of moved value: `s`
  |                    ^ value used here after move
```

## Use it from Python

```python
from rustinpeace import check_source, compile_file

unit = check_source('fn main() { println!("Hello, {{Rust}}!"); }')
assert "main" in unit.hir.fns
script = unit.emit_python()
assert "def main(" in script

standalone = compile_file("examples/leaderboard.rs", release=True)
```

`check_source` handles in-memory source with inline modules. `check_file`
loads external modules and included assets relative to the source file.
Both return a `Compilation` with `hir`, `warnings`, `sources`, `assets`, `config`
and `tests`. `check_project` also populates `crates`. `compile_source` and `compile_file` return the generated source
without running it. Use `require_main=False` for library snippets.
[The developer guide](docs/DEVELOPMENT.md) covers package targets and diagnostics.

## How much Rust?

| Area | What you can try |
| --- | --- |
| Types | Structs, record and tuple variants, type aliases, generic functions and methods, explicit type arguments, trait bounds and selected derives |
| Ownership | Partial moves, delayed initialization, shared and mutable loans, lifetime relationships, closure captures and explicit `Drop` cleanup |
| Control flow | Expression-valued blocks, loops with break values, nested patterns and guards, `let ... else`, `?` and fallible entry points |
| Evaluation | Fixed-width arithmetic, casts, bounded `const fn` evaluation, arrays with constant lengths and UTF-8 byte indexing for string ranges |
| Library | `Option`, `Result`, `Box`, vectors, borrowed slices, maps, sets, iterator adapters, ordering, formatting and a subset of file and buffered I/O |
| Source trees | Inline and external modules, visibility and re-exports, selected `cfg` predicates, declarative macros and compile-time assets |

The supported surface is deliberately finite. The checker can reject valid
Rust or accept invalid Rust. In particular, it approximates region inference,
trait selection, generic arithmetic and some temporary or iterator destruction.
The backend uses Python objects, a 64-bit model for pointer-sized integers and
Python's call stack. There is no native ABI, pointer model, async executor,
threading model, procedural macro host or registry dependency resolver.

Treat input as code you trust. File-based compilation can read modules and
assets, and running a generated script can read or write files.
See the [compatibility notes](docs/COMPATIBILITY.md) and
[Rust → Python guide](docs/rust-python-cheatsheet.md) for concrete boundaries.

## Check the evidence

```sh
python -m unittest discover -s tests
python tools/parity.py --rp-only
python tools/stress.py --seed 387162 --count 2000
```

The [parity directory](tests/parity) holds 400 small programs with recorded
results from `rustc 1.98.1`. The suite checks successful output, failures and
panics. If Rust is installed, compare both compilers directly.

```sh
python tools/parity.py --require-rustc
python tools/differential.py --count 32 --examples --corpus
```

The [external corpus](corpus/README.md) contains 15 unmodified programs,
including N-body and N-queens. The differential runner also generates
reproducible programs from independent seeds. When Cargo is available,
the Python suite compares both Word Index binaries against offline Cargo
builds with default features enabled and disabled. It also compares Railboard
in four feature configurations, including malformed times and ties.

## Benchmarks

Run `python benchmarks/bench.py` for the median of five fresh processes per
case. Use `--json` for the timing range and size of each generated script.
The runner checks stdout, stderr and exit status on every run. It alternates
launch order, includes process startup and excludes compilation.

One run on Windows 10 AMD64 with `CPython 3.12.0 -I -S -OO`, generated release
scripts and `rustc 1.98.1 -O`. The smaller cases are sensitive to process
startup and host load. These numbers describe this machine.

| Case | Native | Python | Slowdown | Script size |
| --- | ---: | ---: | ---: | ---: |
| fib(32) | 0.02540 s | 1.41624 s | 55.8× | 992 B |
| hello world | 0.01770 s | 0.04484 s | 2.5× | 595 B |
| loop 2M | 0.02007 s | 0.51504 s | 25.7× | 985 B |
| string 20k | 0.02066 s | 0.08634 s | 4.2× | 9,086 B |

## Contributing

Start with a small Rust program and its observed behaviour. The
[development guide](docs/DEVELOPMENT.md) maps each compiler pass to its
implementation, explains how to add regression cases and lists open work.

## License

[MIT](LICENSE). Third-party corpus sources retain their original terms
and [attribution](corpus/README.md).
