"""Read a project's Cargo directory source, with versions pinned by Cargo.lock.

There is no network resolver here. Only dependency edges of the requesting
package in the lockfile are candidates. A vendor directory may contain
other versions and packages that belong to unrelated workspace members.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath
import re

from .cargo_version import matches
from .diagnostics import CompileError
from .manifest import _read_raw, read_manifest, target_name

_REGISTRY = "registry+https://github.com/rust-lang/crates.io-index"


def _load(path):
    try:
        import tomllib
    except ImportError:
        raise CompileError("Cargo directory sources require Python 3.11 or later") from None
    try:
        return tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise CompileError(f"cannot read {path}: {exc}") from exc


def _owner(manifest):
    """Look only for project-local Cargo configuration and a matching lock."""
    owner = manifest.parent
    data = _read_raw(manifest)
    pkg = data.get("package", {})
    pointer = pkg.get("workspace")
    if isinstance(pointer, str):
        owner = (owner / pointer).resolve()
    elif "workspace" not in data:
        for parent in owner.parents:
            candidate = parent / "Cargo.toml"
            if candidate.is_file() and "workspace" in _read_raw(candidate):
                owner = parent
                break
    return owner


def _directory(manifest, owner):
    for directory in (manifest.parent, owner):
        for name in ("config", "config.toml"):
            config = directory / ".cargo" / name
            if not config.is_file():
                continue
            sources = _load(config).get("source", {})
            if not isinstance(sources, dict):
                raise CompileError(f"invalid source table in {config}")
            registry = sources.get("crates-io", {})
            if not isinstance(registry, dict):
                raise CompileError(f"invalid crates-io source in {config}")
            replacement = registry.get("replace-with")
            if not isinstance(replacement, str):
                continue
            source = sources.get(replacement)
            if not isinstance(source, dict) or not isinstance(source.get("directory"), str):
                raise CompileError(f"expected a local directory for source {replacement!r} in {config}")
            dest = source["directory"]
            if not dest or "\0" in dest:
                raise CompileError(f"invalid vendor path in {config}")
            return (directory / dest).resolve()
    return None


def _verify(directory, checksum):
    """Check Cargo's declared archive identity and individual vendored files."""
    file = directory / ".cargo-checksum.json"
    try:
        record = json.loads(file.read_bytes())
        if (not isinstance(record, dict) or record.get("package") != checksum
                or not isinstance(record.get("files"), dict)):
            raise CompileError(f"vendor checksum does not match Cargo.lock in {directory}")
        for name, expected in record["files"].items():
            parts = PurePosixPath(name)
            if parts.is_absolute() or ".." in parts.parts or "\\" in name or ":" in name or "\0" in name:
                raise CompileError(f"invalid vendor file path in {file}")
            path = (directory / parts).resolve()
            if directory not in path.parents or not path.is_file():
                raise CompileError(f"missing or invalid vendor file {name!r} in {directory}")
            if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                raise CompileError(f"vendored file checksum changed: {path}")
        # A newly inserted Rust module could change name resolution.
        for path in directory.rglob("*"):
            if path.is_file() and (path.suffix == ".rs" or path.name == "Cargo.toml"):
                if path.relative_to(directory).as_posix() not in record["files"]:
                    raise CompileError(f"unlisted vendored source file: {path}")
    except (ValueError, OSError) as exc:
        raise CompileError(f"cannot verify vendored package in {directory}: {exc}") from exc


