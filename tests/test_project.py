"""Crate modes, native-style unit tests and portable CLI output."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from rustinpeace.compiler import check_file, check_source
from rustinpeace.diagnostics import CompileError
from rustinpeace.project import _small_manifest, resolve_project


ROOT = Path(__file__).resolve().parent.parent
READINGS = ROOT / "examples" / "readings"


class ProjectTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)

    def put(self, name, source):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        return path

    def launch(self, *args):
        env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONIOENCODING="utf-8")
        return subprocess.run(args, capture_output=True, encoding="utf-8",
                              cwd=self.root, timeout=30, env=env)

    def cli(self, *args):
        return self.launch(sys.executable, "-m", "rustinpeace", *args)

    def test_disable_before_loading_modules(self):
        entry = self.put("src/main.rs", """
#[cfg(test)] mod missing;
#[cfg(any())] const fn disabled() { something_unknown(); }
#[test] fn check_me() { missing::run(); }
#[cfg(all(not(test), debug_assertions))] fn main() {}
""")
        self.assertEqual(list(check_file(entry).hir.fns), ["main"])
        with self.assertRaises(CompileError) as caught:
            check_file(entry, test=True)
        self.assertEqual(caught.exception.code, "E0583")

    def test_library_directory_and_filtered_listing(self):
        self.put("Cargo.toml", '[package]\nname = "lib-example"\nversion = "1.0.0"\n')
        self.put("src/lib.rs", """
pub fn sum(x: i32, y: i32) -> i32 { x + y }
#[cfg(test)] mod tests;
""")
        self.put("src/tests.rs", """
use super::sum;
#[test] fn hello() { println!("hidden"); assert_eq!(sum(2, 5), 7); }
#[test] #[ignore = "slow"] fn ignored() { assert!(true); }
#[test] fn other() { panic!("not selected"); }
""")
        self.assertTrue(resolve_project(self.root).library)
        check = self.cli("check")
        self.assertEqual(check.returncode, 0, check.stderr)
        self.assertFalse((self.root / "target").exists())
        result = self.cli("test", ".", "--", "--skip", "other")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("1 passed; 0 failed; 1 ignored", result.stdout)
        self.assertNotIn("hidden", result.stdout)
        artifact = self.root / "target/debug/lib-example_tests.py"
        # The driver remains usable without the crate or an installed package.
        listing = self.launch(sys.executable, "-I", artifact, "--list")
        self.assertIn("tests::hello: test", listing.stdout)
        self.assertIn("3 tests, 0 benchmarks", listing.stdout)
        selected = self.launch(sys.executable, "-I", artifact, "tests::hello", "--exact", "--nocapture")
        self.assertIn("hidden", selected.stdout)
        self.assertIn("2 filtered out", selected.stdout)
        self.assertEqual(self.launch(sys.executable, "-I", artifact, "--ignored").returncode, 0)
        self.assertNotEqual(self.cli("run").returncode, 0)

    def test_panic_and_result_have_distinct_failure_modes(self):
        source = """
#[test] #[should_panic] fn no_panic() {}
#[test] #[should_panic(expected = "wanted")] fn mismatch() { panic!("other"); }
#[test] #[should_panic(expected = "expected text")] fn success() { panic!("expected text"); }
#[test] fn returns_err() -> Result<(), String> { Err(String::from("bad return")) }
#[test] fn reachable() { println!("quiet"); }
fn main() { panic!("regular main must not run"); }
"""
        result = check_source(source, test=True)
        self.assertEqual(len(result.tests), 5)
        script = self.put("tests.py", result.emit_python())
        cp = self.launch(sys.executable, "-I", script)
        self.assertEqual(cp.returncode, 101)
        self.assertIn("2 passed; 3 failed", cp.stdout)
        self.assertIn("did not panic as expected", cp.stdout)
        self.assertIn("did not contain expected string", cp.stdout)
        self.assertIn('Error: "bad return"', cp.stdout)
        self.assertNotIn("regular main must not run", cp.stdout)
        self.assertNotIn("quiet", cp.stdout)
        self.assertEqual(cp.stderr, "")

    def test_invalid_test_signatures(self):
        for sig in ("fn bad(a: i32) {}", "fn generic<T>() {}", "fn value() -> i32 { 1 }",
                    "#[should_panic] fn result() -> Result<(), String> { Ok(()) }"):
            with self.subTest(sig=sig), self.assertRaises(CompileError):
                check_source("#[test] " + sig, test=True)

    def test_cfg_and_release_build_are_persistent(self):
        self.put("src/main.rs", """
