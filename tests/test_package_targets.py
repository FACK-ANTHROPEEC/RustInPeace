"""Package selection, crate boundaries, feature flags and build failures."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from rustinpeace.compiler import check_project
from rustinpeace.diagnostics import CompileError
from rustinpeace.manifest import _small_manifest, enabled_features
from rustinpeace.project import resolve_project, resolve_targets

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = """
[package]
name = "tiny-tools"
version = "1.2.3"
edition = "2021"
default-run = "tiny-tools"

[features]
default = ["simple"]
simple = []
full = ["simple", "help"]
help = ["full"]
"""
LIB = """
mod private_math;
pub use private_math::inc;
pub(crate) fn bias() -> i32 { 1 }
#[cfg(test)] fn test_helper() -> i32 { 2 }
#[test] fn library_test() { assert_eq!(inc(1), test_helper()); }
"""


class PackageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.manifest = self.put("Cargo.toml", PACKAGE)
        self.put("src/lib.rs", LIB)
        self.put("src/private_math.rs", "pub fn inc(x:i32)->i32 { x + crate::bias() }")
        self.put("src/main.rs", """
use tiny_tools::inc;
fn main() { println!("{} {}", env!("CARGO_PKG_VERSION"), inc(6)); }
#[test] fn binary_test() { assert_eq!(inc(3), 4); }
""")
        self.put("src/bin/double/main.rs", """
fn main() { println!("{}", tiny_tools::inc(5) * 2); }
""")
        self.put("tests/api.rs", """
use tiny_tools::*;
#[test] fn external_test() { assert_eq!(inc(6), 7); }
""")

    def put(self, name, source):
        path = self.root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(source, encoding="utf-8")
        return path

    def run_cli(self, *args):
        env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONIOENCODING="utf-8")
        return subprocess.run([sys.executable, "-m", "rustinpeace", *args], cwd=self.root,
                              env=env, capture_output=True, encoding="utf-8", timeout=30)

    def test_multi_target_check_build_and_dispatch(self):
        targets = resolve_targets(self.manifest, multiple=True)
        self.assertEqual([p.kind for p in targets], ["lib", "bin", "bin"])
        cp = self.run_cli("check", "--manifest-path", self.manifest)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertFalse((self.root / "target").exists())
        cp = self.run_cli("build", "--release")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        outputs = self.root / "target/release"
        self.assertEqual({p.name for p in outputs.iterdir()},
                         {"tiny-tools.py", "tiny-tools_lib.py", "double.py"})
        self.assertEqual(self.run_cli("run").stdout, "1.2.3 7\n")
        self.assertEqual(self.run_cli("run", "--bin=double").stdout, "12\n")
        unknown = self.run_cli("run", "--bin", "missing", "--error-format=json")
        self.assertEqual(unknown.returncode, 1)
        self.assertIn("no binary target", json.loads(unknown.stderr)[0]["message"])

    def test_syntax_inspection_uses_target_configuration(self):
        self.put("src/main.rs", """
#[cfg(feature = "full")] fn full() {}
#[cfg(test)] fn test_only() {}
#[cfg(debug_assertions)] fn debug_only() {}
fn main() { println!("{}", env!("CARGO_PKG_VERSION")); }
""")
        cp = self.run_cli("check", "--emit=ast", "--features", "full", "--tests", "--release",
                          "--bin", "tiny-tools")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertIn("1.2.3", cp.stdout)
        self.assertIn("name='full'", cp.stdout)
        self.assertIn("test_only", cp.stdout)
        self.assertNotIn("name='debug_only'", cp.stdout)
        self.assertFalse((self.root / "target").exists())

    def test_each_test_runs_once(self):
        cp = self.run_cli("test")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        for name in ("library_test", "binary_test", "external_test"):
            self.assertEqual(cp.stdout.count("test " + name + " ... ok"), 1, cp.stdout)
        selected = self.run_cli("test", "--test", "api", "--", "--list")
        self.assertIn("external_test: test", selected.stdout)
        self.assertNotIn("library_test", selected.stdout)

    def test_isolated_library_namespace_and_cfg(self):
        p = resolve_project(self.root)
        for name in ("tiny_tools::bias", "tiny_tools::test_helper"):
            self.put("src/main.rs", "fn main(){let _=" + name + "();}")
            with self.assertRaises(CompileError) as err:
                check_project(p, test=True)
            self.assertIn(err.exception.code, ("E0603", "E0425"))
        self.put("src/main.rs", "fn hidden() -> i32 { 8 } fn main() { let _=tiny_tools::read(); }")
        self.put("src/lib.rs", "pub fn read() -> i32 { hidden() }")
        with self.assertRaises(CompileError) as err:
            check_project(p)
        self.assertEqual(err.exception.code, "E0425")
        self.assertIn(str(self.root / "src/lib.rs"), err.exception.sources)

    def test_feature_closure_defaults_and_required_features(self):
        self.put("Cargo.toml", PACKAGE + """
