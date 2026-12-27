"""Parse Rust format arguments once, before generating Python.

A field indexes a table of argument *values*. The table starts with explicit
arguments in evaluation order, followed by captures. Repeating or reordering
fields therefore never repeats or reorders argument side effects.
"""
import re
from dataclasses import dataclass


def parse_format(fmt):
    """Parse a Rust format string into parts.

    Returns a list of ('lit', raw_text) and ('slot', name, spec):
      - `{}`                -> ('slot', '', '')        positional
      - `{x}` / `{x:?}`     -> ('slot', 'x', ':?')     inline capture
      - `{:.2}`             -> ('slot', '', ':.2')     positional with spec
    Literal chunks keep escaped braces (`{{`, `}}`) verbatim so the runtime
    formatter can handle them. Raises ValueError on malformed input.
    """
    parts = []
    buf = []
    i, n = 0, len(fmt)

    def flush():
        if buf:
            parts.append(("lit", "".join(buf)))
            buf.clear()

    while i < n:
        c = fmt[i]
        if c == "{":
            if i + 1 < n and fmt[i + 1] == "{":
                buf.append("{{")
                i += 2
                continue
            j = fmt.find("}", i)
            if j == -1:
                raise ValueError("invalid format string: unmatched `{`")
            content = fmt[i + 1:j]
            if ":" in content:
                name, spec = content.split(":", 1)
                spec = ":" + spec
            else:
                name, spec = content, ""
            name = name.rstrip()
            if name and not (name.isidentifier() or name.isascii() and name.isdecimal()):
                raise ValueError(f"invalid format placeholder `{{{content}}}`")
            flush()
            parts.append(("slot", name, spec))
            i = j + 1
        elif c == "}":
            if i + 1 < n and fmt[i + 1] == "}":
                buf.append("}}")
                i += 2
                continue
            raise ValueError("invalid format string: unmatched `}`")
        else:
            buf.append(c)
            i += 1
    flush()
    return parts


def count_placeholders(fmt):
    """Count replacement fields, including repeated arguments and captures."""
    return sum(part[0] == "slot" for part in parse_format(fmt))


_SPEC = re.compile(
    r"(?:(?P<fill>.)?(?P<align>[<^>]))?(?P<sign>[+-]?)(?P<alt>#?)(?P<zero>0(?!\$))?"
    r"(?P<width>\w+\$|[0-9]+)?(?:\.(?P<precision>\*|\w+\$|[0-9]+))?"
    r"(?P<kind>[xX]?\?|[xXobeE])?\s*", re.DOTALL,
)


@dataclass(frozen=True)
class FormatPlan:
    # Each part is either a literal or (value index, formatting options).
    parts: tuple
    captures: tuple
    counts: frozenset


def plan_format(fmt, nargs, names=()):
    """Resolve indexes, dynamic counts, named arguments and inline captures."""
    parts = []
    used = set()
    counts = set()
    captures = []
    bindings = dict(names)
    cursor = 0

    def index(name):
        nonlocal cursor
        if not name:
            i = cursor
            cursor += 1
        elif name.isascii() and name.isdecimal():
            i = int(name)
        elif name.isidentifier():
            if name not in bindings:
                bindings[name] = nargs + len(captures)
                captures.append(name)
            used.add(bindings[name])
            return bindings[name]
        else:
            raise ValueError(f"invalid format argument name `{name}`")
        if i >= nargs:
            raise ValueError(f"invalid reference to positional argument {i} "
                             f"(there are {nargs} arguments)")
        used.add(i)
        return i

    def count(token):
        if not token:
            return None
        if token.isdecimal():
            value = int(token)
            if value > 65535:
                raise ValueError("invalid format string: integer does not fit in u16")
            return value
        # '*' consumes the next implicit argument *before* the formatted value.
        i = index("" if token == "*" else token[:-1])
        counts.add(i)
        return (i,)

    for part in parse_format(fmt or ""):
        if part[0] == "lit":
            parts.append(part[1].replace("{{", "{").replace("}}", "}"))
            continue
        _, key, spec = part
        match = _SPEC.fullmatch(spec[1:])
        if not match:
            raise ValueError(f"invalid format specifier `{spec}`")
        width = count(match["width"])
        precision = count(match["precision"])
        options = (match["fill"] or " ", match["align"] or "", match["sign"],
                   bool(match["alt"]), bool(match["zero"]), width, precision,
                   match["kind"] or "")
        parts.append((index(key), options))
    for i in range(nargs):
        if i not in used:
            raise ValueError(f"positional argument {i} never used in format string")
    return FormatPlan(tuple(parts), tuple(captures), frozenset(counts))
