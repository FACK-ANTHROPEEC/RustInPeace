# Rust libraries and workspaces

RustInPeace checks the library with its own imports, features and prelude
before linking a copy into the consumer. An exported macro may produce
code only when a downstream crate invokes it. A successful library build
alone gives limited evidence about the generated program.

For a source-pinned comparison covering two tokenizer dependencies and
selected Python-related modules, see [Python ports](PYTHON_PORTS.md).

## Run a two-package workspace

The [client](../examples/bounded-readings/client/src/main.rs) depends on
[a library](../examples/bounded-readings/ranges/src/lib.rs) under the alias
`levels`. The [workspace](../examples/bounded-readings/Cargo.toml) supplies
the package edition, version and dependency path. Version requirements are
checked against the selected package. Both packages have independent
preludes. The library uses `#![no_std]`, explicitly imports `alloc`, and
calls `core::cmp`. Its exported macro resolves `$crate` to the defining
library even through the renamed dependency.

```sh
python -m rustinpeace check examples/bounded-readings/ranges --lib
python -m rustinpeace run examples/bounded-readings/client -- -99 -5 2 40
python -m rustinpeace run examples/bounded-readings/client --features signed -- -99 -5 2 40
```

The first client run limits readings to 0 through 10. The second forwards
`signed` across the dependency edge, lowering the floor to -10. The
[comparison](../tests/test_library_configuration.py) builds both variants in
a temporary copy, checks debug and release output, and runs offline Cargo
when installed. The preceding build failed while resolving inherited package
metadata.

## Local crates.io patches

The package or workspace root may supply local versions for direct and
transitive registry requirements. Keep published dependency manifests
unchanged. Paths in this table are relative to the declaring root.

```toml
[patch.crates-io]
codec_local = { package = "codec", path = "../codec" }
```

The patch key is independent of the import name on each edge. A package
requested under two aliases still shares its types, implementations and
enabled features. Explicit path dependencies retain their paths.
Without a lockfile the offline resolver requires one compatible local
patch per registry dependency. With a lockfile, the requester must have
an edge to that local package version. A locked registry entry continues
to require a verified directory source. Lockfile parsing needs Python
3.11 or later. See the [workspace comparison](GENERIC_WORKSPACE.md).

## Locked Cargo directory sources

Python 3.11+ can consume the file layout produced by `cargo vendor`. The
project must already have its dependencies on disk, a version 3 or 4
`Cargo.lock`, and a source replacement in `.cargo/config.toml` or
`.cargo/config` under the package or workspace root. For example, a project
with a directory called `vendor` can use the following configuration.

```toml
[source.crates-io]
replace-with = "vendored-sources"

[source.vendored-sources]
directory = "vendor"
```

A dependency such as `codec = { package = "my-codec", version = "1" }`
keeps the usual Cargo spelling. [The resolver](../rustinpeace/vendor.py)
looks up the requester in the lockfile, follows its recorded dependency
edge, checks the declared version requirement, then locates the matching
`name-version` or `name` directory. It compares the package checksum in
`.cargo-checksum.json` with the lockfile and verifies the listed file hashes.
Treat the project, its configuration and its vendor metadata as trusted
local inputs. These consistency checks cannot authenticate a modified
manifest, lockfile or vendor index.

[Coverage](../tests/test_directory_source.py) includes simultaneous versions,
aliases, transitive edges, changed files and missing locked dependencies.
There is no network access during compilation, lockfile generation or
update, Git resolution, procedural macro execution or build script support.
Full Cargo source replacement chains, non-local patches and registry
mirrors remain unsupported.

## Library language boundaries

- [Macro expansion](../tests/test_crate_macros.py) covers lexical scopes,
  exported rules, external files, selected macro imports, item and metadata
  captures, and opaque fragment forwarding. Hygiene, grouped imports mixing
  values and macros, and macro re-exports remain partial.
- [Parameterized traits](../tests/test_crate_traits.py) support selected
  generic methods, associated type bounds, defaults and parent trait
  substitutions. Multiple implementations on one type head, arbitrary
  predicates and generic associated types remain limited.
- [Signatures](../tests/test_crate_signatures.py) include explicit receivers,
  nested references, named function-pointer parameters, selected qualified
  projections and transitive lifetime constraints. This is an approximate
  borrow checker.
- [Prelude selection](../tests/test_crate_prelude.py) changes available
  Rust names and traits. The runtime still requires CPython. The set of
  modeled library APIs is listed in [mini_std.py](../rustinpeace/mini_std.py).
- [Conditional compilation](../tests/test_library_configuration.py) applies
  before loading disabled resources. Environment macros expose only selected
  Cargo metadata. The compiler does not read arbitrary process variables.

## External measurements

The [previous evaluation](EVALUATION.md) used the baseline below as its
delivered compiler. This pass froze a candidate before running either
library comparison. The [protocol](BLIND.md) disables default features and
uses `rustc --crate-type=lib --emit=metadata` as the reference. Project
binaries and third-party build scripts are never run by the survey.
Failures stay in the record. The library groups come from distinct sets of
names. Repeating both comparisons with the delivery archive produced the
same pass and fail classifications.

