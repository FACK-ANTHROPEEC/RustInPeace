"""Observe ownership and side effects through the standalone backend."""
import subprocess
import sys
import unittest

from rustinpeace import check_source


TRACE = """
#[derive(PartialEq)]
struct Trace(i32);
impl Drop for Trace {
    fn drop(&mut self) { println!("d{}", self.0); }
}
"""


class IteratorDropTests(unittest.TestCase):
    def assert_trace(self, body, expected, prelude=""):
        source = TRACE + prelude + "fn main() {\n" + body + "\n}"
        for release in (False, True):
            with self.subTest(release=release):
                program = check_source(source, release=release).emit_python()
                run = subprocess.run([sys.executable, "-I", "-S", "-"], text=True,
                                     input=program, capture_output=True, timeout=10)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertEqual(run.stdout.splitlines(), expected.split())

    def test_question_mark_while_evaluating_adapter_argument(self):
        self.assert_trace("""
            println!("empty{}", run().is_none());
        """, "d1 d2 d3 emptytrue", """
            fn empty() -> Option<usize> { None }
            fn run() -> Option<usize> {
                let xs = vec![Trace(1), Trace(2), Trace(3)];
                let n = xs.into_iter().take(empty()?).count();
                Some(n)
            }
        """)

    def test_discarded_and_borrowed_items(self):
        self.assert_trace("""
            let v = vec![Trace(1), Trace(2), Trace(3)];
            for x in v.iter().take(1) { println!("borrow{}", x.0); }
            for _ in v.into_iter().skip(1) {
                println!("body");
                break;
            }
            println!("done");
        """, "borrow1 d1 body d2 d3 done")

    def test_step_by_last(self):
        self.assert_trace("""
            let v = vec![Trace(1), Trace(2), Trace(3), Trace(4)];
            let last = v.into_iter().step_by(2).last().unwrap();
            println!("last{}", last.0);
        """, "d2 d1 d4 last3 d3")

    def test_while_predicates(self):
        self.assert_trace("""
            let v = vec![Trace(1), Trace(2), Trace(3), Trace(4)];
            let got = v.into_iter().skip_while(|x| x.0 < 2)
                .take_while(|x| x.0 < 3).last().unwrap();
            println!("got{}", got.0);
        """, "d1 d3 d4 got2 d2")

    def test_custom_iterator_drops_owned_fields_without_polling_again(self):
        self.assert_trace("""
            let g = Gen { i: 0, owner: Trace(1) };
            for i in g.take(1) { println!("yield{}", i); }
            println!("done");
        """, "yield1 gen1 d1 done", """
            struct Gen { i: i32, owner: Trace }
            impl Iterator for Gen {
                type Item = i32;
                fn next(&mut self) -> Option<i32> {
                    self.i += 1;
                    Some(self.i)
                }
            }
            impl Drop for Gen {
                fn drop(&mut self) { println!("gen{}", self.i); }
            }
        """)

    def test_scan_state_outlives_source(self):
        self.assert_trace("""
            let v = vec![Trace(1), Trace(2), Trace(3)];
            let n = v.into_iter().scan(Trace(4), |state, x| {
                state.0 += x.0;
                Some(state.0)
            }).take(1).count();
            println!("n{}", n);
        """, "d1 d2 d3 d5 n1")

    def test_iterator_equality_drops_both_tails(self):
        self.assert_trace("""
            let left = vec![Trace(1), Trace(2)];
            let right = vec![Trace(3), Trace(4)];
            println!("eq{}", left.into_iter().eq(right));
        """, "d3 d1 d4 d2 eqfalse")

    def test_iterator_equality_skips_map_when_lengths_differ(self):
        self.assert_trace("""
            let left = vec![Trace(1), Trace(2), Trace(3)];
            let right = vec![Trace(4), Trace(5)];
            let same = left.into_iter().map(|x| {
                println!("unexpected{}", x.0);
                x
            }).eq(right);
            println!("eq{}", same);
        """, "d4 d5 d1 d2 d3 eqfalse")

    def test_chain_borrows_second_cursor(self):
        self.assert_trace("""
            let a = vec![Trace(1), Trace(2), Trace(3)];
            let mut b = vec![Trace(4), Trace(5)].into_iter();
            let n = a.into_iter().chain(b.by_ref()).take(1).count();
            println!("n{}", n);
            drop(b);
        """, "d1 d2 d3 n1 d4 d5")

    def test_zip_drops_result_error_when_creating_iterator(self):
        self.assert_trace("""
            let v = vec![Trace(1), Trace(2), Trace(3)];
            let b: Result<Trace, Trace> = Err(Trace(4));
            let n = v.into_iter().zip(b).count();
            println!("n{}", n);
        """, "d4 d1 d2 d3 n0")

    def test_borrowed_iterator_still_available_after_short_circuit(self):
        self.assert_trace("""
            let mut it = vec![Trace(1), Trace(2), Trace(3)].into_iter();
            println!("any{}", it.any(|x| x.0 == 1));
            println!("left{}", it.count());
        """, "d1 anytrue d2 d3 left2")

    def test_zip_drops_unpaired_item(self):
        self.assert_trace("""
            let left = vec![Trace(1), Trace(2), Trace(3)];
            let right = vec![Trace(4)];
            for (x, y) in left.into_iter().zip(right) {
                println!("pair{}{}", x.0, y.0);
            }
            println!("done");
        """, "pair14 d4 d1 d2 d3 done")

    def test_flat_map_does_not_create_unused_inner_iterators(self):
        self.assert_trace("""
            let n = (0..3).flat_map(|x| vec![Trace(2*x), Trace(2*x+1)])
                .take(1).count();
            println!("n{}", n);
        """, "d0 d1 n1")

    def test_closure_pattern_keeps_unbound_fields(self):
        self.assert_trace("""
            let v = vec![(Trace(1), Trace(2)), (Trace(3), Trace(4))];
            let n = v.into_iter().map(|(x, _)| x.0).take(1).count();
            println!("n{}", n);
        """, "d1 d2 d3 d4 n1")

    def test_boolean_condition_and_pattern_scrutinee_have_distinct_lifetimes(self):
        self.assert_trace("""
            let v = vec![Trace(1), Trace(2), Trace(3)];
            if v.into_iter().any(|x| x.0 == 1) { println!("yes"); }
            let w = vec![Trace(4), Trace(5), Trace(6)];
            if let Some(t) = w.into_iter().next() { println!("got{}", t.0); }
            println!("done");
        """, "d1 d2 d3 yes got4 d4 d5 d6 done")
