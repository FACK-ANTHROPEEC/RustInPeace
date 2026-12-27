# Compiler evaluation, 2026-12-27

This report records the earlier compiler baseline. See the [library
follow-up](LIBRARIES.md) for newer builds and downstream validation.

The 2.0 acceptance targets remain open. The strongest evidence for the
compiler changes comes from the second frozen round. On 559 valid programs
it gained 34 passes over the previous build, with no losses. The resulting
24.5% falls short of the 70% target. **Neither build compiled any of the
65 eligible libraries with a successful native reference.**

## How to read the results

The [protocol and commands](BLIND.md) describe selection, exclusions,
program execution and the library survey. These measurements used local
Windows MSVC rustc 1.98.1 and CPython 3.12. Both compilers use Python alone.
Rust supplied the reference results. Passes require matching process status,
stdout and stderr, including successful execution of the program's own
assertions. An unobserved difference in state may still escape detection.

The old 100-example showcase was selected for compatibility. It remains useful
for regression testing. The historical standard-library audit below is a
different set of 100 inputs. Developers had already seen that audit before
these changes. Neither set counts toward the fresh evaluation.

| Standard-library programs | Drawn | Valid native | Baseline | Compared build | Gains | Losses |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| First freeze, A | 560 | 556 | 132 | 161 | 32 | 3 |
| First set replayed after repairs, B | 560 | 556 | 132 | 167 | 35 | 0 |
| Second freeze on fresh inputs, B | 560 | 559 | 103 | 137 | 34 | 0 |
| Historical audit replayed, B | 100 | 100 | 23 | 46 | 23 | 0 |

A and B were frozen before their respective inputs were selected. The two
sets have zero overlapping source fingerprints. The second selection had
fewer remaining variant and iteration examples. Compare each candidate
with its own paired baseline. Differences in raw counts across selections
also reflect the changing mix of inputs.

Round one had three unstable native observations and one native runtime
failure. A rejected 393 valid programs at compile time and failed two at
runtime. It lost cases 167, 503 and 538. B recovered all three on replay.
The historical audit still falls short of the 85/100 target.

Round two had one native runtime failure. B rejected 420 valid programs
and failed two assertions at runtime. Both failures also appeared in the
baseline. No internal compiler errors, timeouts or other output mismatches
were observed in this round. All selected cases remain in the records.

| Second round page group | Valid native | Baseline | B |
| --- | ---: | ---: | ---: |
| Collections | 97 | 0 | 22 |
| Iteration | 69 | 27 | 31 |
| Numbers | 97 | 17 | 17 |
| Sequences | 97 | 21 | 21 |
| Text | 97 | 30 | 30 |
| Values | 96 | 6 | 13 |
| Variants | 6 | 2 | 3 |

Of the 34 newly passing inputs, 27 previously failed first on a block-local
`use` and two on nested items. Two more stopped at attributes, two at missing
iterator methods and one at type inference. First diagnostics help explain
the distribution of gains but cannot isolate the effect of each change.

### Replay after inspecting round two

Cases 473 and 553 showed incorrect character classification. An ASCII
control character was accepted as punctuation, and a letter with a numeric
value was treated as a Unicode number. The final runtime limits ASCII
punctuation to printable non-alphanumerics other than space and uses Unicode
number categories for `is_numeric`. It also distinguishes ASCII whitespace
from Unicode whitespace. The [character regression](../tests/parity/492_char_classes.rs)
exercises all 256 byte values and selected Unicode characters. Python's
Unicode version and coverage of derived properties can still differ from Rust.

Replaying B's second set with this change gave **139/559**, with 420
rejections and no runtime failures. This replay used the saved native
observations. It cannot replace the frozen 137/559 result.

## Libraries

The survey selected 67 distinct public packages from the local Cargo cache.
One failed the native compile and one archive had a Windows filename
collision. The initial extraction stopped on the collision. The original
stream was preserved and the remaining two outcomes were recorded separately.
After adding a specific extraction outcome, the complete survey was repeated
on the same package list with B. The 65 valid packages included 50 with
multiple Rust files under `src/` and 15 with one. Both groups scored zero.

B handles scoped inner attributes, exposing `#![no_std]` as the first
unsupported feature for 43 libraries. Simply ignoring that attribute would
give these libraries the wrong prelude. Further blockers may appear after
the first error. This was a compile-only survey with default features off.
It did not run third-party code or test Cargo dependency builds.
The delivered compiler repeated the same 0/65 on the identical package list.

