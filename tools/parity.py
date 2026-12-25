#!/usr/bin/env python3
"""Differential parity runner: rustc vs rustinpeace on tiny focused cases.

Every ``tests/parity/*.rs`` case is a full Rust program (or a compile-fail
snippet) carrying its own metadata in ``//@`` header comments:

    //@ args: 3 hello            command-line arguments passed to the program
    //@ stdin: hello\\n           stdin text (backslash escapes interpreted)
    //@ release                   compile/run with overflow checks off (-O)
    //@ error: E0382 E0502        expect a compile error with these codes (both compilers)
    //@ panic: attempt to add with overflow   expect exit 101 + this text on stderr

Usage:
    python tools/parity.py                 # run every case through rustinpeace and
                                           # compare with rustc (if installed) and golden
    python tools/parity.py --record        # (re)record golden.json from rustc
    python tools/parity.py --rp-only       # skip rustc, compare with golden.json only
    python tools/parity.py [substring]     # filter cases by filename substring

The recorded ``tests/parity/golden.json`` is generated from a real rustc and is
what CI without rustc compares against; `tests/test_parity.py` wraps the same
comparison for unittest.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PARITY_DIR = ROOT / "tests" / "parity"
GOLDEN_PATH = PARITY_DIR / "golden.json"

_ERR_CODE_RE = re.compile(r"error\[(E\d{4})\]")
_META_RE = re.compile(r"^//@\s*([a-z-]+)\s*:?\s*(.*)$")


def parse_meta(path: Path) -> dict:
    """Read `//@ key: value` header comments from a case file."""
    meta: dict = {"args": [], "stdin": "", "release": False, "error": [], "panic": None}
    for line in path.read_text(encoding="utf-8").splitlines():
        m = _META_RE.match(line.strip())
        if not m:
            if line.strip().startswith("//@") is False and line.strip():
                break
            continue
        key, val = m.group(1), m.group(2).strip()
        if key == "args":
            meta["args"] = val.split() if val else []
        elif key == "stdin":
            meta["stdin"] = val.encode("utf-8").decode("unicode_escape")
        elif key == "release":
            meta["release"] = True
        elif key == "error":
            meta["error"] = val.split()
        elif key == "panic":
            meta["panic"] = val
    return meta


def _norm(s: str) -> str:
    return s.replace("\r\n", "\n").replace("\r", "\n")


def run_rustc(case: Path, meta: dict, workdir: Path):
    """Compile (and run) with rustc. Returns dict(mode, stdout, exit, codes, stderr)."""
    exe = workdir / (case.stem + ".rustc.exe")
    flags = ["-O"] if meta["release"] else []
    cp = subprocess.run(
        ["rustc", *flags, str(case), "-o", str(exe)],
        capture_output=True, text=True, timeout=120,
    )
    if cp.returncode != 0:
        err = cp.stderr
        return {
            "mode": "compile-fail",
            "stdout": "",
            "exit": cp.returncode,
            "codes": sorted(set(_ERR_CODE_RE.findall(err))),
            "stderr_head": _norm(err).splitlines()[0] if err else "",
        }
    if meta["error"]:
        # The case declared a compile error but rustc accepted it: record the fact.
        return {"mode": "unexpected-compile", "stdout": "", "exit": 0, "codes": [],
                "stderr_head": ""}
    rp = subprocess.run(
        [str(exe), *meta["args"]], input=meta["stdin"].encode("utf-8"),
        capture_output=True, timeout=60,
    )
    out = rp.stdout.decode("utf-8", "replace")
    err = rp.stderr.decode("utf-8", "replace")
    return {
        "mode": "run",
        "stdout": _norm(out),
        "exit": rp.returncode,
        "codes": [],
        "stderr": _norm(err)[:4000],
    }


def run_rustinpeace(case: Path, meta: dict, workdir: Path):
    """Compile (and run) with rustinpeace. Same result shape as run_rustc."""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    cmd = [sys.executable, "-m", "rustinpeace", "run"]
    if meta["release"]:
        cmd.append("-O")
    cmd += [str(case), "--", *meta["args"]]
    if meta["error"]:
        cmd = [sys.executable, "-m", "rustinpeace", "check", str(case)]
    try:
        cp = subprocess.run(
            cmd, cwd=str(ROOT), env=env, input=meta["stdin"].encode("utf-8"),
            capture_output=True, timeout=120,
        )
    except subprocess.TimeoutExpired as e:
        return {"mode": "timeout", "stdout": _norm((e.stdout or b"").decode("utf-8", "replace")),
                "exit": -999, "codes": [], "stderr": "timeout"}
    out = _norm(cp.stdout.decode("utf-8", "replace"))
    err = _norm(cp.stderr.decode("utf-8", "replace"))
    codes = sorted(set(_ERR_CODE_RE.findall(err)))
    if cp.returncode != 0 and (codes or meta["error"]):
        return {"mode": "compile-fail", "stdout": out, "exit": cp.returncode,
                "codes": codes, "stderr": err[:4000]}
    # A runnable program captures the split between its stdout and compile noise:
    # the CLI prints compile progress on stderr, program stdout is clean.
    return {"mode": "run", "stdout": out, "exit": cp.returncode, "codes": [],
            "stderr": err[:4000]}


def _panic_line(stderr: str) -> str:
    for line in stderr.splitlines():
        if "panicked at" in line:
            return line.strip()
    return ""


def compare(meta: dict, got: dict, want: dict) -> list[str]:
    """Compare two result dicts under the case's declared metadata."""
    problems: list[str] = []
    if meta["error"]:
        if got["mode"] != "compile-fail":
            problems.append(f"expected compile error, got mode={got['mode']} exit={got['exit']}")
            return problems
        for code in meta["error"]:
            if code == "*":
                continue
            if code not in got["codes"]:
                problems.append(f"missing error code {code} in rustinpeace (got {got['codes']})")
            if want.get("mode") == "compile-fail" and code not in want.get("codes", []):
                problems.append(f"declared code {code} not reported by rustc (got {want.get('codes')})")
        return problems
    if want.get("mode") == "compile-fail":
        problems.append(f"rustc rejects this case ({want.get('codes')}): {want.get('stderr_head')}")
        return problems
    if got["mode"] != "run":
        problems.append(f"expected run, got mode={got['mode']}: {got.get('stderr', '')[:300]}")
        return problems
    if _norm(got["stdout"]) != _norm(want.get("stdout", "")):
        problems.append(
            "stdout mismatch:\n--- expected ---\n" + _norm(want.get("stdout", ""))[:800]
            + "\n--- got ---\n" + _norm(got["stdout"])[:800])
    if meta["panic"]:
        if meta["panic"] not in got.get("stderr", ""):
            problems.append(f"panic text {meta['panic']!r} missing from stderr: {got.get('stderr','')[:400]}")
        if got["exit"] != want.get("exit", 101):
            problems.append(f"exit code {got['exit']} != expected {want.get('exit', 101)}")
        return problems
    if got["exit"] != want.get("exit", 0):
        problems.append(f"exit code {got['exit']} != expected {want.get('exit', 0)}"
                        + (f" stderr={got.get('stderr','')[:300]}" if got['exit'] != 0 else ""))
        if got["exit"] != 0 and got.get("stderr"):
            problems.append("stderr tail: " + got["stderr"][-400:])
    return problems


