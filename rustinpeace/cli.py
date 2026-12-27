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

from . import __version__
from .compiler import check_project, check_source, compile_source as _compile, project_config
from .diagnostics import (
    EXPLANATIONS,
    CompileError,
    diagnostics_to_list,
    explain,
    render_warning,
    render_short,
    render_all,
)
from .lexer import lex
from .modules import asset_reader, parse_source
from .project import resolve_targets, write_artifact

USAGE = f"""rustinpeace {__version__} — Rust, rewritten in Python. Rest in peace, performance.

USAGE:
    python -m rustinpeace <COMMAND> [PATH]

COMMANDS:
    check [PATH]      type-check and borrow-check without writing a build
    build [PATH]      compile to target/debug/<name>.py
    run [PATH]        build, then run with CPython
    test [PATH]       build and run Rust #[test] functions
    explain <E0382>   explain an error code
    --version         print the version and a confession

OPTIONS:
    -O, --release     build in target/release, wrapping integer overflow
    --lib             check, build or test a library without main
    --bin NAME        select one binary from a package
    --test NAME       select one integration test from tests/
    --tests           include unit and integration tests in check or build
    --manifest-path P select a Cargo.toml or package directory
    --features LIST   enable local features separated by spaces or commas
    --all-features    enable every declared feature
    --no-default-features  skip the package's default features
    --emit FORMAT     print tokens, ast, hir, cfg, deps or python without a build
    --error-format F  diagnostic format: human (default), short or json
    --                pass remaining arguments to the program or test driver

PATH defaults to the current directory. Use a .rs file, package directory or Cargo.toml.
Try: rustinpeace test . -- --list
     rustinpeace test src/lib.rs -- substring --nocapture\n     rustinpeace run --bin stats -- input.txt
"""

EMIT_FORMATS = ("tokens", "ast", "hir", "cfg", "deps", "python")


def _compile_checked(source, filename="<source>"):
    result = check_source(source, filename)
    return result.emit_python(), list(result.warnings)


def _emit_syntax(what, entry, config):
    import pprint
    filename = str(entry)
    source = entry.read_text(encoding="utf-8-sig")
    try:
        if what == "tokens":
            for t in lex(source, filename):
                print(f"{t.line}:{t.col}\t{t.kind}\t{t.text}")
        else:
            parsed = parse_source(source, filename, config=config, read_asset=asset_reader(entry))
            print(pprint.pformat(parsed, width=100, compact=False))
    except CompileError as err:
        err.sources = {filename: source}
        raise


def _report_error(err, filename, error_format, project=None):
    sources = getattr(err, "sources", None) or {}
    root = sources.get(filename, "")
    if error_format == "short":
        print(render_short(err, filename), file=sys.stderr)
    elif error_format == "json":
        payload = diagnostics_to_list(err, root, filename, sources)
        print(json.dumps(payload, ensure_ascii=False), file=sys.stderr)
    else:
        print(render_all(err, root, filename, sources), file=sys.stderr)
        if project:
            n = len(getattr(err, "errors", None) or [err])
            print(f"error: could not compile `{project.name}` due to {n} previous error"
                  f"{'s' if n != 1 else ''}", file=sys.stderr)
    return 1


def _warnings(results, error_format):
    records = []
    for project, result in results:
        if not result.warnings:
            continue
        root = result.sources.get(result.filename, "")
        for warning in result.warnings:
            if error_format == "short":
                print(render_short(warning, result.filename), file=sys.stderr)
            elif error_format == "json":
                records.append(warning.to_dict(root, result.filename, result.sources))
            else:
                print(render_warning(warning, root, result.filename, result.sources), file=sys.stderr)
        if error_format == "human":
            n = len(result.warnings)
            print(f"warning: `{project.name}` generated {n} warning{'s' if n != 1 else ''}",
                  file=sys.stderr)
    if records:
        print(json.dumps(records, ensure_ascii=False), file=sys.stderr)


