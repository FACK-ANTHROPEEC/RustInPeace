"""Select local members from a Cargo workspace before loading any Rust source."""
from __future__ import annotations

from collections import deque
from pathlib import Path

from .diagnostics import CompileError
from .manifest import _DEPENDENCY_TABLES, _read_raw, feature_requests, read_manifest


def _expand(root, entries, key):
    if not isinstance(entries, list):
        raise CompileError(f"expected an array in workspace.{key}")
    result = []
    for name in entries:
        if not isinstance(name, str) or not name or "\0" in name or Path(name).is_absolute():
            raise CompileError(f"expected a relative path in workspace.{key}")
        if any(c in name for c in "*?["):
            try:
                paths = sorted(path for path in root.glob(name) if path.is_dir())
            except (ValueError, NotImplementedError, OSError) as exc:
                raise CompileError(f"invalid workspace member pattern {name!r}: {exc}") from exc
        else:
            paths = [root / name]
        result.extend(p.resolve() for p in paths)
    return result


def _members(root, data):
    ws = data["workspace"]
    root = root.resolve()
    shared = ws.get("dependencies", {})
    if not isinstance(shared, dict):
        raise CompileError(f"expected a workspace.dependencies table in {root}")
    excluded = set(_expand(root, ws.get("exclude", []), "exclude"))
    paths = deque(_expand(root, ws.get("members", []), "members"))
    if "package" in data:
        paths.appendleft(root)
    members = {}
    seen = set()
    while paths:
        directory = paths.popleft()
        if directory in seen or directory in excluded:
            continue
        seen.add(directory)
        path = directory / "Cargo.toml"
        package = _read_raw(path) if directory != root else data
        name = package.get("package", {}).get("name")
        if not isinstance(name, str) or not name:
            raise CompileError(f"expected a package member at {path}")
        if directory != root and "workspace" in package:
            raise CompileError(f"multiple workspace roots found at {root} and {directory}")
        if name in members:
            raise CompileError(f"two packages named {name} in workspace {root}")
        members[name] = directory
        # Local path dependencies inside the workspace also become members.
        # Do not traverse a registry, git repository, or a path outside it.
        for section in _DEPENDENCY_TABLES:
            for key, spec in package.get(section, {}).items():
                base = directory
                if isinstance(spec, dict) and spec.get("workspace") is True:
                    spec = shared.get(key)
                    base = root
                if isinstance(spec, dict) and isinstance(spec.get("path"), str):
                    if "\0" in spec["path"]:
                        raise CompileError(f"invalid dependency path for {key} in {path}")
                    child = (base / spec["path"]).resolve()
                    if root in child.parents and (child / "Cargo.toml").is_file():
                        paths.append(child)
    if "default-members" in ws:
        defaults = set(_expand(root, ws["default-members"], "default-members"))
        unknown = defaults - set(members.values())
        if unknown:
            raise CompileError(f"default member {sorted(unknown)[0]} is not in this workspace")
        members = {key: value for key, value in members.items() if value in defaults}
    if not members:
        raise CompileError(f"workspace contains no selected members in {root}")
    return members


def _requests(members, manifests, features):
    """Distribute package/feature and bare local features across selected roots."""
    requests = {name: [] for name in members}
    for feature in features:
        package, slash, child = feature.partition("/")
        if slash and package in members:
            requests[package].append(child)
            continue
        enabled = False
        for name, data in manifests.items():
            deps = data.get("dependencies", {})
            dep = deps.get(package)
            if (package in data.get("features", {}) or
                    (slash and package.removesuffix("?") in deps) or
                    (isinstance(dep, dict) and dep.get("optional"))):
                requests[name].append(feature)
                enabled = True
        if not enabled:
            raise CompileError(f"workspace has no selected package with feature {feature!r}")
    return requests


def workspace_targets(root, data, *, library, binary, integration, test, multiple, run,
                      features, defaults, all_features):
    from .dependencies import unify_workspace
    from .project import _library, _targets, resolve_targets

    members = _members(root, data)
    manifests = {name: read_manifest(directory / "Cargo.toml")[0]
                 for name, directory in members.items()}
    requests = _requests(members, manifests, features)
    selected = []
    for name, directory in members.items():
        manifest = manifests[name]
        active, _, _ = feature_requests(manifest, requests[name], defaults=defaults,
                                        all_features=all_features)
        if library and _library(directory, name, manifest) is None:
            continue
        if integration and integration not in _targets(directory, name, manifest, "test", active):
            continue
        if binary or run:
            bins = _targets(directory, name, manifest, "bin", active)
            if not bins or (binary and binary not in bins):
                continue
        selected.extend(resolve_targets(
            directory, library=library, binary=binary, integration=integration, run=run,
            test=test, multiple=multiple, features=requests[name], defaults=defaults,
            all_features=all_features, _member=True))
    if not selected:
        raise CompileError(f"no matching targets in workspace {root}")
    if not multiple and len(selected) != 1:
        raise CompileError("multiple targets in workspace", help="select a member directory or a binary")
    outputs = set()
    for item in selected:
        key = item.artifact_name or item.name
        if key in outputs:
            raise CompileError(f"multiple workspace targets would write {key}.py")
        outputs.add(key)
    return unify_workspace(selected, test)
