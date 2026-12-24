"""Unit tests for RustInPeace frontend upgrades (lexer/parser/ast_nodes)."""
import unittest

from rustinpeace import ast_nodes as A
from rustinpeace.diagnostics import CompileError
from rustinpeace.lexer import lex
from rustinpeace.parser import Parser


def parse(src: str) -> A.Program:
    return Parser(lex(src, "test.rs")).parse_program()


def parse_fn_body(body: str) -> A.Block:
    prog = parse(f"fn main() {{ {body} }}")
    return prog.items[0].body


class WriteMacroTests(unittest.TestCase):
    def test_write_with_fmt_only(self):
        block = parse_fn_body('write!(buf, "hello");')
        expr = block.stmts[0].expr
        self.assertIsInstance(expr, A.WriteMacro)
        self.assertFalse(expr.newline)
        self.assertEqual(expr.fmt, "hello")
        self.assertEqual(expr.args, [])
        self.assertIsInstance(expr.target, A.Ident)
        self.assertEqual(expr.target.name, "buf")

    def test_write_with_args_and_trailing_comma(self):
        block = parse_fn_body('write!(&mut out, "{} = {}", k, v,);')
        expr = block.stmts[0].expr
        self.assertIsInstance(expr, A.WriteMacro)
        self.assertFalse(expr.newline)
        self.assertIsInstance(expr.target, A.Unary)
        self.assertEqual(expr.target.op, "&mut")
        self.assertEqual(expr.fmt, "{} = {}")
        self.assertEqual(len(expr.args), 2)

    def test_writeln_without_fmt(self):
        for body in ("writeln!(buf);", "writeln!(buf,);"):
            block = parse_fn_body(body)
            expr = block.stmts[0].expr
            self.assertIsInstance(expr, A.WriteMacro)
            self.assertTrue(expr.newline)
            self.assertIsNone(expr.fmt)
            self.assertEqual(expr.args, [])

    def test_writeln_with_fmt_and_args(self):
        block = parse_fn_body('writeln!(buf, "n={}", 42);')
        expr = block.stmts[0].expr
        self.assertIsInstance(expr, A.WriteMacro)
        self.assertTrue(expr.newline)
        self.assertEqual(expr.fmt, "n={}")
        self.assertEqual(len(expr.args), 1)
        self.assertIsInstance(expr.args[0], A.IntLit)
        self.assertEqual(expr.args[0].value, 42)

    def test_write_macro_span(self):
        src = 'fn main() {\n    writeln!(buf, "hi");\n}\n'
        expr = parse(src).items[0].body.stmts[0].expr
        self.assertEqual((expr.span.line, expr.span.col), (2, 5))
        self.assertEqual((expr.span.end_line, expr.span.end_col), (2, 24))
        self.assertEqual(expr.span.file, "test.rs")

    def test_write_macro_errors(self):
        bad = [
            ("write!();", "E0061"),
            ("writeln!();", "E0061"),
            ("write!(buf);", "E0061"),
            ("write!(buf,);", "E0061"),
            ("write!(buf, fmt_var);", None),
            ("writeln!(buf, fmt_var);", None),
            ('write![buf, "x"];', None),
        ]
        for body, code in bad:
            with self.subTest(body=body):
                with self.assertRaises(CompileError) as ctx:
                    parse_fn_body(body)
                if code is not None:
                    self.assertEqual(ctx.exception.code, code)


class TryMacroTests(unittest.TestCase):
    def test_try_macro_desugars_like_question_mark(self):
        b_macro = parse_fn_body("let x = try!(foo(1));")
        b_op = parse_fn_body("let x = foo(1)?;")
        e_macro = b_macro.stmts[0].value
        e_op = b_op.stmts[0].value
        self.assertIsInstance(e_macro, A.TryExpr)
        self.assertIsInstance(e_op, A.TryExpr)
        self.assertEqual(type(e_macro.expr), type(e_op.expr))
        self.assertEqual(e_macro.expr.callee.name, e_op.expr.callee.name)
        self.assertEqual(e_macro.expr.args[0].value, e_op.expr.args[0].value)

    def test_try_macro_trailing_comma_and_nesting(self):
        block = parse_fn_body("let x = try!(try!(a.b(1),));")
        outer = block.stmts[0].value
        self.assertIsInstance(outer, A.TryExpr)
        self.assertIsInstance(outer.expr, A.TryExpr)
        self.assertIsInstance(outer.expr.expr, A.MethodCall)

    def test_try_macro_span(self):
        src = "fn main() {\n    let x = try!(f());\n}\n"
        expr = parse(src).items[0].body.stmts[0].value
        self.assertEqual((expr.span.line, expr.span.col), (2, 13))
        self.assertEqual((expr.span.end_line, expr.span.end_col), (2, 22))

    def test_try_macro_errors(self):
        for body in ("try!();", "try!(a, b);", "try![a];"):
            with self.subTest(body=body):
                with self.assertRaises(CompileError):
                    parse_fn_body(body)


