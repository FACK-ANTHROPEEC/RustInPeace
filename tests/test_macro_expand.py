"""Unit tests for the pure-stdlib declarative `macro_rules!` expander."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from rustinpeace import ast_nodes as A
from rustinpeace.diagnostics import CompileError
from rustinpeace.lexer import lex
from rustinpeace.macro_expand import MacroExpander, expand_invocation, expand_macros
from rustinpeace.parser import Parser


def _toks(src: str):
    return [t for t in lex(src) if t.kind != "EOF"]


def _parse_macro(src: str) -> A.MacroRules:
    prog = Parser(lex(src)).parse_program()
    assert isinstance(prog.items[0], A.MacroRules)
    return prog.items[0]


def _texts(toks):
    return [t.text for t in toks]


class FragmentSpecTest(unittest.TestCase):
    def test_expr_ident_literal_tt(self):
        m = _parse_macro("macro_rules! mk { ($name:ident = $val:expr) => { let $name = $val; }; }")
        out = expand_invocation(m, _toks("x = 1 + 2 * 3"))
        self.assertEqual(_texts(out), ["let", "x", "=", "1", "+", "2", "*", "3", ";"])

        ml = _parse_macro("macro_rules! lit { ($v:literal) => { $v }; }")
        self.assertEqual(_texts(expand_invocation(ml, _toks("-42"))), ["-", "42"])
        with self.assertRaises(CompileError):
            expand_invocation(ml, _toks("not_a_literal"))

        mt = _parse_macro("macro_rules! wrap { ($t:tt) => { [$t] }; }")
        self.assertEqual(_texts(expand_invocation(mt, _toks("(a, b)"))), ["[", "(", "a", ",", "b", ")", "]"])

    def test_ty_stmt_block_pat(self):
        mty = _parse_macro("macro_rules! ty_of { ($t:ty) => { let _x: $t; }; }")
        out = expand_invocation(mty, _toks("HashMap<String, Vec<i64>>"))
        self.assertEqual(
            _texts(out),
            ["let", "__rip_m1__x", ":", "HashMap", "<", "String", ",", "Vec", "<", "i64", ">", ">", ";"],
        )

        mblk = _parse_macro("macro_rules! run_blk { ($b:block) => { $b }; }")
        self.assertEqual(_texts(expand_invocation(mblk, _toks("{ let a = 1; a }"))), ["{", "let", "a", "=", "1", ";", "a", "}"])

        mpat = _parse_macro("macro_rules! arm { ($p:pat => $e:expr) => { match v { $p => $e } }; }")
        self.assertEqual(
            _texts(expand_invocation(mpat, _toks("Some(x) => x + 1"))),
            ["match", "v", "{", "Some", "(", "x", ")", "=>", "x", "+", "1", "}"],
        )

        mstmt = _parse_macro("macro_rules! do_stmt { ($s:stmt) => { { $s } }; }")
        self.assertEqual(
            _texts(expand_invocation(mstmt, _toks("let a = 1;"))),
            ["{", "let", "a", "=", "1", ";", "}"],
        )


class MultiArmAndRepetitionTest(unittest.TestCase):
    def test_multi_arm_dispatch_first_wins(self):
        m = _parse_macro("""
        macro_rules! my_vec {
            () => { Vec::new() };
            ($elem:expr; $n:expr) => { repeat($elem, $n) };
            ($($x:expr),+ $(,)?) => { { let mut v = Vec::new(); $(v.push($x);)+ v } };
        }
        """)
        self.assertEqual(_texts(expand_invocation(m, _toks(""))), ["Vec", "::", "new", "(", ")"])
        self.assertEqual(_texts(expand_invocation(m, _toks("0; 5"))), ["repeat", "(", "0", ",", "5", ")"])
        out = expand_invocation(m, _toks("1, 2, 3,"))
        self.assertEqual(_texts(out).count("push"), 3)

        # No matching arm raises CompileError
        m_strict = _parse_macro("macro_rules! only_id { ($x:ident) => { $x }; }")
        with self.assertRaises(CompileError):
            expand_invocation(m_strict, _toks("123"))

    def test_repetition_with_separator_in_output(self):
        m = _parse_macro("macro_rules! tuple_of { ($($e:expr),*) => { ($($e),*) }; }")
        self.assertEqual(_texts(expand_invocation(m, _toks(""))), ["(", ")"])
        self.assertEqual(
            _texts(expand_invocation(m, _toks("1, 2, 3"))),
            ["(", "1", ",", "2", ",", "3", ")"],
        )

    def test_optional_repetition_question_mark(self):
        m = _parse_macro("macro_rules! opt { ($a:expr $(, $b:expr)?) => { ($a $(, $b)?) }; }")
        self.assertEqual(_texts(expand_invocation(m, _toks("1"))), ["(", "1", ")"])
        self.assertEqual(_texts(expand_invocation(m, _toks("1, 2"))), ["(", "1", ",", "2", ")"])


class RecursionAndEndToEndTest(unittest.TestCase):
    def test_nested_macro_invocations(self):
        src = """
        macro_rules! inner { ($x:expr) => { ($x + 1) }; }
        macro_rules! outer { ($x:expr) => { inner!($x) * 2 }; }
        fn main() { let y = outer!(5); }
        """
        expanded = expand_macros(lex(src))
        self.assertEqual(_texts([t for t in expanded if t.kind != "EOF"]),
                         ["fn", "main", "(", ")", "{", "let", "y", "=", "(", "5", "+", "1", ")", "*", "2", ";", "}"])
        prog = Parser(expanded).parse_program()
        self.assertEqual(len(prog.items), 1)
        self.assertIsInstance(prog.items[0], A.FnDecl)

    def test_recursion_limit_raises_compile_error(self):
        m = _parse_macro("macro_rules! boom { ($x:tt) => { boom!($x) }; }")
        expander = MacroExpander(macros=[m], max_depth=8)
        with self.assertRaisesRegex(CompileError, "recursion limit"):
            expander.expand_invocation(m, _toks("1"))

    def test_palindrome_candidate_end_to_end(self):
        cand = ROOT / "target" / "candidates" / "palindrome-detection-1.rs"
        if not cand.is_file():
            self.skipTest("palindrome-detection-1.rs candidate not present")
        src = cand.read_text(encoding="utf-8")
        expanded = expand_macros(lex(src))
        prog = Parser(expanded).parse_program()
        self.assertEqual(len(prog.items), 2)
        self.assertEqual(prog.items[0].name, "is_palindrome")
        self.assertEqual(prog.items[1].name, "main")
        # 9 test cases expanded into 9 println! calls inside main()
        main_stmts = prog.items[1].body.stmts
        self.assertEqual(len(main_stmts), 9)
        self.assertTrue(all(isinstance(s, A.ExprStmt) for s in main_stmts))


class HygieneTest(unittest.TestCase):
    def test_swap_like_does_not_capture_caller_tmp(self):
        from rustinpeace.cli import _compile
        from rustinpeace.macro_expand import preprocess_macros
        src = """
