"""The compiler and the programs it emits travel independently."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

from rustinpeace import __version__
from tools.bundle import build_bundle, build_demo


ROOT = Path(__file__).resolve().parent.parent


class BundleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.work = Path(tmp.name)
        cls.archive = build_bundle(cls.work / "portable compiler.pyz")

    def isolated(self, *args):
        return subprocess.run([sys.executable, "-I", "-S", *args], cwd=self.work,
                              capture_output=True, timeout=40)

    def test_repeatable_and_source_only(self):
        other = build_bundle(self.work / "second.pyz")
        self.assertEqual(other.read_bytes(), self.archive.read_bytes())
        with zipfile.ZipFile(self.archive) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(set(archive.namelist()), {"LICENSE", "__main__.py"} |
                             {"rustinpeace/" + p.name for p in (ROOT / "rustinpeace").glob("*.py")})
        with self.assertRaises(ValueError):
            build_bundle(self.work / "source.py")
        cp = self.isolated(self.archive, "--version")
        self.assertIn(__version__.encode(), cp.stdout, cp.stderr)

    def test_standalone_build_from_multi_crate_package(self):
        root = self.work / "demo"
        shutil.copytree(ROOT / "examples/railboard", root, ignore=shutil.ignore_patterns("target"))
        cp = self.isolated(self.archive, "build", "--release", root, "--all-features")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        out = self.work / "target/release/railboard.py"
        # The generated script needs neither the compiler nor its source assets.
        (root / "schedule/src/departures.txt").write_text("broken", encoding="utf-8")
        cp = self.isolated(out, "12:00")
        self.assertEqual((cp.returncode, cp.stdout, cp.stderr),
                         (0, b"12:00 pm Airport\n6:30 pm North Station\n8:55 pm Harbour\n", b""))

    def test_demo_contents_and_extracted_examples(self):
        demo = build_demo(self.archive)
        with zipfile.ZipFile(demo) as archive:
            self.assertIsNone(archive.testzip())
            self.assertIn("README.md", archive.namelist())
            self.assertEqual(archive.read("rustinpeace.pyz"), self.archive.read_bytes())
            self.assertFalse(any("target/" in p or p.startswith("/") for p in archive.namelist()))
            archive.extractall(self.work / "extracted")
        folder = self.work / "extracted"
        sample = str(folder / "examples/word-index/sample.txt")
        for name, args, expected in [
            ("railboard", ["08:15"], b"Harbour"),
            ("leaderboard", [], b"Mira"),
            ("maze", [], b"46 steps"),
            ("maze", [str(folder / "examples/data/maze.txt")], b"46 steps"),
            ("readings", ["10", "-2", "5", "-4"], b"median=-2"),
            ("word-index", [sample], b"rust"),
            ("summary", [sample], b"bytes=57 lines=3 words=5 word_lines=8"),
        ]:
            with self.subTest(program=name):
                cp = self.isolated(folder / "release" / (name + ".py"), *args)
                self.assertEqual((cp.returncode, cp.stderr), (0, b""))
                self.assertIn(expected, cp.stdout)
        cp = self.isolated(folder / "rustinpeace.pyz", "test", folder / "examples/railboard")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertIn(b"2 passed", cp.stdout)

    def test_test_driver_and_json_diagnostics(self):
        cp = self.isolated(self.archive, "test", ROOT / "examples/leaderboard.rs")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertIn(b"3 passed", cp.stdout)
        cp = self.isolated(self.archive, "check", "--error-format=json", ROOT / "examples/ownership_fail.rs")
        self.assertEqual(cp.returncode, 1, cp.stderr)
        self.assertEqual(json.loads(cp.stderr)[0]["code"], "E0382")
