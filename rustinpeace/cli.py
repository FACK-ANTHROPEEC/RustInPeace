"""Command line interface for rustinpeace.

    python -m rustinpeace check examples/fib.rs
    python -m rustinpeace build examples/fib.rs   ->  target/debug/fib.py
    python -m rustinpeace run examples/fib.rs
    python -m rustinpeace explain E0382
"""
import json
import subprocess
import sys
import time
from pathlib import Path

from . import __version__
from .checker import Checker
from .codegen import CodeGen
from .diagnostics import (
    EXPLANATIONS,
    CompileError,
    CompileErrors,
    diagnostics_to_list,
    explain,
    render,
    render_all,
)
from .lexer import lex
from .macro_expand import preprocess_macros
from .modules import flatten_program, load_program
from .parser import Parser

USAGE = f"""rustinpeace {__version__} — Rust, rewritten in Python. Rest in peace, performance.

USAGE:
    python -m rustinpeace <COMMAND> [PATH]

COMMANDS:
    check <file.rs>   type-check and borrow-check; builds nothing
    build <file.rs>   "compile" to target/debug/<name>.py (yes, a Python file)
    run <file.rs>     build, then run the "binary" with CPython
    explain <E0382>   explain an error code (the compiler keeps a short list)
    --version         print the version and a confession

OPTIONS:
    -O                (run) release mode: disable i64 overflow checks (wrapping) and
                      pass -OO to CPython (removes docstrings, can't get slower)
    --emit tokens     dump the token stream instead of compiling
    --emit ast        dump the parsed AST instead of compiling
    --error-format F  diagnostic format: `human` (default) or `json`
    --explain E0382   explain an error code and exit
    --                stop option parsing

PATH may also be a crate directory (containing Cargo.toml / src/main.rs).
The checker reports every error it finds, sorted by line, then exits 1.
For maximal drop-in vibes:  alias rustc='python -m rustinpeace'
"""


def _cargo_data(directory: Path):
    """Parse the tiny slice of Cargo.toml we care about.

    Uses `tomllib` on Python 3.11+, with a minimal section/key fallback so
    Python 3.10 gets the same [package] and dependency names.
    """
    cargo = directory / "Cargo.toml"
    if not cargo.is_file():
        return None
    text = cargo.read_text(encoding="utf-8")
    try:
        import tomllib
        return tomllib.loads(text)
    except Exception:
        pass
    data = {"package": {}}
    section = None
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
            if section.endswith("dependencies"):
                data.setdefault("dependencies", {})
            continue
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip().strip("\"'")
        val = val.strip()
        if section == "package":
            if len(val) >= 2 and val[0] in "\"'" and val[-1] == val[0]:
                val = val[1:-1]
            data["package"][key] = val
        elif section and section.endswith("dependencies"):
            data.setdefault("dependencies", {})[key] = val
    return data


def _cargo_meta(directory: Path):
    """Read [package] name/version from a Cargo.toml, if there is one."""
    data = _cargo_data(directory)
    if not data:
        return None, "0.1.0"
    pkg = data.get("package", {}) or {}
    return pkg.get("name"), pkg.get("version", "0.1.0")


def _resolve(arg):
    """Return (rs_path, display_name, pkg_name, pkg_version)."""
    if arg is None:
        arg = "."
    p = Path(arg)
    if p.is_dir():
        rs = p / "src" / "main.rs"
        if not rs.is_file():
            rs = p / "main.rs"
        name, ver = _cargo_meta(p)
        if not name:
            name = p.resolve().name or "main"
        return rs, str(arg), name, ver
    if p.suffix == ".rs":
        name, ver = _cargo_meta(p.parent)
        if not name:
            name, ver = _cargo_meta(p.parent.parent)
        if not name:
            name, ver = p.stem, "0.1.0"
        return p, arg, name, ver
    return p, arg, p.stem, "0.1.0"


def _cargo_deps(directory: Path):
    """External crate names declared in a Cargo.toml (not supported yet)."""
    data = _cargo_data(directory) or {}
    names = []
    for sec in ("dependencies", "dev-dependencies", "build-dependencies"):
        deps = data.get(sec) or {}
        if isinstance(deps, dict):
            names.extend(deps.keys())
    return sorted(set(names))


def _check_program(program, filename="<source>"):
    checker = Checker(program)
    checker.check()
    if checker.errors:
        def pos(e):
            spans = ([e.span] if e.span else []) + [
                l.span for l in (e.labels or []) if l.span]
            if not spans:
                return (0, 0)
            s = min(spans, key=lambda x: (x.line, x.col))
            return (s.line, s.col)

        errs = sorted(checker.errors, key=pos)
        unique = []
        seen = set()
        for e in errs:
            first_label = e.labels[0].message if e.labels else ""
            key = (e.code, e.title, pos(e), first_label)
            if key not in seen:
                seen.add(key)
                unique.append(e)
        if len(unique) == 1:
            raise unique[0]
        raise CompileErrors(unique)
    return CodeGen(program, filename=filename, hir=checker.build_hir()).gen(), list(getattr(checker, "warnings", []))


