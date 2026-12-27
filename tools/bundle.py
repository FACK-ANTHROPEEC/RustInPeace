#!/usr/bin/env python3
"""Build the portable RustInPeace compiler as a reproducible Python zip application."""
from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile


ROOT = Path(__file__).resolve().parent.parent
DEFAULT = ROOT / "target" / "rustinpeace.pyz"
ENTRY = """from rustinpeace.cli import main

raise SystemExit(main())
"""


def members():
    """Include compiler sources and license only. Normalize checkout line endings."""
    yield "__main__.py", ENTRY
    yield "LICENSE", (ROOT / "LICENSE").read_text(encoding="utf-8")
    for path in sorted((ROOT / "rustinpeace").glob("*.py"), key=lambda p: p.name):
        yield "rustinpeace/" + path.name, path.read_text(encoding="utf-8")


def _archive(output, content):
    """Write fixed metadata and replace the destination after closing the zip."""
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=output.parent, suffix=".tmp", delete=False) as stream:
            temp = Path(stream.name)
            with zipfile.ZipFile(stream, "w") as archive:
                for name, data in content:
                    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                    info.compress_type = zipfile.ZIP_DEFLATED
                    info.create_system = 3
                    info.external_attr = 0o100644 << 16
                    archive.writestr(info, data)
        temp.replace(output)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    return output


def build_bundle(output=DEFAULT):
    output = Path(output)
    if output.suffix != ".pyz":
        raise ValueError("the output must be a .pyz file")

    def checked():
        for name, source in members():
            if name.endswith(".py"):
                compile(source, name, "exec", dont_inherit=True)
            yield name, source.encode("utf-8")

    return _archive(output, checked())


# Explicit inputs keep incidental notes, caches and generated files out of the archive.
EXAMPLES = {
    "leaderboard.rs": ("leaderboard.rs", "data/scores.tsv"),
    "maze.rs": ("maze.rs", "data/maze.txt"),
    "readings": ("readings/Cargo.toml", "readings/src/main.rs", "readings/src/stats.rs",
                 "readings/src/stats/tests.rs"),
    "word-index": tuple("word-index/" + name for name in (
        "Cargo.toml", "Cargo.lock", "sample.txt", "src/main.rs", "src/lib.rs",
        "src/summary.rs", "src/words.rs", "tests/public_api.rs")),
    "railboard": tuple("railboard/" + name for name in (
        "Cargo.toml", "Cargo.lock", "src/main.rs", "display/Cargo.toml", "display/src/lib.rs",
        "rail-time/Cargo.toml", "rail-time/src/lib.rs", "schedule/Cargo.toml",
        "schedule/src/lib.rs", "schedule/src/departures.txt")),
}
PROGRAMS = ("leaderboard", "maze", "readings", "word-index", "summary", "railboard")


def build_demo(compiler):
    """Compile the distributed examples with the newly built archive itself."""
    compiler = Path(compiler).resolve()
    output = compiler.with_name(compiler.stem + "-demo.zip")
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        contents = [("rustinpeace.pyz", compiler.read_bytes())]
        for dest, src in [("README.md", "docs/PORTABLE.md"), ("LICENSE", "LICENSE")]:
            contents.append((dest, (ROOT / src).read_text(encoding="utf-8").encode("utf-8")))
        for target, paths in EXAMPLES.items():
            for path in paths:
                name = "examples/" + path
                data = (ROOT / name).read_text(encoding="utf-8").encode("utf-8")
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_bytes(data)
                contents.append((name, data))
            subprocess.run([sys.executable, "-I", "-S", str(compiler),
                            "build", "--release", "examples/" + target],
                           cwd=root, check=True, timeout=60)
        for name in PROGRAMS:
            data = (root / "target" / "release" / (name + ".py")).read_bytes()
            contents.append(("release/" + name + ".py", data))
        return _archive(output, contents)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-o", "--output", type=Path, default=DEFAULT, help="destination .pyz file")
    parser.add_argument("--demo", action="store_true", help="also build an offline example archive")
    options = parser.parse_args(argv)
    try:
        output = build_bundle(options.output)
        print(f"Built {output} ({output.stat().st_size:,} bytes)")
        if options.demo:
            demo = build_demo(output)
            print(f"Built {demo} ({demo.stat().st_size:,} bytes)")
    except (OSError, ValueError, SyntaxError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
