"""Simplified MIR-style control-flow graph (CFG) and dataflow analyses.

Pure Python stdlib module operating directly on `ast_nodes.FnDecl` and its
nested blocks/statements. Provides:

- `BasicBlock`, `Cfg` dataclasses
- `build_cfg(fn_decl) -> Cfg`
- `liveness_analysis(cfg) -> (live_in, live_out)`
- `definite_return_check(cfg) -> bool`
- `find_unreachable_blocks(cfg) -> list[int]`
- `may_move_errors(cfg, is_copy_var) -> list[tuple[str, object]]`
"""
from collections import deque
from dataclasses import dataclass, field
import dataclasses
from typing import Callable

from . import ast_nodes as A


_DIVERGING_MACROS = frozenset({"panic", "unreachable", "todo", "unimplemented"})


@dataclass
class BasicBlock:
    id: int
    stmts: list = field(default_factory=list)
    terminator: str = "goto"  # "goto" | "branch" | "switch" | "return" | "diverge" | "exit"
    succs: list = field(default_factory=list)
    preds: list = field(default_factory=list)


@dataclass
class Cfg:
    fn_name: str
    entry: int
    blocks: dict = field(default_factory=dict)


def _is_diverging_expr(expr) -> bool:
    if isinstance(expr, A.Macro) and expr.name in _DIVERGING_MACROS:
        return True
    if isinstance(expr, A.Call):
        callee = expr.callee
        if isinstance(callee, A.Path) and tuple(callee.parts) in (
            ("process", "exit"),
            ("std", "process", "exit"),
        ):
            return True
    return False


def _let_pat_names(pat) -> set:
    if pat is None:
        return set()
    out = set()
    if getattr(pat, "items", None) is not None:
        for item in pat.items:
            out |= _let_pat_names(item)
    elif getattr(pat, "name", None) and pat.name != "_":
        out.add(pat.name)
    return out


def _pat_names(pat) -> set:
    if pat is None:
        return set()
    out = set()
    if isinstance(pat, (A.PatIdent, A.PatAt)):
        if pat.name and pat.name != "_":
            out.add(pat.name)
    if dataclasses.is_dataclass(pat) and not isinstance(pat, type):
        for f in dataclasses.fields(pat):
            if f.name == "span":
                continue
            out |= _pat_names(getattr(pat, f.name))
    elif isinstance(pat, (list, tuple)):
        for x in pat:
            out |= _pat_names(x)
    return out


def _idents_in(node) -> set:
    """Collect all `A.Ident` names referenced within `node`."""
    out = set()

    def walk(x):
        if x is None:
            return
        if isinstance(x, A.Ident):
            out.add(x.name)
            return
        if dataclasses.is_dataclass(x) and not isinstance(x, type):
            for f in dataclasses.fields(x):
                if f.name == "span":
                    continue
                walk(getattr(x, f.name))
        elif isinstance(x, (list, tuple)):
            for y in x:
                walk(y)

    walk(node)
    return out


def _moved_idents_in_expr(expr) -> set:
    """Collect variable names potentially moved by evaluating `expr`."""
    out = set()

    def walk(x):
        if x is None:
            return
        if isinstance(x, A.Unary) and x.op in ("&", "&mut"):
            # Borrowing does not move its target.
            return
        if isinstance(x, A.Call):
            if not isinstance(x.callee, A.Ident):
                walk(x.callee)
            for arg in x.args:
                if isinstance(arg, A.Ident):
                    out.add(arg.name)
                else:
                    walk(arg)
            return
        if isinstance(x, A.MethodCall):
            walk(x.recv)
            for arg in x.args:
                if isinstance(arg, A.Ident):
                    out.add(arg.name)
                else:
                    walk(arg)
            return
        if isinstance(x, A.StructLit):
            for _fname, fval in x.fields:
                if isinstance(fval, A.Ident):
                    out.add(fval.name)
                else:
                    walk(fval)
            return
        if isinstance(x, A.TupleLit):
            for item in x.items:
                if isinstance(item, A.Ident):
                    out.add(item.name)
                else:
                    walk(item)
            return
        if isinstance(x, A.ArrayLit):
            for item in x.items:
                if isinstance(item, A.Ident):
                    out.add(item.name)
                else:
                    walk(item)
            return
        if isinstance(x, A.Macro):
            # Formatting macros borrow their arguments.
            if x.name in ("println", "print", "eprintln", "eprint", "format",
                          "assert", "assert_eq", "assert_ne", "matches"):
                return
            for arg in x.args:
                if isinstance(arg, A.Ident):
                    out.add(arg.name)
                else:
                    walk(arg)
            return
        if isinstance(x, A.Binary):
            if x.op == "+":
                if isinstance(x.left, A.Ident):
                    out.add(x.left.name)
                if isinstance(x.right, A.Ident):
                    out.add(x.right.name)
            walk(x.left)
            walk(x.right)
            return
        if isinstance(x, A.Ident):
            out.add(x.name)
            return
        if dataclasses.is_dataclass(x) and not isinstance(x, type):
            for f in dataclasses.fields(x):
                if f.name == "span":
                    continue
                walk(getattr(x, f.name))
        elif isinstance(x, (list, tuple)):
            for y in x:
                walk(y)

    walk(expr)
    return out


