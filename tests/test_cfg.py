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
    local_liveness,
    validate_cfg,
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

    def test_conditional_initializer_defines_variable_only_at_join(self):
        fn = _parse_fn("fn f(x:bool, a:i32, b:i32)->i32 { let v = if x {a} else {b}; v }", "f")
        graph = build_cfg(fn)
        self.assertEqual(validate_cfg(graph), [])
        self.assertTrue(definite_return_check(graph))
        entry = graph.blocks[graph.entry]
        self.assertEqual(entry.terminator, "branch")
        left, right = entry.succs
        live, _ = local_liveness(graph)
        self.assertEqual(live[entry.id], {"x", "a", "b"})
        self.assertEqual(live[left], {"a"})
        self.assertEqual(live[right], {"b"})
        join = graph.blocks[left].succs[0]
        self.assertFalse(live[join])
        self.assertIsNone(graph.blocks[join].stmts[0].value)
        self.assertIsInstance(fn.body.stmts[0].value, A.IfExpr)

    def test_boolean_branch_does_not_force_the_second_operand(self):
        for op, rhs, skip in [("&&", 0, 1), ("||", 1, 0)]:
            fn = _parse_fn("fn f(a:bool,b:bool) -> bool { let v = a " + op + " b; v }", "f")
            graph = build_cfg(fn)
            entry = graph.blocks[graph.entry]
            self.assertEqual(entry.terminator, "branch")
            live, _ = local_liveness(graph)
            self.assertEqual(live[entry.succs[rhs]], {"b"})
            self.assertEqual(live[entry.succs[skip]], set())
            self.assertEqual(validate_cfg(graph), [])

    def test_nested_try_and_early_return_in_arguments(self):
        graph = build_cfg(_parse_fn("""
            fn f(x:Option<i32>, y:Option<i32>) -> Option<i32> {
                let sum = combine(x?, y?);
                Some(sum)
            }
        """, "f"))
        self.assertEqual(validate_cfg(graph), [])
        self.assertEqual(len([b for b in graph.blocks.values() if b.terminator == "branch"]), 2)
        self.assertEqual(len([b for b in graph.blocks.values() if b.terminator == "return"]), 3)
        entry = graph.blocks[graph.entry]
        self.assertEqual(graph.blocks[entry.succs[1]].terminator, "return")
        live, _ = local_liveness(graph)
        self.assertEqual(live[entry.succs[0]], {"y"})
        self.assertEqual(live[entry.succs[1]], set())

    def test_guard_falls_through_to_remaining_patterns(self):
        graph = build_cfg(_parse_fn("""
            fn f(x:Option<i32>, limit:i32) -> i32 {
                match x { Some(v) if v > limit => v, Some(n) => n + 1, None => 0 }
            }
        """, "f"))
        entry = graph.blocks[graph.entry]
        guard, retry = entry.succs
        self.assertEqual(graph.blocks[guard].terminator, "branch")
        self.assertEqual(graph.blocks[guard].succs[1], retry)
        self.assertEqual(graph.blocks[retry].terminator, "switch")
        self.assertEqual(len(graph.blocks[retry].succs), 2)
        live, _ = local_liveness(graph)
        self.assertEqual(live[entry.id], {"x", "limit"})
        self.assertEqual(live[guard], {"limit"})
        self.assertEqual(validate_cfg(graph), [])

    def test_patterns_and_captured_format_names(self):
        graph = build_cfg(_parse_fn("""
            fn f(data:Vec<i32>, prefix:String) {
                for item in data {
                    let Some(v) = lookup(item) else { continue; };
                    println!("{prefix} {v}");
                }
            }
        """, "f"))
        live, _ = local_liveness(graph)
        self.assertEqual(live[graph.entry], {"data", "prefix"})
        self.assertFalse(find_unreachable_blocks(graph))
        self.assertEqual(validate_cfg(graph), [])

    def test_loop_value_and_closure_boundaries(self):
        graph = build_cfg(_parse_fn("""
            fn f(flag:bool) -> i32 {
                let result = loop { if flag { break 7; } else { break 2; } };
                let closure = |local| { if local == 0 { return 1; } local };
                closure(result)
            }
        """, "f"))
        self.assertEqual(validate_cfg(graph), [])
        self.assertEqual(len([b for b in graph.blocks.values() if b.terminator == "branch"]), 1)
        self.assertEqual(local_liveness(graph)[0][graph.entry], {"flag"})

    def test_broken_graph_is_rejected(self):
        graph = Cfg("oops", 0, {0: BasicBlock(0, terminator="branch", succs=[1])})
        issues = validate_cfg(graph)
        self.assertTrue(any("invalid successors" in problem for problem in issues))
        self.assertTrue(any("inconsistent successor" in problem for problem in issues))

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
