"""Differential parity suite: every tests/parity/*.rs case is compiled and run by
rustinpeace and compared against the recorded rustc 1.98.1 golden output.

Golden data lives in tests/parity/golden.json and is regenerated with
`python tools/parity.py --record` (needs rustc). CI with rustc additionally runs
`python tools/parity.py`, which re-checks every case live against rustc.
"""
import sys
import unittest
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
            got = parity.run_rustinpeace(case, meta, workdir)
            problems = parity.compare(meta, got, want)
            if problems:
                failures.append(f"{case.name}:\n  " + "\n  ".join(problems))
        self.assertGreater(seen, 0, "no parity cases found")
        self.assertEqual(failures, [], "\n\n".join(failures))


if __name__ == "__main__":
    unittest.main()
