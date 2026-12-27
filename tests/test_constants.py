"""Typed const evaluation and source-location tests."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from rustinpeace.compiler import check_file, check_source, compile_source
from rustinpeace.const_eval import ConstEvaluator
from rustinpeace.diagnostics import CompileError


class ConstantTests(unittest.TestCase):
    def test_values_are_available_to_library_clients(self):
        checked = check_source("""
            const A: usize = B * 2;
            const B: usize = 3;
            const MASK: u8 = !1;
            const XS: [u8; A] = [MASK; A];
            const TEXT: &str = "🦀é";
            const SIZE: usize = TEXT.len();
        """, require_main=False)
        self.assertEqual(checked.hir.consts["XS"], ("[u8;6]", [254] * 6))
        self.assertEqual(checked.hir.consts["SIZE"], ("usize", 6))

    def test_repeat_count_is_not_recomputed_at_runtime(self):
        py = compile_source("""
           const fn twice(n: usize) -> usize { n * 2 }
           fn main() { let a = [3; twice(4)]; println!("{a:?}"); }
        """)
        body = py.split("def main():")[-1]
        self.assertIn("range(8)", body)
        self.assertNotIn("twice(4)", body)

    def test_array_lengths_do_not_alias_across_modules(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, size in [("a", 2), ("b", 4)]:
                text = ("const N: usize = " + str(size) + ";\n"
                        "pub fn data() -> [i32; N+1] { [0; N+1] }")
                (root / (name + ".rs")).write_text(text, encoding="utf-8")
            entry = root / "main.rs"
            entry.write_text("mod a; mod b; fn main() { let x: [i32;3] = a::data();"
                             "let y: [i32;5] = b::data(); }", encoding="utf-8")
            info = check_file(entry)
            self.assertEqual(sorted(f.ret for f in info.hir.fns.values() if f.ret != "()"),
                             ["[i32;3]", "[i32;5]"])

    def test_arithmetic_error_uses_original_file_and_line(self):
        src = "\nfn data() -> [u8; 1 / 0] { [0; 0] }"
        with self.assertRaises(CompileError) as cm:
            check_source(src, "limit.rs", require_main=False)
        self.assertEqual(cm.exception.code, "E0080")
        self.assertEqual((cm.exception.span.file, cm.exception.span.line), ("limit.rs", 2))
        self.assertEqual(cm.exception.sources["limit.rs"], src)

    def test_bad_const_programs_are_compiler_diagnostics(self):
        for code, expected in [
            ("const X: usize = 2usize.pow(4_000_000_000);", "E0080"),
            ("const X: u8 = 2u8.wrapping_add();", "E0061"),
            ("const X: i32 = 1i32 / 0;", "E0080"),
            ("const X: i32 = 1i32[0];", "E0608"),
            ("const X: u8 = 4u8 << -2;", "E0080"),
            ("const X: usize = -2;", "E0600"),
            ("const X: i32 = { return 3; };", "E0572"),
            ("const X: u8 = true as char as u8;", "E0604"),
        ]:
            with self.subTest(code=code), self.assertRaises(CompileError) as cm:
                check_source(code, require_main=False, release=True)
            self.assertIn(expected, [e.code for e in getattr(cm.exception, "errors", [cm.exception])])

    def test_evaluation_budget_includes_nested_functions(self):
        with patch.object(ConstEvaluator, "MAX_STEPS", 100), self.assertRaises(CompileError) as cm:
            check_source("const fn f() -> i32 { loop {} } const X: i32 = f();", require_main=False)
        self.assertEqual(cm.exception.code, "E0080")
        self.assertIn("step limit", cm.exception.title)
