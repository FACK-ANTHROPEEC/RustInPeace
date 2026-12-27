"""Tests for rustinpeace. Run with:  python -m unittest discover -s tests -v"""
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


from tests.cli_support import run_cli


class ExamplesRunTest(unittest.TestCase):
    def assertRun(self, example, needles):
        r = run_cli("run", f"examples/{example}")
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        for needle in needles:
            self.assertIn(needle, r.stdout)
        return r

    def test_fib(self):
        self.assertRun("fib.rs", ["fib(0) = 0", "fib(10) = 55"])

    def test_fizzbuzz(self):
        r = self.assertRun("fizzbuzz.rs", ["FizzBuzz", "Fizz", "Buzz"])
        lines = r.stdout.splitlines()
        self.assertEqual(lines[0], "1")
        self.assertEqual(lines[2], "Fizz")
        self.assertEqual(lines[14], "FizzBuzz")

    def test_struct_impl(self):
        self.assertRun("struct_impl.rs", [
            "p = Point { x: 3, y: 4 }",
            "norm2 = 25",
            "after translate: Point { x: 4, y: 5 }",
            "q.x + q.y = 30",
        ])

    def test_enum_match(self):
        self.assertRun("enum_match.rs", ["area = 3.14", "area = 12.00", "area = 0.00"])

    def test_vec(self):
        self.assertRun("vec.rs", [
            "len = 3", "sum = 6", "popped = Some(3)", "v = [1, 2]", "v[1] = 2",
        ])

    def test_option_result(self):
        self.assertRun("option_result.rs", [
            "10 / 2 = 5", "error: division by zero", "none, as expected",
            "y.unwrap() = 42",
        ])

    def test_if_let(self):
        self.assertRun("if_let.rs", [
            "top is 42", "nothing there", "r = -1", "code = 404",
            "pair = 7 + 8 = 15", "pop 3", "pop 2", "pop 1",
            "sum = 6, empty = true",
        ])

    def test_question_mark(self):
        self.assertRun("question_mark.rs", [
            "Some(3)", "None", "Ok(3)", "err unknown word: three", "Some(60)",
        ])

    def test_match_enhance(self):
        self.assertRun("match_enhance.rs", [
            "zero", "negative number -7", "number 5", "add/sub 2", "op 9",
            "negative -5", "small: 2", "exactly 4", "big 100",
            "7", "-1", "-2",
        ])

    def test_tuples(self):
        self.assertRun("tuples.rs", [
            "17 / 5 = 3 rem 2", "x = 4, y = 8", "swapped = (2, 1)",
            "second = 20", "num = 7, flag = true, word = seven", "one and 2",
        ])

    def test_value_positions(self):
        self.assertRun("value_positions.rs", [
            "negative", "zero", "positive", "three", "total = 12", "w = 25",
            "tier = mid 12", "one!", "block = 30", "y = 30", "doubled = 14",
            "z = 30",
        ])

    def test_nll(self):
        self.assertRun("nll.rs", [
            "first look: [1, 2]", "second look: [1, 2]", "v = [1, 2, 3]",
            "s = hello", "owned = hello", "x = 1", "x = 2",
        ])


    def test_iterators(self):
        self.assertRun("iterators.rs", [
            "doubled = [2, 4, 6, 8, 10, 12]",
            "evens = [2, 4, 6]",
            "sum of squares = 91",
            "sum = 21",
            "0: 1",
            "5: 6",
            "indexed = [(0, 10), (2, 30), (4, 50)]",
            "weighted sum = 70",
            "over 3 = [4, 5, 6]",
            "signs = [-1, 2, -3, 4, -5, 6]",
            "triple(4) = 12",
            "apply = 11",
            "odd count = 3",
            "take 3 = [1, 2, 3], skip 3 = [4, 5, 6], rev = [6, 5, 4, 3, 2, 1]",
            "bill = 14.00",
            "vowels = 5",
            "char 0 = h",
            "char 1 = i",
        ])


    def test_slicing(self):
        self.assertRun("slicing.rs", [
            "mid = [20, 30, 40]",
            "head = [10, 20], tail = [40, 50], all = [10, 20, 30, 40, 50]",
            "incl = [20, 30, 40], first only = [10]",
            "plain = [20, 30]",
            "part = In, prefix = Rust, suffix = InPeace",
            "v = [10, 20, 30, 40, 50], copy = [10, 20, 99]",
            "sum of middle = 90",
            "0 -> 30",
            "2 -> 50",
            "nums[0] = 1",
            "w = [1, 20, 3]",
        ])


    def test_generics(self):
        self.assertRun("generics.rs", [
            "p = Pair { first: 1, second: 2 }",
            "q = Pair { first: 10, second: 20 }, swapped = Pair { first: 20, second: 10 }, first = 10",
            'names = Pair { first: "Ada", second: "Grace" }, swapped = Pair { first: "Grace", second: "Ada" }',
            'id(5) = 5, id("hi") = hi',
            "dup(7) = (7, 7)",
            "largest = 9, largest word = pear",
            "first_of = Some(3)",
            "bag len = 3, doubled = [20, 40, 60]",
            "list_len = 2",
            "nil = Nil",
            "describe = left 7 / right",
            "total of firsts = 4",
        ])

    def test_asserts(self):
        self.assertRun("asserts.rs", ["all assertions passed"])

    def test_mini_std(self):
        self.assertRun("mini_std.rs", [
            "max(3, 7) = 7", "min(3, 7) = 3",
            "clamp(12, 0, 10) = 10", "clamp(-5, 0, 10) = 0",
            "b = [4, 5, 6], c = [4, 5, 6, 7]", "direct = 2.5",
        ])

    def test_derive(self):
        self.assertRun("derive.rs", [
            "a == b: true", "a == c: false", "d = Point { x: 1, y: 2 }",
            "a == d after clone: true", "s1 == s2: true", "s1 == s3: false",
            "s4 == s5: true", "s3 = Rect(3, 4), clone eq: true",
        ])

    def test_traits(self):
        self.assertRun("traits.rs", [
            "circle: area = 3.14",
            "rect: area = 12.00",
            "empty: area = 0.00",
            "biggest = 18.00",
            "direct = 12.00",
            "wrapper score = 10.00",
            "bump: 1 then 2",
        ])

    def test_arrays(self):
        self.assertRun("arrays.rs", [
            "nums = [10, 20, 30, 40]",
            "len = 4, sum = 100",
            "nums[1] = 20",
            "zeros = [0, 0, 0, 0, 0], empty = false",
            "buf = [6, 2, 99, 4, 5]",
            "grid[1][0] = 3",
            "for total = 100",
            "doubled = [20, 40, 60, 80]",
            'words = ["hi", "there"]',
            "joined = hi-there",
            "matches some = true",
            "matches none = false",
            "matches range = true",
        ])

    def test_iter_trait(self):
        self.assertRun("iter_trait.rs", [
            "manual next = [0, 1, 2]",
            "mapped = [0, 2, 4]",
            "for total = 3",
            "evens = [0, 2]",
            "count = 3",
        ])

    def test_copy_semantics(self):
        self.assertRun("copy_semantics.rs", [
            "a = Point { x: 1, y: 2 }, b = Point { x: 10, y: 2 }",
            "a == Point(1,2): true",
            "after bump a = Point { x: 1, y: 2 }, c = Point { x: 2, y: 3 }",
            "p.x = 3, q.x = 3",
            "d = Left(5), d2 = Up, label(d2) = up",
            "arr = [Point { x: 7, y: 8 }, Point { x: 7, y: 8 }]",
            "first = Point { x: 1, y: 1 }, pts[0] = Point { x: 100, y: 1 }",
            "total = 102",
        ])