#[cfg(debug_assertions)] fn mode() -> i32 { 1 }
#[cfg(not(debug_assertions))] fn mode() -> i32 { 2 }
fn main() { let n: u8 = 255; println!("{} {}", mode(), n + 1); }
""")
        release = self.cli("build", "--release")
        self.assertEqual(release.returncode, 0, release.stderr)
        artifact = self.root / "target/release" / (self.root.name + ".py")
        cp = self.launch(sys.executable, "-I", artifact)
        self.assertEqual(cp.stdout, "2 0\n", cp.stderr)
        self.assertEqual(self.cli("run").returncode, 101)

    def test_bad_manifest_and_no_path_escape(self):
        self.put("src/main.rs", "fn main() {}")
        for package in ('name = "../escape"', 'name = "broken', 'name = 5', 'name = "a/b"'):
            self.put("Cargo.toml", "[package]\n" + package)
            cp = self.cli("build", "--error-format=json")
            self.assertEqual(cp.returncode, 1)
            self.assertIn("Cargo.toml", json.loads(cp.stderr)[0]["message"])
            self.assertFalse((self.root / "target").exists())
        self.assertEqual(_small_manifest('[package]\nname = "demo"')["package"]["name"], "demo")

    def test_inspection_stable_and_no_artifact(self):
        self.put("app.rs", "fn main() { let n = 2; if n > 0 { println!(\"{}\", n); } }")
        first = self.cli("--emit=hir", "app.rs")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(first.stdout, self.cli("check", "--emit", "hir", "app.rs").stdout)
        hir = json.loads(first.stdout)
        self.assertEqual(hir["functions"]["main"]["return"], "()")
        self.assertTrue(any(node["type"] == "bool" for node in hir["nodes"] if "type" in node))
        graph = json.loads(self.cli("--emit=cfg", "app.rs").stdout)
        self.assertTrue(any(bb["terminator"] == "branch" for bb in graph["main"]["blocks"]))
        py = self.cli("build", "--emit=python", "app.rs")
        self.assertIn("def main(", py.stdout)
        self.assertNotIn("_rp_run_tests(", py.stdout)
        self.assertFalse((self.root / "target").exists())

    def test_readings_example(self):
        cp = self.cli("test", READINGS, "--", "--include-ignored")
        self.assertEqual(cp.returncode, 0, cp.stderr + cp.stdout)
        self.assertIn("5 passed", cp.stdout)
        cp = self.cli("run", READINGS, "--", "10", "-2", "5", "-4")
        self.assertEqual(cp.stdout, "count=4 min=-4 median=-2 max=10\n", cp.stderr)
        invalid = self.cli("run", READINGS, "--error-format=json", "--", "bad")
        self.assertEqual(invalid.returncode, 1)
        self.assertEqual(invalid.stderr, 'Error: "invalid reading: bad"\n')

    @unittest.skipUnless(shutil.which("rustc"), "rustc unavailable")
    def test_example_is_valid_native_rust(self):
        exe = self.root / "native-tests.exe"
        cp = self.launch("rustc", "--edition=2021", "--test", READINGS / "src/main.rs", "-o", exe)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        native = self.launch(exe, "--include-ignored", "--test-threads=1")
        self.assertEqual(native.returncode, 0, native.stderr + native.stdout)
        rust_tests = check_file(READINGS / "src/main.rs", test=True).tests
        self.assertEqual(len(rust_tests), 5)
        for case in rust_tests:
            self.assertIn("test " + case.name + " ", native.stdout)
