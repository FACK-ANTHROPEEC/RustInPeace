"""Library signatures and call-site effects, using only synthetic Rust APIs."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from rustinpeace import CompileError, check_source


TRANSITIVE = """
pub fn narrow<'input, 'mid, 'output, T>(
    x: &'input T, _other: &T
) -> &'output T where 'input: 'mid, 'mid: 'output, {
    x
}
"""

DUAL_TRAIT = """
pub trait First { type Value; }
pub trait Second { type Value; }
pub struct Both;
impl First for Both { type Value = bool; }
impl Second for Both { type Value = i32; }

pub fn echo<T: First + Second>(
    _: T, x: Option<<T as First>::Value>
) -> Option<<T as First>::Value> { x }
"""


class LibrarySignatures(unittest.TestCase):
    def run_both(self, src, expected):
        for release in (False, True):
            unit = check_source(src, release=release)
            result = subprocess.run([sys.executable, "-IS", "-"],
                                    input=unit.emit_python().encode(),
                                    capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.decode().splitlines(), expected)

    def reject(self, src, code=None):
        with self.assertRaises(CompileError) as rejected:
            check_source(src, require_main=False)
        if code:
            self.assertEqual(rejected.exception.code, code)

    def test_where_bound_propagates_to_results(self):
        good = TRANSITIVE + """
            fn main() {
                let a = 7;
                let mut b = 1;
                let held = narrow(&a, &b);
                b += 1;
                println!("{} {}", held, b);
            }
        """
        self.run_both(good, ["7 2"])
        self.reject(good.replace("let a", "let mut a").replace("b +=", "a +="), "E0506")
        self.reject(TRANSITIVE.replace("'mid: 'output", "'output: 'mid"))
        self.reject(TRANSITIVE.replace("'mid: 'output", "'mid: 'missing"), "E0261")

    def test_static_obligation_without_reference_result(self):
        hold = "pub fn hold<'a>(_: &'a i32) where 'a: 'static {}"
        self.reject(hold + "pub fn call() { let n = 1; hold(&n); }", "E0597")
        self.reject(hold + "pub fn call(n: &i32) { hold(n); }", "E0521")
        check_source(hold + "pub fn call(n: &'static i32) { hold(n); hold(&5); }",
                     require_main=False)

    def test_nested_references_and_reference_patterns(self):
        self.run_both("""
            pub fn peel<'a>(p: &&'a i32) -> &'a i32 { *p }
            pub fn copied(&&n: &&i32) -> i32 { n }
            fn main() {
                let x = 11;
                let p = &&x;
                println!("{} {} {}", peel(p), copied(&&x), true && **p == 11);
            }
        """, ["11 11 true"])
        self.reject("pub fn escape<'a, 'b>(p: &&'a i32) -> &'b i32 { *p }")

    def test_receivers(self):
        api = """
            pub struct Slot { n: i32 }
            impl Slot {
                pub fn open(self: &mut Self) { self.n += 1; }
                pub fn view<'a>(self: &'a Self) -> &'a i32 { &self.n }
                pub fn close(self: Self) -> i32 { self.n }
            }
        """
        self.run_both(api + """
            fn main() {
                let mut s = Slot { n: 8 };
                s.open();
                println!("{}", s.view());
                println!("{}", s.close());
            }
        """, ["9", "9"])
        self.reject(api.replace("view<'a>", "view<'a, 'b>").replace("-> &'a", "-> &'b"))
        self.reject(api.replace("self: Self", "self: u32"))

    def test_pointer_binder_does_not_capture_outer_elision(self):
        self.run_both("""
            type Op = fn(value: &i32) -> i32;
            fn inc(x: &i32) -> i32 { *x + 1 }
            fn apply(x: &i32, f: fn(input: &i32) -> i32) -> &i32 {
                println!("{}", f(x));
                x
            }
            fn main() {
                let f: Op = inc;
                let x = 7;
                println!("{}", apply(&x, f));
            }
        """, ["8", "7"])
        self.reject("pub fn bad(f: fn(x: &i32, y: &i32) -> &i32) {}", "E0106")
        self.reject("pub fn bad(f: fn(x: &'missing i32)) {}", "E0261")

    def test_projection_disambiguates_same_associated_name(self):
        self.run_both(DUAL_TRAIT + """
            fn main() { println!("{}", echo(Both, Some(true)).unwrap()); }
        """, ["true"])
        self.reject(DUAL_TRAIT + "fn main() { echo(Both, Some(9i32)); }", "E0308")
        self.reject(DUAL_TRAIT.replace("<T as First>::Value", "T::Value"), "E0221")
        self.reject(DUAL_TRAIT.replace("<T as First>::Value", "<T as Missing>::Value"))
        self.reject("pub struct Plain; pub fn bad(_: <Plain as Unknown>::X) {}")

    def test_qualified_paths_and_active_parameters(self):
        self.run_both("""
            use ::std::collections::HashMap;
            pub fn highest(#[cfg(any())] unavailable: Missing,
                           data: ::std::vec::Vec::<i32>) -> i32 {
                let mut h = HashMap::new();
                h.insert(0, data[0]);
                ::std::cmp::max(h[&0], data[1])
            }
            fn main() { println!("{}", highest(::std::vec![4, 9])); }
        """, ["9"])

    @unittest.skipUnless(shutil.which("rustc"), "rustc unavailable")
    def test_native_matrix(self):
        # Vary both direction and reachability of lifetime edges. All
        # generated functions are checked independently by both compilers.
        edges = ["'a: 'c", "'a: 'b, 'b: 'c", "'c: 'a", "'b: 'a, 'b: 'c",
                 "'a: 'b + 'c, 'b: 'a", "'b: 'c, 'c: 'b, 'a: 'c"]
        functions = [
            f"pub fn shrink_{i}<'a, 'b, 'c>(x: &'a i32) -> &'c i32 where {edge} {{ x }}"
            for i, edge in enumerate(edges)
        ]
        with tempfile.TemporaryDirectory() as work:
            native = subprocess.run(
                ["rustc", "--crate-type=lib", "--edition=2021", "--error-format=json",
                 "--emit=metadata", "-Awarnings", "-o", str(Path(work) / "api.rmeta"), "-"],
                input="\n".join(functions), text=True, capture_output=True, cwd=work, timeout=45)
        rejected = set()
        for row in native.stderr.splitlines():
            diagnostic = json.loads(row)
            if diagnostic["level"] == "error":
                rejected.update(s["line_start"] for s in diagnostic["spans"] if s["is_primary"])
        self.assertEqual(rejected, {3, 4})
        for number, src in enumerate(functions, 1):
            if number in rejected:
                self.reject(src)
            else:
                check_source(src, require_main=False)
