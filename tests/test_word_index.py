"""A whole dependency-free package exercised through stdin and the filesystem."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from rustinpeace.compiler import check_project
from rustinpeace.project import resolve_targets


ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "examples" / "word-index"


class WordIndexTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def binaries(self, defaults=True):
        paths = {}
        for target in resolve_targets(PACKAGE, defaults=defaults, multiple=True):
            if not target.library:
                script = self.root / f"{target.name}.py"
                script.write_bytes(check_project(target).emit_python().encode("utf-8"))
                paths[target.name] = [sys.executable, "-I", "-S", str(script)]
        return paths

    def run_tool(self, command, data=b"", args=()):
        proc = subprocess.run([*command, *args], input=data, cwd=self.root, capture_output=True, timeout=30)
        return proc.returncode, proc.stdout, proc.stderr

    def test_known_output_and_error(self):
        commands = self.binaries()
        self.assertEqual(set(commands), {"word-index", "summary"})
        data = "Rust rust\n\n猫 🦀 RUST\n".encode()
        got = self.run_tool(commands["word-index"], data)
        self.assertEqual(got, (0, "rust\t1,3\n猫\t3\n".encode(), b""))
        self.assertEqual(self.run_tool(commands["summary"], data),
                         (0, f"bytes={len(data)} lines=3 words=2 word_lines=3\n".encode(), b""))
        code, out, err = self.run_tool(commands["word-index"], b"\xff")
        self.assertEqual((code, out), (1, b""))
        self.assertIn(b"UTF-8", err)
        self.assertNotIn(b"Traceback", err)

    @unittest.skipUnless(shutil.which("cargo"), "cargo unavailable")
    def test_offline_cargo_parity(self):
        # Build a private copy so Cargo never modifies the example or its lockfile.
        root = self.root / "crate"
        shutil.copytree(PACKAGE, root, ignore=shutil.ignore_patterns("target"))
        samples = [b"", b"one TWO two\r\none\tTwo\n\n", "猫_2 / été Café\n猫_2\n".encode(),
                   "Καλημέρα κόσμε\n孤独 🦀\nRust123! rust123".encode(),
                   b"trailing CR\r", b"\xff"]
        file = self.root / "中文 sample.txt"
        file.write_bytes(samples[2])
        for defaults in (True, False):
            flags = [] if defaults else ["--no-default-features"]
            native = ["cargo", "--offline", "--locked", "--quiet", "--manifest-path", str(root / "Cargo.toml"),
                      "--target-dir", str(self.root / "native"), *flags]
            for action in ("test", "build"):
                result = subprocess.run(["cargo", action, *native[1:]], cwd=self.root,
                                        capture_output=True, timeout=120)
                self.assertEqual(result.returncode, 0, result.stderr)
            for name, command in self.binaries(defaults=defaults).items():
                binary = self.root / "native/debug" / (name + (".exe" if os.name == "nt" else ""))
                for data, args in [*((sample, ()) for sample in samples),
                                   (b"mixed CASE\n", ("-",)), (b"ignored", (str(file),))]:
                    with self.subTest(binary=name, defaults=defaults, args=args, data=data):
                        rust = self.run_tool([binary], data, args)
                        self.assertEqual(self.run_tool(command, data, args), rust)
