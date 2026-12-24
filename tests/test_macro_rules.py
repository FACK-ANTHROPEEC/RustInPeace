"""Unit tests for `$` tokenizing and declarative `macro_rules!` parsing."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from rustinpeace import ast_nodes as A
from rustinpeace.diagnostics import CompileError
from rustinpeace.lexer import lex
from rustinpeace.parser import Parser


def parse(src: str) -> A.Program:
    return Parser(lex(src)).parse_program()


class DollarLexerTest(unittest.TestCase):
    def test_dollar_token_kind_and_span(self):
        toks = lex("$( $x:tt )")
        dollars = [t for t in toks if t.kind == "DOLLAR"]
        self.assertEqual(len(dollars), 2)
        self.assertEqual(dollars[0].text, "$")
        self.assertEqual((dollars[0].line, dollars[0].col), (1, 1))
        self.assertEqual((dollars[0].end_line, dollars[0].end_col), (1, 2))
        self.assertEqual((dollars[1].line, dollars[1].col), (1, 4))


class MacroRulesParserTest(unittest.TestCase):
    def test_single_arm_braces(self):
        prog = parse('macro_rules! say_hi { () => { println!("hi"); }; }')
        self.assertEqual(len(prog.items), 1)
        m = prog.items[0]
        self.assertIsInstance(m, A.MacroRules)
        self.assertEqual(m.name, "say_hi")
        self.assertEqual(len(m.rules), 1)
        self.assertEqual(m.rules[0]["pattern"], [])
        self.assertTrue(len(m.rules[0]["body"]) > 0)
        self.assertIsNotNone(m.span)

    def test_multi_arm_optional_trailing_semicolon(self):
        src = """
        macro_rules! my_vec {
            () => { Vec::new() };
            ($($x:expr),+ $(,)?) => {{
                let mut v = Vec::new();
                $( v.push($x); )+
                v
            }}
        }
        """
        prog = parse(src)
        m = prog.items[0]
        self.assertIsInstance(m, A.MacroRules)
        self.assertEqual(m.name, "my_vec")
        self.assertEqual(len(m.rules), 2)
        pat_kinds = [t.kind for t in m.rules[1]["pattern"]]
        self.assertIn("DOLLAR", pat_kinds)
        self.assertIn("(", pat_kinds)
        self.assertIn(")", pat_kinds)

    def test_square_and_paren_delimiters(self):
        prog = parse("macro_rules! brk [ [$x:expr] => ($x + 1); ];")
        m = prog.items[0]
        self.assertIsInstance(m, A.MacroRules)
        self.assertEqual(m.name, "brk")
        self.assertEqual(len(m.rules), 1)

        prog2 = parse("macro_rules! prn ( ($x:ident) => [$x] );")
        m2 = prog2.items[0]
        self.assertIsInstance(m2, A.MacroRules)
        self.assertEqual(m2.name, "prn")
        self.assertEqual(len(m2.rules), 1)

    def test_errors_on_malformed_macro_rules(self):
        with self.assertRaises(CompileError):
            parse("macro_rules! bad { () => { 1 }")
        with self.assertRaises(CompileError):
            parse("macro_rules! bad { () { 1 }; }")
        with self.assertRaises(CompileError):
            parse("macro_rules! bad { (] => { 1 }; }")
        with self.assertRaises(CompileError):
            parse("#[derive(Clone)]\nmacro_rules! bad { () => {}; }")

    def test_parse_palindrome_candidate(self):
        cand = ROOT / "target" / "candidates" / "palindrome-detection-1.rs"
        if not cand.is_file():
            self.skipTest("palindrome-detection-1.rs candidate not present")
        src = cand.read_text(encoding="utf-8")
        toks = lex(src)
        self.assertTrue(any(t.kind == "DOLLAR" for t in toks))
        # Parse the declaration prefix (fn is_palindrome + macro_rules! test)
        prefix = src.split("fn main()", 1)[0]
        prog = parse(prefix)
        self.assertEqual(len(prog.items), 2)
        self.assertIsInstance(prog.items[0], A.FnDecl)
        self.assertEqual(prog.items[0].name, "is_palindrome")
        self.assertIsInstance(prog.items[1], A.MacroRules)
        self.assertEqual(prog.items[1].name, "test")
        self.assertEqual(len(prog.items[1].rules), 1)
        self.assertIn("DOLLAR", [t.kind for t in prog.items[1].rules[0]["pattern"]])
        self.assertIn("DOLLAR", [t.kind for t in prog.items[1].rules[0]["body"]])
        # Full file now advances past lexer and macro_rules! to macro expansion
        with self.assertRaisesRegex(CompileError, "cannot find macro `test!`"):
            parse(src)


if __name__ == "__main__":
    unittest.main()
