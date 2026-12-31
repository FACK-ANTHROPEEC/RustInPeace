# RustInPeace compatibility notes

The compiler aims to accept useful, ordinary Rust programs with observable
behaviour that agrees with `rustc`. Each link below is a runnable example
or a regression test. The links illustrate a supported subset. A successful
check gives no guarantee of Rust soundness or complete language compatibility.

## Source and build model

| Area | Supported | Boundary |
| --- | --- | --- |
| [Files](../tests/test_resources.py) | UTF-8 source, nested modules, `#[path]`, relative `include_str!` and `include_bytes!`, source locations | Source includes read local files. No dependency fetching or generated build-script output |
| [Packages](../tests/test_package_targets.py) | Library, binaries, integration tests, default binary, local features, target requirements, package metadata | Local workspaces support member selection and inherited fields. Python 3.9 and 3.10 use a smaller TOML reader |
| [Path dependencies](../tests/test_path_dependencies.py) | Transitive local libraries, shared types, aliases, feature unification and forwarding, optional dependencies, test-only dev dependencies | [Version constraints and host cfg tables](../tests/test_crate_projects.py) are supported. [Locked directory sources](LIBRARIES.md) require Python 3.11+. No online resolution, Git fetching, build scripts or procedural macros |
| [Configuration](../rustinpeace/configuration.py) | `test`, `debug_assertions`, `windows`, `unix`, `feature`, host OS, family, architecture, endian, pointer width, vendor, environment, `all`, `any`, `not`, nested `cfg_attr` | Host ABI is inferred from Python. No cross compilation or full target feature model |
| [Test driver](../tests/test_project.py) | Free `#[test]` functions, return status, expected panic substring, ignored tests and filtering | Sequential execution, limited libtest options, no doc tests |
| [Names](../tests/parity/401_scoped_aliases.rs) | Module-relative names, visibility, block-local declarations and imports, aliases, re-exports and enum globs | Flattened namespaces approximate Rust lookup. Complex re-export chains and overlapping globs can differ |
| [Macros](../tests/test_resources.py) | A subset of `macro_rules!`, repetition, common formatting and assertion macros, `concat!`, `stringify!`, `cfg!`, `file!`, `line!`, `column!` | [Cross-crate export and forwarding](../tests/test_crate_macros.py) are partial. Hygiene and fragment parsing have limits. `env!` and `option_env!` use package name, version components and crate name |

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
  and contextual parameter inference. Generic calls and common iterator,
  Option and Result adapters distinguish `Fn`, `FnMut` and `FnOnce`.
  Passing a non-Copy closure by value moves the local. Capture tracking
  through aggregate fields and closure lifetime inference remain limited.
- [Pattern matching](../examples/match_enhance.rs) handles nested tuple,
  tuple-struct, record, enum, reference and or-patterns in common positions.
  Exhaustiveness uses finite constructors with guards excluded from coverage.
  [Array and slice patterns](../rustinpeace/pattern_ir.py) partition lengths
  by exact arity and overlapping prefix/suffix constraints. Named rests and
  disjoint mutable bindings work in the supported cases. [Literal integer,
  byte and character ranges](../tests/test_python_ports.py) partition scalar
  domains at their endpoints, including inside tuples. Arbitrary constant
  bounds, recursive pattern coverage and complex aliasing remain limited.
- [Generics](../examples/generics.rs) include function and impl parameters,
  selected trait bounds, explicit type arguments, placeholders, type aliases,
  defaults and [parameterized traits](../tests/test_crate_traits.py).
  Selected generic methods, supertrait substitutions, [qualified projections
  and lifetime bounds](../tests/test_crate_signatures.py) are supported.
  Dynamic dispatch, coherence, overlapping implementations and const generics
  remain limited. Inference descends through arrays, nested containers and function
  signatures and checks deferred bounds when later uses determine a type.
  [Associated outputs](../tests/test_associated_calls.py) can remain open
  when a generic function is assigned to a variable. For example, after
  `let read = unpack;`, a later `read(packet)` can determine the type of
  `P::Value` in `fn unpack<P: Read>(p: P) -> P::Value`. Each binding
  has one instantiation shared across its calls. Input and output types
  can also flow through `FnMut(I::Item) -> U` and chains of associated
  equalities. Knowing the output alone cannot select the receiver type.
  [Generic contracts](../tests/test_generic_contracts.py) cover selected
  argument-position `impl Trait`, `T: 'a`, trait-associated equalities,
  `where I::Item: Copy` and `where &'a I: IntoIterator<Item=T>`. Shared
  slice views support selected `?Sized + AsRef<[T]>` bounds. Lifetime
  names are tracked separately from erased types. Higher-ranked bounds,
  generic associated types and arbitrary lifetime relations remain limited.
  The checker links item types in `Iterator<Item=T>` and
  `IntoIterator<Item=T>` bounds. Return-position `impl Iterator<Item=T>`
  uses the internal iterator type and lacks full opaque type identity.
  Overlapping implementations and reverse inference from an associated
  type to its owner remain limited. Parts of generic arithmetic use the available body type information
  without native monomorphization.
