"""Read a subset of Cargo manifests without third-party code.

Python 3.11+ uses tomllib. Older interpreters support the subset needed for
package fields, features, path dependencies and explicit targets.
"""
from __future__ import annotations

import json
import re

from .diagnostics import CompileError


def _split(text, separator):
    """Split outside TOML basic strings and literal strings."""
    quote = None
    escaped = False
    depth = 0
    start = 0
    for i, char in enumerate(text):
        if escaped:
            escaped = False
        elif char == "\\" and quote == '"':
            escaped = True
        elif char == quote:
            quote = None
        elif quote is None:
            if char == separator and not depth:
                yield text[start:i]
                start = i + 1
            elif separator == "," and char in "[{":
                depth += 1
            elif separator == "," and char in "]}":
                depth -= 1
            elif char in "\"'":
                quote = char
    if quote:
        raise ValueError("unterminated string")
    if depth:
        raise ValueError("unbalanced inline table or array")
    yield text[start:]


def _scalar(raw):
    raw = raw.strip()
    if not raw:
        raise ValueError("missing value")
    if raw.startswith('"'):
        return json.loads(raw)
    if raw.startswith("'") and raw.endswith("'") and len(raw) >= 2:
        return raw[1:-1]
    if raw in ("true", "false"):
        return raw == "true"
    if raw.startswith("[") and raw.endswith("]"):
        return [_scalar(item) for item in _split(raw[1:-1], ",") if item.strip()]
    if raw.startswith("{") and raw.endswith("}"):
        result = {}
        for field in _split(raw[1:-1], ","):
            if not field.strip() and not result:
                continue
            key, sep, value = field.partition("=")
            key = key.strip().strip("\"'")
            if not sep or not key or key in result:
                raise ValueError(f"invalid or duplicate inline key {key!r}")
            result[key] = _scalar(value)
        return result
    if raw.isdigit():
        return int(raw)
    raise ValueError(f"unsupported manifest value {raw!r}")


def _small_manifest(text):
    """Small, deliberately non-general reader for Python 3.9 and 3.10."""
    data = {}
    table = data
    pending = ""
    for i, raw in enumerate(text.splitlines(), 1):
        line = next(_split(raw, "#")).strip()
        if not line:
            continue
        if pending:
            line = pending + " " + line
            pending = ""
        if line.startswith("[[") and line.endswith("]]"):
            key = line[2:-2].strip()
            rows = data.setdefault(key, [])
            if not isinstance(rows, list):
                raise ValueError(f"conflicting table on line {i}")
            table = {}
            rows.append(table)
        elif line.startswith("[") and line.endswith("]"):
            key = line[1:-1].strip()
            parent = data
            category, dot, child = key.partition(".")
            if dot and category in ("dependencies", "dev-dependencies", "build-dependencies"):
                parent = data.setdefault(category, {})
                key = child.strip().strip("\"'")
            if not isinstance(parent, dict) or not key or key in parent:
                raise ValueError(f"empty or duplicate table on line {i}")
            table = parent[key] = {}
        else:
            key, sep, value = line.partition("=")
            key, value = key.strip().strip("\"'"), value.strip()
            if not sep or not key or key in table:
                raise ValueError(f"invalid or duplicate key {key!r} on line {i}")
            if value.startswith("[") and not value.endswith("]"):
                pending = line
                continue
            table[key] = _scalar(value)
    if pending:
        raise ValueError("unterminated array")
    return data


def target_name(value, path, label="target"):
    if (not isinstance(value, str) or not re.fullmatch(r"[\w-]+", value)
            or not value.strip("-")):
        raise CompileError(f"invalid {label} name in `{path}`",
                           help="use letters, digits, underscores and hyphens")
    return value


