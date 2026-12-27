"""rustinpeace — Rust, rewritten in Python. Rest in peace, performance."""

__version__ = "1.0.0"


__all__ = (
    "Compilation", "CompileError", "CompileErrors", "check_source", "check_file",
    "check_project", "compile_source", "compile_file",
)


def __getattr__(name):
    """Make the compiler API available without loading it for a version query."""
    if name not in __all__:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from . import compiler
    value = getattr(compiler, name)
    globals()[name] = value
    return value


def __dir__():
    return sorted(set(globals()).union(__all__))
