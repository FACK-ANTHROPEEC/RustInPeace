"""End-to-end tests for `macro_rules!` wired into `cli.py`."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from rustinpeace.macro_expand import preprocess_macros


def run_cli(*args):
    return subprocess.run(
        [sys.executable, "-m", "rustinpeace", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


class MacroPipelineTest(unittest.TestCase):
    def test_fast_path_skips_when_no_macro_rules(self):
        src = "fn main() { let x = 1; }\n"
        self.assertIs(preprocess_macros(src), src)

    def test_multi_arm_macro_runs_end_to_end(self):
        src = """
        macro_rules! add_all {
            () => { 0 };
            ($x:expr) => { $x };
            ($x:expr, $($rest:expr),+) => { $x + add_all!($($rest),+) };
        }
        fn main() {
            println!("zero={}", add_all!());
            println!("one={}", add_all!(7));
            println!("many={}", add_all!(1, 2, 3, 4));
        }
        """
        with tempfile.NamedTemporaryFile("w", suffix=".rs", delete=False, encoding="utf-8") as f:
            f.write(src)
            path = f.name
        try:
            r = run_cli("run", path)
            self.assertEqual(r.returncode, 0, msg=r.stderr)
            self.assertIn("zero=0", r.stdout)
            self.assertIn("one=7", r.stdout)
            self.assertIn("many=10", r.stdout)
        finally:
            Path(path).unlink(missing_ok=True)

    def test_recursion_limit_json_diagnostic(self):
        src = """
        macro_rules! spin { ($x:tt) => { spin!($x) }; }
        fn main() { spin!(1); }
        """
        with tempfile.NamedTemporaryFile("w", suffix=".rs", delete=False, encoding="utf-8") as f:
            f.write(src)
            path = f.name
        try:
            r = run_cli("check", "--error-format", "json", path)
            self.assertEqual(r.returncode, 1)
            data = json.loads(r.stderr)
            self.assertEqual(len(data), 1)
            self.assertIn("recursion limit", data[0]["message"])
        finally:
            Path(path).unlink(missing_ok=True)

    def test_palindrome_candidate_runs_end_to_end(self):
        cand = ROOT / "target" / "candidates" / "palindrome-detection-1.rs"
        if not cand.is_file():
            self.skipTest("palindrome-detection-1.rs candidate not present")
        r = run_cli("run", str(cand))
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        self.assertIn("'': true", r.stdout)
        self.assertIn("'a': true", r.stdout)
        self.assertIn("'ada': true", r.stdout)
        self.assertIn("'adad': false", r.stdout)
        self.assertIn("'The quick brown fox': false", r.stdout)


if __name__ == "__main__":
    unittest.main()
