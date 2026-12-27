"""Typed HIR snapshot decoupling `Checker` from `CodeGen`.

Pure Python stdlib only. `lower_to_hir(checker)` snapshots the checker's
resolved declarations, `Copy` types, evaluated constants, glob-imported enum
variants, iterator item types, and per-AST-node `ty` / `call_kind` side tables
into an immutable `HirProgram`.
"""

from __future__ import annotations

from dataclasses import dataclass, field, is_dataclass
from typing import TYPE_CHECKING, Optional

from . import ast_nodes as A
from .cfg import Cfg, build_cfg, validate_cfg
from .trait_resolve import TraitResolver
from .pattern_ir import SliceLayout

if TYPE_CHECKING:
    from .checker import Checker
    from .checker_types import FnInfo


@dataclass(frozen=True)
class HirProgram:
    """Immutable typed handoff contract between `Checker` and `CodeGen`."""

    program: Optional[A.Program]
    fns: dict[str, FnInfo]
    structs: dict[str, list[tuple[str, str]]]
    tuple_structs: dict[str, bool]
    enums: dict[str, dict[str, Optional[list[str]]]]
    traits: dict[str, dict[str, FnInfo]]
    trait_impls: dict[str, dict[str, dict[str, FnInfo]]]
    copy_types: frozenset[str]
    consts: dict[str, tuple[str, object]]
    glob_variants: dict[str, tuple[str, str]]
    iter_items: dict[str, str]
    node_types: dict[int, str]
    call_kinds: dict[int, str]
    cfgs: dict[str, Cfg] = field(default_factory=dict)
    trait_resolver: Optional[TraitResolver] = None
    slice_patterns: dict[int, SliceLayout] = field(default_factory=dict)


def _walk_ast(node: object, seen: set[int], node_types: dict[int, str], call_kinds: dict[int, str], layouts) -> None:
    """Recursively snapshot `ty` and `call_kind` annotations from AST nodes."""
    if node is None or isinstance(node, (int, float, str, bool, bytes)):
        return
    nid = id(node)
    if nid in seen:
        return
    seen.add(nid)

    if isinstance(node, (list, tuple)):
        for item in node:
            _walk_ast(item, seen, node_types, call_kinds, layouts)
        return
    if isinstance(node, dict):
        for val in node.values():
            _walk_ast(val, seen, node_types, call_kinds, layouts)
        return
    if not is_dataclass(node) or isinstance(node, type):
        return

    if isinstance(node, A.PatSlice) and hasattr(node, "layout"):
        layouts[nid] = node.layout
    ty = getattr(node, "ty", None)
    if isinstance(ty, str) and ty:
        node_types[nid] = ty
    ck = getattr(node, "call_kind", None)
    if isinstance(ck, str) and ck:
        call_kinds[nid] = ck

    for name in A.node_fields(type(node)):
        _walk_ast(getattr(node, name), seen, node_types, call_kinds, layouts)


