"""Select local Cargo-style targets and write standalone outputs."""
from __future__ import annotations

import tempfile
from dataclasses import dataclass
from pathlib import Path

from .diagnostics import CompileError
from .manifest import _small_manifest, feature_requests, read_manifest, target_name


@dataclass(frozen=True)
class Library:
    entry: Path
    crate_name: str


@dataclass(frozen=True)
class Project:
    """One independently checked target. A binary may link its package library."""
    entry: Path
    name: str
    version: str
    library: bool
    dependencies: tuple[str, ...]
    linked_library: Library | None = None
    integration: bool = False
    artifact_name: str = ""
    features: frozenset[str] = frozenset()
    package: str = ""
    manifest: Path | None = None
    dependency_features: tuple[tuple[str, str], ...] = ()
    optional_dependencies: frozenset[str] = frozenset()
    workspace_features: tuple[tuple[Path, frozenset[str], bool], ...] = ()

    @property
    def kind(self):
        return "lib" if self.library else "test" if self.integration else "bin"


def _required(path):
    if not path.is_file():
        raise CompileError(f"couldn't read `{path}`: No such file or directory (os error 2)")
    return path


def _entry(root, spec, default):
    if "path" not in spec:
        return default
    value = spec["path"]
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise CompileError(f"invalid target path in `{root / 'Cargo.toml'}`")
    return root / value


def _find(root, filename):
    return next((p for p in (root / "src" / filename, root / filename) if p.is_file()), None)


def _discover(folder):
    """Find single-file and directory targets in a stable order."""
    if folder.is_dir():
        for item in sorted(folder.iterdir()):
            if item.name.startswith("."):
                continue
            if item.suffix == ".rs" and item.is_file():
                yield item.stem, item
            elif (item / "main.rs").is_file():
                yield item.name, item / "main.rs"


def _targets(root, package, data, kind, features):
    manifest = root / "Cargo.toml"
    folder = root / ("src/bin" if kind == "bin" else "tests")
    implicit = list(_discover(folder))
    main = _find(root, "main.rs") if kind == "bin" else None
    if main:
        implicit.insert(0, (package, main))
    inferred = dict(implicit)
    targets = {}
    requirements = {}
    for spec in data.get(kind, []):
        name = target_name(spec.get("name"), manifest, kind)
        if name in targets:
            raise CompileError(f"duplicate {kind} target `{name}` in `{manifest}`")
        path = _entry(root, spec, inferred.get(name))
        if path is None:
            raise CompileError(f"could not find a source file for {kind} target `{name}`")
        targets[name] = path
        required = spec.get("required-features", [])
        if not isinstance(required, list) or not all(isinstance(k, str) for k in required):
            raise CompileError(f"invalid required-features for `{name}` in `{manifest}`")
        requirements[name] = set(required)
    if data.get("package", {}).get(f"auto{kind}s", True):
        for name, path in implicit:
            if path in targets.values():
                continue
            if name in targets:
                raise CompileError(f"duplicate {kind} target `{name}` in `{manifest}`")
            targets[name] = path
    return {key: path for key, path in targets.items() if requirements.get(key, set()) <= features}


def _library(root, package_name, data):
    spec = data.get("lib", {})
    if "lib" not in data and not data.get("package", {}).get("autolib", True):
        return None
    path = _entry(root, spec, _find(root, "lib.rs"))
    if path is None:
        if "lib" in data:
            raise CompileError(f"could not find a library target in `{root}`")
        return None
    name = target_name(spec["name"], root / "Cargo.toml", "library") if "name" in spec else package_name
    return Library(path, name.replace("-", "_"))


