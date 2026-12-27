"""Run CLI subprocesses without leaving build artifacts in the checkout."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parent.parent


def run_cli(*args, cwd=None, env=None):
    if cwd is None:
        with tempfile.TemporaryDirectory() as temp:
            return run_cli(*args, cwd=temp, env=env)
    options = [str(a) for a in args]
    for i, value in enumerate(options):
        if value == "--":
            break
        if value.startswith(("examples/", "corpus/")):
            options[i] = str(ROOT / value)
            break
    environment = dict(os.environ if env is None else env, PYTHONPATH=str(ROOT))
    return subprocess.run(
        [sys.executable, "-m", "rustinpeace", *options],
        cwd=cwd, env=environment, capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
