#!/usr/bin/env python3
"""Freeze and compare two trusted compiler bundles on local rust-docs or cached crates.

See docs/BLIND.md. Preparing a round neither imports the compilers nor runs examples.
Run only with a trusted toolchain and archives. Temporary directories are not sandboxes.
"""
from __future__ import annotations

import argparse
import ast
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import html
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import traceback
from urllib.parse import parse_qs, urlsplit
import zipfile


SCRIPT = Path(__file__).resolve()
ROOT = SCRIPT.parents[1]
SAMPLE_SIZE = 560
MIN_VALID = 500
VERSIONS = ("baseline", "candidate")
GROUPS = {
    "sequences": "array slice vec",
    "collections": "collections",
    "iteration": "iter",
    "text": "char str string ascii",
    "variants": "option result",
    "numbers": "num i8 i16 i32 i64 i128 isize u8 u16 u32 u64 u128 usize f32 f64",
    "values": "bool borrow boxed cell clone cmp convert default mem ops rc tuple path",
}
DOMAINS = {name: group for group, names in GROUPS.items() for name in names.split()}
LINK = re.compile(r'href="(https://play\.rust-lang\.org/[^"]*)"')
BOOK = re.compile(r'<pre class="playground"><code class="language-rust[^"]*">(.*?)</code></pre>', re.S)
# Conservative screening of official docs, never a security boundary for arbitrary inputs.
SKIP = re.compile(
    r"\b(unsafe|extern|include|include_str|include_bytes|env|option_env|process|thread|thread_local|"
    r"fs|io|os|time|net|File|OpenOptions|Command|stdin|stdout|stderr|TcpStream|feature|compile_error|"
    r"no_std|asm|global_asm|random|libc|cfg|loop|canonicalize|read_dir|read_link|exists|try_exists|"
    r"is_dir|is_file|is_symlink|metadata|symlink_metadata|absolute|mod|rand|link|link_args)\b"
)


def digest(data):
    return sha256(data).hexdigest()


def fingerprint(source):
    # Err towards excluding duplicates, including comments and formatting variants.
    text = re.sub(r"//[^\n]*|/\*.*?\*/", "", source.replace("#![allow(unused)]", ""), flags=re.S)
    return digest(re.sub(r"\s+", "", text).encode())


def exclusions(docs, parent):
    # Historical sources in target/ are not available on a clean checkout.
    seen = set(SCRIPT.with_name("std_seen.sha256").read_text(encoding="ascii").split())
    for folder in ("corpus", "tests", "examples", "target/v2-external", "target/v2-audit/inputs"):
        for path in (ROOT / folder).rglob("*.rs"):
            seen.add(fingerprint(path.read_text(encoding="utf-8")))
    for path in (ROOT / "tests").glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and "fn main" in node.value:
                seen.add(fingerprint(node.value))
    for folder in ("book", "rust-by-example"):
        for page in (docs / folder).rglob("*.html"):
            for body in BOOK.findall(page.read_text(encoding="utf-8")):
                seen.add(fingerprint(html.unescape(re.sub(r"</?span\b[^>]*>", "", body))))
    for previous in parent.glob("*/manifest.json"):
        manifest = json.loads(previous.read_bytes())
        if manifest.get("suite") == "rust-docs":
            seen.update(case["fingerprint"] for case in manifest["cases"])
    return seen


def candidates(std):
    for path in sorted(std.rglob("*.html"), key=lambda p: p.as_posix()):
        page = path.relative_to(std)
        name = page.stem[10:] if page.name.startswith("primitive.") else page.parts[0]
        group = DOMAINS.get(name)
        if not group:
            continue
        for index, link in enumerate(LINK.findall(path.read_text(encoding="utf-8")), 1):
            args = parse_qs(urlsplit(html.unescape(link)).query)
            src = args.get("code", [""])[0].removeprefix("#![allow(unused)]\n")
            if ("fn main()" not in src or not re.search(r"\bassert(?:_eq|_ne)?!", src)
                    or SKIP.search(src)):
                continue
            edition = args.get("edition", ["2024"])[0]
            if edition not in ("2015", "2018", "2021", "2024"):
                continue
            yield dict(group=group, page=page.as_posix(), link=index, edition=edition,
                       sha256=digest(src.encode()), fingerprint=fingerprint(src)), src