def _stmt_defs_uses(stmt) -> tuple:
    """Return `(defs, uses)` variable-name sets for a single CFG statement."""
    if isinstance(stmt, A.Let):
        uses = _idents_in(stmt.value)
        if stmt.pat is not None:
            defs = _let_pat_names(stmt.pat)
        elif stmt.name and stmt.name != "_":
            defs = {stmt.name}
        else:
            defs = set()
        return defs, uses
    if isinstance(stmt, A.Assign):
        uses = _idents_in(stmt.value)
        if isinstance(stmt.place, A.Ident) and stmt.op is None:
            return {stmt.place.name}, uses
        uses |= _idents_in(stmt.place)
        return set(), uses
    if isinstance(stmt, A.Return):
        return set(), _idents_in(stmt.expr) if stmt.expr is not None else set()
    if isinstance(stmt, A.ExprStmt):
        return _stmt_defs_uses(stmt.expr)
    return set(), _idents_in(stmt)


def _stmt_move_effects(stmt) -> tuple:
    """Return `(uses, moves, kills)` for a single CFG statement."""
    if isinstance(stmt, A.Let):
        uses = _idents_in(stmt.value)
        if isinstance(stmt.value, A.Ident):
            moves = {stmt.value.name}
        else:
            moves = _moved_idents_in_expr(stmt.value)
        if stmt.pat is not None:
            kills = _let_pat_names(stmt.pat)
        elif stmt.name and stmt.name != "_":
            kills = {stmt.name}
        else:
            kills = set()
        return uses, moves, kills
    if isinstance(stmt, A.Assign):
        uses = _idents_in(stmt.value)
        if isinstance(stmt.value, A.Ident):
            moves = {stmt.value.name}
        else:
            moves = _moved_idents_in_expr(stmt.value)
        if isinstance(stmt.place, A.Ident) and stmt.op is None:
            return uses, moves, {stmt.place.name}
        uses |= _idents_in(stmt.place)
        return uses, moves, set()
    if isinstance(stmt, A.Return):
        if stmt.expr is None:
            return set(), set(), set()
        uses = _idents_in(stmt.expr)
        moves = {stmt.expr.name} if isinstance(stmt.expr, A.Ident) else _moved_idents_in_expr(stmt.expr)
        return uses, moves, set()
    if isinstance(stmt, A.ExprStmt):
        return _stmt_move_effects(stmt.expr)
    return _idents_in(stmt), _moved_idents_in_expr(stmt), set()