macro_rules! swap_like {
    ($a:expr, $b:expr) => {{
        let tmp = $a;
        $a = $b;
        $b = tmp;
    }};
}
fn main() {
    let mut tmp = 1;
    let mut y = 2;
    swap_like!(tmp, y);
    println!("{} {}", tmp, y);
}
"""
        pre = preprocess_macros(src)
        self.assertIn("__rip_m1_tmp", pre)
        # Caller's `tmp` must still compile cleanly without E0384.
        _compile(pre)

    def test_repeated_and_nested_hygiene_unique_gensyms(self):
        src = """
macro_rules! inc_via_tmp {
    ($x:expr) => {{
        let tmp = $x;
        tmp + 1
    }};
}
fn main() {
    let tmp = 10;
    let a = inc_via_tmp!(tmp);
    let b = inc_via_tmp!(a);
    let c = inc_via_tmp!(inc_via_tmp!(tmp));
    println!("{} {} {}", a, b, c);
}
"""
        from rustinpeace.macro_expand import preprocess_macros
        pre = preprocess_macros(src)
        self.assertIn("__rip_m1_tmp", pre)
        self.assertIn("__rip_m2_tmp", pre)
        self.assertIn("__rip_m3_tmp", pre)
        self.assertIn("__rip_m4_tmp", pre)


if __name__ == "__main__":
    unittest.main()
