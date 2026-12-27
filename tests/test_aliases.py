"""Type aliases should disappear before type checking and runtime emission."""
import unittest

from rustinpeace.compiler import check_source, compile_source
from rustinpeace.diagnostics import CompileError
from rustinpeace.inspection import inspect_hir


class AliasTests(unittest.TestCase):
    def test_namespaces_and_shadowing(self):
        result = check_source("""
type T = u64;
fn T() -> bool { true }
fn id<T>(v: T) -> T { v }
fn main() {
    let num: T = 100;
    assert!(id(T()));
    println!("{num}");
}
""")
        info = inspect_hir(result)
        self.assertEqual(info["aliases"], {"T": "u64"})
        self.assertEqual(info["functions"]["id"]["return"], "T")
        self.assertIn("def T(", result.emit_python())

    def test_nested_substitution_and_lengths(self):
        result = check_source("""
const N: usize = 3;
type Map<T> = fn(T) -> T;
type Block<T> = [Option<T>; N+1];
type Row<V> = (Map<V>, Block<V>);
pub fn same(x: Row<i32>) -> Row<i32> { x }
""", require_main=False)
        self.assertEqual(result.hir.fns["same"].ret, "(fn(i32)->i32,[Option<i32>;4])")
        self.assertNotIn("Row", result.emit_python())

    def test_excessive_expansion_has_diagnostic(self):
        aliases = ["type Leaf = u8;", "type Pair<T> = (T, T);"]
        last = "Leaf"
        for i in range(32):
            aliases.append(f"type T{i} = Pair<{last}>;")
            last = f"T{i}"
        with self.assertRaisesRegex(CompileError, "excessively large"):
            check_source("\n".join(aliases), require_main=False)

    def test_invalid_even_when_unused(self):
        for decl, code in [
            ("type X = Box<X>;", "E0391"),
            ("type X<T,T> = (T,T);", "E0403"),
            ("type X = &i32;", "E0106"),
            ("type X<'a> = &'b i32;", "E0261"),
            ("type X = Missing;", "E0425"),
            ("type X = _;", "E0121"),
            ("type X = u32; enum X { Unit }", "E0428"),
        ]:
            with self.subTest(decl=decl), self.assertRaises(CompileError) as error:
                check_source(decl, require_main=False)
            self.assertEqual(error.exception.code, code)

    def test_record_and_closure_bounds(self):
        compile_source("""
type Id = u64;
type Record = Thing<Id>;
struct Thing<T> { n: T }
fn build<F: Fn(Id) -> Id>(n: Id, f: F) -> Record { Record { n: f(n) } }
fn main() { let Record { n } = build(3, |x| x + 1); println!("{n}"); }
""")

    def test_integer_cast_inference_including_constants(self):
        for value in ("256 as u8", "300 as u8 as u16", "-129 as i8"):
            with self.subTest(value=value), self.assertRaisesRegex(CompileError, "out of range"):
                check_source("fn main() { let _ = " + value + "; }")
        compile_source("type I = u64; const BIG: I = 3000000000 as I; fn main() {}")