- [Constants](../tests/test_constants.py) support typed arithmetic, casts,
  arrays, tuples, selected records, branching, loops and a subset of
  `const fn`. Evaluation has budgets for steps, call depth and materialized
  elements. Pointer evaluation and the full native const interpreter are absent.
- [Drop](../tests/parity/100_drop_transfer.rs) uses explicit scope cleanup.
  Fields, variants, nested containers, moved slots, replacement, early exits
  and selected iterator paths have targeted tests. Temporary lifetime
  extension, reverse adapters that need buffering, closure capture cleanup and panic unwinding
  can still differ. Do not use this implementation for resource-safety proofs.

The checker models ordinary safe Rust. An accepted `unsafe` block has no
native memory model behind it. Raw pointers, FFI, target layouts and
undefined behaviour are outside the project. The checker requires an unsafe
context for `String::from_utf8_unchecked` and `unreachable_unchecked`.
The runtime traps on invalid UTF-8 or a reached unreachable path.

## Values and standard library

| Area | Examples and semantics | Known differences |
| --- | --- | --- |
| [Numbers](../tests/test_codegen_release.py) | Integer widths from 8 to 128 bits, signed and unsigned casts, checked dev arithmetic, wrapping release arithmetic, truncating integer division, `f32` and `f64` | Inference can diverge for nested generic or numeric expressions. Python floating-point formatting and library functions may round differently |
| [Strings](../tests/test_literals.py) | UTF-8 lengths and slice boundaries, scalar `char`, raw literals, escapes and bytes, [byte-indexed splitting and truncation](../tests/test_python_ports.py), selected `AsRef<str>` and `Cow<str>` conversions | Python Unicode tables can differ by Python version. Coercions can be broader than Rust. String values lack general copy-on-write mutation and variant matching |
| [Formatting](../tests/test_formatting.py) | Named and positional fields, capture, alignment, precision, integer bases, `Debug`, selected custom `Display` and `Debug` implementations | Formatter flags and builders cover a subset. Some parsing errors use a string-like representation |
| [Sequences](../examples/slicing.rs) | Arrays, vectors, borrowed slice views, mutable splits, search, sorting, cloning, truncation and element replacement | No allocation layout or capacity guarantees. Stable and unstable sorting share a Python implementation |
| [Deque](../examples/maze.rs) | `VecDeque` with both ends, indices, views, range iteration, drain, rotations, collection and contiguous access | Python deque storage. No capacity or ring-buffer layout guarantees. Use a range expression directly in `range` |
| [Ordering](../examples/leaderboard.rs) | Derived record and enum ordering, `Ordering`, `Reverse`, callbacks, extrema and partition points | No general user-defined `Ord` implementation model. Comparator call order in a sort can vary |
| [Maps](../tests/parity/413_map_index.rs) | `HashMap`, `BTreeMap`, `HashSet`, entry operations, shared indexing, mutable views and ordered traversal | Hash iteration order is unspecified. Tree operations use Python storage with sorted views. Hashing and complexity differ |
| [Iteration](../examples/iterators.rs) | Borrowed and consuming iteration, lazy transformations, `Peekable`, `Fuse`, `map_while`, short-circuiting, `collect`, selected custom implementations | Bounds can be conservative. Complex reverse chains may buffer. No full `DoubleEndedIterator` hierarchy |
| [Paths](../tests/parity/427_path_views.rs) | UTF-8 `Path` and `PathBuf`, joins, parents, file names, extensions, display, existence checks and file operations | Uses host separators and Python path handling. No arbitrary OS byte strings, full Windows prefix semantics or general `AsRef` dispatch |
| [I/O](../tests/test_word_index.py) | File reads and writes, text and byte input, locked stdin, buffers, cursors, `write!`, fallible entry points and process arguments | OS errors, non-Unicode paths and terminal behaviour vary. The runtime operates on the host filesystem |
| [Testing](../examples/readings) | Assertions, expected panics, Result tests, filtering and captured output | Different failure presentation, no thread scheduling, no backtrace equivalence |

There is no async runtime, thread implementation, network stack or registry
of arbitrary third-party crates. For exact method support, consult
[the checker map](DEVELOPMENT.md#checker-responsibilities) and the
[standard library import table](../rustinpeace/mini_std.py).

[Crate preludes](../tests/test_crate_prelude.py) distinguish `std` and
`#![no_std]`. Only the modeled `core` and `alloc` APIs are available.
[Conditional compilation](../tests/test_library_configuration.py) covers
items, fields, parameters, call arguments, statements and match arms.
The full Rust lint catalog and arbitrary attribute macros are unsupported.

## What the measurements mean

- The [independent surveys](BLIND.md) check original programs and library
  packages separately. See [paired results](EVALUATION.md), including
  rejections and runtime failures.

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