| Library group | Drawn | Valid native | Baseline | Candidate | Nonempty Python scripts from candidate |
| --- | ---: | ---: | ---: | ---: | ---: |
| Previously examined packages | 67 | 65 | 0 | 2 | 0 |
| Additional public packages | 103 | 89 | 38 | 42 | 0 |

**All successful outputs in these two surveys were a single newline.**
The first two successes were macro libraries. Many packages in the second
group were early placeholder releases or had their APIs disabled by the
feature configuration. A count of successful checks would substantially
overstate usable library coverage. The first group excluded a native
compile error and an extraction collision. The second retained 14 native
compile errors as unscored. No previously passing package was lost.

The second sample used the local sparse crates.io index, excluding all
67 previous names. The preparation script selected the highest stable
non-yanked version per remaining eligible name without mandatory non-dev
dependencies, subject to name exclusions recorded in the local script.
This can select very old releases. The 157 selected public archives were
checked against index hashes and kept in a separate cache. The same
[package filters](../tools/cached_crates.py) retained 103. The selection
plan predates compiler execution. This is a convenience sample.

### Additional utility libraries

After the delivery freeze, a separate exploratory panel used 97 manually
chosen names from mathematics, text processing, containers and small
utilities. This set excluded both earlier groups. The selection used the
highest stable, non-yanked version in each public index record. Of the
97 names, 24 were not found, 32 required dependencies, seven failed the
ordinary package filters, and one archive had a duplicate path. All 33
remaining packages compiled with native Rust. No input was replaced.
The name list was fixed before running either compiler. This small manual
sample does not represent the registry.

| Utility packages | Valid native | Baseline | Delivery |
| --- | ---: | ---: | ---: |
| Single file | 17 | 2 | 3 |
| Multiple files | 16 | 0 | 0 |

Both bundles compiled `clamp` 0.1.0 and `levenshtein` 1.0.5. Only the
delivery build compiled `maplit` 1.0.2. Its short output contains a
helper function. The exported macro requires a client to demonstrate
expansion. The separate consumer described below exercises the three
libraries together. Other methods and other macros remain unverified.

### Downstream checks

In a separate integration project, Cargo generated a lockfile and a
versioned vendor directory from the cached, unchanged `cfg-if` 1.0.5
archive. The program imported it under an alias with version requirement
`1`. Two independent features selected one of three functions through its
exported macro. For neither, second, first and both features the observed
results were 47, 31, 20 and 20. Both RustInPeace modes matched offline
locked Cargo for all four configurations. This demonstrates actual macro
consumption. The other previously examined macro library has only a
compile check. These checks do not establish foreign-function support.

The word-distance project uses an unmodified Cargo vendor tree of the
three utility libraries. Its client calls `levenshtein` on a word and
three candidate strings, builds an ordered map with `btreemap!`, and
uses generic `clamp` to bound the displayed scores. Exact version
requirements, the lockfile and Cargo directory replacement were left
in place. Both generated modes agreed with the native Cargo debug
build on 64 inputs including empty text, Unicode, long strings and
seeded mixtures. Exit status, stdout and stderr matched in all 128
comparisons after newline normalization. This client was written after
inspection and is an integration check, separate from the panel.

The two-package workspace above also matched offline Cargo in both modes
for two feature selections. Local machine-readable evidence is in
`target/crate-work/consumers.json`. External library files remain in the ignored local build
directory. The offline `word-distance.zip` package includes its own
vendor tree, licenses, source provenance and `comparison.json`.

### Build records

The following paths are relative to `target/crate-work/`. Large archives,
downloads, manifests and logs are local artifacts excluded from Git.

| Build | Archive | SHA-256 |
| --- | --- | --- |
| Baseline | `base.pyz` | `5cc86df2443ab81173545e751c0f201db741aa2ec347c17f459838beb38ed3b5` |
| First freeze | `frozen.pyz` | `b2cda60f975a2a322028e3fff8807d117771bd97b21eb9765d978aaa66a92edd` |
| Delivery with directory sources | `rustinpeace.pyz` | `c25680b8a5cdcad4ed936864479dcfce581ae561b594362aed0f1343c4b66e83` |

The [previous documentation sets](EVALUATION.md) were replayed against
their saved native outputs. The delivery build retained every baseline
pass, moving from 167 to 168 of 556 on the first set and staying at 139
of 559 on the second. The final regression runs passed 692 Python tests
and 467 live Rust comparisons. The first freeze also processed 30,000
token mutations with zero internal failures.

The two frozen reports are `known/survey/report.json` and
`unseen/survey/report.json`. Replays are in `known-final/survey` and
`additional-final/survey`. Each directory includes a manifest, its digest,
the input bundles and a JSONL stream including script sizes. The separate
download selection is recorded in `selection.json` with SHA-256
`49818e4ceb01088db0ef0e78b4e5e6ca1456f71e93e774b7fdac33ffec9c0a85`.
