"""Type argument inference for free functions, inherent methods and constructors.

Keep impl and item parameters separate: in `Pair::<u8>::map::<bool>`
the first substitution belongs to the receiver. Both participate in bounds
and argument checking, even though the generated Python uses one definition.
"""
from . import ast_nodes as A
from . import types as _ir
from .call_constraints import ArgumentHints, applied_type, function_type, instantiate_projections
from .checker_types import (
    _format_compact, _parsed, base, compat, fn_bound_type, is_fn_bound, is_fn_type,
    is_infer_var, mentions_typevar, subst_assoc, subst_type, type_head, unknown,
)
from .diagnostics import CompileError, Label


def _same_argument(expected, actual):
    """One type parameter denotes the same type even inside containers.

    The checker spells a string literal as str and its annotated type as
    &str. Keep that representation detail local to string references.
    """
    if expected == actual:
        return True
    text = _ir.PrimType("str")
    if expected in (text, _ir.RefType(text)) and actual in (text, _ir.RefType(text)):
        return True
    return (_ir.same_constructor(expected, actual)
            and all(_same_argument(x, y) for x, y in zip(_ir.children(expected), _ir.children(actual))))


def _coerces_argument(expected, actual):
    if _same_argument(expected, actual):
        return True
    if not isinstance(expected, _ir.RefType) or not isinstance(actual, _ir.RefType):
        return False
    if expected.mut and not actual.mut:
        return False
    if _same_argument(expected.inner, actual.inner):
        return True
    if isinstance(expected.inner, _ir.SliceType):
        if isinstance(actual.inner, _ir.ArrayType):
            return _same_argument(expected.inner.elem, actual.inner.elem)
        if isinstance(actual.inner, _ir.NamedType) and actual.inner.name == "Vec" and len(actual.inner.args) == 1:
            return _same_argument(expected.inner.elem, actual.inner.args[0])
    return expected.inner == _ir.PrimType("str") and actual.inner == _ir.NamedType("String")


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
        tparams = [p for p in tparams if not p.anonymous]
        actual = self._type_arguments(name, args, len(tparams), span)
        env = {tp.name: self._replace_wildcards(arg)
               for tp, arg in zip(tparams, actual) if arg != "_"}
        if tparams and hint:
            hh, hargs = type_head(base(hint))
            if hh == name and hargs and len(hargs) == len(tparams):
                names = [tp.name for tp in tparams]
                for key, ty in zip(names, hargs):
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
        e.borrow_signature = self._call_regions(fn)
        e.outlives = getattr(fn.body, "outlives", ())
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
        # One slot per parameter, shared by all occurrences in this call.
        for key in tnames:
            if key not in tmap:
                tmap[key] = self.fresh_infer()
        params, signature, goals = instantiate_projections(
            self, fn.tparams, tmap, e.span, [fn.ret, *(p.ty for p in fn.params)])
        # Impl parameters already have entries in tmap. Keep them symbolic
        # until the same step as ordinary function parameters.
        extra = {k: v for k, v in selfmap.items() if k not in tmap}
        ret_raw, *patterns = [subst_type(ty, extra) for ty in signature]
        if hint and mentions_typevar(ret_raw, tnames):
            self.unify(ret_raw, hint, tmap, tnames, e.span, contextual=True)
        call_bounds = {tp.name: b for tp in params for b in tp.bounds if is_fn_bound(b)}
        callbacks = {name: fn_bound_type(b) for name, b in call_bounds.items()}
        formal = [subst_type(callbacks.get(p, p), tmap) for p in patterns]
        hints = ArgumentHints(self, formal, args)
        hints.project(goals)
        literals = []
        for pat, a in zip(patterns, self._operands(args)):
            self._solve_projections()
            concrete = self.resolve_ty(subst_type(pat, tmap))
            signature = callbacks.get(pat)
            hint_p = hints.resolve(subst_type(signature, tmap) if signature else concrete)
            if is_infer_var(hint_p):
                hint_p = None
            # Into<Option<U>> has two disjoint builtin input forms when U
            # is non-optional. Give literals their width before defaulting.
            if hint_p is None and pat in tnames:
                tp = params[tnames.index(pat)]
                options = [type_head(self._subst_bound(b, tmap))[1][0] for b in tp.bounds
                           if b.startswith("Into<Option<") and "Into" not in self.traits]
                if len(options) == 1 and not unknown(options[0]):
                    if self._is_unsuffixed_int_lit(a):
                        hint_p = _ir.unwrap_generic(options[0], "Option")
                    elif (isinstance(a, A.Ident) and a.name == "None"
                          or isinstance(a, A.Call) and getattr(a.callee, "name", None) == "Some"):
                        hint_p = options[0]
            borrowed = _ir.is_ref(concrete)
            t = self.check_expr(a, hint=hint_p, access="borrow" if borrowed else "read")
            if borrowed or hint_p:
                self._check_ref_shape(concrete, t, a)
            if signature:
                required = call_bounds[pat].split("(", 1)[0]
                inputs, output = self._callback_signature(a, t, required)
                # An argument fixes T and a closure body can fix U. A forwarded
                # callback keeps its own generic type in the actual binding.
                self.unify(signature, function_type(inputs, output), tmap, tnames, a.span)
            if is_infer_var(concrete) and (self._is_unsuffixed_int_lit(a)
                                           or isinstance(a, A.FloatLit) and not a.suffix):
                # A later argument can select a different width for this slot.
                literals.append((concrete, a, t))
            else:
                self.unify(pat, t, tmap, tnames, a.span)
            if borrowed:
                self._reborrow_argument(a, concrete)
            else:
                self.move_if_needed(a)
        self._solve_projections()
        for slot, arg, default in literals:
            if is_infer_var(self.resolve_ty(slot)):
                self.unify_ty(slot, default)
            self._set_inferred_literal(arg, self.resolve_ty(slot), default)
        self._check_bindings(e, params, tmap)
        self._instantiate_outlives(fn, e)
        return self.resolve_ty(subst_type(ret_raw, e.type_bindings))

    def _solve_projections(self, *, final=False):
        """Resolve ready outputs until the remaining goals depend on new evidence.

        Each successful step removes a goal. The value may contain inference
        slots, e.g. the input Cell<Option<?3>> establishes an Option result
        even before its element is known.
        """
        queue = self.infer.projections
        while queue:
            pending = []
            for goal in queue:
                owner = self.resolve_ty(goal.owner)
                trait = self.resolve_ty(goal.trait)
                if is_infer_var(owner) or owner in ("?", "_") or unknown(trait):
                    pending.append(goal)
                    continue
                value = self._associated_value(owner, trait, goal.name, goal.span)
                if value is None:
                    if unknown(owner):
                        pending.append(goal)
                        continue
                    raise CompileError(f"the trait bound `{owner}: {trait}` is not satisfied",
                                       code="E0277", span=goal.span)
                if not self._same_item(value, goal.output):
                    self.type_mismatch(value, self.resolve_ty(goal.output), goal.span)
            if len(pending) == len(queue):
                if final:
                    raise CompileError("type annotations needed", code="E0282", span=pending[0].span,
                                       note="an associated type cannot determine its owner")
                break
            queue[:] = pending

    def _propagate_bounds(self, expr, params, env):
        """Learn from the inputs of a bound even if its output is still unknown."""
        # Item equalities constrain both an inferred collection element
        # and otherwise unconstrained parameters appearing only in a bound.
        for param in params:
            for bound in param.bounds:
                if is_fn_bound(bound):
                    owner = self.resolve_ty(env.get(param.name, "?"))
                    forwarded = self._fn_bound_of(owner)
                    if forwarded:
                        owner = function_type(*forwarded[:2])
                    if is_fn_type(owner):
                        expected = fn_bound_type(self._subst_bound(bound, env))
                        if not self.infer.unify(expected, owner, coerce_never=False):
                            self.type_mismatch(expected, owner, expr.span)
                    continue
                if bound.startswith("Into<Option<") and "Into" not in self.traits:
                    owner = self.resolve_ty(env.get(param.name, "?"))
                    if owner.startswith("Option<") and unknown(owner):
                        self.unify_ty(owner, type_head(self._subst_bound(bound, env))[1][0])
                    continue
                if bound.startswith("AsRef<[") and "AsRef" not in self.traits:
                    owner = self.resolve_ty(env.get(param.name, "?"))
                    if not unknown(owner) and not self._slice_as_ref(owner, self._subst_bound(bound, env)):
                        raise CompileError(f"the trait bound `{owner}: {bound}` is not satisfied",
                                           code="E0277", span=expr.span)
                    continue
                if not bound.startswith(("Iterator<", "IntoIterator<")):
                    continue
                owner = self.resolve_ty(env.get(param.name, "?"))
                if is_infer_var(owner) or owner == "?":
                    continue
                trait, args = type_head(self._subst_bound(bound, env))
                actual = self._required_item(owner, trait, expr.span)
                if not self._same_item(actual, args[0]):
                    self.type_mismatch(args[0], actual, expr.span)
        for tp in params:
            self._check_equalities(tp, env, expr.span)
            self._check_predicates(tp, params, env, expr.span)

    def _solve_bounds(self, calls):
        """A delayed output can become another call's input in either order.
        Stop when a full pass adds no inference bindings.
        """
        self._solve_projections()
        while calls:
            before = self.infer.binding_count
            for expr, params, env in calls:
                self._propagate_bounds(expr, params, env)
            self._solve_projections()
            if self.infer.binding_count == before:
                break

    def _solve_pending_calls(self):
        self._solve_bounds([(expr, params, expr.type_bindings)
                            for expr, params in self.infer.pending_calls])

    def _check_bindings(self, expr, params, env):
        self._solve_bounds([(expr, params, env)])
        expr.type_bindings = {key: self.resolve_ty(value) for key, value in env.items()}
        self.check_tp_bounds(params, expr.type_bindings, expr.span)
        if any(unknown(value) for value in expr.type_bindings.values()):
            self.infer.pending_calls.append((expr, params))

    def _callable_item(self, expr, name, params, explicit, inputs, output, hint):
        # Each occurrence of a function or variant gets its own instantiation.
        # Storing that value in a variable preserves the same slots for every
        # subsequent call, including its delayed trait obligations.
        signature = function_type(inputs, output)
        env = self._type_bindings(name, params, explicit, expr.span)
        if not params:
            return signature
        names = [tp.name for tp in params]
        for key in names:
            if key not in env:
                env[key] = self.fresh_infer()
        params, (signature,), _ = instantiate_projections(self, params, env, expr.span, [signature])
        if hint and is_fn_type(hint):
            self.unify(signature, hint, env, names, expr.span, contextual=True)
        self._check_bindings(expr, params, env)
        return self.resolve_ty(subst_type(signature, expr.type_bindings))

    def _function_item_type(self, expr, fn, hint):
        return self._callable_item(expr, expr.name, fn.tparams, expr.turbofish,
                                   [p.ty for p in fn.params], fn.ret, hint)

    def _constructor_item(self, expr, name, params, explicit, inputs, hint):
        output = applied_type(name, params, {p.name: p.name for p in params})
        return self._callable_item(expr, name, params, explicit, inputs, output, hint)

    def _constructor_constraints(self, name, params, explicit, span, hint, fields, args):
        env = self._type_bindings(name, params, explicit, span, hint)
        for tp in params:
            if tp.name not in env:
                env[tp.name] = self.fresh_infer()
        hints = ArgumentHints(self, [subst_type(t, env) for t in fields], args)
        return env, hints

    def _check_constructor(self, e, name, params, explicit, fields, hint):
        env, hints = self._constructor_constraints(name, params, explicit, e.span,
                                                   hint, fields, e.args)
        names = [p.name for p in params]
        for field, arg in zip(fields, self._operands(e.args)):
            self._check_constructor_field(field, arg, env, names, hints)
        self._check_bindings(e, params, env)
        self._constructor_regions(e, name, params, fields)
        return applied_type(name, params, e.type_bindings)

    def _check_constructor_field(self, field, arg, env, names, hints):
        expected = self.resolve_ty(subst_type(field, env))
        hint = hints.resolve(expected)
        ty = self.check_expr(arg, hint=None if is_infer_var(hint) else hint)
        self._check_ref_shape(expected, ty, arg)
        self.unify(field, ty, env, names, arg.span)
        if not self._reborrow_argument(arg, expected):
            self.move_if_needed(arg)
        return ty

    def _finish_generic_calls(self):
        """A later use may constrain a result. Never skip the delayed bounds."""
        for call, params in self.infer.pending_calls:
            env = {key: self.resolve_ty(ty) for key, ty in call.type_bindings.items()}
            missing = [key for key, ty in env.items() if unknown(ty)]
            if missing:
                names = ", ".join(f"`{m}`" for m in missing)
                raise CompileError(
                    "type annotations needed", code="E0282", span=call.span,
                    labels=[Label(call.span, f"cannot infer type parameter {names}", True)],
                    help="supply explicit type arguments or annotate the binding")
            call.type_bindings = env
            self.check_tp_bounds(params, env, call.span)

    def _check_predicates(self, tp, params, env, span):
        for subject, bounds in tp.predicates.items():
            if unknown(self.resolve_ty(env[tp.name])):
                continue
            projected = self._project_type(subject, params, env)
            actual = self.resolve_ty(subst_type(projected, env))
            for bound in bounds:
                needed = self.resolve_ty(self._subst_bound(bound, env))
                if unknown(needed) and not needed.startswith(("IntoIterator<", "Iterator<")):
                    continue
                if not self.satisfies_bound(actual, needed):
                    raise CompileError(f"the trait bound `{actual}: {needed}` is not satisfied",
                                       code="E0277", span=span, note=f"required by `{subject}: {bound}`")

    def _associated_value(self, owner, trait, key, span=None):
        if type_head(trait)[0] in ("Iterator", "IntoIterator"):
            trait = type_head(trait)[0]
        if owner in self.cur_tbounds:
            if trait in ("Iterator", "IntoIterator") and key == "Item":
                return self._bound_item(owner, iterator=trait == "Iterator")
            known = getattr(self, "cur_equalities", {}).get((owner, trait, key))
            if known is not None:
                return known
            if trait in self.cur_tbounds[owner]:
                return self._abstract_projection(owner, trait, key)
            return None
        if trait in ("Iterator", "IntoIterator") and key == "Item":
            return self._required_item(owner, trait, span)
        return self._trait_resolver().resolve_assoc(trait, owner, key)

    def _body_projections(self, params):
        """Install abstract bounds and canonical associated types for a generic body."""
        self.cur_tbounds = {tp.name: list(self._expanded_bounds(tp.bounds, tp.name))
                            for tp in params}
        self.cur_equalities = {(tp.name, trait, key): rhs for tp in params
                               for trait, key, rhs in tp.equalities}
        projections = {}
        for tp in params:
            for bound in tp.bounds:
                name, args = type_head(bound)
                if name in ("Iterator", "IntoIterator") and args:
                    self.cur_equalities[tp.name, name, "Item"] = args[0]
        # Canonicalize qualified and short paths in the body, including
        # callback bounds. Distinct traits can declare the same item name.
        for tp in params:
            owner = tp.name
            for bound in tuple(self.cur_tbounds[owner]):
                trait, args = type_head(bound)
                for key in self.trait_assoc.get(trait, ()):
                    short = f"{owner}::{key}"
                    abstract = self._abstract_projection(owner, bound, key)
                    rhs = self.cur_equalities.get(
                        (owner, bound, key), self.cur_equalities.get((owner, trait, key), abstract))
                    projections[f"<{owner} as {trait}>::{key}"] = rhs
                    if short == abstract:
                        projections[short] = rhs
                    implied = self.trait_assoc_bounds.get(trait, {}).get(key, ())
                    if implied and (rhs == abstract or rhs in self.cur_tbounds):
                        mapping = self._trait_bindings(trait, args or (), tp.span)
                        mapping["Self"] = owner
                        self.cur_tbounds.setdefault(rhs, []).extend(
                            self._subst_bound(b, mapping) for b in implied)

        # Normalize transitive equations once, in dependency order. Never
        # expand a recursive equation by repeated string substitution.
        pending = {name: rhs for name, rhs in projections.items() if name != rhs}
        known = {}
        while pending:
            ready = [name for name, rhs in pending.items()
                     if not any(str(node) in pending for node, _ in self._projections(rhs, params))]
            if not ready:
                raise CompileError("cycle detected in associated type constraints",
                                   code="E0391", span=params[0].span)
            for name in ready:
                rhs = subst_assoc(pending.pop(name), known)
                if len(rhs) > 65536:
                    raise CompileError("associated type expansion exceeds the compiler limit",
                                       span=params[0].span)
                known[name] = rhs
        projections = known
        self.cur_equalities = {k: subst_assoc(rhs, projections)
                               for k, rhs in self.cur_equalities.items()}

        def normalize(bound):
            if is_fn_bound(bound):
                return bound[:bound.index("(")] + subst_assoc(fn_bound_type(bound), projections)[2:]
            return subst_assoc(bound, projections)

        for owner, bounds in self.cur_tbounds.items():
            self.cur_tbounds[owner] = [normalize(b) for b in bounds]
        for tp in params:
            for subject, bounds in tp.predicates.items():
                key = subst_assoc(subject, projections)
                self.cur_tbounds.setdefault(key, []).extend(normalize(b) for b in bounds)
        return projections

    def _abstract_projection(self, owner, trait, key):
        sources = {b for b in self.cur_tbounds[owner]
                   if key in self.trait_assoc.get(type_head(b)[0], ())}
        if len(sources) > 1:
            return f"<{owner} as {trait}>::{key}"
        return f"{owner}::{key}"

    def _check_equalities(self, tp, env, span):
        for bound, key, rhs in tp.equalities:
            owner = self.resolve_ty(env[tp.name])
            trait = self.resolve_ty(self._subst_bound(bound, env))
            if unknown(owner) or unknown(trait):
                continue
            actual = self._associated_value(owner, trait, key)
            expected = self.resolve_ty(subst_type(rhs, env))
            if actual is None or not self.unify_ty(expected, actual):
                raise CompileError(f"type mismatch resolving `<{owner} as {trait}>::{key}`",
                                   code="E0271", span=span,
                                   note=f"expected `{expected}`, found `{actual or 'unconstrained'}`")

    def _projections(self, text, params):
        """Find each generic projection and the bounds declaring its name."""
        if "::" not in text or not params:
            return
        bounds = {tp.name: tp.bounds for tp in params}
        try:
            parsed = _ir.parse_type(text, type_params=bounds)
        except ValueError:
            return
        for node in _ir.walk(parsed):
            if not isinstance(node, _ir.AssocType) or not isinstance(node.base, _ir.ParamType):
                continue
            matches = set()
            for bound in self._expanded_bounds(bounds[node.base.name], node.base.name):
                if node.trait is not None and node.trait != type_head(bound)[0]:
                    continue
                if node.name in self.trait_assoc.get(type_head(bound)[0], ()):
                    matches.add(bound)
            yield node, sorted(matches)

    def _check_projections(self, fn, params):
        positions = [(p.ty, p.span) for p in fn.params]
        for tp in params:
            bounds = [*tp.bounds, *(b for bs in tp.predicates.values() for b in bs)]
            positions.extend((fn_bound_type(b) if is_fn_bound(b) else b, tp.span) for b in bounds)
            positions.extend((rhs, tp.span) for _, _, rhs in tp.equalities)
        for text, span in [*positions, (fn.ret, fn.span)]:
            for node, matches in self._projections(text, params):
                if not matches:
                    raise CompileError(
                        f"associated type `{node.name}` not found for `{node.base}`",
                        code="E0220", span=span,
                        help=f"add a bound declaring the associated type `{node.name}`")
                if len(matches) > 1:
                    raise CompileError(
                        f"ambiguous associated type `{node.name}` in bounds of `{node.base}`",
                        code="E0221", span=span,
                        note="defined by " + ", ".join(matches))

    def _project_type(self, text, params, env):
        """Resolve P::Item through the declared bound once P is known."""
        replacements = {}
        for node, matches in self._projections(text, params):
            owner = self.resolve_ty(env[node.base.name])
            if unknown(owner) or len(matches) != 1:
                continue
            bound = self._subst_bound(matches[0], env)
            resolved = self._associated_value(owner, bound, node.name)
            if resolved:
                replacements[str(node)] = resolved
        return subst_assoc(text, replacements)

    def unify(self, pat, act, tmap, tnames, span, *, contextual=False):
        """Constrain one signature tree against an actual type, in source order."""
        try:
            pattern = _ir.parse_type(pat, type_params=tnames)
            actual = _ir.parse_type(self.resolve_ty(act))
        except ValueError:
            if not contextual and not compat(subst_type(pat, tmap), act):
                self.type_mismatch(pat, act, span)
            return
        pending = [(pattern, actual)]
        while pending:
            p, a = pending.pop()
            if isinstance(a, (_ir.UnknownType, _ir.WildcardType, _ir.NeverType)):
                continue
            if isinstance(p, _ir.InferVar):
                if not self.unify_ty(_format_compact(p), _format_compact(a)):
                    self.type_mismatch(self.resolve_ty(_format_compact(p)), _format_compact(a), span)
                continue
            if isinstance(p, _ir.ParamType):
                ty = _format_compact(a)
                if p.name in tmap:
                    prev = self.resolve_ty(tmap[p.name])
                    joined = self.infer.join(prev, ty)
                    if joined is None:
                        if not _coerces_argument(_parsed(prev), a):
                            self.type_mismatch(prev, ty, span)
                        continue
                    ty = joined
                tmap[p.name] = ty
                continue
            if contextual and not _ir.same_constructor(p, a):
                # In particular a projection cannot identify its owner.
                # The enclosing expression checks the final result type.
                continue
            if isinstance(p, _ir.FnType):
                # Function signatures match structurally. Coercing individual
                # parameters (notably &mut T to &T) would change the callee.
                names = {part.name for part in _ir.walk(p) if isinstance(part, _ir.ParamType)}
                for name in sorted(names):
                    if name not in tmap:
                        tmap[name] = self.fresh_infer()
                want, have = subst_type(_format_compact(p), tmap), _format_compact(a)
                if not self.infer.unify(want, have, coerce_never=False):
                    self.type_mismatch(self.resolve_ty(want), have, span)
                for name in names:
                    tmap[name] = self.resolve_ty(tmap[name])
                continue
            if isinstance(p, _ir.RefType):
                if _coerces_argument(p, a):
                    continue
                if isinstance(a, _ir.RefType):
                    if p.mut and not a.mut:
                        self.type_mismatch(_format_compact(p), _format_compact(a), span)
                    pending.append((p.inner, a.inner))
                    continue
                if not p.mut and (a == _ir.PrimType("str") or isinstance(a, _ir.SliceType)):
                    pending.append((p.inner, a))
                    continue
            if isinstance(p, _ir.SliceType):
                if isinstance(a, (_ir.ArrayType, _ir.SliceType)):
                    pending.append((p.elem, a.elem))
                    continue
                if isinstance(a, _ir.NamedType) and a.name == "Vec" and len(a.args) == 1:
                    pending.append((p.elem, a.args[0]))
                    continue
            if _ir.same_constructor(p, a):
                pending.extend(reversed(list(zip(_ir.children(p), _ir.children(a)))))
                continue
            want, have = subst_type(_format_compact(p), tmap), _format_compact(a)
            if isinstance(a, _ir.InferVar) and self.unify_ty(want, have):
                continue
            if not _coerces_argument(p, a):
                self.type_mismatch(want, have, span)