def _do(mode, arg, extra, opt=False, emit=None, error_format="human", *,
        library=False, tests=False, binary=None, integration=None,
        features=(), defaults=True, all_features=False):
    human = error_format == "human"
    tests = tests or mode == "test" or integration is not None
    if emit is not None and emit not in EMIT_FORMATS:
        _report_error(CompileError(f"unknown `--emit` value `{emit}` (expected {', '.join(EMIT_FORMATS)})"),
                      str(arg or "."), error_format)
        return 2
    project = None
    filename = str(arg or ".")
    try:
        projects = resolve_targets(arg, library=library, binary=binary, integration=integration,
                                   test=tests, multiple=mode != "run" and emit is None,
                                   run=mode == "run" and emit is None, features=features,
                                   defaults=defaults, all_features=all_features)
        t0 = time.perf_counter()
        results = []
        artifacts = []
        for project in projects:
            filename = str(project.entry)
            if emit in ("tokens", "ast"):
                config = project_config(project, test=tests, release=opt)
                _emit_syntax(emit, project.entry, config)
                return 0
            if mode == "run" and project.library and not tests and emit is None:
                raise CompileError("a binary target is required for `run`",
                                   help="provide src/main.rs, or use `test` to run library tests")
            if human and emit is None:
                verb = "Checking" if mode == "check" else "Compiling"
                kind = f" ({project.kind})" if len(projects) > 1 else ""
                print(f"   {verb} {project.name} v{project.version}{kind}", file=sys.stderr)
            result = check_project(project, test=tests, release=opt)
            results.append((project, result))
            if emit in ("hir", "cfg", "deps"):
                from .inspection import inspect_cfg, inspect_dependencies, inspect_hir
                view = {"hir": inspect_hir, "cfg": inspect_cfg, "deps": inspect_dependencies}[emit]
                print(json.dumps(view(result), ensure_ascii=False, indent=2))
            elif mode != "check" or emit == "python":
                py = result.emit_python()
                if emit == "python":
                    print(py, end="")
                else:
                    artifacts.append((project, py))

        # Finish checking and lowering every selected target before replacing
        # any existing good output. A failed sibling cannot leave a mixed build.
        outputs = [write_artifact(p, source, release=opt, test=tests) for p, source in artifacts]
        _warnings(results, error_format)
        if emit is not None:
            return 0
        if human:
            profile = "release" if opt else "dev"
            print(f"    Finished `{profile}` profile in {time.perf_counter() - t0:.3f}s", file=sys.stderr)
        if mode in ("check", "build"):
            return 0
        flags = ["-OO"] if opt else []
        for out in outputs:
            if human:
                print(f"     Running {'-OO ' if opt else ''}{out}", file=sys.stderr)
            code = subprocess.call([sys.executable, *flags, str(out), *extra])
            if code:
                return code
        return 0
    except CompileError as error:
        return _report_error(error, filename, error_format, project)
    except (OSError, UnicodeError) as exc:
        return _report_error(CompileError(f"could not process `{filename}`: {exc}"), filename, error_format)


def _argument_error(args, message):
    # An invalid option can precede --error-format. Respect the argument
    # separator so a program's own formatting flag cannot change this CLI.
    options = args[:args.index("--")] if "--" in args else args
    is_json = "--error-format=json" in options or any(
        k == "--error-format" and v == "json" for k, v in zip(options, options[1:]))
    _report_error(CompileError(message), "", "json" if is_json else "human")
    return 2


def main(argv=None):
    if argv is None:
        # The CLI protocol (including --error-format=json) is always UTF-8.
        # Leave the streams of applications embedding main(argv) alone.
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8")
        argv = sys.argv[1:]
    else:
        argv = list(argv)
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
    if cmd == "--emit" or cmd.startswith("--emit="):
        return main(["check", *argv])
    if cmd in ("check", "build", "run", "test"):
        rest = argv[1:]
        opt = library = tests = False
        emit = None
        binary = integration = manifest = None
        features = []
        defaults = True
        all_features = False
        error_format = "human"
        paths, extra = [], []
        i = 0
        while i < len(rest):
            a = rest[i]
            i += 1
            if a in ("-h", "--help"):
                print(USAGE)
                return 0
            if a in ("-O", "--release"):
                opt = True
            elif a == "--lib":
                library = True
            elif a == "--tests":
                tests = True
            elif a == "--no-default-features":
                defaults = False
            elif a == "--all-features":
                all_features = True
            elif a.partition("=")[0] in ("--emit", "--error-format", "--bin", "--test",
                                          "--manifest-path", "--features", "-F"):
                key, sep, value = a.partition("=")
                if not sep:
                    if i >= len(rest) or rest[i].startswith("--"):
                        return _argument_error(rest, f"`{key}` needs a value")
                    value = rest[i]
                    i += 1
                if not value:
                    return _argument_error(rest, f"`{key}` needs a value")
                if key == "--emit":
                    emit = value
                elif key in ("--features", "-F"):
                    features.extend(value.replace(",", " ").split())
                elif key == "--bin":
                    binary = value
                elif key == "--test":
                    integration = value
                elif key == "--manifest-path":
                    manifest = value
                else:
                    error_format = value
            elif a == "--":
                extra.extend(rest[i:])
                break
            elif a.startswith("-") and cmd == "test":
                extra.append(a)
                if a == "--skip" and i < len(rest):
                    extra.append(rest[i])
                    i += 1
            elif a.startswith("-") and (not paths or cmd != "run"):
                return _argument_error(rest, f"unknown option `{a}`")
            else:
                paths.append(a)
        if error_format not in ("human", "short", "json"):
            print(f"error: unknown `--error-format` value `{error_format}` "
                  "(expected `human`, `short` or `json`)", file=sys.stderr)
            return 2
        if manifest is not None:
            paths.insert(0, manifest)
        if len(paths) > 1 and cmd in ("check", "build"):
            return _argument_error(rest, "expected one input path")
        arg = paths[0] if paths else None
        extra = paths[1:] + extra
        return _do(cmd, arg, extra, opt=opt, emit=emit, error_format=error_format,
                   library=library, tests=tests, binary=binary, integration=integration,
                   features=features, defaults=defaults, all_features=all_features)
    if cmd.endswith(".rs") or cmd == ".":
        # `rustinpeace file.rs` behaves like `build` (drop-in-ish, 70%)
        return _do("build", cmd, [])
    print(f"error: no such command `{cmd}`", file=sys.stderr)
    print(file=sys.stderr)
    print(USAGE, file=sys.stderr)
    return 2
