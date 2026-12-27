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
                                           # compare with rustc if installed, else golden
    python tools/parity.py --require-rustc # require a live reference compiler
    python tools/parity.py --record        # (re)record golden.json from rustc
    python tools/parity.py --rp-only       # skip rustc, compare with golden.json only
    python tools/parity.py [substring]     # filter cases by filename substring

The recorded ``tests/parity/golden.json`` is generated from a real rustc and is
what CI without rustc compares against; `tests/test_parity.py` wraps the same
comparison for unittest.
"""
from __future__ import annotations

import argparse
import codecs
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from rustinpeace.compiler import compile_file
from rustinpeace.diagnostics import CompileError

PARITY_DIR = ROOT / "tests" / "parity"
GOLDEN_PATH = PARITY_DIR / "golden.json"

_ERR_CODE_RE = re.compile(r"error\[(E\d{4})\]")
_META_RE = re.compile(r"^//@\s*([a-z-]+)\s*:?\s*(.*)$")


def parse_meta(path: Path) -> dict:
    """Read `//@ key: value` header comments from a case file."""
    meta: dict = {"args": [], "stdin": "", "release": False, "error": [], "panic": None}
    text = path.read_text(encoding="utf-8")
    # A checkout with automatic CRLF conversion must use the same snapshot.
    meta["source_sha256"] = hashlib.sha256(text.encode("utf-8")).hexdigest()
    seen = set()
    for line in text.splitlines():
        m = _META_RE.match(line.strip())
        if not m:
            if line.strip() == "//@":
                continue  # Empty separators in the original parity corpus.
            if line.strip().startswith("//@"):
                raise ValueError(f"{path}: malformed parity directive {line.strip()!r}")
            if line.strip() and not line.strip().startswith("//"):
                break
            continue
        key, val = m.group(1), m.group(2).strip()
        if key in seen:
            raise ValueError(f"{path}: duplicate parity directive {key!r}")
        seen.add(key)
        if key == "args":
            meta["args"] = val.split() if val else []
        elif key == "stdin":
            meta["stdin"] = codecs.decode(val.encode("ascii", "backslashreplace"), "unicode_escape")
        elif key == "release":
            if val:
                raise ValueError(f"{path}: release takes no value")
            meta["release"] = True
        elif key == "error":
            codes = val.split()
            if not codes or (codes != ["*"] and not all(re.fullmatch(r"E\d{4}", c) for c in codes)):
                raise ValueError(f"{path}: expected error codes or a single *")
            meta["error"] = codes
        elif key == "panic":
            if not val:
                raise ValueError(f"{path}: expected a panic message")
            meta["panic"] = val
        elif key == "edition":
            if val not in ("2015", "2018", "2021", "2024"):
                raise ValueError(f"{path}: unsupported edition {val!r}")
            meta["edition"] = val
        elif key == "exit":
            if not val.isdecimal() or not 0 <= int(val) <= 255:
                raise ValueError(f"{path}: expected an exit code in 0..255")
            meta["exit"] = int(val)
        else:
            raise ValueError(f"{path}: unknown parity directive {key!r}")
    if sum((bool(meta["error"]), bool(meta["panic"]), "exit" in meta)) > 1:
        raise ValueError(f"{path}: error, panic and exit directives are mutually exclusive")
    return meta


def _norm(s: str) -> str:
    return s.replace("\r\n", "\n").replace("\r", "\n")


def _run(command, meta, env=None):
    # Give each executable a fresh working directory. A write by one
    # implementation must not influence the other or touch the source tree.
    try:
        with tempfile.TemporaryDirectory(dir=Path(command[-1]).parent) as cwd:
            if "somefile" in meta:
                (Path(cwd) / "somefile.txt").write_bytes(meta["somefile"])
            cp = subprocess.run(
                [*command, *meta["args"]], input=meta["stdin"].encode("utf-8"),
                cwd=cwd, env=dict(os.environ if env is None else env, RUST_BACKTRACE="0"),
                capture_output=True, timeout=15,
            )
    except subprocess.TimeoutExpired:
        return {"mode": "timeout", "exit": -1, "stdout": "", "codes": [], "stderr": "timeout"}
    return {
        "mode": "run", "exit": cp.returncode, "codes": [],
        "stdout": _norm(cp.stdout.decode("utf-8")),
        "stderr": _norm(cp.stderr.decode("utf-8", "replace")),
    }


def run_rustc(case: Path, meta: dict, workdir: Path):
    """Compile with a real rustc. Toolchain failures must never become oracles."""
    flags = ["-O"] if meta["release"] else []
    with tempfile.TemporaryDirectory(dir=workdir) as tmp:
        exe = Path(tmp).resolve() / "case.exe"
        cp = subprocess.run(
            ["rustc", "--edition", meta.get("edition", "2021"), *flags, str(case), "-o", str(exe)],
            capture_output=True, encoding="utf-8", errors="replace", timeout=120,
        )
        if cp.returncode:
            err = _norm(cp.stderr)
            first = next((line for line in err.splitlines() if line.startswith("error")), "")
            if (not first or "internal compiler error" in err or "linking with" in err
                    or "linker `" in err or cp.returncode != 1):
                raise RuntimeError(f"rustc failed for {case.name}: {err[:1200]}")
            return {"mode": "compile-fail", "stdout": "", "exit": cp.returncode,
                    "codes": sorted(set(_ERR_CODE_RE.findall(err))), "stderr_head": first}
        if meta["error"]:
            return {"mode": "unexpected-compile", "stdout": "", "exit": 0, "codes": []}
        return _run([str(exe)], meta)


def run_rustinpeace(case: Path, meta: dict, workdir: Path):
    """Keep compiler diagnostics separate from the program's own stderr."""
    try:
        source = compile_file(case, release=meta["release"])
    except CompileError as exc:
        errors = getattr(exc, "errors", [exc])
        if any("internal codegen error" in err.title for err in errors):
            raise
        return {"mode": "compile-fail", "exit": 1, "stdout": "",
                "codes": sorted({e.code for e in errors if e.code}), "stderr": str(exc)}
    if meta["error"]:
        return {"mode": "unexpected-compile", "stdout": "", "exit": 0, "codes": []}
    env = dict(os.environ, RUSTINPEACE_RELEASE="1" if meta["release"] else "0")
    with tempfile.TemporaryDirectory(dir=workdir) as tmp:
        script = Path(tmp).resolve() / (case.stem + ".py")
        script.write_text(source, encoding="utf-8")
        flags = ["-OO"] if meta["release"] else []
        return _run([sys.executable, "-I", "-S", *flags, str(script)], meta, env)


