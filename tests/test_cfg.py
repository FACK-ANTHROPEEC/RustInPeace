"""Unit tests for the simplified MIR-style CFG and dataflow module."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from rustinpeace import ast_nodes as A
from rustinpeace.cfg import (
    BasicBlock,
    Cfg,
    build_cfg,
    definite_return_check,
    find_unreachable_blocks,
    liveness_analysis,
    may_move_errors,
)
from rustinpeace.lexer import lex
from rustinpeace.parser import Parser


def _parse_fn(src: str, name: str = "main") -> A.FnDecl:
    prog = Parser(lex(src, "<test>")).parse_program()
    for item in prog.items:
        if isinstance(item, A.FnDecl) and item.name == name:
            return item
    raise AssertionError(f"function `{name}` not found in test source")


class CfgTests(unittest.TestCase):
    def test_linear_block_and_exit_terminator(self):
        fn = _parse_fn(
            "fn main() {\n"
            "    let x = 1;\n"
            "    let y = x + 2;\n"
            "}\n"
        )
        cfg = build_cfg(fn)
        self.assertEqual(cfg.fn_name, "main")
        self.assertEqual(cfg.entry, 0)
        self.assertEqual(len(cfg.blocks), 1)
        self.assertEqual(cfg.blocks[0].terminator, "exit")
        self.assertEqual(cfg.blocks[0].succs, [])
        self.assertEqual(find_unreachable_blocks(cfg), [])
        self.assertFalse(definite_return_check(cfg))

    def test_if_else_branch_and_join_edges(self):
        fn = _parse_fn(
            "fn f(c: bool) -> i64 {\n"
            "    let mut r = 0;\n"
            "    if c {\n"
            "        r = 1;\n"
            "    } else {\n"
            "        r = 2;\n"
            "    }\n"
            "    return r;\n"
            "}\n",
            name="f",
        )
        cfg = build_cfg(fn)
        entry = cfg.blocks[cfg.entry]
        self.assertEqual(entry.terminator, "branch")
        self.assertEqual(len(entry.succs), 2)
        then_id, else_id = entry.succs
        self.assertIn(cfg.entry, cfg.blocks[then_id].preds)
        self.assertIn(cfg.entry, cfg.blocks[else_id].preds)
        # Both branches converge into a single join block ending in `return`.
        self.assertEqual(cfg.blocks[then_id].succs, cfg.blocks[else_id].succs)
        join_id = cfg.blocks[then_id].succs[0]
        self.assertEqual(set(cfg.blocks[join_id].preds), {then_id, else_id})
        self.assertEqual(cfg.blocks[join_id].terminator, "return")
        self.assertTrue(definite_return_check(cfg))
        self.assertEqual(find_unreachable_blocks(cfg), [])

    def test_definite_return_check_false_without_else(self):
        fn = _parse_fn(
            "fn f(c: bool) -> i64 {\n"
            "    if c {\n"
            "        return 1;\n"
            "    }\n"
            "}\n",
            name="f",
        )
        cfg = build_cfg(fn)
        self.assertFalse(definite_return_check(cfg))

    def test_definite_return_check_true_with_diverge(self):
        fn = _parse_fn(
            "fn f(c: bool) -> i64 {\n"
            "    if c {\n"
            "        return 1;\n"
            "    } else {\n"
            '        panic!("boom");\n'
            "    }\n"
            "}\n",
            name="f",
        )
        cfg = build_cfg(fn)
        self.assertTrue(definite_return_check(cfg))
        terms = {bb.terminator for bb in cfg.blocks.values()}
        self.assertIn("return", terms)
        self.assertIn("diverge", terms)

    def test_loop_break_and_continue_edges(self):
        fn = _parse_fn(
            "fn main() {\n"
            "    let mut i = 0;\n"
            "    loop {\n"
            "        i += 1;\n"
            "        if i == 2 {\n"
            "            continue;\n"
            "        }\n"
            "        if i == 5 {\n"
            "            break;\n"
            "        }\n"
            "    }\n"
            "}\n"
        )
        cfg = build_cfg(fn)
        self.assertEqual(find_unreachable_blocks(cfg), [])
        # At least one block loops back (has a predecessor with a higher ID or itself).
        has_back_edge = any(
            succ <= bid for bid, bb in cfg.blocks.items() for succ in bb.succs
        )
        self.assertTrue(has_back_edge)
        # Infinite loop with break still has a reachable exit block.
        self.assertFalse(definite_return_check(cfg))

    def test_infinite_loop_without_break_diverges(self):
        fn = _parse_fn(
            "fn forever() {\n"
            "    loop {\n"
            "        let x = 1;\n"
            "    }\n"
            "}\n",
            name="forever",
        )
        cfg = build_cfg(fn)
        self.assertTrue(definite_return_check(cfg))

    def test_match_switch_terminator(self):
        fn = _parse_fn(
            "fn f(x: i64) -> i64 {\n"
            "    match x {\n"
            "        0 => return 10,\n"
            "        1 => return 20,\n"
            "        _ => return 30,\n"
            "    }\n"
            "}\n",
            name="f",
        )
        cfg = build_cfg(fn)
        self.assertEqual(cfg.blocks[cfg.entry].terminator, "switch")
        self.assertEqual(len(cfg.blocks[cfg.entry].succs), 3)
        self.assertTrue(definite_return_check(cfg))

    def test_find_unreachable_blocks_after_return(self):
        fn = _parse_fn(
            "fn f() -> i64 {\n"
            "    return 1;\n"
            "    let dead = 2;\n"
            "}\n",
            name="f",
        )
        cfg = build_cfg(fn)
        unreach = find_unreachable_blocks(cfg)
        self.assertEqual(len(unreach), 1)
        self.assertEqual(len(cfg.blocks[unreach[0]].stmts), 1)
        self.assertTrue(definite_return_check(cfg))

    def test_liveness_analysis_linear_and_branch(self):
        fn = _parse_fn(
            "fn f(c: bool, a: i64, b: i64) -> i64 {\n"
            "    let mut x = a;\n"
            "    if c {\n"
            "        x = b;\n"
            "    }\n"
            "    return x;\n"
            "}\n",
            name="f",
        )
        cfg = build_cfg(fn)
        live_in, live_out = liveness_analysis(cfg)
        # Entry needs `c`, `a`, `b` live on entry.
        self.assertTrue({"c", "a", "b"}.issubset(live_in[cfg.entry]))
        # Return block has empty live_out.
        ret_blocks = [bid for bid, bb in cfg.blocks.items() if bb.terminator == "return"]
        self.assertEqual(len(ret_blocks), 1)
        self.assertEqual(live_out[ret_blocks[0]], set())
        self.assertEqual(live_in[ret_blocks[0]], {"x"})

    def test_may_move_errors_branch_move(self):
        bad = _parse_fn(
            "fn bad(c: bool) {\n"
            '    let s = String::from("hi");\n'
            "    if c {\n"
            "        take(s);\n"
            "    }\n"
            "    take(s);\n"
            "}\n",
            name="bad",
        )
        cfg = build_cfg(bad)
        errs = may_move_errors(cfg, is_copy_var=lambda n: n == "c")
        self.assertTrue(any(name == "s" for name, _stmt in errs))

    def test_may_move_errors_loop_double_move(self):
        fn = _parse_fn(
            "fn bad(c: bool) {\n"
            '    let s = String::from("hi");\n'
            "    while c {\n"
            "        take(s);\n"
            "    }\n"
            "}\n",
            name="bad",
        )
        cfg = build_cfg(fn)
        errs = may_move_errors(cfg, is_copy_var=lambda n: n == "c")
        self.assertTrue(any(name == "s" for name, _stmt in errs))

    def test_may_move_errors_allows_copy_and_reassignment(self):
        fn = _parse_fn(
            "fn ok(c: bool) {\n"
            "    let n = 42;\n"
            '    let mut s = String::from("a");\n'
            "    if c {\n"
            "        take(n);\n"
            "        take(s);\n"
            '        s = String::from("b");\n'
            "    }\n"
            "    take(n);\n"
            "    take(s);\n"
            "}\n",
            name="ok",
        )
        cfg = build_cfg(fn)
        errs = may_move_errors(cfg, is_copy_var=lambda name: name in ("n", "c"))
        self.assertEqual(errs, [])


if __name__ == "__main__":
    unittest.main()