class DirectorySource:
    """One resolver per dependency graph. Never share a cache across builds."""

    def __init__(self, root):
        self.root = root
        self.packages = None
        self.loaded = {}
        self.origins = {}

    def _initialize(self):
        self.owner = _owner(self.root)
        self.directory = _directory(self.root, self.owner)
        root = self.owner / "Cargo.toml"
        patch = _read_raw(root).get("patch", {})
        if not isinstance(patch, dict) or not isinstance(patch.get("crates-io", {}), dict):
            raise CompileError(f"invalid [patch.crates-io] table in {root}")
        self.patches = {}
        for key, entry in patch.get("crates-io", {}).items():
            if not isinstance(entry, dict):
                raise CompileError(f"expected a local path patch for `{key}` in {root}")
            name = target_name(entry.get("package", key), root, "patch package")
            self.patches.setdefault(name, []).append(entry)
        if not self.patches and self.directory is None:
            return False
        lock = self.owner / "Cargo.lock"
        if not lock.is_file():
            if self.directory is not None:
                raise CompileError(f"a vendored dependency requires {lock}")
            self.packages = []
            return True
        data = _load(lock)
        entries = data.get("package")
        if (data.get("version") not in (3, 4) or not isinstance(entries, list)
                or not all(isinstance(e, dict) for e in entries)):
            raise CompileError(f"expected Cargo.lock format 3 or 4 in {lock}")
        if not entries:
            raise CompileError(f"empty package list in {lock}")
        self.packages = entries
        return True

    def _local_candidates(self, name, requirement):
        """Only workspace-root path patches participate in crates.io edges."""
        candidates = {}
        for entry in self.patches.get(name, ()):
            path = entry.get("path")
            if (not isinstance(path, str) or not path.strip() or "\0" in path
                    or set(entry) - {"path", "package", "version"}):
                raise CompileError(f"unsupported patch for `{name}`, expected a local path")
            folder = (self.owner / path).resolve()
            manifest = folder / "Cargo.toml"
            data, _ = read_manifest(manifest)
            package = data.get("package", {})
            if package.get("name") != name:
                raise CompileError(f"patch for `{name}` selects a different package in {manifest}")
            version = package.get("version", "0.0.0")
            try:
                if "version" in entry and not matches(version, entry["version"]):
                    raise CompileError(f"patch version mismatch for `{name}` in {manifest}")
                if not matches(version, requirement):
                    continue
            except ValueError:
                raise CompileError(f"invalid version requirement for patch `{name}`") from None
            if version in candidates:
                raise CompileError(f"duplicate patch for {name} {version}")
            candidates[version] = folder
        return candidates

    def resolve(self, parent, key, spec):
        if self.packages is None and not self._initialize():
            return None
        name = target_name(spec.get("package", key), parent.manifest, "dependency package")
        local = self._local_candidates(name, spec["version"])
        if not self.packages:
            if len(local) > 1:
                raise CompileError(f"multiple matching patches for {name}, supply Cargo.lock")
            return next(iter(local.values()), None)
        version = parent.data["package"].get("version", "0.0.0")
        source = self.origins.get(parent.manifest)
        parents = [p for p in self.packages if p.get("name") == parent.name and
                   p.get("version") == version and p.get("source") == source]
        if len(parents) != 1:
            raise CompileError(f"missing or ambiguous Cargo.lock entry for {parent.name} {version}")
        edges = parents[0].get("dependencies", [])
        if not isinstance(edges, list) or not all(isinstance(e, str) for e in edges):
            raise CompileError(f"invalid Cargo.lock dependencies for {parent.name}")
        candidates = []
        for pkg in self.packages:
            if pkg.get("name") != name:
                continue
            v = pkg.get("version")
            if not isinstance(v, str):
                raise CompileError(f"invalid version for {name} in Cargo.lock")
            source = pkg.get("source")
            names = {name, f"{name} {v}"}
            if source == _REGISTRY:
                names.add(f"{name} {v} ({_REGISTRY})")
            elif source is not None or v not in local:
                continue
            if not names.intersection(edges):
                continue
            try:
                if matches(v, spec["version"]):
                    candidates.append(pkg)
            except ValueError:
                raise CompileError(f"invalid version requirement for {name} in {parent.manifest}") from None
        if len(candidates) != 1:
            raise CompileError(f"expected one locked version of {name} for {parent.name}, found {len(candidates)}")
        version = candidates[0]["version"]
        if candidates[0].get("source") is None:
            return local[version]
        if self.directory is None:
            raise CompileError(f"Cargo.lock selects registry package {name} {version} without a directory source")
        checksum = candidates[0].get("checksum")
        if not isinstance(checksum, str) or not re.fullmatch("[0-9a-f]{64}", checksum):
            raise CompileError(f"missing or invalid checksum for {name} {version} in Cargo.lock")
        ident = (name, version, checksum)
        if ident not in self.loaded:
            for folder in (f"{name}-{version}", name):
                package = (self.directory / folder).resolve()
                path = package / "Cargo.toml"
                if package.parent != self.directory or not path.is_file():
                    continue
                metadata = _read_raw(path).get("package", {})
                if metadata.get("name") != name or metadata.get("version") != version:
                    continue
                _verify(package, checksum)
                self.loaded[ident] = package
                self.origins[path] = _REGISTRY
                break
            else:
                raise CompileError(f"cannot find vendored {name} {version} in {self.directory}")
        return self.loaded[ident]
