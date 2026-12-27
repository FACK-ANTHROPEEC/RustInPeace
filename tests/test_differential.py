"""Contracts for reproducible case generation. These tests need no rustc."""
import contextlib
import io
import json
import random
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from rustinpeace.compiler import compile_source
from rustinpeace.diagnostics import CompileError
from tools import differential as diff


class DifferentialTests(unittest.TestCase):
    def test_seed_independence(self):
        state = random.getstate()
        first = diff.generate(2)
        self.assertNotEqual(first, diff.generate(3))
        self.assertEqual(diff.generate(2), first)
        self.assertEqual(state, random.getstate())
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(diff.main(["--show", "2"]), 0)
        self.assertEqual(out.getvalue(), first)

    def test_sample_includes_valid_programs_and_expected_diagnostics(self):
        for seed in range(20):
            with self.subTest(seed=seed):
                source = diff.generate(seed)
                if seed % 4 == 3:
                    error = source.splitlines()[0].split()[-1]
                    with self.assertRaises(CompileError) as cm:
                        compile_source(source)
                    errors = getattr(cm.exception, "errors", [cm.exception])
                    self.assertIn(error, [e.code for e in errors])
                else:
                    release = source.startswith("//@ release")
                    compile(compile_source(source, release=release), "sample.py", "exec")

    def test_failure_preserves_reproducer(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(diff, "OUTPUT", Path(tmp)):
            path = Path(tmp) / "case.rs"
            source = diff.generate(8)
            path.write_text(source, encoding="utf-8")
            with mock.patch.object(diff, "ROOT", Path(tmp)), \
                    mock.patch.object(diff, "check", side_effect=ValueError("boom")), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertFalse(diff.run_case(path, {"args": []}, Path(tmp), seed=8))
            report, = Path(tmp).glob("*/report.json")
            self.assertEqual((report.parent / path.name).read_text(encoding="utf-8"), source)
            data = json.loads(report.read_text(encoding="utf-8"))
            self.assertEqual(data["seed"], 8)
            self.assertIn("ValueError: boom", data["problems"][0])

    def test_only_map_order_is_ignored(self):
        self.assertEqual(diff._canonical_map('{"b": 2, "a": 1}\n'), '{"a": 1, "b": 2}\n')
        for bad in ['{"x": 3, "x": 3}', '{"x": true}', 'invalid', '[]']:
            with self.assertRaises(ValueError):
                diff._canonical_map(bad)
