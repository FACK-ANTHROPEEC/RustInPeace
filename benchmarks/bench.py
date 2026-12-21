#!/usr/bin/env python3
"""Blazingly slow: a real benchmark, measured on this machine, no numbers made up.

    python benchmarks/bench.py

Compares `rustc -O` against `rustinpeace run` on examples/bench_fib.rs.
If rustc is not installed, only our side is measured (and we still win,
at losing).
"""
import os
import platform
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = "examples/bench_fib.rs"
RUNS = 5


def time_cmd(cmd, runs=RUNS):
    times = []
    for _ in range(runs):
        t0 = time.perf_counter()
        subprocess.run(cmd, cwd=str(ROOT), stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, check=True)
        times.append(time.perf_counter() - t0)
    return statistics.median(times), min(times), max(times)


def main():
    os.chdir(ROOT)
    result = subprocess.run(
        [sys.executable, "-m", "rustinpeace", "build", SRC],
        capture_output=True, text=True)
    if result.returncode != 0:
        print(result.stderr)
        return 1
    ours_cmd = [sys.executable, "target/debug/bench_fib.py"]
    ours = time_cmd(ours_cmd)

    rows = []
    exe = Path("target") / ("bench_fib.exe" if os.name == "nt" else "bench_fib")
    rustc = shutil.which("rustc")
    if rustc:
        subprocess.run([rustc, "-O", SRC, "-o", str(exe)], cwd=str(ROOT),
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        rust = time_cmd([str(exe.resolve())])
        rows.append(("rustc -O", rust[0]))
        rows.append(("rustinpeace run (CPython backend)", ours[0]))
        ratio = ours[0] / rust[0] if rust[0] > 0 else float("inf")
    else:
        rows.append(("rustinpeace run (CPython backend)", ours[0]))
        ratio = None

    print("benchmark: fib(32)  (median of %d runs)" % RUNS)
    print("machine:   %s %s, %s, CPython %s" % (
        platform.system(), platform.release(), platform.machine(),
        platform.python_version()))
    print()
    width = max(len(name) for name, _ in rows)
    for name, t in rows:
        print("  %-*s  %9.4f s" % (width, name, t))
    if ratio is not None:
        print()
        print("  rustinpeace is %.0fx slower. Blazingly slow, as advertised." % ratio)
    return 0


if __name__ == "__main__":
    sys.exit(main())
