"""Unit tests for pure checker helpers and the checker module split.

Fast, in-process tests (no CPython subprocess): they pin down the pure
type/format helper semantics that the example suite only exercises end-to-end,
and guard the mixin layout so a refactor cannot silently drop a method.
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from rustinpeace import checker, checker_types
from rustinpeace.checker import Checker
from rustinpeace.checker_borrow import BorrowMixin
from rustinpeace.checker_call import CallMixin
from rustinpeace.checker_collect import CollectMixin
from rustinpeace.checker_collections import CollectionMixin
from rustinpeace.checker_iter import IteratorMixin
from rustinpeace.checker_io import IoMixin
from rustinpeace.checker_values import ValueMixin
from rustinpeace.checker_expr import ExprMixin
from rustinpeace.checker_generics import GenericMixin
from rustinpeace.checker_closures import ClosureMixin
from rustinpeace.checker_loans import LoanMixin
from rustinpeace.checker_pattern import PatternMixin
from rustinpeace.checker_stmt import StmtMixin

MIXINS = (CollectMixin, GenericMixin, BorrowMixin, LoanMixin, PatternMixin, StmtMixin,
          ExprMixin, ClosureMixin, IteratorMixin, CollectionMixin, ValueMixin, IoMixin, CallMixin)


class TypeHelperTests(unittest.TestCase):
    def test_checker_reexports_types_module(self):
        for name in ("base", "parse_format", "trait_attr", "compat", "subst_type",
                     "type_head", "is_copy", "split_args", "COPY_PRIMS", "Var",
                     "FnInfo", "Borrow", "array_parts", "is_array"):
            self.assertIs(getattr(checker, name), getattr(checker_types, name), name)

    def test_base_strips_references(self):
        self.assertEqual(checker.base("&i64"), "i64")
        self.assertEqual(checker.base("&mut Vec<i64>"), "Vec<i64>")
        self.assertEqual(checker.base("i64"), "i64")

    def test_is_copy(self):
        self.assertTrue(checker.is_copy("i64"))
        self.assertTrue(checker.is_copy("&String"))
        self.assertTrue(checker.is_copy("(i64, bool)"))
        self.assertTrue(checker.is_copy("Option<char>"))
        self.assertFalse(checker.is_copy("String"))
        self.assertFalse(checker.is_copy("Vec<i64>"))
        self.assertFalse(checker.is_copy("(i64, String)"))

    def test_type_head(self):
        self.assertEqual(checker.type_head("Pair<i64>"), ("Pair", ["i64"]))
        self.assertEqual(checker.type_head("i64"), ("i64", None))
        self.assertEqual(checker.type_head("fn(i64)->bool"), ("fn(i64)->bool", None))

    def test_subst_type(self):
        m = {"T": "i64"}
        self.assertEqual(checker.subst_type("T", m), "i64")
        self.assertEqual(checker.subst_type("&mut T", m), "&mut i64")
        self.assertEqual(checker.subst_type("Option<T>", m), "Option<i64>")
        self.assertEqual(checker.subst_type("(T,String)", m), "(i64,String)")
        self.assertEqual(checker.subst_type("fn(T)->T", m), "fn(i64)->i64")
        self.assertEqual(checker.subst_type("Pair<T>", {}), "Pair<T>")

    def test_compat(self):
        self.assertTrue(checker.compat("i64", "i64"))
        self.assertTrue(checker.compat("&i64", "i64"))
        self.assertTrue(checker.compat("String", "str"))
        self.assertTrue(checker.compat("Vec<String>", "Vec<str>"))
        self.assertTrue(checker.compat("Result<i64, String>", "Result<i64, str>"))
        self.assertTrue(checker.compat("?", "i64"))
        self.assertFalse(checker.compat("i64", "bool"))
        self.assertFalse(checker.compat("Vec<i64>", "Vec<bool>"))

    def test_parse_format_slots_and_captures(self):
        self.assertEqual(checker.parse_format("{} + {x}"),
                         [("slot", "", ""), ("lit", " + "), ("slot", "x", "")])
        self.assertEqual(checker.parse_format("{x:?}"), [("slot", "x", ":?")])
        self.assertEqual(checker.parse_format("{{ok}}"), [("lit", "{{ok}}")])
        with self.assertRaises(ValueError):
            checker.parse_format("open {")
        self.assertEqual(checker.parse_format("{0}"), [("slot", "0", "")])

    def test_count_placeholders(self):
        self.assertEqual(checker.count_placeholders("hello"), 0)
        self.assertEqual(checker.count_placeholders("{} {}"), 2)
        self.assertEqual(checker.count_placeholders("{{lit}} {x}"), 1)
        self.assertEqual(checker.count_placeholders("{x:?} {}"), 2)

    def test_trait_attr_stable_and_reserved(self):
        self.assertEqual(checker.trait_attr("Area", "area"), "_rp_t4_Area_area")
        self.assertEqual(checker.trait_attr("To", "from"), "_rp_t2_To_from_")
        self.assertTrue(checker.trait_attr("Show", "show").startswith("_rp_"))

    def test_array_type_helpers(self):
        self.assertEqual(checker.array_parts("[i64;3]"), ("i64", 3))
        self.assertEqual(checker.array_parts("[[i64;2];4]"), ("[i64;2]", 4))
        self.assertEqual(checker.array_parts("[String;0]"), ("String", 0))
        self.assertIsNone(checker.array_parts("[i64]"))
        self.assertIsNone(checker.array_parts("Vec<i64>"))
        self.assertTrue(checker.is_array("[bool;2]"))
        self.assertFalse(checker.is_array("&[bool;2]"))
        self.assertTrue(checker.is_copy("[i64;3]"))
        self.assertFalse(checker.is_copy("[String;3]"))
        self.assertTrue(checker.is_copy("[[i64;2];3]"))
        self.assertEqual(checker.subst_type("[T;2]", {"T": "bool"}), "[bool;2]")
        self.assertTrue(checker.compat("[i64;2]", "[i64;2]"))
        self.assertFalse(checker.compat("[i64;2]", "[i64;3]"))
        self.assertTrue(checker.compat("[String;1]", "[str;1]"))


class CheckerSplitTests(unittest.TestCase):
    def test_mro_contains_every_mixin(self):
        for mixin in MIXINS:
            self.assertTrue(issubclass(Checker, mixin), mixin.__name__)

    def test_methods_live_on_expected_mixin(self):
        expected = {
            CollectMixin: {"collect", "_collect_one", "_collect_trait_impl"},
            CollectionMixin: {"_check_map_method", "_check_sequence_method"},
            IteratorMixin: {"_adapter_collect", "_check_adapter"},
            IoMixin: {"_check_io_call", "_check_io_method"},
            ValueMixin: {"_check_value_method", "_value_callback"},
            GenericMixin: {"unify", "_check_generic_call"},
            LoanMixin: {"_remember_loans", "check_return_borrow"},
            ClosureMixin: {"_check_closure", "_finish_captures"},
            BorrowMixin: {"move_if_needed", "borrow_shared", "snapshot_moved", "_expire_borrows"},
            StmtMixin: {"check_fn", "check_block", "check_stmt", "check_for"},
            PatternMixin: {"_pat_moves", "_check_pattern"},
            ExprMixin: {"_check_binary", "_check_macro", "_check_match", "_check_assign",
                        "_check_array"},
            CallMixin: {"_check_call_inner", "_check_method_inner", "_check_mini_std_call"},
        }
        for mixin, names in expected.items():
            for name in names:
                self.assertIn(name, mixin.__dict__, f"{name} not on {mixin.__name__}")
                self.assertNotIn(name, Checker.__dict__, f"{name} leaked into facade")

    def test_no_method_defined_twice(self):
        seen = {}
        for cls in MIXINS:
            for name in cls.__dict__:
                if name.startswith("__"):
                    continue
                self.assertNotIn(name, seen, f"{name} in {seen.get(name)} and {cls.__name__}")
                seen[name] = cls.__name__

    def test_facade_keeps_driver_and_helpers(self):
        for name in ("check", "lookup", "type_mismatch", "no_method", "_check_one"):
            self.assertIn(name, Checker.__dict__)
        from rustinpeace.modules import MINI_STD
        self.assertIs(CollectMixin.MINI_STD, MINI_STD)
        for name in ("std::cmp::min", "std::cmp::Reverse", "std::collections::HashMap",
                     "std::io::BufRead", "std::io::Result", "std::mem::replace",
                     "std::vec::IntoIter", "std::iter::Iterator", "std::fmt::Display"):
            self.assertIn(tuple(name.split("::")), MINI_STD)
        self.assertNotIn(("std", "cmp", "nope"), MINI_STD)
        self.assertTrue(hasattr(Checker, "MINI_STD"))

    def test_subst_assoc(self):
        self.assertEqual(checker.subst_assoc("Option<Self::Output>", {"Output": "i64"}), "Option<i64>")
        self.assertEqual(checker.subst_assoc("(Self::K,&mut [Self::V])", {"K": "String", "V": "i64"}),
                         "(String,&mut [i64])")
        self.assertEqual(checker.subst_assoc("Self::ItemFoo", {"Item": "i64"}), "Self::ItemFoo")
        self.assertEqual(checker.subst_assoc("fn(Self::In)->Self::Out", {"In": "i64", "Out": "bool"}),
                         "fn(i64)->bool")

    def test_infer_ctx_unification(self):
        ctx = checker.InferCtx()
        t0 = ctx.fresh()
        t1 = ctx.fresh()
        self.assertTrue(ctx.unify(f"Vec<{t0}>", f"Vec<{t1}>"))
        self.assertTrue(ctx.unify(t1, "i64"))
        self.assertEqual(ctx.resolve(f"Vec<{t0}>"), "Vec<i64>")
        self.assertFalse(ctx.unify(t0, "String"))

    def test_infer_ctx_occurs_check_and_structural_bridge(self):
        ctx = checker.InferCtx()
        t0 = ctx.fresh()
        # Occurs check rejects infinite recursive types.
        self.assertFalse(ctx.unify(t0, f"Vec<{t0}>"))
        self.assertEqual(ctx.resolve(t0), t0)

        # Arrays, slices, fn pointers, and ref mutability unify structurally.
        t1 = ctx.fresh()
        t2 = ctx.fresh()
        self.assertTrue(ctx.unify(f"fn([{t1};3],&mut {t2})->bool", "fn([u8;3],&mut String)->bool"))
        self.assertEqual(ctx.resolve(t1), "u8")
        self.assertEqual(ctx.resolve(t2), "String")
        self.assertFalse(ctx.unify("&mut i64", "&i64"))
        self.assertFalse(ctx.unify("[i64;2]", "[i64;3]"))

        # Cycle safety via backing types.InferCtx.
        a = ctx.fresh()
        b = ctx.fresh()
        ctx._inner._bindings[int(a[1:])] = checker_types._ir.InferVar(int(b[1:]))
        ctx._inner._bindings[int(b[1:])] = checker_types._ir.InferVar(int(a[1:]))
        self.assertIn(ctx.resolve(a), (a, b))

    def test_wildcard_and_type_alias_normalization(self):
        self.assertEqual(checker_types.normalize_type_alias("io::Result<String>"), "Result<String,io::Error>")
        self.assertEqual(checker_types.normalize_type_alias("std::io::Result<i64>"), "Result<i64,io::Error>")
        self.assertEqual(checker_types.normalize_type_alias("std::io::Error"), "io::Error")
        self.assertEqual(checker_types.normalize_type_alias("io::Error"), "io::Error")
        self.assertTrue(checker.compat("HashSet<_>", "HashSet<T>"))
        self.assertTrue(checker.compat("Vec<_>", "Vec<i64>"))
        self.assertTrue(checker.compat("HashMap<_,_>", "HashMap<str,i64>"))
        self.assertTrue(checker.compat("Vec<Option<_>>", "Vec<Option<String>>"))
        self.assertTrue(checker.compat("Result<String,io::Error>", "io::Result<String>"))
        self.assertTrue(checker.compat("io::Error", "std::io::Error"))
        self.assertFalse(checker.compat("HashSet<_>", "Vec<i64>"))

    def test_types_ir_helpers_bridge(self):
        self.assertTrue(checker_types.unknown("?"))
        self.assertTrue(checker_types.unknown("Vec<?0>"))
        self.assertTrue(checker_types.unknown("_"))
        self.assertFalse(checker_types.unknown("HashMap<String,i64>"))
        self.assertTrue(checker_types.is_infer_var("?0"))
        self.assertTrue(checker_types.is_infer_var("?12"))
        self.assertFalse(checker_types.is_infer_var("?"))
        self.assertFalse(checker_types.is_infer_var("Vec<?0>"))
        self.assertEqual(checker_types._strip_all_refs("&mut &i64"), "i64")
        self.assertEqual(
            checker.subst_assoc("<T as Iterator>::Item", {"<T as Iterator>::Item": "char"}),
            "char",
        )


if __name__ == "__main__":
    unittest.main()