def cases(filter_sub: str = "") -> list[Path]:
    out = sorted(PARITY_DIR.glob("*.rs"))
    if filter_sub:
        out = [p for p in out if filter_sub in p.name]
    return out


def load_golden() -> dict:
    if not GOLDEN_PATH.exists():
        return {}
    return json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))


def save_golden(data: dict) -> None:
    GOLDEN_PATH.write_text(json.dumps(data, indent=1, sort_keys=True, ensure_ascii=False) + "\n",
                           encoding="utf-8")


def main(argv: list[str]) -> int:
    args = [a for a in argv if not a.startswith("--")]
    record = "--record" in argv
    rp_only = "--rp-only" in argv or "--no-rustc" in argv
    filter_sub = args[0] if args else ""
    have_rustc = bool(_which_rustc()) and not rp_only
    golden = load_golden()
    workdir = ROOT / "target" / "parity"
    workdir.mkdir(parents=True, exist_ok=True)
    failures = 0
    total = 0
    for case in cases(filter_sub):
        total += 1
        meta = parse_meta(case)
        if record:
            if not have_rustc:
                print(f"[skip] {case.name}: rustc unavailable, cannot record")
                continue
            res = run_rustc(case, meta, workdir)
            golden[case.name] = res
            print(f"[record] {case.name}: mode={res['mode']} exit={res['exit']} codes={res['codes']}")
            continue
        want = golden.get(case.name)
        if have_rustc:
            want = run_rustc(case, meta, workdir)
            if want.get("mode") == "run" and meta["panic"]:
                # The exact exit code for panics is 101; keep the rustc result as the oracle.
                pass
        if want is None:
            print(f"[fail] {case.name}: no golden entry (run with --record)")
            failures += 1
            continue
        got = run_rustinpeace(case, meta, workdir)
        problems = compare(meta, got, want)
        if problems:
            failures += 1
            print(f"[fail] {case.name}")
            for p in problems:
                print("   " + p.replace("\n", "\n   "))
        else:
            print(f"[ ok ] {case.name}")
    if record:
        save_golden(golden)
        print(f"recorded {len(golden)} cases into {GOLDEN_PATH.relative_to(ROOT)}")
        return 0
    print(f"\n{total - failures}/{total} parity cases passed")
    return 1 if failures else 0


def _which_rustc() -> bool:
    try:
        return subprocess.run(["rustc", "--version"], capture_output=True,
                              timeout=10).returncode == 0
    except Exception:
        return False


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