## Randomized differential checks

Each run used ten bounded generator families, 200 compiled programs and
50 observations per program. Seeds 810000 through 819999 gave the baseline
and A 8,000 matched calls each. The other 2,000 were blocked by compile
errors in 40 programs from the generic and reference families. B matched
all 10,000 on replay after integer index inference changed.

For seeds 920000 through 929999, the baseline matched 160 programs and
8,000 observations. B matched 200 programs and all 10,000 observations.
New seeds exercise the same generators. These calls share program structure
and cannot estimate Rust ecosystem coverage.

## Targeted development checks

The [loop ownership matrix](../tests/test_loop_ownership.py) generates 91
control-flow and borrowing combinations. Rust's metadata diagnostics were
checked against the expected error codes. The baseline matched 52 cases,
accepted 31 invalid programs and rejected eight valid programs. The delivered
build matched all 91, accepting 52 and diagnosing 39. The paired local record
is `target/rework/ownership-report.json`.

A separate developer probe combined three sources with two successive
adapter choices from a set of twelve. Each of the 432 combinations exercised
lookahead, conditional consumption, size bounds and advancement. Both modes
matched the native trace of 6,912 lines. The local probe is
`target/iterators-probe.py`. These checks and the regression suites were
available during development and do not count as fresh inputs.

## Integration and robustness

[Stream runs](../examples/stream_runs.rs) is a developer-written command-line
example combining a nested function, a borrowed slice pattern with a variable
tail, and simultaneous assignment. The baseline stopped at the nested
function. The delivered archive produced the same status and output as Rust
on 64 input sequences in both debug and release mode. Inputs included empty
sequences, long repeated runs, signed integer boundaries and seeded mixtures.

```sh
python -m rustinpeace run examples/stream_runs.rs -- 7 7 9 2 2 2 7
```

```text
7 2
9 1
2 3
7 1
```

Running `python tools/stress.py --seed 520030 --count 30000` after adding
the character and CLI examples found two internal exceptions in constant
evaluation. Both involved applying a unit pattern to a scalar. The delivered
compiler checks the tuple shape before accessing its fields. The same run
then yielded 641 accepted mutations, 29,359 diagnostics and zero crashes.
The stress test does not execute the output. Reproduction depends on the
exact set and order of files under `examples/` and `tests/parity/`.

## Build identity

The delivered compiler is `target/rework/rustinpeace.pyz`. The archive
called `final.pyz` was retained as an intermediate snapshot.

The baseline was verified byte-for-byte against a bundle of the working
tree at the start of this pass. All builds have the same version string.
Local archives and raw results are under `target/` and are excluded from Git.

| Bundle under `target/rework/` | SHA-256 |
| --- | --- |
| Baseline, `baseline.pyz` | `e83bfd7baa7e0e9197aa31905e2bd6417c2ee5e725c59a3baeeacca0362227a4` |
| A, `candidate.pyz` | `9cd2b48486d8f8b44810a31227a5f12f665d7b43fb9aa22f60e743503296ecd9` |
| B, `verified.pyz` | `c9a2d4c1865a725ff328df2dd53bd36c8c90fe0146c4a9e42ca41b678657f9dd` |
| After character fixes, `final.pyz` | `f2894e6504a06695338b8d2a18590e0a1fe1aec940fb83ea5680f55edd8702b6` |
| Delivered, `rustinpeace.pyz` | `5cc86df2443ab81173545e751c0f201db741aa2ec347c17f459838beb38ed3b5` |

| Directory under `target/` | Manifest SHA-256 |
| --- | --- |
| `blind/round-1` | `1a76cbf9956ee586c07ce6b65145c04a0b3cf19472bc35f706ee1878cf5af9c7` |
| `blind/round-2` | `bebd1c5189af452f5158a8e029621c9bd28dfcad49af8ca8084e58eeb45aa87f` |
| `rework/crates/replication` | `bc730f2f393fa3e1ff932f7be398a796e484460db8cc5dd452558e43d3f5780c` |
| `rework/delivery-libs/repeat` | `fbccc4d9d65242d9734b0b32ce70c3b81e56883a75df74575ad4ed4b4532fbc6` |

Each directory contains a manifest, a JSONL result stream and a summary.
The randomized runs are in `target/rework/batch-diff` and
`target/rework/new-random`. The B replays are in `target/rework/replication`.
Replays for the delivered archive are under `target/rework/delivery`.
The command-line comparison is in `target/rework/cli-report.json`.
