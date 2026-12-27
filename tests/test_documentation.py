"""Keep the first-run walkthrough and translations tied to real output."""
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

from rustinpeace import CompileError, check_file, check_project, compile_source
from rustinpeace.project import resolve_project


ROOT = Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")
GUIDE = (ROOT / "docs/rust-python-cheatsheet.md").read_text(encoding="utf-8")


def snippets(doc, language):
    return re.findall(r"^```" + language + r"\n(.*?)^```$", doc, re.MULTILINE | re.DOTALL)


class DocumentationTests(unittest.TestCase):
    def test_local_links_and_balanced_fences(self):
        for doc in [ROOT / "README.md", ROOT / "corpus/README.md", *(ROOT / "docs").glob("*.md")]:
            text = doc.read_text(encoding="utf-8")
            self.assertEqual(text.count("```") % 2, 0, doc)
            for link in re.findall(r"\]\(([^)]+)\)", text):
                if "://" not in link and not link.startswith("#"):
                    target = doc.parent / link.partition("#")[0]
                    self.assertTrue(target.exists(), f"{doc.name}: {link}")

    def test_readme_api(self):
        blocks = snippets(README, "python")
        self.assertTrue(blocks)
        for source in blocks:
            cp = subprocess.run([sys.executable, "-S", "-c", source], cwd=ROOT, capture_output=True, timeout=30)
            self.assertEqual(cp.returncode, 0, cp.stderr)

    def test_readme_standalone_outputs(self):
        leaderboard = check_file(ROOT / "examples/leaderboard.rs")
        target = resolve_project(ROOT / "examples/railboard", features=["compact", "clock12"])
        board = check_project(target)
        with tempfile.TemporaryDirectory() as td:
            for unit, args in [(leaderboard, []), (board, ["12:00"])]:
                script = Path(td) / "standalone.py"
                script.write_bytes(unit.emit_python().encode("utf-8"))
                cp = subprocess.run([sys.executable, "-I", "-S", str(script), *args], cwd=td,
                                    capture_output=True, timeout=30)
                self.assertEqual((cp.returncode, cp.stderr), (0, b""))
                self.assertIn(cp.stdout.decode("utf-8"), snippets(README, "text"))

    def test_ownership_jump_target(self):
        with self.assertRaises(CompileError) as caught:
            check_file(ROOT / "examples/ownership_fail.rs")
        record = caught.exception.to_dict()
        self.assertEqual(record["code"], "E0382")
        pos = record["span"]
        marker = f"examples/ownership_fail.rs:{pos['line']}:{pos['col']}"
        self.assertIn(marker, README)
        self.assertIn(marker, record["rendered"].replace("\\", "/"))

    def test_generated_code_in_the_language_guide(self):
        add, cell = snippets(GUIDE, "rust")
        debug, release, main = snippets(GUIDE, "python")
        self.assertIn(debug, compile_source(add))
        self.assertIn(release, compile_source(add, release=True))
        self.assertIn(main, compile_source(cell))
