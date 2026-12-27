"""Structural, cross-phase properties, including failures before emission."""
import dataclasses
import subprocess
import sys
import unittest

from rustinpeace import CompileError, check_source
from rustinpeace.hir import validate_hir


class StructuralLoweringTests(unittest.TestCase):
    def run_both(self, source, expected):
        for release in (False, True):
            checked = check_source(source, release=release)
            self.assertEqual(validate_hir(checked.hir), [])
            script = checked.emit_python()
            run = subprocess.run([sys.executable, "-I", "-S", "-"], input=script,
                                 text=True, capture_output=True, timeout=10)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(run.stdout.splitlines(), expected)
        return checked

    def test_hir_layout_and_disjoint_mutable_parts(self):
        checked = self.run_both("""
            fn change([a, rest @ .., b]: &mut [i32; 4]) {
                *a += 1;
                rest[0] *= 3;
                *b -= 2;
            }
            fn main() {
                let mut rows = [[2, 3, 4, 5]; 2];
                let snapshot = rows;
                change(&mut rows[1]);
                println!("{:?} {:?}", rows[1], snapshot[1]);
            }
        """, ["[3, 9, 4, 3] [2, 3, 4, 5]"])
        layout, = checked.hir.slice_patterns.values()
        self.assertEqual(list(layout.projections()), [0, None, -1])
        self.assertEqual(layout.projected_type(None), "[i32;2]")
        bad = dataclasses.replace(layout, width=1)
        self.assertTrue(validate_hir(dataclasses.replace(checked.hir, slice_patterns={1: bad})))

    def test_length_partition_and_guarded_coverage(self):
        source = """
            fn score(xs: &[bool]) -> i32 {
                match xs {
                    [] => 0,
                    [true, ..] => 1,
                    [false] => 2,
                    [false, .., true] => 3,
                    [false, .., false] => 4,
                }
            }
            fn main() {
                for i in 0..=3 { println!("{}", score(&[false, true, false][..i])); }
            }
        """
        self.run_both(source, ["0", "2", "3", "4"])
        for changed in [source.replace("[false] =>", "[false] if false =>"),
                        source.replace("[true, ..]", "[true]")]:
            with self.assertRaises(CompileError) as err:
                check_source(changed)
            self.assertEqual(err.exception.code, "E0004")

    def test_const_tuple_shape_before_projection(self):
        self.run_both("""
            const K: i32 = { let () = {}; let (n, ()) = (7, ()); n };
            fn main() { println!("{}", K); }
        """, ["7"])
        for binding in ["let () = 0;", "let [(), _] = [true, false];",
                        "let (x, y) = (1, 2, 3);", "let ((), x) = (3, 5);"]:
            with self.subTest(binding=binding), self.assertRaises(CompileError) as err:
                check_source("const K: i32 = {" + binding + " 1 }; fn main() {}")
            self.assertEqual(err.exception.code, "E0308")

    def test_negative_bindings(self):
        for fragment, code in [
            ("let [a, b] = [1];", "E0527"),
            ("let [a, .., b] = [1];", "E0528"),
            ("let [a] = 42;", "E0529"),
            ("let [a, a] = [1, 2];", "E0416"),
            ("let a = 1; (a, _) = (3, 4);", "E0384"),
            ("let x: u8; (x, _) = (true, true);", "E0308"),
            ('let a = [String::from("x")]; let [v] = a; println!("{a:?} {v}");', "E0382"),
            ("let a = [1, 2]; let s = &a[..]; let [x] = s;", "E0005"),
            ("let mut xs = [1, 2]; let [a,b] = &mut xs; xs[0] = 9; *a = *b;", "E0499"),
            ("let a = Some(2); let b = a.or(Some(true));", "E0308"),
            ("let x: Result<Result<i32, bool>, u8> = Err(1); let a = x.flatten();", "E0308"),
        ]:
            with self.subTest(fragment=fragment):
                with self.assertRaises(CompileError) as err:
                    check_source("fn main() {" + fragment + "}")
                self.assertEqual(err.exception.code, code, err.exception.title)

    def test_invalid_destructuring_only_reports_user_code(self):
        for rhs, title in [("(256, true)", "literal out of range for `u8`"),
                           ("false", "mismatched types")]:
            with self.assertRaises(CompileError) as err:
                check_source("fn main(){ let x: u8; (x, _) = " + rhs + "; }")
            failure = err.exception
            self.assertEqual([e.title for e in getattr(failure, "errors", [failure])], [title])

    def test_temporary_visibility_and_storage(self):
        self.run_both("""
            fn main() {
                let mut a: [u8;2] = [0, 0];
                (a[1], a[0]) = (4, 9);
                let x;
                let y;
                ((x, y), _) = ((a[0], a[1]), 0);
                let mut p = String::from("abc");
                _ = p;
                p.push('d');
                println!("{x} {y} {p}");
            }
        """, ["9 4 abcd"])

    def test_macro_generated_declarations(self):
        self.run_both("""
            macro_rules! build {
                ($v:vis fn $n:ident ($f:path)) => {
                    $v fn $n(a: i32, b: i32) -> i32 { $f(a, b) }
                };
            }
            macro_rules! identity {
                ($life:lifetime, $name:ident) => {
                    fn $name<$life>(a: &$life i32) -> &$life i32 { a }
                };
            }
            build!(pub fn hi(std::cmp::max));
            build!(fn lo(std::cmp::min));
            identity!('z, same);
            fn main() {
                println!("{} {} {}", hi(1, 9), lo(1, 9), same(&4));
            }
        """, ["9 1 4"])