def select(pool, excluded, count):
    """Deduplicate globally, then take one from each nonempty stratum per turn."""
    seen = set(excluded)
    groups = defaultdict(list)
    for case, src in pool:
        key = case["fingerprint"]
        if key not in seen:
            seen.add(key)
            groups[case["group"]].append((case, src))
    for items in groups.values():
        items.sort(key=lambda pair: pair[0]["sha256"], reverse=True)
    if sum(map(len, groups.values())) < count:
        raise ValueError(f"Fewer than {count} unseen programs. No round created.")
    chosen = []
    while len(chosen) < count:
        for group in sorted(groups):
            if groups[group]:
                chosen.append(groups[group].pop())
                if len(chosen) == count:
                    break
    return chosen


def toolchain():
    root = Path(subprocess.check_output(["rustc", "--print", "sysroot"], text=True).strip())
    rustc = root / "bin" / ("rustc.exe" if os.name == "nt" else "rustc")
    version = subprocess.check_output([rustc, "-vV"], text=True)
    return rustc, version, root / "share/doc/rust/html"


def json_bytes(data):
    return (json.dumps(data, sort_keys=True, indent=2) + "\n").encode()


def crate_tools():
    if sys.version_info < (3, 11):
        raise ValueError("The optional crates.io survey needs Python 3.11+ for tomllib")
    if __package__:
        from . import cached_crates
    else:
        import cached_crates
    return cached_crates


def tool_hash(crates):
    code = SCRIPT.read_text(encoding="utf-8")
    if crates:
        code += SCRIPT.with_name("cached_crates.py").read_text(encoding="utf-8")
    return digest(code.encode())


def prepare(out, baseline, candidate, crates=False):
    bundles = {name: path.read_bytes() for name, path in zip(VERSIONS, (baseline, candidate))}
    for path in (baseline, candidate):
        with zipfile.ZipFile(path) as archive:
            if "rustinpeace/__init__.py" not in archive.namelist():
                raise ValueError(f"Not a RustInPeace bundle: {path}")
    _, version, docs = toolchain()
    if crates:
        packages = crate_tools()
        seen = set()
        for previous in out.parent.glob("*/manifest.json"):
            prior = json.loads(previous.read_bytes())
            if prior.get("suite") == "crates.io":
                seen.update(case["name"] for case in prior["cases"])
        chosen = [(item, None) for item in packages.select(packages.registry(), seen)]
    else:
        seen = exclusions(docs, out.parent)
        chosen = select(candidates(docs / "std"), seen, SAMPLE_SIZE)
    manifest = dict(suite="crates.io" if crates else "rust-docs", rustc=version, python=sys.version,
                    tool=tool_hash(crates),
                    bundles={name: digest(data) for name, data in bundles.items()},
                    excluded=sorted(seen), cases=[case for case, _ in chosen])
    out.mkdir(parents=True, exist_ok=False)
    for name, data in bundles.items():
        (out / f"{name}.pyz").write_bytes(data)
    if not crates:
        (out / "inputs").mkdir()
        for idx, (_, src) in enumerate(chosen):
            (out / "inputs" / f"{idx:04d}.rs").write_bytes(src.encode())
    payload = json_bytes(manifest)
    (out / "manifest.json").write_bytes(payload)
    (out / "manifest.sha256").write_text(digest(payload), encoding="ascii")
    print(f"Frozen {len(chosen)} inputs in {out}. Manifest SHA-256 {digest(payload)}")


