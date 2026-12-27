"""Release arithmetic and primitive formatting are checked without a Rust toolchain."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from rustinpeace import compile_source
from tools.differential import generate


class ReleaseTests(unittest.TestCase):
    def run_script(self, source, release=True):
        code = compile_source(source, release=release)
        with tempfile.TemporaryDirectory() as directory:
            dest = Path(directory) / "program.py"
            dest.write_bytes(code.encode("utf-8"))
            proc = subprocess.run([sys.executable, "-I", "-S", "-OO", str(dest)],
                                  capture_output=True, timeout=20, cwd=directory)
        return code, proc

    def test_signed_and_unsigned_boundaries(self):
        # The oracle works on arbitrary-precision Python integers and uses
        # modular reduction, independently of the backend's bit masks.
        for group in range(12):
            seed = 1 + group * 4
            bits = (8, 16, 32, 64, 128, 64)[group // 2]
            signed = group % 2
            size = 1 << bits
            minimum = -(size // 2) if signed else 0

            def wrap(value):
                return (value - minimum) % size + minimum

            with self.subTest(seed=seed, bits=bits, signed=signed):
                source = generate(seed)
                self.assertIn("//@ release", source)
                code, p = self.run_script(source)
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertNotIn("def _rp_iadd_w", code)
                self.assertNotIn("def _rp_fmt(", code)
                self.assertEqual(code.count("def _rp_narrow_i"), signed)
                cases = [list(map(int, line.split())) for line in p.stdout.splitlines()]
                self.assertEqual(len(cases), 7)
                self.assertEqual(cases[0][0], minimum)
                self.assertEqual(cases[3][0], minimum + size - 1)
                factor = cases[4][1]
                self.assertGreaterEqual(factor, 2)
                for x, *observed in cases:
                    expected = [x + factor, x - factor, x * factor, -x if signed else ~x,
                                (x + factor) * factor - x]
                    self.assertEqual(observed, [wrap(n) for n in expected])

    def test_division_still_panics_in_release(self):
        for pair, message in [("1, 0", b"divide by zero"), ("-128, -1", b"divide with overflow")]:
            with self.subTest(pair=pair):
                _, proc = self.run_script("fn f(a:i8,b:i8)->i8 {a/b} fn main(){let _=f(" + pair + ");}")
                self.assertEqual(proc.returncode, 101)
                self.assertIn(message, proc.stderr)

    def test_primitive_fields_are_ordered_once_and_text_is_literal(self):
        source = r"""
            fn trace(n: i32) -> i32 { print!("{n}"); n }
            fn main() {
                let flag = false;
                println!(" {{0.__class__}} {1} {0} {1} {flag:?}", trace(1), trace(2));
                let text = format!("{{{}}}", "hello");
                eprintln!("{text}");
            }
        """
        code, p = self.run_script(source)
        self.assertNotIn("def _rp_fmt(", code)
        self.assertEqual((p.returncode, p.stdout, p.stderr),
                         (0, b"12 {0.__class__} 2 1 2 false\n", b"{hello}\n"))

    def test_formatting_falls_back_for_rust_specific_representations(self):
        source = r"""
            fn main() {
                println!("{} {:?} {:+05} {}", 'q', "line\n", 8, 1.0f32);
            }
        """
        _, p = self.run_script(source)
        self.assertEqual((p.returncode, p.stdout), (0, b'q "line\\n" +0008 1\n'))

    def test_same_input_has_distinct_profiles(self):
        source = "fn add(a:u8,b:u8)->u8{a+b} fn main(){println!(\"{}\",add(255,1));}"
        dev, checked = self.run_script(source, release=False)
        opt, wrapped = self.run_script(source)
        self.assertIn("_rp_iadd_w", dev)
        self.assertNotIn("_rp_iadd_w", opt)
        self.assertEqual(checked.returncode, 101)
        self.assertEqual((wrapped.returncode, wrapped.stdout), (0, b"0\n"))
