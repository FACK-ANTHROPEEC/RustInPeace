# Developing RustInPeace

RustInPeace reads Rust and writes Python. A contribution succeeds when a
small Rust example behaves the same under both compilers, a nearby invalid
example produces a useful diagnostic and the generated Python is still
readable. The compiler, runtime and Python tests use the standard library.

[Supported subset](COMPATIBILITY.md) · [Lowering examples](rust-python-cheatsheet.md) ·
[Earlier milestones](HISTORY.md) · [Third-party corpus](../corpus/README.md)

## Start from a checkout

Use Python 3.9 or newer. The first group works without Rust or an installation.

```sh
python -m rustinpeace run examples/fib.rs
python -m rustinpeace test examples/leaderboard.rs
python -m unittest discover -s tests -p test_compiler.py -v
python -m unittest discover -s tests
```

With `rustc` on PATH, compare real execution and diagnostics. The recorded
reference compiler is `rustc 1.98.1`. A different toolchain can change
diagnostics, default lints, panic messages and standard library behaviour.

```sh
python tools/parity.py --require-rustc
python tools/differential.py --seed 0 --count 32 --examples --corpus
```

The optional Cargo tests build private copies of Word Index and Railboard
with `--offline --locked`. They exercise stdin, file paths, invalid UTF-8,
CRLF, shared types and feature selection. A temporary package also checks
optional feature forwarding. The compiler itself has no Rust subprocess.

## Follow one compilation

| Step | Owning code | Output or invariant |
| --- | --- | --- |
| Select targets | [project.py](../rustinpeace/project.py), [manifest.py](../rustinpeace/manifest.py) | Entry points, package metadata, feature closure and independent artifact names |
| Resolve local libraries | [dependencies.py](../rustinpeace/dependencies.py), [linker.py](../rustinpeace/linker.py) | One node per canonical manifest, isolated crate namespaces and dependency-first checking |
| Configure and load | [configuration.py](../rustinpeace/configuration.py), [modules.py](../rustinpeace/modules.py) | Host predicates, source map and selected module tree |
| Tokenize and expand | [lexer.py](../rustinpeace/lexer.py), [macro_expand.py](../rustinpeace/macro_expand.py), [literal_macros.py](../rustinpeace/literal_macros.py) | Tokens with file positions, bounded expansion and embedded resources |
| Parse | [parser.py](../rustinpeace/parser.py), [ast_nodes.py](../rustinpeace/ast_nodes.py) | Declarations, expressions, patterns and spans |
| Resolve names | [modules.py](../rustinpeace/modules.py), [mini_std.py](../rustinpeace/mini_std.py), [aliases.py](../rustinpeace/aliases.py) | Scoped names, visibility checks and structural type substitutions |
| Collect declarations | [declarations.py](../rustinpeace/declarations.py), [checker_collect.py](../rustinpeace/checker_collect.py), [const_eval.py](../rustinpeace/const_eval.py) | Well-formed signatures, finite-size checks, trait implementations and evaluated constants |
| Check bodies | [checker.py](../rustinpeace/checker.py) and the checker mixins below | Annotated expressions, move and loan facts, warnings and diagnostics |
| Inspect | [hir.py](../rustinpeace/hir.py), [cfg.py](../rustinpeace/cfg.py), [inspection.py](../rustinpeace/inspection.py) | Typed program, per-function control-flow graphs and JSON views |
| Lower | [codegen.py](../rustinpeace/codegen.py), [drop_glue.py](../rustinpeace/drop_glue.py) | Python definitions, ordered evaluation and type-directed cleanup |
| Link | [runtime_source.py](../rustinpeace/runtime_source.py), [runtime.py](../rustinpeace/runtime.py), [harness_runtime.py](../rustinpeace/harness_runtime.py) | Standalone script containing the needed runtime definitions and optional test driver |

[compiler.py](../rustinpeace/compiler.py) owns the public pipeline.
[cli.py](../rustinpeace/cli.py) parses arguments, presents diagnostics and
runs emitted scripts in child processes. A check stops after analysis.
An emission validates the generated source with Python's `compile` before
writing a file. Compilation never evaluates the user's Python artifact.

