"""Human and machine diagnostics must agree on suggested spellings and spans."""
import json
from pathlib import Path
import tempfile
import unittest

from cli_support import run_cli
from rustinpeace import CompileError, check_source
from rustinpeace.diagnostics import diagnostics_to_list, name_hint


class DiagnosticHints(unittest.TestCase):
    def error(self, source):
        with self.assertRaises(CompileError) as caught:
            check_source(source)
        return diagnostics_to_list(caught.exception)[0]

    def test_scoped_names(self):
        for program, code, candidate in [
            ("fn main(){ let price=2; let y=pirce; }", "E0425", "price"),
            ("fn calculate() {} fn main(){calcluate();}", "E0425", "calculate"),
            ("use std::collections::HashMpa; fn main(){}", "E0432", "HashMap"),
            ("struct Row{size:i32} fn main(){let r=Row{size:2}; let n=r.szie;}", "E0609", "size"),
            ("struct Row{size:i32} fn main(){let r=Row{szie:2};}", "E0560", "size"),
            ("struct S; impl S {fn measure(&self){}} fn main(){S.mesure();}", "E0599", "measure"),
        ]:
            with self.subTest(program=program):
                error = self.error(program)
                self.assertEqual(error["code"], code)
                self.assertIn(candidate, error["helps"][0])
                self.assertIn(error["helps"][0], error["rendered"])

    def test_ambiguous_and_hidden_candidates(self):
        self.assertIsNone(name_hint("rate", ["date", "rake"]))
        self.assertIsNone(name_hint("aa", ["ab"]))
        self.assertIsNone(name_hint("value", ["volume"]))
        self.assertIsNone(name_hint("_rp_y", ["_rp_x"]))
        self.assertFalse(self.error("fn main(){ {let price=2;} let n=pirce; }")["helps"])

    def test_subset_boundaries(self):
        for program, expected in [
            ("async fn main(){}", "async functions"),
            ("fn f<const N: usize>() {} fn main(){}", "const generics"),
            ("fn f()->impl Clone {0} fn main(){}", "impl Trait"),
        ]:
            error = self.error(program)
            self.assertIn(expected, error["message"])
            self.assertIn("RustInPeace", error["message"])
            self.assertEqual(error["span"]["line"], 1)

    def test_short_format_in_module(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td)
            (path / "main.rs").write_text("mod data; fn main(){data::show();}", encoding="utf-8")
            (path / "data.rs").write_text("pub fn show(){\nlet price=2; let n=pirce;\n}", encoding="utf-8")
            short = run_cli("check", "main.rs", "--error-format=short", cwd=td)
            full = run_cli("check", "main.rs", "--error-format=json", cwd=td)
            self.assertEqual((short.returncode, full.returncode), (1, 1))
            error, = json.loads(full.stderr)
            self.assertEqual(len(short.stderr.splitlines()), 1)
            self.assertIn(f"data.rs:2:{error['span']['col']}: error[E0425]", short.stderr)
            self.assertIn(error["helps"][0], short.stderr)

    def test_short_warnings(self):
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "main.rs").write_text("fn main(){let n=42;}", encoding="utf-8")
            result = run_cli("check", "--error-format", "short", "main.rs", cwd=td)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("warning", result.stderr)
            self.assertEqual(len(result.stderr.splitlines()), 1)
