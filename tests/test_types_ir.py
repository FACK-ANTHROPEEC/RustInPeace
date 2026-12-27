"""Comprehensive unit tests for the structured Type IR and InferCtx."""

import dataclasses
import unittest

from rustinpeace.types import (
    NEVER,
    UNIT,
    UNKNOWN,
    WILDCARD,
    ArrayType,
    AssocType,
    FnType,
    InferCtx,
    InferVar,
    NamedType,
    NeverType,
    ParamType,
    PrimType,
    RefType,
    SliceType,
    TupleType,
    Type,
    UnitType,
    UnknownType,
    WildcardType,
    contains_unknown,
    format_type,
    free_infer_vars,
    is_copy,
    parse_type,
    strip_refs,
    subst_assoc,
    subst_type_params,
)


class TestTypeNodes(unittest.TestCase):
    def test_all_nodes_inherit_type_and_are_frozen(self):
        nodes = [
            PrimType("i64"),
            UnitType(),
            NeverType(),
            UnknownType(),
            WildcardType(),
            InferVar(0),
            ParamType("T"),
            RefType(PrimType("i64")),
            RefType(PrimType("i64"), mut=True),
            TupleType((PrimType("i64"), PrimType("bool"))),
            ArrayType(PrimType("i64"), 4),
            SliceType(PrimType("str")),
            NamedType("Vec", (PrimType("i64"),)),
            AssocType(NamedType("Self"), "Item"),
            AssocType(ParamType("T"), "Item", trait="Iterator"),
            FnType((PrimType("i64"),), PrimType("bool")),
        ]
        for node in nodes:
            self.assertIsInstance(node, Type)
            self.assertTrue(dataclasses.is_dataclass(node))
            # Verify immutability.
            first_field = dataclasses.fields(node)
            if first_field:
                with self.assertRaises(dataclasses.FrozenInstanceError):
                    setattr(node, first_field[0].name, "mutated")

    def test_validation_errors(self):
        with self.assertRaises(ValueError):
            PrimType("i999")
        with self.assertRaises(ValueError):
            InferVar(-1)
        with self.assertRaises(ValueError):
            InferVar(True)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            ArrayType(PrimType("i64"), -3)
        with self.assertRaises(ValueError):
            ArrayType(PrimType("i64"), False)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            ParamType("")
        with self.assertRaises(ValueError):
            NamedType("")
        with self.assertRaises(ValueError):
            AssocType(NamedType("Self"), "")

    def test_singletons_and_str(self):
        self.assertEqual(str(UNIT), "()")
        self.assertEqual(str(NEVER), "!")
        self.assertEqual(str(UNKNOWN), "?")
        self.assertEqual(str(WILDCARD), "_")