[[bin]]
name = "extra"
path = "tools/extra.rs"
required-features = ["full"]
""")
        self.put("tools/extra.rs", """
#[cfg(feature = "simple")] fn value()->i32{ 4 }
#[cfg(not(feature = "simple"))] mod missing;
#[cfg_attr(feature = "help", derive(Debug))] struct N { x:i32 }
fn main(){ println!("{:?} {}", N{x:value()}, cfg!(feature = "full")); }
""")
        self.assertNotIn("extra", [p.name for p in resolve_targets(self.root, multiple=True)])
        cp = self.run_cli("run", "--bin", "extra", "--features", "full", "--no-default-features")
        self.assertEqual(cp.stdout, "N { x: 4 } true\n", cp.stderr)
        self.assertEqual(resolve_project(self.root).features, {"default", "simple"})
        self.assertEqual(resolve_project(self.root, defaults=False).features, set())
        self.assertEqual(resolve_project(self.root, all_features=True).features,
                         {"default", "full", "help", "simple"})
        with self.assertRaisesRegex(CompileError, "unknown"):
            resolve_project(self.root, features=["unknown"])

    def test_manifest_subset_and_explicit_targets(self):
        text = PACKAGE + """
[lib]
name = 'common'
path = 'source/lib.rs'
[[bin]]
name = "hello"
path = "source/a#b.rs" # a comment
[[bin]]
name = "other"
path = "source/second.rs"
"""
        text = text.replace('default-run = "tiny-tools"', 'autobins = false')
        data = _small_manifest(text)
        self.assertEqual(data["bin"][0]["path"], "source/a#b.rs")
        self.assertFalse(data["package"]["autobins"])
        self.assertEqual(enabled_features(data, ["help"], defaults=False), {"help", "full", "simple"})
        self.put("Cargo.toml", text)
        self.put("source/lib.rs", "pub fn hello()->i32{9}")
        self.put("source/a#b.rs", 'fn main(){println!("{}",common::hello());}')
        self.put("source/second.rs", "fn main(){}")
        self.assertEqual(self.run_cli("run", "--bin", "hello").stdout, "9\n")
        self.assertIn("--bin", self.run_cli("run").stderr)
        with self.assertRaises(CompileError):
            resolve_targets(self.root, binary="hello", library=True)

    def test_failed_sibling_keeps_good_build(self):
        good = self.put("target/debug/tiny-tools.py", "# previous result\n")
        self.put("src/bin/double/main.rs", "fn main(){ let x:u32 = false; }")
        cp = self.run_cli("build", "--error-format=json")
        self.assertEqual(cp.returncode, 1)
        self.assertEqual(json.loads(cp.stderr)[0]["code"], "E0308")
        self.assertEqual(good.read_text(), "# previous result\n")
        self.assertEqual(list(good.parent.iterdir()), [good])

    def test_bad_target_name_never_escapes_output_directory(self):
        for spec in ('name = "../escape"', 'name = "a/b"', "name = 7"):
            self.put("Cargo.toml", PACKAGE + "\n[[bin]]\n" + spec + '\npath = "src/main.rs"\n')
            with self.assertRaises(CompileError):
                resolve_targets(self.root, multiple=True)
