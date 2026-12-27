# Generic Rust across a seven-package workspace

The [offline comparison](../tools/generic_workspace.py) builds one
command-line application, one local metrics library and five published
crates. All five dependencies use their published manifests and complete
library sources. The script verifies the archive SHA-256 before extraction.
The project has no registry or network requirement during compilation.

## What runs

The application takes a reference string and a list of candidate strings.
It computes a distance for each candidate, checks for palindromes and
indents the labels. A queue keeps the six most recent distances for sorting.
The application reads command-line strings at runtime.

| Published crate | Role | Inline tests per profile |
| --- | --- | ---: |
| [edit-distance 2.2.2](https://crates.io/crates/edit-distance/2.2.2) | Compare two independently inferred `impl AsRef<str>` arguments | 0 |
| [palindrome 0.1.1](https://crates.io/crates/palindrome/0.1.1) | Check a full string and the words within it via `impl Display` | 0 |
| [indent 0.1.1](https://crates.io/crates/indent/0.1.1) | Format every nonempty line with `Into<Cow<'a, str>>` | 9 |
| [queue 0.3.1](https://crates.io/crates/queue/0.3.1) | Generic `From<Vec<T>>`, capacity selection and FIFO eviction | 19 |
| [bubble-sort 0.2.0](https://crates.io/crates/bubble-sort/0.2.0) | Clone and sort a borrowed generic slice | 1 |

The local metrics crate holds the reference string in `Distance<'a>` and
defines a trait with an associated type. The application calls it through
`S: Score<Value=V> + 'a`. The compiler infers `V` from the implementation
in the other crate. Both string analysis dependencies are transitive.
The root supplies [path patches](LIBRARIES.md#local-cratesio-patches)
for crates.io requirements. Cargo generates a lockfile before either build.

## Reproduce

Use Python 3.11+, Cargo and rustc. Place the five original archives
in one directory using their published names, for example
`queue-0.3.1.crate`. A Cargo cache directory containing all five files
works. No archive is downloaded by the comparison tool. Run the following
from the repository root with a new output directory.

```sh
python tools/generic_workspace.py path/to/archives target/metrics-run --seed 792457 --count 1536
python -IS -X utf8 target/metrics-run/client/debug.py kitten sitting mom loop
python -m rustinpeace run target/metrics-run/client --release -- kitten sitting mom loop
```

Both invocations print the same lines.

```text
"> sitting" 3 (false, false)
"> mom" 6 (true, true)
"> loop" 6 (false, false)
[3, 6, 6]
```

Use `--compiler path/to/compiler.pyz` to test a particular zipapp. The
generated application runs independently of the compiler and native Rust.
The comparison uses offline locked Cargo in debug and release, then runs
the generated Python with `-IS -X utf8`. It requires success, empty stderr
and identical nonempty stdout after CRLF normalization. The report includes
a SHA-256 of the combined output for each profile.

## Recorded evidence and limits

Windows, Python 3.12.0, rustc 1.98.1. The development projects were known.
After freezing the compiler, the command above produced 1,468 distinct
candidate strings across 31 invocations per profile. Both profiles matched
native output. A previous run exposed a Debug formatting difference for
combining marks. The runtime now escapes Unicode nonspacing and enclosing
marks. Python and Rust still have different Unicode property tables.

The inline tests were also run separately from the original library roots
using `rustc --test` and `compile_file(..., require_main=False, test=True)`.
Names and results matched for all 29 tests in both profiles. These runs
exclude doctests, benchmarks and external integration tests. Package-wide
test resolution for edit-distance and indent requires additional development
dependencies (quickcheck and criterion respectively).

| Separate measurements | Before | After |
| --- | ---: | ---: |
| Default library builds for 41 cached utility releases | 5 | 10 |
| Fixed utility panel, 33 native-valid cases with default features disabled | 3 | 7 |
| Other cached panel, 89 native-valid cases with default features disabled | 42 | 42 |

The utility panel overlaps the default-build set and excludes indent.
The other panel had 103 candidates, of which 14 failed native compilation
and were unscored. None of the panels lost a previous pass. Panel results
measure compilation only and can include libraries with no executable
output. The groups are selected samples and cannot predict registry-wide
compatibility. See [independent language tests](../tests/test_generic_contracts.py)
for positive and negative coverage.

| Snapshot | Zipapp SHA-256 |
| --- | --- |
| Before | `4d51cfafdb7218ec743640502f41e7f5298b32c9a891cc33786b7d34ca5790d9` |
| After | `6fbcc62b1cf0c1ab043ebdae0b0a70621776cdd9d28b0b026682fdc7b9275aa0` |
