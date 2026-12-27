"""Resolve a graph of local Cargo path libraries, without running Cargo.

The manifest's canonical path identifies a package. Imports are local to the
edge that declared them. A diamond therefore shares a single type namespace
even when its two parents use different names for the common library.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field, replace
from pathlib import Path

from .diagnostics import CompileError
from .cargo_version import require_local_version
from .manifest import feature_requests, read_manifest, target_name
from .project import Library, _library
from .vendor import DirectorySource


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
    unsupported = set(spec) - {"path", "version", "package", "default-features", "features", "optional"}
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


def _connect(node, section, key, spec, packages, vendor):
    """Add an enabled edge once, binding its name only in the requester."""
    if isinstance(spec, str):
        spec = {"version": spec}
    if (isinstance(spec, dict) and "version" in spec
            and not {"path", "git", "registry"}.intersection(spec)):
        path = vendor.resolve(node, key, spec)
        if path is not None:
            spec = dict(spec, path=str(path))
    edge = _edge(node.manifest, key, spec, section == "dev-dependencies")
    if edge.target not in packages:
        packages[edge.target] = _read_package(edge.target, False)
    child = packages[edge.target]
    expected = target_name(spec.get("package", key), node.manifest, "dependency package")
    if expected != child.name:
        raise CompileError(f"expected package `{expected}`, found `{child.name}` in `{edge.target}`")
    if "version" in spec:
        require_local_version(expected, child.data["package"].get("version", "0.0.0"),
                              spec["version"], node.manifest)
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


def _collect(projects, test, shared=()):
    """Solve a monotone feature graph, potentially seeded by several roots."""
    roots = {p.manifest.resolve(): p for p in projects}
    development = {p.manifest.resolve() for p in projects if p.integration or test}
    packages = {root: _read_package(root, True) for root in roots}
    vendor = DirectorySource(next(iter(roots)))
    pending = deque(roots)
    requested = {}
    inherited = {manifest: features for manifest, features, _ in shared}
    defaults = {manifest for manifest, _, default in shared if default}
    for manifest, project in roots.items():
        # Include non-local command-line inputs such as library/feature.
        names = set(project.features)
        names.update(f"{key}/{feat}" for key, feat in project.dependency_features)
        names.update("dep:" + key for key in project.optional_dependencies)
        names.update(inherited.get(manifest, ()))
        requested[manifest] = names

    # A later parent in a diamond may enable new features, which in turn
    # enable more optional packages. Requests only grow. Revisit a child
    # exactly when new input reaches it, then order the active graph.
    while pending:
        manifest = pending.popleft()
        node = packages[manifest]
        sections = ["dependencies"]
        if manifest in development:
            sections.append("dev-dependencies")
        node.features, forwarded, selected = feature_requests(
            node.data, requested[manifest], defaults=manifest in defaults)
        for section in sections:
            for key, spec in node.data.get(section, {}).items():
                if (section == "dependencies" and isinstance(spec, dict)
                        and spec.get("optional") and key not in selected):
                    continue
                edge = node.edges.get((section, key))
                if edge is None:
                    edge = _connect(node, section, key, spec, packages, vendor)
                child = edge.target
                first = child not in requested
                features = requested.setdefault(child, set(inherited.get(child, ())))
                before = len(features)
                features.update(edge.features)
                features.update(f for k, f in forwarded if k == key)
                new_default = edge.defaults and child not in defaults
                if edge.defaults:
                    defaults.add(child)
                if (first or new_default or before != len(features)) and child not in pending:
                    pending.append(child)
    requests = tuple((path, frozenset(names), path in defaults) for path, names in requested.items())
    return packages, requests


def unify_workspace(projects, test):
    """Share requests between selected roots while keeping import scopes separate."""
    if len({p.manifest for p in projects}) < 2:
        return tuple(projects)
    packages, requests = _collect(projects, test)
    return tuple(replace(p, features=packages[p.manifest.resolve()].features,
                         workspace_features=requests) for p in projects)


def resolve_dependencies(project, *, test=False):
    """Return libraries in dependency-first order, followed by the root package."""
    if not project.manifest:
        if project.dependencies:
            _unsupported(project.dependencies[0], project.entry, "missing Cargo.toml")
        return ()
    try:
        packages, _ = _collect((project,), test, project.workspace_features)
        return _dependency_order(project.manifest.resolve(), packages)
    except (OSError, RuntimeError) as exc:
        raise CompileError(f"could not resolve local dependency graph: {exc}") from exc
