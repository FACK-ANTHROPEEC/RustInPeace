"""Invariants for compilation and execution fast paths, independent of host speed."""
import ast
import io
import unittest
from contextlib import redirect_stdout

from rustinpeace import compile_source
from rustinpeace.lexer import MULTI, lex
from rustinpeace.parser import Parser
from rustinpeace.runtime_source import _dependencies, _runtime_index, link_runtime


class FastPathTests(unittest.TestCase):
    def test_lazy_dependencies_agree_with_ast_for_every_helper(self):
        index = _runtime_index()
        for name, definition in index.items():
            with self.subTest(name=name):
                reads = {node.id for node in ast.walk(ast.parse(definition))
                         if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)}
                self.assertEqual(_dependencies(name), reads & index.keys())

    def test_references_in_nested_scopes_and_decorators(self):
        body = """\
@_rp_functools.total_ordering
class Example:
    def f(self, arg=_rp_os):
        return lambda xs: [_rp_wrap_int(x) for x in xs]
    text = '_rp_binary_search'
"""
        code = link_runtime(body)
        self.assertIn("import functools as _rp_functools", code)
        self.assertIn("import os as _rp_os", code)
        self.assertIn("def _rp_wrap_int(", code)
        self.assertNotIn("def _rp_binary_search(", code)

    def test_operator_dispatch_and_eof(self):
        source = "π\n" + " ".join(MULTI)
        tokens = lex(source)
        self.assertEqual([t.kind for t in tokens[1:-1]], MULTI)
        self.assertEqual(tokens[0].end_col, 2)
        for token in tokens[1:-1]:
            self.assertEqual(token.line, 2)
            self.assertEqual(token.end_col - token.col, len(token.text))
        parser = Parser(tokens)
        self.assertIs(parser.peek(500), tokens[-1])
        parser.i = len(tokens)
        self.assertTrue(parser.at("EOF"))

    def run_main(self, source, expected, release=False):
        script = compile_source(source, release=release)
        scope = {"__name__": "fixture"}
        exec(script, scope)
        output = io.StringIO()
        with redirect_stdout(output):
            scope["main"]()
        self.assertEqual(output.getvalue(), expected)
        return script

    def test_local_collisions_with_globals_and_nested_scopes(self):
        source = """
            fn value() -> i32 { 10 }
            fn value_1() -> i32 { 3 }
            fn main() {
                let value = value();
                {
                    let value = value + value_1();
                    let value = value + 2;
                    println!("{value}");
                }
                println!("{value} {}", value_1());
            }
        """
        self.run_main(source, "15\n10 3\n")

    def test_wrapping_specialization_preserves_order_and_width(self):
        source = """
            fn trace(n: i8) -> i8 { print!("{n} "); n }
            fn main() {
                let x = trace(127).wrapping_add(trace(1));
                let y = x.wrapping_neg().wrapping_mul(3).wrapping_sub(1);
                let z = !((y as u8).wrapping_add(200));
                println!("{x} {y} {z} {}", (255u8 as i8).wrapping_neg());
            }
        """
        expected = "127 1 -128 127 184 1\n"
        self.run_main(source, expected)
        code = self.run_main(source, expected, release=True)
        self.assertEqual(code.count("def _rp_narrow_i8("), 1)
        self.assertNotIn("def _rp_wrap_int(", code)
        self.assertNotIn("def _rp_inot_w(", code)