class CorpusBenchmarksGameTest(unittest.TestCase):
    """Unmodified real-world Rust: the benchmarks game's n-body (Rust #1).

    Source: https://benchmarksgame-team.pages.debian.net/benchmarksgame/program/nbody-rust-1.html
    Expected stdout is what rustc 1.98.1 produces for the same arguments.
    """

    def test_nbody_unmodified_default_cycles(self):
        r = run_cli("run", "corpus/benchmarks-game/nbody.rs")
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["-0.169075164", "-0.169087605"])

    def test_nbody_cycles_argument(self):
        r = run_cli("run", "corpus/benchmarks-game/nbody.rs", "5000")
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["-0.169075164", "-0.169020000"])

    def test_nbody_non_numeric_arg_falls_back(self):
        r = run_cli("run", "corpus/benchmarks-game/nbody.rs", "not-a-number")
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["-0.169075164", "-0.169087605"])

    def test_compound_assignment_overflow_checks(self):
        import tempfile, os
        src = (
            "fn main() {\n"
            "    let mut x: i64 = 9223372036854775807;\n"
            "    x += 1;\n"
            "    println!(\"{}\", x);\n"
            "}\n"
        )
        fd, path = tempfile.mkstemp(suffix=".rs")
        try:
            os.write(fd, src.encode("utf-8"))
            os.close(fd)
            r = run_cli("run", path)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("attempt to add with overflow", r.stderr)
            r2 = run_cli("run", "-O", path)
            self.assertEqual(r2.returncode, 0, msg=r2.stderr)
            self.assertEqual(r2.stdout.strip(), "-9223372036854775808")
        finally:
            try:
                os.remove(path)
            except OSError:
                pass


class CorpusRosettaCodeTest(unittest.TestCase):
    """Unmodified Rosetta Code programs (source: acmeism/RosettaCodeData).

    Expected stdout is what rustc 1.98.1 produces for the same files.
    """

    def test_sieve_of_eratosthenes(self):
        r = run_cli("run", "corpus/rosettacode/sieve-of-eratosthenes.rs")
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        self.assertEqual(r.stdout.splitlines(), [
            "[2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47, "
            "53, 59, 61, 67, 71, 73, 79, 83, 89, 97]"
        ])

    def test_100_doors(self):
        import math
        r = run_cli("run", "corpus/rosettacode/100-doors.rs")
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        expected = [
            f"Door {i} is {'open' if math.isqrt(i) ** 2 == i else 'closed'}."
            for i in range(1, 101)
        ]
        self.assertEqual(r.stdout.splitlines(), expected)

    def test_n_queens(self):
        import hashlib
        r = run_cli("run", "corpus/rosettacode/n-queens-problem.rs")
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        lines = r.stdout.splitlines()
        self.assertEqual(len(lines), 829)
        self.assertEqual(lines[-1], "Found 92 solutions")
        norm = ("\n".join(lines) + "\n").encode("utf-8")
        self.assertEqual(hashlib.sha256(norm).hexdigest(),
                         "32eeea31d029d687208dfeaa8096ccf39a20d422ec3f2e3016fba61d43dc3729")

    def test_string_case(self):
        r = run_cli("run", "corpus/rosettacode/string-case.rs")
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["JALAPEÑO", "jalapeño"])

    def test_towers_of_hanoi(self):
        r = run_cli("run", "corpus/rosettacode/towers-of-hanoi.rs")
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        moves = []
        def hanoi(n, a, b, c):
            if n > 0:
                hanoi(n - 1, a, c, b)
                moves.append(f"Move disk from pole {a} to pole {b}")
                hanoi(n - 1, c, b, a)
        hanoi(4, 1, 2, 3)
        self.assertEqual(r.stdout.splitlines(), moves)

    def test_sum_of_squares(self):
        r = run_cli("run", "corpus/rosettacode/sum-of-squares.rs")
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["151.33999999999997", "0"])

    def test_count_occurrences_of_a_substring(self):
        r = run_cli("run", "corpus/rosettacode/count-occurrences-of-a-substring.rs")
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["3", "2"])

    def test_happy_numbers(self):
        r = run_cli("run", "corpus/rosettacode/happy-numbers.rs")
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["[1, 7, 10, 13, 19, 23, 28, 31]"])

    def test_sum_digits_of_an_integer(self):
        r = run_cli("run", "corpus/rosettacode/sum-digits-of-an-integer.rs")
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["10"])

    def test_tokenize_a_string(self):
        r = run_cli("run", "corpus/rosettacode/tokenize-a-string.rs")
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        self.assertEqual(r.stdout.splitlines(), ["Hello.How.Are.You.Today"])

    def test_look_and_say_sequence(self):
        r = run_cli("run", "corpus/rosettacode/look-and-say-sequence.rs")
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        lines = r.stdout.splitlines()
        self.assertEqual(len(lines), 10)
        self.assertEqual(lines[0], "Sequence 0: [1]")
        self.assertEqual(lines[1], "Sequence 1: [1, 1]")
        self.assertEqual(lines[9],
                         "Sequence 9: [1, 3, 2, 1, 1, 3, 1, 1, 1, 2, 3, 1, 1, 3, 1, 1, 2, 2, 1, 1]")

    def test_run_length_encoding(self):
        r = run_cli("run", "corpus/rosettacode/run-length-encoding.rs")
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        w = "W" * 12 + "B" + "W" * 12 + "B" * 3 + "W" * 24 + "B" + "W" * 14
        self.assertEqual(r.stdout.splitlines(), [
            f"original: {w}",
            " encoded: 12W1B12W3B24W1B14W",
            f" decoded: {w}",
        ])

    def test_read_entire_file(self):
        import os
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "somefile.txt").write_bytes(b"hello\n")
            env = dict(os.environ)
            env["PYTHONPATH"] = str(ROOT)
            r = subprocess.run(
                [sys.executable, "-m", "rustinpeace", "run",
                 str(ROOT / "corpus/rosettacode/read-entire-file.rs")],
                cwd=td, capture_output=True, text=True, encoding="utf-8", env=env)
            self.assertEqual(r.returncode, 0, msg=r.stderr)
            self.assertEqual(r.stdout, "Read 6 bytes\nhello\n\n")


