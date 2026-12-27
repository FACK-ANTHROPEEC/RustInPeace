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
    def key_parent(parent, dotted):
        keys = [key.strip().strip("\"'") for key in _split(dotted, ".")]
        if not all(keys):
            raise ValueError("empty manifest key")
        for key in keys[:-1]:
            parent = parent.setdefault(key, {})
            if not isinstance(parent, dict):
                raise ValueError(f"conflicting manifest key {key!r}")
        return parent, keys[-1]

    data = {}
    table = data
    declared = set()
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
            parent, key = key_parent(data, line[1:-1])
            table = parent.setdefault(key, {})
            if not isinstance(table, dict) or id(table) in declared:
                raise ValueError(f"empty or duplicate table on line {i}")
            declared.add(id(table))
        else:
            key, sep, value = line.partition("=")
            value = value.strip()
            if not sep:
                raise ValueError(f"invalid or duplicate key {key!r} on line {i}")
            if value.startswith("[") and not value.endswith("]"):
                pending = line
                continue
            parent, key = key_parent(table, key)
            if key in parent:
                raise ValueError(f"duplicate key {key!r} on line {i}")
            parent[key] = _scalar(value)
    if pending:
        raise ValueError("unterminated array")
    return data


def target_name(value, path, label="target"):
    if (not isinstance(value, str) or not re.fullmatch(r"[\w-]+", value)
            or not value.strip("-")):
        raise CompileError(f"invalid {label} name in `{path}`",
                           help="use letters, digits, underscores and hyphens")
    return value


def _read_raw(path):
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
    for section in ("package", "lib", "features", "workspace", "dependencies",
                    "dev-dependencies", "build-dependencies"):
        if section in data and not isinstance(data[section], dict):
            raise CompileError(f"expected a [{section}] table in `{path}`")
    return data


_PACKAGE_FIELDS = frozenset("""
    authors categories description documentation edition exclude homepage
    include keywords license license-file publish readme repository rust-version version
""".split())
_DEPENDENCY_TABLES = ("dependencies", "dev-dependencies", "build-dependencies")
_INACTIVE = object()  # Separate resolver state from keys supplied in TOML.


def _workspace(path, data):
    """Find the manifest that owns inherited fields, without resolving its graph."""
    pointer = data.get("package", {}).get("workspace")
    if pointer is not None:
        if "workspace" in data or not isinstance(pointer, str) or not pointer or "\0" in pointer:
            raise CompileError(f"invalid package.workspace in {path}")
        owner = (path.parent / pointer / "Cargo.toml").resolve()
        candidate = _read_raw(owner)
        if "workspace" in candidate:
            return owner, candidate["workspace"]
    elif "workspace" in data:
        return path, data["workspace"]
    else:
        for parent in path.parent.resolve().parents:
            owner = parent / "Cargo.toml"
            if owner.is_file():
                candidate = _read_raw(owner)
                if "workspace" in candidate:
                    return owner, candidate["workspace"]
    raise CompileError(f"could not find workspace root for {path}")


def _inherit_dependency(owner, workspace, name, local, edition):
    shared = workspace.get("dependencies", {})
    if not isinstance(shared, dict) or name not in shared:
        raise CompileError(f"missing workspace.dependencies.{name} in {owner}")
    extra = set(local) - {"workspace", "features", "default-features", "optional"}
    if extra:
        raise CompileError(f"cannot override inherited dependency {name}: {', '.join(sorted(extra))}")
    spec = shared[name]
    if isinstance(spec, str):
        spec = {"version": spec}
    if not isinstance(spec, dict) or "workspace" in spec or "optional" in spec:
        raise CompileError(f"invalid workspace.dependencies.{name} in {owner}")
    merged = dict(spec)
    if "path" in spec:
        path = spec["path"]
        if not isinstance(path, str) or not path.strip() or "\0" in path:
            raise CompileError(f"invalid dependency path for {name} in {owner}")
        # The path belongs to the declaring workspace, including when an
        # out-of-tree member points back at it with package.workspace.
        merged["path"] = str((owner.parent / path).resolve())
    if "features" in local:
        inherited = spec.get("features", [])
        if not isinstance(inherited, list) or not isinstance(local["features"], list):
            raise CompileError(f"invalid feature selection for {name}")
        merged["features"] = inherited + local["features"]
    if "optional" in local:
        merged["optional"] = local["optional"]
    if "default-features" in local:
        defaults = local["default-features"]
        if not isinstance(defaults, bool):
            raise CompileError(f"invalid default-features for {name}")
        # Disabling workspace defaults was ignored before the 2024 edition.
        if not defaults and spec.get("default-features", True):
            if edition == "2024":
                raise CompileError(f"default-features cannot override workspace defaults for {name}")
        else:
            merged["default-features"] = defaults
    return merged


