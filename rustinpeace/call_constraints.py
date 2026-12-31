"""Instantiate associated outputs and collect type evidence before checking a call.

Projection equations belong to the function's real inference context.
ArgumentHints uses a separate speculative table. Hints can guide a literal
or closure, but cannot certify a coercion or change move or loan order.
"""
from dataclasses import dataclass, replace

from . import ast_nodes as A
from . import types as ir
from .diagnostics import CompileError
from .checker_types import (
    InferCtx, fn_bound_type, fn_type_parts, is_fn_bound, is_infer_var, is_fn_type,
    subst_assoc, subst_type, type_head, unknown,
)


def applied_type(name, params, env):
    if not params:
        return name
    return name + "<" + ",".join(env[p.name] for p in params) + ">"


def function_type(inputs, output):
    return "fn(" + ",".join(inputs) + ")->" + output


def variant_signature(name):
    """The standard variants use the same generic slots as user variants."""
    params = [A.TypeParam("T")]
    if name == "Some":
        return "Option", params, ["T"]
    params.append(A.TypeParam("E"))
    return "Result", params, ["E" if name == "Err" else "T"]


@dataclass(frozen=True)
class Projection:
    """A one-way equation: the output alone cannot identify an implementation."""
    owner: str
    trait: str
    name: str
    output: str
    span: A.Span


def instantiate_projections(checker, params, env, span, signature):
    """Give each associated output one slot throughout a single instantiation.

    Lower before substituting type variables. A still unknown receiver cannot
    be used as a path segment, and an associated result can itself contain
    types from the caller's namespace. Never substitute those a second time.
    """
    slots = {}

    def lower(text):
        if "::" not in text:
            return text
        replacements = {}
        for node, matches in checker._projections(text, params):
            if len(matches) != 1:
                continue  # declaration diagnostics own missing or ambiguous bounds
            trait = matches[0]
            if type_head(trait)[0] in ("Iterator", "IntoIterator"):
                trait = type_head(trait)[0]
            key = node.base.name, trait, node.name
            if key not in slots:
                slots[key] = checker.fresh_infer()
            replacements[str(node)] = slots[key]
        return subst_assoc(text, replacements)

    def bound(text):
        if is_fn_bound(text):
            return text[:text.index("(")] + lower(fn_bound_type(text))[2:]
        return lower(text)

    signature = [lower(t) for t in signature]
    lowered = []
    for tp in params:
        if any("::" in b for b in tp.bounds) or tp.equalities or tp.predicates:
            tp = replace(tp, bounds=[bound(b) for b in tp.bounds],
                         equalities=[(bound(b), k, lower(t)) for b, k, t in tp.equalities],
                         predicates={s: [bound(b) for b in bs] for s, bs in tp.predicates.items()})
        lowered.append(tp)
    goals = [Projection(env[owner], checker._subst_bound(trait, env), name, output, span)
             for (owner, trait, name), output in slots.items()]
    checker.infer.projections.extend(goals)
    return lowered, signature, goals