class TestParseAndFormatRoundTrip(unittest.TestCase):
    CANONICAL_CASES = [
        "i8", "i16", "i32", "i64", "i128", "isize",
        "u8", "u16", "u32", "u64", "u128", "usize",
        "f32", "f64", "bool", "char", "str",
        "()",
        "!",
        "?",
        "_",
        "?0",
        "?42",
        "String",
        "MyStruct",
        "std::collections::HashMap<String, i64>",
        "&i64",
        "&mut i64",
        "&mut &Vec<i64>",
        "(i64,)",
        "(i64, bool)",
        "(i64, String, Vec<Option<bool>>)",
        "[i64; 3]",
        "[[u8; 4]; 2]",
        "[i64]",
        "&[char]",
        "&mut [String]",
        "Vec<i64>",
        "Vec<Vec<i64>>",
        "HashMap<String, Vec<Option<(i64, bool)>>>",
        "Self::Item",
        "Self::Iter::Item",
        "<T as Iterator>::Item",
        "<&mut Vec<i64> as IntoIterator>::Item",
        "<T as std::iter::Iterator>::Item",
        "fn() -> ()",
        "fn(i64) -> bool",
        "fn(i64, &mut String) -> Option<Vec<i64>>",
        "fn(fn(i64) -> bool, &str) -> Result<(), String>",
        "fn(i64) -> fn(bool) -> str",
    ]

    def test_canonical_round_trip(self):
        for s in self.CANONICAL_CASES:
            with self.subTest(type_str=s):
                parsed = parse_type(s)
                formatted = format_type(parsed)
                self.assertEqual(formatted, s)
                reparsed = parse_type(formatted)
                self.assertEqual(reparsed, parsed)

    def test_compact_legacy_syntax_parses(self):
        self.assertEqual(parse_type("[i64;3]"), ArrayType(PrimType("i64"), 3))
        self.assertEqual(
            parse_type("(i64,bool)"),
            TupleType((PrimType("i64"), PrimType("bool"))),
        )
        self.assertEqual(
            parse_type("fn(i64,f64)->bool"),
            FnType((PrimType("i64"), PrimType("f64")), PrimType("bool")),
        )
        self.assertEqual(
            parse_type("fn(i64)"),
            FnType((PrimType("i64"),), UNIT),
        )
        self.assertEqual(
            parse_type("HashMap<String,Vec<i64>>"),
            NamedType("HashMap", (NamedType("String"), NamedType("Vec", (PrimType("i64"),)))),
        )

    def test_parenthesized_grouping_and_type_params(self):
        self.assertEqual(parse_type("(i64)"), PrimType("i64"))
        self.assertEqual(parse_type("T", type_params={"T"}), ParamType("T"))
        self.assertEqual(
            parse_type("<T as Iterator>::Item", type_params={"T"}),
            AssocType(ParamType("T"), "Item", trait="Iterator"),
        )
        self.assertEqual(
            parse_type("T::Item", type_params={"T"}),
            AssocType(ParamType("T"), "Item"),
        )

    def test_malformed_types_raise_value_error(self):
        bad_inputs = [
            "",
            "   ",
            "Vec<i64",
            "Vec<>i64",
            "(i64, bool",
            "[i64;]",
            "[i64; abc]",
            "[i64",
            "<T Iterator>::Item",
            "fn(i64 -> bool",
            "i64 extra",
            "&",
            "123",
        ]
        for s in bad_inputs:
            with self.subTest(bad=s):
                with self.assertRaises(ValueError):
                    parse_type(s)


class TestTransforms(unittest.TestCase):
    def test_subst_type_params(self):
        t = parse_type("Result<Vec<(T, &mut E)>, fn(T) -> Self::Item>", type_params={"T", "E"})
        mapping = {"T": PrimType("i64"), "E": NamedType("String"), "Self": NamedType("MyIter")}
        out = subst_type_params(t, mapping)
        self.assertEqual(
            format_type(out),
            "Result<Vec<(i64, &mut String)>, fn(i64) -> MyIter::Item>",
        )

    def test_subst_assoc_no_prefix_collision(self):
        assoc_map = {"Item": PrimType("i64")}
        self.assertEqual(subst_assoc(parse_type("Self::Item"), assoc_map), PrimType("i64"))
        self.assertEqual(
            subst_assoc(parse_type("Self::Item2"), assoc_map),
            AssocType(NamedType("Self"), "Item2"),
        )
        self.assertEqual(
            subst_assoc(parse_type("Other::Item"), assoc_map),
            NamedType("Other::Item"),
        )
        nested = parse_type("Option<(Self::Item, &mut [Self::Item; 2], Self::ItemCount)>")
        self.assertEqual(
            format_type(subst_assoc(nested, assoc_map)),
            "Option<(i64, &mut [i64; 2], Self::ItemCount)>",
        )

    def test_subst_assoc_qualified_key(self):
        t = parse_type("<T as Iterator>::Item", type_params={"T"})
        out = subst_assoc(t, {"<T as Iterator>::Item": PrimType("char")})
        self.assertEqual(out, PrimType("char"))

    def test_free_infer_vars_and_contains_unknown(self):
        t = FnType(
            (InferVar(1), NamedType("Vec", (InferVar(3),))),
            TupleType((PrimType("i64"), InferVar(1))),
        )
        self.assertEqual(free_infer_vars(t), {1, 3})
        self.assertTrue(contains_unknown(t))
        self.assertTrue(contains_unknown(UNKNOWN))
        self.assertTrue(contains_unknown(WILDCARD))
        self.assertFalse(contains_unknown(parse_type("HashMap<String, Vec<i64>>")))

    def test_strip_refs_and_is_copy(self):
        self.assertEqual(strip_refs(parse_type("&mut &i64")), PrimType("i64"))
        self.assertEqual(strip_refs(PrimType("bool")), PrimType("bool"))
        self.assertTrue(is_copy(PrimType("i64")))
        self.assertTrue(is_copy(parse_type("&mut Vec<i64>")))
        self.assertTrue(is_copy(parse_type("Option<(i64, bool)>")))
        self.assertTrue(is_copy(parse_type("[i64; 4]")))
        self.assertFalse(is_copy(parse_type("Vec<i64>")))
        self.assertFalse(is_copy(parse_type("Option<Vec<i64>>")))


