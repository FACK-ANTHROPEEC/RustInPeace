"""Unit tests for the unified TraitResolver (`rustinpeace.trait_resolve`)."""

import dataclasses
import unittest
from types import SimpleNamespace

from rustinpeace.checker_types import FnInfo
from rustinpeace.trait_resolve import ImplRecord, ResolvedMethod, TraitResolver


def _param(name: str, ty: str):
    return SimpleNamespace(name=name, ty=ty)


def _tp(name: str):
    return SimpleNamespace(name=name, bounds=[])


class TestTraitResolver(unittest.TestCase):
    def test_inherent_precedence_over_trait(self):
        inh_fn = FnInfo("val", [], "i64", self_kind="ref", tparams=[])
        tr_fn = FnInfo("val", [], "String", self_kind="ref", tparams=[])
        resolver = TraitResolver(
            inherent=[ImplRecord(target="Foo", trait_name=None, methods={"val": inh_fn})],
            trait_impls=[ImplRecord(target="Foo", trait_name="Show", methods={"val": tr_fn})],
        )
        res = resolver.resolve_method("Foo", "val")
        self.assertIsInstance(res, ResolvedMethod)
        self.assertIsNone(res.trait_name)
        self.assertEqual(res.ret_type, "i64")

        # Stripping & / &mut works identically.
        res_ref = resolver.resolve_method("&mut Foo", "val")
        self.assertIsInstance(res_ref, ResolvedMethod)
        self.assertIsNone(res_ref.trait_name)

    def test_generic_trait_impl_and_assoc_substitution(self):
        next_fn = FnInfo("next", [_param("x", "Self::Item")], "Option<Self::Item>", self_kind="mut", tparams=[_tp("T")])
        resolver = TraitResolver(
            trait_impls=[
                ImplRecord(
                    target="Wrapper<T>",
                    trait_name="Iterator",
                    tparams=(_tp("T"),),
                    methods={"next": next_fn},
                    assoc={"Item": "T"},
                )
            ]
        )
        res = resolver.resolve_method("Wrapper<u8>", "next")
        self.assertIsInstance(res, ResolvedMethod)
        self.assertEqual(res.trait_name, "Iterator")
        self.assertEqual(res.subst.get("T"), "u8")
        self.assertEqual(res.assoc_map.get("Item"), "u8")
        self.assertEqual(res.ret_type, "Option<u8>")
        self.assertEqual(res.param_types, ("u8",))

        self.assertEqual(resolver.resolve_assoc("Iterator", "Wrapper<String>", "Item"), "String")
        self.assertIsNone(resolver.resolve_assoc("Iterator", "Other<String>", "Item"))

    def test_ambiguous_trait_methods_return_list(self):
        fa = FnInfo("run", [], "i32", self_kind="ref", tparams=[])
        fb = FnInfo("run", [], "bool", self_kind="ref", tparams=[])
        resolver = TraitResolver(
            trait_impls=[
                ImplRecord(target="Bot", trait_name="Alpha", methods={"run": fa}),
                ImplRecord(target="Bot", trait_name="Beta", methods={"run": fb}),
            ]
        )
        hits = resolver.resolve_method("Bot", "run")
        self.assertIsInstance(hits, list)
        self.assertEqual(len(hits), 2)
        self.assertEqual({h.trait_name for h in hits}, {"Alpha", "Beta"})

        # Narrowing in_scope_traits resolves the ambiguity.
        single = resolver.resolve_method("Bot", "run", in_scope_traits={"Beta"})
        self.assertIsInstance(single, ResolvedMethod)
        self.assertEqual(single.trait_name, "Beta")

    def test_check_bounds_and_float_exclusions(self):
        resolver = TraitResolver(
            struct_derives={"Point": {"Copy", "Clone", "PartialEq"}},
        )
        self.assertEqual(resolver.check_bounds("i32", ["Copy", "Clone", "PartialEq", "Eq", "Ord", "PartialOrd", "Hash", "Display"]), [])
        self.assertEqual(resolver.check_bounds("u8", ["Copy", "Eq", "Hash", "Ord"]), [])

        # IEEE floats satisfy PartialEq/PartialOrd/Copy/Display, NOT Eq/Ord/Hash.
        for fty in ("f32", "f64"):
            self.assertEqual(resolver.check_bounds(fty, ["Copy", "Clone", "PartialEq", "PartialOrd", "Display"]), [])
            missing = resolver.check_bounds(fty, ["Eq", "Ord", "Hash"])
            self.assertEqual(missing, ["Eq", "Ord", "Hash"])

        # Derived struct bounds.
        self.assertEqual(resolver.check_bounds("Point", ["Copy", "Clone", "PartialEq"]), [])
        self.assertEqual(resolver.check_bounds("Point", ["Hash"]), ["Hash"])

    def test_from_checker_integration(self):
        from rustinpeace.checker import Checker
        from rustinpeace.lexer import lex
        from rustinpeace.parser import Parser

        src = """
        trait Double { fn dbl(&self) -> i64; }
        struct Num { v: i64 }
        impl Double for Num {
            fn dbl(&self) -> i64 { self.v * 2 }
        }
        fn main() {
            let n = Num { v: 21 };
            let _ = n.dbl();
        }
        """
        prog = Parser(lex(src)).parse_program()
        chk = Checker(prog)
        chk.check()
        self.assertEqual(chk.errors, [])

        resolver = TraitResolver.from_checker(chk)
        res = resolver.resolve_method("Num", "dbl")
        self.assertIsInstance(res, ResolvedMethod)
        self.assertEqual(res.trait_name, "Double")
        self.assertEqual(res.ret_type, "i64")
        self.assertTrue(dataclasses.is_dataclass(res))


if __name__ == "__main__":
    unittest.main()
