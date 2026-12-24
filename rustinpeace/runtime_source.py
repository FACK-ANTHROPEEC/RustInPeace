"""Runtime shim loader embedded into every compiled .py file.

The runtime itself lives in ``rustinpeace/runtime.py`` as a real, importable,
syntax-highlighted Python module. This loader exposes its source as ``RUNTIME``
so generated files remain completely self-contained.
"""
from pathlib import Path

_RUNTIME_PATH = Path(__file__).with_name("runtime.py")
RUNTIME = _RUNTIME_PATH.read_text(encoding="utf-8")
