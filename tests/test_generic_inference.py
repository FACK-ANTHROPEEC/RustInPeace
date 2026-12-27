"""Type-tree invariants and the call-site constraints visible in typed HIR."""
import unittest

from rustinpeace import types as ir
from rustinpeace.checker_types import (
    array_parts, compat, mentions_typevar, normalize_type_alias, slice_elem,
    subst_assoc, subst_type,
)
from rustinpeace.compiler import check_source
from rustinpeace.diagnostics import CompileError
from rustinpeace.trait_resolve import ImplRecord, TraitResolver


class TypeTreeTests(unittest.TestCase):
    def test_transform_preserves_scope_and_singletons(self):
        pattern = "fn(&[T],&mut [(T,);3])->Result<(T,U),T::Item>"
        self.assertEqual(subst_type(pattern, {"T": "U", "U": "bool"}),
                         "fn(&[U],&mut [(U,);3])->Result<(U,bool),U::Item>")
        self.assertTrue(mentions_typevar("T::Item", ["T"]))
        self.assertFalse(mentions_typevar("T::Item", ["Item"]))
        self.assertFalse(mentions_typevar("module::T", ["T"]))
        self.assertEqual(subst_assoc("(A::Value,A::Values,B::Value)", {"A::Value": "u8"}),
                         "(u8,A::Values,B::Value)")

    def test_parameter_scope_is_part_of_parse_cache_key(self):
        plain = ir.parse_type("T::Item")
        projected = ir.parse_type("T::Item", type_params={"T"})
        self.assertEqual(plain, ir.NamedType("T::Item"))
        self.assertEqual(projected, ir.AssocType(ir.ParamType("T"), "Item"))
        self.assertEqual(ir.parse_type("T::Item"), plain)

    def test_delimiters_inside_a_function_pointer(self):
        self.assertEqual(array_parts("[fn(u8)->(u16,u32);3]"), ("fn(u8)->(u16,u32)", 3))
        self.assertIsNone(slice_elem("[fn(u8)->(u16,u32);3]"))
        self.assertTrue(compat("Option<fn(u8)->(_,bool)>", "Option<fn(u8)->(u32,bool)>"))
        self.assertFalse(compat("Option<fn(u8)->(_,bool)>", "Option<fn(u8,u8)->(u32,bool)>"))
        self.assertFalse(compat("[fn(u8)->u16;2]", "[fn(u8)->u16;3]"))

    def test_pending_array_occurs_check_and_rollback(self):
        ctx = ir.InferCtx()
        var = ctx.fresh()
        pending = ir.parse_type("[?0;@2.17]")
        self.assertEqual(ir.free_infer_vars(pending), {0})
        self.assertTrue(ir.contains_unknown(pending))
        self.assertFalse(ctx.unify(var, pending)[0])
        self.assertFalse(ctx.unify(ir.parse_type("fn(?0)->[?0;2]"),
                                   ir.parse_type("fn(u8)->[u8;3]"))[0])
        self.assertEqual(ctx.resolve(var), var)
        self.assertTrue(ctx.unify(var, ir.PrimType("bool"))[0])
        self.assertEqual(ctx.resolve(pending), ir.parse_type("[bool;@2.17]"))

    def test_aliases_inside_nested_containers(self):
        self.assertEqual(normalize_type_alias(
            "Option<(std::io::Result<Vec<u8>>,fn()->std::fmt::Result)>"),
            "Option<(Result<Vec<u8>,io::Error>,fn()->Result<(),fmt::Error>)>")

    def test_nested_impl_matching_preserves_argument_references(self):
        rec = ImplRecord("Wrap<([T;2],T)>", "Source", ("T",), assoc={"Item": "T"})
        resolver = TraitResolver(trait_impls=[rec])
        self.assertEqual(resolver.resolve_assoc("Source", "Wrap<([&u8;2],&u8)>", "Item"), "&u8")
        self.assertIsNone(resolver.resolve_assoc("Source", "Wrap<([&u8;2],u8)>", "Item"))
        self.assertIsNone(resolver.resolve_assoc("Source", "Wrap<([u8;3],u8)>", "Item"))


