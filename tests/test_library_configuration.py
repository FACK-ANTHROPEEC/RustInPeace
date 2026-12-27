"""Configuration must shape both a library's API and its consumers."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from rustinpeace import CompileError, check_file, check_source
from rustinpeace.compiler import check_project
from rustinpeace.project import resolve_project


PROGRAM = r'''
#![cfg_attr(all(), cfg_attr(not(any()), allow(unused_variables)))]
#[cfg(any())] #[unknown_helper(unresolved = "x")] mod missing;
#[cfg(any())] compile_error!("wrong target");
#[derive(Debug)]
struct Packet {
    #[cfg(any())] missing: Missing<u8, u32>,
    #[cfg(feature="wide")] extra: i32,
    head: i32,
}
struct Pair(#[cfg(any())] Missing<i32, f32>, i32);
enum State {
    #[cfg(any())] Never(Unsupported),
    Fresh(#[cfg(any())] Missing, i32),
    Stale,
}
fn select(n: i32, #[cfg(feature="wide")] more: i32) -> i32 {
    #[cfg(not(feature="wide"))] let more = 0;
    #[cfg(any())] let hidden = include_str!("not-loaded.txt");
    #[cfg(any())] { panic!("bad path"); }
    n + more
}
fn main() {
    let p = Packet { head: 10, #[cfg(feature="wide")] extra: 7 };
    let v = select(p.head, #[cfg(feature="wide")] p.extra);
    let pair = Pair(v);
    let s = State::Fresh(pair.0);
    let answer = match s {
        #[cfg(any())] State::Never(x) => { x }
        State::Stale => 0,
        State::Fresh(n) => n * 2,
    };
    println!("{}", answer);
}
'''


class LibraryConfigurationTests(unittest.TestCase):
    def test_package_metadata_and_optional_values(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "src").mkdir()
            (root / "Cargo.toml").write_text(
                '[package]\nname="meta-keys"\nversion="2.3.4-beta.5+build"\nedition="2021"\n',
                encoding="utf-8")
            (root / "src/main.rs").write_text('''
                fn main() {
                    let major = env!(concat!("CARGO_PKG_", "VERSION_MAJOR"));
                    let pre = option_env!("CARGO_PKG_VERSION_PRE").unwrap();
                    println!("{} {} {} {}", major, pre, env!("CARGO_CRATE_NAME"),
                             option_env!("NOT_A_CARGO_KEY").is_none());
                }''', encoding="utf-8")
            code = check_project(resolve_project(root)).emit_python()
            result = subprocess.run([sys.executable, "-IS", "-"], input=code.encode(),
                                    capture_output=True, timeout=15, check=True)
            self.assertEqual(result.stdout.strip(), b"2 beta.5 meta_keys true")

    def test_workspace_library_with_downstream_consumer(self):
        example = Path(__file__).resolve().parents[1] / "examples" / "bounded-readings"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "workspace"
            shutil.copytree(example, root, ignore=shutil.ignore_patterns("target", "Cargo.lock"))
            for features, expected in [((), b"[0, 0, 2, 10]"), (("signed",), b"[-10, -5, 2, 10]")]:
                with self.subTest(features=features):
                    project = resolve_project(root / "client", features=features)
                    args = ["-99", "-5", "2", "40"]
                    for release in (False, True):
                        unit = check_project(project, release=release)
                        self.assertEqual(len(unit.crates), 2)
                        result = subprocess.run([sys.executable, "-IS", "-", *args],
                                                input=unit.emit_python().encode(), capture_output=True,
                                                timeout=15, check=True)
                        self.assertEqual(result.stdout.strip(), expected)
                    if shutil.which("cargo"):
                        flags = ["--features", "signed"] if features else []
                        native = subprocess.run(["cargo", "run", "--offline", "--quiet", *flags, "--", *args],
                                                cwd=root / "client", capture_output=True, timeout=90, check=True)
                        self.assertEqual(native.stdout.splitlines(), result.stdout.splitlines())

    def test_configuration_is_consistent_through_calls(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "sample.rs"
            path.write_text(PROGRAM, encoding="utf-8")
            for flags, expected in [((), b"20"), (("wide",), b"34")]:
                with self.subTest(features=flags):
                    unit = check_file(path, features=flags)
                    self.assertEqual(unit.assets, ())
                    script = root / "client.py"
                    script.write_text(unit.emit_python(), encoding="utf-8")
                    result = subprocess.run([sys.executable, "-IS", script], capture_output=True,
                                            timeout=15, check=True)
                    self.assertEqual(result.stdout.strip(), expected)
                    if shutil.which("rustc"):
                        exe = root / ("wide.exe" if flags else "plain.exe")
                        cfg = ["--cfg", 'feature="wide"'] if flags else []
                        subprocess.run(["rustc", path, "--edition=2021", "-Awarnings",
                                        *cfg, "-o", exe], cwd=root, check=True, timeout=45)
                        reference = subprocess.run([exe], capture_output=True, timeout=15, check=True)
                        self.assertEqual(reference.stdout.splitlines(), result.stdout.splitlines())

    def test_metadata_is_loaded_only_when_enabled(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "lib.rs"
            path.write_text('''#![crate_type = "rlib"]
                #![crate_name = "samples"]
                #![cfg_attr(feature = "docs", doc = include_str!(concat!("guide", ".md")))]
                #[cfg_attr(any(), doc = include_str!("missing"))]
                pub fn count() -> i32 { 11 }''', encoding="utf-8")
            self.assertEqual(check_file(path, require_main=False).assets, ())
            with self.assertRaisesRegex(CompileError, "guide"):
                check_file(path, require_main=False, features=["docs"])
            (root / "guide.md").write_text("Sample", encoding="utf-8")
            self.assertEqual(len(check_file(path, require_main=False, features=["docs"]).assets), 1)

    def test_active_guards_and_bad_attributes_are_diagnosed(self):
        with self.assertRaisesRegex(CompileError, "cannot combine"):
            check_source('#[cfg(all())] compile_error!(concat!("cannot ", "combine"));',
                         require_main=False)
        for prefix in ('#![no_std(bad)]', '#[no_std]', '#![crate_type="cdylib"]',
                       '#![crate_name="bad-name"]', '#[macro_use]', '#[macro_export]',
                       '#[cfg_attr(all(), cfg_attr(all(), invalid))]'):
            with self.subTest(attr=prefix), self.assertRaises(CompileError):
                check_source(prefix + " fn main() {}")
