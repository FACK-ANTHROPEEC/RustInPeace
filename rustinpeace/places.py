"""Rust places and lexical liveness for the structured ownership checker.

A root is resolved to a binding by the checker. Paths through named or tuple
fields are disjoint at the first different field. An index is opaque: even
different integer literals can overlap from the borrow checker's perspective.
"""
from __future__ import annotations

from dataclasses import dataclass, is_dataclass

from . import ast_nodes as A
from .formatting import plan_format


@dataclass(frozen=True)
class Place:
    root: str
    path: tuple[str, ...] = ()

    @property
    def display(self):
        return self.root + "".join(p if p == "[_]" else "." + p for p in self.path)


def place_of(node):
    path = []
    while True:
        if isinstance(node, A.Field):
            path.append(node.name)
            node = node.recv
        elif isinstance(node, A.Index):
            path.append("[_]")
            node = node.recv
        elif isinstance(node, A.Unary) and node.op == "*":
            node = node.expr
        elif isinstance(node, A.Ident):
            if node.resolved_item:
                return None
            return Place(node.name, tuple(reversed(path)))
        else:
            return None


def overlaps(left, right):
    for a, b in zip(left, right):
        if "[_]" in (a, b):
            return True
        if a != b:
            return False
    return True  # a parent place covers all descendants


def bound_names(pattern):
    if isinstance(pattern, (A.PatIdent, A.PatAt)):
        return {pattern.name} | bound_names(getattr(pattern, "subpat", getattr(pattern, "sub", None)))
    if isinstance(pattern, A.PatTuple):
        return set().union(*(bound_names(it) for it in pattern.items))
    if isinstance(pattern, A.PatPath):
        return set().union(*(bound_names(it) for it in pattern.sub))
    if isinstance(pattern, A.PatRef):
        return bound_names(pattern.sub)
    if isinstance(pattern, A.PatOr) and pattern.alts:
        return bound_names(pattern.alts[0])
    return set()


def names_in(node, *, jumps=None):
    """Names read by an expression, excluding declarations and local shadows."""
    if node is None or isinstance(node, (str, int, float, bytes)):
        return set()
    if isinstance(node, A.Ident):
        return set() if node.resolved_item else {node.name}
    if isinstance(node, (list, tuple)):
        return set().union(*(names_in(x, jumps=jumps) for x in node))
    if isinstance(node, A.Block):
        return block_liveness(node, set(), jumps=jumps)[0]
    if jumps is not None and isinstance(node, (A.Break, A.Continue, A.Return, A.For, A.While,
                                                A.WhileLet, A.Loop, A.MatchExpr, A.IfExpr, A.IfLetExpr)):
        # A jump inside a tuple element, argument or other subexpression
        # can skip subsequent statements, including a holder replacement.
        return _live_before(node, set(), jumps)
    if isinstance(node, A.Closure):
        local = {p.name for p in node.params}
        for p in node.params:
            local.update(bound_names(p.pat))
        return names_in(node.body) - local
    if isinstance(node, A.For):
        local = bound_names(node.pat) | {node.var}
        return names_in(node.iter) | (names_in(node.body) - local)
    if isinstance(node, A.MatchExpr):
        names = names_in(node.scrut)
        for arm in node.arms:
            names.update(names_in((arm.body, arm.guard)) - bound_names(arm.pattern))
        return names
    if isinstance(node, (A.IfLetExpr, A.WhileLet)):
        body = node.then if isinstance(node, A.IfLetExpr) else node.body
        return (names_in(node.value) | (names_in(body) - bound_names(node.pattern))
                | names_in(getattr(node, "els", None)))
    if not is_dataclass(node) or isinstance(node, type):
        return set()
    names = set()
    if isinstance(node, (A.Macro, A.WriteMacro)) and node.fmt:
        try:
            skip = {"assert": 1, "assert_eq": 2, "assert_ne": 2}.get(getattr(node, "name", ""), 0)
            names.update(plan_format(node.fmt, len(node.args) - skip, node.format_names).captures)
        except ValueError:
            pass  # the expression checker diagnoses bad format strings
    for name in A.node_fields(type(node)):
        if name != "ty":
            names.update(names_in(getattr(node, name), jumps=jumps))
    return names


@dataclass(frozen=True)
class JumpTargets:
    """Sets of live holders on the two distinct exits from a loop body."""
    head: set
    exit: set

    def renamed(self, aliases):
        if not aliases:
            return self
        return JumpTargets({aliases.get(n, n) for n in self.head},
                           {aliases.get(n, n) for n in self.exit})


def _pattern_entry(block, local, continuation, jumps, guard=None):
    """A pattern hides outer names on entry, never on an outgoing edge."""
    hidden = {n: object() for n in local & (continuation | jumps.head | jumps.exit)}
    tail = {hidden.get(n, n) for n in continuation}
    inner = jumps.renamed(hidden)
    incoming = block_liveness(block, tail, jumps=inner)[0]
    incoming = (incoming | names_in(guard, jumps=inner)) - local
    visible = {key: name for name, key in hidden.items()}
    return {visible.get(n, n) for n in incoming}