class GenericInferenceTests(unittest.TestCase):
    def error(self, source, code):
        with self.assertRaises(CompileError) as caught:
            check_source(source)
        self.assertIn(code, [e.code for e in getattr(caught.exception, "errors", [caught.exception])])

    def test_call_slots_are_independent_and_concrete_in_hir(self):
        hir = check_source("""
            fn empty<T>() -> Vec<T> { Vec::new() }
            fn main() {
                let mut left = empty();
                let mut right = empty();
                right.push(false);
                left.push(12u16);
            }
        """).hir
        left, right = hir.fns["main"].body.stmts[:2]
        for stmt, expected in ((left, "u16"), (right, "bool")):
            self.assertEqual(stmt.value.type_bindings, {"T": expected})
            self.assertEqual(hir.node_types[id(stmt.value)], f"Vec<{expected}>")

    def test_late_constraint_on_tuple_result(self):
        check_source("""
            fn blank<T>() -> (Option<T>, usize) { (None, 0) }
            fn main() {
                let pair = blank();
                let typed: (Option<u8>, usize) = pair;
            }
        """)

    def test_late_obligations_cannot_be_discarded(self):
        generic = "fn make<T: Copy>() -> Vec<T> { Vec::new() }"
        self.error(generic + "fn main() { let _ = make(); }", "E0282")
        self.error(generic + "fn main() { let mut v=make(); v.push(String::new()); }", "E0277")

    def test_delayed_literal_uses_width_selected_by_later_argument(self):
        src = "fn same<T>(x:T, _y:T)->T { x }"
        hir = check_source(src + "fn main() { let x = same(1, 4u8); }").hir
        call = hir.fns["main"].body.stmts[0].value
        self.assertEqual(call.type_bindings, {"T": "u8"})
        self.assertEqual(call.args[0].ty, "u8")
        self.error(src + "fn main() { let _ = same(1, false); }", "E0308")
        with self.assertRaisesRegex(CompileError, "literal out of range"):
            check_source(src + "fn main() { let _ = same(256, 4u8); }")

    def test_callbacks_in_both_argument_orders_and_generic_fn_item(self):
        hir = check_source("""
            fn id<V>(x: V) -> V { x }
            fn run<T,U,F: Fn(T)->U>(f:F, x:T) -> U { f(x) }
            fn main() {
                let out = run(|x| x + 2, 3u8);
                let alias = run(id, out);
            }
        """).hir
        first, second = hir.fns["main"].body.stmts
        self.assertEqual(first.inferred_ty, "u8")
        self.assertEqual(second.value.args[0].type_bindings, {"V": "u8"})
        self.assertEqual(second.inferred_ty, "u8")

    def test_repeated_parameter_preserves_inner_reference_shape(self):
        self.error("""
            fn same<T>(_x:T, _y:T) {}
            fn main() { let a=Some(12); let b=Some(&12); same(a,b); }
        """, "E0308")
        self.error("""
            fn accept<T>(_x:(&T, T)) {}
            fn main() { let pair=(12, 12); accept(pair); }
        """, "E0308")

    def test_function_pointer_signature_is_not_a_call_site(self):
        self.error("""
            fn read(x:&mut i32)->i32 { *x }
            fn main() { let f:fn(&i32)->i32 = read; f(&1); }
        """, "E0308")
        self.error("""
            fn read(x:i32)->i32 { x }
            fn run<T>(p:fn(&i32)->T) { p(&1); }
            fn main() { run(read); }
        """, "E0308")
        self.assertFalse(compat("fn(&[i32])->()", "fn(&[i32;2])->()"))
        self.assertFalse(compat("fn()->u8", "fn()->!"))

    def test_conditional_marker_and_specialized_impl(self):
        generic = """
            trait Mark {}
            struct Tag<T>(T);
            impl<T: Copy> Mark for Tag<T> {}
            fn use_it<T: Mark>(_x:T) {}
        """
        check_source(generic + "fn main() { use_it(Tag(1)); }")
        self.error(generic + "fn main() { use_it(Tag(String::new())); }", "E0277")
        self.error(generic + "fn main() { use_it(&Tag(1)); }", "E0277")
        specialized = generic.replace("impl<T: Copy> Mark for Tag<T>", "impl Mark for Tag<u8>")
        check_source(specialized + "fn main() { use_it(Tag(1u8)); }")
        self.error(specialized + "fn main() { use_it(Tag(1u16)); }", "E0277")

    def test_default_method_associated_argument_and_result(self):
        src = """
            trait Echo {
                type Item;
                fn echo(&self, x: Self::Item) -> Self::Item { x }
            }
            struct Holder<T>(T);
            impl<T:Copy> Echo for Holder<T> { type Item = T; }
        """
        check_source(src + "fn main() { let value:u8 = Holder(1u8).echo(2); }")
        self.error(src + "fn main() { let _ = Holder(1u8).echo(true); }", "E0308")
        self.error(src + "fn main() { Holder(String::new()).echo(String::new()); }", "E0599")

    def test_reject_ambiguous_and_missing_associated_types_even_when_unused(self):
        self.error("fn f<T>(x:T::Missing) {} fn main() {}", "E0220")
        self.error("""
            trait A { type Value; }
            trait B { type Value; }
            fn f<T:A+B>(x:Option<T::Value>) {}
            fn main() {}
        """, "E0221")
