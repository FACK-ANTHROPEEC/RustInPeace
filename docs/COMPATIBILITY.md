# RustInPeace compatibility notes

The compiler aims to accept useful, ordinary Rust programs with observable
behaviour that agrees with `rustc`. Each link below is a runnable example
or a regression test. The links illustrate a supported subset. A successful
check gives no guarantee of Rust soundness or complete language compatibility.

## Source and build model

| Area | Supported | Boundary |
| --- | --- | --- |
| [Files](../tests/test_resources.py) | UTF-8 source, nested modules, `#[path]`, relative `include_str!` and `include_bytes!`, source locations | Source includes read local files. No dependency fetching or generated build-script output |
| [Packages](../tests/test_package_targets.py) | Library, binaries, integration tests, default binary, local features, target requirements, package metadata | No general Cargo workspace or lockfile resolution. Python 3.9 and 3.10 use a smaller TOML reader |
| [Path dependencies](../tests/test_path_dependencies.py) | Transitive local libraries, shared types, aliases, feature unification and forwarding, optional dependencies, test-only dev dependencies | Requires a local path for enabled libraries. No registry, Git, semver requirements, build scripts or target-specific dependency tables |
| [Configuration](../rustinpeace/configuration.py) | `test`, `debug_assertions`, `windows`, `unix`, `feature`, host OS, family, architecture, endian, `all`, `any`, `not`, selected `cfg_attr` | Host configuration and a fixed 64-bit pointer-width model. No cross compilation |
| [Test driver](../tests/test_project.py) | Free `#[test]` functions, return status, expected panic substring, ignored tests and filtering | Sequential execution, limited libtest options, no doc tests |
| [Names](../tests/parity/401_scoped_aliases.rs) | Module-relative names, visibility, local aliases, re-exports, nested imports, enum globs and standard library aliases | Flattened namespaces approximate Rust lookup. Complex re-export chains and overlapping globs can differ |
| [Macros](../tests/test_resources.py) | A subset of `macro_rules!`, repetition, common formatting and assertion macros, `concat!`, `stringify!`, `cfg!`, `file!`, `line!`, `column!` | Limited expansion and hygiene. No procedural macros. `env!` is limited to package name, version and crate name |

The source parser accepts syntax shared by several Rust editions. The usual
native reference uses Rust 2021. The `edition` field of a package does not
switch on an edition-specific Rust parser. The differential runner selects
2015 for the unmodified N-queens program.

## Types, control flow and ownership

- [Initialization and moves](../tests/parity/070_branch_init.rs) cover
  delayed bindings, branch joins, loop edges, partial moves, field-wise
  reinitialization and wildcard places. A read requires a value on all
  reaching paths. Immutable reassignment is checked separately.
- [References](../tests/parity/150_nested_reborrow.rs) track local owners,
  projected fields, live holders, reborrows and some returned references.
  [Aliases with lifetimes](../tests/parity/300_alias_regions.rs) retain
  source relationships. Indexed projections can overlap conservatively.
  Complex higher-ranked lifetimes, interior mutability and arbitrary
  aliasing through generic containers remain outside this model.
- [Closures](../tests/parity/160_move_closure.rs) support captured places,
  `move`, shared and mutable access, consuming calls, return annotations
  and contextual parameter inference. Generic function bounds and closure
  lifetime inference cover a subset of Rust.
- [Pattern matching](../examples/match_enhance.rs) handles nested tuple,
  tuple-struct, record, enum, reference and or-patterns in common positions.
  Exhaustiveness uses finite constructors with guards excluded from coverage.
  Integer ranges and slice patterns do not have full Rust coverage analysis.
- [Generics](../examples/generics.rs) include function and impl parameters,
  selected trait bounds, explicit type arguments, placeholders, type aliases,
  defaults and associated types for iterators. Dynamic dispatch is limited.
  There is no full coherence, specialization, generic-trait or const-generic
  solver. Parts of generic arithmetic use the available body type information
  without native monomorphization.