def verify(out):
    payload = (out / "manifest.json").read_bytes()
    if digest(payload) != (out / "manifest.sha256").read_text(encoding="ascii").strip():
        raise ValueError("Manifest digest mismatch")
    manifest = json.loads(payload)
    crates = manifest["suite"] == "crates.io"
    rustc, version, docs = toolchain()
    if (manifest["rustc"] != version or manifest["python"] != sys.version
            or manifest["tool"] != tool_hash(crates)):
        raise ValueError("Toolchain or evaluation script changed since preparation")
    for name in VERSIONS:
        if digest((out / f"{name}.pyz").read_bytes()) != manifest["bundles"][name]:
            raise ValueError(f"{name} changed since preparation")
    if crates:
        packages = crate_tools()
        cases = packages.select(packages.registry(), set(manifest["excluded"]))
        if cases != manifest["cases"]:
            raise ValueError("Crates.io cache changed since preparation")
        return rustc, digest(payload), [(item, None) for item in cases], True
    chosen = select(candidates(docs / "std"), manifest["excluded"], SAMPLE_SIZE)
    if [case for case, _ in chosen] != manifest["cases"]:
        raise ValueError("Manifest does not match the installed rust-docs selection")
    for idx, (_, src) in enumerate(chosen):
        if (out / "inputs" / f"{idx:04d}.rs").read_bytes() != src.encode():
            raise ValueError(f"Input {idx} changed since preparation")
    return rustc, digest(payload), chosen, False


def worker(bundle, crates):
    # The only compiler import in this file happens inside an isolated subprocess.
    sys.path.insert(0, bundle)
    from rustinpeace import CompileError, compile_source
    if crates:
        from rustinpeace import check_project
        from rustinpeace.project import resolve_project

    results = []
    for src in json.load(sys.stdin):
        try:
            if crates:
                project = resolve_project(src, library=True, defaults=False)
                script = check_project(project).emit_python()
                results.append(dict(status="pass", script_bytes=len(script.encode())))
            else:
                results.append({"script": compile_source(src)})
        except CompileError as exc:
            errors = getattr(exc, "errors", [exc])
            internal = any("internal codegen error" in e.title for e in errors)
            results.append(dict(status="internal_error" if internal else "compile_error",
                                errors=[dict(code=e.code, title=e.title) for e in errors]))
        except Exception:
            results.append(dict(status="internal_error", error=traceback.format_exc()))
    json.dump(results, sys.stdout)


def compile_batch(bundle, sources, crates=False):
    """Amortize zip imports. Isolate a hung/crashing compiler by splitting the batch."""
    try:
        mode = "_crates" if crates else "_worker"
        cp = subprocess.run([sys.executable, "-I", "-S", SCRIPT, mode, bundle],
                            input=json_bytes(sources), capture_output=True, timeout=30, check=True)
        return json.loads(cp.stdout)
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as exc:
        if len(sources) == 1:
            status = "compile_timeout" if isinstance(exc, subprocess.TimeoutExpired) else "internal_error"
            return [dict(status=status, error=(exc.stderr or b"").decode("utf-8", "replace"))]
        middle = len(sources) // 2
        return (compile_batch(bundle, sources[:middle], crates)
                + compile_batch(bundle, sources[middle:], crates))


def invoke(cmd, cwd, timeout, **extra_env):
    try:
        result = subprocess.run(cmd, cwd=cwd, capture_output=True, stdin=subprocess.DEVNULL,
                                timeout=timeout, env=dict(os.environ, RUSTINPEACE_RELEASE="0",
                                                          RUST_BACKTRACE="0", **extra_env))
    except subprocess.TimeoutExpired:
        return {"timeout": True}
    # Keep non-UTF-8 differences distinct. JSON escapes lone surrogate code points.
    def decode(data):
        return data.replace(b"\r\n", b"\n").decode("utf-8", "surrogateescape")
    return dict(exit=result.returncode, stdout=decode(result.stdout), stderr=decode(result.stderr))


def execute(command, folder):
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        return invoke(command, tmp, 10)


def reference(rustc, edition, src):
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp).resolve() / "program.exe"
        (exe.parent / "program.rs").write_bytes(src.encode())
        build = invoke([rustc, "--edition", edition, "program.rs", "-o", exe], tmp, 90)
        if build.get("timeout"):
            return dict(status="compile_timeout")
        if build["exit"]:
            return dict(status="compile_error", build=build)
        first = execute([exe], tmp)
        if first.get("timeout"):
            return dict(status="runtime_timeout")
        if first["exit"]:
            return dict(status="runtime_error", result=first)
        second = execute([exe], tmp)
        if second != first:
            return dict(status="unstable", result=first, repeat=second)
        return dict(status="valid", result=first)