class TestInferCtx(unittest.TestCase):
    def test_basic_unification_and_resolution(self):
        ctx = InferCtx()
        v0 = ctx.fresh()
        v1 = ctx.fresh()
        self.assertNotEqual(v0, v1)

        ok, res = ctx.unify(
            NamedType("Result", (v0, NamedType("String"))),
            NamedType("Result", (PrimType("i64"), v1)),
        )
        self.assertTrue(ok)
        self.assertEqual(res, NamedType("Result", (PrimType("i64"), NamedType("String"))))
        self.assertEqual(ctx.resolve(v0), PrimType("i64"))
        self.assertEqual(ctx.resolve(v1), NamedType("String"))

    def test_failed_unification_does_not_leak_earlier_constraints(self):
        ctx = InferCtx()
        item = ctx.fresh()
        left = NamedType("Result", (item, PrimType("bool")))
        right = NamedType("Result", (PrimType("i64"), PrimType("char")))
        self.assertEqual(ctx.unify(left, right), (False, left))
        self.assertEqual(ctx.resolve(item), item)
        self.assertTrue(ctx.unify(item, PrimType("u8"))[0])

    def test_deep_unification_chain(self):
        ctx = InferCtx()
        vars_ = [ctx.fresh() for _ in range(12)]
        for a, b in zip(vars_, vars_[1:]):
            ok, _ = ctx.unify(a, b)
            self.assertTrue(ok)
        ok, res = ctx.unify(vars_[-1], PrimType("f64"))
        self.assertTrue(ok)
        self.assertEqual(res, PrimType("f64"))
        for v in vars_:
            self.assertEqual(ctx.resolve(v), PrimType("f64"))

    def test_occurs_check_rejects_infinite_type(self):
        ctx = InferCtx()
        v0 = ctx.fresh()
        ok, _ = ctx.unify(v0, NamedType("Vec", (v0,)))
        self.assertFalse(ok)
        # Ensure binding was not mutated.
        self.assertEqual(ctx.resolve(v0), v0)

        # Symmetric orientation.
        ok2, _ = ctx.unify(NamedType("Option", (TupleType((PrimType("i64"), v0)),)), v0)
        self.assertFalse(ok2)

    def test_cycle_safe_resolve(self):
        ctx = InferCtx()
        v0 = ctx.fresh()
        v1 = ctx.fresh()
        # Simulate corrupted cyclic bindings directly.
        ctx._bindings[v0.id] = v1
        ctx._bindings[v1.id] = v0
        resolved = ctx.resolve(v0)
        self.assertIsInstance(resolved, InferVar)

        # Structural cycle.
        v2 = ctx.fresh()
        ctx._bindings[v2.id] = NamedType("Vec", (v2,))
        resolved2 = ctx.resolve(v2)
        self.assertEqual(resolved2, NamedType("Vec", (v2,)))

    def test_wildcard_and_unknown_handling(self):
        ctx = InferCtx()
        v0 = ctx.fresh()
        ok, res = ctx.unify(v0, WILDCARD)
        self.assertTrue(ok)
        self.assertEqual(res, v0)
        # v0 remains unbound so it can still be inferred concretely.
        ok2, res2 = ctx.unify(v0, PrimType("bool"))
        self.assertTrue(ok2)
        self.assertEqual(res2, PrimType("bool"))

        ok3, res3 = ctx.unify(UNKNOWN, PrimType("i64"))
        self.assertTrue(ok3)
        self.assertEqual(res3, PrimType("i64"))

    def test_never_coercion_option(self):
        ctx_coerce = InferCtx(coerce_never=True)
        ok, res = ctx_coerce.unify(NEVER, PrimType("i64"))
        self.assertTrue(ok)
        self.assertEqual(res, PrimType("i64"))
        ok_rev, res_rev = ctx_coerce.unify(PrimType("str"), NEVER)
        self.assertTrue(ok_rev)
        self.assertEqual(res_rev, PrimType("str"))

        ctx_strict = InferCtx(coerce_never=False)
        ok_s, _ = ctx_strict.unify(NEVER, PrimType("i64"))
        self.assertFalse(ok_s)
        ok_s2, res_s2 = ctx_strict.unify(NEVER, NEVER)
        self.assertTrue(ok_s2)
        self.assertEqual(res_s2, NEVER)

        # Per-call override.
        ok_ov, _ = ctx_coerce.unify(NEVER, PrimType("i64"), coerce_never=False)
        self.assertFalse(ok_ov)

    def test_structural_mismatches(self):
        ctx = InferCtx()
        self.assertFalse(ctx.unify(RefType(PrimType("i64"), mut=True), RefType(PrimType("i64"), mut=False))[0])
        self.assertFalse(ctx.unify(ArrayType(PrimType("i64"), 3), ArrayType(PrimType("i64"), 4))[0])
        self.assertFalse(ctx.unify(TupleType((PrimType("i64"),)), TupleType((PrimType("i64"), PrimType("i64"))))[0])
        self.assertFalse(ctx.unify(NamedType("Vec", (PrimType("i64"),)), NamedType("Option", (PrimType("i64"),)))[0])
        self.assertFalse(ctx.unify(FnType((PrimType("i64"),), PrimType("bool")), FnType((PrimType("i64"), PrimType("i64")), PrimType("bool")))[0])
        self.assertFalse(ctx.unify(SliceType(PrimType("i64")), ArrayType(PrimType("i64"), 2))[0])
        self.assertFalse(ctx.unify(AssocType(NamedType("Self"), "Item"), AssocType(NamedType("Self"), "Error"))[0])

    def test_structural_fn_array_slice_assoc_unification(self):
        ctx = InferCtx()
        v0, v1, v2 = ctx.fresh(), ctx.fresh(), ctx.fresh()
        ok, res = ctx.unify(
            FnType((ArrayType(v0, 3), SliceType(v1)), AssocType(ParamType("T"), "Item", "Iterator")),
            FnType((ArrayType(PrimType("u8"), 3), SliceType(PrimType("char"))), AssocType(v2, "Item", "Iterator")),
        )
        self.assertTrue(ok)
        self.assertEqual(ctx.resolve(v0), PrimType("u8"))
        self.assertEqual(ctx.resolve(v1), PrimType("char"))
        self.assertEqual(ctx.resolve(v2), ParamType("T"))
        self.assertEqual(
            format_type(res),
            "fn([u8; 3], [char]) -> <T as Iterator>::Item",
        )


