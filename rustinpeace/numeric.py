"""Bidirectional hints for fixed-width arithmetic in blocks.

A block's expected result type can constrain unsuffixed literals through a
chain of local bindings. Use only operations with a known common width.
A cast or a comparison stops propagation and a new binding kills the name.
"""
from . import ast_nodes as A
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


def numeric_bindings(block, expected, env=None):
    hints = {}
    pending = {}

    def constrain(expr, ty):
        if not is_numeric(ty):
            return
        if isinstance(expr, A.Ident):
            pending[expr.name] = ty
        elif isinstance(expr, A.Unary) and expr.op in ("-", "!"):
            constrain(expr.expr, ty)
        elif isinstance(expr, A.Binary) and expr.op in ("+", "-", "*", "/", "%", "&", "|", "^", "<<", ">>"):
            constrain(expr.left, ty)
            if expr.op not in ("<<", ">>"):
                constrain(expr.right, ty)

    def learn_condition(cond):
        if not isinstance(cond, A.Binary):
            return
        for a, b in ((cond.left, cond.right), (cond.right, cond.left)):
            if isinstance(a, A.Ident) and env and a.name in env:
                constrain(b, env[a.name].ty)

    constrain(block.tail, expected)
    for stmt in reversed(block.stmts):
        if isinstance(stmt, A.While):
            learn_condition(stmt.cond)
        if isinstance(stmt, A.Let) and stmt.name:
            inferred = pending.pop(stmt.name, None)
            ty = stmt.ty or inferred
            if is_numeric(ty) and stmt.value is not None:
                hints[id(stmt)] = ty
                constrain(stmt.value, ty)
    return hints
