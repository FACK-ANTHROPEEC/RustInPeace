"""Unit tests for generic trait impl collection (`impl<T> Trait for Type<T>`).

Note: `parser.py:parse_impl` currently still rejects generic trait impl syntax
at parse time, so these tests build `A.ImplBlock` directly on top of parsed
trait/struct definitions to test `checker_collect._collect_trait_impl` directly.
"""
import unittest

from rustinpeace import ast_nodes as A
from rustinpeace.checker import Checker
from rustinpeace.diagnostics import CompileError
from rustinpeace.lexer import lex
from rustinpeace.parser import Parser


def parse_items(src: str):
    return Parser(lex(src, "test.rs")).parse_program().items


def check_program(items):
    c = Checker(A.Program(items))
    c.check()
    return c


class GenericTraitImplTests(unittest.TestCase):
    def test_valid_generic_trait_impl(self):
        items = parse_items("""
trait Describe {
    fn describe(&self) -> String;
}
struct Wrapper<T> {
    val: T,
}
fn main() {}
""")
        method = parse_items("fn describe(&self) -> String { String::from(\"wrapper\") }")[0]
        items.append(A.ImplBlock(
            target="Wrapper",
            methods=[method],
            tparams=[A.TypeParam("T", [])],
            args=["T"],
            trait_name="Describe",
        ))
        c = check_program(items)
        self.assertEqual(c.errors, [])
        self.assertIn("Wrapper", c.trait_impls["Describe"])
        info = c.trait_impls["Describe"]["Wrapper"]["describe"]
        self.assertEqual(info.self_type, "Wrapper<T>")
        self.assertEqual([tp.name for tp in info.tparams], ["T"])

    def test_generic_trait_impl_with_assoc_type(self):
        items = parse_items("""
trait Producer {
    type Output;
    fn produce(&self) -> Self::Output;
}
struct Boxed<T> {
    item: T,
}
fn main() {}
""")
        method = parse_items("fn produce(&self) -> T { self.item }")[0]
        items.append(A.ImplBlock(
            target="Boxed",
            methods=[method],
            tparams=[A.TypeParam("T", [])],
            args=["T"],
            trait_name="Producer",
            assoc={"Output": "T"},
        ))
        c = check_program(items)
        self.assertEqual(c.errors, [])
        self.assertEqual(c.trait_impl_assoc[("Producer", "Boxed")], {"Output": "T"})

    def test_generic_trait_impl_missing_method_e0046(self):
        items = parse_items("""
trait Pair {
    fn first(&self) -> i64;
    fn second(&self) -> i64;
}
struct Wrapper<T> {
    val: T,
}
fn main() {}
""")
        method = parse_items("fn first(&self) -> i64 { 0 }")[0]
        items.append(A.ImplBlock(
            target="Wrapper",
            methods=[method],
            tparams=[A.TypeParam("T", [])],
            args=["T"],
            trait_name="Pair",
        ))
        c = check_program(items)
        self.assertIn("E0046", [e.code for e in c.errors])

    def test_generic_trait_impl_wrong_assoc_type_e0437(self):
        items = parse_items("""
trait Producer {
    type Output;
    fn produce(&self) -> Self::Output;
}
struct Wrapper<T> {
    val: T,
}
fn main() {}
""")
        method = parse_items("fn produce(&self) -> T { self.val }")[0]
        items.append(A.ImplBlock(
            target="Wrapper",
            methods=[method],
            tparams=[A.TypeParam("T", [])],
            args=["T"],
            trait_name="Producer",
            assoc={"Output": "T", "Bogus": "i64"},
        ))
        c = check_program(items)
        self.assertIn("E0437", [e.code for e in c.errors])

    def test_generic_trait_impl_unknown_bound_e0405(self):
        items = parse_items("""
trait Show {
    fn show(&self) -> i64;
}
struct Wrapper<T> {
    val: T,
}
fn main() {}
""")
        method = parse_items("fn show(&self) -> i64 { 1 }")[0]
        items.append(A.ImplBlock(
            target="Wrapper",
            methods=[method],
            tparams=[A.TypeParam("T", ["NoSuchTrait"])],
            args=["T"],
            trait_name="Show",
        ))
        c = check_program(items)
        self.assertIn("E0405", [e.code for e in c.errors])


if __name__ == "__main__":
    unittest.main()
