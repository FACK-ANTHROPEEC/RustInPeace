"""Run unmodified external programs without requiring a Rust installation."""
import json
from pathlib import Path
import tempfile
import unittest

from tools import parity, verify_examples


class ExternalExamples(unittest.TestCase):
    def test_rust_by_example(self):
        root = verify_examples.DIRECTORY
        cases = json.loads((root / "cases.json").read_text(encoding="utf-8"))
        self.assertEqual(set(cases), {f.name for f in root.glob("*.rs")})
        self.assertEqual(len(cases), len({c["sha256"] for c in cases.values()}))
        with tempfile.TemporaryDirectory() as td:
            for name, entry in cases.items():
                path = root / name
                want = dict(mode="run", exit=0, stdout=entry["stdout"], stderr="",
                            source_sha256=entry["sha256"])
                for release in (False, True):
                    with self.subTest(name=name, release=release):
                        meta = dict(parity.parse_meta(path), release=release)
                        self.assertEqual(meta["source_sha256"], want["source_sha256"])
                        got = parity.run_rustinpeace(path, meta, Path(td))
                        problems = parity.compare(meta, got, want)
                        self.assertFalse(problems, "\n".join(problems))
