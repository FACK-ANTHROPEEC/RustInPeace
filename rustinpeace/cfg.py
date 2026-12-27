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
from .places import bound_names, names_in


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
    parameters: tuple = ()


@dataclass
class FlowStep:
    """Part of a statement whose other operands live in different blocks."""
    kind: str
    span: A.Span
    defines: tuple = ()
    uses: tuple = ()


def _operands(expr):
    """Direct, eagerly evaluated operands in source order. Closures are opaque."""
    if isinstance(expr, A.Binary):
        return (expr.left, expr.right)
    if isinstance(expr, (A.Unary, A.Cast)):
        return (expr.expr,)
    if isinstance(expr, A.Call):
        return (expr.callee, *expr.args)
    if isinstance(expr, A.MethodCall):
        return (expr.recv, *expr.args)
    if isinstance(expr, A.Index):
        return (expr.recv, expr.index)
    if isinstance(expr, A.Field):
        return (expr.recv,)
    if isinstance(expr, A.Macro):
        return tuple(expr.args)
    if isinstance(expr, A.WriteMacro):
        return (expr.target, *expr.args)
    if isinstance(expr, A.StructLit):
        return (*[v for _, v in expr.fields], expr.update)
    if isinstance(expr, A.Range):
        return (expr.start, expr.end)
    if isinstance(expr, (A.ArrayLit, A.TupleLit)):
        return tuple(expr.items)
    if isinstance(expr, A.Assign):
        return (expr.value, expr.place)
    return ()


def _has_flow(expr):
    if isinstance(expr, (A.IfExpr, A.IfLetExpr, A.MatchExpr, A.BlockExpr, A.Loop,
                         A.Break, A.Continue, A.Return, A.TryExpr)):
        return True
    if isinstance(expr, A.Binary) and expr.op in ("&&", "||"):
        return True
    return _is_diverging_expr(expr) or any(_has_flow(v) for v in _operands(expr))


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


