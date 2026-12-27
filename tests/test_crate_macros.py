"""Crate-local textual scope, path-based exports and forwarded fragments."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from rustinpeace import check_file, check_project, check_source, CompileError
from rustinpeace.project import resolve_project


class CrateMacros(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def put(self, name, text):
        path = self.root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(text, encoding="utf-8")
        return path

    def run_checked(self, args):
        result = subprocess.run(args, cwd=self.root, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.decode("utf-8").splitlines()

    def compare(self, source, expected, library=None):
        extra = []
        if library:
            self.put("Cargo.toml", '[package]\nname="runner"\nversion="0.1.0"\nedition="2021"\n'
                     '[dependencies]\nsignals={package="radio",path="radio"}\n')
            self.put("radio/Cargo.toml", '[package]\nname="radio"\nversion="0.1.0"\nedition="2021"\n')
            lib = self.put("radio/src/lib.rs", library)
            entry = self.put("src/main.rs", source)
            unit = check_project(resolve_project(self.root))
            if shutil.which("rustc"):
                self.run_checked(["rustc", "--edition=2021", "--crate-type=rlib",
                                  "--crate-name=radio", lib, "-o", "libradio.rlib"])
                extra = ["--extern", "signals=libradio.rlib"]
        else:
            entry = self.put("main.rs", source)
            unit = check_file(entry)
        script = self.put("out.py", unit.emit_python())
        self.assertEqual(self.run_checked([sys.executable, "-I", "-S", script]), expected)
        if shutil.which("rustc"):
            exe = self.root / "native.exe"
            self.run_checked(["rustc", "--edition=2021", entry, *extra, "-o", exe])
            self.assertEqual(self.run_checked([exe]), expected)

    def test_textual_scopes_across_files(self):
        self.put("outer/ops.rs", """
            macro_rules! square { ($x:expr) => { double!($x) * double!($x) } }
        """)
        self.put("outer/check.rs", """
            pub fn x() -> i32 { square!(2+1) }
        """)
        self.compare("""
            macro_rules! double { ($x:expr) => { 2 * $x } }
            mod outer {
                #[macro_use] mod ops;
                pub mod check;
            }
            fn main() {
                { macro_rules! double { ($x:expr) => { $x + 1 } }
                  println!("{}", double!(3)); }
                println!("{} {}", outer::check::x(), double!(3));
            }
        """, ["4", "36 6"])

    def test_exports_from_renamed_dependency(self):
        self.put("radio/src/declarations.rs", """
            #[macro_export]
            macro_rules! triple { ($v:expr) => { $crate::gain($v) } }
            #[macro_export]
            macro_rules! loud { ($v:expr) => { $crate::triple!($v) + 2 } }
        """)
        self.compare("""
            use signals::loud as boost;
            macro_rules! triple { ($v:expr) => { 100 } }
            fn gain(v: i32) -> i32 { 20 * v }
            fn main() {
                println!("{} {} {} {}", boost!(3), signals::loud!(2), triple!(1), gain(1));
            }
        """, ["11 8 100 20"], "mod declarations; pub fn gain(x:i32) -> i32 { x * 3 }")

    def test_legacy_macro_use(self):
        self.compare("""
            #[macro_use] extern crate signals;
            fn main() { println!("{}", call!(4)); }
        """, ["8"], """
            #[macro_export] macro_rules! call { ($i:expr) => { $crate::double($i) } }
            pub fn double(n: i32) -> i32 { n + n }
        """)

    def test_grouped_import_with_local_inner_macros(self):
        self.compare("""
            use signals::{adjust as tune, neutral};
            macro_rules! scale { ($x:expr) => { 0 } }
            fn main() { println!("{} {} {}", tune!(6), neutral!(), scale!(2)); }
        """, ["17 2 0"], """
            #[macro_export] macro_rules! scale { ($e:expr) => { 3 * $e } }
            #[macro_export(local_inner_macros)]
            macro_rules! adjust { ($e:expr) => { scale!($e) - 1 } }
            #[macro_export] macro_rules! neutral { () => { 2 } }
        """)

    def test_conditional_macros_and_inactive_items(self):
        self.compare("""
            #[cfg(any())] #[macro_use] mod missing;
            #[cfg(any())] mod empty { macro_rules! disabled { () => {} } }
            macro_rules! ok { ($i:literal) => { $i } }
            #[cfg(any())] fn removed() { ok!(a+b); }
            #[cfg(any())] pub fn ignored() { ok!(a+b); }
            #[cfg(any())] macro_rules! ok { () => { 8 } }
            #[cfg(any())] ok!(a+b);
            fn main(){println!("{}", ok!(7));}
        """, ["7"])

    def test_multiple_items_attributes_and_optional_lists(self):
        self.compare("""
            macro_rules! declare {
                ($( $(#[$meta:meta])* $vis:vis fn $n:ident($($a:ident:$type:ty),* $(,)?)
                        -> $ty:ty $body:block )*) => {
                    $( $(#[$meta])* $vis fn $n($($a:$type),*) -> $ty $body )*
                };
            }
            macro_rules! emit { ($($i:item)*) => { $( $i )* }; }
            emit! { const BASE: i32 = { 2 }; fn value() -> i32 { BASE * 3 } }
            declare! {
                #[inline] pub fn total(x:i32,y:i32,) -> i32 { x+y }
                fn zero() -> u32 {0}
            }
            fn main(){ println!("{} {}", total(value(),2), zero()); }
        """, ["8 0"])

    def test_opaque_fragment_forwarding(self):
        self.compare("""
            macro_rules! inspect {
                (i32) => { 100 };
                (3) => { 200 };
                ($x:tt) => { 1 };
            }
            macro_rules! forward {
                ($ty:ty, $lit:literal, $name:ident) => {
                    (inspect!($ty), inspect!($lit), inspect!($name))
                };
            }
            fn main() { println!("{:?}", forward!(i32, 3, i32)); }
        """, ["(1, 1, 100)"])

    def test_invalid_uncalled_definitions(self):
        for arm in ("($a:bogus) => {}", "($a:expr $b:expr) => {}", "() => { $(oops) }",
                    "($x:ident $x:ident) => {}", "($($v:vis)*) => {}"):
            with self.subTest(arm=arm), self.assertRaises(CompileError):
                check_source("#[macro_export] macro_rules! bad {" + arm + "}", require_main=False)

    def test_scope_leaks_rejected(self):
        for source in [
            "mod m { macro_rules! hidden { () => {3} } } fn main(){let x=hidden!();}",
            "fn main(){ {macro_rules! hidden { () => {3} }} let x=hidden!();}",
            "macro_rules! hidden { () => {3} } fn main(){let x=crate::hidden!();}",
            "mod inner { pub fn f(){let x=late!();} } macro_rules! late {()=>{3}} fn main(){}",
        ]:
            with self.subTest(source=source), self.assertRaises(CompileError):
                check_source(source)