def read_manifest(path):
    if not path.is_file():
        return {}, ()
    try:
        text = path.read_text(encoding="utf-8-sig")
        try:
            import tomllib
        except ImportError:
            data = _small_manifest(text)
        else:
            data = tomllib.loads(text)
    except (ValueError, OSError) as exc:
        raise CompileError(f"failed to parse manifest `{path}`: {exc}") from exc
    for section in ("package", "lib", "features"):
        if section in data and not isinstance(data[section], dict):
            raise CompileError(f"expected a [{section}] table in `{path}`")
    package = data.get("package", {})
    if "name" in package:
        target_name(package["name"], path, "package")
    if not isinstance(package.get("version", ""), str):
        raise CompileError(f"expected a string for package.version in `{path}`")
    if "default-run" in package:
        target_name(package["default-run"], path, "default-run")
    for key in ("autobins", "autotests", "autolib"):
        if key in package and not isinstance(package[key], bool):
            raise CompileError(f"expected a boolean for package.{key} in `{path}`")
    for section in ("bin", "test"):
        targets = data.get(section, [])
        if not isinstance(targets, list) or not all(isinstance(t, dict) for t in targets):
            raise CompileError(f"expected [[{section}]] entries in `{path}`")
    deps = set()
    for key, table in data.items():
        section = key.split(".")
        if section[0] in ("dependencies", "dev-dependencies", "build-dependencies"):
            if len(section) > 1:
                deps.add(section[1])
            elif isinstance(table, dict):
                deps.update(table)
            else:
                raise CompileError(f"expected a [{key}] table in `{path}`")
    return data, tuple(sorted(deps))


def feature_requests(data, requested=(), *, defaults=True, all_features=False):
    """Resolve local features, forwarded requests and active optional imports.

    An explicit dep: reference suppresses the optional dependency's implicit
    local feature. Weak forwarding (library?/feature) never enables the library.
    """
    table = dict(data.get("features", {}))
    dependencies = data.get("dependencies", {})
    optional = set()
    for key, spec in dependencies.items():
        if isinstance(spec, dict) and "optional" in spec:
            if not isinstance(spec["optional"], bool):
                raise CompileError(f"expected a boolean for dependency `{key}` option `optional`")
            if spec["optional"]:
                optional.add(key)
    explicit = set()
    for name, edges in table.items():
        if not isinstance(edges, list) or any(not isinstance(item, str) for item in edges):
            raise CompileError(f"expected an array of feature names for `{name}` in Cargo.toml")
        explicit.update(edge[4:] for edge in edges if edge.startswith("dep:"))
    implicit = optional - explicit
    for name in sorted(implicit):
        table.setdefault(name, ["dep:" + name])
    pending = list(table if all_features else ())
    pending.extend(requested)
    if defaults and "default" in table:
        pending.append("default")
    active = set()
    selected = set()
    forwarded = set()
    weak = set()
    while pending:
        name = pending.pop()
        if name.startswith("dep:"):
            key = name[4:]
            if key not in optional:
                raise CompileError(f"feature `{name}` must name an optional dependency")
            selected.add(key)
        elif "/" in name:
            key, _, feature = name.partition("/")
            conditional = key.endswith("?")
            if conditional:
                key = key[:-1]
            if (key not in dependencies or not feature or "/" in feature
                    or (conditional and key not in optional)):
                raise CompileError(f"invalid dependency feature `{name}`")
            if conditional:
                weak.add((key, feature))
            else:
                forwarded.add((key, feature))
                if key in optional:
                    selected.add(key)
                    if key in implicit:
                        pending.append(key)
        elif name not in active:
            if name not in table:
                raise CompileError(f"package does not contain a feature named `{name}`",
                                   help="available features include " + ", ".join(sorted(table)) if table else None)
            active.add(name)
            pending.extend(table[name])
    forwarded.update((key, feature) for key, feature in weak if key in selected)
    return frozenset(active), tuple(sorted(forwarded)), frozenset(selected)


def enabled_features(data, requested=(), *, defaults=True, all_features=False):
    """Compute the reachable local feature set, including cycles."""
    return feature_requests(data, requested, defaults=defaults, all_features=all_features)[0]
