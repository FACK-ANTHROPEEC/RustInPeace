# RustInPeace 1.1.0

RustInPeace 1.1 brings associated type inference to stored functions and
callbacks. The compiler can now follow a generic function through a binding
such as `let read = unpack;` and infer its result from a later `read(packet)`.
Iterator adapters check whether a callback can be called repeatedly.

RustInPeace turns a subset of Rust into standalone Python 3.9+ programs.
Compiling, testing and running a program needs only the Python standard
library. The optional reference tools use a real Rust compiler.

## Downloads

Choose a file from the [GitHub release](https://github.com/FACK-ANTHROPEEC/RustInPeace/releases/tag/v1.1.0).

- Run `python rustinpeace.pyz --version` with the portable compiler.
- Extract `rustinpeace-demo.zip` for the compiler, five Rust projects and
  six standalone Python programs. Start with the included README.
- Install the wheel with `python -m pip install rustinpeace-1.1.0-py3-none-any.whl`.
- Use `SHA256SUMS` to check the three downloads.

## Try the new features

```sh
python -m rustinpeace run examples/stream_runs.rs -- 7 7 9 2 2 2 7
python -m rustinpeace run examples/maze.rs
python -m rustinpeace test examples/maze.rs
python -m rustinpeace check --error-format short examples/ownership_fail.rs
```

[Stream runs](../examples/stream_runs.rs) prints each consecutive group of
readings as a value and its run length.
[Maze](../examples/maze.rs) finds a 46-step route using breadth-first
search. It accepts a path to a custom maze after `--`. The last command
intentionally reports an ownership error on a single line.

## Compiler changes

- [Generic callbacks](../tests/test_associated_calls.py) share associated
  output constraints across function parameters, results and trait bounds.
  The checker distinguishes `Fn`, `FnMut` and `FnOnce` and detects cycles in
  associated type equalities.
- [Local dependency resolution](LIBRARIES.md) covers workspace inheritance,
  locked directory sources, distinct crate preludes and local path patches.
  The [seven-package example](GENERIC_WORKSPACE.md) combines five published
  libraries with a generic trait and a command-line application.
- [Block scopes](../tests/test_block_scopes.py) resolve local items, forward
  references, imports, aliases and nested definitions. Qualified item names
  keep their identity when a local binding has the same spelling.
- [Structural lowering](../tests/test_structural_lowering.py) handles array
  and slice patterns, function arguments, destructuring stores, sequence
  coverage and mutable projections.
- [Argument constraints](../tests/test_call_constraints.py) collect evidence
  across sibling arguments. Function pointers and closures can be called
  through expressions, retaining source evaluation order.
- [Loan analysis](../tests/test_loop_ownership.py) distinguishes loop exits,
  back edges, shadowed owners and the borrowed state of a hidden iterator.
- [Iterator state](../tests/test_iterator_state.py) includes lookahead,
  conditional consumption, fusion, state-sensitive bounds and short-circuit
  traversal. [Callback and numeric checks](../tests/test_inference_and_attributes.py)
  also cover integer index inference and floating-point rounding.

| Area | Observable change | Regression |
| --- | --- | --- |
| Generic types | Nested arrays, function signatures and associated types share structural substitution. Later uses can resolve an earlier call and trigger a delayed bound check. | [Inference tests](../tests/test_generic_inference.py) |
| Loans | Diverging branches, reassignment through references, shadowed bindings and disjoint fields now carry more precise ownership information. | [Loan tests](../tests/test_loan_flow.py) |
| Mutable receivers | A match on `*self` can borrow and modify an enum payload. Writing another variant preserves aliases to the receiver. | [Iterator example](../tests/parity/440_enum_iterator_ref.rs) |
| Cleanup | Early exit releases owned iterator inputs and unconsumed values. Borrowed cursors can continue from their current position. | [Destructor traces](../tests/test_iterator_drop.py) |
| Collections | `VecDeque` supports double-ended operations, mutation, iteration, draining, range views and collection. | [Queue tests](../tests/test_deque.py) |
| Files | `Path` and `PathBuf` support UTF-8 paths, joins, components, extension changes and file I/O. | [Path tests](../tests/test_path_values.py) |
| Formatting | Derived Debug output retains field precision and signed widths in nested structs and enum variants. | [Generic fields](../tests/parity/426_debug_field_types.rs) |
| Diagnostics | Unambiguous typos can suggest a local binding, function, method, import or field. Unsupported async functions, const parameters and opaque types have explicit diagnostics. | [Diagnostic tests](../tests/test_diagnostic_hints.py) |

Runtime linking now finds referenced names using Python symbol tables.
The release backend specializes selected casts and wrapping operations.
Use the [compilation benchmark](../benchmarks/bench_compile.py) and
[process benchmark](../benchmarks/bench.py) to measure the two costs independently.

In a local comparison with 1.0.0 (`6324e28`) on Windows with CPython
3.12, checking and emitting a synthetic 4,200-function program took a
median 4.44 seconds across six alternating trials, down from 5.46 seconds.
The wrapping arithmetic example took 0.408 seconds to run, down from
1.174 seconds in a separate seven-run comparison. The generated programs
were checked for matching results. Machine load affected both measurements.
The current [benchmark table](../README.md#benchmarks) reports a separate
five-run comparison with native Rust.

## Verification and distribution

The [independent evaluation](EVALUATION.md) records earlier development
snapshots by digest. The broader 2.0 acceptance targets remain open.

The reference suite includes 467 focused cases, with expected failures
and panics as well as successful runs. The [external corpus](../corpus/README.md)
has 100 programs, including 85 complete teaching examples extracted from
Rust By Example. These suites overlap with the Python tests. Their counts
should not be added together as an estimate of language coverage.

```sh
python -m unittest discover -s tests
python tools/parity.py --require-rustc -j 3
python tools/differential.py --seed 420000 --count 64 --examples --corpus
python tools/stress.py --seed 520030 --count 30000
```

For a portable compiler and six compiled examples run
`python tools/bundle.py --demo`. For a checked local wheel, portable
compiler, demo and checksum manifest, follow the
[release instructions](DEVELOPMENT.md#shipping-a-change).

Rebuild scripts generated by earlier versions to pick up these fixes.
Standalone scripts contain their own runtime. Updated checks may reject
programs that relied on an unreported ownership or type error.

The [compatibility notes](COMPATIBILITY.md) describe remaining limitations.
RustInPeace still targets safe, synchronous programs with local dependencies.
It has no native memory model, registry resolver, procedural macro host,
async executor or thread runtime.