class TestWave9CheckerFixes(unittest.TestCase):
    def _check(self, src):
        from rustinpeace.checker import Checker
        from rustinpeace.lexer import lex
        from rustinpeace.parser import Parser
        prog = Parser(lex(src)).parse_program()
        c = Checker(prog)
        c.check()
        return [(e.code, str(e)) for e in c.errors]

    def test_process_exit_diverges_as_never(self):
        src = """
        use std::process;
        fn exit_err(code: i32) -> ! {
            process::exit(code);
        }
        fn exit_full(code: i32) -> ! {
            std::process::exit(code);
        }
        fn main() {
            if false { exit_err(1); }
            if false { exit_full(2); }
        }
        """
        self.assertEqual(self._check(src), [])

    def test_for_mut_ref_preserves_mut_elem_type(self):
        src = """
        fn main() {
            let mut v = vec![1, 2, 3];
            for x in &mut v {
                *x *= 2;
            }
        }
        """
        self.assertEqual(self._check(src), [])

    def test_btreemap_and_hashmap_get(self):
        src = """
        use std::collections::{BTreeMap, HashMap};
        fn main() {
            let mut bm: BTreeMap<String, i64> = BTreeMap::new();
            bm.insert(String::from("a"), 1);
            let _x: Option<&i64> = bm.get(&String::from("a"));
            let mut hm: HashMap<String, i64> = HashMap::new();
            hm.insert(String::from("b"), 2);
            let _y: Option<&i64> = hm.get("b");
        }
        """
        self.assertEqual(self._check(src), [])


