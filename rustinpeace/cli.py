"""Command line interface for rustinpeace.

    python -m rustinpeace check examples/fib.rs
    python -m rustinpeace build examples/fib.rs   ->  target/debug/fib.py
    python -m rustinpeace run examples/fib.rs
    python -m rustinpeace explain E0382
"""
import subprocess
import sys
import time
from pathlib import Path

from . import __version__
from .checker import Checker
from .codegen import CodeGen
from .diagnostics import CompileError, explain, render
from .lexer import lex
from .parser import Parser

USAGE = f"""rustinpeace {__version__} — Rust, rewritten in Python. Rest in peace, performance.

USAGE:
    python -m rustinpeace <COMMAND> [PATH]

COMMANDS:
    check <file.rs>   type-check and borrow-check; builds nothing
    build <file.rs>   "compile" to target/debug/<name>.py (yes, a Python file)
    run <file.rs>     build, then run the "binary" with CPython
    explain <E0382>   explain an error code (the toy keeps a short list)
    --version         print the version and a confession

PATH may also be a crate directory (containing Cargo.toml / src/main.rs).
For maximal drop-in vibes:  alias rustc='python -m rustinpeace'
"""


def _cargo_meta(directory: Path):
    """Read [package] name/version from a Cargo.toml, if there is one."""
    cargo = directory / "Cargo.toml"
    if not cargo.is_file():
        return None, "0.1.0"
    try:
        import tomllib
        data = tomllib.loads(cargo.read_text(encoding="utf-8"))
        pkg = data.get("package", {})
        return pkg.get("name"), pkg.get("version", "0.1.0")
    except Exception:
        return None, "0.1.0"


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


def _compile(source):
    tokens = lex(source)
    program = Parser(tokens).parse_program()
    Checker(program).check()
    return CodeGen(program).gen()


def _do(mode, arg, extra):
    rs, display, name, version = _resolve(arg)
    if not rs.is_file():
        print(f"error: couldn't read `{display}`: No such file or directory (os error 2)",
              file=sys.stderr)
        print(f'error: could not compile `{name}` (bin "{name}") due to 1 previous error',
              file=sys.stderr)
        return 1

    source = rs.read_text(encoding="utf-8")
    verb = "Checking" if mode == "check" else "Compiling"
    print(f"   {verb} {name} v{version}", file=sys.stderr)

    try:
        t0 = time.perf_counter()
        py = _compile(source)
        elapsed = time.perf_counter() - t0
    except CompileError as err:
        print(render(err, source, display), file=sys.stderr)
        print(file=sys.stderr)
        print(f'error: could not compile `{name}` (bin "{name}") due to 1 previous error',
              file=sys.stderr)
        print("note: this is a toy compiler; it stops at the first error, unlike rustc, "
              "which stops at the 100th", file=sys.stderr)
        return 1

    print(f"    Finished `dev` profile [unoptimized + debuginfo] target(s) in {elapsed:.3f}s",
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
    return subprocess.call([sys.executable, str(out)] + list(extra))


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
        code = argv[1] if len(argv) > 1 else ""
        print(explain(code))
        return 0
    if cmd in ("check", "build", "run"):
        arg = argv[1] if len(argv) > 1 else None
        extra = argv[2:] if len(argv) > 2 else []
        if extra and extra[0] == "--":
            extra = extra[1:]
        return _do(cmd, arg, extra)
    if cmd.endswith(".rs") or cmd == ".":
        # `rustinpeace file.rs` behaves like `build` (drop-in-ish, 70%)
        return _do("build", cmd, [])
    print(f"error: no such command `{cmd}`", file=sys.stderr)
    print(file=sys.stderr)
    print(USAGE, file=sys.stderr)
    return 2