### Source trees and configuration

A `Project` describes one target. Selection of a package can produce several.
All selected targets are checked and lowered before the first artifact is
replaced. Each artifact uses a temporary file in its destination directory
and a final replacement. A later filesystem failure can still leave a mix
of old and new targets.

A sibling library is checked in its own crate namespace. Its copy linked into
a binary or integration test always has `cfg(test)` disabled. Module-relative
names, visibility and diagnostic filenames must survive flattening. Different
files can have identical line and column numbers. Preserve the filename when
merging diagnostics or assigning array-length expressions to source files.

`check_source` is the in-memory path. It rejects external modules and file
includes. `check_file` reads a source tree and its assets. The parser receives
an asset reader for the physical source file, even inside inline modules.
`env!` only sees the package metadata supplied in the build configuration.

### Local library graph

The [Railboard example](../examples/railboard) has a diamond dependency.
`schedule` imports `rail-time` as `clock`. The package `station-display`
imports it as `rail_time`. Both names resolve to the same checked type.
The binary sees its own imports `schedule` and `screen`, including explicit
public re-exports from those crates. It cannot import `rail_time` directly.

1. Resolve library paths relative to each declaring manifest, using the
   workspace owner for inherited paths. [Directory sources](LIBRARIES.md)
   select a locked dependency edge before joining the same graph.
   The canonical manifest path identifies a node. Import names belong to
   each parent.
2. Expand features with a worklist. A second parent can enable defaults or
   introduce a new optional dependency on a node already visited. Requests
   only grow. `dep:name` activates an optional dependency without exposing an
   implicit feature. `name?/flag` forwards only if the dependency is active.
3. Detect cycles and order active crates with dependencies first. Only the
   target uses `cfg(test)` and test-only dev dependencies. Each crate gets
   its own package metadata, local features and source positions.
4. Parse each crate once. Check a copy with its transitive closure before
   linking it into another crate. This prevents an unresolved name in a
   library from accidentally binding to the caller. The emitted Python
   includes all linked source bodies and embedded files.

`--emit deps` exposes the selected inputs as JSON. Each entry in `crates`
has a numeric ID equal to its array index. Its `imports` map uses those IDs.
The last entry is the selected target. Use `--bin`, `--lib` or `--test` to
inspect a specific target. The file list describes this build configuration.
A change that enables another feature can change the list.

### Checker responsibilities

| Change | Start here |
| --- | --- |
| Type representations, inference variables, substitution | `types.py`, `checker_types.py`, `numeric.py` |
| Calls, overloads, explicit type arguments and bounds | `checker_call.py`, `checker_generics.py`, `trait_resolve.py`, `builtin_traits.py` |
| Expressions, branches, assignment and shared patterns | `checker_expr.py`, `checker_stmt.py`, `checker_pattern.py` |
| Initialization, projections, partial moves and last uses | `flow.py`, `places.py`, `checker_borrow.py` |
| Reference origins, lifetime signatures and closure captures | `checker_loans.py`, `checker_closures.py` |
| Option, Result, default values and formatting | `checker_values.py`, `defaults.py`, `formatting.py` |
| Containers, ordering, iteration and I/O | `checker_collections.py`, `comparison.py`, `checker_iter.py`, `checker_io.py` |

A type can appear as a compact spelling at a checker boundary and as a
structured type during inference. Prefer the structural helpers in `types.py`
for substitution, tuples and nested generic arguments. A failed unification
must leave the inference context usable by the next branch. Resolve widths
before generating arithmetic. Check a source suffix before applying a hint.

Flow facts belong to bindings. Two variables spelled `x` can be different
bindings. At a join, a read requires initialization on every reaching path,
while a second immutable write must account for any reaching assignment.
Loop analysis feeds continuing edges back to the head. A `break` value
contributes to the loop result and its exit state. Divergence removes a path
from a normal join. The CFG is also available for inspection and analyses.
The structured checker carries the move and loan decisions used in lowering.

A place has a root and projections. Fields can be disjoint. Indices may
overlap. Keep the owner of a loan distinct from its current reference holder.
Taking a reference, copying a reference and moving a value through a binding
have different effects. Add tests for shadowing, reassignment, early return
and one additional use after the expected end of a borrow.