# The structured checker and the inspection graph share capture and
# binding discovery (including names inside format strings).
_pat_names = bound_names
_idents_in = names_in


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
            if x.update is not None:
                walk(x.update)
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
    if isinstance(stmt, FlowStep):
        return set(stmt.defines), set(stmt.uses)
    if isinstance(stmt, A.Let):
        uses = _idents_in(stmt.value)
        if stmt.pat is not None:
            defs = _pat_names(stmt.pat)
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
    if isinstance(stmt, FlowStep):
        return set(stmt.uses), set(), set(stmt.defines)
    if isinstance(stmt, A.Let):
        uses = _idents_in(stmt.value)
        if stmt.name == "_" or isinstance(stmt.pat, A.PatWild):
            return uses, set(), set()
        if isinstance(stmt.value, A.Ident):
            moves = {stmt.value.name}
        else:
            moves = _moved_idents_in_expr(stmt.value)
        if stmt.pat is not None:
            kills = _pat_names(stmt.pat)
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

    def start(self, block):
        self.cur = block
        self.closed = False

    def join(self, block):
        if block.preds:
            self.start(block)
        else:
            del self.cfg.blocks[block.id]
            self.closed = True

    def bind(self, pattern, span, name=None):
        names = bound_names(pattern)
        if name and name != "_":
            names.add(name)
        if names:
            self.cur.stmts.append(FlowStep("BindPattern", span, tuple(sorted(names))))

    def lower_block(self, block):
        for stmt in block.stmts:
            if self.closed:
                # Retain dead source in disconnected blocks for inspection.
                self.start(self.new_block())
            self.lower_stmt(stmt)
        if block.tail is not None:
            if self.closed:
                self.start(self.new_block())
            self.lower_expr(block.tail)

    def lower_stmt(self, stmt):
        if isinstance(stmt, A.Return):
            if _has_flow(stmt.expr):
                self.lower_expr(stmt.expr)
                if self.closed:
                    return
                stmt = dataclasses.replace(stmt, expr=None)
            self.cur.stmts.append(stmt)
            self.terminate(self.cur, "return")
        elif isinstance(stmt, (A.Break, A.Continue)):
            if isinstance(stmt, A.Break) and stmt.value is not None:
                self.lower_expr(stmt.value)
                if self.closed:
                    return
            self.cur.stmts.append(FlowStep(type(stmt).__name__, stmt.span))
            if self.loop_stack:
                target = self.loop_stack[-1][int(isinstance(stmt, A.Continue))]
                self.terminate(self.cur, "goto", target)
            else:
                self.terminate(self.cur, "diverge")
        elif isinstance(stmt, A.UnsafeStmt):
            self.lower_block(stmt.body)
        elif isinstance(stmt, (A.While, A.WhileLet, A.Loop, A.For)):
            self.lower_loop(stmt)
        elif isinstance(stmt, A.ExprStmt):
            self.lower_expr(stmt.expr)
        elif isinstance(stmt, A.Let):
            if stmt.else_block is not None or _has_flow(stmt.value):
                self.lower_expr(stmt.value)
                if self.closed:
                    return
                if stmt.else_block is not None:
                    success, failure = self.new_block(), self.new_block()
                    self.terminate(self.cur, "branch", success, failure)
                    self.start(failure)
                    self.lower_block(stmt.else_block)
                    if not self.closed:
                        self.terminate(self.cur, "diverge")
                    self.start(success)
                # The initialization has already been evaluated. Only the
                # definition belongs in the continuation after the join.
                stmt = dataclasses.replace(stmt, value=None, else_block=None)
            self.cur.stmts.append(stmt)
        else:
            self.lower_expr(stmt)

    def lower_expr(self, expr):
        if expr is None:
            return
        if isinstance(expr, (A.Return, A.Break, A.Continue, A.Loop)):
            self.lower_stmt(expr)
        elif isinstance(expr, A.BlockExpr):
            self.lower_block(expr.block)
        elif isinstance(expr, (A.IfExpr, A.IfLetExpr)):
            self.lower_if(expr)
        elif isinstance(expr, A.MatchExpr):
            self.lower_match(expr)
        elif isinstance(expr, A.TryExpr):
            self.lower_expr(expr.expr)
            if self.closed:
                return
            self.cur.stmts.append(FlowStep("TryExpr", expr.span))
            success, failure = self.new_block(), self.new_block()
            self.terminate(self.cur, "branch", success, failure)
            self.terminate(failure, "return")
            self.start(success)
        elif isinstance(expr, A.Binary) and expr.op in ("&&", "||"):
            rhs, join = self.new_block(), self.new_block()
            yes, no = (rhs, join) if expr.op == "&&" else (join, rhs)
            self.branch_on(expr.left, yes, no)
            self.start(rhs)
            self.lower_expr(expr.right)
            if not self.closed:
                self.terminate(self.cur, "goto", join)
            self.join(join)
        elif isinstance(expr, A.Assign):
            if _has_flow(expr.value) or _has_flow(expr.place):
                self.lower_expr(expr.value)
                if self.closed:
                    return
                if _has_flow(expr.place):
                    self.lower_expr(expr.place)
                    if not self.closed:
                        self.cur.stmts.append(FlowStep("Assign", expr.span))
                    return
                expr = dataclasses.replace(expr, value=None)
            self.cur.stmts.append(expr)
        else:
            operands = _operands(expr)
            if any(_has_flow(v) for v in operands):
                for child in operands:
                    self.lower_expr(child)
                    if self.closed:
                        return
                # Parent operation consumes the already-evaluated results.
                # Keep implicit captures, but never repeat operand reads.
                extra = names_in(expr) - names_in(operands) if isinstance(expr, (A.Macro, A.WriteMacro)) else ()
                self.cur.stmts.append(FlowStep(type(expr).__name__, expr.span, uses=tuple(sorted(extra))))
            else:
                self.cur.stmts.append(expr)
            if _is_diverging_expr(expr):
                self.terminate(self.cur, "diverge")

    def branch_on(self, expr, yes, no):
        if isinstance(expr, A.Binary) and expr.op in ("&&", "||"):
            rhs = self.new_block()
            if expr.op == "&&":
                self.branch_on(expr.left, rhs, no)
            else:
                self.branch_on(expr.left, yes, rhs)
            self.start(rhs)
            self.branch_on(expr.right, yes, no)
        elif isinstance(expr, A.Unary) and expr.op == "!":
            self.branch_on(expr.expr, no, yes)
        else:
            self.lower_expr(expr)
            if not self.closed:
                self.terminate(self.cur, "branch", yes, no)

    def lower_if(self, expr):
        then, join = self.new_block(), self.new_block()
        other = self.new_block() if expr.els is not None else join
        if isinstance(expr, A.IfLetExpr):
            self.lower_expr(expr.value)
            if not self.closed:
                self.terminate(self.cur, "branch", then, other)
        else:
            self.branch_on(expr.cond, then, other)
        self.start(then)
        if isinstance(expr, A.IfLetExpr):
            self.bind(expr.pattern, expr.pattern.span)
        self.lower_block(expr.then)
        if not self.closed:
            self.terminate(self.cur, "goto", join)
        if expr.els is not None:
            self.start(other)
            self.lower_block(expr.els)
            if not self.closed:
                self.terminate(self.cur, "goto", join)
        self.join(join)

    def lower_match(self, expr):
        self.lower_expr(expr.scrut)
        if self.closed:
            return
        if not expr.arms:
            self.terminate(self.cur, "diverge")
            return
        join = self.new_block()
        # A failed guard resumes matching only the following arms. Split
        # switches at guards to avoid repeating the scrutinee or adding
        # quadratic numbers of edges.
        remaining = self.cur
        start = 0
        for i, arm in enumerate(expr.arms):
            if arm.guard is None and i + 1 < len(expr.arms):
                continue
            segment = expr.arms[start:i + 1]
            entries = [self.new_block() for _ in segment]
            retry = self.new_block() if arm.guard is not None else None
            targets = entries + ([retry] if retry is not None and i + 1 < len(expr.arms) else [])
            self.terminate(remaining, "switch", *targets)
            for candidate, entry in zip(segment, entries):
                self.start(entry)
                self.bind(candidate.pattern, candidate.pattern.span)
                if candidate.guard is not None:
                    body = self.new_block()
                    self.branch_on(candidate.guard, body, retry)
                    self.start(body)
                self.lower_block(candidate.body)
                if not self.closed:
                    self.terminate(self.cur, "goto", join)
            remaining = retry
            start = i + 1
        if remaining is not None:
            self.terminate(remaining, "diverge")
        self.join(join)

    def lower_loop(self, stmt):
        if isinstance(stmt, A.For):
            self.lower_expr(stmt.iter)
            if self.closed:
                return
        head, end = self.new_block(), self.new_block()
        self.terminate(self.cur, "goto", head)
        self.start(head)
        self.loop_stack.append((end, head))
        try:
            if not isinstance(stmt, A.Loop):
                body = self.new_block()
                if isinstance(stmt, A.While):
                    self.branch_on(stmt.cond, body, end)
                else:
                    if isinstance(stmt, A.WhileLet):
                        self.lower_expr(stmt.value)
                    else:
                        self.cur.stmts.append(FlowStep("Next", stmt.span))
                    if not self.closed:
                        self.terminate(self.cur, "branch", body, end)
                self.start(body)
                if isinstance(stmt, A.For):
                    self.bind(stmt.pat, stmt.span, stmt.var)
                if isinstance(stmt, A.WhileLet):
                    self.bind(stmt.pattern, stmt.pattern.span)
            self.lower_block(stmt.body)
            if not self.closed:
                self.terminate(self.cur, "goto", head)
        finally:
            self.loop_stack.pop()
        self.join(end)


