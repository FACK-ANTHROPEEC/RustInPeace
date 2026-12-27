"""Focused unit & CLI subprocess tests for diagnostics.py and cli.py."""
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from rustinpeace.ast_nodes import Span
from rustinpeace.diagnostics import (
    EXPLAIN,
    EXPLANATIONS,
    CompileError,
    CompileErrors,
    Label,
    Warning,
    diagnostics_to_list,
    explain,
    render,
    render_all,
)


from tests.cli_support import run_cli


class DiagnosticsRenderTest(unittest.TestCase):
    def test_single_line_alignment_note_and_help(self):
        src = 'fn main() {\n    let x: i64 = "hi";\n}\n'
        err = CompileError(
            "mismatched types",
            span=Span(2, 18, 2, 22),
            code="E0308",
            labels=[Label(Span(2, 18, 2, 22), "expected `i64`, found `&str`", True)],
            note="expected type `i64`\n   found type `&str`",
            help="change the literal to an integer",
        )
        out = render(err, src, "main.rs")
        self.assertIn("error[E0308]: mismatched types", out)
        self.assertIn(" --> main.rs:2:18", out)
        self.assertIn("2 |     let x: i64 = \"hi\";", out)
        self.assertIn("  |                  ^^^^ expected `i64`, found `&str`", out)
        self.assertIn("  = note: expected type `i64`", out)
        self.assertIn("             found type `&str`", out)
        self.assertIn("  = help: change the literal to an integer", out)

    def test_secondary_label_and_gap(self):
        src = "let a = 1;\nlet b = 2;\nlet c = 3;\nlet d = a;\n"
        err = CompileError(
            "borrow conflict",
            span=Span(4, 9, 4, 10),
            code="E0502",
            labels=[
                Label(Span(1, 5, 1, 6), "first borrow here", False),
                Label(Span(4, 9, 4, 10), "second borrow here", True),
            ],
        )
        out = render(err, src, "test.rs")
        self.assertIn("--> test.rs:4:9", out)
        self.assertIn("1 | let a = 1;", out)
        self.assertIn("  |     - first borrow here", out)
        self.assertIn(".", out)
        self.assertIn("4 | let d = a;", out)
        self.assertIn("  |         ^ second borrow here", out)

    def test_multifile_primary_label_is_the_jump_target(self):
        err = CompileError("bad use", labels=[
            Label(Span(1, 4, 1, 8, file="library.rs"), "defined here", False),
            Label(Span(2, 5, 2, 9, file="app.rs"), "used here", True),
        ])
        err.sources = {"library.rs": "fn demo() {}", "app.rs": "fn start() {\n    demo();\n}"}
        record = diagnostics_to_list(err)[0]
        self.assertEqual(record["span"], record["labels"][1]["span"])
        self.assertIn("--> app.rs:2:5", record["rendered"])
        self.assertIn("::: library.rs:1:4", record["rendered"])
        self.assertIn("demo();", record["rendered"])

    def test_multiline_span_small_gap(self):
        src = "fn f() {\n    let x = {\n        1\n    };\n}\n"
        err = CompileError(
            "mismatched types",
            span=Span(2, 13, 4, 6),
            code="E0308",
            labels=[Label(Span(2, 13, 4, 6), "expected `bool`, found `i64`", True)],
        )
        out = render(err, src, "multi.rs")
        self.assertIn("2 |     let x = {", out)
        self.assertIn("3 | ^         1", out)
        self.assertIn("4 |     };", out)
        self.assertIn("expected `bool`, found `i64`", out)

    def test_multiline_span_large_gap_uses_ellipsis(self):
        lines = ["start = {"] + [f"    line_{i};" for i in range(6)] + ["};"]
        src = "\n".join(lines) + "\n"
        err = CompileError(
            "bad block",
            span=Span(1, 9, 8, 2),
            code="E0308",
            labels=[Label(Span(1, 9, 8, 2), "ends here", True)],
        )
        out = render(err, src, "big.rs")
        self.assertIn("1 | start = {", out)
        self.assertIn(".", out)
        self.assertIn("8 | };", out)
        self.assertIn("ends here", out)

    def test_tabs_and_unicode_column_alignment(self):
        src = "\tlet s = \"你好\"; let x = 1;\n"
        # '1' is at 1-based char index 24 (tab=1, 'let s = "'=9, '你好'=2, '"; let x = '=11, '1'=1)
        idx_1 = src.index("1") + 1
        err = CompileError(
            "mismatched types",
            span=Span(1, idx_1, 1, idx_1 + 1),
            code="E0308",
            labels=[Label(Span(1, idx_1, 1, idx_1 + 1), "here", True)],
        )
        out = render(err, src, "uni.rs")
        src_line = next(l for l in out.splitlines() if "let s =" in l)
        caret_line = next(l for l in out.splitlines() if "^ here" in l)
        self.assertNotIn("\t", src_line)
        # Display position of '1' after '| ' in src_line should match '^' in caret_line
        def disp_pos(line, needle):
            idx = line.index(needle)
            import unicodedata
            return sum(
                2 if unicodedata.east_asian_width(c) in ("W", "F") else 1
                for c in line[:idx]
            )
        src_body = src_line.split("| ", 1)[1]
        caret_body = caret_line.split("| ", 1)[1]
        self.assertEqual(disp_pos(src_body, "1"), disp_pos(caret_body, "^"))

    def test_multifile_secondary_label(self):
        src_a = "fn main() { foo(); }\n"
        src_b = "fn foo() {}\n"
        sources = {"a.rs": src_a, "b.rs": src_b}
        err = CompileError(
            "wrong call",
            span=Span(1, 13, 1, 16, file="a.rs"),
            code="E0061",
            labels=[
                Label(Span(1, 13, 1, 16, file="a.rs"), "called here", True),
                Label(Span(1, 4, 1, 7, file="b.rs"), "defined here", False),
            ],
        )
        out = render(err, src_a, "a.rs", sources=sources)
        self.assertIn("--> a.rs:1:13", out)
        self.assertIn("::: b.rs:1:4", out)
        self.assertIn("defined here", out)

    def test_warning_and_render_all(self):
        w = Warning("unused_variables", span=Span(1, 5, 1, 6), note="prefix with `_`")
        out_w = render(w, "let x = 1;\n", "w.rs")
        self.assertTrue(out_w.startswith("warning: unused_variables"))

        e1 = CompileError("first", span=Span(1, 1, 1, 2), code="E0308")
        e2 = CompileError("second", span=Span(2, 1, 2, 2), code="E0425")
        out_all = render_all(CompileErrors([e1, e2]), "a\nb\n", "e.rs")
        self.assertIn("error[E0308]: first", out_all)
        self.assertIn("error[E0425]: second", out_all)
        self.assertIn("aborting due to 2 previous errors", out_all)