class CargoMultiFileTest(unittest.TestCase):
    """Cargo directories and `mod foo;` multi-file crates."""

    def _write(self, root: Path, rel: str, text: str):
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def test_cargo_project_with_mods_matches_rustc(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._write(root, "Cargo.toml",
                        '[package]\nname = "demo"\nversion = "0.1.0"\nedition = "2021"\n')
            self._write(root, "src/main.rs", (
                "mod math;\n"
                "mod shapes;\n"
                "mod inline {\n"
                "    pub fn double(x: i64) -> i64 { x * 2 }\n"
                "}\n"
                "\n"
                "use crate::math::{add, mul as times};\n"
                "use crate::shapes::Point;\n"
                "\n"
                "fn main() {\n"
                "    let p = shapes::Point { x: 3, y: 4 };\n"
                "    let q = Point { x: add(p.x, p.y), y: inline::double(p.y) };\n"
                '    println!("sum={} q=({}, {}) area={}", math::add(q.x, q.y), q.x, q.y, shapes::area(&q));\n'
                '    println!("{}", times(6, 7));\n'
                '    println!("{}", math::from_extra());\n'
                "}\n"))
            self._write(root, "src/math.rs", (
                "mod extra;\n"
                "\n"
                "pub fn add(a: i64, b: i64) -> i64 { a + b }\n"
                "pub fn mul(a: i64, b: i64) -> i64 { a * b }\n"
                "pub fn from_extra() -> i64 { extra::triple(4) }\n"))
            self._write(root, "src/math/extra.rs",
                        "pub fn triple(x: i64) -> i64 { x * 3 }\n")
            self._write(root, "src/shapes/mod.rs", (
                "mod sub;\n"
                "\n"
                "pub struct Point {\n"
                "    pub x: i64,\n"
                "    pub y: i64,\n"
                "}\n"
                "\n"
                "pub fn area(p: &Point) -> i64 { p.x * p.y + sub::value() * 0 }\n"))
            self._write(root, "src/shapes/sub.rs",
                        "pub fn value() -> i64 { 5 }\n")
            r = run_cli("run", str(root))
            self.assertEqual(r.returncode, 0, msg=r.stderr)
            self.assertEqual(r.stdout.splitlines(), [
                "sum=15 q=(7, 8) area=56",
                "42",
                "12",
            ])

    def test_error_in_module_reports_module_file(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._write(root, "Cargo.toml",
                        '[package]\nname = "badmod"\nversion = "0.1.0"\n')
            self._write(root, "src/main.rs",
                        'mod helper;\nfn main() { println!("{}", helper::value()); }\n')
            self._write(root, "src/helper.rs",
                        "pub fn value() -> i64 { true }\n")
            r = run_cli("check", str(root))
            self.assertEqual(r.returncode, 1)
            self.assertIn("mismatched types", r.stderr)
            self.assertIn("helper.rs:1:", r.stderr)
            self.assertIn("src", r.stderr)

    def test_missing_module_file_error(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._write(root, "src/main.rs", "mod nope;\nfn main() {}\n")
            r = run_cli("check", str(root))
            self.assertEqual(r.returncode, 1)
            self.assertIn("file not found for module `nope`", r.stderr)
            self.assertIn("E0583", r.stderr)

    def test_external_crate_dependency_rejected(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._write(root, "Cargo.toml", (
                '[package]\nname = "deps"\nversion = "0.1.0"\n'
                '[dependencies]\nserde = "1"\n'))
            self._write(root, "src/main.rs", "fn main() {}\n")
            r = run_cli("run", str(root))
            self.assertEqual(r.returncode, 1)
            self.assertIn("external crates are not supported", r.stderr)
            self.assertIn("serde", r.stderr)


class ErrorsTest(unittest.TestCase):
    def test_ownership_fail(self):
        r = run_cli("check", "examples/ownership_fail.rs")
        self.assertEqual(r.returncode, 1)
        for needle in ("error[E0382]: use of moved value: `s`",
                       "value moved here",
                       "value used here after move",
                       "does not implement the `Copy` trait",
                       "could not compile"):
            self.assertIn(needle, r.stderr)

    def test_borrow_fail(self):
        r = run_cli("check", "examples/borrow_fail.rs")
        self.assertEqual(r.returncode, 1)
        for needle in ("error[E0502]",
                       "immutable borrow occurs here",
                       "mutable borrow occurs here"):
            self.assertIn(needle, r.stderr)

    def inline_error(self, source, expected):
        from rustinpeace.cli import _compile
        from rustinpeace.diagnostics import CompileError
        with self.assertRaises(CompileError) as ctx:
            _compile(source)
        self.assertIn(expected, (ctx.exception.code or "") + " " + ctx.exception.title)

    def test_non_exhaustive(self):
        self.inline_error(
            "enum E { A, B }\nfn main() { let x = E::A; match x { E::A => {} } }",
            "E0004")

    def test_type_mismatch(self):
        self.inline_error("fn main() { let x: i64 = true; }", "E0308")

    def test_mutable_required(self):
        self.inline_error(
            "fn main() { let v: Vec<i64> = Vec::new(); v.push(1); }", "E0596")

    def test_double_mut_borrow(self):
        self.inline_error(
            "fn f(x: &mut i64, y: &mut i64) {}\n"
            "fn main() { let mut a = 1; f(&mut a, &mut a); }", "E0499")

    def test_assign_immutable(self):
        self.inline_error("fn main() { let x = 1; x = 2; }", "E0384")

    def test_annotations_needed(self):
        self.inline_error("fn main() { let v = Vec::new(); }", "E0282")

    def test_move_while_borrowed(self):
        # the borrow is still alive because `r` is used after the move (NLL-lite)
        self.inline_error(
            'fn main() { let s = String::from("a"); let r = &s; let t = s; '
            'println!("{}", r); }',
            "E0505")

    def test_assign_while_borrowed(self):
        self.inline_error(
            'fn main() { let mut x = 1; let r = &x; x = 2; println!("{}", r); }',
            "E0506")

    def test_nll_borrow_ends_at_last_use(self):
        from rustinpeace.cli import _compile
        src = (
            "fn main() {\n"
            "    let mut v: Vec<i64> = Vec::new();\n"
            "    let r = &v;\n"
            '    println!("{:?}", r);\n'
            "    v.push(1);\n"
            "}\n"
        )
        py = _compile(src)   # must not raise (lexical borrows would reject it)
        self.assertIn("def main", py)

    def test_nll_unused_borrow_ends_immediately(self):
        from rustinpeace.cli import _compile
        py = _compile(
            'fn main() { let s = String::from("a"); let r = &s; let t = s; }')
        self.assertIn("def main", py)

    def test_nll_still_rejects_borrow_used_later(self):
        r = run_cli("check", "examples/borrow_fail.rs")
        self.assertEqual(r.returncode, 1)
        self.assertIn("E0502", r.stderr)
        self.assertIn("immutable borrow occurs here", r.stderr)

    def test_nll_copied_reference_carries_the_borrow(self):
        self.inline_error(
            "fn main() { let mut v: Vec<i64> = Vec::new(); v.push(1); "
            "let r = &v; let s = r; v.push(2); println!(\"{:?}\", s); }", "E0502")

    def test_char_and_string_methods(self):
        r = run_cli("run", "examples/strings.rs")
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        for needle in [
            "trimmed = `RustInPeace`",
            "upper = RUSTINPEACE, lower = rustinpeace",
            "contains Peace: true",
            "starts with Rust: true",
            "ends with Peace: true",
            "line = a,b,c!, len = 6",
            "parts = [\"a\", \"b\", \"c!\"]",
            "hello rust",
            "parsed + 1 = 43",
            "parse error: invalid digit found in string",
            "vowels in RustInPeace = 4",
            "char x is digit? false",
            "'3' is digit? true",
            "3.14 true [1, 2, 3] 99",
        ]:
            self.assertIn(needle, r.stdout)

    def test_inline_capture_unknown_variable(self):
        self.inline_error('fn main() { println!("{nope}"); }', "E0425")

    def test_inline_capture_moved_value(self):
        self.inline_error(
            'fn main() { let s = String::from("a"); let t = s; println!("{s}"); }',
            "E0382")

    def test_format_indexed_arg_out_of_range(self):
        self.inline_error('fn main() { println!("{2}", 1); }', "positional argument 2")

    def test_char_literal_errors(self):
        self.inline_error("fn main() { let c = ''; }", "empty character literal")
        self.inline_error("fn main() { let c = 'ab'; }", "one codepoint")

    def test_char_type_mismatch(self):
        self.inline_error('fn main() { let c: char = "a"; }', "E0308")

    def test_parse_question_mark(self):
        from rustinpeace.cli import _compile
        src = ('fn f(s: &str) -> Result<i64, String> { let n = s.parse()?; Ok(n * 2) }\n'
               'fn main() { println!("{:?}", f("21")); }\n')
        py = _compile(src)
        self.assertIn("_rp_parse_int(", py)

    def test_wrong_arity(self):
        self.inline_error("fn f(x: i64) -> i64 { x }\nfn main() { f(1, 2); }", "E0061")

    def test_no_method(self):
        self.inline_error("fn main() { let x = 1; x.nope(); }", "E0599")

    def test_missing_field(self):
        self.inline_error(
            "struct P { x: i64, y: i64 }\nfn main() { let p = P { x: 1 }; }", "E0063")

    def test_format_arg_count(self):
        self.inline_error('fn main() { println!("{} {}", 1); }', "positional argument")

    def test_try_operator_requires_result_or_option_fn(self):
        self.inline_error(
            "fn f(o: Option<i64>) -> i64 { let x = o?; x }", "E0277")

    def test_try_operator_on_plain_value(self):
        self.inline_error("fn f(x: i64) -> Option<i64> { x? }", "E0277")

    def test_try_operator_incompatible_error_type(self):
        self.inline_error(
            "fn g() -> Result<i64, bool> { Ok(1) }\n"
            "fn f() -> Result<i64, String> { g()?; Ok(0) }", "E0277")

    def test_missing_return(self):
        self.inline_error("fn f(x: i64) -> i64 { if x > 0 { return 1; } }", "E0308")

    def test_missing_return_empty_body(self):
        self.inline_error("fn f() -> i64 { }", "E0308")

    def test_move_inside_loop_flows_back(self):
        src = ('fn main() { let s = String::from("x"); let mut i = 0; '
               'while i < 2 { let t = s; i = i + 1; } }')
        from rustinpeace.cli import _compile
        from rustinpeace.diagnostics import CompileError
        with self.assertRaises(CompileError) as ctx:
            _compile(src)
        err = ctx.exception
        self.assertEqual(err.code, "E0382")
        msgs = " ".join(l.message for l in err.labels)
        self.assertIn("previous iteration of loop", msgs)

    def test_match_moves_non_copy_scrutinee(self):
        self.inline_error(
            'fn main() { let o: Option<String> = Some(String::from("a")); '
            'match o { Some(s) => println!("{}", s), None => {} } '
            'println!("{:?}", o); }', "E0382")

    def test_string_plus_moves_lhs(self):
        self.inline_error(
            'fn main() { let a = String::from("a"); let b = a + "b"; '
            'println!("{}", a); }', "E0382")

    def test_or_pattern_binding_mismatch(self):
        self.inline_error(
            "enum E { A(i64), B(i64) }\n"
            "fn f(e: E) -> i64 { match e { E::A(x) | E::B(y) => x, } }", "E0408")

    def test_guarded_arm_does_not_count_for_exhaustiveness(self):
        self.inline_error(
            "enum E { A, B }\n"
            "fn f(e: E) -> i64 { match e { E::A => 1, E::B if true => 2 } }", "E0004")

    def test_if_let_value_without_else(self):
        self.inline_error(
            "fn main() { let o = Some(1); let x = if let Some(v) = o { v }; }", "E0317")

    def test_tuple_destructure_arity(self):
        self.inline_error("fn main() { let (a, b) = (1, 2, 3); }", "E0023")

    def test_tuple_type_mismatch(self):
        self.inline_error("fn f() -> (i64, i64) { (1, true) }", "E0308")

    def test_value_positions_previously_rejected(self):
        # multi-statement if branches, match not at fn tail, block expressions
        from rustinpeace.cli import _compile
        src = (
            "fn main() {\n"
            "    let x = if true { let a = 1; a + 1 } else { 0 };\n"
            '    println!("{}", match x { 2 => String::from("two"), _ => String::from("other") });\n'
            "    let y = { let b = 2; b * 3 };\n"
            '    println!("{}", y);\n'
            "}\n"
        )
        py = _compile(src)
        self.assertIn("def main", py)


    def test_closure_needs_annotation_without_context(self):
        self.inline_error("fn main() { let f = |x| x + 1; }", "E0284")

    def test_map_requires_a_closure(self):
        self.inline_error(
            "fn main() { let v: Vec<i64> = vec![1]; let r = v.iter().map(2); }",
            "E0277")

    def test_filter_must_return_bool(self):
        self.inline_error(
            "fn main() { let v: Vec<i64> = vec![1]; let r = v.iter().filter(|x| x + 1); }",
            "E0308")

    def test_sum_requires_numeric_elements(self):
        self.inline_error(
            'fn main() { let v: Vec<String> = vec![String::from("a")]; let s = v.iter().sum(); }',
            "E0277")

    def test_closure_arity_mismatch_with_adapter(self):
        self.inline_error(
            "fn main() { let v: Vec<i64> = vec![1]; let r = v.iter().map(|a, b| a + b); }",
            "E0593")

    def test_closure_call_arity(self):
        self.inline_error(
            "fn main() { let f = |x: i64| x; let y = f(1, 2); }", "E0061")

    def test_closure_argument_type_mismatch(self):
        self.inline_error(
            "fn main() { let f = |x: i64| x; let y = f(true); }", "E0308")

    def test_adapters_need_an_iterator(self):
        self.inline_error(
            "fn main() { let v: Vec<i64> = vec![1]; let r = v.map(|x| x); }", "E0599")

    def test_for_pattern_must_match_element_type(self):
        self.inline_error(
            "fn main() { let v: Vec<i64> = vec![1]; for (a, b) in v.iter() { } }",
            "E0308")

    def run_source(self, src, *args):
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".rs", delete=False,
                                         encoding="utf-8") as f:
            f.write(src)
            path = f.name
        try:
            return run_cli("run", *args, path)
        finally:
            Path(path).unlink()

    def test_slicing_non_sliceable_type(self):
        self.inline_error("fn main() { let x = 1; let r = x[0..1]; }", "E0277")

    def test_slice_bound_must_be_usize(self):
        for bounds in ("true..2", "1u8..4u8", "0i64.."):
            with self.subTest(bounds=bounds):
                self.inline_error(
                    "fn main() { let v: Vec<i64> = vec![1]; let r = v[" + bounds + "]; }",
                    "E0277")

    def test_open_ended_range_outside_slicing(self):
        from rustinpeace.cli import _compile
        self.inline_error("fn main() { for i in 0.. { } }", "open-ended")
        # Open-ended ranges in general expression positions now compile cleanly as Iter<i64>.
        _compile("fn main() { let n = 3; let _r = ..n; }")

    def test_slice_out_of_bounds_panics(self):
        cases = [
            ("let v: Vec<i64> = vec![1, 2, 3]; let r = v[1..9];",
             "range end index 9 out of range for slice of length 3"),
            ("let v: Vec<i64> = vec![1, 2, 3]; let r = v[2..1];",
             "slice index starts at 2 but ends at 1"),
            ("let v: Vec<i64> = vec![1, 2, 3]; let r = v[5..];",
             "range start index 5 out of range for slice of length 3"),
            ("let v: Vec<i64> = vec![1, 2, 3]; let r = &v[..=3];",
             "range end index 3 out of range for slice of length 3"),
            ('let s = String::from("abc"); let r = &s[1..9];',
             "end byte index 9 is out of bounds for string of length 3"),
        ]
        for body, msg in cases:
            with self.subTest(msg=msg):
                r = self.run_source("fn main() { " + body + " }")
                self.assertEqual(r.returncode, 101, msg=r.stdout + r.stderr)
                self.assertIn("panicked", r.stderr)
                self.assertIn(msg, r.stderr)

    def test_negative_index_is_a_compile_error(self):
        r = self.run_source("fn main() { let v = vec![1, 2, 3]; let x = v[-1]; }")
        self.assertEqual(r.returncode, 1)
        self.assertIn("usize", r.stderr)

    def test_index_out_of_bounds_panics(self):
        cases = [
            ("let v: Vec<i64> = vec![1, 2, 3]; let x = v[3];",
             "index out of bounds: the len is 3 but the index is 3"),
            ("let mut v: Vec<i64> = vec![1, 2, 3]; v[5] = 0;",
             "index out of bounds: the len is 3 but the index is 5"),
        ]
        for body, msg in cases:
            with self.subTest(msg=msg):
                r = self.run_source("fn main() { " + body + " }")
                self.assertEqual(r.returncode, 101, msg=r.stdout + r.stderr)
                self.assertIn(msg, r.stderr)

    def test_generic_argument_types_must_match(self):
        self.inline_error(
            'fn pick<T>(a: T, b: T) {}\nfn main() { pick(1, "x"); }', "E0308")

    def test_generic_struct_fields_must_match(self):
        self.inline_error(
            'struct Pair<T> { first: T, second: T }\n'
            'fn main() { let p = Pair { first: 1, second: "x" }; }', "E0308")

    def test_generic_copy_bound_violation(self):
        self.inline_error(
            'fn dup<T: Copy>(x: T) -> (T, T) { (x, x) }\n'
            'fn main() { let s = String::from("a"); let p = dup(s); }', "E0277")
        from rustinpeace.cli import _compile
        from rustinpeace.diagnostics import CompileError
        src = ('fn dup<T: Copy>(x: T) -> (T, T) { (x, x) }\n'
               'fn main() { let s = String::from("a"); let p = dup(s); }')
        with self.assertRaises(CompileError) as ctx:
            _compile(src)
        self.assertIn("String: Copy", ctx.exception.title)

    def test_generic_method_copy_bound_violation(self):
        r = self.run_source(
            'struct Pair<T> { first: T }\n'
            'impl<T: Copy> Pair<T> { fn first(&self) -> T { self.first } }\n'
            'fn main() { let p: Pair<String> = Pair { first: String::from("a") }; '
            'let x = p.first(); }')
        self.assertEqual(r.returncode, 1)
        self.assertIn("String: Copy", r.stderr)
        self.assertIn("E0277", r.stderr)

    def test_generic_struct_bound_violation(self):
        self.inline_error(
            'struct Boxed<T: Copy> { value: T }\n'
            'fn main() { let b = Boxed { value: String::from("x") }; }', "E0277")

    def test_generic_unit_variant_needs_annotation(self):
        self.inline_error(
            'enum List<T> { Cons(T, Box<List<T>>), Nil }\n'
            'fn main() { let x = List::Nil; }', "E0282")

    def test_generic_fn_needs_annotation(self):
        self.inline_error(
            'fn make<T>() -> Vec<T> { Vec::new() }\n'
            'fn main() { let v = make(); }', "E0282")

    def test_unknown_bound(self):
        self.inline_error("fn f<T: Foo>(x: T) {}\nfn main() {}", "E0405")

    def test_operator_on_unconstrained_type_parameter(self):
        self.inline_error(
            "fn add<T>(a: T, b: T) -> T { a + b }\nfn main() {}", "E0369")
        self.inline_error(
            "fn gt<T>(a: T, b: T) -> bool { a > b }\nfn main() {}", "E0369")

    def test_bad_generic_impl_form(self):
        self.inline_error(
            'struct Pair<T> { first: T }\n'
            'impl Pair { fn first(&self) -> i64 { 1 } }\nfn main() {}',
            "must be written")

    def test_generic_methods(self):
        r = self.run_source(
            'struct P { x: i64 }\nimpl P { fn f<T>(&self) -> i64 { self.x } }\n'
            'fn main() { let p = P { x: 5 }; println!("{}", p.f::<i32>()); }')
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        self.assertEqual(r.stdout.strip(), "5")
        self.inline_error(
            'struct P<T>(T); impl<T> P<T> { fn f<T>(&self, t: T) {} } fn main() {}',
            "E0403")

    def test_generic_field_access_substitutes_type(self):
        self.inline_error(
            'struct Pair<T> { first: T }\n'
            'fn main() { let p: Pair<i64> = Pair { first: 1 }; let s: String = p.first; }',
            "E0308")

    def test_trait_bound_not_satisfied(self):
        self.inline_error(
            'trait Speak { fn speak(&self) -> i64; }\n'
            'struct Dog {}\n'
            'impl Speak for Dog { fn speak(&self) -> i64 { 1 } }\n'
            'struct Rock {}\n'
            'fn ask<T: Speak>(x: &T) -> i64 { x.speak() }\n'
            'fn main() { let r = Rock {}; ask(&r); }', "E0277")

    def test_trait_bound_not_satisfied_message(self):
        from rustinpeace.cli import _compile
        from rustinpeace.diagnostics import CompileError
        src = ('trait Speak { fn speak(&self) -> i64; }\n'
               'struct Rock {}\n'
               'fn ask<T: Speak>(x: &T) -> i64 { x.speak() }\n'
               'fn main() { let r = Rock {}; ask(&r); }')
        with self.assertRaises(CompileError) as ctx:
            _compile(src)
        self.assertEqual(ctx.exception.code, "E0277")
        self.assertIn("Rock: Speak", ctx.exception.title)

    def test_trait_bound_unknown_trait(self):
        self.inline_error("fn f<T: Nope>(x: T) {}\nfn main() {}", "E0405")

    def test_trait_impl_unknown_trait(self):
        self.inline_error(
            "struct Dog {}\nimpl Nope for Dog { fn f(&self) -> i64 { 1 } }\nfn main() {}",
            "E0405")

    def test_trait_missing_method(self):
        self.inline_error(
            'trait Speak { fn speak(&self) -> i64; fn loud(&self) -> i64; }\n'
            'struct Dog {}\n'
            'impl Speak for Dog { fn speak(&self) -> i64 { 1 } }\n'
            'fn main() {}', "E0046")

    def test_trait_extra_method(self):
        self.inline_error(
            'trait Speak { fn speak(&self) -> i64; }\n'
            'struct Dog {}\n'
            'impl Speak for Dog { fn speak(&self) -> i64 { 1 } fn wag(&self) -> i64 { 2 } }\n'
            'fn main() {}', "E0407")

    def test_trait_incompatible_signature(self):
        self.inline_error(
            'trait Speak { fn speak(&self, n: i64) -> i64; }\n'
            'struct Dog {}\n'
            'impl Speak for Dog { fn speak(&self, n: bool) -> i64 { 1 } }\n'
            'fn main() {}', "E0053")
        self.inline_error(
            'trait Speak { fn speak(&mut self) -> i64; }\n'
            'struct Dog {}\n'
            'impl Speak for Dog { fn speak(&self) -> i64 { 1 } }\n'
            'fn main() {}', "E0053")

    def test_trait_return_type_mismatch(self):
        self.inline_error(
            'trait Speak { fn speak(&self) -> i64; }\n'
            'struct Dog {}\n'
            'impl Speak for Dog { fn speak(&self) -> bool { true } }\n'
            'fn main() {}', "E0308")

    def test_trait_conflicting_impls(self):
        self.inline_error(
            'trait Speak { fn speak(&self) -> i64; }\n'
            'struct Dog {}\n'
            'impl Speak for Dog { fn speak(&self) -> i64 { 1 } }\n'
            'impl Speak for Dog { fn speak(&self) -> i64 { 2 } }\n'
            'fn main() {}', "E0119")

    def test_trait_ambiguous_methods(self):
        self.inline_error(
            'trait A { fn go(&self) -> i64; }\n'
            'trait B { fn go(&self) -> i64; }\n'
            'struct Dog {}\n'
            'impl A for Dog { fn go(&self) -> i64 { 1 } }\n'
            'impl B for Dog { fn go(&self) -> i64 { 2 } }\n'
            'fn main() { let d = Dog {}; d.go(); }', "E0034")

    def test_trait_mut_receiver_requires_mut(self):
        self.inline_error(
            'trait A { fn go(&mut self) -> i64; }\n'
            'struct Dog {}\n'
            'impl A for Dog { fn go(&mut self) -> i64 { 1 } }\n'
            'fn main() { let d = Dog {}; d.go(); }', "E0596")

    def test_trait_method_on_unconstrained_typevar(self):
        self.inline_error(
            "fn ask<T>(x: &T) -> i64 { x.speak() }\nfn main() {}", "E0599")

    def test_trait_bound_on_struct_literal(self):
        self.inline_error(
            'trait Area { fn area(&self) -> f64; }\n'
            'struct Rock {}\n'
            'struct Wrapper<T: Area> { inner: T }\n'
            'fn main() { let w = Wrapper { inner: Rock {} }; }', "E0277")

    def test_trait_unsupported_forms(self):
        from rustinpeace.cli import _compile
        self.inline_error(
            'trait A { fn go(&self) -> i64; }\n'
            'struct Boxed<T> { v: T }\n'
            'impl A for Boxed {}\nfn main() {}', "E0046")
        self.inline_error("trait A { fn go() -> i64; }\nfn main() {}", "without `self`")
        # default method bodies and supertraits are supported now (see parity 055)
        _compile(
            'trait Base { fn go(&self) -> i64 { 1 } }\n'
            'trait A: Base { fn twice(&self) -> i64 { self.go() * 2 } }\n'
            'struct S {}\nimpl Base for S {}\nimpl A for S {}\n'
            'fn main() { let s = S {}; println!("{}", s.twice()); }')
        _compile(
            'trait A { fn go(&self) -> i64; }\nstruct D<T> { v: T }\n'
            'impl<T> A for D<T> { fn go(&self) -> i64 { 1 } }\nfn main() {}')

    def test_derive_errors(self):
        self.inline_error('#[derive(Serialize)]\nstruct P { x: i64 }\nfn main() {}', "E0425")
        self.inline_error('#[foo(bar)]\nstruct P { x: i64 }\nfn main() {}',
                          "cannot find attribute")
        self.inline_error('#[derive(Debug)]\nfn main() {}', "structs and enums")
        self.inline_error(
            'struct P { x: i64 }\nfn main() { let p = P { x: 1 }; let q = p.clone(); }',
            "E0599")
        from rustinpeace.cli import _compile
        from rustinpeace.diagnostics import CompileError
        with self.assertRaises(CompileError) as ctx:
            _compile('struct P { x: i64 }\n'
                     'fn main() { let p = P { x: 1 }; let q = p.clone(); }')
        self.assertIn("#[derive(Clone)]", ctx.exception.help or "")

    def test_assert_macros(self):
        from rustinpeace.cli import _compile
        src = ('fn main() { assert!(1 + 1 == 2); assert_eq!(2 * 3, 6); '
               'assert_eq!(1 + 1, 2, "math works"); println!("ok"); }\n')
        py = _compile(src)
        self.assertIn("_rp_assert", py)
        r = self.run_source(src)
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        self.assertIn("ok", r.stdout)
        r = self.run_source('fn main() { assert_eq!(1 + 1, 3); }')
        self.assertEqual(r.returncode, 101)
        self.assertIn("assertion", r.stderr.lower())
        self.assertIn("left: 2", r.stderr)
        self.assertIn("right: 3", r.stderr)
        r = self.run_source('fn main() { assert!(1 > 2, "nope: {}", 5); }')
        self.assertEqual(r.returncode, 101)
        self.assertIn("nope: 5", r.stderr)

    def test_assert_macro_errors(self):
        self.inline_error('fn main() { assert!(1); }', "E0308")
        self.inline_error('fn main() { assert_eq!(1, true); }', "E0308")
        self.inline_error('fn main() { assert_eq!(1); }', "E0061")
        self.inline_error('fn main() { assert!(true, "{}", 1, 2); }', "positional argument")

    def test_use_and_mini_std(self):
        r = self.run_source(
            'use std::cmp::max;\n'
            'use std::cmp::min;\n'
            'fn main() {\n'
            '    println!("max = {}", max(3, 7));\n'
            '    println!("min = {}", min(3, 7));\n'
            '    let v: Vec<i64> = Vec::from(vec![1, 2, 3]);\n'
            '    println!("v = {:?}", v);\n'
            '}\n')
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        self.assertIn("max = 7", r.stdout)
        self.assertIn("min = 3", r.stdout)
        self.assertIn("v = [1, 2, 3]", r.stdout)
        r = self.run_source('fn main() { println!("{}", std::cmp::max(-2, 5)); }')
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        self.assertIn("5", r.stdout)

    def test_use_errors(self):
        self.inline_error('use std::cmp::nope;\nfn main() {}', "E0432")
        self.inline_error(
            'use std::cmp::max;\nfn main() { max(true, 1); }', "E0308")
        self.inline_error(
            'use std::cmp::max;\nfn main() { max(1); }', "E0061")
        self.inline_error(
            'fn main() { let v: Vec<i64> = Vec::from(5); }', "E0277")

    def test_multi_error_example(self):
        r = run_cli("check", "examples/multi_error.rs")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stderr.count("error[E0308]"), 3)
        self.assertIn("aborting due to 3 previous errors", r.stderr)
        self.assertIn("could not compile `multi_error`", r.stderr)

    def test_multiple_errors_reported(self):
        r = self.run_source(
            'fn a() -> i64 { let x: i64 = true; 1 }\n'
            'fn b() -> i64 { let y: bool = 1; 2 }\n'
            'fn main() {\n'
            '    let z: String = 3;\n'
            '}\n')
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stderr.count("mismatched types"), 3)
        self.assertIn("aborting due to 3 previous errors", r.stderr)

    def test_emit_tokens_and_ast(self):
        r = run_cli("--emit", "tokens", "examples/fib.rs")
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        self.assertIn("FN", r.stdout)
        self.assertIn("IDENT", r.stdout)
        r = run_cli("--emit", "ast", "examples/fib.rs")
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        self.assertIn("FnDecl", r.stdout)
        self.assertIn("Program", r.stdout)
        r = run_cli("--emit", "nope", "examples/fib.rs")
        self.assertNotEqual(r.returncode, 0)

    def test_run_with_O_flag(self):
        r = run_cli("run", "-O", "examples/fib.rs")
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        self.assertIn("fib(10) = 55", r.stdout)
        self.assertIn("-OO", r.stderr)

    def test_closure_type_inferred_from_function_param(self):
        from rustinpeace.cli import _compile
        src = (
            "fn apply(f: fn(i64) -> i64, x: i64) -> i64 { f(x) }\n"
            "fn main() { let y = apply(|x| x * 2 + 1, 5); println!(\"{}\", y); }\n"
        )
        py = _compile(src)
        self.assertIn("def _rp_closure", py)

    def test_modern_panic_format(self):
        r = self.run_source("fn main() { let x: Option<i64> = None; let y = x.unwrap(); }")
        self.assertEqual(r.returncode, 101, msg=r.stdout + r.stderr)
        self.assertIn("thread 'main' panicked at ", r.stderr)
        self.assertIn(".rs:1:", r.stderr)
        self.assertIn("called `Option::unwrap()` on a `None` value", r.stderr)
        self.assertIn("note: run with `RUST_BACKTRACE=1` environment variable to display a backtrace",
                      r.stderr)

        r = self.run_source("fn main() { panic!(); }")
        self.assertEqual(r.returncode, 101)
        self.assertIn("thread 'main' panicked at ", r.stderr)
        self.assertIn("explicit panic", r.stderr)

        r = self.run_source("fn main() { unreachable!(); }")
        self.assertEqual(r.returncode, 101)
        self.assertIn("internal error: entered unreachable code", r.stderr)

        r = self.run_source('fn main() { panic!("boom {}", 7); }')
        self.assertEqual(r.returncode, 101)
        self.assertIn("boom 7", r.stderr)

    def test_rust_backtrace_env(self):
        import os
        import tempfile
        src = "fn main() { panic!(\"trace me\"); }"
        with tempfile.NamedTemporaryFile("w", suffix=".rs", delete=False,
                                         encoding="utf-8") as f:
            f.write(src)
            path = f.name
        try:
            env = dict(os.environ)
            env["RUST_BACKTRACE"] = "1"
            r = run_cli("run", path, env=env)
        finally:
            Path(path).unlink()
        self.assertEqual(r.returncode, 101)
        self.assertIn("stack backtrace:", r.stderr)
        self.assertIn("rust_begin_unwind", r.stderr)
        self.assertNotIn("environment variable to display a backtrace", r.stderr)

    def test_i64_literal_range_and_overflow(self):
        # unsuffixed integer literals default to i32, exactly like rustc
        self.inline_error("fn main() { let x = 9223372036854775808; }",
                          "literal out of range for `i32`")
        self.inline_error("fn main() { let x = 2147483648; }",
                          "literal out of range for `i32`")
        self.inline_error("fn main() { let x = 9223372036854775808i64; }",
                          "literal out of range for `i64`")
        src = 'fn main() { let x = 9223372036854775807i64; println!("{}", x + 1); }'
        r = self.run_source(src)
        self.assertEqual(r.returncode, 101, msg=r.stdout + r.stderr)
        self.assertIn("attempt to add with overflow", r.stderr)
        self.assertIn("panicked at", r.stderr)
        r = self.run_source(src, "-O")
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        self.assertEqual(r.stdout.strip(), "-9223372036854775808")
        r = self.run_source("fn main() { let x = -9223372036854775808i64; println!(\"{}\", x); }")
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        self.assertEqual(r.stdout.strip(), "-9223372036854775808")
        r = self.run_source("fn main() { let x = 10000000000i64; println!(\"{}\", x * x); }")
        self.assertEqual(r.returncode, 101)
        self.assertIn("attempt to multiply with overflow", r.stderr)

    def test_cast_rules(self):
        self.inline_error("fn main() { let x = 5 as bool; }", "E0054")
        self.inline_error('fn main() { let x = "a" as i64; }', "E0605")
        r = self.run_source(
            "fn main() { let a = 3.9; let b = -3.9; let t = true; let c = 'A'; "
            'println!("{} {} {} {}", a as i64, b as i64, t as i64, c as i64); }')
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        self.assertEqual(r.stdout.strip(), "3 -3 1 65")

    def test_warnings_and_allow(self):
        from rustinpeace.cli import _compile_checked
        src = (
            "use std::cmp::min;\n"
            "fn helper() {}\n"
            "fn main() {\n"
            "    let boxed = 5;\n"
            "    let mut count = 1;\n"
            '    println!("{}", count);\n'
            "    return;\n"
            '    println!("never");\n'
            "}\n"
        )
        _py, warnings = _compile_checked(src)
        titles = [w.title for w in warnings]
        for needle in (
            "unused variable: `boxed`",
            "variable does not need to be mutable",
            "unused import: `std::cmp::min`",
            "function `helper` is never used",
            "unreachable statement",
        ):
            self.assertTrue(any(needle in t for t in titles), msg=(needle, titles))

        allowed = (
            "#[allow(unused)]\n"
            "fn main() {\n"
            "    let boxed = 5;\n"
            "    let mut count = 1;\n"
            '    println!("{}", count);\n'
            "}\n"
        )
        _py, warnings = _compile_checked(allowed)
        self.assertEqual([w.title for w in warnings], [])

        r = self.run_source("fn main() { let lonely = 1; }")
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        self.assertIn("warning: unused variable: `lonely`", r.stderr)
        self.assertIn("generated 1 warning", r.stderr)

    def test_matches_macro(self):
        self.inline_error("fn main() { let x = matches!(Some(1), Some(true)); }", "E0308")
        self.inline_error("fn main() { let x = matches!(1); }", "E0061")
        self.inline_error("fn main() { let x = matches!(); }", "E0061")
        r = self.run_source(
            "fn main() { let o: Option<i64> = Some(3); "
            'println!("{} {} {}", matches!(o, Some(_)), matches!(o, None), matches!(5, 1 | 5)); }')
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        self.assertEqual(r.stdout.strip(), "true false true")

    def test_assert_ne_assert_msg_and_eprintln(self):
        r = self.run_source(
            "fn main() { assert_ne!(3, 4); eprintln!(\"warn {}\", 7); "
            'eprint!("tail"); println!("ok"); }')
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        self.assertIn("ok", r.stdout)
        self.assertIn("warn 7", r.stderr)
        self.assertTrue(r.stderr.rstrip().endswith("tail"), msg=r.stderr)

        r = self.run_source("fn main() { assert_ne!(5, 5); }")
        self.assertEqual(r.returncode, 101)
        self.assertIn("assertion `left != right` failed", r.stderr)
        self.assertIn("left: 5", r.stderr)
        self.assertIn("right: 5", r.stderr)

        r = self.run_source('fn main() { assert!(1 == 2, "math is broken: {}", 1 + 1); }')
        self.assertEqual(r.returncode, 101)
        self.assertIn("assertion failed: math is broken: 2", r.stderr)

    def test_array_errors_and_runtime_bounds(self):
        self.inline_error("fn main() { let a = []; }", "E0282")
        self.inline_error("fn main() { let a: [i64; 2] = [1, 2, 3]; }", "E0308")
        self.inline_error("fn main() { let a: [i64; 2] = []; }", "E0308")
        self.inline_error('fn main() { let a = [String::from("x"); 2]; }', "E0277")
        self.inline_error("fn main() { let n = 2; let a = [0; n]; }", "E0435")
        self.inline_error("fn main() { let a = [1, 2]; a[0] = 5; }", "E0596")
        self.inline_error("fn main() { let a = [1, 2]; a.push(3); }", "E0599")
        r = self.run_source("fn main() { let a = [1, 2, 3]; let x = a[3]; }")
        self.assertEqual(r.returncode, 101)
        self.assertIn("index out of bounds: the len is 3 but the index is 3", r.stderr)
        r = self.run_source('fn main() { let a = [1, 2]; let mut s = 0; '
                            'for x in a { s = s + x; } println!("{}", s); }')
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        self.assertEqual(r.stdout.strip(), "3")

    def test_copy_derive(self):
        self.inline_error("#[derive(Copy)] struct S { s: String }\nfn main() {}",
                          "E0204")
        r = self.run_source(
            "#[derive(Copy, Clone, Debug, PartialEq)]\n"
            "struct P { x: i64 }\n"
            "fn main() { let a = P { x: 1 }; let b = a; "
            'println!("{} {:?} {}", a.x, b, a == b); }')
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        self.assertIn("1 P { x: 1 } true", r.stdout)

    def test_generic_attrs_and_assoc_types(self):
        src = (
            '#[doc = "returns seven"]\n'
            '#[inline]\n'
            'trait Getter {\n'
            '    type Output;\n'
            '    fn get(&self) -> Self::Output;\n'
            '}\n'
            'struct BoxNum { v: i64 }\n'
            'impl Getter for BoxNum {\n'
            '    type Output = i64;\n'
            '    fn get(&self) -> Self::Output { self.v }\n'
            '}\n'
            'fn main() {\n'
            '    let b = BoxNum { v: 7 };\n'
            '    println!("{}", b.get());\n'
            '}\n'
        )
        r = self.run_source(src)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "7")
        self.inline_error(
            '#[derive]\nstruct S { x: i64 }\nfn main() {}', "needs arguments")
        self.inline_error(
            'trait T { type A; fn f(&self); }\nstruct S {}\n'
            'impl T for S { type A = i64; type B = i64; fn f(&self) {} }\nfn main() {}',
            "E0437")
        self.inline_error(
            'trait T { type A; fn f(&self); }\nstruct S {}\n'
            'impl T for S { fn f(&self) {} }\nfn main() {}',
            "E0046")

    def test_char_debug_formatting(self):
        src = (
            "fn main() {\n"
            "    let c = 'a';\n"
            "    let nl = '\\n';\n"
            "    let q = '\\'';\n"
            '    println!("{:?}", c);\n'
            '    println!("{:?}", nl);\n'
            '    println!("{:?}", q);\n'
            '    println!("{:?}", Some(\'z\'));\n'
            '    let cs: Vec<char> = "hi".chars().collect();\n'
            '    println!("{:?}", cs);\n'
            '    println!("{:?}", (\'x\', 3));\n'
            '    println!("{}", c);\n'
            "}\n"
        )
        r = self.run_source(src)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout.splitlines(),
            ["'a'", "'\\n'", "'\\''", "Some('z')", "['h', 'i']", "('x', 3)", "a"],
        )

    def test_constructor_fn_items_and_from_iter(self):
        src = (
            "#[derive(Debug)]\n"
            "struct Meter(i64);\n"
            "#[derive(Debug)]\n"
            "enum Msg { Num(i64) }\n"
            "fn double(x: i64) -> i64 { x * 2 }\n"
            "fn main() {\n"
            "    let a: Vec<Option<i64>> = vec![1, 2].iter().map(|&x| x).map(Some).collect();\n"
            "    let b: Vec<i64> = vec![1, 2, 3].iter().map(|&x| x).map(double).collect();\n"
            "    let c: Vec<Meter> = vec![4, 5].iter().map(|&x| x).map(Meter).collect();\n"
            "    let d: Vec<Msg> = vec![6].iter().map(|&x| x).map(Msg::Num).collect();\n"
            '    let s = "abc".chars().collect::<String>();\n'
            '    println!("{:?}", a);\n'
            '    println!("{:?}", b);\n'
            '    println!("{:?}", c);\n'
            '    println!("{:?}", d);\n'
            '    println!("{}", s);\n'
            "}\n"
        )
        r = self.run_source(src)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout.splitlines(),
            ["[Some(1), Some(2)]", "[2, 4, 6]", "[Meter(4), Meter(5)]", "[Num(6)]", "abc"],
        )

    def test_vec_new_infer_var_unification(self):
        r = self.run_source(
            "fn main() {\n"
            "    let mut v = Vec::new();\n"
            "    v.push(10);\n"
            "    v.push(20);\n"
            '    println!("{:?}", v);\n'
            "}\n"
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "[10, 20]")
        self.inline_error(
            'fn main() { let mut v = Vec::new(); v.push(10); v.push("no"); }',
            "E0308")
        self.inline_error(
            "fn main() { let v = Vec::new(); }",
            "E0282")

    def test_i64_methods_and_hash_from_two_arrays(self):
        r = self.run_source(
            "fn main() {\n"
            "    let x: i64 = -42;\n"
            '    println!("{} {} {} {}", x.abs(), x.min(0), x.max(0), 2i64.pow(10));\n'
            "}\n"
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "42 -42 0 1024")
        import ast
        r2 = run_cli("run", str(ROOT / "corpus" / "rosettacode" / "hash-from-two-arrays.rs"))
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(ast.literal_eval(r2.stdout.strip()), {"a": 1, "b": 2, "c": 3})


