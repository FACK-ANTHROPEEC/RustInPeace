"""Unified trait and impl method resolution for RustInPeace.

Pure Python stdlib only. Consolidates inherent impl lookup, trait impl lookup,
generic target matching, associated-type substitution, ambiguity detection
(`E0034`), and built-in bound checking into a single reusable module.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Collection, Mapping, Optional, Union

from .builtin_traits import supports
from .checker_types import _format_compact, subst_assoc, subst_type, type_head
from .types import ParamType, children, is_ref, parse_type, same_constructor, strip_all_refs, strip_refs


@dataclass(frozen=True)
class ImplRecord:
    """Normalized record for an inherent or trait `impl` block."""

    target: str
    trait_name: Optional[str] = None
    tparams: tuple[Any, ...] = ()
    methods: Mapping[str, Any] = field(default_factory=dict)
    assoc: Mapping[str, str] = field(default_factory=dict)
    where_bounds: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    # Substitutions from declaration parameters to the impl's type namespace.
    trait_args: Mapping[str, str] = field(default_factory=dict)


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
    try:
        pat = strip_refs(parse_type(pattern, type_params=tparam_names))
        con = strip_refs(parse_type(concrete))
    except ValueError:
        return {} if pattern == concrete else None
    # Autoderef applies to the receiver, never to arguments inside Wrapper<&T>.
    env = {}
    pending = [(pat, con)]
    while pending:
        p, c = pending.pop()
        if isinstance(p, ParamType):
            if env.setdefault(p.name, c) != c:
                return None
        elif same_constructor(p, c):
            pending.extend(zip(children(p), children(c)))
        else:
            return None
    return {name: _format_compact(value) for name, value in env.items()}


def _apply_substs(ty: str, subst: Mapping[str, str], assoc_map: Mapping[str, str]) -> str:
    if not ty:
        return ty
    # Expand the raw associated definition before replacing Self and
    # parameters. Applying the substitution twice can capture caller names.
    return subst_type(subst_assoc(ty, assoc_map), subst)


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
                n = getattr(fn_info, 'impl_param_count', len(fn_info.tparams))
                inherent_tparams[target] = tuple(fn_info.tparams[:n])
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
                key = (trait_name, target)
                assoc = dict(trait_assoc_map.get(key, {}) or {})
                # Preserve specializations, nested arguments and conditional
                # bounds even for marker traits with no declared methods.
                pattern, tps = getattr(checker, "impl_patterns", {}).get(key, (target, ()))
                trait_records.append(
                    ImplRecord(
                        target=pattern,
                        trait_name=trait_name,
                        tparams=tps,
                        methods=dict(methods),
                        assoc=assoc,
                        trait_args={tp.name: arg for tp, arg in zip(
                            getattr(checker, "trait_params", {}).get(trait_name, ()),
                            getattr(checker, "impl_trait_args", {}).get(key, ()))},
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
        def instantiate(ty):
            if getattr(fn_info, "trait_default_of", None):
                # Only default methods still use the trait declaration's
                # parameter names. Do this before resolving associated types,
                # whose definitions already live in the impl's namespace.
                ty = subst_type(ty, rec.trait_args)
            return _apply_substs(ty, subst, rec.assoc)
        ret_type = instantiate(getattr(fn_info, "ret", "()"))
        params = tuple(instantiate(p.ty) for p in (getattr(fn_info, "params", None) or ()))
        return ResolvedMethod(
            fn_info=fn_info,
            trait_name=rec.trait_name,
            impl_target=rec.target,
            subst=subst,
            assoc_map=assoc_map,
            ret_type=ret_type,
            param_types=params,
        )

    def _match_record(self, rec: ImplRecord, receiver_ty: str) -> Optional[dict[str, str]]:
        con = strip_all_refs(receiver_ty)
        tparam_names = frozenset(
            tp.name if hasattr(tp, "name") else str(tp) for tp in rec.tparams
        )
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
            tmap = self._match_record(rec, con)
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
            tmap = self._match_record(rec, con)
            if tmap is not None:
                seen_traits.add(rec.trait_name)
                hits.append(self._build_resolved(rec, fn_info, con, tmap))

        if not hits:
            return None
        if len(hits) == 1:
            return hits[0]
        return hits

    def match_impl(self, trait_name: str, target_ty: str):
        """Find the explicit impl and its type arguments before checking bounds."""
        trait, args = type_head(trait_name)
        for rec in self.trait_impls:
            if rec.trait_name != trait or is_ref(rec.target) != is_ref(target_ty):
                continue
            if args:
                if len(args) != len(rec.trait_args):
                    continue
                # Solve the receiver and all trait arguments in one namespace:
                # impl<X> Transform<X, X> for Wrap<X> must agree in all slots.
                pattern = "(" + ",".join([rec.target, *rec.trait_args.values()]) + ")"
                concrete = "(" + ",".join([target_ty, *args]) + ")"
                names = frozenset(getattr(tp, "name", tp) for tp in rec.tparams)
                env = _match_target(pattern, concrete, names)
            else:
                env = self._match_record(rec, target_ty)
            if env is not None:
                return rec, env
        return None

    def resolve_assoc(self, trait_name: str, target_ty: str, assoc_name: str) -> Optional[str]:
        """Resolve associated type <target_ty as trait_name>::assoc_name."""
        match = self.match_impl(trait_name, target_ty)
        if match is None:
            return None
        rec, env = match
        if assoc_name not in rec.assoc:
            return None
        env["Self"] = strip_all_refs(target_ty)
        return subst_type(rec.assoc[assoc_name], env)

    def _satisfies_single_bound(self, ty: str, bound: str) -> bool:
        con = strip_all_refs(ty)
        head, _ = type_head(con)

        if self.match_impl(bound, ty) is not None:
            return True

        if bound == "Default":
            return bound in (self.struct_derives.get(head, set()) | self.enum_derives.get(head, set()))
        return supports(ty, bound, self.struct_derives, self.enum_derives)

    def check_bounds(self, ty: str, bounds: Collection[str]) -> list[str]:
        """Return the list of trait bounds in `bounds` NOT satisfied by `ty`."""
        missing: list[str] = []
        for bound in bounds:
            if not self._satisfies_single_bound(ty, bound):
                missing.append(bound)
        return missing
