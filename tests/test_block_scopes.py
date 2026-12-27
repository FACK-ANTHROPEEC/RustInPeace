"""Lexical item resolution through the public compiler and standalone code."""
import subprocess
import sys
import unittest

from rustinpeace import CompileError, check_source


class BlockScopes(unittest.TestCase):
    def output(self, source, expected, **options):
        checked = check_source(source, **options)
        script = checked.emit_python()
        run = subprocess.run([sys.executable, "-I", "-S", "-"], input=script,
                             text=True, capture_output=True, timeout=10)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(run.stdout.splitlines(), expected)
        return checked

    def rejected(self, source, code):
        with self.assertRaises(CompileError) as failure:
            check_source(source)
        self.assertEqual(failure.exception.code, code, failure.exception.title)
        self.assertIsNotNone(failure.exception.primary_span)

    def test_forward_aliases_rebind_and_restore(self):
        self.output("""
            use std::cmp::min as choose;
            fn main() {
                println!("{}", choose(4, 9));
                {
                    println!("{}", choose(4, 9));
                    use std::cmp::max as choose;
                    let apply = |x: i32| choose(4, x);
                    println!("{}", apply(11));
                    {
                        use std::cmp::min as choose;
                        println!("{}", choose(4, 9));
                    }
                    println!("{}", choose(6, 9));
                }
                println!("{}", choose(5, 9));
            }
        """, ["4", "9", "11", "4", "9", "5"])

    def test_module_paths_grouped_imports_and_forward_dependencies(self):
        self.output("""
            mod arithmetic {
                pub fn step(x: i32) -> i32 { x + 2 }
                pub mod nested {
                    pub fn value() -> i32 {
                        use api::step as extra;
                        use crate::arithmetic::{self as api, step};
                        use super::step as shifted;
                        extra(1) + shifted(2) + step(3) + api::step(4)
                    }
                }
            }
            fn main() { println!("{}", arithmetic::nested::value()); }
        """, ["18"])

    def test_local_types_impl_alias_and_constants(self):
        self.output("""
            fn main() {
                const WIDTH: usize = 3;
                type Row = [u8; WIDTH];
                struct Record { cells: Row }
                impl Record {
                    fn total(&self) -> u8 {
                        self.cells[0] + self.cells[1] + self.cells[2]
                    }
                }
                let cells: [u8; WIDTH] = [2, 5, 7];
                println!("{}", Record { cells }.total());
                {
                    const WIDTH: usize = 2;
                    struct Record(u32);
                    let short: [u32; WIDTH] = [8, 9];
                    println!("{}", Record(short[1]).0);
                }
                println!("{WIDTH}");
            }
        """, ["14", "9", "3"])

    def test_enum_imports_in_patterns_and_constructors(self):
        self.output("""
            fn main() {
                enum Action { Add(i32), Keep }
                use Action::{Add as Inc, Keep};
                fn apply(a: Action, n: i32) -> i32 {
                    match a { Inc(change) => n + change, Keep => n }
                }
                println!("{}", apply(Inc(2), apply(Keep, 40)));
                {
                    enum Other { Add, Keep }
                    use Other::*;
                    let value = Add;
                    println!("{}", match value { Add => 5, Keep => 6 });
                }
            }
        """, ["42", "5"])

    def test_items_are_recursive_but_do_not_capture(self):
        self.output("""
            fn main() {
                println!("{} {}", even(12), odd(11));
                fn even(x: i32) -> bool { x == 0 || odd(x - 1) }
                fn odd(x: i32) -> bool { x != 0 && even(x - 1) }
            }
        """, ["true true"])
        self.rejected("fn main(){ let x=4; fn g()->i32{x} }", "E0434")
        self.rejected("fn main(){ fn g()->i32{x} let x=4; }", "E0425")
        self.rejected("fn main(){ let x=4; const N:i32=x; }", "E0435")

    def test_values_and_items_shadow_by_lexical_depth(self):
        self.output("""
            fn main() {
                let adjust = |n: i32| n + 3;
                {
                    fn adjust(n: i32) -> i32 { n * 2 }
                    println!("{}", adjust(5));
                    let adjust = |n: i32| n - 1;
                    println!("{}", adjust(5));
                }
                println!("{}", adjust(5));
            }
        """, ["10", "4", "8"])
        self.rejected("fn main(){use std::cmp::max; let max=3; max(1,2);}", "E0618")

    def test_qualified_function_identity_survives_a_name_collision(self):
        self.output("""
            fn step(x: i32) -> i32 { x + 2 }
            fn main() {
                let step = |x: i32| x * 3;
                use crate::step as original;
                let saved: fn(i32) -> i32 = original;
                println!("{} {} {} {}", step(5), original(5), crate::step(5), saved(5));
                {
                    use crate::step;
                    println!("{}", step(4));
                }
                println!("{}", step(4));
            }
        """, ["15 7 7 7", "6", "12"])

    def test_type_parameters_can_shadow_non_prelude_types(self):
        self.output("""
            fn main() {
                fn identity<Path>(v: Path) -> Path { let x: Path = v; x }
                struct File { id: u32 }
                let f: File = identity(File { id: 73 });
                println!("{}", f.id);
            }
        """, ["73"])

    def test_traits_are_scoped_and_inherited_by_nested_functions(self):
        self.output("""
            fn main() {
                use std::fmt::Write as _;
                fn build(num: i32) -> String {
                    let mut text = String::new();
                    write!(&mut text, "item {}", num).unwrap();
                    text
                }
                println!("{}", build(3));
            }
        """, ["item 3"])
        self.rejected("""
            fn main() {
                { use std::fmt::Write; }
                let mut text = String::new();
                write!(&mut text, "out").unwrap();
            }
        """, "E0599")

    def test_cfg_and_unused_imports_have_local_origins(self):
        source = """
            fn main() {
                #[cfg(feature = "high")] use std::cmp::max as pick;
                #[cfg(not(feature = "high"))] use std::cmp::min as pick;
                #[cfg(feature = "missing")] use unavailable::item;
                { use std::cmp::min as pick; }
                #[allow(unused_imports)] use std::mem::swap;
                println!("{}", pick(8, 9));
            }
        """
        for features, expected in [((), ["8"]), (("high",), ["9"])]:
            result = self.output(source, expected, features=features)
            self.assertEqual([w.span.line for w in result.warnings], [6])

    def test_explicit_and_glob_imports_in_type_and_value_positions(self):
        self.output("""
            fn main() {
                use std::collections::{self as c, HashMap as Table};
                let mut t: Table<i32, i32> = c::HashMap::new();
                t.insert(3, 7);
                { use std::collections::*;
                  let mut s: HashSet<i32> = HashSet::new();
                  s.insert(7); println!("{} {}", t.len(), s.len());
                }
            }
        """, ["1 1"])

    def test_isolation_and_visibility(self):
        for source, code in [
            ("fn main(){ {use std::cmp::max as select;} select(2,3); }", "E0425"),
            ("fn main(){ {use std::collections::HashMap;} HashMap::<i32,i32>::new(); }", "E0433"),
            ("fn main(){ {use std::path::PathBuf;} let _x: PathBuf = Default::default(); }", "E0412"),
            ("fn main(){ {fn helper(){}} helper(); }", "E0425"),
            ("fn main(){ {enum Local{A}} let _=Local::A; }", "E0425"),
            ("fn main(){use std::missing::name;}", "E0432"),
            ("fn main(){use std::cmp::{min as f,max as f};}", "E0252"),
            ("fn main(){fn f(){} use std::cmp::max as f;}", "E0255"),
            ("fn main(){fn f(){} fn f(){}}", "E0428"),
            ("mod m { fn private(){} } fn main(){use m::private;}", "E0603"),
        ]:
            with self.subTest(source=source):
                self.rejected(source, code)
