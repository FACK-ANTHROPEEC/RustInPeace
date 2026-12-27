"""Bidirectional hints for fixed-width arithmetic in blocks.

A block's expected result type can constrain unsuffixed literals through a
chain of local bindings. Use only operations with a known common width.
A cast or a comparison stops propagation and a new binding kills the name.
"""
from dataclasses import is_dataclass

from . import ast_nodes as A
from .places import bound_names
from .checker_types import is_int, is_numeric


def cast_literal_hint(expr, target):
    """Only a literal operand receives a cast's destination width."""
    if isinstance(expr, A.Unary) and expr.op == "-":
        expr = expr.expr
    if isinstance(expr, A.IntLit) and not expr.suffix:
        if target == "char":
            return "u8"
        if is_int(target):
            return target
    return None


def integer_choices(expr):
    """Collect the result path and literals of an unconstrained integer join.

    A later use may choose their width together. Never visit branch tests,
    guards or executed statements. A concrete branch prevents refinement.
    """
    if isinstance(expr, A.IntLit) and not expr.suffix:
        return (expr,)
    if isinstance(expr, A.Unary) and expr.op == "-" and isinstance(expr.expr, A.IntLit) and not expr.expr.suffix:
        return (expr,)
    if isinstance(expr, A.BlockExpr):
        tails = [expr.block.tail]
    elif isinstance(expr, (A.IfExpr, A.IfLetExpr)) and expr.els:
        tails = [expr.then.tail, expr.els.tail]
    elif isinstance(expr, A.MatchExpr) and expr.arms:
        tails = [arm.body.tail for arm in expr.arms]
    else:
        return ()
    choices = [expr]
    for tail in tails:
        path = integer_choices(tail)
        if not path:
            return ()
        choices.extend(path)
    return tuple(choices)


def numeric_bindings(block, expected, env=None, *, constants=None):
    hints = {}
    pending = {}

    def constrain(expr, ty):
        if not is_numeric(ty):
            return
        if isinstance(expr, A.Ident):
            pending[expr.name] = ty
        elif isinstance(expr, A.Index) and isinstance(expr.recv, A.Ident) and not isinstance(expr.index, A.Range):
            pending[expr.recv.name, "element"] = ty
        elif isinstance(expr, A.Unary) and expr.op in ("-", "!"):
            constrain(expr.expr, ty)
        elif isinstance(expr, A.Binary) and expr.op in ("+", "-", "*", "/", "%", "&", "|", "^", "<<", ">>"):
            constrain(expr.left, ty)
            if expr.op not in ("<<", ">>"):
                constrain(expr.right, ty)

    def pattern_hint(pattern, value):
        if isinstance(pattern, A.PatIdent) and not pattern.is_ref:
            ty = pending.get(pattern.name)
            if is_numeric(ty):
                constrain(value, ty)
                return ty
        if (isinstance(pattern, A.PatTuple) and isinstance(value, A.TupleLit)
                and len(pattern.items) == len(value.items)):
            types = [pattern_hint(p, v) for p, v in zip(pattern.items, value.items)]
            if any(types):
                return "(" + ",".join(t or "_" for t in types) + (",)" if len(types) == 1 else ")")
        return None

    def index_constraints(node):
        """Collect width evidence in this lexical scope before defaulting.

        A loop can constrain an outer counter. Transfer hints for free
        names only, dropping any shadowed locals as we walk backwards.
        """
        if isinstance(node, (A.Closure, A.Span)):
            return
        if isinstance(node, A.Block):
            outer = pending.copy()
            pending.clear()
            index_constraints(node.tail)
            for child in reversed(node.stmts):
                if isinstance(child, A.Let):
                    for name in bound_names(child.pat) if child.pat else (child.name,):
                        pending.pop(name, None)
                    index_constraints(child.value)
                else:
                    index_constraints(child)
            pending.update(outer)
            return
        if isinstance(node, (A.For, A.Arm, A.WhileLet, A.IfLetExpr)):
            # Their patterns can introduce another scope.
            return
        if constants and isinstance(node, A.Binary) and node.op in ("<", ">", "<=", ">=", "==", "!="):
            for a, b in ((node.left, node.right), (node.right, node.left)):
                if isinstance(a, A.Ident) and a.name in constants:
                    constrain(b, constants[a.name][0])
        if isinstance(node, A.Index):
            if isinstance(node.index, A.Range):
                constrain(node.index.start, "usize")
                constrain(node.index.end, "usize")
            else:
                constrain(node.index, "usize")
        if isinstance(node, (tuple, list)):
            for child in node:
                index_constraints(child)
        elif is_dataclass(node):
            for field in A.node_fields(type(node)):
                index_constraints(getattr(node, field))

    def learn_condition(cond):
        if not isinstance(cond, A.Binary):
            return
        for a, b in ((cond.left, cond.right), (cond.right, cond.left)):
            if isinstance(a, A.Ident) and env and a.name in env:
                constrain(b, env[a.name].ty)

    constrain(block.tail, expected)
    index_constraints(block.tail)
    for stmt in reversed(block.stmts):
        if isinstance(stmt, A.While):
            learn_condition(stmt.cond)
        if isinstance(stmt, A.Let) and stmt.pat:
            if not stmt.ty:
                ty = pattern_hint(stmt.pat, stmt.value)
                if ty:
                    hints[id(stmt)] = ty
            for name in bound_names(stmt.pat):
                pending.pop(name, None)
        if isinstance(stmt, A.Let) and stmt.name:
            inferred = pending.pop(stmt.name, None)
            element = pending.pop((stmt.name, "element"), None)
            if (element and not stmt.ty and isinstance(stmt.value, A.Macro)
                    and stmt.value.name == "vec"):
                hints[id(stmt)] = f"Vec<{element}>"
            ty = stmt.ty or inferred
            if is_numeric(ty):
                hints[id(stmt)] = ty
                constrain(stmt.value, ty)
        index_constraints(stmt.value if isinstance(stmt, A.Let) else stmt)
    return hints