def build_cfg(fn_decl: A.FnDecl) -> Cfg:
    """Lower an `ast_nodes.FnDecl` into a simplified MIR-style `Cfg`."""
    builder = _CfgBuilder(fn_decl.name)
    builder.cfg.parameters = tuple(p.name for p in fn_decl.params if p.name)
    builder.lower_block(fn_decl.body)
    if not builder.closed:
        tail = fn_decl.body.tail
        has_value = (fn_decl.ret not in ("()", None) and tail is not None
                     and not (isinstance(tail, (A.IfExpr, A.IfLetExpr)) and tail.els is None))
        builder.cur.terminator = "return" if has_value else "exit"
    return builder.cfg


def validate_cfg(cfg):
    """Check graph integrity independently of the dataflow algorithms."""
    problems = []
    if cfg.entry not in cfg.blocks:
        problems.append("missing entry block")
    arities = {"goto": 1, "branch": 2, "switch": None, "return": 0, "diverge": 0, "exit": 0}
    for bid, bb in cfg.blocks.items():
        if bid != bb.id:
            problems.append(f"block {bid} has incorrect id {bb.id}")
        if bb.terminator not in arities:
            problems.append(f"block {bid} has unknown terminator {bb.terminator!r}")
        elif not (len(bb.succs) == arities[bb.terminator] or bb.terminator == "switch" and bb.succs):
            problems.append(f"block {bid} has invalid successors for {bb.terminator}")
        for succ in bb.succs:
            if succ not in cfg.blocks or bid not in cfg.blocks[succ].preds:
                problems.append(f"block {bid} has inconsistent successor {succ}")
        for pred in bb.preds:
            if pred not in cfg.blocks or bid not in cfg.blocks[pred].succs:
                problems.append(f"block {bid} has inconsistent predecessor {pred}")
    return problems


def local_liveness(cfg):
    """Filter name-based liveness to parameters and variables bound in this function."""
    local = set(cfg.parameters)
    for block in cfg.blocks.values():
        for stmt in block.stmts:
            local.update(_stmt_defs_uses(stmt)[0])
    local.discard("_")
    live_in, live_out = liveness_analysis(cfg)
    for bid in cfg.blocks:
        live_in[bid].intersection_update(local)
        live_out[bid].intersection_update(local)
    return live_in, live_out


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
