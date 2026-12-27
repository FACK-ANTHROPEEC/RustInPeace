"""File-backed module selection and byte-accurate compile-time assets."""
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from rustinpeace.compiler import check_file, check_source
from rustinpeace.diagnostics import CompileError


class ResourceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def put(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
        return path

    def run_script(self, result):
        script = self.put("generated.py", result.emit_python())
        cp = subprocess.run([sys.executable, "-I", "-S", script], cwd=self.root,
                            capture_output=True, timeout=10)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        return cp.stdout

    def test_renamed_module_and_submodules(self):
        entry = self.put("main.rs", """
#[path = "parts/entry.rs"] mod renamed;
fn main() { println!("{}", renamed::value()); }
""")
        self.put("parts/entry.rs", "mod child; pub fn value() -> i32 { child::value() }")
        self.put("parts/child.rs", "pub fn value() -> i32 { 7 }")
        self.put("parts/entry/child.rs", "compile_error!();")
        self.assertEqual(self.run_script(check_file(entry)), b"7\n")

    def test_path_on_external_and_inline_modules(self):
        entry = self.put("main.rs", """
mod parent;
#[path = "inline"] mod m { pub mod item; }
fn main() { println!("{} {} {}", parent::get(), parent::nested::val(), m::item::val()); }
""")
        self.put("parent.rs", """
#[path = "common.rs"] mod first;
pub mod nested { #[path = "piece.rs"] mod second; pub use second::val; }
pub fn get() -> u8 { first::val() }
""")
        self.put("common.rs", "pub fn val() -> u8 { 1 }")
        self.put("parent/nested/piece.rs", "pub fn val() -> u8 { 2 }")
        self.put("inline/item.rs", "pub fn val() -> u8 { 3 }")
        self.assertEqual(self.run_script(check_file(entry)), b"1 2 3\n")

    def test_assets_come_from_physical_file_and_are_embedded(self):
        entry = self.put("main.rs", """
#[cfg_attr(feature="alt", path="data/alternate.rs")] mod data;
fn main() { data::show(); }
""")
        self.put("data/alternate.rs", """
const TEXT: &str = include_str!(concat!("input", ".txt"));
const RAW: &[u8] = include_bytes!("input.dat");
const LEN: usize = RAW.len();
const FIRST: u8 = RAW[0];
pub fn show() {
    print!("{}", TEXT);
    println!("{LEN} {FIRST} {RAW:?}");
}
""")
        text = b"\xef\xbb\xbfhello\r\nworld\r\n"
        a = self.put("data/input.txt", text)
        b = self.put("data/input.dat", b"\x00\xff\x80")
        result = check_file(entry, features=["alt"])
        self.assertEqual(result.assets, (str(a), str(b)))
        a.unlink()
        b.unlink()
        self.assertEqual(self.run_script(result), text + b"3 0 [0, 255, 128]\n")

    def test_format_captures_resolve_module_items_and_bindings(self):
        entry = self.put("main.rs", """
mod m {
    use std::fmt::Write;
    const WIDTH: usize = 4;
    fn number() -> usize { 7 }
    pub fn show() {
        let mut out = String::new();
        let n = 6;
        write!(out, "{n:0WIDTH$} {WIDTH} {}", number()).unwrap();
        println!("{out}");
    }
}
fn main() { m::show(); }
""")
        self.assertEqual(self.run_script(check_file(entry)), b"0006 4 7\n")

    def test_invalid_utf8_and_missing_assets_point_to_call(self):
        self.put("bad.txt", b"\xff")
        for name in ["bad.txt", "gone.txt"]:
            entry = self.put("main.rs", 'fn main(){\nlet _ = include_str!("' + name + '");\n}')
            with self.assertRaises(CompileError) as cm:
                check_file(entry)
            self.assertIn(name, cm.exception.title)
            self.assertEqual(cm.exception.span.line, 2)
            self.assertIn(str(entry), cm.exception.sources)

    def test_source_api_never_opens_resources(self):
        entry = self.put("main.rs", "")
        for macro in ("include_bytes", "include_str"):
            with patch.object(Path, "read_bytes", side_effect=AssertionError):
                with self.assertRaisesRegex(CompileError, "needs a source file"):
                    check_source('fn main(){let _=' + macro + '!("main.rs");}', entry)
        check_source('#[cfg(any())] fn f(){let _=include_str!("no.txt");} fn main(){}')

    def test_path_cycle_and_malformed_attribute(self):
        for text in ['#[path="main.rs"] mod cycle;', '#[path] mod missing;',
                     '#[path=22] mod bad;', '#[path="bad\\0name"] mod invalid;']:
            with self.subTest(text=text), self.assertRaises(CompileError):
                check_file(self.put("main.rs", text + " fn main(){}"))