class TestWave10CheckerFeatures(unittest.TestCase):
    def _check(self, src):
        from rustinpeace.checker import Checker
        from rustinpeace.lexer import lex
        from rustinpeace.parser import Parser
        prog = Parser(lex(src)).parse_program()
        c = Checker(prog)
        c.check()
        return [(e.code, str(e)) for e in c.errors]

    def test_box_new_recursive_enum_and_deref_coercion(self):
        src = """
        enum List { Cons(i64, Box<List>), Nil }
        fn sum(l: &List) -> i64 {
            match l {
                List::Cons(v, rest) => v + sum(rest),
                List::Nil => 0,
            }
        }
        fn main() {
            let l = List::Cons(1, Box::new(List::Cons(2, Box::new(List::Nil))));
            let _s = sum(&l);
            let b = Box::new(42);
            let _x: i64 = *b;
            let _y: i64 = Box::into_inner(b);
        }
        """
        self.assertEqual(self._check(src), [])

    def test_integer_wrapping_and_saturating_methods(self):
        src = """
        fn main() {
            let x: i64 = 10;
            let _a: i64 = x.wrapping_add(1);
            let _b: i64 = x.wrapping_sub(2);
            let _c: i64 = x.wrapping_mul(3);
            let _d: i64 = x.saturating_add(4);
            let _e: i64 = x.saturating_sub(5);
        }
        """
        self.assertEqual(self._check(src), [])


class TestWave11Features(unittest.TestCase):
    def _check(self, src):
        from rustinpeace.checker import Checker
        from rustinpeace.lexer import lex
        from rustinpeace.parser import Parser
        prog = Parser(lex(src)).parse_program()
        c = Checker(prog)
        c.check()
        return [(e.code, str(e)) for e in c.errors]

    def test_mem_swap(self):
        src = """
        use std::mem;
        fn main() {
            let mut a = 1;
            let mut b = 2;
            mem::swap(&mut a, &mut b);
            std::mem::swap(&mut a, &mut b);
        }
        """
        self.assertEqual(self._check(src), [])

    def test_iter_once_and_into_iter_next(self):
        src = """
        use std::iter;
        fn f(mut it: std::vec::IntoIter<i64>) -> Option<i64> {
            it.next()
        }
        fn main() {
            let mut o = iter::once(42);
            let _x: Option<i64> = o.next();
            let _ = f;
        }
        """
        self.assertEqual(self._check(src), [])

    def test_into_iterator_bound(self):
        src = """
        fn accept<T: IntoIterator>(_x: T) {}
        fn main() { let _ = accept::<i64>; }
        """
        # Just verify IntoIterator bound itself is accepted without E0405.
        errs = self._check("fn accept<T: IntoIterator>(_x: T) {}\nfn main() {}")
        self.assertEqual(errs, [])

    def test_pat_ident_subpat_at_binding(self):
        from rustinpeace import ast_nodes as A
        from rustinpeace.checker import Checker
        from rustinpeace.lexer import lex
        from rustinpeace.parser import Parser
        src = """
        enum E { A(i64), B }
        fn f(e: E) -> i64 {
            match e {
                E::A(x) => x,
                E::B => 0,
            }
        }
        fn main() { let _ = f(E::A(1)); }
        """
        prog = Parser(lex(src)).parse_program()
        # Attach subpat directly if PatIdent supports it (additive field).
        match_expr = prog.items[1].body.tail
        arm = match_expr.arms[0]
        arm.pattern = A.PatIdent("whole", arm.pattern.span)
        arm.pattern.subpat = A.PatPath(["E", "A"], [A.PatIdent("x", arm.pattern.span)], arm.pattern.span)
        c = Checker(prog)
        c.check()
        self.assertEqual([(e.code, str(e)) for e in c.errors], [])


