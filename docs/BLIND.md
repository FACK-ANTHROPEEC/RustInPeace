# Independent compiler comparisons

Use [blind.py](../tools/blind.py) after development stops for a round. It
compares two archived compilers on identical inputs. The [existing
corpus](../corpus/README.md) and previous rounds are regression material.
Once developers have inspected these results, the inputs are no longer blind.

See the [paired evaluation](EVALUATION.md) for the frozen measurements,
known limitations and post-inspection replays.

## Freeze both compilers first

Keep the previous bundle intact. The example assumes that bundle already
exists at `target/v2.0.0/rustinpeace.pyz`. Use a fresh output directory for each
round under the same parent. Retain these directories to exclude earlier
rounds. The tools use only local files and Python's standard library.

```sh
python tools/bundle.py -o target/next.pyz
python tools/blind.py prepare --baseline target/v2.0.0/rustinpeace.pyz --candidate target/next.pyz --out target/blind/round-1
python tools/blind.py prepare --crates --baseline target/v2.0.0/rustinpeace.pyz --candidate target/next.pyz --out target/blind/packages-1
```

Preparation never invokes either compiler bundle. Each directory gets copies
of both bundles, a JSON manifest and its SHA-256 digest. Record the printed
digests independently. The manifest records Python and rustc versions,
evaluation tool and archive hashes, exclusions and every selected source.
The run verifies the artifacts and reconstructs the selection before compiling.
These checks catch accidental changes. They cannot authenticate a replaced
manifest and digest together.

Use only a trusted local Rust toolchain, document tree, crate cache and
compiler bundles. The standard library round executes programs. Fresh working
directories, closed stdin, timeouts and Python isolation flags do not provide
an OS sandbox. Use a disposable isolated environment for execution if needed.

```sh
python tools/blind.py run target/blind/round-1 -j 3
python tools/blind.py run target/blind/packages-1 -j 3
```

The tool refuses to overwrite an existing result stream. To reproduce a
round, copy its two archives, manifest, digest and any `inputs/` directory to a
fresh directory, retain the same tools and local data, then run that copy.
Label repetitions as reproductions.

## Program behavior

This round reads English rustdoc Playground links in the installed
`share/doc/rust/html/std` tree. No Playground requests are sent. Cases must
have a main function and an assertion. The filter excludes tokens associated
with external I/O, unsafe code, platform configuration and several sources of
nondeterminism. It may exclude benign programs too. Only the leading rustdoc
`#![allow(unused)]` wrapper is removed from the decoded source. Inputs retain
their original imports, assertions and declarations.

The tool removes whole-program duplicates conservatively using fingerprints
that ignore whitespace, comments and the wrapper. This heuristic can merge
programs differing in literal text and cannot detect every semantic duplicate.
Exclusions include repository examples, tests, the external corpus, installed
Book and Rust By Example playgrounds and prior sibling rounds. The
[historical fingerprints](../tools/std_seen.sha256) cover the 100 programs
in the previous standard library audit, whose original manifest SHA-256 was
`f1b905b21dc5d17129486ba83fbb414fc6311419c73af681f13712593577f961`.

The first eligible page in sorted path order owns each duplicate. Within
each of seven page groups, source SHA-256 determines ascending order. Selection
cycles through the nonempty groups in alphabetical order until 560 cases have
been selected. The groups cover collections, iteration, numbers, sequences,
text, values and variants. They describe documentation pages, not guarantees
about the exercised features. The tool fails if the eligible pool is too small.

Each case must build with rustc using the Playground edition (default 2024)
and run successfully twice with the same output. The two compilers then
receive that exact source through `compile_source` in default debug mode.
Each emitted script runs under `python -I -S` in a fresh working directory.
Comparison checks exit status and both output streams, converting CRLF to LF.
It cannot establish equivalence of unobserved internal state. Programs that
only assert a condition supply evidence solely for the checked condition.

