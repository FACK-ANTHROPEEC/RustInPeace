"""Differential parity suite: every tests/parity/*.rs case is compiled and run by
rustinpeace and compared against the recorded rustc 1.98.1 golden output.

Golden data lives in tests/parity/golden.json and is regenerated with
`python tools/parity.py --record` (needs rustc). CI with rustc additionally runs
`python tools/parity.py`, which re-checks every case live against rustc.
"""
import sys
import unittest
from unittest.mock import patch
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools import parity  # noqa: E402


class ParityTest(unittest.TestCase):
    def test_all_parity_cases(self):
        golden = parity.load_golden()
        workdir = ROOT / "target" / "parity"
        workdir.mkdir(parents=True, exist_ok=True)
        failures = []
        seen = 0
        for case in parity.cases():
            seen += 1
            meta = parity.parse_meta(case)
            want = golden.get(case.name)
            if want is None:
                failures.append(f"{case.name}: missing golden entry")
                continue
            self.assertIn("source_sha256", want, f"{case.name}: missing program fingerprint")
            got = parity.run_rustinpeace(case, meta, workdir)
            problems = parity.compare(meta, got, want)
            if problems:
                failures.append(f"{case.name}:\n  " + "\n  ".join(problems))
        self.assertGreater(seen, 0, "no parity cases found")
        self.assertEqual(set(golden), {p.name for p in parity.cases()})
        self.assertEqual(failures, [], "\n\n".join(failures))


class HarnessContracts(unittest.TestCase):
    def meta(self, text):
        with tempfile.TemporaryDirectory() as td:
            case = Path(td) / "example.rs"
            case.write_text(text + "\nfn main() {}", encoding="utf-8")
            return parity.parse_meta(case)

    def test_both_compilers_must_report_the_declared_diagnostic(self):
        meta = self.meta("//@ error: E0382")
        right = {"mode": "compile-fail", "codes": ["E0382"]}
        wrong = {"mode": "compile-fail", "codes": ["E0308"]}
        self.assertTrue(parity.compare(meta, right, wrong))
        self.assertTrue(parity.compare(meta, wrong, right))
        self.assertFalse(parity.compare(meta, right, right))
        self.assertTrue(parity.compare(self.meta("//@ error: *"), {"mode": "timeout"}, right))

    def test_nonzero_exit_does_not_mean_panic(self):
        want = {"mode": "run", "exit": 101, "stderr": "missing key", "stdout": "begin\n"}
        meta = self.meta("//@ panic: missing key")
        self.assertTrue(parity.compare(meta, dict(want, exit=1), want))
        self.assertTrue(parity.compare(meta, want, dict(want, stdout="")))
        self.assertTrue(parity.compare(meta, dict(want, stderr="wrong"), want))

    def test_exit_and_diagnostic_stream(self):
        meta = self.meta("//@ exit: 1")
        run = {"mode": "run", "exit": 1, "stderr": "failure", "stdout": ""}
        self.assertFalse(parity.compare(meta, run, run))
        self.assertTrue(parity.compare(meta, run, dict(run, stderr="")))
        self.assertTrue(parity.compare(meta, run, dict(run, exit=0)))

    def test_source_fingerprint_changes_with_program_but_not_line_endings(self):
        with tempfile.TemporaryDirectory() as td:
            case = Path(td) / "example.rs"
            case.write_bytes(b"fn main() {}\r\n")
            first = parity.parse_meta(case)
            case.write_bytes(b"fn main() {}\n")
            self.assertEqual(parity.parse_meta(case), first)
            case.write_bytes(b"fn main() { let x=1; }\n")
            changed = parity.parse_meta(case)
            same = {"mode": "run", "exit": 0, "stderr": "", "stdout": ""}
            snapshot = dict(same, source_sha256=first["source_sha256"])
            self.assertFalse(parity.compare(first, same, snapshot))
            self.assertIn("source changed", parity.compare(changed, same, snapshot)[0])

    def test_parallel_reference_results_keep_source_order(self):
        with tempfile.TemporaryDirectory() as td:
            paths = [Path(td) / f"case{i}.rs" for i in range(5)]
            for path in paths:
                path.write_text("fn main() {}", encoding="utf-8")
            with patch.object(parity, "run_rustc", side_effect=lambda p, m, w: p.name):
                results = list(parity.references(paths, Path(td), jobs=3))
            self.assertEqual([result for _, _, result in results], [p.name for p in paths])

    def test_snapshot_is_replaced_only_after_a_complete_write(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "snapshot.json"
            with patch.object(parity, "GOLDEN_PATH", path):
                parity.save_golden({"existing": 1})
                with patch.object(Path, "replace", side_effect=OSError("disk error")):
                    with self.assertRaises(OSError):
                        parity.save_golden({"partial": 1})
                self.assertEqual(parity.load_golden(), {"existing": 1})
                self.assertEqual(list(path.parent.iterdir()), [path])

    def test_invalid_directives_and_unicode_input(self):
        for header in ("//@ unknown: 0", "//@ edition: 2031", "//@ exit: -1",
                       "//@ error:", "//@ panic:", "//@ error: E12", "//@ release: false",
                       "//@ error: * E0004", "//@ exit: 1\n//@ exit: 2", "//@ :::",
                       "//@ panic: fail\n//@ exit: 101", "//@ exit: 0\n//@ error: E0004"):
            with self.subTest(header=header), self.assertRaises(ValueError):
                self.meta(header)
        self.assertEqual(self.meta(r"//@ stdin: 🦀中文\n")["stdin"], "🦀中文\n")


if __name__ == "__main__":
    unittest.main()
