#!/usr/bin/env python3
"""Blazingly slow: a real benchmark, measured on this machine, no numbers made up.

    python benchmarks/bench.py

Compares `rustc -O` against `rustinpeace` (CPython backend) on a few small
programs: recursive fib, hello world, a 2M-iteration loop and 20k string pushes.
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
RUNS = 5

CASES = [
    ("fib(32)", "examples/bench_fib.rs", "bench_fib"),
    ("hello world", "examples/bench_hello.rs", "bench_hello"),
    ("loop 2M", "examples/bench_loop.rs", "bench_loop"),
    ("string 20k", "examples/bench_string.rs", "bench_string"),
]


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
    rustc = shutil.which("rustc")
    rows = []
    for label, src, stem in CASES:
        result = subprocess.run(
            [sys.executable, "-m", "rustinpeace", "build", src],
            capture_output=True, text=True)
        if result.returncode != 0:
            print(result.stderr)
            return 1
        ours = time_cmd([sys.executable, f"target/debug/{stem}.py"])
        if rustc:
            exe = Path("target") / (f"{stem}.exe" if os.name == "nt" else stem)
            subprocess.run([rustc, "-O", src, "-o", str(exe)], cwd=str(ROOT),
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
            rust = time_cmd([str(exe.resolve())])
            ratio = ours[0] / rust[0] if rust[0] > 0 else float("inf")
            rows.append((label, rust[0], ours[0], ratio))
        else:
            rows.append((label, None, ours[0], None))

    print("benchmark: median of %d runs" % RUNS)
    print("machine:   %s %s, %s, CPython %s" % (
        platform.system(), platform.release(), platform.machine(),
        platform.python_version()))
    print()
    w = max(len(label) for label, _, _, _ in rows)
    if rustc:
        print("  %-*s  %10s  %12s  %9s" % (w, "case", "rustc -O", "rustinpeace", "slowdown"))
        print("  " + "-" * (w + 38))
        for label, rt, ot, ratio in rows:
            rs = "%.4f s" % rt if rt is not None else "n/a"
            ratio_s = "%.0fx" % ratio if ratio is not None else "n/a"
            print("  %-*s  %10s  %12s  %9s" % (w, label, rs, "%.4f s" % ot, ratio_s))
    else:
        print("  %-*s  %12s" % (w, "case", "rustinpeace"))
        print("  " + "-" * (w + 16))
        for label, _, ot, _ in rows:
            print("  %-*s  %12s" % (w, label, "%.4f s" % ot))
    print()
    print("Blazingly slow, as advertised.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