def _expectations(meta, result, compiler):
    """Check directives against each compiler, including the reference."""
    if meta["error"]:
        if result["mode"] != "compile-fail":
            return [f"{compiler} expected compile error, got {result['mode']}"]
        return [f"{compiler} missing error code {code} (got {result['codes']})"
                for code in meta["error"] if code != "*" and code not in result["codes"]]
    if result["mode"] != "run":
        detail = result.get("stderr_head") or result.get("stderr", "")
        return [f"{compiler} expected run, got {result['mode']}: {detail[:500]}"]
    if meta["panic"]:
        if result["exit"] != 101 or meta["panic"] not in result["stderr"]:
            return [f"{compiler} expected panic {meta['panic']!r}, got "
                    f"exit={result['exit']} stderr={result['stderr'][:500]}"]
    elif result["exit"] != meta.get("exit", 0):
        return [f"{compiler} expected exit={meta.get('exit', 0)}, got "
                f"exit={result['exit']} stderr={result['stderr'][-500:]}"]
    return []


def compare(meta: dict, got: dict, want: dict) -> list[str]:
    if "source_sha256" in want and meta.get("source_sha256") != want["source_sha256"]:
        return ["source changed since recording (verify with rustc and run --record)"]
    problems = _expectations(meta, want, "rustc") + _expectations(meta, got, "rustinpeace")
    if problems or meta["error"]:
        return problems
    for stream in ("stdout", "stderr"):
        if stream == "stderr" and meta["panic"]:
            continue  # source paths, backtraces and panic locations are compiler-specific
        expected, actual = _norm(want[stream]), _norm(got[stream])
        if expected != actual:
            problems.append(f"{stream} mismatch:\n--- expected ---\n{expected[:800]}"
                            f"\n--- got ---\n{actual[:800]}")
    return problems