## Library compilation

The optional [crate survey](../tools/cached_crates.py) requires Python 3.11+
and the local sparse crates.io cache under Cargo home. It checks downloaded
archive hashes against non-yanked entries in the local crates.io index. It
uses no private workspace directories or private registries. There is no
network fallback. Selection takes all eligible names, picking the first
eligible archive in filename order per name. Previous sibling surveys exclude
the entire package name.

Eligible library packages declare MIT or Apache-2.0 among their license
terms, use `src/lib.rs`, and have no build script, build dependencies,
procedural macro target or mandatory normal dependencies, including
target-specific dependencies. Optional dependencies stay disabled. Archives
are limited to 4 MiB compressed and 1 MiB of Rust source under `src/`.
The manifest records version, crates.io URL, archive hash, license and source
file count. Its single/multiple grouping counts Rust files under `src/`,
including any disabled modules.

The reference invokes rustc directly with `--crate-type=lib --emit=metadata`
and no enabled features. It supplies the package name, version, crate name
and manifest directory in the environment. Cargo's full build environment
is outside this check. The archived compilers resolve the original manifest
with `library=True, defaults=False`, check the library and emit Python.
The survey never runs the generated Python, project binaries, Cargo build
scripts or third-party procedural macros. A pass means compilation succeeded.
It says nothing about library runtime behavior. If two archive paths
collide during extraction, the package remains in the result stream as
`extraction_collision` and both compiler outcomes are unscored. Retain the
exact tool versions from the original run when reproducing a frozen survey.
The first local package survey keeps those files in its `protocol/` directory.

## Interpret the reports

`results.jsonl` contains one record per input in manifest order. Failed native
references remain visible with both compiler results marked `unscored`.
There are no replacement samples. `report.json` records native outcomes,
compiler outcome counts, paired gains and regressions by input ID, per-group
counts and the SHA-256 digests of the manifest and results.

Report both the original selection size and the valid reference denominator.
Separate ordinary compile errors, compiler internal errors, timeouts, runtime
errors and output mismatches. Review paired regressions even when the net
pass count rises. Exit status zero indicates a completed measurement with
at least 500 valid programs or 30 valid package references. Set release
criteria separately and before running the survey.

Never add these two scores together. Documentation examples and locally
cached dependency-light libraries are both biased samples. Neither estimates
the percentage of all Rust packages that will work.

## Separate randomized differential check

[batch_diff.py](../tools/batch_diff.py) generates bounded workloads from
seeds independently of the document and package surveys. Its default plan
contains **200 compiled Rust programs and 10,000 generated function calls**.
Each seed determines one function and one call. It selects one of ten
families by residue and uses a private random generator. Families include
signed arithmetic, wrapping conversions, loop control flow, enum patterns,
iterator adapters, vectors, ordered maps, generics, references and Unicode.
Calls in a group share a program and a potential build failure.

```sh
python tools/batch_diff.py --seed 810000 --count 10000 --width 50 --baseline target/v2.0.0/rustinpeace.pyz --candidate target/next.pyz --out target/batch-diff -j 3
python tools/batch_diff.py --show 810007
```

The output directory must be new. It receives both archives, every generated
source and a manifest before execution. The harness uses the same isolated
workers and reference runner as the program survey. Each program prints
ordered seed/value pairs. A wrong value counts against its own seed.
Missing, duplicate or out-of-order tags, extra output, a process failure or
a rejected build block scoring for the affected group. In that situation
`blocked_by_*` describes how many observations are unavailable. It cannot
identify how many individual functions caused the group failure. A failed
native reference leaves the entire group unscored.

`report.json` separates program outcomes and input counts. Each
`results.jsonl` record includes a program's seeds and the individual values
where available. Exit status zero requires a match for every requested
candidate observation. Use `--show SEED` to inspect one function. Use the
saved group source for exact reproduction, especially for compile errors.
