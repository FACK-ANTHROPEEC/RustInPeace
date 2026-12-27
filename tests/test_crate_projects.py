"""Synthetic workspaces exercising Cargo selection and linking end-to-end."""
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from rustinpeace import CompileError, check_project
from rustinpeace.cargo_version import matches
from rustinpeace.manifest import _small_manifest
from rustinpeace.project import resolve_project, resolve_targets


ROOT = """
[workspace]
resolver = "2"
members = ["members/*", "app"]
default-members = ["app"]
exclude = ["members/not-built"]
[workspace.package]
edition = "2021"
version = "0.4.2"
[workspace.dependencies]
seed = { path = "members/seed", version = "0.4", default-features = false, features = ["base"] }
logic = { path = "members/logic", package = "rules" }
"""
SEED = """
[features]
default = ["bad"]
bad = []
base = []
left = []
right = []
"""

class CargoWorkspaces(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def put(self, rel, source):
        file = self.root / rel
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(source, encoding="utf-8")
        return file

    def package(self, path, name, manifest, source, binary=False):
        self.put(path + "/Cargo.toml", '[package]\nname="' + name +
                 '"\nversion.workspace=true\nedition.workspace=true\n' + manifest)
        self.put(path + ("/src/main.rs" if binary else "/src/lib.rs"), source)

    def workspace(self):
        self.put("Cargo.toml", ROOT)
        self.put("members/not-built/Cargo.toml", "bad manifest")
        self.package("members/seed", "seed", SEED, """
            pub fn score() -> i32 {
                let base = if cfg!(feature="base") { 100 } else { 0 };
                let left = if cfg!(feature="left") { 10 } else { 0 };
                let right = if cfg!(feature="right") { 1 } else { 0 };
                let bad = if cfg!(feature="bad") { 1000 } else { 0 };
                base + left + right + bad
            }
        """)
        self.package("members/logic", "rules", """
            [dependencies.seed]
            workspace=true
            features=["left"]
            [features]
            extra=["seed/right"]
        """, 'pub fn score()->i32 { seed::score() }')
        self.package("app", "runner", """
            [dependencies]
            logic.workspace=true
            [features]
            better=["logic/extra"]
        """, 'fn main(){println!("{} {}",env!("CARGO_PKG_VERSION"),logic::score());}', True)

    def run_python(self, project):
        unit = check_project(project)
        script = self.put("out.py", unit.emit_python())
        return subprocess.check_output([sys.executable, "-I", "-S", script],
                                       cwd=self.root, timeout=15).decode().splitlines()

    def cargo(self, *args):
        return subprocess.run(["cargo", *args, "--offline", "--quiet"], cwd=self.root,
                              encoding="utf-8", capture_output=True, timeout=60)

    def test_default_member_and_forwarded_requests(self):
        self.workspace()
        for flags, expected in [((), "110"), (("runner/better",), "111")]:
            project = resolve_project(self.root, features=flags)
            self.assertEqual(project.name, "runner")
            self.assertEqual(self.run_python(project), ["0.4.2 " + expected])
        self.assertEqual(self.run_python(resolve_project(self.root / "app",
                                                        features=["better"])), ["0.4.2 111"])

    @unittest.skipUnless(shutil.which("cargo"), "cargo unavailable")
    def test_workspace_native_reference(self):
        self.workspace()
        for flags in ([], ["--features", "runner/better"]):
            native = self.cargo("run", *flags)
            self.assertEqual(native.returncode, 0, native.stderr)
            project = resolve_project(self.root, features=flags[1:])
            self.assertEqual(self.run_python(project), native.stdout.splitlines())

    def test_unification_between_selected_members(self):
        self.workspace()
        self.put("Cargo.toml", ROOT.replace('default-members = ["app"]', ""))
        targets = resolve_targets(self.root, multiple=True, features=["rules/extra"])
        by_name = {p.name: p for p in targets}
        self.assertEqual(set(by_name), {"runner", "seed", "rules"})
        for project in targets:
            info = check_project(project).crates
            seed = next(c for c in info if c.config.package == "seed")
            self.assertEqual(seed.config.features, {"default", "bad", "base", "left", "right"})
        self.assertEqual(self.run_python(by_name["runner"]), ["0.4.2 1111"])
        if shutil.which("cargo"):
            native = self.cargo("build", "--workspace", "--features", "rules/extra")
            self.assertEqual(native.returncode, 0, native.stderr)
            exe = self.root / "target/debug" / ("runner.exe" if sys.platform == "win32" else "runner")
            output = subprocess.check_output([exe], cwd=self.root, timeout=10).decode().splitlines()
            self.assertEqual(self.run_python(by_name["runner"]), output)
        self.assertEqual(self.run_python(resolve_project(self.root, binary="runner")), ["0.4.2 110"])
        with self.assertRaisesRegex(CompileError, "multiple targets"):
            resolve_project(self.root)

    def test_weak_and_optional_inherited(self):
        self.workspace()
        self.package("app", "runner", """
            [dependencies]
            seed={ workspace=true, optional=true }
            [features]
            use-it=["dep:seed"]
            enhanced=["seed?/right"]
        """, """
            #[cfg(feature="use-it")] fn main(){println!("{}", seed::score());}
            #[cfg(not(feature="use-it"))] fn main(){println!("disabled");}
        """, True)
        for flags, output in [(["enhanced"], "disabled"), (["use-it"], "100"),
                              (["use-it", "enhanced"], "101")]:
            self.assertEqual(self.run_python(resolve_project(self.root, features=flags)), [output])

    def test_macro_export_from_a_no_std_workspace_library(self):
        self.workspace()
        self.put("members/seed/src/lib.rs", """
            #![no_std]
            pub fn base() -> i32 { 42 }
            #[macro_export] macro_rules! add {
                ($n:expr) => { $n + $crate::base() }
            }
        """)
        self.put("members/logic/src/lib.rs", """
            pub fn base() -> i32 { 7 }
            pub fn score() -> i32 { seed::add!(1) }
        """)
        output = self.run_python(resolve_project(self.root))
        self.assertEqual(output, ["0.4.2 43"])
        if shutil.which("cargo"):
            native = self.cargo("run")
            self.assertEqual(native.returncode, 0, native.stderr)
            self.assertEqual(output, native.stdout.splitlines())

    def test_inherited_path_is_relative_to_owner(self):
        self.put("owner/Cargo.toml", """
            [workspace]
            members=["../external"]
            [workspace.package]
            version="1.0.4"
            [workspace.dependencies]
            numbers={path="../math"}
        """)
        self.put("math/Cargo.toml", '[package]\nname="numbers"\nversion="1.3.0"')
        self.put("math/src/lib.rs", "pub fn n() -> i32 { 5 }")
        self.put("external/Cargo.toml", """
            [package]
            name="runner"
            workspace="../owner"
            version.workspace=true
            [dependencies]
            numbers.workspace=true
        """)
        self.put("external/src/main.rs", 'fn main(){println!("{}",numbers::n());}')
        project = resolve_project(self.root / "external")
        self.assertEqual(project.version, "1.0.4")
        self.assertEqual(self.run_python(project), ["5"])

    def test_target_dependencies_use_rust_cfg(self):
        self.workspace()
        # Cargo resolves inactive package metadata without compiling its source.
        self.package("never", "absent", "", 'compile_error!("wrong platform");')
        self.package("app", "runner", """
            [target.'cfg(all(any(unix, windows),not(any())))'.dependencies]
            seed.workspace = true
            [target.'cfg(any())'.dependencies]
            absent = { path = "../never" }
        """, 'fn main(){ println!("{}",seed::score()); }', True)
        self.assertEqual(self.run_python(resolve_project(self.root)), ["100"])
        if shutil.which("cargo"):
            native = self.cargo("run")
            self.assertEqual(native.returncode, 0, native.stderr)
            self.assertEqual(native.stdout.splitlines(), ["100"])

    def test_invalid_inheritance_and_incompatible_version(self):
        self.workspace()
        for change, pattern in [
            (ROOT.replace('version = "0.4.2"', ''), "workspace.package.version"),
            (ROOT.replace("logic =", "other ="), "workspace.dependencies.logic"),
            (ROOT.replace('version = "0.4"', 'version = "0.5"'), "does not satisfy"),
            (ROOT.replace('["app"]', '["not-present"]'), "not in this workspace"),
        ]:
            with self.subTest(pattern=pattern):
                self.put("Cargo.toml", change)
                with self.assertRaisesRegex(CompileError, pattern):
                    check_project(resolve_project(self.root))
        self.put("Cargo.toml", ROOT)
        self.put("app/Cargo.toml", """
            [package]
            name="runner"
            [dependencies]
            seed={workspace=true,path="wrong"}
        """)
        with self.assertRaisesRegex(CompileError, "override inherited"):
            resolve_project(self.root)

    def test_fallback_manifest(self):
        data = _small_manifest(ROOT + """
            [package]
            version.workspace = true
            [dependencies]
            seed.workspace = true
            [target.'cfg(target_os = "unix")'.dependencies]
            dep.path = "ok"
        """)
        self.assertTrue(data["package"]["version"]["workspace"])
        self.assertTrue(data["dependencies"]["seed"]["workspace"])
        self.assertEqual(data["workspace"]["dependencies"]["seed"]["features"], ["base"])
        self.assertEqual(data["target"]['cfg(target_os = "unix")']["dependencies"]["dep"]["path"], "ok")

    def test_cannot_skip_unimplemented_build_inputs(self):
        for declaration, pattern in [
            ('build="make.rs"', "build scripts"),
            ('[lib]\nproc-macro=true', "procedural macro"),
            ('[target.\'cfg(unknown_host)\'.dependencies]\ndep.path="../dep"', "predicate"),
            ('[dependencies]\np.workspace=true', "workspace root"),
        ]:
            with self.subTest(declaration=declaration):
                self.put("Cargo.toml", '[package]\nname="x"\n' + declaration)
                self.put("src/lib.rs", "pub fn harmless() {}")
                with self.assertRaisesRegex(CompileError, pattern):
                    check_project(resolve_project(self.root))

    def test_version_ranges(self):
        for req, version, allowed in [
            ("^0.0.4", "0.0.5", False), ("0.1", "0.2.1", False),
            ("0", "0.8.8", True), ("~1.2.4", "1.3.0", False),
            ("1.2.*", "1.2.99", True), ("=1.2.4", "1.2.4+local", True),
            (">1.2, <2", "1.2.4", False), (">=1.2, <=2", "2.9.0", True),
            ("1", "1.3.1-alpha.1", False), ("^1.3.1-alpha.2", "1.3.1-alpha.10", True),
            ("^1.3.1-alpha", "1.3.2-alpha", False),
        ]:
            self.assertEqual(matches(version, req), allowed, (version, req))
        for req in ("1.0 || 2", "1.0.3.4", "1.z", "*.*", ">=1.0.0-01", "<1.*,"):
            with self.assertRaises(ValueError):
                matches("1.0.0", req)
