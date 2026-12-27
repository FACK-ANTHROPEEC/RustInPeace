"""Read public crates.io archives, never invoking Cargo or executing package code."""
from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import tarfile


REGISTRY = "index.crates.io-1949cf8c6b5b557f"
MIN_LIBRARIES = 30


def registry():
    return Path(os.environ.get("CARGO_HOME", Path.home() / ".cargo")) / "registry"


def checksums(root):
    """The cargo sparse index stores NUL-separated versions and JSON records."""
    records = {}
    for path in (root / "index" / REGISTRY / ".cache").rglob("*"):
        if path.is_file():
            for part in path.read_bytes().split(b"\0"):
                if part.startswith(b"{"):
                    data = json.loads(part)
                    if not data.get("yanked"):
                        records[f"{data['name']}-{data['vers']}.crate"] = data["cksum"]
    return records


def relative(member, prefix):
    parts = PurePosixPath(member.name).parts
    if (not member.isfile() or len(parts) < 2 or parts[0] != prefix or ".." in parts
            or "\\" in member.name or ":" in member.name
            or any(PureWindowsPath(p).is_reserved() or p.endswith((" ", ".")) for p in parts)):
        raise ValueError("Unexpected archive member")
    return PurePosixPath(*parts[1:])


def inspect(path, checksum):
    import tomllib

    if sha256(path.read_bytes()).hexdigest() != checksum:
        raise ValueError(f"Cargo index checksum mismatch for {path.name}")
    with tarfile.open(path, mode="r:gz") as archive:
        files = {}
        for item in archive:
            if item.isdir():
                continue
            key = str(relative(item, path.stem))
            if key in files:
                raise ValueError("Duplicate archive member")
            files[key] = item
        if "build.rs" in files or "src/lib.rs" not in files:
            return
        manifest = tomllib.loads(archive.extractfile(files["Cargo.toml"]).read().decode())
    pkg = manifest["package"]
    lib = manifest.get("lib", {})
    if (not re.search(r"\b(MIT|Apache-2\.0)\b", pkg.get("license", ""))
            or pkg.get("build") or lib.get("proc-macro") or lib.get("proc_macro")
            or "proc-macro" in lib.get("crate-type", []) or lib.get("path", "src/lib.rs") != "src/lib.rs"
            or not pkg.get("autolib", True) and not lib):
        return
    for section in [manifest, *manifest.get("target", {}).values()]:
        if section.get("build-dependencies"):
            return
        if any(not isinstance(dep, dict) or not dep.get("optional")
               for dep in section.get("dependencies", {}).values()):
            return
    sources = [item for key, item in files.items() if key.startswith("src/") and key.endswith(".rs")]
    size = sum(item.size for item in sources)
    if size > 1024 * 1024:
        return
    name, version = pkg["name"], pkg["version"]
    if path.stem != f"{name}-{version}":
        raise ValueError("Package name or version does not match its archive")
    return dict(name=name, version=version, edition=pkg.get("edition", "2015"), sha256=checksum,
                archive=path.name, crate=lib.get("name", name.replace("-", "_")),
                group="single" if len(sources) == 1 else "multiple", sources=len(sources),
                source_bytes=size, license=pkg["license"], url=f"https://crates.io/crates/{name}/{version}")


def select(root, excluded):
    known = checksums(root)
    records = {}
    for path in sorted((root / "cache" / REGISTRY).glob("*.crate")):
        if path.name not in known or path.stat().st_size > 4 * 1024 * 1024:
            continue
        item = inspect(path, known[path.name])
        if item and item["name"] not in excluded:
            records.setdefault(item["name"], item)
    chosen = sorted(records.values(), key=lambda item: item["sha256"])
    if len(chosen) < MIN_LIBRARIES:
        raise ValueError(f"Only {len(chosen)} eligible libraries in the crates.io cache")
    return chosen


def extract(root, case, dest):
    path = root / "cache" / REGISTRY / case["archive"]
    if sha256(path.read_bytes()).hexdigest() != case["sha256"]:
        raise ValueError("Crate changed since preparation")
    with tarfile.open(path, mode="r:gz") as archive:
        for member in archive:
            if member.isdir():
                continue
            target = dest / relative(member, path.stem)
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as out:
                out.write(archive.extractfile(member).read())


def measure(out, rustc, batch, invoke, compile_batch, versions):
    """Only check the library with no features enabled. Never run emitted code."""
    from tempfile import TemporaryDirectory

    rows = []
    with TemporaryDirectory() as tmp:
        valid = []
        for index, (case, _) in batch:
            folder = Path(tmp).resolve() / str(index)
            try:
                extract(registry(), case, folder)
            except FileExistsError as exc:
                # Distinct names can alias on case-insensitive filesystems.
                # Never replace a member or drop a package from the survey.
                row = dict(id=index, group=case["group"], name=case["name"], sha256=case["sha256"],
                           rustc=dict(status="extraction_collision", conflicting_path=Path(exc.filename).name))
                for name in versions:
                    row[name] = {"status": "unscored"}
                rows.append(row)
                continue
            build = invoke([rustc, "--crate-name", case["crate"], "--crate-type=lib",
                            "--edition", case["edition"], "--emit=metadata", "src/lib.rs"],
                           folder, 90, CARGO_PKG_NAME=case["name"], CARGO_PKG_VERSION=case["version"],
                           CARGO_CRATE_NAME=case["crate"], CARGO_MANIFEST_DIR=str(folder))
            status = "compile_timeout" if build.get("timeout") else "compile_error" if build["exit"] else "valid"
            row = dict(id=index, group=case["group"], name=case["name"], sha256=case["sha256"],
                       rustc=dict(status=status, build=build))
            if status == "valid":
                valid.append((row, str(folder)))
            else:
                for name in versions:
                    row[name] = {"status": "unscored"}
            rows.append(row)
        if valid:
            for name in versions:
                results = compile_batch(out / f"{name}.pyz", [folder for _, folder in valid], crates=True)
                for i, (row, _) in enumerate(valid):
                    row[name] = results[i]
    return rows
