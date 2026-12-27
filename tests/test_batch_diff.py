"""Reproducibility and score accounting for the batched differential runner."""
from pathlib import Path
import random
import tempfile
import unittest
from unittest import mock

from tools import batch_diff as batch


class BatchDiffTests(unittest.TestCase):
    def test_grouping_preserves_exact_seed_range_and_independent_reproducers(self):
        state = random.getstate()
        plan = list(batch.groups(101, 173, 5))
        self.assertEqual(sorted(seed for _, seeds in plan for seed in seeds), list(range(101, 274)))
        self.assertEqual(len(list(batch.groups(810000, 10000, 50))), 200)
        for family, seeds in plan:
            self.assertLessEqual(len(seeds), 5)
            combined = batch.program(seeds)
            for seed in seeds:
                self.assertEqual(batch.FAMILIES[seed % len(batch.FAMILIES)], family)
                single = batch.program([seed])
                self.assertIn(single.partition("\n")[2].partition("fn main()")[0], combined)
                self.assertIn(single.splitlines()[-2], combined)
        self.assertEqual(random.getstate(), state)

    def test_rejects_out_of_order_missing_or_unexpected_output(self):
        def parse(lines, err=""):
            return batch.parse(dict(stdout=lines, stderr=err), [3, 13])
        good = "3 0\n13 -7\n"
        self.assertEqual(parse(good), {3: "0", 13: "-7"})
        for text in ["13 -7\n3 0\n", "3 0\n", good + "\n", "3 0\n3 1\n", good.rstrip()]:
            self.assertIsNone(parse(text))
        self.assertIsNone(parse(good, "warning"))

    def test_observations_distinguish_a_blocked_group_from_a_wrong_value(self):
        native = dict(status="valid", result=dict(exit=0, stdout="4 123\n14 456\n", stderr=""))
        builds = [[dict(status="compile_error")], [dict(script="")]]
        candidate = dict(exit=0, stdout="4 123\n14 0\n", stderr="")
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(batch.blind, "reference", return_value=native), \
                mock.patch.object(batch.blind, "compile_batch", side_effect=builds), \
                mock.patch.object(batch.blind, "execute", return_value=candidate):
            source = Path(tmp) / "sample.rs"
            source.write_bytes(batch.program([4, 14]).encode())
            group = dict(file=source.name, family="iterator", seeds=[4, 14],
                         sha256=batch.blind.digest(source.read_bytes()))
            rows = batch.check(Path(tmp), "rustc", [group])
        report = batch.summarize(rows)
        self.assertEqual(report["program_count"], 1)
        self.assertEqual(report["native_inputs"], 2)
        self.assertEqual(report["programs"]["candidate"], {"output_mismatch": 1})
        self.assertEqual(report["observations"]["baseline"], {"blocked_by_compile_error": 2})
        self.assertEqual(report["observations"]["candidate"], {"pass": 1, "output_mismatch": 1})
        self.assertEqual(report["gained_seeds"], [4])
        self.assertEqual(rows[0]["inputs"][1]["candidate_value"], "0")