### Emission and runtime

- Use `declare`, `fresh` and the code generator's global allocator to avoid
  collisions with Python keywords, builtins, runtime helpers and user names.
- An expression can emit statements before returning its final value string.
  Use `_ordered` for multiple operands. Keep a short-circuit RHS, match guard
  or lazy fallback inside the branch that actually evaluates it.
- `gen_expr` reads a value. `_raw_expr` can carry a reference or transfer an
  owned slot. `gen_typed_value` also applies the necessary value copies.
  Preserve an index or field receiver exactly once when writing through it.
- Explicit destruction goes through `DropGlue`. Preserve reverse local order,
  declaration order for fields and the distinction between transferred and
  live values. Test replacement, zero repetitions and early exits.
- Edit `runtime.py` as normal Python. Its top-level imports, functions, classes
  and simple constants form a dependency graph. The linker follows Python
  name reads, keeps original source slices in declaration order and omits
  unreachable helpers. Use explicit references for dependencies.
- Reserve `_rp_` and `_Rp` for the generated runtime. Avoid dynamic execution
  and string-based global lookup. Generated modules must be safe to import
  without starting `main` or changing the importing application's streams.

## Use the library API

```python
from rustinpeace import CompileError, check_project
from rustinpeace.diagnostics import diagnostics_to_list
from rustinpeace.inspection import inspect_hir
from rustinpeace.project import resolve_targets

for target in resolve_targets("examples/word-index", multiple=True):
    try:
        unit = check_project(target)
    except CompileError as error:
        filename = str(target.entry)
        sources = getattr(error, "sources", {})
        print(diagnostics_to_list(error, sources.get(filename, ""), filename, sources))
        raise
    print(target.kind, target.name, inspect_hir(unit)["files"])
```

The in-process HIR keeps object identities to associate types with syntax
nodes. Use the inspection functions for serialization. They expose source
locations and resolved names without the process-local IDs.

```sh
python -m rustinpeace --emit tokens examples/fib.rs
python -m rustinpeace --emit ast examples/fib.rs
python -m rustinpeace --emit hir examples/leaderboard.rs
python -m rustinpeace --emit cfg examples/leaderboard.rs
python -m rustinpeace --emit deps examples/railboard --features clock12
python -m rustinpeace --emit python examples/leaderboard.rs
python -m rustinpeace check --error-format json examples/multi_error.rs
```

The last command deliberately fails. The diagnostics go to stderr. Token
and AST dumps operate on the entry file. HIR, CFG, dependency and Python emission operate
on a checked target, including loaded modules.

The CFG view includes free functions, inherent methods and trait methods.
Branches list the success edge first. A short-circuit condition skips
operands on the appropriate edge. The failure edge of `?` returns from the
function. `reachable` is computed from the entry block. `live_in` and
`live_out` are sorted lists of local names from backward dataflow. This view
approximates shadowing and omits implicit cleanup and unwind edges. The
ownership checker maintains its own facts for individual bindings and places.

## Add a feature

1. Write the smallest Rust program that exhibits the desired behaviour.
   Include an invalid neighbour and a case with an observable side effect.
   Check them with the intended edition of `rustc`.
2. Extend the lowest layer that lacks the information. Keep tokens and spans
   when expanding macros. Prefer the common pattern parser for new binding
   positions. Check the active configuration before opening a disabled module.
3. Define the input, output and ownership rules. Check arity, reference shape,
   trait obligations, moves and the lifetime of any returned references.
   Record the checked result on the node for lowering.
4. Lower the checked operation. Test it in an argument, condition, match arm
   and early-return path. Count calls and destructor messages where relevant.
5. Add diagnostics in `diagnostics.py`. Use a Rust error code when it applies.
   Every emitted code needs a local explanation. For an unsupported construct
   without an appropriate code, report the limitation with a span.
6. Add an independent Python test and a Rust parity case. Exercise at least
   one larger composition, document the boundary and rerun the affected suites.

## Reference tests

Place a small, self-contained program in `tests/parity/NNN_description.rs`.
Numbering has historical gaps. Count files to measure the suite.
A normal file uses the Rust 2021 edition and expects successful execution.
Leading comments can override the contract.