def lower_to_hir(checker: Checker) -> HirProgram:
    """Build an immutable `HirProgram` snapshot from a finished `Checker`."""
    enums = {name: dict(variants) for name, variants in getattr(checker, "enums", {}).items()}
    structs = {name: list(flds) for name, flds in getattr(checker, "structs", {}).items()}
    tuple_structs = dict(getattr(checker, "tuple_structs", {}))

    copy_set: set[str] = set()
    for name, derives in getattr(checker, "struct_derives", {}).items():
        if name in structs and "Copy" in (derives or ()):
            copy_set.add(name)
    for name, derives in getattr(checker, "enum_derives", {}).items():
        if name in enums and "Copy" in (derives or ()):
            copy_set.add(name)

    glob_variants: dict[str, tuple[str, str]] = {}
    for local, path in getattr(checker, "uses", {}).items():
        if (
            isinstance(path, tuple)
            and len(path) == 2
            and path[0] in enums
            and path[1] in enums[path[0]]
        ):
            glob_variants[local] = (path[0], path[1])

    node_types: dict[int, str] = {}
    call_kinds: dict[int, str] = {}
    program = getattr(checker, "program", None)
    layouts: dict[int, SliceLayout] = {}
    _walk_ast(program, set(), node_types, call_kinds, layouts)

    traits = {t: dict(ms) for t, ms in getattr(checker, "traits", {}).items()}
    trait_impls = {
        t: {ty: dict(ms) for ty, ms in by_ty.items()}
        for t, by_ty in getattr(checker, "trait_impls", {}).items()
    }

    cfgs: dict[str, Cfg] = {}
    if program is not None:
        for item in getattr(program, "items", ()) or ():
            if isinstance(item, A.FnDecl):
                cfgs[item.name] = build_cfg(item)
            elif isinstance(item, A.ImplBlock):
                target = item.target + ("<" + ", ".join(item.args) + ">" if item.args else "")
                trait = item.trait_name
                if trait and item.trait_args:
                    trait += "<" + ", ".join(item.trait_args) + ">"
                owner = f"<{target} as {trait}>" if trait else target
                for method in item.methods:
                    if method.body is not None:
                        name = f"{owner}::{method.name}"
                        cfg = build_cfg(method)
                        cfg.fn_name = name
                        cfgs[name] = cfg

    trait_resolver = TraitResolver.from_checker(checker)

    return HirProgram(
        program=program,
        fns=dict(getattr(checker, "fns", {})),
        structs=structs,
        tuple_structs=tuple_structs,
        enums=enums,
        traits=traits,
        trait_impls=trait_impls,
        copy_types=frozenset(copy_set),
        consts=dict(getattr(checker, "consts", {})),
        glob_variants=glob_variants,
        iter_items=dict(getattr(checker, "iter_items", {})),
        node_types=node_types,
        slice_patterns=layouts,
        call_kinds=call_kinds,
        cfgs=cfgs,
        trait_resolver=trait_resolver,
    )


def validate_hir(hir: HirProgram) -> list[str]:
    """Validate structural invariants of a `HirProgram`.

    Returns a list of human-readable error strings (empty list means valid).
    """
    errors: list[str] = []
    if not isinstance(hir, HirProgram):
        return [f"expected HirProgram, got {type(hir).__name__}"]

    for name, cfg in hir.cfgs.items():
        errors.extend(f"{name}: {issue}" for issue in validate_cfg(cfg))

    for local, target in hir.glob_variants.items():
        if not isinstance(local, str) or not local:
            errors.append(f"invalid glob_variants key: {local!r}")
            continue
        if not isinstance(target, tuple) or len(target) != 2:
            errors.append(f"glob_variants[{local!r}] must be (enum, variant), got {target!r}")
            continue
        enum_name, var_name = target
        if enum_name not in hir.enums:
            errors.append(f"glob_variants[{local!r}] references unknown enum {enum_name!r}")
        elif var_name not in hir.enums[enum_name]:
            errors.append(
                f"glob_variants[{local!r}] references unknown variant {enum_name!r}::{var_name!r}"
            )

    for cname in hir.copy_types:
        if cname not in hir.structs and cname not in hir.enums:
            errors.append(f"copy_types entry {cname!r} not found in structs or enums")

    for k in hir.consts:
        if not isinstance(k, str) or not k:
            errors.append(f"invalid const key: {k!r}")

    for nid, ty in hir.node_types.items():
        if not isinstance(nid, int) or not isinstance(ty, str) or not ty:
            errors.append(f"invalid node_types entry: {nid!r} -> {ty!r}")

    for nid, layout in hir.slice_patterns.items():
        if not isinstance(layout, SliceLayout) or not layout.element or min(layout.prefix, layout.suffix) < 0:
            errors.append(f"invalid slice pattern layout: {layout!r}")
        elif layout.width is not None and not layout.accepts(layout.width):
            errors.append(f"impossible slice pattern width: {layout.width}")

    for nid, ck in hir.call_kinds.items():
        if not isinstance(nid, int) or not isinstance(ck, str) or not ck:
            errors.append(f"invalid call_kinds entry: {nid!r} -> {ck!r}")

    return errors
