# RustInPeace portable examples

This archive includes the portable compiler, five Rust projects and six
ready-to-run Python programs. Extract it to a new directory. Run the following
commands from that directory with Python 3.9 or newer. No installer, Rust
toolchain or network access is required.

## Run the compiled programs

```sh
python -I -S release/leaderboard.py
python -I -S release/maze.py examples/data/maze.txt
python -I -S release/readings.py 10 -2 5 -4
python -I -S release/word-index.py examples/word-index/sample.txt
python -I -S release/summary.py examples/word-index/sample.txt
python -I -S release/railboard.py 08:15
```

Maze finds a shortest path through a text grid. Try editing the input file.
Place one `S` and one `E`, use `#` for walls and `.` for open cells and keep
all rows the same width. Omit the file argument to use the embedded maze.

The leaderboard embeds the scores. Railboard embeds the timetable and
displays the next three departures on a single service day. Word Index and
Summary also accept `-` to read UTF-8 from standard input. Each script in
`release/` is self-contained. Copy just the script and any desired input data
when moving it elsewhere.

## Edit and rebuild

Change a departure in `examples/railboard/schedule/src/departures.txt`.
Then rebuild from the four local Rust packages and inspect their dependencies.

```sh
python -I -S rustinpeace.pyz --version
python -I -S rustinpeace.pyz check examples/railboard
python -I -S rustinpeace.pyz --emit deps examples/railboard
python -I -S rustinpeace.pyz build --release examples/railboard --features compact,clock12
python -I -S target/release/railboard.py 12:00
```

New builds go into `target/`. The supplied programs in `release/` stay intact.

## Run the Rust tests

```sh
python -I -S rustinpeace.pyz test examples/leaderboard.rs
python -I -S rustinpeace.pyz test examples/maze.rs
python -I -S rustinpeace.pyz test examples/readings -- --include-ignored
python -I -S rustinpeace.pyz test examples/word-index --all-features
python -I -S rustinpeace.pyz test examples/railboard
```

RustInPeace implements a subset of Rust. Type and ownership checking
can disagree with rustc. External registries, build scripts, native code and
arbitrary third-party crates are unsupported. Compile and run trusted
sources only. The compiler can read local source files and assets, and
compiled programs can access files at runtime.

The MIT license is included in this archive. The compiler source is stored
as readable Python modules inside `rustinpeace.pyz`, a standard ZIP file.
