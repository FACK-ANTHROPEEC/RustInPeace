"""Front-end consistency, file origins and standalone program I/O."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from rustinpeace.compiler import check_file, check_source, compile_file, compile_source
from rustinpeace.diagnostics import CompileError, CompileErrors, diagnostics_to_list


ROOT = Path(__file__).resolve().parent.parent


class CompilerTest(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.entry = self.root / "runner.rs"

    def source(self, filename, text):
        path = self.root / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def run_cli(self, *args, stdin=b""):
        env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONIOENCODING="gbk")
        return subprocess.run([sys.executable, "-m", "rustinpeace", *args], input=stdin,
                              cwd=self.root, env=env, capture_output=True, timeout=20)

    def test_public_api(self):
        import rustinpeace
        for name in rustinpeace.__all__:
            self.assertIn(name, dir(rustinpeace))
            self.assertIs(getattr(rustinpeace, name), getattr(rustinpeace.compiler, name))
        self.assertFalse(hasattr(rustinpeace, "undefined"))
        program = rustinpeace.check_source('fn main() { println!("ok"); }')
        self.assertIsInstance(program, rustinpeace.Compilation)
        self.assertEqual(program.emit_python(), program.emit_python())

    def test_type_import_lints_follow_modules(self):
        result = check_source("""
            use std::fmt;
            mod inner {
                use std::fmt;
                pub struct X;
                impl fmt::Display for X {
                    fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result { write!(f, "x") }
                }
            }
            fn main() { println!("{}", inner::X); }
        """)
        warnings = [w for w in result.warnings if w.title.startswith("unused import")]
        self.assertEqual([w.span.line for w in warnings], [2])

    def test_check_does_not_generate_code(self):
        with patch("rustinpeace.codegen.CodeGen.gen", side_effect=AssertionError):
            result = check_source("fn helper() {}", require_main=False)
            self.assertIn("helper", result.hir.fns)
            self.assertTrue(result.warnings)
        self.assertIn("def helper", result.emit_python())
        self.assertEqual(result.emit_python(), result.emit_python())

    def test_same_front_end_for_inline_modules(self):
        src = """mod util { pub fn value() -> i32 { 7 } }
macro_rules! twice { ($e:expr) => { $e + $e }; }
fn main() { println!("{}", twice!(util::value())); }
"""
        self.source(self.entry.name, src)
        self.assertEqual(compile_source(src, self.entry), compile_file(self.entry))
        self.assertEqual(self.run_cli("run", self.entry).stdout, b"14\n")

    def test_non_main_entry_and_file_local_macros(self):
        self.source(self.entry.name, """mod util;
macro_rules! plus { ($e:expr) => { $e + 3 }; }
fn main() { println!("{}", plus!(util::value())); }
""")
        self.source("util.rs", """mod nested;
macro_rules! plus { ($e:expr) => { $e + 4 }; }
pub fn value() -> i32 { plus!(nested::one()) }
""")
        self.source("util/nested.rs", "pub fn one() -> i32 { 1 }")
        self.assertEqual(len(check_file(self.entry).sources), 3)
        result = self.run_cli("run", self.entry)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b"8\n")

    def test_macro_spans_refer_to_original_source(self):
        src = """macro_rules! noop { () => { 1 }; }


fn main() {
    let x = noop!();
    let y: bool = x;
}
"""
        with self.assertRaises(CompileError) as caught:
            check_source(src, "snippet.rs")
        err = caught.exception
        self.assertEqual(err.sources["snippet.rs"], src)
        self.assertEqual(err.labels[0].span.line, 6)
        self.assertIn("let y: bool = x;", err.to_dict(sources=err.sources)["rendered"])

    def test_ambiguous_and_missing_module(self):
        self.source(self.entry.name, "mod m; fn main() {}")
        self.source("m.rs", "")
        self.source("m/mod.rs", "")
        with self.assertRaises(CompileError) as caught:
            check_file(self.entry)
        self.assertEqual(caught.exception.code, "E0761")
        with self.assertRaises(CompileError) as caught:
            check_source("mod m; fn main() {}")
        self.assertEqual(caught.exception.code, "E0583")

    def test_equal_diagnostics_in_different_files_are_distinct(self):
        self.source(self.entry.name, "mod a; mod b; fn main() {}")
        for name in ("a.rs", "b.rs"):
            self.source(name, "pub fn f() -> bool { 42 }")
        with self.assertRaises(CompileErrors) as caught:
            check_file(self.entry)
        err = caught.exception
        data = diagnostics_to_list(err, sources=err.sources)
        self.assertEqual([Path(d["labels"][0]["span"]["file"]).name for d in data],
                         ["a.rs", "b.rs"])

    def test_standalone_utf8_and_cli_json_despite_gbk_locale(self):
        self.source(self.entry.name, 'fn main() { println!("🌿 café 中"); }')
        self.assertEqual(self.run_cli("build", self.entry).returncode, 0)
        cp = subprocess.run([sys.executable, "target/debug/runner.py"], cwd=self.root,
                            env=dict(os.environ, PYTHONIOENCODING="gbk"),
                            capture_output=True, timeout=10)
        self.assertEqual(cp.stdout, "🌿 café 中\n".encode(), cp.stderr)
        self.source(self.entry.name, 'fn main() { let x: i32 = "🌿"; }')
        cp = self.run_cli("check", "--error-format=json", self.entry)
        self.assertIn("🌿", json.loads(cp.stderr)[0]["rendered"])

    def test_invalid_utf8_is_a_diagnostic(self):
        self.entry.write_bytes(b"\xff")
        cp = self.run_cli("check", "--error-format=json", self.entry)
        self.assertEqual(cp.returncode, 1)
        self.assertIn("invalid UTF-8", json.loads(cp.stderr)[0]["message"])

    def test_directory_default_argument_and_release_json(self):
        self.source("src/main.rs", 'fn main() { println!("ok"); }')
        cp = self.run_cli("run", "--error-format=json", "-O")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(cp.stderr, b"")
        self.assertEqual(cp.stdout, b"ok\n")