- [Constants](../tests/test_constants.py) support typed arithmetic, casts,
  arrays, tuples, selected records, branching, loops and a subset of
  `const fn`. Evaluation has budgets for steps, call depth and materialized
  elements. Pointer evaluation and the full native const interpreter are absent.
- [Drop](../tests/parity/100_drop_transfer.rs) uses explicit scope cleanup.
  Fields, variants, nested containers, moved slots, replacement, early exits
  and selected iterator paths have targeted tests. Temporary lifetime
  extension, partial consumption of lazy adapter chains and panic unwinding
  can still differ. Do not use this implementation for resource-safety proofs.

The checker models ordinary safe Rust. An accepted `unsafe` block has no
native memory model behind it. Raw pointers, FFI, target layouts and
undefined behaviour are outside the project.

## Values and standard library

| Area | Examples and semantics | Known differences |
| --- | --- | --- |
| [Numbers](../tests/test_codegen_release.py) | Integer widths from 8 to 128 bits, signed and unsigned casts, checked dev arithmetic, wrapping release arithmetic, truncating integer division, `f32` and `f64` | Inference can diverge for nested generic or numeric expressions. Python floating-point formatting and library functions may round differently |
| [Strings](../tests/test_literals.py) | UTF-8 lengths and slice boundaries, scalar `char`, raw literals, escapes and bytes | Python Unicode tables can differ by Python version. Some checks allow `str` and `String` coercions more broadly than Rust |
| [Formatting](../tests/test_formatting.py) | Named and positional fields, capture, alignment, precision, integer bases, `Debug`, selected custom `Display` and `Debug` implementations | Formatter flags and builders cover a subset. Some parsing errors use a string-like representation |
| [Sequences](../examples/slicing.rs) | Arrays, vectors, borrowed slice views, mutable splits, search, sorting, cloning, truncation and element replacement | No allocation layout or capacity guarantees. Stable and unstable sorting share a Python implementation |
| [Ordering](../examples/leaderboard.rs) | Derived record and enum ordering, `Ordering`, `Reverse`, callbacks, extrema and partition points | No general user-defined `Ord` implementation model. Comparator call order in a sort can vary |
| [Maps](../tests/parity/413_map_index.rs) | `HashMap`, `BTreeMap`, `HashSet`, entry operations, shared indexing, mutable views and ordered traversal | Hash iteration order is unspecified. Tree operations use Python storage with sorted views. Hashing and complexity differ |
| [Iteration](../examples/iterators.rs) | Borrowed and consuming iteration, lazy transformations, short-circuiting, `collect`, selected custom `Iterator` and `IntoIterator` implementations | No complete iterator trait hierarchy or general double-ended traversal |
| [I/O](../tests/test_word_index.py) | File reads and writes, text and byte input, locked stdin, buffers, cursors, `write!`, fallible entry points and process arguments | OS errors, non-Unicode paths and terminal behaviour vary. The runtime operates on the host filesystem |
| [Testing](../examples/readings) | Assertions, expected panics, Result tests, filtering and captured output | Different failure presentation, no thread scheduling, no backtrace equivalence |

There is no async runtime, thread implementation, network stack or registry
of arbitrary third-party crates. For exact method support, consult
[the checker map](DEVELOPMENT.md#checker-responsibilities) and the
[standard library import table](../rustinpeace/mini_std.py).

## What the measurements mean

- `tools/parity.py --rp-only` compares checked-in cases with recorded
  outcomes. `--require-rustc` compiles them with a live Rust compiler.
  A rejection case verifies the requested error codes. A panic case checks
  exit status, output before the panic and the requested message fragment.
- `tools/differential.py` adds generated programs, repository examples and
  the external corpus. Reproducing every output in this set leaves many
  possible programs untested.
- `tools/stress.py` checks whether the compiler handles corrupted input
  without an internal failure. A successfully processed mutation may be
  either accepted or diagnosed.
- `benchmarks/bench.py` measures separate processes on the current machine.
  The results include startup. Native optimization can eliminate work from
  a small benchmark. Use the numbers to compare these specific programs.
