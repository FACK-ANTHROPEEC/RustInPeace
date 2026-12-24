"""Item collection for the checker: structs, enums, traits, impls, uses.

Runs before function bodies are checked and builds every symbol table the
other mixins read (`fns`, `methods`, `structs`, `enums`, `traits`, ...).
"""
from . import ast_nodes as A
from .diagnostics import CompileError, Label
from .checker_types import (
    BUILTIN_BOUNDS, COPY_PRIMS, FnInfo, array_parts, base, compat, is_fn_type, is_tuple,
    mentions_typevar, split_args, subst_type, tuple_elems, type_head, unknown,
)


class CollectMixin:
    MINI_STD = {
        ("std", "cmp", "max"), ("std", "cmp", "min"),
        ("std", "vec", "Vec"),
    }

    def _collect_traits_guarded(self):
        # traits are a pre-pass (bounds and impls may refer to them); guard each
        try:
            self._collect_traits()
        except CompileError as e:
            self.errors.append(e)

    def _validate_tparams(self, tparams):
        seen = set()
        for tp in tparams:
            if tp.name in seen:
                self.dup_error(tp.name, tp.span)
            seen.add(tp.name)
            for b in tp.bounds:
                if b not in BUILTIN_BOUNDS and b not in self.traits:
                    known = ", ".join(f"`{x}`" for x in self.traits)
                    extra = f" or a trait declared here ({known})" if known else ""
                    raise CompileError(
                        f"cannot find trait `{b}` in this scope", code="E0405", span=tp.span,
                        labels=[Label(tp.span, "not found in this scope", True)],
                        note="this compiler knows the built-in bounds `Copy`, `Clone`, `PartialOrd`, `Ord` and `Eq`"
                             + extra)

    def _self_kind(self, ty):
        if ty == "&Self":
            return "ref"
        if ty == "&mut Self":
            return "mut"
        if ty == "Self":
            return "value"
        return None

    def _collect_traits(self):
        """First pass: trait declarations (so later bounds/impls can refer to them)."""
        # `Iterator` is built in: `trait Iterator { fn next(&mut self) -> Option<Self::Item>; }`
        # is modelled as `Option<?>`, and the concrete item type comes from the impl.
        self.traits.setdefault("Iterator", {
            "next": FnInfo("next", [], "Option<?>", self_kind="mut", body=None, tparams=[])
        })
        for item in self.program.items:
            if not isinstance(item, A.TraitDecl):
                continue
            if item.name in self.traits or item.name in BUILTIN_BOUNDS:
                self.dup_error(item.name, item.span)
            sig = {}
            for m in item.methods:
                if m.name in sig:
                    self.dup_error(m.name, m.span)
                has_self = bool(m.params) and m.params[0].name == "self"
                if not has_self:
                    raise CompileError(
                        "trait methods without `self` are not supported in this compiler",
                        span=m.span,
                        labels=[Label(m.span, "trait methods here must take `self`, `&self` or `&mut self`", True)])
                kind = self._self_kind(m.params[0].ty)
                sig[m.name] = FnInfo(m.name, list(m.params[1:]), m.ret,
                                     self_kind=kind, body=None, tparams=[])
            self.traits[item.name] = sig

    def _collect_use(self, item):
        path = tuple(item.path)
        if path not in self.MINI_STD:
            raise CompileError(
                f"unresolved import `{'::'.join(path)}`", code="E0432", span=item.span,
                labels=[Label(item.span, "no such item in this compiler's mini-std", True)],
                note="the mini-std only knows `std::cmp::max`, `std::cmp::min` and `std::vec::Vec`")
        if path == ("std", "vec", "Vec"):
            local = item.alias or "Vec"
        else:
            local = item.alias or path[-1]
        self.uses[local] = path
        self.use_decls.append((local, path, item.span, list(getattr(item, "allows", []) or [])))

    def collect(self):
        for item in self.program.items:
            if isinstance(item, A.TraitDecl):
                continue
            try:
                self._collect_one(item)
            except CompileError as e:
                self.errors.append(e)
        for item in self.program.items:
            if isinstance(item, (A.StructDecl, A.EnumDecl)):
                try:
                    self._validate_derives(item)
                except CompileError as e:
                    self.errors.append(e)

    def _collect_one(self, item):
        if isinstance(item, A.UseDecl):
            self._collect_use(item)
            return
        if isinstance(item, A.FnDecl):
            if item.name in self.fns or item.name in ("Some", "Ok", "Err"):
                self.dup_error(item.name, item.span)
            self._validate_tparams(item.tparams)
            self.fns[item.name] = FnInfo(
                item.name, [p for p in item.params], item.ret, body=item.body,
                tparams=list(item.tparams), span=item.span,
                allows=list(getattr(item, "allows", []) or []))
        elif isinstance(item, A.StructDecl):
            self._validate_tparams(item.tparams)
            self.structs[item.name] = list(item.fields)
            self.struct_tparams[item.name] = list(item.tparams)
            self.struct_derives[item.name] = set(getattr(item, "derives", []) or [])
        elif isinstance(item, A.EnumDecl):
            if item.name in self.enums:
                self.dup_error(item.name, item.span)
            self._validate_tparams(item.tparams)
            self.enums[item.name] = {v: f for v, f in item.variants}
            self.enum_tparams[item.name] = list(item.tparams)
            self.enum_derives[item.name] = set(getattr(item, "derives", []) or [])
        elif isinstance(item, A.ImplBlock):
            if item.trait_name is not None:
                self._collect_trait_impl(item)
                return
            if item.target not in self.structs and item.target not in self.enums:
                raise CompileError(
                    f"cannot find type `{item.target}` in this scope",
                    code="E0412", span=item.span)
            self._validate_tparams(item.tparams)
            decl_tps = (self.struct_tparams.get(item.target)
                        or self.enum_tparams.get(item.target) or [])
            if decl_tps:
                names = [tp.name for tp in decl_tps]
                own = [tp.name for tp in item.tparams]
                targs = [base(a) for a in item.args]
                if own != names or targs != names:
                    raise CompileError(
                        f"impl of generic type `{item.target}` must be written "
                        f"`impl<{', '.join(names)}> {item.target}<{', '.join(names)}>`",
                        span=item.span,
                        labels=[Label(item.span, "unsupported generic impl form in this compiler", True)])
                decl_bounds = {tp.name: list(tp.bounds) for tp in decl_tps}
                impl_tps = [A.TypeParam(tp.name, tp.bounds or decl_bounds.get(tp.name, []),
                                        tp.span) for tp in item.tparams]
                self_type = f"{item.target}<{','.join(names)}>"
            else:
                if item.tparams or item.args:
                    raise CompileError(
                        f"type `{item.target}` takes no type parameters",
                        span=item.span,
                        labels=[Label(item.span, "this type is not generic", True)])
                impl_tps = []
                self_type = item.target
            for m in item.methods:
                if m.tparams:
                    raise CompileError(
                        "generic methods are not supported in this compiler; put the type parameters on the `impl`",
                        span=m.tparams[0].span)
                has_self = bool(m.params) and m.params[0].name == "self"
                if has_self:
                    st = m.params[0].ty
                    kind = "ref" if st == "&Self" else ("mut" if st == "&mut Self" else "value")
                    info = FnInfo(m.name, list(m.params[1:]), m.ret,
                                  self_kind=kind, target=item.target, body=m.body,
                                  tparams=impl_tps, self_type=self_type, span=m.span,
                                  allows=list(getattr(m, "allows", []) or []))
                else:
                    info = FnInfo(m.name, list(m.params), m.ret,
                                  target=item.target, body=m.body,
                                  tparams=impl_tps, self_type=self_type, span=m.span,
                                  allows=list(getattr(m, "allows", []) or []))
                key = (item.target, m.name)
                table = self.methods if has_self else self.assoc
                if key in table or key in (self.methods if not has_self else self.assoc):
                    self.dup_error(m.name, m.span)
                table[key] = info

    def _collect_trait_impl(self, item):
        trait = item.trait_name
        if trait not in self.traits:
            raise CompileError(
                f"cannot find trait `{trait}` in this scope", code="E0405", span=item.span,
                labels=[Label(item.span, "not found in this scope", True)],
                note="declare it first with `trait " + trait + " { ... }`")
        if item.tparams:
            raise CompileError(
                "generic trait impls are not supported in this compiler",
                span=item.tparams[0].span,
                labels=[Label(item.span, "generic `impl<T> Trait for Type` is out of scope here", True)])
        target = item.target
        if target not in self.structs and target not in self.enums:
            raise CompileError(
                f"cannot find type `{target}` in this scope", code="E0412", span=item.span)
        if (self.struct_tparams.get(target) or self.enum_tparams.get(target) or []):
            raise CompileError(
                f"trait impls for generic types are not supported in this compiler (`{target}` takes type parameters)",
                span=item.span,
                labels=[Label(item.span, "only plain structs/enums can implement traits here", True)])
        by_type = self.trait_impls.setdefault(trait, {})
        if target in by_type:
            raise CompileError(
                f"conflicting implementations of trait `{trait}` for type `{target}`",
                code="E0119", span=item.span,
                labels=[Label(item.span, "conflicting implementation in this scope", True)])
        sig = self.traits[trait]
        subst = {"Self": target}
        methods = {}
        for m in item.methods:
            if m.name not in sig:
                raise CompileError(
                    f"method `{m.name}` is not a member of trait `{trait}`",
                    code="E0407", span=m.span,
                    labels=[Label(m.span, f"not a member of trait `{trait}`", True)])
            if m.name in methods:
                self.dup_error(m.name, m.span)
            if m.tparams:
                raise CompileError(
                    "generic methods are not supported in this compiler", span=m.tparams[0].span)
            tm = sig[m.name]
            has_self = bool(m.params) and m.params[0].name == "self"
            kind = self._self_kind(m.params[0].ty) if has_self else None
            if kind != tm.self_kind:
                want = {"ref": "&self", "mut": "&mut self", "value": "self"}[tm.self_kind]
                raise CompileError(
                    f"method `{m.name}` has an incompatible type for trait `{trait}`",
                    code="E0053", span=m.span,
                    labels=[Label(m.span, f"expected receiver `{want}`, found `"
                                          + (m.params[0].ty if has_self else "no receiver") + "`", True)])
            rest = list(m.params[1:]) if has_self else list(m.params)
            if len(rest) != len(tm.params):
                raise CompileError(
                    f"method `{m.name}` has an incompatible type for trait `{trait}`",
                    code="E0053", span=m.span,
                    labels=[Label(m.span,
                                  f"expected {len(tm.params)} argument{'s' if len(tm.params) != 1 else ''}, "
                                  f"found {len(rest)}", True)])
            for ip, tp in zip(rest, tm.params):
                exp = subst_type(tp.ty, subst)
                if exp != ip.ty:
                    raise CompileError(
                        f"method `{m.name}` has an incompatible type for trait `{trait}`",
                        code="E0053", span=ip.span,
                        labels=[Label(ip.span, f"expected `{exp}`, found `{ip.ty}`", True)])
            exp_ret = subst_type(tm.ret, subst)
            if exp_ret != m.ret and not (compat(exp_ret, m.ret) and compat(m.ret, exp_ret)):
                raise CompileError(
                    "mismatched types", code="E0308", span=m.span,
                    labels=[Label(m.span, f"expected `{exp_ret}`, found `{m.ret}`", True)],
                    note=f"return type of `{m.name}` in `impl {trait} for {target}`")
            methods[m.name] = FnInfo(m.name, rest, m.ret, self_kind=tm.self_kind,
                                     target=target, body=m.body, tparams=[],
                                     self_type=target, trait_name=trait, span=m.span,
                                     allows=list(getattr(m, "allows", []) or []))
        missing = [name for name in sig if name not in methods]
        if missing:
            names = ", ".join(f"`{x}`" for x in missing)
            raise CompileError(
                f"not all trait items implemented, missing: {names}",
                code="E0046", span=item.span,
                labels=[Label(item.span, f"missing {names} in implementation of `{trait}` for `{target}`", True)])
        by_type[target] = methods
        if trait == "Iterator":
            nxt = methods.get("next")
            ret = nxt.ret if nxt is not None else ""
            if ret.startswith("Option<") and ret.endswith(">"):
                self.iter_items[target] = ret[7:-1]
            else:
                raise CompileError(
                    f"`impl Iterator for {target}` must define `fn next(&mut self) -> Option<T>`",
                    code="E0046", span=item.span,
                    labels=[Label(item.span, "missing a usable `next` method", True)])

    def dup_error(self, name, span):
        raise CompileError(
            f"the name `{name}` is defined multiple times",
            code="E0428", span=span,
            labels=[Label(span, f"`{name}` redefined here", True)])

    def type_is_copy(self, t):
        """`is_copy`, aware of `T: Copy` bounds and user types that derive `Copy`."""
        return self._is_copy_deep(t, set())

    def _is_copy_deep(self, t, seen):
        if t in self.cur_tbounds:
            return "Copy" in self.cur_tbounds[t]
        if t.startswith("&"):
            return True
        if t in COPY_PRIMS or is_fn_type(t):
            return True
        if is_tuple(t):
            return all(self._is_copy_deep(x, seen) for x in tuple_elems(t))
        ap = array_parts(t)
        if ap is not None:
            return self._is_copy_deep(ap[0], seen)
        if t.startswith("Option<") and t.endswith(">"):
            return self._is_copy_deep(t[7:-1], seen)
        if t.startswith("Result<") and t.endswith(">"):
            return all(self._is_copy_deep(x, seen) for x in split_args(t[7:-1]))
        head, args = type_head(t)
        if head in self.structs:
            if "Copy" not in self.struct_derives.get(head, set()):
                return False
            if head in seen:
                return False
            seen = seen | {head}
            decl_tps = self.struct_tparams.get(head) or []
            sargs = args if args is not None else ["?" for _ in decl_tps]
            subst = {tp.name: a for tp, a in zip(decl_tps, sargs)} if len(sargs) == len(decl_tps) else {}
            return all(self._is_copy_deep(subst_type(fty, subst), seen)
                       for _fn, fty in self.structs[head])
        if head in self.enums:
            if "Copy" not in self.enum_derives.get(head, set()):
                return False
            if head in seen:
                return False
            seen = seen | {head}
            decl_tps = self.enum_tparams.get(head) or []
            sargs = args if args is not None else ["?" for _ in decl_tps]
            subst = {tp.name: a for tp, a in zip(decl_tps, sargs)} if len(sargs) == len(decl_tps) else {}
            for _vn, fts in self.enums[head].items():
                if fts and not all(self._is_copy_deep(subst_type(fty, subst), seen) for fty in fts):
                    return False
            return True
        return False

    def _validate_derives(self, item):
        derives = set(getattr(item, "derives", []) or [])
        if "Copy" not in derives:
            return
        old = self.cur_tbounds
        self.cur_tbounds = {tp.name: list(tp.bounds) for tp in item.tparams}
        try:
            if isinstance(item, A.StructDecl):
                for fname, fty in item.fields:
                    if not self.type_is_copy(fty):
                        raise CompileError(
                            "the trait `Copy` cannot be implemented for this type",
                            code="E0204", span=item.span,
                            labels=[Label(item.span, f"field `{fname}` does not implement `Copy`", True)],
                            note=f"field `{fname}` has type `{fty}`, which does not implement `Copy`",
                            help=f"add `#[derive(Copy)]` to `{fty}` or remove `Copy` from `{item.name}`")
            else:
                for vname, fts in item.variants:
                    for fty in fts or []:
                        if not self.type_is_copy(fty):
                            raise CompileError(
                                "the trait `Copy` cannot be implemented for this type",
                                code="E0204", span=item.span,
                                labels=[Label(item.span, f"field `{vname}` does not implement `Copy`", True)],
                                note=f"variant `{vname}` has a field of type `{fty}`, which does not implement `Copy`")
        finally:
            self.cur_tbounds = old

    def satisfies_bound(self, ty, bound):
        ty = base(ty)
        if ty == "?" or unknown(ty):
            return True
        if ty in self.cur_tbounds:
            bs = self.cur_tbounds[ty]
            if bound in bs:
                return True
            if bound == "PartialOrd" and "Ord" in bs:
                return True
            if bound == "Eq" and "Ord" in bs:
                return True
            return False
        if bound in self.traits:
            return base(ty) in self.trait_impls.get(bound, {})
        if bound == "Copy":
            return self.type_is_copy(ty)
        if bound == "Clone":
            return True
        if bound == "PartialOrd":
            return ty in ("i64", "f64", "char", "str", "String")
        if bound in ("Ord", "Eq"):
            return ty in ("i64", "char", "str", "String")
        return False

    def check_tp_bounds(self, tparams, tmap, span):
        """Enforce `T: Bound` for each type parameter bound by `tmap`."""
        for tp in tparams:
            if tp.name not in tmap:
                continue
            ty = tmap[tp.name]
            for b in tp.bounds:
                if not self.satisfies_bound(ty, b):
                    raise CompileError(
                        f"the trait bound `{base(ty)}: {b}` is not satisfied",
                        code="E0277", span=span,
                        labels=[Label(span, f"`{base(ty)}` does not implement `{b}` in this compiler", True)],
                        note=f"required by type parameter `{tp.name}: {b}`")

    def check_type_bounds(self, name, args, span):
        tps = self.struct_tparams.get(name) or self.enum_tparams.get(name) or []
        if not tps or not args or len(tps) != len(args):
            return
        for tp, a in zip(tps, args):
            for b in tp.bounds:
                if not self.satisfies_bound(a, b):
                    raise CompileError(
                        f"the trait bound `{base(a)}: {b}` is not satisfied",
                        code="E0277", span=span,
                        labels=[Label(span, f"`{base(a)}` does not implement `{b}` in this compiler", True)],
                        note=f"required by type parameter `{tp.name}: {b}` of `{name}`")

    def unify(self, pat, act, tmap, tnames, span):
        """Match a (possibly type-variable-containing) pattern type against an
        actual type, binding type variables in `tmap`."""
        pat = subst_type(pat, tmap)
        if pat in tnames:
            if pat in tmap:
                if not (compat(tmap[pat], act) or compat(act, tmap[pat])):
                    self.type_mismatch(tmap[pat], base(act), span)
                return
            tmap[pat] = act
            return
        if pat.startswith("&"):
            self.unify(base(pat), base(act), tmap, tnames, span)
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

    def _check_generic_call(self, fn, args, e, selfmap=None, hint=None):
        selfmap = selfmap or {}
        tnames = [tp.name for tp in fn.tparams]
        tmap = {}
        if len(args) != len(fn.params):
            self._arity(len(fn.params), args, e, f"function `{fn.name}`")
        for p, a in zip(fn.params, args):
            pat = subst_type(p.ty, selfmap)
            hint_p = pat if not mentions_typevar(pat, tnames) else None
            t = self.check_expr(a, hint=hint_p)
            self.unify(pat, t, tmap, tnames, a.span)
            if not p.ty.startswith("&"):
                self.move_if_needed(a)
        ret_raw = subst_type(fn.ret, selfmap)
        if hint is not None and any(n not in tmap for n in tnames):
            hh, hargs = type_head(base(hint))
            rh, rargs = type_head(ret_raw)
            if hh == rh and hargs is not None and rargs is not None and len(hargs) == len(rargs):
                self.unify(ret_raw, base(hint), tmap, tnames, e.span)
        self.check_tp_bounds(fn.tparams, tmap, e.span)
        missing = [n for n in tnames if n not in tmap]
        if missing:
            names = ", ".join(f"`{m}`" for m in missing)
            raise CompileError(
                "type annotations needed", code="E0282", span=e.span,
                labels=[Label(e.span, f"cannot infer type parameter {names}", True)],
                help="this compiler has no turbofish; pass an argument or annotate the binding to pin the type")
        return subst_type(ret_raw, tmap)
