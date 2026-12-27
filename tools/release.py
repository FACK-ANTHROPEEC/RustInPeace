"""Build and exercise local release artifacts. This tool never publishes them."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import venv

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from rustinpeace import __version__
from tools.bundle import build_bundle, build_demo


def run(args, cwd, *, capture=False):
    return subprocess.run(args, cwd=cwd, check=True, capture_output=capture, timeout=180,
                          env=dict(os.environ, PYTHONPATH="", PIP_NO_INDEX="1",
                                   PIP_DISABLE_PIP_VERSION_CHECK="1", PIP_NO_CACHE_DIR="1"))


def build_wheel(stage):
    """Use only the checkout's package files and locally installed build tools."""
    source = stage / "source"
    source.mkdir()
    for name in ("pyproject.toml", "README.md", "LICENSE"):
        shutil.copyfile(ROOT / name, source / name)
    package = source / "rustinpeace"
    package.mkdir()
    for module in (ROOT / "rustinpeace").glob("*.py"):
        shutil.copyfile(module, package / module.name)
    run([sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation",
         "--wheel-dir", stage, source], stage)
    wheel, = stage.glob("*.whl")
    if not wheel.name.startswith(f"rustinpeace-{__version__}-"):
        raise RuntimeError(f"wheel version disagrees with __version__: {wheel.name}")
    return wheel


def smoke_test(wheel, compiler):
    with tempfile.TemporaryDirectory() as td:
        work = Path(td)
        env = work / "venv"
        venv.EnvBuilder(with_pip=False).create(env)
        commands = env / ("Scripts" if os.name == "nt" else "bin")
        cli = commands / ("rustinpeace.exe" if os.name == "nt" else "rustinpeace")
        run([sys.executable, "-m", "pip", "--python", env, "install", "--no-deps", wheel], work)
        for invocation in [[cli], [sys.executable, "-I", "-S", compiler]]:
            result = run([*invocation, "--version"], work, capture=True)
            if not result.stdout.startswith(f"rustinpeace {__version__} ".encode()):
                raise RuntimeError(f"unexpected CLI version {result.stdout!r}")
            run([*invocation, "test", ROOT / "examples/maze.rs"], work)
            run([*invocation, "build", "--release", ROOT / "examples/maze.rs"], work)
            generated = work / "target/release/maze.py"
            result = run([sys.executable, "-I", "-S", generated], work, capture=True)
            if result.stderr or result.stdout.splitlines()[0] != b"46 steps":
                raise RuntimeError(f"unexpected maze result {result!r}")
            generated.unlink()


def main():
    output = ROOT / "target" / f"v{__version__}"
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output) as tmp:
        stage = Path(tmp).resolve()
        compiler = build_bundle(stage / "rustinpeace.pyz")
        demo = build_demo(compiler)
        wheel = build_wheel(stage)
        smoke_test(wheel, compiler)
        artifacts = [compiler, demo, wheel]
        sums = stage / "SHA256SUMS"
        sums.write_bytes("".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n"
                                 for p in artifacts).encode("ascii"))
        for artifact in [*artifacts, sums]:
            path = artifact.replace(output / artifact.name)
            print(path.relative_to(ROOT))


if __name__ == "__main__":
    main()
