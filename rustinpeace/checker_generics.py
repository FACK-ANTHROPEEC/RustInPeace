"""Type argument inference for free functions, inherent methods and constructors.

Keep impl and item parameters separate: in `Pair::<u8>::map::<bool>`
the first substitution belongs to the receiver. Both participate in bounds
and argument checking, even though the generated Python uses one definition.
"""
from . import ast_nodes as A
from . import types as _ir
from .checker_types import (
    array_parts, base, compat, is_fn_bound, is_infer_var, is_tuple, mentions_typevar,
    slice_elem, subst_type, tuple_elems, type_head, unknown,
)
from .diagnostics import CompileError, Label


class GenericMixin:
    def _type_arguments(self, name, args, count, span):
        if not args:
            return []
        if len(args) != count:
            raise CompileError(
                f"`{name}` takes {count} generic argument{'s' if count != 1 else ''} "
                f"but {len(args)} {'were' if len(args) != 1 else 'was'} supplied",
                code="E0107", span=span,
                labels=[Label(span, f"expected {count} generic arguments", True)],
                help="remove the explicit arguments" if not count else
                     "use `_` for any type arguments that should be inferred")
        result = [self.norm_type(arg) for arg in args]
        for ty in result:
            self.declarations.validate(ty, span, set(self.cur_tbounds) | {"Self"})
        return result

    def _type_bindings(self, name, tparams, args, span, hint=None):
        """Concrete arguments constrain inference. A wildcard leaves its slot open."""
        actual = self._type_arguments(name, args, len(tparams), span)
        env = {tp.name: arg for tp, arg in zip(tparams, actual) if arg != "_"}
        if tparams and hint:
            hh, hargs = type_head(base(hint))
            if hh == name and hargs and len(hargs) == len(tparams):
                names = [tp.name for tp in tparams]
                for key, ty in zip(names, hargs):
                    if not unknown(ty):
                        self.unify(key, ty, env, names, span)
        return env

    def _constructor_args(self, head, args, count, span, hint):
        actual = self._type_arguments(head, args, count, span)
        hh, hargs = type_head(base(hint)) if hint else (None, None)
        if hh != head or not hargs or len(hargs) != count:
            hargs = [None] * count
        return [item if item != "_" else inferred
                for item, inferred in zip(actual or ["_"] * count, hargs)]

    def _variant_args(self, node):
        if getattr(node, "owner_args", None):
            if node.turbofish:
                self._type_arguments(node.parts[-1], node.turbofish, 0, node.span)
            return node.owner_args
        return node.turbofish

    def _check_generic_call(self, fn, args, e, selfmap=None, hint=None):
        e.borrow_signature = getattr(fn.body, "borrow_signature", None)
        selfmap = selfmap or {}
        target = e.callee if isinstance(e, A.Call) else e
        n = fn.impl_param_count
        tnames = [tp.name for tp in fn.tparams]
        tmap = self._type_bindings(fn.target, fn.tparams[:n],
                                   getattr(target, "owner_args", None), e.span)
        tmap.update({k: selfmap[k] for k in tnames[:n] if k in selfmap})
        tmap.update(self._type_bindings(fn.name, fn.tparams[n:], target.turbofish, e.span))
        if len(args) != len(fn.params):
            self._arity(len(fn.params), args, e, f"function `{fn.name}`")
        ret_raw = subst_type(fn.ret, selfmap)
        # A contextual return type can pin both T in -> T and U in -> Vec<U>.
        if hint and not unknown(hint) and mentions_typevar(ret_raw, tnames):
            hh, hargs = type_head(base(hint))
            rh, rargs = type_head(base(ret_raw))
            if ret_raw in tnames or (hh == rh and hargs and rargs) or (
                    is_tuple(ret_raw) and is_tuple(hint)):
                self.unify(ret_raw, hint, tmap, tnames, e.span)
        for p, a in zip(fn.params, self._operands(args)):
            pat = subst_type(p.ty, selfmap)
            concrete = subst_type(pat, tmap)
            remaining = [key for key in tnames if key not in tmap]
            hint_p = None if mentions_typevar(concrete, remaining) else concrete
            if hint_p is None and pat in tnames:
                for tp in fn.tparams:
                    if tp.name != pat:
                        continue
                    bound = next((b for b in tp.bounds if is_fn_bound(b)), None)
                    if bound:
                        hint_p = "fn" + self._subst_bound(bound, tmap)[bound.index("("):]
                    break
            borrowed = _ir.is_ref(concrete)
            t = self.check_expr(a, hint=hint_p, access="borrow" if borrowed else "read")
            if borrowed or hint_p:
                self._check_ref_shape(concrete, t, a)
            self.unify(pat, t, tmap, tnames, a.span)
            if borrowed:
                self._reborrow_argument(a, concrete)
            else:
                self.move_if_needed(a)
        self.check_tp_bounds(fn.tparams, tmap, e.span)
        missing = [n for n in tnames if n not in tmap]
        if missing:
            names = ", ".join(f"`{m}`" for m in missing)
            raise CompileError(
                "type annotations needed", code="E0282", span=e.span,
                labels=[Label(e.span, f"cannot infer type parameter {names}", True)],
                help="supply explicit type arguments or annotate the binding")
        e.type_bindings = tmap
        return subst_type(ret_raw, tmap)

    def unify(self, pat, act, tmap, tnames, span):
        """Match a (possibly type-variable-containing) pattern type against an
        actual type, binding type variables in `tmap`."""
        if pat in tnames:
            if pat in tmap:
                if not (compat(tmap[pat], act) or compat(act, tmap[pat])):
                    self.type_mismatch(tmap[pat], base(act), span)
                return
            if act not in ("?", "_", "!"):
                tmap[pat] = act
            return
        if _ir.is_ref(pat):
            self.unify(base(pat), base(act), tmap, tnames, span)
            return
        ps = slice_elem(pat)
        if ps is not None:
            aa = base(act)
            as_ = slice_elem(aa)
            if as_ is not None:
                self.unify(ps, as_, tmap, tnames, span)
                return
            ap = array_parts(aa)
            if ap is not None:
                self.unify(ps, ap[0], tmap, tnames, span)
                return
            vec_elem = _ir.unwrap_generic(aa, "Vec")
            if vec_elem is not None:
                self.unify(ps, vec_elem, tmap, tnames, span)
                return
            self.type_mismatch(base(pat), aa, span)
            return
        if is_tuple(pat) or is_tuple(act):
            pe, ae = tuple_elems(pat) if is_tuple(pat) else None, tuple_elems(act) if is_tuple(act) else None
            if pe is None or ae is None or len(pe) != len(ae):
                if act == "?":
                    return
                self.type_mismatch(base(pat), base(act), span)
            for p, a in zip(pe, ae):
                self.unify(p, a, tmap, tnames, span)
            return
        ph, pargs = type_head(pat)
        ah, aargs = type_head(act)
        if pargs is not None:
            if ah != ph or aargs is None or len(pargs) != len(aargs):
                if compat(pat, act):
                    return
                self.type_mismatch(pat, base(act), span)
            for p, a in zip(pargs, aargs):
                self.unify(p, a, tmap, tnames, span)
            return
        if not compat(pat, act):
            self.type_mismatch(base(pat), base(act), span)
