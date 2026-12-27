"""Unit and end-to-end tests for RustInPeace's borrow/ownership checker."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from rustinpeace import ast_nodes as A
from rustinpeace.checker_borrow import BorrowMixin
from rustinpeace.checker_types import Borrow, Var, is_copy
from rustinpeace.cli import _compile
from rustinpeace.diagnostics import CompileError
from rustinpeace.lexer import Span


def _sp(line=1, col=1):
    return Span(line=line, col=col, end_line=line, end_col=col + 1)


class _BorrowHarness(BorrowMixin):
    """Minimal host implementing the attributes BorrowMixin expects."""

    def __init__(self):
        self.scopes = [{}]
        self.borrows = []
        self.unsafe_depth = 0
        self.loop_second_pass = False
        self.closure_outer = []
        self._uses_cache = {}

    def lookup(self, name):
        for scope in reversed(self.scopes):
            if name in scope:
                return scope[name]
        return None

    def type_is_copy(self, ty):
        return is_copy(ty)

    def bind(self, name, ty, mutable=False, depth=-1):
        v = Var(ty, mutable=mutable, span=_sp())
        self.scopes[depth][name] = v
        return v


class BorrowUnitTests(unittest.TestCase):
    def test_multiple_shared_borrows_allowed(self):
        h = _BorrowHarness()
        h.bind("x", "String")
        h.borrow_shared("x", _sp(1, 1), holder="r1")
        h.borrow_shared("x", _sp(2, 1), holder="r2")
        self.assertEqual(len(h.active_borrows("x", kind="shared")), 2)
        self.assertEqual(h.active_borrows("x", kind="mut"), [])

    def test_double_mut_borrow_rejected_e0499(self):
        h = _BorrowHarness()
        h.bind("x", "i64", mutable=True)
        h.borrow_mut("x", _sp(1, 1), holder="r1")
        with self.assertRaises(CompileError) as ctx:
            h.borrow_mut("x", _sp(2, 1), holder="r2")
        self.assertEqual(ctx.exception.code, "E0499")
        self.assertEqual(len(ctx.exception.labels), 2)
        self.assertIsNotNone(ctx.exception.help)

    def test_mut_while_shared_rejected_e0502(self):
        h = _BorrowHarness()
        h.bind("x", "i64", mutable=True)
        h.borrow_shared("x", _sp(1, 1), holder="r1")
        with self.assertRaises(CompileError) as ctx:
            h.borrow_mut("x", _sp(2, 1), holder="r2")
        self.assertEqual(ctx.exception.code, "E0502")
        self.assertIn("immutable borrow occurs here", ctx.exception.labels[0].message)
        self.assertIn("mutable borrow occurs here", ctx.exception.labels[1].message)
        self.assertIsNotNone(ctx.exception.note)

    def test_shared_while_mut_rejected_e0502(self):
        h = _BorrowHarness()
        h.bind("x", "i64", mutable=True)
        h.borrow_mut("x", _sp(1, 1), holder="r1")
        with self.assertRaises(CompileError) as ctx:
            h.borrow_shared("x", _sp(2, 1), holder="r2")
        self.assertEqual(ctx.exception.code, "E0502")
        self.assertIn("mutable borrow occurs here", ctx.exception.labels[0].message)
        self.assertIn("immutable borrow occurs here", ctx.exception.labels[1].message)

    def test_borrow_mut_immutable_binding_e0596(self):
        h = _BorrowHarness()
        h.bind("x", "i64", mutable=False)
        with self.assertRaises(CompileError) as ctx:
            h.borrow_mut("x", _sp(1, 1))
        self.assertEqual(ctx.exception.code, "E0596")
        self.assertIn("let mut x", ctx.exception.help)

    def test_borrow_after_move_e0382(self):
        h = _BorrowHarness()
        v = h.bind("s", "String")
        v.moved = True
        v.moved_at = _sp(1, 1)
        with self.assertRaises(CompileError) as ctx:
            h.borrow_shared("s", _sp(2, 1))
        self.assertEqual(ctx.exception.code, "E0382")
        self.assertIn("borrow of moved value", ctx.exception.title)

    def test_move_if_needed_copy_vs_noncopy_and_e0505(self):
        h = _BorrowHarness()
        h.bind("n", "i64")
        h.move_if_needed(A.Ident("n", _sp(1, 1)))
        self.assertFalse(h.lookup("n").moved)

        s = h.bind("s", "String")
        h.borrow_shared("s", _sp(1, 1), holder="r")
        with self.assertRaises(CompileError) as ctx:
            h.move_if_needed(A.Ident("s", _sp(2, 1)))
        self.assertEqual(ctx.exception.code, "E0505")
        self.assertIsNotNone(ctx.exception.help)

        h.borrows.clear()
        h.move_if_needed(A.Ident("s", _sp(3, 1)))
        self.assertTrue(s.moved)
        with self.assertRaises(CompileError) as ctx:
            h.move_if_needed(A.Ident("s", _sp(4, 1)))
        self.assertEqual(ctx.exception.code, "E0382")

    def test_move_out_of_ref_e0507(self):
        h = _BorrowHarness()
        inner_str = A.Ident("r", _sp(1, 2))
        inner_str.ty = "&String"
        deref_str = A.Unary("*", inner_str, _sp(1, 1))
        with self.assertRaises(CompileError) as ctx:
            h.move_if_needed(deref_str)
        self.assertEqual(ctx.exception.code, "E0507")
        self.assertIn("shared reference", ctx.exception.title)

        inner_mut = A.Ident("rm", _sp(2, 2))
        inner_mut.ty = "&mut Vec<i64>"
        with self.assertRaises(CompileError) as ctx:
            h.check_move_out_of_ref(A.Unary("*", inner_mut, _sp(2, 1)))
        self.assertEqual(ctx.exception.code, "E0507")
        self.assertIn("mutable reference", ctx.exception.title)

        inner_copy = A.Ident("ri", _sp(3, 2))
        inner_copy.ty = "&i64"
        h.check_move_out_of_ref(A.Unary("*", inner_copy, _sp(3, 1)))  # allowed

    def test_all_numeric_widths_are_copy(self):
        h = _BorrowHarness()
        for idx, ty in enumerate(("i8", "i16", "i32", "i64", "i128", "isize",
                                  "u8", "u16", "u32", "u64", "u128", "usize",
                                  "f32", "f64"), start=1):
            name = f"n_{ty}"
            v = h.bind(name, ty)
            h.move_if_needed(A.Ident(name, _sp(idx, 1)))
            self.assertFalse(v.moved, f"{ty} must be Copy")
            # Re-using and deref-copying behind a shared ref must also succeed
            h.move_if_needed(A.Ident(name, _sp(idx, 5)))
            ref = A.Ident(f"r_{ty}", _sp(idx, 9))
            ref.ty = f"&{ty}"
            h.check_move_out_of_ref(A.Unary("*", ref, _sp(idx, 8)))

    def test_require_mut_borrow_checks_shared_ref_and_moved_and_index(self):
        h = _BorrowHarness()
        h.bind("rm", "&mut Vec<i64>", mutable=False)
        recv_mut = A.Ident("rm", _sp(1, 1))
        h.require_mut_borrow(recv_mut)  # allowed

        h.bind("rs", "&Vec<i64>", mutable=True)
        recv_shared = A.Ident("rs", _sp(2, 1))
        with self.assertRaises(CompileError) as ctx:
            h.require_mut_borrow(recv_shared)
        self.assertEqual(ctx.exception.code, "E0596")

        mv = h.bind("v", "Vec<i64>", mutable=True)
        mv.moved = True
        mv.moved_at = _sp(3, 1)
        with self.assertRaises(CompileError) as ctx:
            h.require_mut_borrow(A.Ident("v", _sp(4, 1)))
        self.assertEqual(ctx.exception.code, "E0382")

        h.bind("mat", "Vec<Vec<i64>>", mutable=False)
        idx_recv = A.Index(A.Ident("mat", _sp(5, 1)), A.IntLit(0, _sp(5, 5)), _sp(5, 1))
        with self.assertRaises(CompileError) as ctx:
            h.require_mut_borrow(idx_recv)
        self.assertEqual(ctx.exception.code, "E0596")

    def test_check_assign_borrow_e0506(self):
        h = _BorrowHarness()
        h.bind("x", "i64", mutable=True)
        h.borrow_shared("x", _sp(1, 1), holder="r")
        with self.assertRaises(CompileError) as ctx:
            h.check_assign_borrow("x", _sp(2, 1))
        self.assertEqual(ctx.exception.code, "E0506")
        h.borrows.clear()
        h.check_assign_borrow("x", _sp(3, 1))  # allowed once borrow expires

    def test_check_mut_access_e0594_and_e0596(self):
        h = _BorrowHarness()
        h.bind("x", "i64", mutable=False)
        with self.assertRaises(CompileError) as ctx:
            h.check_mut_access("x", _sp(1, 1), verb="assign")
        self.assertEqual(ctx.exception.code, "E0594")

        h.bind("r", "&i64", mutable=True)
        with self.assertRaises(CompileError) as ctx:
            h.check_mut_access("r", _sp(2, 1), verb="assign")
        self.assertEqual(ctx.exception.code, "E0594")
        with self.assertRaises(CompileError) as ctx:
            h.check_mut_access("r", _sp(3, 1), verb="borrow")
        self.assertEqual(ctx.exception.code, "E0596")

        h.bind("rm", "&mut i64", mutable=False)
        h.check_mut_access("rm", _sp(4, 1), verb="assign")  # allowed

    def test_check_return_borrow_e0515(self):
        h = _BorrowHarness()
        h.bind("param", "i64", depth=0)
        h.scopes.append({})
        h.bind("local", "i64", depth=-1)

        # A by-value parameter is owned by this function, just like a local.
        with self.assertRaises(CompileError) as ctx:
            h.check_return_borrow(A.Unary("&", A.Ident("param", _sp(1, 2)), _sp(1, 1)))
        self.assertEqual(ctx.exception.code, "E0515")
        h.bind("input", "&i64", depth=0)
        h.check_return_borrow(A.Ident("input", _sp(1, 2)))

        # Returning reference to local variable is rejected (E0515)
        with self.assertRaises(CompileError) as ctx:
            h.check_return_borrow(A.Unary("&", A.Ident("local", _sp(2, 2)), _sp(2, 1)))
        self.assertEqual(ctx.exception.code, "E0515")

        # Returning a holder variable that borrows a local is also rejected (E0515)
        h.borrow_shared("local", _sp(3, 1), holder="r")
        with self.assertRaises(CompileError) as ctx:
            h.check_return_borrow(A.Ident("r", _sp(4, 1)))
        self.assertEqual(ctx.exception.code, "E0515")

    def test_merge_moved_and_merge_snap_agree(self):
        h = _BorrowHarness()
        a = h.bind("a", "String")
        b = h.bind("b", "String")
        entry = h.snapshot_moved()

        a.moved, a.moved_at = True, _sp(1, 1)
        snap1 = h.snapshot_moved()
        h.restore_moved(entry)

        b.moved, b.moved_at = True, _sp(2, 1)
        snap2 = h.snapshot_moved()

        h.merge_moved(entry, snap1, snap2)
        self.assertTrue(a.moved)
        self.assertTrue(b.moved)

        merged = h._merge_snap(snap1, snap2)
        by_name = {n: (m, at) for _, n, m, at in merged}
        self.assertEqual(by_name["a"], (True, _sp(1, 1)))
        self.assertEqual(by_name["b"], (True, _sp(2, 1)))

    def test_names_in_ignores_let_binding_shadow_name(self):
        h = _BorrowHarness()
        # `let r = 42;` must NOT count as a use of an earlier `r`
        stmt = A.Let("r", False, None, A.IntLit(42, _sp(1, 9)), _sp(1, 1))
        self.assertNotIn("r", h._names_in(stmt))
        # `let s = r;` MUST count `r` as a use
        stmt2 = A.Let("s", False, None, A.Ident("r", _sp(2, 9)), _sp(2, 1))
        self.assertIn("r", h._names_in(stmt2))
        self.assertNotIn("s", h._names_in(stmt2))

    def test_expire_borrows_keeps_temporaries(self):
        h = _BorrowHarness()
        h.borrows = [
            Borrow("x", "shared", 1, _sp(1, 1), holder="r1"),
            Borrow("y", "shared", 1, _sp(1, 1), holder="r2"),
            Borrow("z", "mut", 1, _sp(1, 1), holder=None),
        ]
        h._expire_borrows({"r1": 1, "r2": 3}, idx=1)
        holders = [b.holder for b in h.borrows]
        self.assertEqual(holders, ["r2", None])

    def test_loop_two_passes_detects_second_iteration_move(self):
        h = _BorrowHarness()
        s = h.bind("s", "String")

        def body():
            h.move_if_needed(A.Ident("s", _sp(2, 1)))

        with self.assertRaises(CompileError) as ctx:
            h._loop_two_passes(body)
        self.assertEqual(ctx.exception.code, "E0382")
        self.assertIn("previous iteration of loop", ctx.exception.labels[0].message)
        self.assertFalse(h.loop_second_pass)
        self.assertTrue(s.moved)


class BorrowEndToEndTests(unittest.TestCase):
    def assertCompileError(self, src, code):
        with self.assertRaises(CompileError) as ctx:
            _compile(src)
        self.assertEqual(ctx.exception.code, code, f"expected {code}, got {ctx.exception}")

    def test_valid_sequential_non_overlapping_borrows(self):
        src = (
            "fn main() {\n"
            "    let mut v: Vec<i64> = Vec::new();\n"
            "    let r1 = &v;\n"
            '    println!("{:?}", r1);\n'
            "    let r2 = &mut v;\n"
            "    r2.push(1);\n"
            "    let r3 = &mut v;\n"
            "    r3.push(2);\n"
            '    println!("{:?}", r3);\n'
            "}\n"
        )
        self.assertIn("def main", _compile(src))

    def test_valid_shadowing_does_not_extend_borrow(self):
        src = (
            "fn main() {\n"
            "    let mut v: Vec<i64> = Vec::new();\n"
            "    let r = &v;\n"
            '    println!("{:?}", r);\n'
            "    let r = 42;\n"
            "    v.push(r);\n"
            "}\n"
        )
        self.assertIn("def main", _compile(src))

    def test_copied_reference_still_carries_borrow(self):
        self.assertCompileError(
            "fn main() {\n"
            "    let mut v: Vec<i64> = Vec::new();\n"
            "    v.push(1);\n"
            "    let r = &v;\n"
            "    let s = r;\n"
            "    v.push(2);\n"
            '    println!("{:?}", s);\n'
            "}",
            "E0502",
        )

    def test_self_shadow_copy_preserves_borrow(self):
        self.assertCompileError(
            "fn main() {\n"
            "    let mut v: Vec<i64> = Vec::new();\n"
            "    v.push(1);\n"
            "    let r = &v;\n"
            "    let r = r;\n"
            "    v.push(2);\n"
            '    println!("{:?}", r);\n'
            "}",
            "E0502",
        )

    def test_shadow_with_value_expires_old_borrow(self):
        src = (
            "fn main() {\n"
            "    let mut v: Vec<i64> = Vec::new();\n"
            "    let r = &v;\n"
            "    let r = 42;\n"
            "    v.push(2);\n"
            '    println!("{}", r);\n'
            "}\n"
        )
        self.assertIn("def main", _compile(src))

    def test_cross_shadow_transfers_new_borrow_and_expires_old(self):
        # `let r = s;` ends `r`'s old borrow of `v` while keeping `s`'s borrow of `w`
        src = (
            "fn main() {\n"
            "    let mut v: Vec<i64> = Vec::new();\n"
            "    let w: Vec<i64> = Vec::new();\n"
            "    let r = &v;\n"
            "    let s = &w;\n"
            "    let r = s;\n"
            "    v.push(1);\n"
            '    println!("{:?}", r);\n'
            "}\n"
        )
        self.assertIn("def main", _compile(src))

        self.assertCompileError(
            "fn main() {\n"
            "    let v: Vec<i64> = Vec::new();\n"
            "    let mut w: Vec<i64> = Vec::new();\n"
            "    let r = &v;\n"
            "    let s = &w;\n"
            "    let r = s;\n"
            "    w.push(1);\n"
            '    println!("{:?}", r);\n'
            "}",
            "E0502",
        )

    def test_valid_multiple_concurrent_shared_borrows(self):
        src = (
            'fn main() {\n'
            '    let s = String::from("hi");\n'
            '    let r1 = &s;\n'
            '    let r2 = &s;\n'
            '    println!("{} {}", r1, r2);\n'
            '}\n'
        )
        self.assertIn("def main", _compile(src))

    def test_reject_double_mut_borrow(self):
        self.assertCompileError(
            "fn f(a: &mut i64, b: &mut i64) {}\n"
            "fn main() { let mut x = 1; f(&mut x, &mut x); }",
            "E0499",
        )

    def test_reject_mut_while_shared_borrow(self):
        self.assertCompileError(
            "fn main() {\n"
            "    let mut v: Vec<i64> = Vec::new();\n"
            "    let r = &v;\n"
            "    v.push(1);\n"
            '    println!("{:?}", r);\n'
            "}",
            "E0502",
        )

    def test_reject_shared_while_mut_borrow(self):
        self.assertCompileError(
            "fn main() {\n"
            "    let mut v: Vec<i64> = Vec::new();\n"
            "    let r = &mut v;\n"
            "    let s = &v;\n"
            '    println!("{:?} {:?}", r, s);\n'
            "}",
            "E0502",
        )

    def test_reject_assign_while_borrowed(self):
        self.assertCompileError(
            "fn main() {\n"
            "    let mut x = 1;\n"
            "    let r = &x;\n"
            "    x = 2;\n"
            '    println!("{}", r);\n'
            "}",
            "E0506",
        )

    def test_reject_move_while_borrowed(self):
        self.assertCompileError(
            'fn main() {\n'
            '    let s = String::from("a");\n'
            '    let r = &s;\n'
            '    let t = s;\n'
            '    println!("{}", r);\n'
            '}',
            "E0505",
        )

    def test_reject_use_after_move_straight_line(self):
        self.assertCompileError(
            'fn take(s: String) {}\n'
            'fn main() { let s = String::from("a"); take(s); println!("{}", s); }',
            "E0382",
        )

    def test_reject_use_after_move_in_branch(self):
        self.assertCompileError(
            'fn take(s: String) {}\n'
            'fn main() {\n'
            '    let s = String::from("a");\n'
            '    let c = true;\n'
            '    if c { take(s); }\n'
            '    println!("{}", s);\n'
            '}',
            "E0382",
        )

    def test_reject_use_after_move_in_loop(self):
        self.assertCompileError(
            'fn take(s: String) {}\n'
            'fn main() {\n'
            '    let s = String::from("a");\n'
            '    let mut i = 0;\n'
            '    while i < 2 { take(s); i += 1; }\n'
            '}',
            "E0382",
        )

    def test_reject_mut_method_through_shared_ref_binding(self):
        self.assertCompileError(
            "fn main() {\n"
            "    let v: Vec<i64> = Vec::new();\n"
            "    let mut r = &v;\n"
            "    r.push(1);\n"
            "}",
            "E0596",
        )

    def test_reject_mut_method_on_moved_vec(self):
        self.assertCompileError(
            "fn take(v: Vec<i64>) {}\n"
            "fn main() {\n"
            "    let mut v: Vec<i64> = Vec::new();\n"
            "    take(v);\n"
            "    v.push(1);\n"
            "}",
            "E0382",
        )

    def test_reject_mutating_immutable_binding(self):
        self.assertCompileError(
            "fn main() { let v: Vec<i64> = Vec::new(); v.push(1); }",
            "E0596",
        )

    def test_unsafe_bypasses_borrow_and_move_checks(self):
        src = (
            'fn take(s: String) {}\n'
            'fn main() {\n'
            '    let s = String::from("a");\n'
            '    unsafe { take(s); println!("{}", s); }\n'
            '}\n'
        )
        self.assertIn("def main", _compile(src))


if __name__ == "__main__":
    unittest.main()