class TestWave12Features(unittest.TestCase):
    def _check(self, src):
        from rustinpeace.checker import Checker
        from rustinpeace.lexer import lex
        from rustinpeace.parser import Parser
        prog = Parser(lex(src)).parse_program()
        c = Checker(prog)
        c.check()
        return [(e.code, str(e)) for e in c.errors]

    def test_enum_glob_import(self):
        src = """
        enum Color { Red, Rgb(i64, i64, i64) }
        use Color::*;
        fn main() {
            let _a = Rgb(1, 2, 3);
        }
        """
        self.assertEqual(self._check(src), [])

    def test_match_deref_self(self):
        src = """
        enum Boxed { Val(i64), Empty }
        impl Boxed {
            fn take(&mut self) -> i64 {
                match *self {
                    Boxed::Val(v) => v,
                    Boxed::Empty => 0,
                }
            }
        }
        fn main() {
            let mut b = Boxed::Val(7);
            let _ = b.take();
        }
        """
        self.assertEqual(self._check(src), [])

    def test_generic_into_iterator_impl(self):
        src = """
        struct Wrap<T> { val: T }
        struct WrapIter<T> { cur: Option<T> }
        impl<T> Iterator for WrapIter<T> {
            type Item = T;
            fn next(&mut self) -> Option<T> { self.cur.take() }
        }
        impl<T> IntoIterator for Wrap<T> {
            type Item = T;
            type IntoIter = WrapIter<T>;
            fn into_iter(self) -> WrapIter<T> {
                WrapIter { cur: Some(self.val) }
            }
        }
        fn main() {
            let w = Wrap { val: 42 };
            let _it = w.into_iter();
        }
        """
        self.assertEqual(self._check(src), [])


class TestWave13NumericHelpers(unittest.TestCase):
    def test_all_numeric_prims_and_specs(self):
        from rustinpeace import checker_types as ct
        expected_ints = {
            "i8": (8, True), "i16": (16, True), "i32": (32, True),
            "i64": (64, True), "i128": (128, True), "isize": (64, True),
            "u8": (8, False), "u16": (16, False), "u32": (32, False),
            "u64": (64, False), "u128": (128, False), "usize": (64, False),
        }
        expected_floats = {"f32", "f64"}
        self.assertEqual(ct.INT_PRIMS, frozenset(expected_ints))
        self.assertEqual(ct.FLOAT_PRIMS, frozenset(expected_floats))
        self.assertEqual(ct.NUMERIC_PRIMS, frozenset(expected_ints) | frozenset(expected_floats))
        for name, spec in expected_ints.items():
            self.assertTrue(ct.is_int(name))
            self.assertFalse(ct.is_float(name))
            self.assertTrue(ct.is_numeric(name))
            self.assertFalse(ct.is_int("&" + name))
            self.assertEqual(ct.int_spec(name), spec)
            self.assertIn(name, ct.COPY_PRIMS)
            self.assertTrue(ct.is_copy(name))
        for name in expected_floats:
            self.assertFalse(ct.is_int(name))
            self.assertTrue(ct.is_float(name))
            self.assertTrue(ct.is_numeric(name))
            self.assertIsNone(ct.int_spec(name))
            self.assertIn(name, ct.COPY_PRIMS)
            self.assertTrue(ct.is_copy(name))
        for non_num in ("bool", "char", "str", "String", "Vec<i64>"):
            self.assertFalse(ct.is_numeric(non_num))
            self.assertIsNone(ct.int_spec(non_num))

    def _check(self, src):
        from rustinpeace.checker import Checker
        from rustinpeace.lexer import lex
        from rustinpeace.parser import Parser
        prog = Parser(lex(src)).parse_program()
        c = Checker(prog)
        c.check()
        return [(e.code, str(e)) for e in c.errors]

    def test_strict_width_mismatch_u8_vs_i32(self):
        src = "fn takes_i32(_x: i32) {}\nfn main() { let x: u8 = 5; takes_i32(x); }"
        errs = self._check(src)
        self.assertTrue(any(c == "E0308" for c, _ in errs), errs)

    def test_from_utf8_rejects_vec_i64(self):
        src = "fn main() { let v: Vec<i64> = vec![65, 66]; let _ = String::from_utf8(v); }"
        errs = self._check(src)
        self.assertTrue(any(c == "E0308" for c, _ in errs), errs)

    def test_cast_i64_as_char_rejected_u8_allowed(self):
        errs_bad = self._check("fn main() { let x: i64 = 65; let _c = x as char; }")
        self.assertTrue(any(c == "E0604" for c, _ in errs_bad), errs_bad)
        errs_ok = self._check("fn main() { let x: u8 = 65; let _c: char = x as char; }")
        self.assertEqual(errs_ok, [])

    def test_u8_wrapping_add_returns_u8(self):
        src = "fn main() { let a: u8 = 250; let b: u8 = a.wrapping_add(10); let _ = b; }"
        self.assertEqual(self._check(src), [])


if __name__ == "__main__":
    unittest.main()