class DiagnosticsSchemaAndExplainTest(unittest.TestCase):
    def test_structured_cli_argument_errors(self):
        for args in [
            ("--bad", "--error-format=json"),
            ("--error-format", "json", "--features"),
            ("--bin", "--error-format=json"),
            ("a.rs", "b.rs", "--error-format=json"),
            ("--error-format=json", "--emit=not-a-format"),
        ]:
            with self.subTest(args=args):
                cp = run_cli("check", *args)
                self.assertEqual(cp.returncode, 2)
                self.assertEqual(cp.stdout, "")
                self.assertEqual(json.loads(cp.stderr)[0]["level"], "error")
        cp = run_cli("check", "--bad", "--", "--error-format=json")
        self.assertTrue(cp.stderr.startswith("error:"))


    def test_to_dict_schema(self):
        src = 'let x: i64 = "hi";\n'
        err = CompileError(
            "mismatched types",
            span=Span(1, 14, 1, 18),
            code="E0308",
            labels=[Label(Span(1, 14, 1, 18), "bad", True)],
            note="a note",
            help="a help",
        )
        d = err.to_dict(src, "schema.rs")
        self.assertEqual(
            set(d.keys()),
            {"code", "level", "message", "span", "labels", "notes", "helps", "rendered"},
        )
        self.assertEqual(d["code"], "E0308")
        self.assertEqual(d["level"], "error")
        self.assertEqual(d["message"], "mismatched types")
        self.assertEqual(d["span"]["line"], 1)
        self.assertEqual(d["span"]["col"], 14)
        self.assertEqual(d["notes"], ["a note"])
        self.assertEqual(d["helps"], ["a help"])
        self.assertIn("error[E0308]", d["rendered"])
        # Valid JSON round-trip
        json.loads(json.dumps(d))

    def test_warning_to_dict_and_diagnostics_to_list(self):
        w = Warning("dead_code", span=Span(1, 1, 1, 2))
        self.assertEqual(w.to_dict("x\n", "w.rs")["level"], "warning")

        ce = CompileErrors([
            CompileError("a", span=Span(1, 1, 1, 2), code="E0308"),
            CompileError("b", span=Span(1, 3, 1, 4), code="E0425"),
        ])
        lst = diagnostics_to_list(ce, "a b\n", "m.rs")
        self.assertEqual(len(lst), 2)
        self.assertEqual([x["code"] for x in lst], ["E0308", "E0425"])
        self.assertEqual(len(ce.to_dict("a b\n", "m.rs")["children"]), 2)

    def test_explanations_cover_all_emitted_codes(self):
        self.assertIs(EXPLAIN, EXPLANATIONS)
        found = set()
        for py in (ROOT / "rustinpeace").glob("*.py"):
            if py.name in ("diagnostics.py", "cli.py"):
                continue
            text = py.read_text(encoding="utf-8")
            found.update(re.findall(r"E0\d{3}", text))
        missing = sorted(found - set(EXPLANATIONS.keys()))
        self.assertEqual(missing, [], f"Missing explanations for: {missing}")

    def test_explain_helper(self):
        self.assertIn("mismatched types", explain("e0308"))
        self.assertIn("no explanation", explain("E9999"))