class RangeTests(unittest.TestCase):
    def test_all_range_forms_in_let(self):
        cases = [
            ("let r = ..;", None, None, False),
            ("let r = 1..;", 1, None, False),
            ("let r = ..5;", None, 5, False),
            ("let r = ..=5;", None, 5, True),
            ("let r = 1..5;", 1, 5, False),
            ("let r = 1..=5;", 1, 5, True),
        ]
        for body, start_val, end_val, incl in cases:
            with self.subTest(body=body):
                r = parse_fn_body(body).stmts[0].value
                self.assertIsInstance(r, A.Range)
                self.assertEqual(r.inclusive, incl)
                if start_val is None:
                    self.assertIsNone(r.start)
                else:
                    self.assertEqual(r.start.value, start_val)
                if end_val is None:
                    self.assertIsNone(r.end)
                else:
                    self.assertEqual(r.end.value, end_val)

    def test_range_precedence(self):
        r1 = parse_fn_body("let r = a + 1..b * 2;").stmts[0].value
        self.assertIsInstance(r1.start, A.Binary)
        self.assertEqual(r1.start.op, "+")
        self.assertIsInstance(r1.end, A.Binary)
        self.assertEqual(r1.end.op, "*")

        r2 = parse_fn_body("let r = ..=a + 1;").stmts[0].value
        self.assertIsNone(r2.start)
        self.assertTrue(r2.inclusive)
        self.assertIsInstance(r2.end, A.Binary)

        r3 = parse_fn_body("let r = a + 1..;").stmts[0].value
        self.assertIsInstance(r3.start, A.Binary)
        self.assertIsNone(r3.end)

    def test_ranges_in_calls_and_for(self):
        call = parse_fn_body("foo(.., 1.., ..5, ..=5, 1..5, 1..=5);").stmts[0].expr
        self.assertEqual(len(call.args), 6)
        self.assertTrue(all(isinstance(a, A.Range) for a in call.args))

        for_stmt = parse_fn_body("for i in 0.. { break; }").stmts[0]
        self.assertIsInstance(for_stmt, A.For)
        self.assertIsInstance(for_stmt.iter, A.Range)
        self.assertEqual(for_stmt.iter.start.value, 0)
        self.assertIsNone(for_stmt.iter.end)

    def test_ranges_in_slice_brackets(self):
        for body in ("v[..];", "v[1..];", "v[..5];", "v[..=5];", "v[1..5];", "v[1..=5];"):
            with self.subTest(body=body):
                idx = parse_fn_body(body).stmts[0].expr
                self.assertIsInstance(idx, A.Index)
                self.assertIsInstance(idx.index, A.Range)

    def test_range_spans(self):
        src = "fn main() {\n    let a = ..;\n    let b = ..=10;\n    let c = 2..;\n    let d = 1..9;\n}\n"
        stmts = parse(src).items[0].body.stmts
        self.assertEqual((stmts[0].value.span.col, stmts[0].value.span.end_col), (13, 15))
        self.assertEqual((stmts[1].value.span.col, stmts[1].value.span.end_col), (13, 18))
        self.assertEqual((stmts[2].value.span.col, stmts[2].value.span.end_col), (13, 16))
        self.assertEqual((stmts[3].value.span.col, stmts[3].value.span.end_col), (13, 17))

    def test_inclusive_range_without_end_errors(self):
        for body in ("let r = ..=;", "let r = 1..=;", "v[..=];", "v[1..=];"):
            with self.subTest(body=body):
                with self.assertRaises(CompileError):
                    parse_fn_body(body)


class ExternCrateTests(unittest.TestCase):
    def test_lexer_keywords(self):
        toks = lex("extern crate foo as bar;")
        self.assertEqual([t.kind for t in toks[:5]], ["EXTERN", "CRATE", "IDENT", "AS", "IDENT"])

    def test_extern_crate_basic_and_alias(self):
        prog = parse("extern crate serde;\nextern crate foo as bar;\nextern crate qux as _;")
        self.assertEqual(len(prog.items), 3)
        self.assertIsInstance(prog.items[0], A.ExternCrate)
        self.assertEqual((prog.items[0].name, prog.items[0].alias), ("serde", None))
        self.assertEqual((prog.items[1].name, prog.items[1].alias), ("foo", "bar"))
        self.assertEqual((prog.items[2].name, prog.items[2].alias), ("qux", "_"))

    def test_extern_crate_span_and_attrs(self):
        prog = parse("#[allow(unused)]\nextern crate foo as bar;\n")
        item = prog.items[0]
        self.assertEqual(item.allows, ["unused"])
        self.assertEqual((item.span.line, item.span.col), (2, 1))
        self.assertEqual((item.span.end_line, item.span.end_col), (2, 25))

    def test_extern_crate_rejects_derive(self):
        with self.assertRaises(CompileError):
            parse("#[derive(Debug)] extern crate foo;")


