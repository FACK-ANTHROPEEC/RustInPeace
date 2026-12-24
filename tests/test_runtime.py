"""Direct unit tests for the importable `rustinpeace.runtime` module."""

from __future__ import annotations

import math
import unittest
from pathlib import Path

from rustinpeace import runtime as rt
from rustinpeace.runtime_source import RUNTIME


class TestRuntimeModule(unittest.TestCase):
    def test_runtime_source_matches_module_file(self):
        runtime_path = Path(rt.__file__)
        self.assertEqual(runtime_path.name, "runtime.py")
        self.assertEqual(RUNTIME, runtime_path.read_text(encoding="utf-8"))
        self.assertIn("def _rp_fdiv(", RUNTIME)
        self.assertIn("def _rp_map_get(", RUNTIME)

    def test_float_div_and_mod_ieee754(self):
        self.assertEqual(rt._rp_fdiv(1.0, 0.0), float("inf"))
        self.assertEqual(rt._rp_fdiv(-1.0, 0.0), float("-inf"))
        self.assertEqual(rt._rp_fdiv(1.0, -0.0), float("-inf"))
        self.assertEqual(rt._rp_fdiv(-1.0, -0.0), float("inf"))
        self.assertTrue(math.isnan(rt._rp_fdiv(0.0, 0.0)))
        self.assertTrue(math.isnan(rt._rp_fdiv(-0.0, 0.0)))
        self.assertEqual(rt._rp_fdiv(9.0, 2.0), 4.5)
        self.assertTrue(math.isnan(rt._rp_fmod(5.0, 0.0)))
        self.assertAlmostEqual(rt._rp_fmod(-5.5, 2.0), -1.5)

    def test_wrapping_and_saturating_int_ops(self):
        self.assertEqual(rt._rp_wrap_int(256, 8, False), 0)
        self.assertEqual(rt._rp_wrap_int(-1, 8, False), 255)
        self.assertEqual(rt._rp_wrap_int(128, 8, True), -128)
        self.assertEqual(rt._rp_wrap_int((1 << 63), 64, True), -(1 << 63))
        self.assertEqual(rt._rp_sat_int(300, 8, False), 255)
        self.assertEqual(rt._rp_sat_int(-5, 8, False), 0)
        self.assertEqual(rt._rp_sat_int(1 << 63, 64, True), (1 << 63) - 1)
        self.assertEqual(rt._rp_sat_int(-(1 << 63) - 10, 64, True), -(1 << 63))

    def test_utf8_str_and_char_helpers(self):
        s = "你好world"
        self.assertEqual(len(s.encode("utf-8")), 11)
        self.assertEqual(list(rt._rp_chars(s)), list(s))
        self.assertEqual(rt._rp_debug(rt._RpChar("'")), "'\\''")
        self.assertEqual(rt._rp_debug("a\nb\tc"), '"a\\nb\\tc"')
        self.assertEqual(rt._rp_parse_int("255", 8, False).value, 255)
        self.assertIsInstance(rt._rp_parse_int("256", 8, False), rt._RpErr)

    def test_map_get_and_entry_api(self):
        m = {"a": 1}
        self.assertEqual(rt._rp_map_get(m, "a").value, 1)
        self.assertIsNone(rt._rp_map_get(m, "missing"))
        rt._rp_entry(m, "b").and_modify(lambda r: r.__setitem__(0, r[0] + 10)).or_insert(2)
        self.assertEqual(m["b"], 2)
        rt._rp_entry(m, "b").and_modify(lambda r: r.__setitem__(0, r[0] + 10)).or_insert(99)
        self.assertEqual(m["b"], 12)
        self.assertEqual(list(rt._rp_map_iter(m, sorted_keys=True)), [("a", 1), ("b", 12)])

    def test_once_and_option_result_helpers(self):
        once = rt._rp_iter_once(7)
        self.assertEqual(once.next().value, 7)
        self.assertIsNone(once.next())
        self.assertEqual(rt._rp_option_ok_or(rt._RpSome(3), "e").value, 3)
        self.assertIsInstance(rt._rp_option_ok_or(None, "e"), rt._RpErr)
        self.assertEqual(rt._rp_result_unwrap_or_else(rt._RpErr("bad"), lambda e: f"fix:{e}"), "fix:bad")


if __name__ == "__main__":
    unittest.main()
