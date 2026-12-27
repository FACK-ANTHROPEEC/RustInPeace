"""Multiple local crates, their feature graph and their source boundaries."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from rustinpeace.compiler import check_project
from rustinpeace.diagnostics import CompileError, diagnostics_to_list
from rustinpeace.inspection import inspect_dependencies
from rustinpeace.manifest import _small_manifest
from rustinpeace.project import resolve_project


ROOT = Path(__file__).resolve().parent.parent
BOARD = ROOT / "examples" / "railboard"


class LocalCrates(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.app = self.root / "app"

    def put(self, path, text):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        return target

    def package(self, path, source, extra="", *, library=True, name=None):
        self.put(f"{path}/Cargo.toml", f'[package]\nname="{name or path}"\n'
                 'edition="2021"\nversion="1.2.3"\n' + extra + "\n")
        self.put(path + ("/src/lib.rs" if library else "/src/main.rs"), source)

    def main(self, code, extra='[dependencies]\na = { path = "../a" }'):
        self.package("app", code, extra, library=False)

    def compile(self, **kwargs):
        return check_project(resolve_project(self.app, **kwargs))

    def execute(self, unit, *args):
        script = self.put("out.py", unit.emit_python())
        cp = subprocess.run([sys.executable, "-I", "-S", str(script), *args],
                            cwd=self.root, capture_output=True, timeout=15)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        return cp.stdout.decode("utf-8")

    def test_manifest_fallback_and_nested_features(self):
        data = _small_manifest("""
[dependencies]
alpha = { path = "../a,b", features = ["fast", "bare"], default-features = false }
[dependencies.clock]
package = "rail-time"
path = '../rail-time'
""")
        self.assertEqual(data["dependencies"]["alpha"],
                         {"path": "../a,b", "features": ["fast", "bare"], "default-features": False})
        self.assertEqual(data["dependencies"]["clock"], {"package": "rail-time", "path": "../rail-time"})
        with self.assertRaises(ValueError):
            _small_manifest('[dependencies]\na = {path="x", path="y"}')

    def test_own_library_alongside_dependency(self):
        self.package("a", """
mod v;
pub fn name() -> String {
    format!("{} {} {} {}", env!("CARGO_PKG_NAME"), env!("CARGO_CRATE_NAME"),
            env!("CARGO_PKG_VERSION"), v::get())
}
""", '[lib]\nname="helpers"')
        self.put("a/src/v.rs", 'pub fn get() -> i32 { 7 }')
        self.main('fn main(){ println!("{} {}", app::read(), helpers::name()); }')
        self.put("app/src/lib.rs", "pub fn read() -> String { helpers::name() }")
        unit = self.compile()
        self.assertEqual(self.execute(unit), "a helpers 1.2.3 7 a helpers 1.2.3 7\n")
        self.assertEqual([c.imports for c in unit.crates], [{}, {"helpers": 0}, {"helpers": 0, "app": 1}])
        self.assertEqual(len(unit.sources), 4)

    def test_shared_type_and_unified_features(self):
        self.package("common", """
#[derive(Copy, Clone)] pub struct Code { pub value: i32 }
pub fn flags() -> i32 {
    let base = if cfg!(feature="base") { 100 } else { 0 };
    let left = if cfg!(feature="left") { 10 } else { 0 };
    let right = if cfg!(feature="right") { 1 } else { 0 };
    base + left + right
}
""", '[features]\ndefault=["base"]\nbase=[]\nleft=[]\nright=[]')
        self.package("a", 'pub fn code()->shared::Code { shared::Code { value: shared::flags() } }',
                     '[dependencies]\nshared={ package="common", path="../common", '
                     'default-features=false, features=["left"] }')
        self.package("b", 'pub fn read(code: common::Code)->i32 { code.value }',
                     '[dependencies]\ncommon={path="../a/../common"}\n'
                     '[features]\nspecial=["common/right"]')
        self.main('fn main(){println!("{}",b::read(a::code()));}',
                  '[dependencies]\na={path="../a"}\nb={path="../b"}\n[features]\nfull=["b/special"]')
        for requested, expected in [((), "110\n"), (["full"], "111\n"), (["b/special"], "111\n")]:
            unit = self.compile(features=requested)
            self.assertEqual(len(unit.crates), 4)
            self.assertEqual(unit.crates[1].imports["shared"], unit.crates[2].imports["common"])
            self.assertEqual(self.execute(unit), expected)

    def test_optional_dependency_implicit_feature_and_weak_forwarding(self):
        self.package("a", 'pub fn flag()->bool { cfg!(feature="fast") }', '[features]\nfast=[]')
        self.main("""
