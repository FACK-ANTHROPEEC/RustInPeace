"""Resolve a graph of local Cargo path libraries, without running Cargo.

The manifest's canonical path identifies a package. Imports are local to the
edge that declared them. A diamond therefore shares a single type namespace
even when its two parents use different names for the common library.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from .diagnostics import CompileError
from .manifest import feature_requests, read_manifest, target_name
from .project import Library, _library


@dataclass(frozen=True)
class Edge:
    key: str
    target: Path
    defaults: bool
    features: tuple[str, ...]
    development: bool


@dataclass
class Package:
    manifest: Path
    name: str
    version: str
    library: Library | None
    data: dict
    edges: dict[tuple[str, str], Edge] = field(default_factory=dict)
    imports: dict[str, Path] = field(default_factory=dict)
    regular: dict[str, Path] = field(default_factory=dict)
    features: frozenset[str] = frozenset()


def _unsupported(name, manifest, detail):
    raise CompileError(f"external crates are not supported without a local path: `{name}`",
                       note=f"{manifest}: {detail}",
                       help='use a library dependency such as tools = { path = "../tools" }')


def _edge(manifest, key, spec, development):
    target_name(key, manifest, "dependency")
    if not isinstance(spec, dict) or "path" not in spec or "git" in spec or "registry" in spec:
        _unsupported(key, manifest, "only local path dependencies are supported")
    unsupported = set(spec) - {"path", "package", "default-features", "features", "optional"}
    if unsupported or development and spec.get("optional", False) is not False:
        fields = sorted(unsupported or {"optional"})
        raise CompileError(f"unsupported dependency option for `{key}` in `{manifest}`: {', '.join(fields)}")
    path = spec["path"]
    if not isinstance(path, str) or not path.strip() or "\0" in path:
        raise CompileError(f"invalid dependency path for `{key}` in `{manifest}`")
    defaults = spec.get("default-features", True)
    features = spec.get("features", [])
    if (not isinstance(defaults, bool) or not isinstance(features, list)
            or any(not isinstance(f, str) or not f for f in features)):
        raise CompileError(f"invalid feature selection for `{key}` in `{manifest}`")
    child = (manifest.parent / path / "Cargo.toml").resolve()
    if not child.is_file():
        raise CompileError(f"could not find manifest for dependency `{key}` at `{child}`")
    return Edge(key, child, defaults, tuple(features), development)


def _read_package(manifest, root):
    data, _ = read_manifest(manifest)
    pkg = data.get("package", {})
    name = pkg.get("name")
    if not name:
        raise CompileError(f"expected a package name in `{manifest}`")
    lib = _library(manifest.parent, name, data)
    if not root and not lib:
        raise CompileError(f"dependency `{name}` has no library target in `{manifest}`")
    if data.get("build-dependencies") or pkg.get("build") or (
            "build" not in pkg and (manifest.parent / "build.rs").is_file()):
        raise CompileError(f"build scripts and build dependencies are unsupported in `{manifest}`")
    return Package(manifest, name, pkg.get("version", "0.1.0"), lib, data)


def _dependency_order(root, packages):
    """Return a stable topological order, with a readable cycle on failure."""
    ordered = []
    active = []
    done = set()

    def visit(manifest):
        if manifest in active:
            loop = active[active.index(manifest):] + [manifest]
            names = " -> ".join(packages[p].name for p in loop)
            raise CompileError(f"cyclic path dependency: {names}", note=str(manifest))
        if manifest in done:
            return
        node = packages[manifest]
        active.append(manifest)
        for edge in node.edges.values():
            visit(edge.target)
        active.pop()
        done.add(manifest)
        ordered.append(node)

    visit(root)
    return tuple(ordered)


def _connect(node, section, key, spec, packages):
    """Add an enabled edge once, binding its name only in the requester."""
    edge = _edge(node.manifest, key, spec, section == "dev-dependencies")
    if edge.target not in packages:
        packages[edge.target] = _read_package(edge.target, False)
    child = packages[edge.target]
    expected = target_name(spec.get("package", key), node.manifest, "dependency package")
    if expected != child.name:
        raise CompileError(f"expected package `{expected}`, found `{child.name}` in `{edge.target}`")
    if not child.library:
        # A binary-only root can occur as a dependency only in a cycle.
        node.edges[section, key] = edge
        return edge
    alias = key.replace("-", "_") if "package" in spec else child.library.crate_name
    if alias in node.imports and node.imports[alias] != edge.target:
        raise CompileError(f"duplicate dependency name `{alias}` in `{node.manifest}`")
    node.edges[section, key] = edge
    node.imports[alias] = edge.target
    if not edge.development:
        node.regular[alias] = edge.target
    return edge


def _resolve(project, test):
    root = project.manifest.resolve()
    packages = {root: _read_package(root, True)}
    pending = deque([root])
    requested = {root: set()}
    defaults = set()

    # A later parent in a diamond may enable new features, which in turn
    # enable more optional packages. Requests only grow. Revisit a child
    # exactly when new input reaches it, then order the active graph.
    while pending:
        manifest = pending.popleft()
        node = packages[manifest]
        sections = ["dependencies"]
        if manifest == root:
            node.features = project.features
            forwarded = project.dependency_features
            selected = project.optional_dependencies
            if test or project.integration:
                sections.append("dev-dependencies")
        else:
            node.features, forwarded, selected = feature_requests(
                node.data, requested[manifest], defaults=manifest in defaults)
        for section in sections:
            for key, spec in node.data.get(section, {}).items():
                if (section == "dependencies" and isinstance(spec, dict)
                        and spec.get("optional") and key not in selected):
                    continue
                edge = node.edges.get((section, key))
                if edge is None:
                    edge = _connect(node, section, key, spec, packages)
                child = edge.target
                first = child not in requested
                features = requested.setdefault(child, set())
                before = len(features)
                features.update(edge.features)
                features.update(f for k, f in forwarded if k == key)
                new_default = edge.defaults and child not in defaults
                if edge.defaults:
                    defaults.add(child)
                if (first or new_default or before != len(features)) and child not in pending:
                    pending.append(child)
    return _dependency_order(root, packages)


def resolve_dependencies(project, *, test=False):
    """Return libraries in dependency-first order, followed by the root package."""
    if not project.manifest:
        if project.dependencies:
            _unsupported(project.dependencies[0], project.entry, "missing Cargo.toml")
        return ()
    try:
        return _resolve(project, test)
    except (OSError, RuntimeError) as exc:
        raise CompileError(f"could not resolve local dependency graph: {exc}") from exc
