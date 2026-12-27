#!/usr/bin/env python3
"""Time verified, standalone programs. Startup is included, compilation is not."""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from rustinpeace import compile_file  # noqa: E402

CASES = [
    ("fib(32)", "bench_fib", b"2178309\n"),
    ("hello world", "bench_hello", b"Hello, world!\n"),
    ("loop 2M", "bench_loop", b"1999999000000\n"),
    ("string 20k", "bench_string", b"80000\n"),
    ("wrapping 1M", "bench_wrapping", b"533359905\n"),
]


def measure(commands, expected, runs, cwd):
    """Alternate the order of process launches and check every observation."""
    observations = {key: [] for key in commands}
    keys = list(commands)
    for trial in range(runs):
        for key in keys:
            start = time.perf_counter_ns()
            result = subprocess.run(commands[key], cwd=cwd, capture_output=True, timeout=120)
            seconds = (time.perf_counter_ns() - start) / 1e9
            if result.returncode or result.stdout != expected or result.stderr:
                raise RuntimeError(f"{key} produced unexpected output on run {trial + 1}: "
                                   f"exit {result.returncode}, {result.stdout!r}, {result.stderr!r}")
            observations[key].append(seconds)
        keys.reverse()
    return {name: {"median_s": statistics.median(times), "min_s": min(times), "max_s": max(times)}
            for name, times in observations.items()}


def benchmark(runs=5):
    rustc = shutil.which("rustc")
    report = {
        "machine": f"{platform.system()} {platform.release()} {platform.machine()}",
        "python": f"{platform.python_implementation()} {platform.python_version()} -I -S -OO",
        "rustc": (subprocess.check_output([rustc, "-V"], encoding="utf-8").strip() + " -O"
                  if rustc else None),
        "runs": runs,
        "cases": [],
    }
    with tempfile.TemporaryDirectory() as tmp:
        for label, stem, expected in CASES:
            src = ROOT / "examples" / (stem + ".rs")
            script = Path(tmp) / (stem + ".py")
            script.write_bytes(compile_file(src, release=True).encode("utf-8"))
            commands = {"rustinpeace": [sys.executable, "-I", "-S", "-OO", str(script)]}
            if rustc:
                binary = Path(tmp) / (stem + (".exe" if os.name == "nt" else ""))
                subprocess.run([rustc, "--edition=2021", "-O", str(src), "-o", str(binary)],
                               cwd=tmp, check=True, timeout=120)
                commands["native"] = [str(binary)]
            times = measure(commands, expected, runs, tmp)
            row = {"name": label, "script_bytes": script.stat().st_size, **times}
            if rustc:
                row["slowdown"] = times["rustinpeace"]["median_s"] / times["native"]["median_s"]
            report["cases"].append(row)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=5, help="runs per implementation and case")
    parser.add_argument("--json", action="store_true", help="include min/max time and script sizes")
    args = parser.parse_args(argv)
    if args.runs < 1:
        parser.error("--runs must be positive")
    report = benchmark(args.runs)
    if args.json:
        print(json.dumps(report, indent=2))
        return 0
    print(f"Median of {args.runs} runs, including process startup. All outputs verified.")
    print(report["machine"], report["python"], report["rustc"] or "(rustc unavailable)")
    print(f"{'case':<16} {'rustc -O':>11} {'rustinpeace':>13} {'slowdown':>10} {'script':>10}")
    for row in report["cases"]:
        native = f"{row['native']['median_s']:.5f} s" if "native" in row else "-"
        ratio = f"{row['slowdown']:.1f}x" if "slowdown" in row else "-"
        print(f"{row['name']:<16} {native:>11} {row['rustinpeace']['median_s']:>11.5f} s "
              f"{ratio:>10} {row['script_bytes']:>8} B")
    print("Blazingly slow, as advertised.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