#[cfg(feature="a")] fn main(){ println!("active {}", a::flag()); }
#[cfg(not(feature="a"))] fn main(){ println!("off"); }
""", """
[dependencies]
a = { path="../a", optional=true }
[features]
fast = ["a?/fast"]
""")
        for flags, expected in [
            ([], "off"), (["fast"], "off"), (["a"], "active false"),
            (["fast", "a"], "active true"), (["a/fast"], "active true"),
        ]:
            with self.subTest(flags=flags):
                unit = self.compile(features=flags)
                self.assertEqual(self.execute(unit).strip(), expected)
                self.assertEqual(len(unit.crates), 1 if expected == "off" else 2)
                if shutil.which("cargo"):
                    cmd = ["cargo", "run", "--quiet", "--offline"]
                    if flags:
                        cmd.extend(["--features", ",".join(flags)])
                    cp = subprocess.run(cmd, cwd=self.app, capture_output=True, timeout=60)
                    self.assertEqual(cp.returncode, 0, cp.stderr)
                    self.assertEqual(cp.stdout.decode().strip(), expected)
        self.assertEqual(self.execute(self.compile(all_features=True)).strip(), "active true")

    def test_feature_enables_a_late_transitive_dependency(self):
        self.package("tail", "pub fn count()->i32 { 42 }")
        self.package("a", """
#[cfg(feature="extra")] pub fn count()->i32 { tail::count() }
#[cfg(not(feature="extra"))] pub fn count()->i32 { 0 }
""", """
[dependencies]
tail={path="../tail",optional=true}
[features]
extra=["dep:tail"]
""")
        self.package("b", "pub fn count()->i32 { a::count() }", """
[dependencies]
a={path="../a",features=["extra"]}
""")
        self.main('fn main(){println!("{} {}",a::count(),b::count());}', """
[dependencies]
a={path="../a"}
b={path="../b"}
""")
        unit = self.compile()
        self.assertEqual(self.execute(unit), "42 42\n")
        self.assertEqual([c.config.package for c in unit.crates], ["tail", "a", "b", "app"])
        self.assertEqual(unit.crates[1].config.features, {"extra"})
        with self.assertRaisesRegex(CompileError, "feature named"):
            self.compile(features=["a/tail"])

    def test_disabled_optional_code_is_never_parsed(self):
        self.package("a", "this is not Rust")
        self.main("fn main(){}", '[dependencies]\na={path="../a",optional=true}')
        self.assertEqual(len(self.compile().crates), 1)
        with self.assertRaises(CompileError):
            self.compile(features=["a"])

    def test_same_library_name_different_packages(self):
        for name, value in (("a", 3), ("b", 8)):
            self.package(name, "pub fn read() -> i32 { " + str(value) + " }", '[lib]\nname="twin"')
        self.main('fn main() { println!("{} {}", red::read(), blue::read()); }', """
[dependencies]
red = {package="a",path="../a"}
blue = {package="b",path="../b"}
""")
        self.assertEqual(self.execute(self.compile()), "3 8\n")

    def test_privacy_transitive_visibility_and_independent_check(self):
        self.package("secret", "pub fn get()->i32 { 8 }")
        self.package("a", """
pub(crate) fn inner()->i32 { secret::get() }
pub fn get()->i32 { crate::inner() }
""", '[dependencies]\nsecret={path="../secret"}')
        self.main('fn main(){ println!("{}",a::get()); }')
        self.assertEqual(self.execute(self.compile()), "8\n")
        for path in ("a::inner", "secret::get", "crate::secret::get", "a::secret::get"):
            self.main("fn main(){ let _ = " + path + "(); }")
            with self.subTest(path=path), self.assertRaises(CompileError) as cm:
                self.compile()
            if path == "a::inner":
                self.assertEqual(cm.exception.code, "E0603")
        self.package("a", "pub fn get()->i32 { hidden() }")
        self.main("fn hidden()->i32 { 9 } fn main(){}")
        with self.assertRaises(CompileError) as cm:
            self.compile()
        self.assertEqual(cm.exception.code, "E0425")
        self.assertIn(str(self.root / "a/src/lib.rs"), cm.exception.sources)

    def test_error_points_at_dependency_source(self):
        self.package("a", 'pub fn get() -> bool { 12 }')
        self.main("fn main(){}")
        with self.assertRaises(CompileError) as cm:
            self.compile()
        errors = diagnostics_to_list(cm.exception, sources=cm.exception.sources)
        self.assertEqual(errors[0]["code"], "E0308")
        self.assertIn("pub fn get()", errors[0]["rendered"])
        self.assertEqual(Path(errors[0]["span"]["file"]), self.root / "a/src/lib.rs")

    def test_development_dependencies_do_not_leak(self):
        self.package("a", """