def compare(compiled, oracle):
    if "script" not in compiled:
        return compiled
    with tempfile.TemporaryDirectory() as tmp:
        script = Path(tmp).resolve() / "program.py"
        script.write_bytes(compiled["script"].encode())
        result = execute([sys.executable, "-I", "-S", script], tmp)
    if result.get("timeout"):
        return dict(status="runtime_timeout")
    if result["exit"]:
        return dict(status="runtime_error", result=result)
    if result != oracle:
        return dict(status="output_mismatch", result=result)
    return dict(status="pass", result=result)


def measure(out, rustc, batch):
    results = []
    valid = []
    for idx, (case, src) in batch:
        native = reference(rustc, case["edition"], src)
        row = dict(id=idx, group=case["group"], sha256=case["sha256"], rustc=native)
        if native["status"] == "valid":
            valid.append((row, src))
        else:
            for name in VERSIONS:
                row[name] = {"status": "unscored"}
        results.append(row)
    if valid:
        for name in VERSIONS:
            builds = compile_batch(out / f"{name}.pyz", [src for _, src in valid])
            for i, (row, _) in enumerate(valid):
                row[name] = compare(builds[i], row["rustc"]["result"])
    return results


def summary(rows, minimum=MIN_VALID):
    refs = Counter(row["rustc"]["status"] for row in rows)
    valid = [row for row in rows if row["rustc"]["status"] == "valid"]
    gains, regressions = [], []
    groups = defaultdict(Counter)
    for row in valid:
        stats = groups[row["group"]]
        stats["valid"] += 1
        before, after = [row[name]["status"] == "pass" for name in VERSIONS]
        stats["baseline"] += before
        stats["candidate"] += after
        if before != after:
            (gains if after else regressions).append(row["id"])
    counts = {name: Counter(row[name]["status"] for row in valid) for name in VERSIONS}
    return dict(total=len(rows), rustc=refs, valid=len(valid), enough_valid=len(valid) >= minimum,
                results=counts, by_group=groups, gains=gains, regressions=regressions)


def run(out, jobs):
    rustc, stamp, chosen, crates = verify(out)
    cases = list(enumerate(chosen))
    size = 5 if crates else 16
    batches = [cases[i:i + size] for i in range(0, len(cases), size)]

    def evaluate(batch):
        if crates:
            return crate_tools().measure(out, rustc, batch, invoke, compile_batch, VERSIONS)
        return measure(out, rustc, batch)

    rows = []
    with (out / "results.jsonl").open("xb") as stream, ThreadPoolExecutor(max_workers=jobs) as pool:
        for batch in pool.map(evaluate, batches):
            for row in batch:
                stream.write((json.dumps(row, sort_keys=True) + "\n").encode())
                rows.append(row)
            stream.flush()
            print(f"{len(rows)}/{len(cases)} recorded", flush=True)
    report = summary(rows, crate_tools().MIN_LIBRARIES if crates else MIN_VALID)
    report["metric"] = "library_compile_only" if crates else "program_behavior"
    report["manifest_sha256"] = stamp
    report["results_sha256"] = digest((out / "results.jsonl").read_bytes())
    (out / "report.json").write_bytes(json_bytes(report))
    print(json_bytes(report).decode())
    return 0 if report["enough_valid"] else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    freeze = actions.add_parser("prepare", help="freeze inputs and both bundles without executing them")
    freeze.add_argument("--out", required=True, type=Path, help="new directory under target/blind/")
    freeze.add_argument("--crates", action="store_true", help="compile-only survey of cached crates.io libraries")
    for name in VERSIONS:
        freeze.add_argument("--" + name, required=True, type=Path)
    test = actions.add_parser("run", help="execute a prepared round with trusted local tools")
    test.add_argument("out", type=Path)
    test.add_argument("-j", "--jobs", type=int, default=3)
    opts = parser.parse_args(argv)
    out = opts.out.resolve()
    try:
        if opts.action == "prepare":
            prepare(out, opts.baseline, opts.candidate, opts.crates)
            return 0
        if opts.jobs < 1:
            parser.error("jobs must be positive")
        return run(out, opts.jobs)
    except (OSError, ValueError, subprocess.SubprocessError, zipfile.BadZipFile) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] in ("_worker", "_crates"):
        worker(sys.argv[2], sys.argv[1] == "_crates")
    else:
        raise SystemExit(main())
