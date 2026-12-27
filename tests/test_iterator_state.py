"""Exercise Rust's poll, lookahead, and cursor ownership contracts.

Expected traces also serve as offline checks. When rustc is installed run
the very same input through the reference implementation.
"""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from rustinpeace import CompileError, compile_source


class IteratorStateTests(unittest.TestCase):
    def assert_trace(self, source, expected):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            if shutil.which("rustc"):
                reference = root / "reference.exe"
                (root / "main.rs").write_text(source, encoding="utf8")
                build = subprocess.run(["rustc", "--edition=2021", "main.rs", "-o", str(reference)],
                                       cwd=root, capture_output=True, timeout=60)
                self.assertEqual(build.returncode, 0, build.stderr)
                result = subprocess.run([str(reference)], cwd=root, capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.decode().splitlines(), expected)
            for release in (False, True):
                with self.subTest(release=release):
                    script = compile_source(source, release=release)
                    result = subprocess.run([sys.executable, "-I", "-S", "-"], input=script.encode(),
                                            cwd=root, capture_output=True, timeout=10)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout.decode().splitlines(), expected)

    def test_typed_cursor_and_conditional_consumption(self):
        self.assert_trace("""
            use std::iter::Peekable;
            use std::vec::IntoIter;
            fn bump(cursor: &mut Peekable<IntoIter<i32>>) {
                if let Some(value) = cursor.peek_mut() { *value += 10; }
            }
            fn main() {
                let mut cursor = vec![1, 2, 3].into_iter().peekable();
                println!("{:?}", cursor.peek());
                bump(&mut cursor);
                println!("{:?}", cursor.next_if(|x| *x < 10));
                println!("{:?}", cursor.next_if_eq(&11));
                println!("{:?}", cursor.next_if_eq(&10));
                println!("{:?}", cursor.by_ref().take(1).collect::<Vec<_>>());
                for x in cursor { println!("{}", x); }
            }
        """, ["Some(1)", "None", "Some(11)", "None", "[2]", "3"])

    def test_lookahead_distinguishes_empty_slot_gap_and_none_item(self):
        self.assert_trace("""
            struct Pulse { i: i32 }
            impl Iterator for Pulse {
                type Item = Option<i32>;
                fn next(&mut self) -> Option<Option<i32>> {
                    self.i += 1;
                    println!("poll{}", self.i);
                    if self.i == 1 { None }
                    else if self.i == 2 { Some(None) }
                    else { Some(Some(self.i)) }
                }
            }
            fn main() {
                let mut p = Pulse { i: 0 }.peekable();
                println!("{:?}", p.peek());
                println!("{:?}", p.peek());
                println!("{:?}", p.next_if(|x| x.is_some()));
                println!("{:?}", p.next());
                println!("{:?}", p.next_if(|x| x.is_some()));
                println!("{:?}", p.peek());
                println!("{:?}", p.next());
                println!("{:?}", p.next());
            }
        """, ["poll1", "None", "None", "None", "None", "poll2", "None", "Some(None)",
              "Some(None)", "poll3", "Some(Some(3))"])

    def test_resumption_after_none_and_explicit_fusion(self):
        self.assert_trace("""
            fn main() {
                let mut cursor = (1..=4).scan(0, |acc, x| {
                    *acc += x;
                    if x == 2 { None } else { Some(*acc) }
                }).inspect(|x| println!("seen{}", x));
                for _ in 0..5 { println!("{:?}", cursor.next()); }
                let mut source = 0..6;
                let mut part = source.by_ref().map_while(|x| {
                    if x == 2 { None } else { Some(x) }
                }).fuse();
                for _ in 0..4 { println!("{:?}", part.next()); }
                println!("{:?}", source.next());
            }
        """, ["seen1", "Some(1)", "None", "seen6", "Some(6)", "seen10", "Some(10)",
              "None", "Some(0)", "Some(1)", "None", "None", "Some(3)"])

    def test_backward_polling_preserves_cached_front_and_orientation(self):
        self.assert_trace("""
            fn main() {
                let mut p = (1..=5).inspect(|x| println!("poll{}", x)).peekable();
                println!("{:?}", p.peek());
                println!("{:?}", p.by_ref().rev().next());
                println!("{:?}", p.next());
                println!("{:?}", p.by_ref().rev().take(2).collect::<Vec<_>>());
                println!("{:?}", p.next());
                println!("{:?}", p.next());
            }
        """, ["poll1", "Some(1)", "poll5", "Some(5)", "Some(1)", "poll4", "poll3",
              "[4, 3]", "poll2", "Some(2)", "None"])

    def test_buffer_drops_after_source_without_extra_polls(self):
        self.assert_trace("""
            struct Trace(i32);
            impl Drop for Trace { fn drop(&mut self) { println!("d{}", self.0); } }
            fn main() {
                let mut p = vec![Trace(1), Trace(2), Trace(3)].into_iter()
                    .inspect(|x| println!("poll{}", x.0)).peekable();
                println!("x{}", p.peek().unwrap().0);
                println!("{:?}", p.next_if(|x| x.0 > 2).is_some());
                drop(p);
                println!("end");
            }
        """, ["poll1", "x1", "false", "d2", "d3", "d1", "end"])

    def test_bounds_propagate_without_polling(self):
        self.assert_trace(r"""
            fn main() {
                let mut p = (0..10).skip(2).step_by(2)
                    .inspect(|x| println!("poll{}", x)).peekable();
                println!("{:?}", p.size_hint());
                println!("{:?}", p.peek());
                println!("{:?}", p.size_hint());
                println!("{:?}", p.next());
                println!("{:?}", p.size_hint());
                let q = (1..).take(6).chain(0..2).zip(1..14);
                println!("{:?}", q.size_hint());
                println!("{:?}", "h\u{1ce}o".chars().size_hint());
                println!("{:?}", (0..9).filter(|x| *x > 2).take(4).size_hint());
            }
        """, ["(4, Some(4))", "poll2", "Some(2)", "(4, Some(4))", "Some(2)",
              "(3, Some(3))", "(8, Some(8))", "(1, Some(4))", "(0, Some(4))"])

    def test_reject_bad_receivers_predicates_and_aliases(self):
        for body, code in [
            ("let p = (0..3).peekable(); p.peek();", "E0596"),
            ("let mut p = 0..3; p.peek();", "E0599"),
            ("let mut p = (0..3).peekable().fuse(); p.peek();", "E0599"),
            ("let mut p = (0..3).peekable(); p.next_if(|x| *x);", "E0308"),
            ("let mut p = (0..3).peekable(); p.next_if(|x: i32| x > 0);", "E0308"),
            ("let mut p = (0..3).peekable(); p.next_if_eq(1);", "E0308"),
            ("let mut p = (0..3).peekable(); p.next_if_eq(&false);", "E0308"),
            ("let mut p = (0..3).peekable(); p.next_if(|_| p.next().is_some());", "E0499"),
            ("let mut p = (0..3).peekable(); let a = p.peek(); p.next(); drop(a);", "E0499"),
            ("let mut p = (0..3).peekable(); let a = p.peek_mut().unwrap(); p.next(); *a = 2;", "E0499"),
            ("let p = (0..3).peekable(); let _q = p.map(|x| x); p.size_hint();", "E0382"),
            ("let _ = (0..3).map_while(|x| x > 1);", "E0308"),
        ]:
            with self.subTest(body=body):
                with self.assertRaises(CompileError) as failure:
                    compile_source("fn main() { " + body + " }")
                self.assertEqual(failure.exception.code, code)
