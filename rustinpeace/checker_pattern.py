"""Pattern checking shared by let / for / match / if-let / while-let."""
from . import ast_nodes as A
from .diagnostics import CompileError, Label
from .checker_types import base, compat, is_int, subst_type, tuple_elems, type_head
from .places import place_of
from . import types as _ir


class PatternMixin:
    def _bind_pattern_var(self, pat, ty, mutable=False):
        name = pat.name
        if name in self.scopes[-1]:
            raise CompileError(f"identifier `{name}` is bound more than once in the same pattern",
                               code="E0416", span=pat.span)
        var = self.bind_var(name, ty, mutable, pat.span)
        var.declaration = pat
        self.scopes[-1][name] = var

    def _pattern_bindings(self, pattern, ty):
        """Type the pattern without shadowing the place being matched."""
        bindings = {}
        self.scopes.append(bindings)
        try:
            refutable, _ = self._check_pattern(pattern, ty)
        finally:
            self.scopes.pop()
        return refutable, bindings

    def _move_pattern(self, pat, expr, ty):
        """Transfer only the projected places bound by a destructuring pattern."""
        if _ir.is_ref(ty):
            return
        place = place_of(expr)
        if isinstance(pat, A.PatIdent) and pat.is_ref:
            # A scalar or tuple root has no writable Python field. Keep its
            # storage when lowering this scrutinee, including a temporary.
            root = expr
            while isinstance(root, A.Field):
                root.pattern_address = True
                root = root.recv
            if pat.is_mut:
                root.pattern_address = True
            root.pattern_borrow = True
            if place is not None:
                borrow = self.borrow_mut if pat.is_mut else self.borrow_shared
                through = (isinstance(root, A.Unary) and root.op == "*"
                           or _ir.is_ref(getattr(root, "ty", "")))
                pat.pattern_loan = borrow(place.root, pat.span, path=place.path, through_ref=through)
            return
        if isinstance(pat, A.PatOr):
            # Each alternative binds the same names and types. A loan may
            # originate in any alternative, so merge their ownership facts.
            entry = self.snapshot_moved()
            exits = []
            for alt in pat.alts:
                entry.restore(self)
                self._move_pattern(alt, expr, ty)
                exits.append(self.snapshot_moved())
            entry.join(*exits).restore(self)
            return
        if isinstance(pat, A.PatTuple):
            for i, (child, field_ty) in enumerate(zip(pat.items, tuple_elems(ty))):
                field = A.Field(expr, str(i), span=child.span)
                field.ty = field_ty
                self._move_pattern(child, field, field_ty)
            return
        if isinstance(pat, A.PatPath) and pat.sub:
            fields = getattr(pat, "struct_fields", None)
            if fields is None:
                fields = [(str(i), child.matched_ty) for i, child in enumerate(pat.sub)]
            for child, (key, field_ty) in zip(pat.sub, fields):
                field = A.Field(expr, key, span=child.span)
                field.ty = field_ty
                self._move_pattern(child, field, field_ty)
            return
        if not self._pat_moves(pat):
            return
        self.move_if_needed(expr)
        if place is not None:
            var = self.lookup(place.root)
            if var is not None and hasattr(var, "declaration"):
                var.declaration.pattern_source = True

    def _check_match_binding(self, pat, expr, ty):
        _, bindings = self._pattern_bindings(pat, ty)
        self._move_pattern(pat, expr, ty)
        self.scopes[-1].update(bindings)
        self._store_pattern_loans(bindings, expr)

    def _pat_moves(self, pat):
        """Does this pattern bind a value by move (so matching moves the scrutinee)?"""
        if isinstance(pat, A.PatRef):
            return False        # matching through a reference does not move
        if isinstance(pat, A.PatIdent):
            if getattr(pat, "unit_constructor", False):
                return False
            ty = getattr(pat, "bound_ty", None)
            return not pat.is_ref and (not ty or not self.type_is_copy(ty))
        if isinstance(pat, A.PatAt):
            return True
        if isinstance(pat, A.PatOr):
            return any(self._pat_moves(p) for p in pat.alts)
        if isinstance(pat, A.PatPath):
            return any(self._pat_moves(p) for p in pat.sub)
        if isinstance(pat, A.PatTuple):
            return any(self._pat_moves(p) for p in pat.items)
        return False

    def _check_pattern(self, pat, st, ref_mode=""):
        """Returns (refutable, coverage_keys). Binds variables into self.scopes[-1].
        Matches through references with Rust-like match ergonomics: a plain
        pattern matched against `&T` / `&mut T` auto-derefs and binds variables
        as `&T` / `&mut T`."""
        pat.matched_ty = st
        if not isinstance(pat, A.PatRef):
            if _ir.is_mut_ref(st):
                if ref_mode == "":
                    ref_mode = "&mut "
                st = base(st)
            elif _ir.is_ref(st):
                if ref_mode == "":
                    ref_mode = "&"
                st = base(st)
        if isinstance(pat, A.PatRef):
            if not _ir.is_ref(st) or (pat.mutable and not _ir.is_mut_ref(st)):
                self.type_mismatch(st, "&mut _" if pat.mutable else "&_", pat.span)
            return self._check_pattern(pat.sub, _ir.strip_ref_once(st), ref_mode="")
        if isinstance(pat, A.PatWild):
            return False, []
        if isinstance(pat, A.PatIdent):
            if pat.name in self.unit_structs and not pat.is_ref and not pat.is_mut:
                if st != pat.name:
                    self.type_mismatch(st, pat.name, pat.span)
                pat.unit_constructor = True
                return False, []
            is_ref = getattr(pat, "is_ref", False)
            is_mut = getattr(pat, "is_mut", False)
            if is_ref and is_mut and ref_mode == "&":
                self._shared_ref_mut_error(pat.name, pat.span)
            if is_ref:
                bty = ("&mut " if is_mut else "&") + base(st)
            else:
                bty = ref_mode + st if ref_mode else st
            pat.bound_ty = bty
            subpat = getattr(pat, "subpat", None)
            if subpat is not None:
                r, keys = self._check_pattern(subpat, st, ref_mode)
                self._bind_pattern_var(pat, bty, is_mut and not is_ref)
                return r, keys
            self._bind_pattern_var(pat, bty, is_mut and not is_ref)
            return False, []
        if isinstance(pat, A.PatAt):
            bty = ref_mode + st if ref_mode else st
            pat.bound_ty = bty
            r, keys = self._check_pattern(pat.sub, st, ref_mode)
            self._bind_pattern_var(pat, bty)
            return r, keys
        if isinstance(pat, A.PatTuple):
            bt = base(st)
            if not (bt.startswith("(") and bt.endswith(")")):
                self.type_mismatch("(..)", bt, pat.span)
            elems = tuple_elems(bt) if bt != "()" else []
            if len(elems) != len(pat.items):
                raise CompileError(
                    f"this pattern has {len(pat.items)} field{'s' if len(pat.items) != 1 else ''}, "
                    f"but the matching tuple has {len(elems)} field{'s' if len(elems) != 1 else ''}",
                    code="E0023", span=pat.span)
            refut = False
            keys = []
            for sub, et in zip(pat.items, elems):
                r, k = self._check_pattern(sub, et, ref_mode)
                refut = refut or r
                keys.extend(k)
            return refut, (keys if refut else [])
        if isinstance(pat, A.PatOr):
            results = []
            for alt in pat.alts:
                sub = {}
                self.scopes.append(sub)
                try:
                    r, k = self._check_pattern(alt, st, ref_mode)
                finally:
                    self.scopes.pop()
                for binding in sub.values():
                    self.fn_vars.pop(id(binding), None)
                results.append((r, k, sub))
            first = results[0][2]
            for r, k, sub in results[1:]:
                if set(sub) != set(first):
                    raise CompileError(
                        "all alternatives of an or-pattern must bind the same variables",
                        code="E0408", span=pat.span,
                        labels=[Label(pat.span, "variable bindings differ between alternatives", True)],
                        note=f"alternative binds {sorted(sub) or 'nothing'}, expected {sorted(first) or 'nothing'}")
                for n in sub:
                    if not (compat(first[n].type, sub[n].type) or compat(sub[n].type, first[n].type)):
                        self.type_mismatch(first[n].type, base(sub[n].type), pat.span)
            for n, v in first.items():
                var = self.bind_var(n, v.type, v.mutable, pat.span)
                var.declaration = v.declaration
                var.alternatives = [sub[n].declaration for _, _, sub in results]
                self.scopes[-1][n] = var
            refut = all(r for r, _, _ in results)
            keys = []
            for _, k, _ in results:
                keys.extend(k)
            return refut, keys
        if isinstance(pat, A.PatLit):
            if pat.kind == "int":
                bt = base(st)
                if getattr(pat, "byte", False) and bt != "u8":
                    self.type_mismatch("u8", bt, pat.span)
                if not (is_int(bt) or compat("i64", st)):
                    self.type_mismatch("i64", bt, pat.span)
            else:
                exp = {"str": "str", "char": "char", "bool": "bool"}[pat.kind]
                if not compat(exp, st):
                    self.type_mismatch(exp, base(st), pat.span)
            if pat.kind == "bool":
                return True, ["true" if pat.value else "false"]
            return True, [("lit", pat.kind, pat.value)]
        if isinstance(pat, A.PatPath):
            parts = pat.parts
            if parts[0] == "Self" and self.fn_info and self.fn_info.target:
                parts[0] = self.fn_info.target
            if tuple(parts) in (("Option", "None"), ("Option", "Some"), ("Result", "Ok"), ("Result", "Err")):
                parts[:] = parts[1:]
            if pat.field_names is not None:
                return self._check_record_pattern(pat, st, ref_mode)
            if parts == ["None"]:
                if _ir.unwrap_generic_args(st, "Option") is None:
                    self.type_mismatch("Option<_>", base(st), pat.span)
                if pat.sub:
                    raise CompileError("`None` takes no fields", span=pat.span)
                return True, ["None"]
            if parts == ["Some"]:
                opt_inner = _ir.unwrap_generic(st, "Option")
                if opt_inner is None:
                    self.type_mismatch("Option<_>", base(st), pat.span)
                if len(pat.sub) != 1:
                    raise CompileError("`Some` takes 1 field", code="E0023", span=pat.span)
                self._check_pattern(pat.sub[0], opt_inner, ref_mode)
                return True, ["Some"]
            if parts == ["Ok"]:
                res_args = _ir.unwrap_generic_args(st, "Result")
                if res_args is None or len(res_args) < 2:
                    self.type_mismatch("Result<_,_>", base(st), pat.span)
                if len(pat.sub) != 1:
                    raise CompileError("`Ok` takes 1 field", code="E0023", span=pat.span)
                self._check_pattern(pat.sub[0], res_args[0], ref_mode)
                return True, ["Ok"]
            if parts == ["Err"]:
                res_args = _ir.unwrap_generic_args(st, "Result")
                if res_args is None or len(res_args) < 2:
                    self.type_mismatch("Result<_,_>", base(st), pat.span)
                if len(pat.sub) != 1:
                    raise CompileError("`Err` takes 1 field", code="E0023", span=pat.span)
                self._check_pattern(pat.sub[0], res_args[1], ref_mode)
                return True, ["Err"]
            if len(parts) == 1 and (self.tuple_structs.get(parts[0]) or parts[0] in self.unit_structs):
                head, args = type_head(st)
                if head != parts[0]:
                    self.type_mismatch(st, parts[0], pat.span)
                fields = self.structs[head]
                if len(pat.sub) != len(fields):
                    raise CompileError(
                        f"this pattern has {len(pat.sub)} fields, but `{head}` has {len(fields)}",
                        code="E0023", span=pat.span)
                params = self.struct_tparams.get(head) or []
                subst = {p.name: t for p, t in zip(params, args or [])}
                refutable = False
                pat.struct_fields = [(k, subst_type(t, subst)) for k, t in fields]
                for sub, (_, ty) in zip(pat.sub, fields):
                    r, _ = self._check_pattern(sub, subst_type(ty, subst), ref_mode)
                    refutable |= r
                return refutable, []
            if len(parts) == 2 and parts[0] in self.enums:
                st_head, st_args = type_head(st)
                if st_head != parts[0]:
                    self.type_mismatch(st, parts[0], pat.span)
                variants = self.enums[parts[0]]
                vn = parts[1]
                if vn not in variants:
                    raise CompileError(
                        f"no variant named `{vn}` found for enum `{parts[0]}`", code="E0599", span=pat.span)
                fts = variants[vn]
                if fts is None:
                    if pat.sub:
                        raise CompileError(
                            f"variant `{parts[0]}::{vn}` has no fields", code="E0023", span=pat.span)
                    return True, [vn]
                if len(pat.sub) != len(fts):
                    raise CompileError(
                        f"this pattern has {len(pat.sub)} field{'s' if len(pat.sub) != 1 else ''}, "
                        f"but variant `{parts[0]}::{vn}` has {len(fts)} field{'s' if len(fts) != 1 else ''}",
                        code="E0023", span=pat.span)
                decl_tps = self.enum_tparams.get(parts[0]) or []
                subst = {}
                if decl_tps:
                    sargs = st_args if st_args is not None else ["?" for _ in decl_tps]
                    if len(sargs) == len(decl_tps):
                        subst = {tp.name: a for tp, a in zip(decl_tps, sargs)}
                for sub, ft in zip(pat.sub, fts):
                    self._check_pattern(sub, subst_type(ft, subst), ref_mode)
                return True, [vn]
            raise CompileError(
                f"cannot find path `{'::'.join(parts)}` in this scope", code="E0433", span=pat.span)
        raise CompileError(f"unsupported pattern: {type(pat).__name__}", span=getattr(pat, "span", None))

    def _check_record_pattern(self, pat, st, ref_mode):
        """Keep source-order bindings and declaration-order coverage distinct."""
        owner = pat.parts[0]
        head, args = type_head(st)
        variant = tuple(pat.parts)
        if variant in self.variant_fields:
            labels = self.variant_fields[variant]
            fields = list(zip(labels, self.enums[owner][pat.parts[1]]))
            params = self.enum_tparams[owner]
            slots = {name: f"f{i}" for i, name in enumerate(labels)}
            is_variant = True
        elif len(pat.parts) == 1 and owner in self.structs:
            fields = self.structs[owner]
            params = self.struct_tparams[owner]
            slots = {name: name for name, _ in fields}
            is_variant = False
        else:
            raise CompileError(f"cannot find struct or variant `{'::'.join(pat.parts)}`",
                               code="E0422", span=pat.span)
        if head != owner:
            self.type_mismatch(st, owner, pat.span)
        mapping = {tp.name: a for tp, a in zip(params, args or [])}
        types = {k: subst_type(t, mapping) for k, t in fields}
        seen = {}
        pat.field_slots = []
        subfields = []
        refutable = is_variant and len(self.enums[owner]) > 1
        for name, sub in zip(pat.field_names, pat.sub):
            if name in seen:
                raise CompileError(f"field `{name}` bound multiple times in the pattern",
                                   code="E0025", span=sub.span)
            if name not in types:
                raise CompileError(f"`{owner}` does not have a field named `{name}`",
                                   code="E0026", span=sub.span)
            if not is_variant and not self._field_visible(owner, name):
                raise CompileError(f"field `{name}` of struct `{owner}` is private",
                                   code="E0451", span=sub.span)
            seen[name] = sub
            pat.field_slots.append(slots[name])
            subfields.append((name, types[name]))
            test, _ = self._check_pattern(sub, types[name], ref_mode)
            refutable |= test
        missing = [k for k, _ in fields if k not in seen]
        if missing and not pat.rest:
            names = ", ".join(f"`{key}`" for key in missing)
            raise CompileError(f"pattern does not mention field {names}", code="E0027",
                               span=pat.span, help="bind the missing fields or ignore them with `..`")
        pat.struct_fields = subfields
        pat.coverage_fields = [seen.get(key, A.PatWild()) for key, _ in fields]
        return refutable, [pat.parts[-1]] if is_variant else []
