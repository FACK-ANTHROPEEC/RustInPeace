"""Library entry points for the same front end used by the command line.

The check functions return a typed program without generating or running code.
For errors, catch CompileError and use its sources map with diagnostics_to_list.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

from . import ast_nodes as A
from .checker import Checker
from .configuration import BuildConfig, RustTest, discover_tests
from .diagnostics import CompileError, CompileErrors, Warning
from .hir import HirProgram
from .linker import CrateInfo, link_project
from .modules import flatten_program, load_program, parse_source


@dataclass(frozen=True)
class Compilation:
    filename: str
    sources: dict[str, str]
    hir: HirProgram
    warnings: tuple[Warning, ...]
    config: BuildConfig = BuildConfig()
    tests: tuple[RustTest, ...] = ()
    assets: tuple[str, ...] = ()
    crates: tuple[CrateInfo, ...] = ()

    def emit_python(self) -> str:
        """Lower the checked program into a standalone Python script."""
        from .codegen import CodeGen
        try:
            gen = CodeGen(self.hir.program, filename=self.filename, hir=self.hir)
            script = gen.gen(tests=self.tests if self.config.test else None, release=self.config.release)
            # Check CPython's own block and expression limits before writing
            # an artifact. No part of the generated program is executed.
            compile(script, self.filename + ".py", "exec", dont_inherit=True)
            return script
        except (RecursionError, SyntaxError) as exc:
            error = CompileError("cannot lower this program to Python", note=str(exc))
            error.sources = self.sources
            raise error from None
        except CompileError as error:
            error.sources = self.sources
            raise


def _diagnostic_position(error):
    span = error.primary_span
    return (span.file, span.line, span.col) if span else ("", 0, 0)


def _raise_errors(errors):
    # A second loop iteration can report the same error. Never collapse
    # diagnostics from different files with coincident line/column numbers.
    unique = {}
    for error in sorted(errors, key=_diagnostic_position):
        labels = tuple((lab.message, lab.primary, str(lab.span)) for lab in error.labels)
        key = (error.code, error.title, _diagnostic_position(error), labels)
        unique.setdefault(key, error)
    if len(unique) == 1:
        raise next(iter(unique.values()))
    raise CompileErrors(unique.values())


def _analyze(program, filename, sources, require_main, config):
    try:
        assets = getattr(program, "assets", ())
        program = flatten_program(program)
        tests = discover_tests(program) if config.test else ()
        checker = Checker(program, require_main=require_main and not config.test, tests=tests).check()
        if checker.errors:
            _raise_errors(checker.errors)
        return Compilation(filename, sources, checker.build_hir(), tuple(checker.warnings), config, tests, assets)
    except RecursionError:
        error = CompileError("program nesting exceeds the analysis recursion limit",
                             span=A.Span(1, 1, 1, 1, filename))
        error.sources = sources
        raise error from None
    except CompileError as error:
        error.sources = sources
        raise


def _require_inline_modules(items):
    for item in items:
        if isinstance(item, A.ModDecl):
            if item.items is None:
                raise CompileError(f"file not found for module `{item.name}`", code="E0583",
                                   span=item.span, help="use check_file to load external modules")
            _require_inline_modules(item.items)


def check_source(source: str, filename: str = "<source>", *, require_main=True, test=False, release=False, features=()) -> Compilation:
    """Check an in-memory source with inline modules, without filesystem access."""
    filename = str(filename)
    sources = {filename: source}
    try:
        config = BuildConfig(test, release, frozenset(features))
        program = parse_source(source, filename, config=config)
        _require_inline_modules(program.items)
    except CompileError as error:
        error.sources = sources
        raise
    return _analyze(program, filename, sources, require_main, config)


def check_file(path, *, require_main=True, test=False, release=False, features=()) -> Compilation:
    """Check an entry .rs file and all of its external and inline modules."""
    config = BuildConfig(test, release, frozenset(features))
    program, sources, filename = load_program(Path(path), config=config)
    return _analyze(program, filename, sources, require_main, config)


def project_config(project, *, test=False, release=False) -> BuildConfig:
    """Use the same cfg and env! values in syntax inspection and checking."""
    return BuildConfig(test or project.integration, release, project.features,
                       project.package, project.version, project.name.replace("-", "_"))


def check_project(project, *, test=False, release=False) -> Compilation:
    """Check one target with its sibling library and local path dependencies."""
    config = project_config(project, test=test, release=release)
    result, crates = link_project(project, config, _analyze)
    return replace(result, crates=crates)


def compile_source(source: str, filename: str = "<source>", *, require_main=True, test=False, release=False, features=()) -> str:
    """Compile in-memory Rust source to Python without executing it."""
    return check_source(source, filename, require_main=require_main, test=test, release=release, features=features).emit_python()


def compile_file(path, *, require_main=True, test=False, release=False, features=()) -> str:
    """Compile a Rust module tree to a standalone Python source string."""
    return check_file(path, require_main=require_main, test=test, release=release, features=features).emit_python()
