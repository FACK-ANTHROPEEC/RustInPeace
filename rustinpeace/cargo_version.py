"""Check version requirements on an already selected local Cargo package.

There is no version search. A path picks one manifest, even when other
versions with the same package name have been loaded through other paths.
"""
from __future__ import annotations

import re

from .diagnostics import CompileError


_VERSION = re.compile(
    r"(?P<core>[\d*xX]+(?:\.[\d*xX]+){0,2})"
    r"(?:-(?P<pre>[a-zA-Z\d-]+(?:\.[a-zA-Z\d-]+)*))?"
    r"(?:\+(?P<build>[a-zA-Z\d-]+(?:\.[a-zA-Z\d-]+)*))?", re.ASCII)
_COMPARATOR = re.compile(r"(>=|<=|>|<|=|\^|~)?\s*(\S+)")


def _parts(value, *, partial):
    parsed = _VERSION.fullmatch(value)
    if not parsed:
        raise ValueError
    digits = []
    wildcard = False
    for part in parsed["core"].split("."):
        if part in ("*", "x", "X"):
            wildcard = True
        elif (wildcard or not part.isdecimal() or part != "0" and part.startswith("0")
              or len(part) > 20 or int(part) >= 1 << 64):
            raise ValueError
        else:
            digits.append(int(part))
    if len(digits) < 3 and (not partial or parsed["pre"] or parsed["build"]):
        raise ValueError
    if not digits and len(value) != 1:
        raise ValueError
    # Compare identifiers as numeric (by length and digits) before text.
    # A release sorts after every pre-release with the same numeric core.
    pre = []
    if parsed["pre"]:
        for token in parsed["pre"].split("."):
            if token.isdecimal():
                if token.startswith("0") and len(token) > 1:
                    raise ValueError
                pre.append((0, len(token), token))
            else:
                pre.append((1, 0, token))
    return tuple(digits), (not pre, tuple(pre)), wildcard


def _allows(op, core, pre, want, before):
    if not want:
        return True
    # For inequalities and equality an omitted component matches its whole
    # range. Thus >1.2 starts at 1.3.0 and <=1 includes all 1.x releases.
    lhs = (core[:len(want)], pre if len(want) == 3 else before)
    rhs = (want, before)
    if op == "=":
        return lhs == rhs
    if op == ">":
        return lhs > rhs
    if op == ">=":
        return lhs >= rhs
    if op == "<":
        return lhs < rhs
    if op == "<=":
        return lhs <= rhs
    if op == "~":
        fixed = min(2, len(want))
    else:  # caret, Cargo's default
        fixed = next((i + 1 for i, part in enumerate(want) if part), len(want))
    return core[:fixed] == want[:fixed] and lhs >= rhs


def matches(version, requirement):
    """Match a Cargo conjunction, including its pre-release admission rule."""
    if not isinstance(requirement, str) or not isinstance(version, str):
        raise ValueError
    core, pre, _ = _parts(version, partial=False)
    accepted = True
    admitted = pre[0]
    for raw in requirement.split(","):
        comp = _COMPARATOR.fullmatch(raw.strip())
        if not comp:
            raise ValueError
        op, requested = comp.groups()
        want, before, star = _parts(requested, partial=True)
        if not want and (op or "," in requirement):
            raise ValueError
        admitted |= not before[0] and core == want
        if not _allows(op or ("=" if star else "^"), core, pre, want, before):
            accepted = False
    return accepted and admitted


def require_local_version(name, version, requirement, manifest):
    try:
        allowed = matches(version, requirement)
    except ValueError:
        raise CompileError(
            f"invalid version or requirement for {name} in {manifest}: "
            f"{version!r} against {requirement!r}") from None
    if not allowed:
        raise CompileError(
            f"local package {name} v{version} does not satisfy {requirement!r} in {manifest}")