def _compile_checked(source, filename="<source>"):
    source = preprocess_macros(source, filename)
    tokens = lex(source, filename)
    program = Parser(tokens).parse_program()
    return _check_program(program, filename)


def _compile(source, filename="<source>"):
    return _compile_checked(source, filename)[0]


def _emit(what, arg):
    if what not in ("tokens", "ast"):
        print(f"error: unknown `--emit` value `{what}` (expected `tokens` or `ast`)",
              file=sys.stderr)
        return 2
    rs, display, name, version = _resolve(arg)
    if not rs.is_file():
        print(f"error: couldn't read `{display}`: No such file or directory (os error 2)",
              file=sys.stderr)
        return 1
    source = rs.read_text(encoding="utf-8")
    try:
        tokens = lex(source, display)
        if what == "tokens":
            for t in tokens:
                print(f"{t.line}:{t.col}\t{t.kind}\t{t.text}")
            return 0
        program = Parser(tokens).parse_program()
        import pprint
        print(pprint.pformat(program, width=100, compact=False))
        return 0
    except CompileError as err:
        print(render(err, source, display), file=sys.stderr)
        return 1


def _emit_json_error(message, *, code=None, notes=None, helps=None):
    err = CompileError(message, code=code, note=notes, help=helps)
    print(json.dumps([err.to_dict()], ensure_ascii=False), file=sys.stderr)