def _inherit(path, data):
    package = data.get("package", {})
    root = None

    def source(value):
        nonlocal root
        if value.get("workspace") is not True:
            raise CompileError(f"expected workspace = true in {path}")
        if root is None:
            root = _workspace(path, data)
        return root

    for key, field in package.items():
        if key in _PACKAGE_FIELDS and isinstance(field, dict) and "workspace" in field:
            owner, ws = source(field)
            values = ws.get("package", {})
            if len(field) != 1 or not isinstance(values, dict) or key not in values:
                raise CompileError(f"missing or invalid workspace.package.{key} in {owner}")
            package[key] = values[key]
    for section in _DEPENDENCY_TABLES:
        entries = data.get(section, {})
        for key, field in entries.items():
            if isinstance(field, dict) and "workspace" in field:
                entries[key] = _inherit_dependency(*source(field), key, field, package.get("edition"))


def _target_enabled(selector, path):
    """Parse target tables with the same cfg grammar as Rust attributes."""
    from .configuration import BuildConfig
    from .lexer import lex
    from .parser import Parser

    if not re.match(r"^cfg\s*\(", selector):
        raise CompileError(f"unsupported Cargo target selector {selector!r} in {path}")
    parser = Parser(lex("#[" + selector + "]"))
    attrs = parser.parse_attrs()["attrs"]
    if not parser.at("EOF") or len(attrs) != 1:
        raise CompileError(f"invalid Cargo target selector {selector!r} in {path}")
    # Fail closed on configuration that the host model cannot evaluate.
    pending = list(attrs[0].args)
    while pending:
        pred = pending.pop()
        if (pred.name not in ("any", "all", "not", "unix", "windows")
                and pred.name not in BuildConfig.TARGET_KEYS):
            raise CompileError(f"unsupported Cargo target predicate {pred.name!r} in {path}")
        pending.extend(pred.args)
    return BuildConfig().enabled(attrs)


def _target_tables(path, data):
    targets = data.get("target", {})
    if not isinstance(targets, dict):
        raise CompileError(f"expected a [target] table in {path}")
    inactive = {}
    for selector, target in targets.items():
        if not isinstance(target, dict):
            raise CompileError(f"invalid Cargo target table in {path}")
        enabled = _target_enabled(selector, path)
        for section in _DEPENDENCY_TABLES:
            table = target.get(section, {})
            if not isinstance(table, dict):
                raise CompileError(f"invalid target {section} table in {path}")
            if not enabled:
                if section == "dependencies":
                    inactive.update(table)
                continue
            section_data = data.setdefault(section, {})
            for key, spec in table.items():
                if key not in section_data:
                    section_data[key] = spec
                elif section_data[key] != spec:
                    raise CompileError(f"conflicting active declarations for {key} in {path}")
    return inactive


def read_manifest(path):
    if not path.is_file():
        return {}, ()
    data = _read_raw(path)
    inactive = _target_tables(path, data)
    _inherit(path, data)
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
    if data.get("build-dependencies") or package.get("build") or (
            package and "build" not in package and (path.parent / "build.rs").is_file()):
        raise CompileError(f"build scripts and build dependencies are unsupported in `{path}`")
    lib = data.get("lib", {})
    crate_types = lib.get("crate-type", [])
    if not isinstance(crate_types, list) or not all(isinstance(t, str) for t in crate_types):
        raise CompileError(f"invalid lib.crate-type in {path}")
    if lib.get("proc-macro") or "proc-macro" in crate_types:
        raise CompileError(f"procedural macro libraries are unsupported in `{path}`")
    if inactive:
        # Even a platform-specific optional dependency contributes a feature
        # name to the package. Keep it out of the graph on other platforms.
        data[_INACTIVE] = inactive
    deps = {key for section in _DEPENDENCY_TABLES for key in data.get(section, {})}
    return data, tuple(sorted(deps))


def feature_requests(data, requested=(), *, defaults=True, all_features=False):
    """Resolve local features, forwarded requests and active optional imports.

    An explicit dep: reference suppresses the optional dependency's implicit
    local feature. Weak forwarding (library?/feature) never enables the library.
    """
    table = dict(data.get("features", {}))
    dependencies = {**data.get(_INACTIVE, {}), **data.get("dependencies", {})}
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
