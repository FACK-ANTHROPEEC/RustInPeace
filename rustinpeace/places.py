"""Rust places and lexical liveness for the structured ownership checker.

A root is resolved to a binding by the checker. Paths through named or tuple
fields are disjoint at the first different field. An index is opaque: even
different integer literals can overlap from the borrow checker's perspective.
"""
from __future__ import annotations

from dataclasses import dataclass, fields, is_dataclass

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


def names_in(node):
    """Names read by an expression, excluding declarations and local shadows."""
    if isinstance(node, A.Ident):
        return {node.name}
    if isinstance(node, (list, tuple)):
        return set().union(*(names_in(x) for x in node))
    if isinstance(node, A.Block):
        return block_liveness(node, set())[0]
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
    for f in fields(node):
        if f.name not in ("span", "ty"):
            names.update(names_in(getattr(node, f.name)))
    return names


def block_liveness(block, continuation):
    """Backward liveness. A new binding kills the previous name after its RHS."""
    live = names_in(block.tail) | continuation
    after = [None] * len(block.stmts)
    for i in reversed(range(len(block.stmts))):
        stmt = block.stmts[i]
        after[i] = live.copy()
        if isinstance(stmt, A.Let):
            # The new name stops at this block boundary. An outer binding
            # shadowed here may still be used by the continuation.
            live.difference_update(({stmt.name} | bound_names(stmt.pat)) - continuation)
        if (isinstance(stmt, A.ExprStmt) and isinstance(stmt.expr, A.Assign)
                and stmt.expr.op is None and isinstance(stmt.expr.place, A.Ident)):
            live.discard(stmt.expr.place.name)
            live.update(names_in(stmt.expr.value))
        else:
            live.update(names_in(stmt))
    return live, after