def resolve_targets(arg=None, *, library=False, binary=None, integration=None,
                    test=False, multiple=False, run=False, features=(), defaults=True,
                    all_features=False, _member=False):
    """Select targets for one invocation, before reading any Rust sources."""
    if sum((library, binary is not None, integration is not None)) > 1:
        raise CompileError("choose only one of `--lib`, `--bin` and `--test`")
    path = Path(arg or ".")
    if path.name == "Cargo.toml" and not path.is_dir():
        _required(path)
        path = path.parent
    if not path.is_dir():
        _required(path)
        if binary is not None or integration is not None:
            raise CompileError("select named targets from a package directory or Cargo.toml")
        if path.name not in ("main.rs", "lib.rs"):
            return (Project(path, path.stem, "0.1.0", library, (), features=frozenset(features)),)
        root = path.parent.parent if path.parent.name == "src" else path.parent
    else:
        root = path
    manifest = root / "Cargo.toml"
    data, deps = read_manifest(manifest)
    if (not _member and path.is_dir() and "workspace" in data
            and ("package" not in data or "default-members" in data["workspace"])):
        from .workspace import workspace_targets
        return workspace_targets(root, data, library=library, binary=binary, integration=integration,
                                 test=test, multiple=multiple, run=run, features=features,
                                 defaults=defaults, all_features=all_features)
    pkg = data.get("package", {})
    active, forwarded, optional = feature_requests(data, features, defaults=defaults, all_features=all_features)
    fallback = (root.resolve().name or "main") if path.is_dir() else path.stem
    name = pkg.get("name", fallback)
    version = pkg.get("version", "0.1.0")
    options = {"features": active, "package": pkg.get("name", ""),
               "manifest": manifest if manifest.is_file() else None,
               "dependency_features": forwarded, "optional_dependencies": optional}
    lib = _library(root, name, data)
    libname = data.get("lib", {}).get("name", name)
    if not path.is_dir():
        is_library = library or path.name == "lib.rs"
        return (Project(path, libname if is_library else name, version, is_library, deps,
                        None if is_library else lib, **options),)

    bins = _targets(root, name, data, "bin", active)
    selected = []
    if library or (lib and binary is None and integration is None and not run):
        if not lib:
            raise CompileError(f"no library target found in `{root}`")
        output = libname + "_lib" if libname in bins else libname
        selected.append(Project(lib.entry, libname, version, True, deps, artifact_name=output, **options))
    if not library and integration is None:
        if binary is None and not multiple and (run or not test):
            binary = pkg.get("default-run")
            if binary is None and len(bins) > 1:
                raise CompileError("cannot choose a binary to run",
                                   help="use `--bin NAME`. Available binaries include " + ", ".join(bins))
        if binary is not None and binary not in bins:
            raise CompileError(f"no binary target named `{binary}`",
                               help="available binaries include " + ", ".join(bins) if bins else None)
        for key, src in bins.items():
            if binary is None or key == binary:
                selected.append(Project(src, key, version, False, deps, lib, **options))
    if integration is not None or (test and multiple and not library and binary is None):
        integrations = _targets(root, name, data, "test", active)
        if integration is not None and integration not in integrations:
            raise CompileError(f"no integration test target named `{integration}`")
        for key, src in integrations.items():
            if integration is None or key == integration:
                selected.append(Project(src, key, version, False, deps, lib, True, "test_" + key, **options))
    if not selected:
        if run:
            raise CompileError("a binary target is required for `run`",
                               help="provide src/main.rs, or use `test` to run library tests")
        raise CompileError(f"could not find a Rust target in `{root}`",
                           help="provide src/main.rs or src/lib.rs, or specify an entry file")
    if not multiple:
        # Inspection and the single-target API return exactly one artifact.
        selected = [selected[0] if test or library else selected[-1]]
    outputs = set()
    for target in selected:
        _required(target.entry)
        key = target.artifact_name or target.name
        if key in outputs:
            raise CompileError(f"multiple targets would write `{key}.py`")
        outputs.add(key)
    return tuple(selected)


def resolve_project(arg=None, *, library=False, test=False, binary=None, integration=None,
                    features=(), defaults=True, all_features=False):
    return resolve_targets(arg, library=library, binary=binary, integration=integration, test=test,
                           features=features, defaults=defaults, all_features=all_features)[0]


def write_artifact(project, source, *, release=False, test=False):
    """Keep the previous good artifact intact if compilation or writing fails."""
    folder = Path("target") / ("release" if release else "debug")
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / ((project.artifact_name or project.name) + ("_tests.py" if test else ".py"))
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=folder, mode="w", encoding="utf-8",
                                         newline="\n", suffix=".tmp", delete=False) as stream:
            tmp = Path(stream.name)
            stream.write(source)
        tmp.replace(dest)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
    return dest