def _body_entry(node, targets):
    if isinstance(node, A.For):
        local = bound_names(node.pat) | {node.var}
    elif isinstance(node, A.WhileLet):
        local = bound_names(node.pattern)
    else:
        local = set()
    return _pattern_entry(node.body, local, targets.head, targets)


def loop_targets(node, continuation):
    """Solve backwards liveness at the loop header.

    The transfer function has the form F(S) = gen | (S - kill): a holder
    is read on some path, or survives on at least one path through the
    body. No edge changes one holder into another. Consequently F(empty)
    is already the least fixed point. Cutting back edges for this one scan
    also avoids exponential iteration over nested loops. The forward pass
    then uses the solved header for both fallthrough and continue.
    """
    body = _body_entry(node, JumpTargets(set(), continuation))
    if isinstance(node, A.Loop):
        head = body
    elif isinstance(node, A.For):
        # The iterable is evaluated only once, before the first header.
        head = body | continuation
    else:
        test = node.cond if isinstance(node, A.While) else node.value
        head = _live_before(test, body | continuation)
    return JumpTargets(head, continuation)


def condition_successors(node, targets):
    return _body_entry(node, targets) | targets.exit


def branch_successors(node, continuation, jumps):
    """Live immediately after evaluating a conditional's discriminant."""
    if isinstance(node, A.MatchExpr):
        live = set()
        for arm in node.arms:
            live.update(_pattern_entry(arm.body, bound_names(arm.pattern),
                                       continuation, jumps, arm.guard))
        return live
    local = bound_names(node.pattern) if isinstance(node, A.IfLetExpr) else set()
    yes = _pattern_entry(node.then, local, continuation, jumps)
    no = block_liveness(node.els, continuation, jumps=jumps)[0] if node.els else continuation
    return yes | no


def _live_before(node, continuation, jumps=None):
    """Propagate reads and definite replacements along reachable edges."""
    if jumps is None:
        jumps = JumpTargets(set(), set())
    if isinstance(node, A.Return):
        return _live_before(node.expr, set(), jumps)
    if isinstance(node, A.Break):
        return _live_before(node.value, jumps.exit, jumps)
    if isinstance(node, A.Continue):
        return jumps.head
    if isinstance(node, (A.While, A.WhileLet, A.For, A.Loop)):
        head = loop_targets(node, continuation).head
        return _live_before(node.iter, head, jumps) if isinstance(node, A.For) else head
    if isinstance(node, A.Assign) and node.op is None and isinstance(node.place, A.Ident):
        return _live_before(node.value, continuation - {node.place.name}, jumps)
    if isinstance(node, A.BlockExpr):
        return block_liveness(node.block, continuation, jumps=jumps)[0]
    if isinstance(node, (A.IfExpr, A.IfLetExpr, A.MatchExpr)):
        successors = branch_successors(node, continuation, jumps)
        test = node.scrut if isinstance(node, A.MatchExpr) else (
            node.value if isinstance(node, A.IfLetExpr) else node.cond)
        return _live_before(test, successors, jumps)
    return names_in(node, jumps=jumps) | continuation


def block_liveness(block, continuation, lookup=None, *, jumps=None):
    """Return live sets at entry, after each statement, and after the tail.

    Use identity tokens for hidden outer bindings on every outgoing edge.
    While walking backwards a token becomes its visible name again at the
    first shadowing declaration, before checking the initializer.
    """
    if jumps is None:
        jumps = JumpTargets(set(), set())
    outgoing = continuation | jumps.exit | jumps.head
    shadowed = {}
    first = {}
    if outgoing:
        for i, stmt in enumerate(block.stmts):
            if isinstance(stmt, A.Let):
                for name in ({stmt.name} | bound_names(stmt.pat)) & outgoing:
                    if name not in shadowed:
                        var = lookup(name) if lookup else None
                        shadowed[name] = id(var) if var is not None else object()
                        first[name] = i
    tail = {shadowed.get(n, n) for n in continuation} if shadowed else continuation
    current = jumps.renamed(shadowed)
    live = _live_before(block.tail, tail, current)
    after = [None] * len(block.stmts)
    for i in reversed(range(len(block.stmts))):
        stmt = block.stmts[i]
        after[i] = live.copy()
        if isinstance(stmt, A.Let):
            for name in {stmt.name} | bound_names(stmt.pat):
                live = live - {name}
                if first.get(name) == i:
                    key = shadowed.pop(name)
                    if key in live:
                        live.remove(key)
                        live.add(name)
                    current = jumps.renamed(shadowed)
            if stmt.else_block:
                live.update(block_liveness(stmt.else_block, set(), jumps=current)[0])
            live = _live_before(stmt.value, live, current)
        else:
            live = _live_before(stmt.expr if isinstance(stmt, A.ExprStmt) else stmt, live, current)
    return live, after, tail