class _CfgBuilder:
    def __init__(self, fn_name: str):
        self.cfg = Cfg(fn_name=fn_name, entry=0, blocks={})
        self._next_id = 0
        self.loop_stack = []  # list[(break_target, continue_target)]
        self.cur = self.new_block()
        self.closed = False

    def new_block(self) -> BasicBlock:
        bb = BasicBlock(id=self._next_id)
        self._next_id += 1
        self.cfg.blocks[bb.id] = bb
        return bb

    def add_edge(self, src: BasicBlock, dst: BasicBlock):
        if dst.id not in src.succs:
            src.succs.append(dst.id)
        if src.id not in dst.preds:
            dst.preds.append(src.id)

    def terminate(self, bb: BasicBlock, kind: str, *targets: BasicBlock):
        bb.terminator = kind
        for t in targets:
            self.add_edge(bb, t)
        self.closed = True

    def ensure_open(self, spawn: bool = False):
        if self.closed and spawn:
            self.cur = self.new_block()
            self.closed = False

    def lower_block(self, block: A.Block, has_more_after: bool = False):
        items = list(block.stmts)
        if block.tail is not None:
            items.append(block.tail)
        for idx, item in enumerate(items):
            more = (idx + 1 < len(items)) or has_more_after
            if self.closed:
                # Start an unreachable block so dead statements remain visible to
                # `find_unreachable_blocks`.
                self.cur = self.new_block()
                self.closed = False
            if idx == len(block.stmts) and block.tail is not None:
                self.lower_expr_stmt(item, has_more_after=has_more_after)
            else:
                self.lower_stmt(item, has_more_after=more)

    def lower_stmt(self, stmt, has_more_after: bool = False):
        if isinstance(stmt, A.Return):
            self.cur.stmts.append(stmt)
            self.terminate(self.cur, "return")
            return
        if isinstance(stmt, A.Break):
            if self.loop_stack:
                brk_bb, _cont_bb = self.loop_stack[-1]
                self.terminate(self.cur, "goto", brk_bb)
            else:
                self.terminate(self.cur, "diverge")
            return
        if isinstance(stmt, A.Continue):
            if self.loop_stack:
                _brk_bb, cont_bb = self.loop_stack[-1]
                self.terminate(self.cur, "goto", cont_bb)
            else:
                self.terminate(self.cur, "diverge")
            return
        if isinstance(stmt, A.UnsafeStmt):
            self.lower_block(stmt.body, has_more_after=has_more_after)
            return
        if isinstance(stmt, A.While):
            self.lower_while(stmt)
            return
        if isinstance(stmt, A.WhileLet):
            self.lower_while_let(stmt)
            return
        if isinstance(stmt, A.Loop):
            self.lower_loop(stmt)
            return
        if isinstance(stmt, A.For):
            self.lower_for(stmt)
            return
        if isinstance(stmt, A.ExprStmt):
            self.lower_expr_stmt(stmt.expr, has_more_after=has_more_after)
            return
        if isinstance(stmt, A.Let):
            self.cur.stmts.append(stmt)
            if _is_diverging_expr(stmt.value):
                self.terminate(self.cur, "diverge")
            return
        self.cur.stmts.append(stmt)

    def lower_expr_stmt(self, expr, has_more_after: bool = False):
        if isinstance(expr, A.Return):
            self.lower_stmt(expr, has_more_after=has_more_after)
            return
        if isinstance(expr, A.Break):
            self.lower_stmt(expr, has_more_after=has_more_after)
            return
        if isinstance(expr, A.Continue):
            self.lower_stmt(expr, has_more_after=has_more_after)
            return
        if isinstance(expr, A.BlockExpr):
            self.lower_block(expr.block, has_more_after=has_more_after)
            return
        if isinstance(expr, (A.IfExpr, A.IfLetExpr)):
            self.lower_if(expr)
            return
        if isinstance(expr, A.MatchExpr):
            self.lower_match(expr)
            return
        if _is_diverging_expr(expr):
            self.cur.stmts.append(expr)
            self.terminate(self.cur, "diverge")
            return
        self.cur.stmts.append(expr)

    def lower_if(self, expr):
        cond_expr = expr.cond if isinstance(expr, A.IfExpr) else expr.value
        self.cur.stmts.append(cond_expr)
        branch_bb = self.cur

        then_bb = self.new_block()
        join_bb = self.new_block()

        if expr.els is not None:
            else_bb = self.new_block()
            self.terminate(branch_bb, "branch", then_bb, else_bb)
        else:
            else_bb = None
            self.terminate(branch_bb, "branch", then_bb, join_bb)

        # Lower then branch
        self.cur = then_bb
        self.closed = False
        self.lower_block(expr.then)
        then_falls = not self.closed
        if then_falls:
            self.terminate(self.cur, "goto", join_bb)

        # Lower else branch
        else_falls = True
        if else_bb is not None:
            self.cur = else_bb
            self.closed = False
            self.lower_block(expr.els)
            else_falls = not self.closed
            if else_falls:
                self.terminate(self.cur, "goto", join_bb)

        if then_falls or else_falls:
            self.cur = join_bb
            self.closed = False
        else:
            # Both branches diverged/returned; join_bb has no predecessors so drop it.
            del self.cfg.blocks[join_bb.id]
            self.closed = True

    def lower_match(self, expr: A.MatchExpr):
        self.cur.stmts.append(expr.scrut)
        switch_bb = self.cur
        arm_bbs = [self.new_block() for _ in expr.arms]
        join_bb = self.new_block()

        if not arm_bbs:
            self.terminate(switch_bb, "goto", join_bb)
            self.cur = join_bb
            self.closed = False
            return

        self.terminate(switch_bb, "switch", *arm_bbs)
        any_falls = False
        for arm, arm_bb in zip(expr.arms, arm_bbs):
            self.cur = arm_bb
            self.closed = False
            if arm.guard is not None:
                self.cur.stmts.append(arm.guard)
            self.lower_block(arm.body)
            if not self.closed:
                self.terminate(self.cur, "goto", join_bb)
                any_falls = True

        if any_falls:
            self.cur = join_bb
            self.closed = False
        else:
            del self.cfg.blocks[join_bb.id]
            self.closed = True

    def lower_while(self, stmt: A.While):
        header_bb = self.new_block()
        body_bb = self.new_block()
        exit_bb = self.new_block()

        self.terminate(self.cur, "goto", header_bb)

        header_bb.stmts.append(stmt.cond)
        self.terminate(header_bb, "branch", body_bb, exit_bb)

        self.loop_stack.append((exit_bb, header_bb))
        try:
            self.cur = body_bb
            self.closed = False
            self.lower_block(stmt.body)
            if not self.closed:
                self.terminate(self.cur, "goto", header_bb)
        finally:
            self.loop_stack.pop()

        self.cur = exit_bb
        self.closed = False

    def lower_while_let(self, stmt: A.WhileLet):
        header_bb = self.new_block()
        body_bb = self.new_block()
        exit_bb = self.new_block()

        self.terminate(self.cur, "goto", header_bb)

        header_bb.stmts.append(stmt.value)
        self.terminate(header_bb, "branch", body_bb, exit_bb)

        self.loop_stack.append((exit_bb, header_bb))
        try:
            self.cur = body_bb
            self.closed = False
            self.lower_block(stmt.body)
            if not self.closed:
                self.terminate(self.cur, "goto", header_bb)
        finally:
            self.loop_stack.pop()

        self.cur = exit_bb
        self.closed = False

    def lower_loop(self, stmt: A.Loop):
        body_bb = self.new_block()
        exit_bb = self.new_block()

        self.terminate(self.cur, "goto", body_bb)

        self.loop_stack.append((exit_bb, body_bb))
        try:
            self.cur = body_bb
            self.closed = False
            self.lower_block(stmt.body)
            if not self.closed:
                self.terminate(self.cur, "goto", body_bb)
        finally:
            self.loop_stack.pop()

        if exit_bb.preds:
            self.cur = exit_bb
            self.closed = False
        else:
            # Infinite loop without any `break`.
            del self.cfg.blocks[exit_bb.id]
            self.closed = True

    def lower_for(self, stmt: A.For):
        self.cur.stmts.append(stmt.iter)
        header_bb = self.new_block()
        body_bb = self.new_block()
        exit_bb = self.new_block()

        self.terminate(self.cur, "goto", header_bb)
        self.terminate(header_bb, "branch", body_bb, exit_bb)

        self.loop_stack.append((exit_bb, header_bb))
        try:
            self.cur = body_bb
            self.closed = False
            self.lower_block(stmt.body)
            if not self.closed:
                self.terminate(self.cur, "goto", header_bb)
        finally:
            self.loop_stack.pop()

        self.cur = exit_bb
        self.closed = False


