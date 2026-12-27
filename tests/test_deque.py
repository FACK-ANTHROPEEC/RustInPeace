"""Public compiler and isolated-script checks for std::collections::VecDeque."""
import random
import subprocess
import sys
import unittest

from rustinpeace import CompileError, check_source, compile_source


def program(body, items=""):
    return "use std::collections::VecDeque; " + items + " fn main() {\n" + body + "\n}"


class DequeTests(unittest.TestCase):
    def run_program(self, body, expected, *, release=False, items=""):
        script = compile_source(program(body, items), release=release)
        result = subprocess.run([sys.executable, "-I", "-S", "-"], input=script.encode(),
                                capture_output=True, timeout=10)
        self.assertEqual((result.returncode, result.stderr), (0, b""))
        self.assertEqual(result.stdout.decode().splitlines(), expected)

    def test_sequence_model(self):
        # Use a plain list as an independent oracle, checking every mutation.
        rng = random.Random(19113)
        model, expected = [], []
        statements = ["let mut q = VecDeque::<i32>::new();"]
        for _ in range(80):
            op = rng.choice(("push_front", "push_back", "insert", "pop_front", "pop_back",
                             "remove", "swap_remove_front", "swap_remove_back", "rotate_left"))
            value = rng.randint(-50, 50)
            index = rng.randrange(len(model) + 1)
            if op in ("push_front", "push_back"):
                model.insert(0 if op == "push_front" else len(model), value)
                statements.append(f"q.{op}({value});")
            elif op == "insert":
                model.insert(index, value)
                statements.append(f"q.insert({index}, {value});")
            elif op == "rotate_left":
                model = model[index:] + model[:index]
                statements.append(f"q.rotate_left({index});")
            else:
                args = str(index) if not op.startswith("pop") else ""
                statements.append('println!("{{:?}}", q.{}({}));'.format(op, args))
                if op.startswith("pop"):
                    index = (0 if op == "pop_front" else len(model) - 1)
                if not 0 <= index < len(model):
                    expected.append("None")
                else:
                    if op.startswith("swap_remove"):
                        end = 0 if op.endswith("front") else len(model) - 1
                        model[index], model[end] = model[end], model[index]
                        index = end
                    expected.append(f"Some({model.pop(index)})")
            statements.append('println!("{q:?}");')
            expected.append(str(model))
        self.run_program("\n".join(statements), expected)

    def test_queue_in_struct_and_map(self):
        self.run_program("""
            let mut queue: Work = Default::default();
            queue.jobs.push_back(String::from("job"));
            queue.jobs.front_mut().unwrap().push_str("-1");
            let mut jobs = std::mem::take(&mut queue.jobs);
            println!("{:?} {:?}", queue.jobs, jobs);
            let snapshot = jobs.clone();
            let mut lookup = std::collections::HashMap::new();
            lookup.insert(snapshot, 5);
            println!("{:?}", lookup.get(&jobs));
            jobs.back_mut().unwrap().push('!');
            println!("{:?}", lookup.get(&jobs));
        """, ['[] ["job-1"]', "Some(5)", "None"],
                         items="#[derive(Default)] struct Work { jobs: VecDeque<String> }")

    def test_views_modify_slots_and_stop_borrowing(self):
        self.run_program("""
            let mut q: VecDeque<u16> = (1..5).collect();
            *q.get_mut(1).unwrap() *= 5;
            let old = q.front().copied();
            q.push_front(0);
            for n in q.iter_mut() { *n += 1; }
            for n in (&mut q).into_iter() { *n *= 2; }
            let view = q.make_contiguous();
            view.sort();
            q.push_back(7);
            println!("{old:?} {q:?}");
        """, ["Some(1) [2, 4, 8, 10, 22, 7]"])

    def test_preserve_element_width_in_release(self):
        self.run_program("""
            let mut q = VecDeque::new();
            q.push_back(255);
            q.push_front(1u8);
            q[1] += q[0];
            println!("{q:?}");
            let mut more = VecDeque::new();
            more.push_back(3);
            let n: i64 = more.pop_front().unwrap();
            println!("{n}");
        """, ["[1, 0]", "3"], release=True)

    def test_drain_and_default_with_empty_ranges(self):
        self.run_program("""
            let mut q = VecDeque::<i32>::default();
            q.extend([1, 2, 3, 4, 5]);
            let empty: VecDeque<_> = q.drain(1..1).collect();
            let tail: VecDeque<_> = q.drain(3..).collect();
            let first: Vec<_> = q.drain(..=0).collect();
            assert_eq!(q, [2, 3]);
            assert_eq!(q, vec![2, 3]);
            println!("{first:?} {q:?} {tail:?} {empty:?}");
            q.clear();
            println!("{:?}", q.pop_front());
        """, ["[1] [2, 3] [4, 5] []", "None"])

    def test_sequence_splits_transfer_elements(self):
        self.run_program("""
            let mut v = vec![1, 2, 3, 4];
            let tail = v.split_off(2);
            let mut q = VecDeque::from(tail);
            q.push_front(v.pop().unwrap());
            let mut tail = q.split_off(0);
            q.append(&mut tail);
            let front = Vec::from(q);
            println!("{v:?} {front:?} {tail:?}");
        """, ["[1] [2, 3, 4] []"])

    def test_two_phase_borrow(self):
        self.run_program("""
            let mut q = VecDeque::from([5usize]);
            q.push_front(q.len());
            let mut v = Vec::new();
            v.push(v.len());
            println!("{q:?} {v:?}");
        """, ["[1, 5] [0]"])

    def test_local_constructor_shadows_library(self):
        for method in ("new", "from"):
            with self.subTest(method=method):
                script = compile_source(f"""
                    struct VecDeque(i32);
                    impl VecDeque {{
                        fn {method}(x: i32) -> Self {{ VecDeque(x) }}
                    }}
                    fn main() {{
                        let local = VecDeque::{method}(42);
                        println!("{{}}", local.0);
                    }}
                """)
                output = subprocess.check_output([sys.executable, "-I", "-S", "-"],
                                                 input=script.encode(), timeout=10)
                self.assertEqual(output.splitlines(), [b"42"])

    def test_bounded_range_and_from_iter(self):
        self.run_program("""
            let mut q: VecDeque<u64> = VecDeque::from_iter(1..8);
            let before = Vec::from_iter(q.range(1..4).copied());
            for n in q.range_mut(2..=4) { *n += 100; }
            let rest: VecDeque<_> = q.range(5..).copied().collect();
            println!("{before:?} {q:?} {rest:?}");
        """, ["[2, 3, 4] [1, 2, 103, 104, 105, 6, 7] [6, 7]"])

    def test_inferred_view_and_last_use(self):
        self.run_program("""
            let mut q = VecDeque::default();
            q.push_back(2);
            q[0] += 3;
            for n in &mut q { *n *= 2; }
            let mut x = 20;
            let mut refs = VecDeque::new();
            refs.push_back(&x);
            println!("{q:?} {refs:?}");
            x += 1;
            println!("{x}");
        """, ["[10] [20]", "21"])

    def test_diagnostics(self):
        for body, code in [
            ("let q = VecDeque::new();", "E0282"),
            ('let mut q = VecDeque::new(); {let x = 2; q.push_back(&x);} println!("{q:?}");', "E0597"),
            ('let mut x = 0; let mut v = Vec::new(); v.push(&x); x = 2; println!("{v:?}");', "E0506"),
            ('let mut x = 0; let mut q = VecDeque::new(); let mut t = VecDeque::from([&x]); '
             'q.append(&mut t); x = 1; println!("{q:?}");', "E0506"),
            ('let mut q = VecDeque::from([1, 2]); let r = q.range(..); '
             'q.pop_front(); drop(r);', "E0502"),
            ("let q = VecDeque::from([1]); q.push_back(2);", "E0596"),
            ("let mut q = VecDeque::<u8>::new(); q.push_back(2u16);", "E0308"),
            ("let mut q = VecDeque::<u8>::new(); q.insert(0, &1);", "E0308"),
            ("let mut q = VecDeque::from([1]); q.get(1..);", "E0308"),
            ("let q = VecDeque::from(&[1, 2]);", "E0277"),
            ("let q = VecDeque::from([1]); let a = &q[..];", "E0308"),
            ("let mut q = VecDeque::from([1]); q.sort();", "E0599"),
            ("let mut q = VecDeque::from([1]); q.push(2);", "E0599"),
            ("let mut v = vec![1]; v.push_front(2);", "E0599"),
            ("let mut q = VecDeque::from([1]); q.extend(q.iter().copied());", "E0502"),
            ("let mut q = VecDeque::from([1]); q.push_back(q.pop_front().unwrap());", "E0499"),
            ('let mut q = VecDeque::from([1]); let r = q.back_mut(); '
             'q.clear(); println!("{:?}", r);', "E0499"),
            ('let mut q = VecDeque::from([1]); let iter = q.drain(..); '
             'q.clear(); drop(iter);', "E0499"),
            ('let q = VecDeque::from([1]); let _v = Vec::from(q); println!("{q:?}");', "E0382"),
            ('let q = VecDeque::from([String::from("x")]); let a = q[0];', "E0507"),
        ]:
            with self.subTest(body=body):
                with self.assertRaises(CompileError) as caught:
                    check_source(program(body))
                self.assertEqual(caught.exception.code, code, body)