def _do(mode, arg, extra, opt=False, emit=None, error_format="human"):
    rs, display, name, version = _resolve(arg)
    is_json = error_format == "json"
    if not rs.is_file():
        msg = f"couldn't read `{display}`: No such file or directory (os error 2)"
        if is_json:
            _emit_json_error(msg)
        else:
            print(f"error: {msg}", file=sys.stderr)
            print(f'error: could not compile `{name}` (bin "{name}") due to 1 previous error',
                  file=sys.stderr)
        return 1

    if emit is not None:
        return _emit(emit, arg)

    if Path(arg).is_dir():
        deps = _cargo_deps(Path(arg))
        if deps:
            note = "Cargo.toml declares dependencies: " + ", ".join(deps)
            hlp = "remove [dependencies] or copy the needed code into src/ as modules"
            if is_json:
                _emit_json_error(
                    "external crates are not supported by this compiler",
                    notes=[note],
                    helps=[hlp],
                )
            else:
                print("error: external crates are not supported by this compiler", file=sys.stderr)
                print(f"  = note: {note}", file=sys.stderr)
                print(f"  = help: {hlp}", file=sys.stderr)
            return 1

    if not is_json:
        verb = "Checking" if mode == "check" else "Compiling"
        print(f"   {verb} {name} v{version}", file=sys.stderr)

    sources = {}
    try:
        t0 = time.perf_counter()
        raw_src = rs.read_text(encoding="utf-8")
        if ("macro_rules!" in raw_src or "macro_rules !" in raw_src) and (
            "\nmod " not in raw_src and not raw_src.startswith("mod ")
        ):
            expanded = preprocess_macros(raw_src, str(rs))
            sources[str(rs)] = expanded
            program = Parser(lex(expanded, str(rs))).parse_program()
        else:
            program, sources, _root = load_program(rs, display=str(rs))
        program = flatten_program(program)
        py, warnings = _check_program(program, str(rs))
        elapsed = time.perf_counter() - t0
    except CompileError as err:
        sources = getattr(err, "sources", None) or sources
        root_src = sources.get(str(rs))
        if root_src is None:
            try:
                root_src = rs.read_text(encoding="utf-8")
            except OSError:
                root_src = ""
        if is_json:
            payload = diagnostics_to_list(err, root_src, str(rs), sources)
            print(json.dumps(payload, ensure_ascii=False), file=sys.stderr)
            return 1
        print(render_all(err, root_src, str(rs), sources), file=sys.stderr)
        print(file=sys.stderr)
        n = len(getattr(err, "errors", None) or [err])
        print(f'error: could not compile `{name}` (bin "{name}") due to {n} previous error'
              f'{"s" if n != 1 else ""}', file=sys.stderr)
        if n == 1:
            print("note: the checker recovers at statement and item boundaries "
                  "and reports every error it collected", file=sys.stderr)
        return 1

    from .diagnostics import render_warning
    if warnings:
        root_src = sources.get(str(rs), "")
        if is_json:
            payload = [w.to_dict(root_src, str(rs), sources) for w in warnings]
            print(json.dumps(payload, ensure_ascii=False), file=sys.stderr)
        else:
            for w in warnings:
                print(render_warning(w, root_src, str(rs), sources), file=sys.stderr)
            print(file=sys.stderr)
    if not is_json:
        print(f"    Finished `dev` profile [unoptimized + debuginfo] target(s) in {elapsed:.3f}s",
              file=sys.stderr)
        if warnings:
            n = len(warnings)
            print(f"warning: `{name}` (bin \"{name}\") generated {n} warning{'s' if n != 1 else ''}",
                  file=sys.stderr)

    if mode == "check":
        return 0

    outdir = Path("target") / "debug"
    outdir.mkdir(parents=True, exist_ok=True)
    out = outdir / f"{name}.py"
    out.write_text(py, encoding="utf-8")

    if mode == "build":
        return 0

    # run: build then hand it to CPython (the only backend that matters)
    cpython_args = []
    env = None
    if opt:
        cpython_args.append("-OO")
        import os
        env = dict(os.environ)
        env["RUSTINPEACE_RELEASE"] = "1"
        print("    Running with -O: passing -OO to CPython "
              "(removes docstrings, can't get slower)", file=sys.stderr)
    return subprocess.call([sys.executable, *cpython_args, str(out)] + list(extra), env=env)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if not argv:
        print(USAGE)
        return 0
    cmd = argv[0]
    if cmd in ("-h", "--help", "help"):
        print(USAGE)
        return 0
    if cmd in ("-V", "--version", "version"):
        print(f"rustinpeace {__version__} (blazingly slow)")
        return 0
    if cmd == "explain":
        if len(argv) < 2 or not argv[1].strip():
            print("error: usage: `explain <E0xxx>`", file=sys.stderr)
            return 2
        code = argv[1].strip().upper()
        if code in EXPLANATIONS:
            print(explain(code))
            return 0
        print(explain(code), file=sys.stderr)
        return 1
    if cmd == "--explain":
        if len(argv) < 2 or not argv[1].strip():
            print("error: `--explain` needs an error code (e.g. `E0308`)", file=sys.stderr)
            return 2
        code = argv[1].strip().upper()
        if code in EXPLANATIONS:
            print(explain(code))
            return 0
        print(explain(code), file=sys.stderr)
        return 1
    if cmd.startswith("--explain="):
        code = cmd.split("=", 1)[1].strip().upper()
        if not code:
            print("error: `--explain` needs an error code (e.g. `E0308`)", file=sys.stderr)
            return 2
        if code in EXPLANATIONS:
            print(explain(code))
            return 0
        print(explain(code), file=sys.stderr)
        return 1
    if cmd == "--emit":
        if len(argv) < 3:
            print("error: usage: `--emit <tokens|ast> <file.rs>`", file=sys.stderr)
            return 2
        return _emit(argv[1], argv[2])
    if cmd in ("check", "build", "run"):
        rest = argv[1:]
        opt = False
        emit = None
        error_format = "human"
        paths = []
        i = 0
        while i < len(rest):
            a = rest[i]
            if a == "-O":
                opt = True
                i += 1
            elif a == "--emit":
                if i + 1 >= len(rest):
                    print("error: `--emit` needs a value (`tokens` or `ast`)", file=sys.stderr)
                    return 2
                emit = rest[i + 1]
                i += 2
            elif a.startswith("--emit="):
                emit = a.split("=", 1)[1]
                i += 1
            elif a == "--error-format":
                if i + 1 >= len(rest):
                    print("error: `--error-format` needs a value (`human` or `json`)",
                          file=sys.stderr)
                    return 2
                error_format = rest[i + 1]
                i += 2
            elif a.startswith("--error-format="):
                error_format = a.split("=", 1)[1]
                i += 1
            elif a == "--":
                paths.extend(rest[i + 1:])
                break
            else:
                paths.append(a)
                i += 1
        if error_format not in ("human", "json"):
            print(f"error: unknown `--error-format` value `{error_format}` "
                  "(expected `human` or `json`)", file=sys.stderr)
            return 2
        arg = paths[0] if paths else None
        extra = paths[1:] if len(paths) > 1 else []
        return _do(cmd, arg, extra, opt=opt, emit=emit, error_format=error_format)
    if cmd.endswith(".rs") or cmd == ".":
        # `rustinpeace file.rs` behaves like `build` (drop-in-ish, 70%)
        return _do("build", cmd, [])
    print(f"error: no such command `{cmd}`", file=sys.stderr)
    print(file=sys.stderr)
    print(USAGE, file=sys.stderr)
    return 2