def _portable(result):
    """Keep compiler output, excluding process IDs and local paths in panic headers."""
    if result.get("exit") == 101:
        result = dict(result)
        result["stderr"] = re.sub(r"(?m)^thread .*? panicked at .*:$",
                                  "thread 'main' panicked at <source>:", result["stderr"])
    return result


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
    payload = json.dumps(data, indent=1, sort_keys=True, ensure_ascii=False) + "\n"
    pending = None
    try:
        with tempfile.NamedTemporaryFile(dir=GOLDEN_PATH.parent, mode="w", encoding="utf-8",
                                         newline="\n", suffix=".tmp", delete=False) as stream:
            pending = Path(stream.name)
            stream.write(payload)
        pending.replace(GOLDEN_PATH)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


def references(selected, workdir, jobs):
    """Compile isolated native cases concurrently, report in source order."""
    def run(case):
        meta = parse_meta(case)
        return case, meta, run_rustc(case, meta, workdir)
    if jobs == 1:
        yield from map(run, selected)
    else:
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            yield from pool.map(run, selected)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("substring", nargs="?", default="")
    parser.add_argument("-j", "--jobs", type=int, default=1,
                        help="parallel native builds, default 1 (results stay in order)")
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--record", action="store_true")
    choice.add_argument("--rp-only", "--no-rustc", action="store_true")
    choice.add_argument("--require-rustc", action="store_true")
    options = parser.parse_args(argv)
    if options.jobs < 1:
        parser.error("--jobs must be positive")
    have_rustc = not options.rp_only and _which_rustc()
    if not have_rustc and (options.record or options.require_rustc):
        parser.error("rustc is required for this operation")
    selected = cases(options.substring)
    if not selected:
        parser.error("no matching parity cases")
    golden = load_golden()
    workdir = ROOT / "target" / "parity"
    workdir.mkdir(parents=True, exist_ok=True)
    failures = 0
    if have_rustc:
        results = references(selected, workdir, options.jobs)
    else:
        results = ((case, parse_meta(case), golden.get(case.name)) for case in selected)
    for case, meta, want in results:
        if want is None:
            problems = ["missing golden entry (run with --record)"]
        elif options.record:
            problems = _expectations(meta, want, "rustc")
            golden[case.name] = dict(_portable(want), source_sha256=meta["source_sha256"])
        else:
            got = run_rustinpeace(case, meta, workdir)
            problems = compare(meta, got, want)
        if problems:
            failures += 1
            print(f"[fail] {case.name}")
            for problem in problems:
                print("   " + problem.replace("\n", "\n   "))
        else:
            print(f"[ ok ] {case.name}")
    if options.record and not failures:
        if not options.substring:
            golden = {case.name: golden[case.name] for case in selected}
        save_golden(golden)
        print(f"recorded {len(selected)} cases into {GOLDEN_PATH.relative_to(ROOT)}")
    reference = "rustc" if have_rustc else "golden.json"
    print(f"\n{len(selected) - failures}/{len(selected)} parity cases passed ({reference})")
    return int(bool(failures))


def _which_rustc() -> bool:
    try:
        return subprocess.run(["rustc", "--version"], capture_output=True,
                              timeout=10).returncode == 0
    except Exception:
        return False


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