class ArgumentHints:
    """A speculative unification table, independent of the checker's bindings.

    Allocate any extra variables in the caller's namespace so a partially
    solved shape like Vec<?3> is a valid hint. Only ordinary expression
    checking can commit an equation to the surrounding function.
    """
    def __init__(self, checker, formal, args):
        self.checker = checker
        self.fresh = checker.fresh_infer
        self.table = InferCtx(coerce_never=False)
        # A single unconstrained operand has no sibling to learn from.
        # Skip the lookahead when the same variable cannot recur inside it.
        if len(formal) == 1 and is_infer_var(formal[0]):
            return
        for ty, expr in zip(formal, args):
            ty = checker.resolve_ty(ty)
            if unknown(ty):
                self._constrain(ty, expr)

    def resolve(self, ty):
        # Actual constraints gathered during checking always take precedence.
        ty = self.checker.resolve_ty(ty)
        return self.checker.resolve_ty(self.table.resolve(ty))

    def project(self, goals):
        """Use later arguments as hints without committing receiver types."""
        for goal in goals:
            owner, trait = self.resolve(goal.owner), self.resolve(goal.trait)
            if unknown(owner) or unknown(trait):
                continue
            try:
                value = self.checker._associated_value(owner, trait, goal.name)
            except CompileError:
                continue  # speculative evidence never owns diagnostics
            if value:
                self.table.unify(goal.output, value)

    def _constrain(self, ty, expr):
        actual = self._shape(expr)
        if actual and actual != "!":
            # Failure is transactional. The checking pass owns diagnostics,
            # including legal coercions that do not unify by exact equality.
            self.table.unify(ty, actual)

    def _instance(self, params, explicit):
        if explicit and len(explicit) != len(params):
            return None
        return {p.name: self.checker._replace_wildcards(self.checker.norm_type(t))
                for p, t in zip(params, explicit or ["_"] * len(params))}

    def _constructor(self, name, params, fields, explicit):
        env = self._instance(params, explicit)
        if env is None:
            return None
        return function_type((subst_type(t, env) for t in fields), applied_type(name, params, env))

    def _item(self, expr):
        c = self.checker
        if isinstance(expr, A.Ident):
            name = expr.name
            var = None if expr.resolved_item else c.lookup(name)
            if var is not None:
                if getattr(c, "int_lit_vars", {}).get(name) is var or getattr(var, "flex_default_int", False):
                    return None
                return c.resolve_ty(var.type)
            if name in c.consts:
                return c.consts[name][0]
            if name in c.unit_structs:
                return name
            if name in ("Some", "Ok", "Err"):
                return self._constructor(*variant_signature(name), expr.turbofish)
            if c.tuple_structs.get(name):
                return self._constructor(name, c.struct_tparams.get(name, []),
                                         [t for _, t in c.structs[name]], expr.turbofish)
            fn = c.fns.get(name)
            if fn and fn.self_kind is None:
                env = self._instance(fn.tparams or (), expr.turbofish)
                if env is not None:
                    sig = function_type((p.ty for p in fn.params), fn.ret)
                    # Projections are normalized by the checking pass only.
                    if "::" not in sig:
                        return subst_type(sig, env)
        elif isinstance(expr, A.Path) and len(expr.parts) == 2:
            owner, name = expr.parts
            if name in c.enums.get(owner, {}):
                fields = c.enums[owner][name]
                sig = self._constructor(owner, c.enum_tparams.get(owner, []),
                                        fields or (), expr.owner_args or expr.turbofish)
                if sig and fields is None:
                    return fn_type_parts(sig)[1]
                return sig
            if (owner, name) in c.assoc:
                fn = c.assoc[owner, name]
                if not fn.tparams:
                    return function_type((p.ty for p in fn.params), subst_type(fn.ret, {"Self": owner}))
            elif owner == "String" and name in ("new", "from"):
                return function_type([] if name == "new" else [self.fresh()], "String")
        return None

    def _shape(self, e):
        if isinstance(e, (A.IntLit, A.FloatLit)):
            return e.suffix or None
        if isinstance(e, A.BoolLit):
            return "bool"
        if isinstance(e, A.CharLit):
            return "char"
        if isinstance(e, A.StrLit):
            return "str"
        if isinstance(e, A.ByteStrLit):
            return f"&[u8;{len(e.value)}]"
        if isinstance(e, A.Cast):
            return self.checker.norm_type(e.ty)
        if isinstance(e, (A.Ident, A.Path)):
            return self._item(e)
        if isinstance(e, A.Unary):
            if e.op in ("&", "&mut"):
                return ("&" if e.op == "&" else "&mut ") + (self._shape(e.expr) or self.fresh())
            if e.op == "-":
                return self._shape(e.expr)
        if isinstance(e, A.TupleLit):
            return ir.compact_tuple(self._shape(x) or self.fresh() for x in e.items)
        if isinstance(e, A.ArrayLit) or isinstance(e, A.Macro) and e.name == "vec":
            array = isinstance(e, A.ArrayLit)
            items = e.items if array else e.args
            slot = self.fresh()
            for item in items[:1] if e.repeat else items:
                self._constrain(slot, item)
            if not array:
                return f"Vec<{slot}>"
            if e.repeat and not isinstance(items[1], A.IntLit):
                return None
            length = items[1].value if e.repeat else len(items)
            return f"[{slot};{length}]"
        if isinstance(e, A.StructLit) and e.name in self.checker.structs:
            params = self.checker.struct_tparams.get(e.name, [])
            env = self._instance(params, e.turbofish)
            if env is not None:
                fields = dict(self.checker.structs[e.name])
                for name, value in e.fields:
                    if name in fields:
                        self._constrain(subst_type(fields[name], env), value)
                return applied_type(e.name, params, env)
        if isinstance(e, A.Closure):
            return function_type((p.ty or self.fresh() for p in e.params), e.return_type or self.fresh())
        if isinstance(e, A.Call):
            sig = self._item(e.callee)
            parts = fn_type_parts(sig) if sig and is_fn_type(sig) else None
            if parts and len(parts[0]) == len(e.args):
                for ty, arg in zip(parts[0], e.args):
                    self._constrain(ty, arg)
                return parts[1]
        return None