def build_cfg(fn_decl: A.FnDecl) -> Cfg:
    """Lower an `ast_nodes.FnDecl` into a simplified MIR-style `Cfg`."""
    builder = _CfgBuilder(fn_decl.name)
    builder.lower_block(fn_decl.body)
    if not builder.closed:
        builder.cur.terminator = "exit"
    return builder.cfg


def _reachable_set(cfg: Cfg) -> set:
    if cfg.entry not in cfg.blocks:
        return set()
    visited = {cfg.entry}
    q = deque([cfg.entry])
    while q:
        bid = q.popleft()
        for succ in cfg.blocks[bid].succs:
            if succ in cfg.blocks and succ not in visited:
                visited.add(succ)
                q.append(succ)
    return visited


def find_unreachable_blocks(cfg: Cfg) -> list:
    """Return sorted IDs of blocks not reachable from `cfg.entry`."""
    reachable = _reachable_set(cfg)
    return sorted(bid for bid in cfg.blocks if bid not in reachable)


def definite_return_check(cfg: Cfg) -> bool:
    """Return True iff every reachable path terminates via `return` or `diverge`."""
    reachable = _reachable_set(cfg)
    for bid in reachable:
        if cfg.blocks[bid].terminator == "exit":
            return False
    return True


def liveness_analysis(cfg: Cfg) -> tuple:
    """Backward fixpoint liveness analysis returning `(live_in, live_out)` maps."""
    gen = {}
    kill = {}
    for bid, bb in cfg.blocks.items():
        b_gen = set()
        b_kill = set()
        for stmt in bb.stmts:
            defs, uses = _stmt_defs_uses(stmt)
            b_gen |= (uses - b_kill)
            b_kill |= defs
        gen[bid] = b_gen
        kill[bid] = b_kill

    live_in = {bid: set() for bid in cfg.blocks}
    live_out = {bid: set() for bid in cfg.blocks}

    changed = True
    while changed:
        changed = False
        for bid in sorted(cfg.blocks, reverse=True):
            bb = cfg.blocks[bid]
            new_out = set()
            for succ in bb.succs:
                if succ in live_in:
                    new_out |= live_in[succ]
            new_in = gen[bid] | (new_out - kill[bid])
            if new_out != live_out[bid] or new_in != live_in[bid]:
                live_out[bid] = new_out
                live_in[bid] = new_in
                changed = True

    return live_in, live_out


