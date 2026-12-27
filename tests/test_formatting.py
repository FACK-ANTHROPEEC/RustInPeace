"""Argument resolution is shared by print, format, write and assert."""
import unittest

from rustinpeace.compiler import compile_source
from rustinpeace.diagnostics import CompileError
from rustinpeace.formatting import plan_format


class FormatTests(unittest.TestCase):
    def test_counters_and_value_use_independent_positions(self):
        plan = plan_format("{1} {:.*} {2:>n$} {1:0$}", 3)
        self.assertEqual(plan.captures, ("n",))
        self.assertEqual(plan.counts, {0, 3})
        self.assertEqual([p[0] for p in plan.parts if isinstance(p, tuple)], [1, 1, 2, 1])

    def test_named_argument_hides_capture(self):
        plan = plan_format("{val} {val} {actual}", 1, [("val", 0)])
        self.assertEqual(plan.captures, ("actual",))

    def test_bad_format_is_a_compiler_error(self):
        for args in ['"}"', '"{"', '"{:bad}", 3', '"{:70000}", 2', '"{0}", 1, 2',
                     '"{a}", a=1, a=2', '"{a} {}", a=1, 2']:
            with self.subTest(args=args), self.assertRaises(CompileError):
                compile_source("fn main() { println!(" + args + "); }")

    def test_assert_checks_even_a_lazy_message(self):
        with self.assertRaises(CompileError) as cm:
            compile_source('fn main() { assert!(true, "{:>width$}", 1, width=true); }')
        self.assertEqual(cm.exception.code, "E0308")