class CliTest(unittest.TestCase):
    def test_version(self):
        r = run_cli("--version")
        self.assertEqual(r.returncode, 0)
        self.assertIn("blazingly slow", r.stdout)

    def test_explain(self):
        r = run_cli("explain", "E0382")
        self.assertEqual(r.returncode, 0)
        self.assertIn("moved", r.stdout)

    def test_build_creates_python_file(self):
        import tempfile
        with tempfile.TemporaryDirectory() as work:
            r = run_cli("build", "examples/fib.rs", cwd=work)
            self.assertEqual(r.returncode, 0, msg=r.stderr)
            out = Path(work) / "target" / "debug" / "fib.py"
            self.assertTrue(out.is_file())
            # the "binary" is just Python; it runs standalone
            run = subprocess.run([sys.executable, str(out)], capture_output=True,
                                 text=True, encoding="utf-8")
            self.assertEqual(run.returncode, 0)
            self.assertIn("fib(10) = 55", run.stdout)

    def test_check_ok(self):
        r = run_cli("check", "examples/fib.rs")
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        self.assertIn("Checking fib", r.stderr)

    def test_run_passes_extra_args(self):
        # Verify std::env::args() compiles and receives extra CLI arguments.
        import tempfile
        src = (
            "fn main() {\n"
            "    let args: Vec<String> = std::env::args().collect();\n"
            '    println!("count={} arg1={}", args.len(), args[1]);\n'
            "}\n"
        )
        with tempfile.NamedTemporaryFile("w", suffix=".rs", delete=False,
                                         encoding="utf-8") as f:
            f.write(src)
            path = f.name
        try:
            r = run_cli("run", path, "hello-world")
            self.assertEqual(r.returncode, 0, msg=r.stderr)
            self.assertIn("count=2 arg1=hello-world", r.stdout)
        finally:
            Path(path).unlink(missing_ok=True)

    def test_unsafe_disables_borrow_check(self):
        from rustinpeace.cli import _compile
        src = (
            "fn main() {\n"
            '    let s = String::from("hi");\n'
            "    let t = s;\n"
            "    unsafe {\n"
            "        let u = s;\n"
            '        println!("{} {}", u, t);\n'
            "    }\n"
            "}\n"
        )
        py = _compile(src)   # must not raise
        self.assertIn("def main", py)


if __name__ == "__main__":
    unittest.main()
