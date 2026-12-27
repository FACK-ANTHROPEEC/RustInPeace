"""Cross-feature regressions for scoped attributes and expected types."""
import subprocess
import sys
import unittest

from rustinpeace import CompileError, check_source


class InferenceAndAttributes(unittest.TestCase):
    def output(self, source, expected):
        for release in (False, True):
            unit = check_source(source, release=release)
            run = subprocess.run([sys.executable, "-I", "-S", "-"], input=unit.emit_python(),
                                 capture_output=True, timeout=10, text=True)
            self.assertEqual((run.returncode, run.stderr), (0, ""))
            self.assertEqual(run.stdout.splitlines(), expected)

    def test_module_configuration_and_lint_inheritance(self):
        source = """
            #![allow(unused_variables)]
            #![doc(hidden)]
            mod off { #![cfg(any())] mod missing; }
            mod active {
                #![cfg_attr(feature = "strict", deny(unused_variables))]
                pub fn run() { let unused = 2; }
            }
            fn main() { let outer = 9; active::run(); }
        """
        self.assertFalse(check_source(source).warnings)
        with self.assertRaisesRegex(CompileError, "unused variable"):
            check_source(source, features=["strict"])
        with self.assertRaisesRegex(CompileError, "unsafe block"):
            check_source("#![forbid(unsafe_code)] #[allow(unsafe_code)] fn main(){unsafe{}}")
        with self.assertRaisesRegex(CompileError, "unsupported inner attribute"):
            check_source("#![unknown] fn main() {}")

    def test_explicit_types_survive_index_constraints(self):
        self.output("""
            fn choose(b: bool) -> i32 {
                let idx = match b { true => 2, false => 0 };
                let start = if b { 1 } else { 0 };
                let data = [8, 9, 10, 11];
                let mut n = data[idx];
                for digit in 0..2 {
                    let next = (digit + start) * 2;
                    n += data[(next + 1) % 4];
                }
                n
            }
            fn main() { println!("{} {}", choose(true), choose(false)); }
        """, ["30 28"])
        for suffix in ("i8", "u32", "i32", "u64"):
            with self.assertRaises(CompileError) as err:
                check_source("fn main(){ let pos=0" + suffix + "; let n=[1,2][pos]; }")
            self.assertEqual(err.exception.code, "E0277")

    def test_callback_inference_through_lazy_adapters(self):
        self.output("""
            fn main() {
                let v = vec![3, 4, 5];
                let t = v.iter().skip(1).map(|n: &u16| *n * 10).sum::<u16>();
                let a: Result<i32, bool> = Ok(7);
                let b: Result<bool, i64> = a.and_then(|x| Ok(x > 2)).or_else(|_| Err(0i64));
                println!("{} {:?}", t, b);
            }
        """, ["90 Ok(true)"])
        with self.assertRaises(CompileError):
            check_source("fn main(){let v=vec![1u32]; let _=v.iter().map(|x: &i16| *x);}")

    def test_signed_rounding_modes(self):
        self.output("""
            fn main() {
                for x in [-2.5f64, -0.125, 0.5, 2.5, 8.75] {
                    println!("{:?}", (x.floor(), x.ceil(), x.trunc(), x.round(), x.round_ties_even()));
                }
            }
        """, ["(-3.0, -2.0, -2.0, -3.0, -2.0)", "(-1.0, -0.0, -0.0, -0.0, -0.0)",
              "(0.0, 1.0, 0.0, 1.0, 0.0)", "(2.0, 3.0, 2.0, 3.0, 2.0)",
              "(8.0, 9.0, 8.0, 9.0, 9.0)"])

    def test_static_reference_and_macro_lexical_spelling(self):
        self.output("""
            macro_rules! show { ($v:expr) => { println!("{} => {}", stringify!($v), 3 * $v) }; }
            static N: i32 = 9;
            fn retrieve() -> &'static i32 { &N }
            fn main() { show!(4 + 2); println!("{}", retrieve()); }
        """, ["4 + 2 => 18", "9"])
