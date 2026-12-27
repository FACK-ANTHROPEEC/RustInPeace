"""Host configuration for conditional compilation and Rust test discovery."""
from __future__ import annotations

import os
import platform
import sys
from dataclasses import dataclass
from functools import lru_cache

from . import ast_nodes as A
from .diagnostics import CompileError


@lru_cache(maxsize=1)
def _host_target():
    """Use the same native host model for Cargo selectors and source cfg."""
    family = "windows" if os.name == "nt" else "unix"
    host = {"win32": "windows", "darwin": "macos"}.get(sys.platform, sys.platform)
    machine = platform.machine().lower()
    arch = {"amd64": "x86_64", "arm64": "aarch64", "i386": "x86",
            "i686": "x86", "armv7l": "arm"}.get(machine, machine)
    vendor = {"windows": "pc", "macos": "apple"}.get(host, "unknown")
    env = ""
    if host == "windows":
        env = "gnu" if "gcc" in sys.version.lower() else "msvc"
    elif host == "linux":
        env = "musl" if "musl" in getattr(sys.implementation, "_multiarch", "") else "gnu"
    return {"target_os": host, "target_arch": arch, "target_family": family,
            "target_endian": sys.byteorder, "target_pointer_width": str(64 if sys.maxsize > 2**32 else 32),
            "target_vendor": vendor, "target_env": env}


@dataclass(frozen=True)
class BuildConfig:
    TARGET_KEYS = frozenset(("target_os", "target_arch", "target_family", "target_endian",
                             "target_pointer_width", "target_vendor", "target_env"))
    test: bool = False
    release: bool = False
    features: frozenset[str] = frozenset()
    package: str = ""
    version: str = ""
    crate: str = ""

    def metadata(self, name):
        # Only expose package metadata, without reading the host environment.
        if not self.package:
            return None
        version, _, pre = self.version.partition("+")[0].partition("-")
        parts = version.split(".")
        values = {"CARGO_PKG_NAME": self.package, "CARGO_PKG_VERSION": self.version,
                  "CARGO_CRATE_NAME": self.crate, "CARGO_PKG_VERSION_PRE": pre}
        values.update(("CARGO_PKG_VERSION_" + key, value)
                      for key, value in zip(("MAJOR", "MINOR", "PATCH"), parts))
        return values.get(name)

    def matches(self, predicate):
        key, args, value = predicate.name, predicate.args, predicate.value
        if key == "feature":
            return value is not None and value in self.features
        if key == "all":
            return all(self.matches(p) for p in args)
        if key == "any":
            return any(self.matches(p) for p in args)
        if key == "not":
            if len(args) != 1:
                raise CompileError("`not()` expects one configuration predicate", span=predicate.span)
            return not self.matches(args[0])
        if args:
            raise CompileError(f"invalid configuration predicate `{key}`", span=predicate.span)
        if value is None:
            return {"test": self.test, "debug_assertions": not self.release,
                    "windows": os.name == "nt", "unix": os.name == "posix",
                    "true": True, "false": False}.get(key, False)
        return _host_target().get(key) == value

    def enabled(self, attrs):
        for attr in attrs:
            if attr.name == "test" and not self.test:
                return False
            if attr.name == "cfg":
                if len(attr.args) != 1:
                    raise CompileError("expected a single configuration predicate", span=attr.span)
                if not self.matches(attr.args[0]):
                    return False
        return True


@dataclass(frozen=True)
class RustTest:
    """The display path stays independent of flattened Python identifiers."""
    name: str
    symbol: str
    ignore: str | None = None          # "" means ignored without a reason
    should_panic: str | None = None    # "" accepts any Rust panic


def discover_tests(program):
    tests = []
    for fn in program.items:
        if not isinstance(fn, A.FnDecl):
            continue
        attrs = {a.name: a for a in fn.attrs}
        if "test" not in attrs:
            continue
        panic = attrs.get("should_panic")
        if panic is not None and fn.ret != "()":
            raise CompileError("functions using `#[should_panic]` must return `()`", span=fn.span)
        ignore = attrs.get("ignore")
        modules = getattr(fn, "_rp_module", ())
        path = "::".join((*modules, getattr(fn, "_original_name", fn.name)))
        tests.append(RustTest(path, fn.name, (ignore.value or "") if ignore else None,
                              (panic.value or "") if panic else None))
    return tuple(sorted(tests, key=lambda case: case.name))