class CliDiagnosticsTest(unittest.TestCase):
    def test_version_flag(self):
        r = run_cli("--version")
        self.assertEqual(r.returncode, 0)
        self.assertIn("rustinpeace", r.stdout)

    def test_explain_flag_known_and_unknown(self):
        r_ok = run_cli("--explain", "E0308")
        self.assertEqual(r_ok.returncode, 0, msg=r_ok.stderr)
        self.assertIn("mismatched types", r_ok.stdout)

        r_eq = run_cli("--explain=e0382")
        self.assertEqual(r_eq.returncode, 0, msg=r_eq.stderr)
        self.assertIn("moved", r_eq.stdout)

        r_bad = run_cli("--explain", "E9999")
        self.assertEqual(r_bad.returncode, 1)
        self.assertIn("no explanation", r_bad.stderr)

        r_missing = run_cli("--explain")
        self.assertEqual(r_missing.returncode, 2)

        r_sub_bad = run_cli("explain", "E9999")
        self.assertEqual(r_sub_bad.returncode, 1)
        self.assertIn("no explanation", r_sub_bad.stderr)

    def test_error_format_json_check_errors(self):
        r = run_cli("check", "--error-format", "json", "examples/multi_error.rs")
        self.assertEqual(r.returncode, 1)
        data = json.loads(r.stderr)
        self.assertIsInstance(data, list)
        self.assertEqual(len(data), 3)
        for item in data:
            self.assertEqual(item["code"], "E0308")
            self.assertEqual(item["level"], "error")
            self.assertIn("message", item)
            self.assertIn("span", item)
            self.assertIn("notes", item)
            self.assertIn("helps", item)
            self.assertIn("rendered", item)

    def test_error_format_json_equals_and_build_run(self):
        with tempfile.NamedTemporaryFile("w", suffix=".rs", delete=False, encoding="utf-8") as f:
            f.write('fn main() { let x: i64 = "oops"; }\n')
            bad_path = f.name
        try:
            for cmd in ("build", "run"):
                r = run_cli(cmd, "--error-format=json", bad_path)
                self.assertEqual(r.returncode, 1)
                data = json.loads(r.stderr)
                self.assertEqual(len(data), 1)
                self.assertEqual(data[0]["code"], "E0308")
        finally:
            Path(bad_path).unlink(missing_ok=True)

    def test_error_format_json_missing_file_and_invalid_value(self):
        r = run_cli("check", "--error-format", "json", "does_not_exist_12345.rs")
        self.assertEqual(r.returncode, 1)
        data = json.loads(r.stderr)
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["level"], "error")
        self.assertIn("couldn't read", data[0]["message"])

        r_inv = run_cli("check", "--error-format", "yaml", "examples/fib.rs")
        self.assertEqual(r_inv.returncode, 2)
        self.assertIn("unknown `--error-format`", r_inv.stderr)

    def test_error_format_json_clean_check(self):
        r = run_cli("check", "--error-format", "json", "examples/fib.rs")
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        if r.stderr.strip():
            data = json.loads(r.stderr)
            self.assertIsInstance(data, list)

    def test_backward_compatibility(self):
        r_check = run_cli("check", "examples/fib.rs")
        self.assertEqual(r_check.returncode, 0, msg=r_check.stderr)
        self.assertIn("Checking fib", r_check.stderr)

        r_multi = run_cli("check", "examples/multi_error.rs")
        self.assertEqual(r_multi.returncode, 1)
        self.assertEqual(r_multi.stderr.count("error[E0308]"), 3)
        self.assertIn("aborting due to 3 previous errors", r_multi.stderr)

        r_emit = run_cli("--emit", "tokens", "examples/fib.rs")
        self.assertEqual(r_emit.returncode, 0, msg=r_emit.stderr)

        r_explain = run_cli("explain", "E0382")
        self.assertEqual(r_explain.returncode, 0)
        self.assertIn("moved", r_explain.stdout)

    def test_e0601_missing_main_and_explain(self):
        r_exp = run_cli("--explain", "E0601")
        self.assertEqual(r_exp.returncode, 0, msg=r_exp.stderr)
        self.assertIn("main", r_exp.stdout)

        with tempfile.NamedTemporaryFile("w", suffix=".rs", delete=False, encoding="utf-8") as f:
            f.write("fn gcd(a: i64, b: i64) -> i64 { a + b }\n")
            path = f.name
        try:
            r = run_cli("check", path)
            self.assertEqual(r.returncode, 1)
            self.assertIn("E0601", r.stderr)
            self.assertIn("main", r.stderr)

            r_json = run_cli("check", "--error-format", "json", path)
            self.assertEqual(r_json.returncode, 1)
            data = json.loads(r_json.stderr)
            self.assertTrue(any(d["code"] == "E0601" for d in data))
        finally:
            Path(path).unlink(missing_ok=True)

        # Library mode (`require_main=False`) allows snippets without `fn main()`.
        from rustinpeace.checker import Checker
        from rustinpeace.lexer import lex
        from rustinpeace.parser import Parser
        prog = Parser(lex("fn helper() -> i64 { 1 }\n")).parse_program()
        c_lib = Checker(prog, require_main=False).check()
        self.assertEqual([e for e in c_lib.errors if e.code == "E0601"], [])

    def test_modules_mini_std_and_enum_glob_flatten(self):
        from rustinpeace.lexer import lex
        from rustinpeace.modules import BUILTIN_TYPES, MINI_STD, flatten_program
        from rustinpeace.parser import Parser

        for entry in (
            ("std", "vec", "IntoIter"),
            ("std", "mem", "swap"),
            ("std", "iter", "once"),
            ("std", "iter", "Once"),
            ("std", "iter", "IntoIterator"),
        ):
            self.assertIn(entry, MINI_STD)
        for ty in ("IntoIter", "Once", "IntoIterator", "BTreeMap", "HashSet", "Error"):
            self.assertIn(ty, BUILTIN_TYPES)

        src = """
        use std::{vec, mem, iter};
        enum MyEnum { A, B }
        use MyEnum::*;
        mod inner {
            enum Local { X, Y }
            use Local::*;
        }
        fn main() {}
        """
        prog = Parser(lex(src)).parse_program()
        flat = flatten_program(prog)
        uses = [tuple(u.path) for u in flat.items if u.__class__.__name__ == "UseDecl"]
        self.assertIn(("std", "vec"), uses)
        self.assertIn(("std", "mem"), uses)
        self.assertIn(("std", "iter"), uses)
        self.assertIn(("MyEnum", "*"), uses)
        self.assertIn(("_rpmod_inner__Local", "*"), uses)


if __name__ == "__main__":
    unittest.main()
