# Python-related Rust code on RustInPeace

[The comparison driver](../tools/python_ports.py) compiles four Rust
clients and compares the generated programs with native Rust. The targets
were chosen during development. This is a reproducible integration check
on known code with fresh inputs. It cannot estimate coverage of crates.io
or establish equivalence with CPython.

## Scope of each client

| Client | Published source | Code used and exercised |
| --- | --- | --- |
| Binary | [rustpython-common 0.6.0](https://docs.rs/crate/rustpython-common/0.6.0/source/src/binascii.rs) | Eight of ten public functions in `src/binascii.rs`. Hex encoding and decoding, CRC-HQX, Base64 decoding, quoted-printable and uuencode in both directions |
| Text | [textwrap 0.16.4](https://docs.rs/crate/textwrap/0.16.4/source/src/) | Complete `indentation.rs` and `line_ending.rs`. Indent, dedent and iterate lines |
| Text | [difflib 0.4.0](https://docs.rs/crate/difflib/0.4.0/source/src/utils.rs) | Complete `utils.rs`, calling all five public helpers. Sequence matching and complete diffs remain outside this check |
| Ruff | [ruff_python_stdlib 0.0.25](https://docs.rs/crate/ruff_python_stdlib/0.0.25/source/src/) | Six complete files in `src` covering `builtins`, `keyword`, `logging`, `path`, `str` and `typing`. Includes version-dependent builtin inventories |
| Words | [shlex 1.1.0](https://docs.rs/crate/shlex/1.1.0/source/) and [shell-words 1.1.1](https://docs.rs/crate/shell-words/1.1.1/source/) | Both full library crates, with unchanged published manifests and library sources. A Cargo client uses renamed dependencies to split, quote and join text |

RustPython supplies actual interpreter code. The Ruff files are Python
tooling. The two tokenizer crates implement related shell parsing APIs
and can give different answers for the same input. The client only prints
the strings. Keep the historical releases for testing and never execute
their output as shell commands.

The first three clients use new module roots. The binary client takes
lines 12-185, 194-353 and 367-702 inclusive, preserving the original bytes.
It omits the imports and two functions requiring other crates
(`crc32` and `b2a_base64`). The other module files are copied whole.
None of these clients builds the RustPython or Ruff workspace. The full
difflib package still needs wider generic bounds. Newer shlex releases
1.3.0 and 2.0.1 encountered unsupported `#[non_exhaustive]` handling.

## Reproduce offline

Use Python, rustc and Cargo. The recorded run used Windows, Python 3.12.0
and rustc 1.98.1. Prepare a directory containing the six unpacked releases
listed above. Each directory must retain the published name and version,
such as `target/pyports/rustpython-common-0.6.0/src/binascii.rs`.
The archive URL template is
`https://static.crates.io/crates/{name}/{name}-{version}.crate`.
Preserve line endings. The driver checks SHA-256 for every source file
and manifest it uses before copying it into a temporary build directory.
It does not download anything. Run from the repository root.

```sh
python tools/bundle.py -o target/pyports/rustinpeace.pyz
python tools/python_ports.py target/pyports --compiler target/pyports/rustinpeace.pyz --seed 417207 --count 192 --report target/pyports/comparison.json
python -m rustinpeace test --lib target/pyports/shlex-1.1.0
python -m rustinpeace test --lib target/pyports/shell-words-1.1.1
```

Omit `--compiler` for the working tree. To compare another snapshot, use
the same inputs with its own `.pyz` and a different report path. Change
the seed for new data. The count specifies random draws before adding
fixed edge cases and removing duplicates. Keep the count moderate since
the Words client passes its data on the command line.

## Try RustPython on your own input

This mode requires only the unpacked `rustpython-common-0.6.0` directory
and Python. Use a dedicated output directory. The command writes the
selected module, a Rust command-line client and the generated Python file.

```sh
python tools/python_ports.py target/pyports --build-binascii target/pyports/bytes
python -IS -X utf8 target/pyports/bytes/binascii_demo.py hex RustPython
python -IS -X utf8 target/pyports/bytes/binascii_demo.py base64-decode SGVsbG8= "??"
```

The first example prints `52757374507974686f6e`. The second prints
`Ok([72, 101, 108, 108, 111])` and `Err(Base64(OnlyBase64DataAllowed))`.
Inputs are UTF-8 command-line arguments. Decoders show Rust byte arrays
or Rust errors. Run without arguments to list all eight operations.

## Recorded comparison

Each row runs in debug and release. The Words client also disables the
default features of both dependencies in a second configuration. The
client itself always uses std. Native references use rustc or offline
Cargo. Generated Python runs under `python -IS -X utf8`. Both programs must
exit successfully with empty stderr and the same nonempty stdout after
CRLF normalization. Reports record a digest of the compared output.

| Configuration | Distinct inputs per run | Before | After |
| --- | ---: | ---: | ---: |
| Binary | 210 | 0/2 | 2/2 |
| Text | 215 | 0/2 | 2/2 |
| Ruff | 215 | 0/2 | 2/2 |
| Words, std | 206 | 0/2 | 2/2 |
| Words, default features disabled | 206 | 0/2 | 2/2 |

These ten runs reuse data across profiles and feature settings. The
before snapshot failed during compilation in each configuration. The
seed above was selected after building the second compiler archive.

| Compiler snapshot | SHA-256 of zipapp |
| --- | --- |
| Before | `c25680b8a5cdcad4ed936864479dcfce581ae561b594362aed0f1343c4b66e83` |
| After | `4d51cfafdb7218ec743640502f41e7f5298b32c9a891cc33786b7d34ca5790d9` |

Separate upstream unit test runs matched native test names and results
for shlex (4), shell-words (13), indentation (13) and line endings (3).
These counts exclude doctests. The two tokenizer suites also matched
with default features disabled.

An additional check outside the four clients built a Cargo application
calling `unidecode 0.3.0` through a renamed dependency. Its 65,535-entry
static string table previously failed type checking. Native and Python
output matched for 63,490 single-character arguments, covering every
nonzero Unicode scalar through U+FFFF plus U+10000, U+1F600 and U+10FFFF.
This library is a port of a Perl module and is excluded from the table.

[Independent language tests](../tests/test_python_ports.py) exercise
interval exhaustiveness, generic item types, borrowed views, string
boundaries, typed chunks and unsafe call diagnostics. See the
[compatibility notes](COMPATIBILITY.md) for remaining type and runtime
limitations.