def may_move_errors(cfg: Cfg, is_copy_var: Callable[[str], bool]) -> list:
    """Forward may-move fixpoint detecting use-after-move across branches and loops.

    Returns a list of `(var_name, stmt)` tuples for each detected use of a
    potentially moved non-Copy variable.
    """
    reachable = _reachable_set(cfg)
    may_in = {bid: set() for bid in cfg.blocks}
    may_out = {bid: set() for bid in cfg.blocks}

    def run_block(bb: BasicBlock, initial: set, record=None) -> set:
        cur = set(initial)
        for stmt in bb.stmts:
            uses, moves, kills = _stmt_move_effects(stmt)
            for name in sorted(uses):
                if name in cur and not is_copy_var(name):
                    if record is not None:
                        record.append((name, stmt))
            for name in kills:
                cur.discard(name)
            for name in moves:
                if not is_copy_var(name):
                    cur.add(name)
        return cur

    changed = True
    while changed:
        changed = False
        for bid in sorted(reachable):
            bb = cfg.blocks[bid]
            new_in = set()
            for pred in bb.preds:
                if pred in reachable:
                    new_in |= may_out[pred]
            new_out = run_block(bb, new_in)
            if new_in != may_in[bid] or new_out != may_out[bid]:
                may_in[bid] = new_in
                may_out[bid] = new_out
                changed = True

    errors = []
    seen = set()
    for bid in sorted(reachable):
        bb = cfg.blocks[bid]
        block_errs = []
        run_block(bb, may_in[bid], record=block_errs)
        for name, stmt in block_errs:
            key = (name, id(stmt))
            if key not in seen:
                seen.add(key)
                errors.append((name, stmt))
    return errors