| Directive | Meaning |
| --- | --- |
| `//@ error: E0382` | Both compilers must reject the program with that code. Multiple codes are space separated. `*` only checks rejection. |
| `//@ panic: substring` | Both programs must exit 101 and emit the substring on stderr. Compare stdout too. |
| `//@ exit: 1` | Expect a specific exit status and compare both streams |
| `//@ stdin: a\nb\n` | Supply escaped UTF-8 input |
| `//@ args: 1 2` | Pass whitespace-separated arguments |
| `//@ release` | Compare release behaviour |
| `//@ edition: 2015` | Select the native compiler's edition for that case |

Use one of `error`, `panic` and `exit` per program. A compiler crash cannot
satisfy a compile-failure expectation. Output comparison normalizes newlines.
Panic headers, stack traces and absolute paths vary by compiler and host.

```sh
python tools/parity.py --require-rustc 389_sort_multikey
python tools/parity.py --require-rustc -j 3
python tools/parity.py --record 389_sort_multikey
python tools/parity.py --rp-only
```

Use `-j N` to compile independent native references concurrently. Each case
uses fresh directories and reports in filename order. The default is one worker.

Record only after verifying the expected outcome. Review the diff in
`tests/parity/golden.json`. A full `--record` regenerates the whole file.
Use `--require-rustc` in jobs that must fail if the reference compiler is absent.
Each snapshot stores a SHA-256 digest of the program with normalized line
endings. Even a change that leaves stdout untouched requires a fresh recording.
A failed recording leaves the previous file intact.

### Generated programs and malformed input

```sh
python tools/differential.py --show 73
python tools/differential.py --seed 73 --count 1 -v
python tools/differential.py --count 128 --examples --corpus
python tools/stress.py --seed 387162 --count 2000
python tools/stress.py --show 387162
```

Differential cases use independent seeds. Failures keep a source copy and
JSON report in `target/differential/`. Repository examples and corpus cases
may need sibling files. Rerun those from their original directories in the
checkout. The N-queens source uses a 2015 identifier and the hash map example
compares key/value pairs independently of iteration order.

The stress runner mutates tokens, renders diagnostics, validates HIR and
control-flow invariants, serializes both inspection views and checks the
generated program as Python syntax. It never runs the mutated programs. Failures keep
the exact source and traceback under `target/stress/`. Seeds depend on the
current input corpus. Save a minimized regression before changing that corpus.
A clean stress run measures robustness only.

## Shipping a change

Run the Python suite, live parity, differential cases, a stress sample and
`python benchmarks/bench.py`. The benchmark checks every result before
reporting process times. Rebuild a wheel and smoke-test the installed command
from a directory outside the checkout. Check the generated script with
`python -I -S`. Update examples and compatibility notes alongside semantic changes.

Build a portable compiler with `python tools/bundle.py`. The zip application
uses sorted source names, fixed metadata and normalized line endings. The
bundle test rebuilds it twice and compares the bytes on the same toolchain.
Use `importlib.resources` for runtime resources so the same code works
from a checkout, an installed package and a zip application.

For a local release, run `python tools/release.py` with pip 22.3 or newer
and a locally installed setuptools wheel builder. It uses no package index.
The command stages a wheel, portable compiler and demo archive, installs the
wheel into a temporary environment and runs the installed CLI and portable
compiler from outside the checkout. It checks a standalone build with
`python -I -S` before writing the artifacts and `SHA256SUMS` under
`target/v<version>/`. There is no publishing or tagging step.

For a release, keep `__version__` and `pyproject.toml` in sync and verify
the intended branch, changes and release notes before tagging.

### Open work

1. Exercise region joins, nested reborrows and cleanup of partially consumed
   iterator chains with programs that log every destructor.
2. Move more generic operations from compact strings to structured types.
   Test inference across later uses, conditional bounds and associated types.
3. Expand the external corpus with independently attributed, dependency-free
   crates. Keep inputs reproducible and preserve upstream source text.
4. Track native compile and runtime differences separately. Optimize the
   compiler and generated programs only against verified output.