pub fn get() -> bool { cfg!(test) }
#[test] fn dont_run() { panic!("library tests must not leak"); }
""", '[dev-dependencies]\nmissing={path="../missing"}')
        self.main("fn main(){} #[test] fn local(){ assert!(!a::get()); }",
                  '[dev-dependencies]\na={path="../a"}')
        self.assertEqual(len(self.compile().crates), 1)
        checked = check_project(resolve_project(self.app), test=True)
        self.assertEqual([t.name for t in checked.tests], ["local"])
        self.assertIn("1 passed", self.execute(checked))
        self.put("app/src/lib.rs", "pub fn bad() -> bool { a::get() }")
        with self.assertRaises(CompileError):
            check_project(resolve_project(self.app), test=True)

    def test_cycles_invalid_paths_and_unavailable_sources(self):
        self.package("a", "", '[dependencies]\napp={path="../app"}')
        self.main("fn main() {}")
        with self.assertRaisesRegex(CompileError, "app -> a -> app"):
            self.compile()
        self.package("a", "")
        for spec, message in [
            ('{path="../missing"}', "could not find manifest"),
            ('{path="../a",package="other"}', "expected package"),
            ('{path="../a",features=["missing"]}', "feature named"),
            ('{path="../a",default-features=7}', "feature selection"),
            ('{path=1}', "invalid dependency path"),
            ('{git="https://example.invalid/project"}', "local path"),
            ('"1.2"', "local path"),
        ]:
            with self.subTest(spec=spec):
                self.main("fn main(){}", "[dependencies]\na=" + spec)
                with patch("subprocess.run", side_effect=AssertionError), self.assertRaisesRegex(CompileError, message):
                    self.compile()
        self.package("bin-only", "fn main(){}", library=False)
        self.main("fn main(){}", '[dependencies]\nbin-only={path="../bin-only"}')
        with self.assertRaisesRegex(CompileError, "no library target"):
            self.compile()

    def test_board_metadata_and_bundled_asset(self):
        package = self.root / "board"
        shutil.copytree(BOARD, package, ignore=shutil.ignore_patterns("target"))
        unit = check_project(resolve_project(package, features=["clock12"]))
        view = inspect_dependencies(unit)
        self.assertEqual(len(view["files"]), 4)
        self.assertEqual(len(view["manifests"]), 4)
        self.assertEqual(len(view["assets"]), 1)
        self.assertEqual(view["crates"][0]["features"], ["clock12"])
        self.assertEqual(view["crates"][-1]["imports"], {"schedule": 1, "screen": 2})
        cp = subprocess.run([sys.executable, "-m", "rustinpeace", "--emit", "deps", str(package),
                             "--features=clock12"], cwd=self.root, env=dict(os.environ, PYTHONPATH=str(ROOT)),
                            capture_output=True, timeout=20)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(json.loads(cp.stdout), view)
        self.assertFalse((self.root / "target").exists())
        Path(view["assets"][0]).write_text("broken", encoding="utf-8")
        self.assertEqual(self.execute(unit, "12:00").splitlines()[0], "12:00 pm  Airport           now")

    @unittest.skipUnless(shutil.which("cargo"), "cargo unavailable")
    def test_railboard_against_offline_cargo(self):
        package = self.root / "board"
        shutil.copytree(BOARD, package, ignore=shutil.ignore_patterns("target"))
        native = self.root / "native"
        cargo = ["cargo", "build", "--quiet", "--offline", "--locked", "--manifest-path",
                 str(package / "Cargo.toml"), "--target-dir", str(native)]
        binary = native / "debug" / ("railboard.exe" if os.name == "nt" else "railboard")
        for features in ([], ["compact"], ["clock12"], ["clock12", "compact"]):
            flags = ["--features", ",".join(features)] if features else []
            proc = subprocess.run([*cargo, *flags], cwd=self.root, capture_output=True, timeout=120)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            unit = check_project(resolve_project(package, features=features))
            script = self.put("out.py", unit.emit_python())
            for args in [(), ("00:00",), ("08:15",), ("08:16",), ("12:00",), ("23:59",),
                         ("24:00",), ("08:60",), ("bad",), ("+1:45",)]:
                with self.subTest(features=features, args=args):
                    def run(command):
                        cp = subprocess.run([*command, *args], cwd=self.root, capture_output=True, timeout=20)
                        return cp.returncode, cp.stdout, cp.stderr
                    self.assertEqual(run([sys.executable, "-I", "-S", str(script)]), run([str(binary)]))
