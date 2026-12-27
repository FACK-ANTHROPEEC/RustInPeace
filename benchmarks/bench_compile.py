#!/usr/bin/env python3
"""Time fresh in-memory compilations and verify the generated programs separately."""
import argparse
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from rustinpeace import check_source  # noqa: E402


def cases(count):
    yield "hello", 'fn main() { println!("hello"); }', b"hello\n"
    nbody = ROOT / "corpus" / "benchmarks-game" / "nbody.rs"
    yield "n-body", nbody.read_text(encoding="utf-8"), b"-0.169075164\n-0.169087605\n"
    # Distinct function names and local bindings exercise scope lookup as
    # the global namespace grows. Every function contributes to the result.
    functions = [f"fn f{i}(n: i64) -> i64 {{ let x = n * 2; x + {i} }}" for i in range(count)]
    calls = [f"    sum += f{i}({i});" for i in range(count)]
    source = "\n".join([*functions, "fn main() {", "    let mut sum = 0i64;",
                        *calls, '    println!("{sum}");', "}"])
    yield f"{count} functions", source, f"{3 * count * (count - 1) // 2}\n".encode()


def measure(source, expected, runs):
    times = []
    previous = None
    for _ in range(runs + 1):
        start = time.perf_counter_ns()
        unit = check_source(source, "input.rs")
        middle = time.perf_counter_ns()
        script = unit.emit_python()
        end = time.perf_counter_ns()
        times.append(((middle - start) / 1e6, (end - middle) / 1e6, (end - start) / 1e6))
        if previous is not None and script != previous:
            raise RuntimeError("non-deterministic compiler output")
        previous = script
        del unit

    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "generated.py"
        path.write_bytes(script.encode("utf-8"))
        process = subprocess.run([sys.executable, "-I", "-S", str(path)], cwd=directory,
                                 capture_output=True, timeout=60)
        if (process.returncode, process.stdout, process.stderr) != (0, expected, b""):
            raise RuntimeError(f"unexpected generated program result {process}")
    return (times[0][2], *(statistics.median(xs) for xs in zip(*times[1:])))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=5, help="trials per case after warmup")
    parser.add_argument("--functions", type=int, default=1000, help="synthetic function count")
    args = parser.parse_args()
    if args.runs <= 0 or args.functions <= 0:
        parser.error("--runs and --functions must be positive")
    print(platform.python_implementation(), platform.python_version(), platform.system())
    print(f"Time in ms. Warmup then median of {args.runs} runs. Import and execution excluded.")
    print(f"{'case':<20}{'warmup':>10}{'check':>10}{'emit':>10}{'total':>10}")
    for name, source, expected in cases(args.functions):
        values = measure(source, expected, args.runs)
        print(f"{name:<20}" + "".join(f"{value:10.2f}" for value in values), flush=True)


if __name__ == "__main__":
    main()
