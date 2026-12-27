"""End-to-end reference, pattern storage, and enum replacement regressions."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from rustinpeace.compiler import check_source
from rustinpeace.diagnostics import CompileError


class ReceiverPatterns(unittest.TestCase):
    def assert_output(self, source, expected):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "receiver.py"
            for release in (False, True):
                with self.subTest(release=release):
                    compiled = check_source(source, release=release)
                    script.write_bytes(compiled.emit_python().encode("utf-8"))
                    args = [sys.executable, "-I", "-S"]
                    if release:
                        args.append("-OO")
                    result = subprocess.run([*args, str(script)], cwd=tmp,
                                            capture_output=True, timeout=15)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stderr, b"")
                    self.assertEqual(result.stdout.decode("utf-8").splitlines(), expected)

    def test_guarded_iterator_transitions_to_a_unit_variant(self):
        self.assert_output("""
            enum Countdown { Left(u8), Done }
            impl Iterator for Countdown {
                type Item = u8;
                fn next(&mut self) -> Option<u8> {
                    match *self {
                        Countdown::Left(ref mut n) if *n > 0 => {
                            *n -= 1;
                            Some(*n)
                        }
                        _ => { *self = Countdown::Done; None }
                    }
                }
            }
            fn main() {
                let mut it = Countdown::Left(3);
                println!("{:?}", it.next());
                for n in it { println!("{n}"); }
            }
        """, ["Some(2)", "1", "0"])

    def test_single_variant_binds_the_reborrowed_field(self):
        self.assert_output("""
            enum Cost { Price(i32) }
            impl Cost {
                fn bump(&mut self) {
                    let alias = &mut *self;
                    let Cost::Price(n) = alias;
                    *n += 3;
                }
                fn value(&self) -> i32 {
                    let &Cost::Price(n) = self;
                    n
                }
            }
            fn main() {
                let mut c = Cost::Price(40);
                c.bump();
                println!("{}", c.value());
            }
        """, ["43"])

    def test_replace_transfers_payload_and_assignment_drops_old_payload(self):
        self.assert_output("""
            struct Label(i32);
            impl Drop for Label {
                fn drop(&mut self) { println!("drop {}", self.0); }
            }
            enum Job { Idle, Run(Label) }
            fn pop(job: &mut Job) -> Job { std::mem::replace(job, Job::Idle) }
            fn main() {
                let mut job = Job::Run(Label(2));
                let old = pop(&mut job);
                println!("after");
                let alias = &mut job;
                *alias = Job::Run(Label(3));
                *alias = Job::Idle;
                println!("before drop");
                drop(old);
            }
        """, ["after", "drop 3", "before drop", "drop 2"])

    def test_iter_mut_closure_projects_writable_tuple_slots(self):
        self.assert_output("""
            fn main() {
                let mut pairs = vec![(1, 2), (3, 4)];
                pairs.iter_mut().for_each(|(x, y)| *x += *y);
                println!("{:?}", pairs);
            }
        """, ["[(3, 2), (7, 4)]"])

    def test_reference_patterns_preserve_multiple_layers(self):
        self.assert_output("""
            fn main() {
                let mut label: &str = "first";
                let ref mut slot = label;
                *slot = "second";
                let mut a = 10;
                let mut b = 90;
                let mut pair = (&mut a, &mut b);
                for (x, y) in [&mut pair] {
                    **x += 1;
                    **y += 1;
                }
                println!("{label} {a} {b}");
            }
        """, ["second 11 91"])

    def test_reference_predicate_waits_for_integer_inference(self):
        self.assert_output("""
            fn odd(x: i32) -> bool { x % 2 == 1 }
            fn main() {
                let values: Vec<i32> = (1..).filter(|&n| odd(n)).take(3).collect();
                println!("{values:?}");
            }
        """, ["[1, 3, 5]"])

    def test_replacing_a_borrowed_pointer_updates_the_owner(self):
        self.assert_output("""
            fn main() {
                let mut a = 10;
                let mut b = 90;
                let mut opt = Some(&mut a);
                if let Some(slot) = &mut opt {
                    *slot = &mut b;
                    **slot += 2;
                }
                println!("{a} {b}");
            }
        """, ["10 92"])

    def test_boundaries(self):
        for code, source in [
            ("E0005", """
                enum Flag { Value(bool) }
                fn main() { let Flag::Value(true) = Flag::Value(false); }
            """),
            ("E0594", """
                enum State { Idle, Busy }
                impl State { fn reset(&self) { *self = State::Idle; } }
                fn main() { State::Busy.reset(); }
            """),
            ("E0596", """
                enum State { Count(i32) }
                impl State {
                    fn bump(&self) {
                        let view = self;
                        match view { &State::Count(ref mut x) => *x += 1 }
                    }
                }
                fn main() { State::Count(1).bump(); }
            """),
            ("E0596", """
                fn main() {
                    let values = vec![1, 2];
                    for &ref mut n in values.iter() { *n += 2; }
                }
            """),
            ("E0596", """
                enum Num { V(i32) }
                fn main() {
                    let values = vec![Num::V(1)];
                    values.iter().for_each(|&Num::V(ref mut n)| *n += 1);
                }
            """),
            ("E0507", """
                enum Task { Name(String) }
                impl Task {
                    fn take(&mut self) -> String { match *self { Task::Name(s) => s } }
                }
                fn main() {}
            """),
        ]:
            with self.subTest(code=code), self.assertRaises(CompileError) as error:
                check_source(source)
            self.assertEqual(error.exception.code, code)
