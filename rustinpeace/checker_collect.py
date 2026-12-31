"""Item collection for the checker: structs, enums, traits, impls, uses.

Runs before function bodies are checked and builds every symbol table the
other mixins read (`fns`, `methods`, `structs`, `enums`, `traits`, ...).
Also evaluates `const` items and normalizes const-named array lengths in types.
"""
from . import ast_nodes as A
from .mini_std import MINI_STD, import_name
from .defaults import default_for, validate_default
from .builtin_traits import STRUCTURAL, SUPERTRAITS, supports
from .const_eval import ConstEvaluator
from . import types as _ir
from .diagnostics import CompileError, Label, name_hint
from .checker_types import (
    BUILTIN_BOUNDS, COPY_PRIMS, FnInfo, _format_compact, array_parts, base, compat, fn_bound_type, fn_type_parts, is_fn_bound, is_float,
    is_fn_type, is_int, is_numeric, is_tuple, mentions_typevar, normalize_type_alias, slice_elem,
    satisfies_builtin_trait, split_args, subst_assoc, subst_type, tuple_elems, type_head, unknown,
)


class CollectMixin:
    EXTRA_BUILTIN_BOUNDS = ("Debug", "Display", "Hash", "Default", "IntoIterator")

    MINI_STD = MINI_STD

    # ------------------------------------------------------ const / static
    def norm_type(self, t):
        """Evaluate array length expressions after names and aliases are known."""
        if not t:
            return t
        t = normalize_type_alias(t)
        if "@" not in t:
            return t

        def evaluate(node):
            node = _ir.map_children(node, evaluate)
            if isinstance(node, _ir.PendingArrayType) and node.length in self.constants.lengths:
                return _ir.ArrayType(node.elem, self.constants.length(node.length))
            return node

        try:
            parsed = _ir.parse_type(t)
        except ValueError:
            return t
        return _format_compact(evaluate(parsed))

    def _collect_consts(self):
        self.consts = {}
        self.statics = {}
        self.constants = ConstEvaluator(self)
        seen = set()
        for item in self.program.items:
            if not isinstance(item, A.ConstDecl):
                continue
            try:
                if item.name in seen:
                    self.dup_error(item.name, item.span)
                seen.add(item.name)
                self.constants.constant(item.name, item)
            except CompileError as error:
                self.errors.append(error)
        for item in self.program.items:
            if not isinstance(item, A.StaticDecl):
                continue
            try:
                if item.name in self.consts or item.name in self.statics:
                    self.dup_error(item.name, item.span)
                g = self._check_global_name(item.name, item.span)
                if not g:
                    continue
                ty = self.norm_type(item.ty)
                item.ty = ty
                self.statics[item.name] = (ty, item.mutable, item.expr, item.span)
            except CompileError as e:
                self.errors.append(e)

    def _check_global_name(self, name, span):
        if name in self.fns or name in self.structs or name in self.enums:
            self.errors.append(CompileError(
                f"the name `{name}` is defined multiple times", code="E0428", span=span,
                labels=[Label(span, f"`{name}` already exists in this scope", True)]))
            return False
        return True

    def _normalize_types(self):
        def norm_fn(fn):
            fn.ret = self.norm_type(fn.ret)
            for p in fn.params:
                p.ty = self.norm_type(p.ty)

        for item in self.program.items:
            if isinstance(item, A.FnDecl):
                norm_fn(item)
            elif isinstance(item, A.StructDecl):
                item.fields = [(f, self.norm_type(t)) for f, t in item.fields]
            elif isinstance(item, A.EnumDecl):
                item.variants = [
                    (v, ([self.norm_type(t) for t in fts] if fts is not None else None))
                    for v, fts in item.variants]
            elif isinstance(item, (A.ImplBlock, A.TraitDecl)):
                for m in item.methods:
                    norm_fn(m)
            elif isinstance(item, (A.TypeAlias, A.ConstDecl, A.StaticDecl)):
                item.ty = self.norm_type(item.ty)

    def _check_initializers(self):
        """Check all paths independently of the path taken by const evaluation."""
        for item in self.program.items:
            if isinstance(item, A.FnDecl) and item.is_const:
                try:
                    self.constants.validate_calls(item.body)
                except CompileError as error:
                    self.errors.append(error)
                continue
            if not isinstance(item, (A.StaticDecl, A.ConstDecl)):
                continue
            if isinstance(item, A.ConstDecl) and item.name not in self.consts:
                continue
            self.scopes = [{}]
            self.borrows = []
            self.fn_info = None
            self.fn_vars = {}
            self.int_lit_vars = {}
            self.live_after = set()
            self.cur_module = getattr(item, "_rp_module", ())
            self.borrow_target = self.borrow_target_depth = None
            self.closure_outer = []
            self.cur_tbounds = {}
            self.cur_ret = None
            try:
                self.constants.validate_calls(item.expr)
                if isinstance(item, A.StaticDecl):
                    item.evaluated = self.constants.evaluate(item.expr, item.ty).data
                ty = self.check_expr(item.expr, hint=item.ty)
                if not compat(item.ty, ty):
                    self.type_mismatch(item.ty, base(ty), item.expr.span)
            except CompileError as e:
                self.errors.append(e)

    # ------------------------------------------------------------- traits
    def _collect_traits_guarded(self):
        # traits are a pre-pass (bounds and impls may refer to them); guard each
        try:
            self._collect_traits()
        except CompileError as e:
            self.errors.append(e)

    def _validate_tparams(self, tparams):
        declared = set()
        for tp in tparams:
            if tp.name in declared:
                raise CompileError(f"the name `{tp.name}` is already used for a generic parameter",
                                   code="E0403", span=tp.span)
            declared.add(tp.name)
            seen = set()
            for trait, key, rhs in tp.equalities:
                if (trait, key) in seen:
                    raise CompileError(f"associated type `{key}` is already specified",
                                       code="E0719", span=tp.span)
                seen.add((trait, key))
                if key not in self.trait_assoc.get(type_head(trait)[0], ()):
                    raise CompileError(f"associated type `{key}` not found for `{trait}`",
                                       code="E0220", span=tp.span)
                self.declarations.validate(rhs, tp.span, {p.name for p in tparams} | {"Self"},
                                           signature=True)
            predicates = []
            for subject, bounds in tp.predicates.items():
                if "::" in subject:
                    matches = list(self._projections(subject, tparams))
                    if not matches or not matches[0][1]:
                        raise CompileError(f"associated type `{subject}` not found", code="E0220", span=tp.span)
                    if len(matches[0][1]) > 1:
                        raise CompileError(f"ambiguous associated type `{subject}`", code="E0221", span=tp.span)
                predicates.extend(bounds)
            for b in [*tp.bounds, *predicates]:
                if is_fn_bound(b):
                    continue
                name, args = type_head(b)
                if b in ("AsRef<str>", "Into<Cow<str>>", "Into<String>") and name not in self.traits:
                    continue
                if (name == "Into" and name not in self.traits and args and len(args) == 1
                        and _ir.unwrap_generic(args[0], "Option")):
                    self.declarations.validate(args[0], tp.span, {p.name for p in tparams}, signature=True)
                    continue
                if name == "AsRef" and name not in self.traits and args and len(args) == 1 and slice_elem(args[0]):
                    self.declarations.validate(args[0], tp.span, {p.name for p in tparams}, signature=True)
                    continue
                if (name not in BUILTIN_BOUNDS and name not in self.EXTRA_BUILTIN_BOUNDS
                        and name not in self.traits):
                    known = ", ".join(f"`{x}`" for x in self.traits)
                    extra = f" or a trait declared here ({known})" if known else ""
                    raise CompileError(
                        f"cannot find trait `{b}` in this scope", code="E0405", span=tp.span,
                        labels=[Label(tp.span, "not found in this scope", True)],
                        note="this compiler knows the built-in bounds `Copy`, `Clone`, `PartialOrd`, `Ord`, `Eq`, `Display` and `Hash`"
                             + extra)
                if name not in ("Iterator", "IntoIterator") or not args:
                    self._trait_bindings(name, args or (), tp.span)
                for arg in args or ():
                    self.declarations.validate(arg, tp.span, {p.name for p in tparams} | {"Self"},
                                               signature=True)

    def _trait_bindings(self, name, args, span):
        params = self.trait_params.get(name, ())
        if len(params) != len(args):
            raise CompileError(
                f"trait `{name}` expects {len(params)} type arguments, found {len(args)}",
                code="E0107", span=span)
        return {tp.name: arg for tp, arg in zip(params, args)}

    def _expanded_bounds(self, bounds, owner):
        """Expand supertraits with their local substitutions, preserving diamond joins."""
        pending, seen = [(b, frozenset()) for b in bounds], set()
        while pending:
            bound, ancestors = pending.pop()
            name, args = type_head(bound)
            # Also bound recovery after an earlier error interrupted collection.
            if bound in seen or name in ancestors:
                continue
            seen.add(bound)
            yield bound
            params = self.trait_params.get(name, ())
            if len(params) != len(args or ()):
                continue
            env = {tp.name: arg for tp, arg in zip(params, args or ())}
            env["Self"] = owner
            pending.extend((self._subst_bound(b, env), ancestors | {name})
                           for b in self.trait_supertraits.get(name, ()))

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
        self.trait_params = {}
        self.impl_trait_args = {}
        self.trait_assoc_bounds = {}
        self.marker_impls = {}
        # The default Error implementation has no required methods,
        # but its two supertrait obligations still apply.
        error = "std::error::Error"
        self.traits[error] = {}
        self.trait_params[error] = []
        self.trait_assoc_bounds[error] = {}
        self.trait_supertraits[error] = ["Debug", "Display"]
        # `Drop` is built in: `trait Drop { fn drop(&mut self); }`
        if "Drop" not in self.traits:
            self.traits["Drop"] = {
                "drop": FnInfo("drop", [], "()", self_kind="mut", body=None, tparams=[]),
            }
        for name in ("Display", "Debug"):
            self.traits.setdefault(name, {
                "fmt": FnInfo("fmt", [A.Param("f", "&mut Formatter")],
                              "Result<(),fmt::Error>", self_kind="ref", body=None, tparams=[]),
            })
        self.traits.setdefault("Clone", {
            "clone": FnInfo("clone", [], "Self", self_kind="ref", body=None, tparams=[]),
        })
        self.traits.setdefault("Default", {
            "default": FnInfo("default", [], "Self", self_kind=None, body=None, tparams=[]),
        })
        # `Iterator` is built in: `trait Iterator { type Item; fn next(&mut self) -> Option<Self::Item>; }`
        self.traits.setdefault("Iterator", {
            "next": FnInfo("next", [], "Option<Self::Item>", self_kind="mut", body=None, tparams=[])
        })
        self.trait_assoc.setdefault("Iterator", ["Item"])
        # `IntoIterator` is built in: `trait IntoIterator { type Item; type IntoIter; fn into_iter(self) -> Self::IntoIter; }`
        self.traits.setdefault("IntoIterator", {
            "into_iter": FnInfo("into_iter", [], "Self::IntoIter", self_kind="value", body=None, tparams=[])
        })
        self.trait_assoc.setdefault("IntoIterator", ["Item", "IntoIter"])
        for item in self.program.items:
            if not isinstance(item, A.TraitDecl):
                continue
            if item.name in self.traits or item.name in BUILTIN_BOUNDS or item.name in self.EXTRA_BUILTIN_BOUNDS:
                self.dup_error(item.name, item.span)
            self.trait_params[item.name] = list(item.tparams)
            self.trait_assoc_bounds[item.name] = item.assoc_bounds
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
                info = FnInfo(m.name, list(m.params[1:]), m.ret,
                              self_kind=kind, body=m.body, tparams=[*item.tparams, *m.tparams],
                              impl_param_count=len(item.tparams),
                              target="Self", self_type="Self", span=m.span,
                              allows=m.allows, module=getattr(item, "_rp_module", ()) or ())
                sig[m.name] = info
                if m.body is not None:
                    info.trait_default_of = item.name
                    self.trait_default_infos.append(info)
            self.traits[item.name] = sig
            self.trait_assoc[item.name] = list(getattr(item, "assoc", []) or [])
            self.trait_supertraits[item.name] = list(getattr(item, "supertraits", []) or [])
        for tname, sups in self.trait_supertraits.items():
            for bound in sups:
                sup, args = type_head(bound)
                if sup not in self.traits and sup not in BUILTIN_BOUNDS and sup not in self.EXTRA_BUILTIN_BOUNDS:
                    raise CompileError(
                        f"cannot find trait `{sup}` in this scope", code="E0405",
                        span=next((it.span for it in self.program.items
                                   if isinstance(it, A.TraitDecl) and it.name == tname), None),
                        labels=[])
                self._trait_bindings(sup, args or (), next((
                    it.span for it in self.program.items if isinstance(it, A.TraitDecl) and it.name == tname), None))
        # Cycles must be detected by declaration, before expanding type
        # arguments. A: B<Vec<T>> and B: A<Vec<T>> never repeat an application.
        for name in self.trait_params:
            seen, todo = set(), list(self.trait_supertraits[name])
            while todo:
                head, _ = type_head(todo.pop())
                if head == name:
                    self.trait_supertraits.clear()
                    raise CompileError(f"cycle detected in supertraits of `{name}`", code="E0391",
                                       span=next(it.span for it in self.program.items
                                                 if isinstance(it, A.TraitDecl) and it.name == name))
                if head not in seen:
                    seen.add(head)
                    todo.extend(self.trait_supertraits.get(head, ()))
        # Supertrait obligations for concrete impls are checked after all impls
        # are registered (declaration order should not matter).
        self._pending_supertrait_checks = True

    def _collect_use(self, item, scope=None):
        module = getattr(item, "_rp_module", ()) if scope is None else scope
        imports = self.module_imports.setdefault(module, {})
        path = tuple(item.path)
        if len(path) >= 2 and path[-1] == "self":
            path = path[:-1]
        if path[-1:] == ("*",) and path[:-1] in self.MINI_STD:
            for target in self.MINI_STD:
                if target[:-1] == path[:-1]:
                    imports.setdefault(target[-1], target)
            return
        # Local enum glob import: `use MyEnum::*;`
        if len(path) == 2 and path[1] == "*":
            enum_name = path[0]
            enum_decl = next(
                (it for it in self.program.items
                 if isinstance(it, A.EnumDecl) and it.name == enum_name),
                None,
            )
            if enum_decl is not None:
                for var in enum_decl.variants:
                    vname = var[0] if isinstance(var, tuple) else var.name
                    imports[vname] = (enum_name, vname)
                return
        if path not in self.MINI_STD:
            raise CompileError(
                f"unresolved import `{'::'.join(path)}`", code="E0432", span=item.span,
                labels=[Label(item.span, "no such item in this compiler's mini-std", True)],
                help=name_hint(path[-1], (p[-1] for p in self.MINI_STD if p[:-1] == path[:-1])),
                note="available standard library modules: " + ", ".join(
                    sorted("::".join(p) for p in self.MINI_STD if len(p) == 2)))
        local = import_name(item)
        imports[local] = path
        if getattr(item, "type_used", False) or item.visibility == "pub":
            self.module_import_uses.setdefault(module, set()).add(local)
        self.use_decls.append((module, local, path, item.span, list(item.allows or [])))

    def collect(self):
        # Resolve once per declaration, even for blocks checked repeatedly
        # during flow analysis. A lexical scope is distinct from its module.
        for scope, imports in getattr(self.program, "block_imports", {}).items():
            for item in imports:
                try:
                    self._collect_use(item, scope)
                except CompileError as error:
                    self.errors.append(error)
        # Nominal targets and their parameter lists must exist before
        # collection of any impl, regardless of source or module order.
        for item in sorted(self.program.items, key=lambda it: isinstance(it, A.ImplBlock)):
            try:
                if isinstance(item, A.TraitDecl):
                    self._validate_tparams(item.tparams)
                    for name, bounds in item.assoc_bounds.items():
                        self._validate_tparams([*item.tparams, A.TypeParam(f"Self::{name}", bounds, item.span)])
                    for method in item.methods:
                        if method.tparams:
                            self._validate_tparams([*item.tparams, *method.tparams])
                    continue
                self._collect_one(item)
            except CompileError as e:
                self.errors.append(e)
        for item in self.program.items:
            if isinstance(item, (A.StructDecl, A.EnumDecl)):
                try:
                    self._validate_derives(item)
                except CompileError as e:
                    self.errors.append(e)
        self._validate_into_iterators()
        for item in self.program.items:
            if not hasattr(item, "tparams"):
                continue
            try:
                self._check_header_bounds(item)
            except CompileError as error:
                self.errors.append(error)
        if getattr(self, "_pending_supertrait_checks", False):
            self._pending_supertrait_checks = False
            for tname, sups in self.trait_supertraits.items():
                for target in list(self.trait_impls.get(tname, {}).keys()):
                    key = (tname, target)
                    self_ty, params = self.impl_patterns[key]
                    span = self.trait_impl_spans[key]
                    actual = self.impl_trait_args[key]
                    mapping = self._trait_bindings(tname, actual, span)
                    mapping["Self"] = self_ty
                    previous = self.cur_tbounds
                    self.cur_tbounds = {tp.name: tp.bounds for tp in params}
                    try:
                        self.check_tp_bounds(self.trait_params[tname], mapping, span)
                        for name, bounds in self.trait_assoc_bounds[tname].items():
                            associated = self.trait_impl_assoc[key][name]
                            for constraint in bounds:
                                self.require_bound(associated, self._subst_bound(constraint, mapping), span)
                        for bound in sups:
                            sup = self._subst_bound(bound, mapping)
                            if not self.satisfies_bound(self_ty, sup):
                                self.errors.append(CompileError(
                                    f"the trait bound `{self_ty}: {sup}` is not satisfied",
                                    code="E0277", span=span,
                                    labels=[Label(span, f"required by the supertrait `{tname}: {sup}`", True)],
                                    note=f"`{tname}` requires `{self_ty}` to implement `{sup}`"))
                    except CompileError as exc:
                        self.errors.append(exc)
                    finally:
                        self.cur_tbounds = previous

    def _check_header_bounds(self, item):
        """Discharge obligations only after all impls, including later ones, are known.

        In particular the type's declaration bounds are obligations of an
        impl, never extra assumptions the impl can silently inherit.
        """
        previous = self.cur_tbounds
        self.cur_tbounds = {p.name: p.bounds for p in item.tparams}
        try:
            if isinstance(item, A.ImplBlock):
                self.check_type_bounds(item.target, item.args, item.span)
            for tp in item.tparams:
                for bound in tp.bounds:
                    name, args = type_head(bound)
                    required = self.trait_params.get(name, ())
                    if not required:
                        continue
                    mapping = self._trait_bindings(name, args or (), tp.span)
                    mapping["Self"] = tp.name
                    self.check_tp_bounds(required, mapping, tp.span)
            if isinstance(item, A.FnDecl):
                for text in [item.ret, *(arg.ty for arg in item.params)]:
                    if "<" not in text:
                        continue
                    try:
                        ty = _ir.parse_type(text, type_params=self.cur_tbounds)
                    except ValueError:
                        continue
                    for part in _ir.walk(ty):
                        if isinstance(part, _ir.NamedType) and part.args:
                            self.check_type_bounds(part.name, [_format_compact(a) for a in part.args],
                                                   item.span)
        finally:
            self.cur_tbounds = previous

    def _validate_into_iterators(self):
        # Associated types may point at an Iterator impl declared later.
        for target in self.trait_impls.get("IntoIterator", {}):
            span = self.trait_impl_spans[("IntoIterator", target)]
            if target in self.iter_items:
                self.errors.append(CompileError(
                    f"conflicting implementations of trait `IntoIterator` for type `{target}`",
                    code="E0119", span=span, note="every Iterator already implements IntoIterator"))
                continue
            assoc = self.trait_impl_assoc[("IntoIterator", target)]
            iterator, expected = assoc["IntoIter"], assoc["Item"]
            item = self._unwrap_iter_elem(iterator)
            if item is None:
                item = self._trait_resolver().resolve_assoc("Iterator", iterator, "Item")
            if item is None:
                self.errors.append(CompileError(f"`{iterator}` is not an iterator",
                                                code="E0277", span=span))
            elif item != expected:
                self.errors.append(CompileError(
                    f"expected `{iterator}` to yield `{expected}`, but it yields `{item}`",
                    code="E0271", span=span))

    def _collect_one(self, item):
        if isinstance(item, A.ExternCrate):
            if item.name in ("std", "core", "alloc"):
                return
            raise CompileError(
                f"can't find crate for `{item.name}`",
                code="E0463", span=item.span,
                labels=[Label(item.span, "external crates are not available in this compiler", True)],
                note="only the built-in mini-std (`std`, `core`, `alloc`) is available")
        if isinstance(item, A.UseDecl):
            self._collect_use(item)
            return
        if isinstance(item, A.FnDecl):
            if (item.name in self.fns or item.name in self.consts or item.name in self.statics
                    or item.name in ("Some", "Ok", "Err")):
                self.dup_error(item.name, item.span)
            self._validate_tparams(item.tparams)
            self._check_projections(item, item.tparams)
            self.fns[item.name] = FnInfo(
                item.name, [p for p in item.params], item.ret, body=item.body,
                tparams=list(item.tparams), span=item.span,
                allows=list(getattr(item, "allows", []) or []),
                is_const=bool(getattr(item, "is_const", False)),
                module=getattr(item, "_rp_module", ()) or (),
                visibility=getattr(item, "visibility", "private"))
        elif isinstance(item, A.StructDecl):
            self._validate_tparams(item.tparams)
            if item.unit:
                self.unit_structs.add(item.name)
            self.structs[item.name] = list(item.fields)
            self.tuple_structs[item.name] = bool(getattr(item, "tuple", False))
            self.struct_tparams[item.name] = list(item.tparams)
            self.struct_derives[item.name] = set(getattr(item, "derives", []) or [])
            self.struct_field_vis[item.name] = dict(getattr(item, "field_vis", {}) or {})
            self.struct_module[item.name] = getattr(item, "_rp_module", ()) or ()
            self.struct_display[item.name] = getattr(item, "_rp_orig_name", item.name)
        elif isinstance(item, A.EnumDecl):
            if item.name in self.enums:
                self.dup_error(item.name, item.span)
            self._validate_tparams(item.tparams)
            self.enums[item.name] = {v: f for v, f in item.variants}
            self.enum_tparams[item.name] = list(item.tparams)
            for variant, names in item.variant_fields.items():
                self.variant_fields[(item.name, variant)] = names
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
                if len(own) != len(names) or targs != own:
                    raise CompileError(
                        f"impl of generic type `{item.target}` must be written "
                        f"`impl<{', '.join(names)}> {item.target}<{', '.join(names)}>`",
                        span=item.span,
                        labels=[Label(item.span, "unsupported generic impl form in this compiler", True)])
                impl_tps = list(item.tparams)
                self_type = f"{item.target}<{','.join(own)}>"
            else:
                if item.tparams or item.args:
                    raise CompileError(
                        f"type `{item.target}` takes no type parameters",
                        span=item.span,
                        labels=[Label(item.span, "this type is not generic", True)])
                impl_tps = []
                self_type = item.target
            for m in item.methods:
                self._validate_tparams([*impl_tps, *m.tparams])
                self._check_projections(m, [*impl_tps, *m.tparams])
                has_self = bool(m.params) and m.params[0].name == "self"
                if has_self:
                    st = m.params[0].ty
                    kind = "ref" if st == "&Self" else ("mut" if st == "&mut Self" else "value")
                    info = FnInfo(m.name, list(m.params[1:]), m.ret,
                                  self_kind=kind, target=item.target, body=m.body,
                                  tparams=[*impl_tps, *m.tparams], self_type=self_type, span=m.span,
                                  impl_param_count=len(impl_tps),
                                  allows=list(getattr(m, "allows", []) or []),
                                  module=getattr(m, "_rp_module", ()) or (),
                                  visibility=getattr(m, "visibility", "private"))
                else:
                    info = FnInfo(m.name, list(m.params), m.ret,
                                  target=item.target, body=m.body,
                                  tparams=[*impl_tps, *m.tparams], self_type=self_type, span=m.span,
                                  impl_param_count=len(impl_tps),
                                  allows=list(getattr(m, "allows", []) or []),
                                  module=getattr(m, "_rp_module", ()) or (),
                                  visibility=getattr(m, "visibility", "private"))
                key = (item.target, m.name)
                table = self.methods if has_self else self.assoc
                if key in table or key in (self.methods if not has_self else self.assoc):
                    raise CompileError(f"duplicate definitions with name `{m.name}`",
                                       code="E0592", span=m.span)
                table[key] = info

    def _collect_from_impl(self, item):
        """Register `impl From<Src> for Dst { fn from(v: Src) -> Dst { ... } }`."""
        target = item.target
        if target not in self.structs and target not in self.enums and target not in (
                "String", "i64", "i32", "u64", "u32", "i16", "u16", "i8", "u8",
                "usize", "isize", "i128", "u128", "f64", "f32", "bool", "char"):
            raise CompileError(
                f"cannot find type `{target}` in this scope", code="E0412", span=item.span)
        targs = list(getattr(item, "trait_args", []) or [])
        if len(targs) != 1:
            raise CompileError(
                "the type parameter `T` of trait `From` is not specified",
                code="E0393", span=item.span,
                labels=[Label(item.span, "expected exactly one type argument: `From<Src>`", True)])
        src = self.norm_type(targs[0])
        self._validate_tparams(item.tparams)
        dst = self.norm_type(f"{target}<{','.join(item.args)}>" if item.args else target)
        names = {p.name for p in item.tparams}
        for ty in (src, dst):
            self.declarations.validate(ty, item.span, names, signature=True)
        for p in item.tparams:
            if not any(mentions_typevar(ty, {p.name}) for ty in (src, dst)):
                raise CompileError(f"unconstrained type parameter `{p.name}`", code="E0207", span=p.span)
        if item.methods and any(m.name != "from" for m in item.methods):
            bad = next(m for m in item.methods if m.name != "from")
            raise CompileError(
                f"method `{bad.name}` is not a member of trait `From`",
                code="E0407", span=bad.span,
                labels=[Label(bad.span, "not a member of trait `From`", True)])
        if not item.methods:
            raise CompileError(
                "not all trait items implemented, missing: `from`",
                code="E0046", span=item.span,
                labels=[Label(item.span, "missing `from` in implementation of `From`", True)])
        m = item.methods[0]
        if len(m.params) != 1 or (m.params and m.params[0].name == "self"):
            raise CompileError(
                "method `from` has an incompatible type for trait `From`",
                code="E0053", span=m.span,
                labels=[Label(m.span, "expected a single value parameter, no receiver", True)])
        pty = self.norm_type(m.params[0].ty)
        if not (compat(src, pty) and compat(pty, src)):
            raise CompileError(
                "method `from` has an incompatible type for trait `From`",
                code="E0053", span=m.params[0].span,
                labels=[Label(m.params[0].span, f"expected `{src}`, found `{pty}`", True)])
        ret = self.norm_type(subst_type(m.ret, {"Self": dst}))
        if not (compat(dst, ret) and compat(ret, dst)):
            raise CompileError(
                "mismatched types", code="E0308", span=m.span,
                labels=[Label(m.span, f"expected `{dst}`, found `{ret}`", True)])
        key = (base(src), base(dst))
        if key in self.from_impls:
            raise CompileError(
                f"conflicting implementations of trait `From<{src}>` for type `{dst}`",
                code="E0119", span=item.span,
                labels=[Label(item.span, "conflicting implementation in this scope", True)])
        info = FnInfo("from", [m.params[0]], dst, self_kind=None,
                      target=target, body=m.body, tparams=list(item.tparams or []),
                      impl_param_count=len(item.tparams), self_type=dst, trait_name="From", span=m.span,
                      allows=list(getattr(m, "allows", []) or []),
                      module=getattr(m, "_rp_module", ()) or ())
        self.from_impls[key] = info
        m.ret = dst
        m.params[0].ty = src

    def _collect_trait_impl(self, item):
        trait = item.trait_name
        if trait == "From":
            self._collect_from_impl(item)
            return
        if trait not in self.traits:
            raise CompileError(
                f"cannot find trait `{trait}` in this scope", code="E0405", span=item.span,
                labels=[Label(item.span, "not found in this scope", True)],
                note="declare it first with `trait " + trait + " { ... }`")
        target = item.target
        if (len(item.tparams) == 1 and item.tparams[0].name == target
                and not item.args and not item.methods and not item.assoc
                and not self.traits[trait] and not self.trait_assoc.get(trait)
                and not self.trait_params.get(trait) and not item.trait_args):
            # Blanket implementations of local marker traits have no code to
            # dispatch. Their constraints must still hold at each use.
            self._validate_tparams(item.tparams)
            param = item.tparams[0]
            if param.outlives:
                raise CompileError("blanket impl with lifetime restrictions is unsupported", span=item.span)
            if trait in self.marker_impls or self.trait_impls.get(trait):
                raise CompileError(f"overlapping implementations of `{trait}`", code="E0119", span=item.span)
            implied = set(self._expanded_bounds(param.bounds, target))
            for required in self.trait_supertraits.get(trait, ()):
                if required not in implied:
                    raise CompileError(f"missing supertrait bound `{required}`", code="E0277", span=item.span)
            self.marker_impls[trait] = param
            return
        if trait in self.marker_impls:
            raise CompileError(f"overlapping implementations of `{trait}`", code="E0119", span=item.span)
        if target not in self.structs and target not in self.enums:
            raise CompileError(
                f"cannot find type `{target}` in this scope", code="E0412", span=item.span)
        decl_tps = (self.struct_tparams.get(target)
                    or self.enum_tparams.get(target) or [])
        impl_tps = list(item.tparams or [])
        for ty in [*item.args, *item.assoc.values()]:
            self.declarations.validate(ty, item.span, {tp.name for tp in impl_tps} | {"Self"},
                                       signature=True)
        if impl_tps:
            self._validate_tparams(impl_tps)
        self_type = f"{target}<{','.join(item.args)}>" if item.args else target
        trait_args = [self.norm_type(arg) for arg in item.trait_args]
        subst = self._trait_bindings(trait, trait_args, item.span)
        for arg in trait_args:
            self.declarations.validate(arg, item.span, {tp.name for tp in impl_tps} | {"Self"},
                                       signature=True)
        for tp in impl_tps:
            if not any(mentions_typevar(ty, {tp.name}) for ty in [self_type, *trait_args]):
                raise CompileError(f"unconstrained type parameter `{tp.name}`", code="E0207", span=tp.span)
        subst["Self"] = self_type
        if not hasattr(self, "trait_impl_spans"):
            self.trait_impl_spans = {}
        self.trait_impl_spans[(trait, target)] = item.span
        by_type = self.trait_impls.setdefault(trait, {})
        if target in by_type:
            raise CompileError(
                f"conflicting implementations of trait `{trait}` for type `{target}`",
                code="E0119", span=item.span,
                labels=[Label(item.span, "conflicting implementation in this scope", True)])
        sig = self.traits[trait]
        expected_assoc = list(self.trait_assoc.get(trait, []))
        raw_assoc = getattr(item, "assoc", {}) or {}
        for aname in raw_assoc:
            if aname not in expected_assoc:
                raise CompileError(
                    f"type `{aname}` is not a member of trait `{trait}`",
                    code="E0437", span=item.span,
                    labels=[Label(item.span, f"not a member of trait `{trait}`", True)])
        resolved_assoc = {
            aname: (self.norm_type(aty) if hasattr(self, "norm_type") else aty)
            for aname, aty in raw_assoc.items()
        }
        missing_assoc = [a for a in expected_assoc if a not in resolved_assoc]
        if missing_assoc:
            names = ", ".join(f"`{x}`" for x in missing_assoc)
            raise CompileError(
                f"not all trait items implemented, missing: {names}",
                code="E0046", span=item.span,
                labels=[Label(item.span, f"missing {names} in implementation of `{trait}` for `{target}`", True)])
        for m in item.methods:
            for p in m.params:
                p.ty = subst_assoc(p.ty, resolved_assoc)
                if p.name != "self":
                    p.ty = subst_type(p.ty, {"Self": self_type})
            m.ret = subst_type(subst_assoc(m.ret, resolved_assoc), {"Self": self_type})
        methods = {}
        for m in item.methods:
            if m.name not in sig:
                raise CompileError(
                    f"method `{m.name}` is not a member of trait `{trait}`",
                    code="E0407", span=m.span,
                    labels=[Label(m.span, f"not a member of trait `{trait}`", True)])
            if m.name in methods:
                self.dup_error(m.name, m.span)
            tm = sig[m.name]
            declared = tm.tparams[tm.impl_param_count:]
            if len(m.tparams) != len(declared):
                raise CompileError(f"method `{m.name}` has {len(m.tparams)} type parameters "
                                   f"but its trait declaration has {len(declared)}", code="E0049", span=m.span)
            self._validate_tparams([*impl_tps, *m.tparams])
            # Alpha-rename method parameters independently on each method.
            method_map = dict(subst)
            method_map.update({tp.name: actual.name for tp, actual in zip(declared, m.tparams)})
            method_params = []
            for tp, actual in zip(declared, m.tparams):
                required = [self._subst_bound(b, method_map) for b in tp.bounds]
                implied = set(self._expanded_bounds(required, actual.name))
                for extra in actual.bounds:
                    if extra not in implied:
                        raise CompileError("impl has stricter requirements than trait",
                                           code="E0276", span=actual.span,
                                           note=f"additional requirement `{actual.name}: {extra}`")
                equations = [(self._subst_bound(b, method_map), key, subst_type(rhs, method_map))
                             for b, key, rhs in tp.equalities]
                predicates = {subst_type(subject, method_map): [self._subst_bound(b, method_map) for b in bs]
                              for subject, bs in tp.predicates.items()}
                if (any(eq not in equations for eq in actual.equalities)
                        or any(b not in predicates.get(subject, ()) for subject, bs in actual.predicates.items()
                               for b in bs)
                        or "'static" in actual.outlives and "'static" not in tp.outlives):
                    raise CompileError("impl has stricter requirements than trait", code="E0276", span=actual.span)
                method_params.append(A.TypeParam(actual.name, required, actual.span,
                                                 outlives=tp.outlives, equalities=equations,
                                                 predicates=predicates, anonymous=tp.anonymous))
            has_self = bool(m.params) and m.params[0].name == "self"
            kind = self._self_kind(m.params[0].ty) if has_self else None
            if kind != tm.self_kind:
                if tm.self_kind is None:
                    raise CompileError(f"method `{m.name}` has a receiver in the impl but not in the trait",
                                       code="E0185", span=m.span)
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
                exp = subst_type(subst_assoc(tp.ty, resolved_assoc), method_map)
                if exp != ip.ty:
                    raise CompileError(
                        f"method `{m.name}` has an incompatible type for trait `{trait}`",
                        code="E0053", span=ip.span,
                        labels=[Label(ip.span, f"expected `{exp}`, found `{ip.ty}`", True)])
            exp_ret = subst_type(subst_assoc(tm.ret, resolved_assoc), method_map)
            if exp_ret != m.ret and not (compat(exp_ret, m.ret) and compat(m.ret, exp_ret)):
                raise CompileError(
                    "mismatched types", code="E0053" if trait in ("Debug", "Display", "Iterator", "IntoIterator", "Clone", "Default") else "E0308", span=m.span,
                    labels=[Label(m.span, f"expected `{exp_ret}`, found `{m.ret}`", True)],
                    note=f"return type of `{m.name}` in `impl {trait} for {target}`")
            methods[m.name] = FnInfo(m.name, rest, m.ret, self_kind=tm.self_kind,
                                     target=target, body=m.body, tparams=[*impl_tps, *method_params],
                                     impl_param_count=len(impl_tps),
                                     self_type=self_type, trait_name=trait, span=m.span,
                                     allows=list(getattr(m, "allows", []) or []),
                                     module=getattr(m, "_rp_module", ()) or ())
        missing = [name for name in sig
                   if name not in methods and getattr(sig[name], "body", None) is None]
        if missing:
            names = ", ".join(f"`{x}`" for x in missing)
            raise CompileError(
                f"not all trait items implemented, missing: {names}",
                code="E0046", span=item.span,
                labels=[Label(item.span, f"missing {names} in implementation of `{trait}` for `{target}`", True)])
        if len(item.args) != len(decl_tps):
            raise CompileError(f"type `{target}` expects {len(decl_tps)} type arguments",
                               code="E0107", span=item.span)
        for name, tm in sig.items():
            if name not in methods and getattr(tm, "body", None) is not None:
                methods[name] = tm
        self.impl_trait_args[(trait, target)] = tuple(trait_args)
        by_type[target] = methods
        self.impl_patterns[(trait, target)] = (self_type, tuple(impl_tps))
        if resolved_assoc:
            self.trait_impl_assoc[(trait, target)] = dict(resolved_assoc)
        if trait == "Iterator":
            self.iter_items[target] = resolved_assoc["Item"]

    def dup_error(self, name, span):
        raise CompileError(
            f"the name `{name}` is defined multiple times",
            code="E0428", span=span,
            labels=[Label(span, f"`{name}` redefined here", True)])

    def type_is_copy(self, t):
        return supports(t, "Copy", self.struct_derives, self.enum_derives, self.cur_tbounds)

    def require_bound(self, ty, bound, span, *, code="E0277"):
        ty = self.resolve_ty(ty)
        if not self.satisfies_bound(ty, bound):
            raise CompileError(f"the trait bound `{ty}: {bound}` is not satisfied",
                               code=code, span=span)

    def _validate_derives(self, item):
        derives = item.derives
        if "Default" in derives:
            validate_default(self, item)
        if not derives:
            return
        for trait in derives:
            if item.name in self.trait_impls.get(trait, {}):
                raise CompileError(f"conflicting implementations of trait `{trait}` for `{item.name}`",
                                   code="E0119", span=item.span)
        if "Copy" in derives and item.name in self.trait_impls.get("Drop", {}):
            raise CompileError("the trait `Copy` cannot be implemented for a type with a destructor",
                               code="E0184", span=item.span)
        if isinstance(item, A.StructDecl):
            fields = item.fields
        else:
            fields = [(variant, t) for variant, types in item.variants for t in types or ()]
        for trait in derives:
            if trait == "Default":
                continue
            params = {p.name: (*p.bounds, trait) for p in item.tparams}
            for name, ty in fields:
                if supports(ty, trait, self.struct_derives, self.enum_derives, params, self.trait_impls):
                    continue
                if trait == "Copy":
                    raise CompileError(
                        "the trait `Copy` cannot be implemented for this type", code="E0204", span=item.span,
                        labels=[Label(item.span, f"field `{name}` does not implement `Copy`", True)],
                        note=f"field `{name}` has type `{ty}`, which does not implement `Copy`")
                code = "E0369" if trait == "PartialEq" else "E0277"
                raise CompileError(f"the trait bound `{ty}: {trait}` is not satisfied",
                                   code=code, span=item.span, note=f"required by field `{name}`")
            for required in SUPERTRAITS.get(trait, ()):
                if required not in derives and item.name not in self.trait_impls.get(required, {}):
                    raise CompileError(f"the trait bound `{item.name}: {required}` is not satisfied",
                                       code="E0277", span=item.span,
                                       help=f"derive `{required}` alongside `{trait}`")

    def _trait_implies(self, sub, sup):
        """True if implementing `sub` requires implementing `sup`."""
        seen = set()
        stack = [sub]
        while stack:
            t = stack.pop()
            if t in seen:
                continue
            seen.add(t)
            for b in self.trait_supertraits.get(t, []):
                if b == sup:
                    return True
                stack.append(b)
        return False

    def satisfies_bound(self, ty, bound):
        if unknown(ty):
            return True
        if bound.startswith("Into<Option<") and "Into" not in self.traits:
            dest = type_head(bound)[1][0]
            inner = _ir.unwrap_generic(dest, "Option")
            if not inner or type_head(inner)[0] == "Option" or inner == "()":
                return False
            return (bound in self.cur_tbounds.get(ty, ()) or self.unify_ty(ty, dest)
                    or self.unify_ty(ty, inner))
        if bound in ("Into<Cow<str>>", "Into<String>") and "Into" not in self.traits:
            return ty in ("String", "str", "&str", "&String", "Cow<str>") or bound in self.cur_tbounds.get(ty, ())
        if bound.startswith("AsRef<[") and "AsRef" not in self.traits:
            return self._slice_as_ref(ty, bound)
        if bound == "AsRef<str>" and "AsRef" not in self.traits:
            return _ir.strip_all_refs(ty) in ("String", "str", "Cow<str>") or bound in self.cur_tbounds.get(ty, ())
        if bound in ("Iterator", "IntoIterator") and ty not in self.cur_tbounds:
            try:
                self._required_item(ty, bound, None)
            except CompileError:
                return False
            return True
        if bound.startswith(("Iterator<", "IntoIterator<")):
            name, args = type_head(bound)
            try:
                actual = self._required_item(ty, name, None)
            except CompileError:
                return False
            return self._same_item(actual, args[0])
        if bound in self.marker_impls and bound not in self.cur_tbounds.get(ty, ()):
            param = self.marker_impls[bound]
            active = self.__dict__.setdefault("_active_trait_goals", set())
            goal = (ty, bound)
            if goal in active or len(active) >= 64:
                return False
            active.add(goal)
            try:
                self.check_tp_bounds([param], {param.name: ty}, None)
                return True
            except CompileError:
                return False
            finally:
                active.remove(goal)
        if bound in STRUCTURAL:
            if supports(ty, bound, self.struct_derives, self.enum_derives, self.cur_tbounds, self.trait_impls):
                return True
            if ty not in self.cur_tbounds:
                return False
        if ty in self.cur_tbounds:
            bs = self.cur_tbounds[ty]
            if is_fn_bound(bound):
                # Fn implies FnMut, and FnMut implies FnOnce, with the
                # same signature. Never strengthen a forwarded callback.
                allowed = {"Fn": ("Fn",), "FnMut": ("Fn", "FnMut"),
                           "FnOnce": ("Fn", "FnMut", "FnOnce")}
                kinds = allowed[bound.split("(", 1)[0]]
                want = fn_bound_type(bound)
                return any(is_fn_bound(b) and b.split("(", 1)[0] in kinds
                           and self.infer.unify(want, fn_bound_type(b), coerce_never=False)
                           for b in bs)
            if bound in bs:
                return True
            return bound in self._expanded_bounds(bs, ty)
        if bound == "Default":
            try:
                default_for(self, ty, None)
                return True
            except CompileError:
                return False
        if type_head(bound)[0] in self.traits:
            return self._satisfies_impl_bound(ty, bound)
        if is_fn_bound(bound):
            bf = fn_type_parts(fn_bound_type(bound))
            af = fn_type_parts(ty) if ty.startswith("fn(") else None
            if bf is None or af is None:
                return False
            ba, br = bf
            aa, ar = af
            return (len(ba) == len(aa)
                    and all(compat(x, y) for x, y in zip(ba, aa))
                    and compat(br, ar))
        return False

    def _slice_as_ref(self, ty, bound):
        """Borrowed slice conversion preserves its element type through AsRef."""
        expected = slice_elem(type_head(bound)[1][0])
        inner = _ir.strip_all_refs(ty)
        if inner in self.cur_tbounds:
            return any(self.unify_ty(b, bound) for b in self.cur_tbounds[inner] if b.startswith("AsRef<["))
        array = array_parts(inner)
        actual = slice_elem(inner) or _ir.unwrap_generic(inner, "Vec") or (array[0] if array else None)
        if inner in ("str", "String"):
            actual = "u8"
        return bool(actual and expected and self.unify_ty(expected, actual))

    def _satisfies_impl_bound(self, ty, bound):
        # Method lookup has already adjusted the receiver. A by-value generic
        # parameter keeps its exact reference type for trait obligations.
        if _ir.is_ref(ty):
            return False
        head, _ = type_head(ty)
        trait, _ = type_head(bound)
        if head not in self.trait_impls.get(trait, {}):
            return False
        match = self._trait_resolver().match_impl(bound, ty)
        if match is None:
            return False
        rec, env = match
        # Recursive conditional implementations must not prove themselves.
        active = self.__dict__.setdefault("_active_trait_goals", set())
        goal = (ty, bound)
        if goal in active or len(active) >= 64:
            return False
        active.add(goal)
        try:
            for tp in rec.tparams:
                if tp.name not in env:
                    continue
                if not all(self.satisfies_bound(env[tp.name], self._subst_bound(b, env)) for b in tp.bounds):
                    return False
                try:
                    self._check_equalities(tp, env, None)
                    self._check_predicates(tp, rec.tparams, env, None)
                except CompileError:
                    return False
            return True
        finally:
            active.remove(goal)

    def _required_item(self, ty, trait, span):
        if trait == "Iterator":
            if not (self._bound_item(ty, iterator=True) or self._unwrap_iter_elem(ty)
                    or type_head(ty)[0] in self.iter_items
                    or (_ir.is_mut_ref(ty) and self._unwrap_iter_elem(base(ty)))):
                raise CompileError(f"`{ty}` is not an iterator", code="E0277", span=span)
        return self._into_item(ty, span)

    def _same_item(self, actual, expected):
        return ((actual, expected) in (("str", "&str"), ("&str", "str"))
                or self.unify_ty(actual, expected))

    def check_tp_bounds(self, tparams, tmap, span):
        """Enforce `T: Bound` for each type parameter bound by `tmap`."""
        for tp in tparams:
            if tp.name not in tmap:
                continue
            ty = tmap[tp.name]
            self._check_equalities(tp, tmap, span)
            self._check_predicates(tp, tparams, tmap, span)
            for b in tp.bounds:
                b = self.resolve_ty(self._subst_bound(b, tmap))
                if unknown(b):
                    continue  # rechecked after inference in _finish_generic_calls
                if not self.satisfies_bound(ty, b):
                    raise CompileError(
                        f"the trait bound `{ty}: {b}` is not satisfied",
                        code="E0277", span=span,
                        labels=[Label(span, f"`{ty}` does not implement `{b}` in this compiler", True)],
                        note=f"required by type parameter `{tp.name}: {b}`")

    def _subst_bound(self, b, tmap):
        if is_fn_bound(b):
            parts = fn_type_parts(fn_bound_type(b))
            if parts is not None:
                args, ret = parts
                args = [self.resolve_ty(subst_type(x, tmap)) for x in args]
                ret = self.resolve_ty(subst_type(ret, tmap))
                head = b[:b.index("(")]
                return head + "(" + ",".join(args) + ")->" + ret
        return subst_type(b, tmap) if "<" in b else b

    def check_type_bounds(self, name, args, span):
        tps = self.struct_tparams.get(name) or self.enum_tparams.get(name) or []
        if not tps or not args or len(tps) != len(args):
            return
        env = {tp.name: a for tp, a in zip(tps, args)}
        for tp, a in zip(tps, args):
            self._check_equalities(tp, env, span)
            self._check_predicates(tp, tps, env, span)
            for b in tp.bounds:
                b = self._subst_bound(b, env)
                if not self.satisfies_bound(a, b):
                    raise CompileError(
                        f"the trait bound `{base(a)}: {b}` is not satisfied",
                        code="E0277", span=span,
                        labels=[Label(span, f"`{base(a)}` does not implement `{b}` in this compiler", True)],
                        note=f"required by type parameter `{tp.name}: {b}` of `{name}`")