class UseTreeTests(unittest.TestCase):
    def test_use_self_and_item(self):
        items = parse("use std::io::{self, Write};").items
        self.assertEqual([u.path for u in items], [["std", "io", "self"], ["std", "io", "Write"]])
        self.assertEqual([u.alias for u in items], [None, None])

    def test_use_nested_trees_and_aliases(self):
        src = "use std::{io::{self, Read as R, Write,}, fs::File, collections::*};"
        items = parse(src).items
        got = [(u.path, u.alias) for u in items]
        self.assertEqual(
            got,
            [
                (["std", "io", "self"], None),
                (["std", "io", "Read"], "R"),
                (["std", "io", "Write"], None),
                (["std", "fs", "File"], None),
                (["std", "collections", "*"], None),
            ],
        )

    def test_use_leading_colons_crate_and_super(self):
        src = "use ::std::io::Write;\nuse crate::foo::bar;\nuse super::baz;"
        items = parse(src).items
        self.assertEqual(
            [u.path for u in items],
            [["std", "io", "Write"], ["crate", "foo", "bar"], ["super", "baz"]],
        )

    def test_use_empty_braces(self):
        items = parse("use std::{};").items
        self.assertEqual(items, [])

    def test_use_span(self):
        src = "use std::io::{self, Write};\n"
        items = parse(src).items
        for u in items:
            self.assertEqual((u.span.line, u.span.col), (1, 1))
            self.assertEqual((u.span.end_line, u.span.end_col), (1, 28))


class RefPatternAndCfgAttrTests(unittest.TestCase):
    def test_ref_and_ref_mut_patterns(self):
        b = parse_fn_body("""
        match x {
            ref a => a,
            ref mut b => b,
            Enum::Var(ref mut v_iter) => v_iter,
            _ => x,
        };
        """)
        arms = b.stmts[0].expr.arms
        p0, p1, p2 = arms[0].pattern, arms[1].pattern, arms[2].pattern
        self.assertIsInstance(p0, A.PatIdent)
        self.assertEqual((p0.name, p0.is_ref, p0.is_mut), ("a", True, False))
        self.assertIsInstance(p1, A.PatIdent)
        self.assertEqual((p1.name, p1.is_ref, p1.is_mut), ("b", True, True))
        self.assertIsInstance(p2, A.PatPath)
        self.assertEqual(p2.parts, ["Enum", "Var"])
        sub = p2.sub[0]
        self.assertIsInstance(sub, A.PatIdent)
        self.assertEqual((sub.name, sub.is_ref, sub.is_mut), ("v_iter", True, True))

    def test_cfg_test_attribute_accepted(self):
        prog = parse("#[cfg(test)]\nmod tests {\n    #[test]\n    fn helper() {}\n}\n")
        self.assertEqual(len(prog.items), 1)
        self.assertIsInstance(prog.items[0], A.ModDecl)
        self.assertEqual(prog.items[0].name, "tests")
        self.assertEqual(len(prog.items[0].items), 1)

    def test_at_binding_patterns_and_patident_subpat(self):
        b = parse_fn_body("""
        match x {
            leaf @ List::Leaf(_) => leaf,
            node @ List::Node(_) => node,
            ref mut r @ List::Leaf(_) => r,
            plain => plain,
        };
        """)
        arms = b.stmts[0].expr.arms
        p0, p1, p2, p3 = [a.pattern for a in arms]
        self.assertIsInstance(p0, A.PatAt)
        self.assertEqual(p0.name, "leaf")
        self.assertIsInstance(p0.sub, A.PatPath)
        self.assertIsInstance(p1, A.PatAt)
        self.assertEqual(p1.name, "node")
        self.assertIsInstance(p1.sub, A.PatPath)
        self.assertIsInstance(p2, A.PatIdent)
        self.assertEqual((p2.name, p2.is_ref, p2.is_mut), ("r", True, True))
        self.assertIsInstance(p2.subpat, A.PatPath)
        self.assertIsInstance(p3, A.PatIdent)
        self.assertIsNone(p3.subpat)


    def test_numeric_width_annotations_preserved(self):
        prims = (
            "i8", "i16", "i32", "i64", "i128", "isize",
            "u8", "u16", "u32", "u64", "u128", "usize",
            "f32", "f64",
        )
        for p in prims:
            with self.subTest(prim=p):
                prog = parse(f"fn f(x: {p}) -> {p} {{ let y: {p} = x; y }}")
                fn = prog.items[0]
                self.assertEqual(fn.params[0].ty, p)
                self.assertEqual(fn.ret, p)
                self.assertEqual(fn.body.stmts[0].ty, p)


if __name__ == "__main__":
    unittest.main()
