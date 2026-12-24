"""Unified trait and impl method resolution for RustInPeace.

Pure Python stdlib only. Consolidates inherent impl lookup, trait impl lookup,
generic target matching, associated-type substitution, ambiguity detection
(`E0034`), and built-in bound checking into a single reusable module.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Collection, Mapping, Optional, Union

from .checker_types import (
    is_copy,
    is_int,
    is_numeric,
    satisfies_builtin_trait,
    subst_assoc,
    subst_type,
    type_head,
)
from .types import NamedType, format_type, parse_type, strip_all_refs, strip_refs


@dataclass(frozen=True)
class ImplRecord:
    """Normalized record for an inherent or trait `impl` block."""

    target: str
    trait_name: Optional[str] = None
    tparams: tuple[Any, ...] = ()
    methods: Mapping[str, Any] = field(default_factory=dict)
    assoc: Mapping[str, str] = field(default_factory=dict)
    where_bounds: Mapping[str, tuple[str, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class ResolvedMethod:
    """Result of resolving a method call on a receiver type."""

    fn_info: Any
    trait_name: Optional[str]
    impl_target: str
    subst: dict[str, str]
    assoc_map: dict[str, str]
    ret_type: str
    param_types: tuple[str, ...]


def _match_target(pattern: str, concrete: str, tparam_names: frozenset[str]) -> Optional[dict[str, str]]:
    """Match an impl target pattern (e.g. `Wrapper<T>`) against `concrete` (`Wrapper<i64>`).

    Returns a type-parameter substitution dict on match, or `None` on mismatch.
    """
    pat = strip_all_refs(pattern)
    con = strip_all_refs(concrete)
    if pat in tparam_names:
        return {pat: con}
    if pat == con:
        return {}
    try:
        pn = strip_refs(parse_type(pat))
        cn = strip_refs(parse_type(con))
        if isinstance(pn, NamedType) and isinstance(cn, NamedType) and pn.name == cn.name:
            if not pn.args and not cn.args:
                return {}
            if len(pn.args) == len(cn.args):
                out: dict[str, str] = {}
                for pa, ca in zip(pn.args, cn.args):
                    sub = _match_target(format_type(pa), format_type(ca), tparam_names)
                    if sub is None:
                        return None
                    for k, v in sub.items():
                        if k in out and out[k] != v:
                            return None
                        out[k] = v
                return out
        return None
    except ValueError:
        pass
    ph, pargs = type_head(pat)
    ch, cargs = type_head(con)
    if ph == ch and pargs is None and cargs is None:
        return {}
    if ph == ch and pargs is not None and cargs is not None and len(pargs) == len(cargs):
        out = {}
        for pa, ca in zip(pargs, cargs):
            sub = _match_target(pa, ca, tparam_names)
            if sub is None:
                return None
            for k, v in sub.items():
                if k in out and out[k] != v:
                    return None
                out[k] = v
        return out
    return None


def _extract_tparam_names(fn_info: Any) -> frozenset[str]:
    tps = getattr(fn_info, "tparams", None) or ()
    return frozenset(tp.name if hasattr(tp, "name") else str(tp) for tp in tps)


def _apply_substs(ty: str, subst: Mapping[str, str], assoc_map: Mapping[str, str]) -> str:
    if not ty:
        return ty
    out = subst_assoc(ty, assoc_map) if assoc_map else ty
    if subst:
        out = subst_type(out, subst)
    if assoc_map and "Self::" in out:
        out = subst_assoc(out, assoc_map)
    return out


class TraitResolver:
    """Unified index and lookup engine for inherent and trait `impl`s."""

    def __init__(
        self,
        *,
        inherent: Optional[list[ImplRecord]] = None,
        trait_impls: Optional[list[ImplRecord]] = None,
        traits: Optional[Mapping[str, Mapping[str, Any]]] = None,
        trait_assoc: Optional[Mapping[str, Collection[str]]] = None,
        struct_derives: Optional[Mapping[str, Collection[str]]] = None,
        enum_derives: Optional[Mapping[str, Collection[str]]] = None,
    ) -> None:
        self.inherent: list[ImplRecord] = list(inherent or ())
        self.trait_impls: list[ImplRecord] = list(trait_impls or ())
        self.traits: dict[str, dict[str, Any]] = {
            k: dict(v) for k, v in (traits or {}).items()
        }
        self.trait_assoc: dict[str, list[str]] = {
            k: list(v) for k, v in (trait_assoc or {}).items()
        }
        self.struct_derives: dict[str, set[str]] = {
            k: set(v) for k, v in (struct_derives or {}).items()
        }
        self.enum_derives: dict[str, set[str]] = {
            k: set(v) for k, v in (enum_derives or {}).items()
        }

    @classmethod
    def from_checker(cls, checker: Any) -> "TraitResolver":
        """Build a `TraitResolver` from a populated `Checker` instance."""
        inherent_by_target: dict[str, dict[str, Any]] = {}
        inherent_tparams: dict[str, tuple[Any, ...]] = {}
        for (target, mname), fn_info in getattr(checker, "methods", {}).items():
            inherent_by_target.setdefault(target, {})[mname] = fn_info
            if target not in inherent_tparams and getattr(fn_info, "tparams", None):
                inherent_tparams[target] = tuple(fn_info.tparams)
        inherent = [
            ImplRecord(
                target=target,
                trait_name=None,
                tparams=inherent_tparams.get(target, ()),
                methods=methods,
            )
            for target, methods in inherent_by_target.items()
        ]

        trait_assoc_map = getattr(checker, "trait_impl_assoc", {}) or {}
        trait_records: list[ImplRecord] = []
        for trait_name, by_target in getattr(checker, "trait_impls", {}).items():
            for target, methods in by_target.items():
                tps: tuple[Any, ...] = ()
                for fn_info in methods.values():
                    if getattr(fn_info, "tparams", None):
                        tps = tuple(fn_info.tparams)
                        break
                assoc = dict(trait_assoc_map.get((trait_name, target), {}) or {})
                trait_records.append(
                    ImplRecord(
                        target=target,
                        trait_name=trait_name,
                        tparams=tps,
                        methods=dict(methods),
                        assoc=assoc,
                    )
                )

        return cls(
            inherent=inherent,
            trait_impls=trait_records,
            traits=getattr(checker, "traits", {}),
            trait_assoc=getattr(checker, "trait_assoc", {}),
            struct_derives=getattr(checker, "struct_derives", {}),
            enum_derives=getattr(checker, "enum_derives", {}),
        )

    def _build_resolved(
        self,
        rec: ImplRecord,
        fn_info: Any,
        receiver_ty: str,
        tmap: dict[str, str],
    ) -> ResolvedMethod:
        subst = dict(tmap)
        subst["Self"] = receiver_ty
        assoc_map = {k: subst_type(v, subst) for k, v in rec.assoc.items()}
        ret_type = _apply_substs(getattr(fn_info, "ret", "()"), subst, assoc_map)
        params = tuple(
            _apply_substs(p.ty, subst, assoc_map)
            for p in (getattr(fn_info, "params", None) or ())
        )
        return ResolvedMethod(
            fn_info=fn_info,
            trait_name=rec.trait_name,
            impl_target=rec.target,
            subst=subst,
            assoc_map=assoc_map,
            ret_type=ret_type,
            param_types=params,
        )

    def _match_record(self, rec: ImplRecord, receiver_ty: str, fn_info: Any) -> Optional[dict[str, str]]:
        con = strip_all_refs(receiver_ty)
        tparam_names = frozenset(
            tp.name if hasattr(tp, "name") else str(tp) for tp in rec.tparams
        ) | _extract_tparam_names(fn_info)
        # First try full structural match (supports `Wrapper<T>` vs `Wrapper<i64>`).
        tmap = _match_target(rec.target, con, tparam_names)
        if tmap is not None:
            return tmap
        # Also match `target` against receiver head when impl is keyed by bare head (`Wrapper`).
        rhead, rargs = type_head(con)
        if rec.target == rhead:
            if rargs and rec.tparams and len(rargs) == len(rec.tparams):
                return {
                    (tp.name if hasattr(tp, "name") else str(tp)): arg
                    for tp, arg in zip(rec.tparams, rargs)
                }
            return {}
        return None

    def resolve_method(
        self,
        receiver_ty: str,
        method_name: str,
        in_scope_traits: Optional[Collection[str]] = None,
    ) -> Union[ResolvedMethod, list[ResolvedMethod], None]:
        """Resolve `receiver_ty.method_name`.

        - Prefers inherent impls over trait impls (Rust lookup order).
        - Returns a single `ResolvedMethod` on unique match.
        - Returns a `list[ResolvedMethod]` when multiple in-scope traits match (`E0034`).
        - Returns `None` if no matching method exists.
        """
        con = strip_all_refs(receiver_ty)
        for rec in self.inherent:
            fn_info = rec.methods.get(method_name)
            if fn_info is None:
                continue
            tmap = self._match_record(rec, con, fn_info)
            if tmap is not None:
                return self._build_resolved(rec, fn_info, con, tmap)

        scope = set(in_scope_traits) if in_scope_traits is not None else None
        hits: list[ResolvedMethod] = []
        seen_traits: set[str] = set()
        for rec in self.trait_impls:
            if rec.trait_name is None:
                continue
            if scope is not None and rec.trait_name not in scope:
                continue
            if rec.trait_name in seen_traits:
                continue
            fn_info = rec.methods.get(method_name)
            if fn_info is None:
                continue
            tmap = self._match_record(rec, con, fn_info)
            if tmap is not None:
                seen_traits.add(rec.trait_name)
                hits.append(self._build_resolved(rec, fn_info, con, tmap))

        if not hits:
            return None
        if len(hits) == 1:
            return hits[0]
        return hits

    def resolve_assoc(self, trait_name: str, target_ty: str, assoc_name: str) -> Optional[str]:
        """Resolve associated type `<target_ty as trait_name>::assoc_name`."""
        con = strip_all_refs(target_ty)
        for rec in self.trait_impls:
            if rec.trait_name != trait_name or assoc_name not in rec.assoc:
                continue
            dummy = rec.methods.values()
            sample_fn = next(iter(dummy), None)
            tmap = self._match_record(rec, con, sample_fn) if sample_fn is not None else _match_target(
                rec.target, con, frozenset(tp.name if hasattr(tp, "name") else str(tp) for tp in rec.tparams)
            )
            if tmap is not None:
                subst = dict(tmap)
                subst["Self"] = con
                return subst_type(rec.assoc[assoc_name], subst)
        return None

    def _satisfies_single_bound(self, ty: str, bound: str) -> bool:
        con = strip_all_refs(ty)
        head, _ = type_head(con)

        # Explicit trait impl wins first.
        for rec in self.trait_impls:
            if rec.trait_name != bound:
                continue
            tparam_names = frozenset(tp.name if hasattr(tp, "name") else str(tp) for tp in rec.tparams)
            if _match_target(rec.target, con, tparam_names) is not None or rec.target == head:
                return True

        derives = self.struct_derives.get(head, set()) | self.enum_derives.get(head, set())
        if bound in derives:
            return True

        if bound == "Copy":
            return is_copy(ty)
        if bound == "Clone":
            return is_copy(ty) or con == "String" or head in ("Vec", "Option", "Result")
        if bound in ("PartialEq", "PartialOrd"):
            return is_numeric(con) or con in ("bool", "char", "str", "String")
        if bound in ("Eq", "Ord"):
            # IEEE floats do NOT implement Eq or Ord.
            return is_int(con) or con in ("bool", "char", "str", "String")
        if bound == "Hash":
            # IEEE floats do NOT implement Hash.
            return satisfies_builtin_trait("Hash", ty)
        if bound in ("Display", "Debug"):
            if bound == "Display":
                return satisfies_builtin_trait("Display", ty)
            return is_numeric(con) or con in ("bool", "char", "str", "String")
        return False

    def check_bounds(self, ty: str, bounds: Collection[str]) -> list[str]:
        """Return the list of trait bounds in `bounds` NOT satisfied by `ty`."""
        missing: list[str] = []
        for bound in bounds:
            if not self._satisfies_single_bound(ty, bound):
                missing.append(bound)
        return missing
