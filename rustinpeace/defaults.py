"""Resolve Default at a concrete use, before code generation.

A plan describes construction, never a shared instance. Re-evaluate it for
each array element and only on the branch that actually needs a default.
"""
from __future__ import annotations

from dataclasses import dataclass

from . import ast_nodes as A
from .checker_types import (
    array_parts, is_numeric, is_tuple, slice_elem, subst_type, tuple_elems, type_head, unknown,
)
from .diagnostics import CompileError
from .types import is_ref, strip_ref_once


@dataclass(frozen=True)
class Default:
    kind: str
    name: str = ""
    elements: tuple[Default, ...] = ()
    length: int = 0


def default_for(checker, ty, span, *, params=(), active=()):
    if ty in params:
        return Default("parameter", ty)
    head, args = type_head(ty)
    if is_numeric(ty) or head in ("()", "char", "bool", "String", "Vec", "VecDeque", "Option",
                                  "HashMap", "BTreeMap", "HashSet", "PathBuf"):
        return Default("builtin", head)
    if is_ref(ty):
        inner = strip_ref_once(ty)
        if inner == "str":
            return Default("builtin", "String")
        if slice_elem(inner) is not None:
            return Default("builtin", "Vec")
    if head in checker.trait_impls.get("Default", {}):
        return Default("manual", head)
    if ty in active or len(active) > 80:
        raise CompileError(f"recursive default construction of `{ty}`", span=span)

    def child(t):
        return default_for(checker, t, span, params=params, active=active + (ty,))

    if head == "Box" and args:
        return child(args[0])
    if is_tuple(ty):
        return Default("tuple", elements=tuple(child(t) for t in tuple_elems(ty)))
    array = array_parts(ty)
    if array and array[1] <= 32:
        return Default("array", elements=(child(array[0]),) if array[1] else (), length=array[1])
    if "Default" in checker.struct_derives.get(head, ()):
        subst = {p.name: a for p, a in zip(checker.struct_tparams[head], args or [])}
        for arg in args or ():
            child(arg)
        fields = tuple(child(subst_type(t, subst)) for _, t in checker.structs[head])
        return Default("struct", head, fields)
    if "Default" in checker.enum_derives.get(head, ()):
        return Default("enum", head)
    raise CompileError(f"the trait bound `{ty}: Default` is not satisfied", code="E0277", span=span)


def validate_default(checker, item):
    if item.name in checker.trait_impls.get("Default", {}):
        raise CompileError(f"conflicting implementations of trait `Default` for type `{item.name}`",
                           code="E0119", span=item.span)
    if isinstance(item, A.EnumDecl):
        if item.default_variant is None:
            raise CompileError("`#[derive(Default)]` on enum with no `#[default]`",
                               code="E0665", span=item.span,
                               help="mark a single unit variant with #[default]")
        return
    params = {p.name for p in item.tparams}
    for _, ty in item.fields:
        default_for(checker, ty, item.span, params=params)


def check_default_call(checker, owner, e, hint):
    checker._arity(0, e.args, e, "function `default`")
    callee = e.callee
    checker._type_arguments("default", callee.turbofish, 0, e.span)
    if owner == "Default":
        if not hint or unknown(hint):
            raise CompileError("cannot call associated function on trait without specifying the "
                               "corresponding `impl` type", code="E0790", span=e.span,
                               help="write Type::default() or annotate the binding")
        ty = hint
    else:
        n = checker.declarations.arity.get(owner, 0)
        args = checker._constructor_args(owner, callee.owner_args, n, e.span, hint)
        if owner in ("Vec", "VecDeque", "HashMap", "BTreeMap", "HashSet"):
            # The default is empty and places no bound on its elements.
            args = [arg or checker.fresh_infer() for arg in args]
        elif any(not arg or unknown(arg) for arg in args):
            raise CompileError("type annotations needed", code="E0282", span=e.span)
        ty = owner + ("<" + ",".join(args) + ">" if args else "")
    try:
        e.default = default_for(checker, ty, e.span)
    except CompileError as exc:
        if owner != "Default" and exc.code == "E0277":
            raise CompileError(f"no associated function or constant named `default` found for `{ty}`",
                               code="E0599", span=e.span) from exc
        raise
    e.call_kind = "default"
    return ty
