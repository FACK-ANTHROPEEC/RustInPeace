"""Pattern checking shared by let / for / match / if-let / while-let."""
from . import ast_nodes as A
from .diagnostics import CompileError, Label
from .checker_types import (array_parts, base, compat, int_spec, is_int, slice_elem, subst_type,
                            tuple_elems, type_head, unknown)
from .places import place_of
from .pattern_ir import SliceLayout
from . import types as _ir


class PatternMixin:
    def _assignment_hint(self, pattern, destinations):
        """Inspect types without reading a place or executing its index."""
        def place_type(node):
            if isinstance(node, A.Ident):
                var = self.lookup(node.name)
                if var is not None:
                    ty = self.resolve_ty(var.type)
                    return None if unknown(ty) else ty
            if isinstance(node, A.Unary) and node.op == "*":
                ty = place_type(node.expr)
                if ty and _ir.is_ref(ty):
                    return base(ty)
            if isinstance(node, (A.Field, A.Index)):
                ty = place_type(node.recv)
                if ty and isinstance(node, A.Field):
                    return self._check_field(node, receiver_type=ty)
                if ty:
                    ty = base(ty)
                    parts = array_parts(ty)
                    return parts[0] if parts else (slice_elem(ty) or _ir.unwrap_generic(ty, "Vec"))
            return None

        def hint(p):
            if isinstance(p, A.PatIdent):
                return place_type(destinations[p.name])
            if isinstance(p, A.PatSlice):
                elem = next((t for t in map(hint, p.items) if t), None)
                if elem:
                    return f"[{elem}]" if p.rest_index is not None else f"[{elem};{len(p.items)}]"
            elif isinstance(p, A.PatTuple):
                items = [hint(child) for child in p.items]
                if any(items):
                    return _ir.compact_tuple(t or "_" for t in items)
            return None

        return hint(pattern)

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

    def _move_pattern(self, pat, expr, ty, path=()):
        """Transfer only the projected places bound by a destructuring pattern."""
        if isinstance(pat, A.PatIdent):
            pat.loan_path = path
        if _ir.is_ref(ty):
            # Explicit reference patterns strip a layer. Structural patterns
            # do so implicitly, borrowing the fields instead of moving them.
            if isinstance(pat, (A.PatRef, A.PatTuple, A.PatPath)):
                target = A.Unary("*", expr, span=pat.span)
                target.ty = base(ty)
                sub = pat.sub if isinstance(pat, A.PatRef) else pat
                return self._move_pattern(sub, target, target.ty, path)
            if not isinstance(pat, A.PatOr) and not getattr(pat, "borrow_mode", ""):
                return
        place = place_of(expr)
        if isinstance(pat, A.PatIdent) and getattr(pat, "borrow_mode", ""):
            # A scalar or tuple root has no writable Python field. Keep its
            # storage when lowering this scrutinee, including a temporary.
            root = expr
            while isinstance(root, A.Field):
                root.pattern_address = True
                root = root.recv
            mutable = pat.borrow_mode == "&mut "
            if mutable:
                root.pattern_address = True
                if _ir.is_ref(ty):
                    # Borrow the slot holding the reference, not its target.
                    expr.pattern_reference_slot = True
                if (isinstance(root, A.Unary) and root.op == "*"
                        and _ir.is_ref(root.expr.ty) and not _ir.is_mut_ref(root.expr.ty)):
                    self._shared_ref_mut_error(place.root if place else "value", pat.span)
            root.pattern_borrow = True
            if place is not None:
                borrow = self.borrow_mut if mutable else self.borrow_shared
                through = (isinstance(root, A.Unary) and root.op == "*"
                           or (root is not expr and _ir.is_ref(getattr(root, "ty", ""))))
                pat.pattern_loan = borrow(place.root, pat.span, path=place.path, through_ref=through)
            return
        if isinstance(pat, A.PatOr):
            # Each alternative binds the same names and types. A loan may
            # originate in any alternative, so merge their ownership facts.
            entry = self.snapshot_moved()
            exits = []
            for alt in pat.alts:
                entry.restore(self)
                self._move_pattern(alt, expr, ty, path)
                exits.append(self.snapshot_moved())
            entry.join(*exits).restore(self)
            return
        if isinstance(pat, A.PatSlice):
            # Only structural matching proves that these projections are
            # disjoint. An ordinary computed index overlaps all of them.
            for child, index in zip(pat.items, pat.layout.projections()):
                key = "[..]" if index is None else f"[{index}]"
                field = A.Field(expr, key, span=child.span)
                field.ty = pat.layout.projected_type(index)
                self._move_pattern(child, field, field.ty, path + (key,))
            return
        if isinstance(pat, A.PatTuple):
            for i, (child, field_ty) in enumerate(zip(pat.items, tuple_elems(ty))):
                field = A.Field(expr, str(i), span=child.span)
                field.ty = field_ty
                self._move_pattern(child, field, field_ty, path + (str(i),))
            return
        if isinstance(pat, A.PatPath) and pat.sub:
            fields = getattr(pat, "struct_fields", None)
            if fields is None:
                fields = [(str(i), child.matched_ty) for i, child in enumerate(pat.sub)]
            for child, (key, field_ty) in zip(pat.sub, fields):
                field = A.Field(expr, key, span=child.span)
                field.ty = field_ty
                self._move_pattern(child, field, field_ty, path + (key,))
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

    def _direct_bindings(self, pat):
        """Bindings in one reference layer. Nested PatRef checks its own layer."""
        if isinstance(pat, (A.PatIdent, A.PatAt)):
            if not getattr(pat, "unit_constructor", False):
                yield pat
            sub = pat.sub if isinstance(pat, A.PatAt) else pat.subpat
            if sub is not None:
                yield from self._direct_bindings(sub)
        elif isinstance(pat, (A.PatOr, A.PatPath, A.PatTuple)):
            children = (pat.alts if isinstance(pat, A.PatOr) else
                        pat.items if isinstance(pat, A.PatTuple) else pat.sub)
            for child in children:
                yield from self._direct_bindings(child)

    def _pat_moves(self, pat):
        """Does this pattern bind a value by move (so matching moves the scrutinee)?"""
        return any(not binding.borrow_mode and not self.type_is_copy(self.resolve_ty(binding.bound_ty))
                   for binding in self._direct_bindings(pat))

    def _check_borrowed_pattern(self, pat):
        if not pat.mutable:
            for binding in self._direct_bindings(pat.sub):
                if binding.borrow_mode == "&mut ":
                    self._shared_ref_mut_error(binding.name, binding.span)
        if self._pat_moves(pat.sub):
            raise CompileError("cannot move out of a borrowed value in a pattern",
                               code="E0507", span=pat.span,
                               help="borrow the payload with a `ref` binding")

    def _check_pattern(self, pat, st, ref_mode=""):
        """Returns (refutable, coverage_keys). Binds variables into self.scopes[-1].
        Matches through references with Rust-like match ergonomics: a plain
        pattern matched against `&T` / `&mut T` auto-derefs and binds variables
        as `&T` / `&mut T`."""
        pat.matched_ty = st
        # A simple binding captures the matched type as-is. For instance
        # `Some(x)` on `&mut Option<&mut T>` binds x as `&mut &mut T`.
        plain_binding = isinstance(pat, A.PatIdent) and pat.name not in self.unit_structs
        if not isinstance(pat, A.PatRef) and not plain_binding:
            if _ir.is_mut_ref(st):
                if ref_mode == "":
                    ref_mode = "&mut "
                st = base(st)
            elif _ir.is_ref(st):
                if ref_mode == "":
                    ref_mode = "&"
                st = base(st)
        if isinstance(pat, A.PatRef):
            if not _ir.is_ref(st) or pat.mutable != _ir.is_mut_ref(st):
                self.type_mismatch(st, "&mut _" if pat.mutable else "&_", pat.span)
            result = self._check_pattern(pat.sub, _ir.strip_ref_once(st), ref_mode="")
            if not self.unsafe_depth:
                # Iterator predicates can constrain the element type inside
                # the closure body, after the parameter pattern was checked.
                if unknown(st):
                    self.pending_ref_patterns.append(pat)
                else:
                    self._check_borrowed_pattern(pat)
            return result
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
            pat.borrow_mode = ("&mut " if is_mut else "&") if is_ref else ref_mode
            bty = pat.borrow_mode + st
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
            pat.borrow_mode = ref_mode
            pat.bound_ty = bty
            r, keys = self._check_pattern(pat.sub, st, ref_mode)
            self._bind_pattern_var(pat, bty)
            return r, keys
        if isinstance(pat, A.PatSlice):
            array = array_parts(st)
            elem, width = array if array is not None else (slice_elem(st), None)
            if elem is None:
                raise CompileError(f"expected an array or slice, found `{st}`",
                                   code="E0529", span=pat.span)
            layout = pat.layout = SliceLayout.build(pat, elem, width)
            refutable = width is None and (not layout.has_rest or layout.minimum != 0)
            for child, index in zip(pat.items, layout.projections()):
                if (index is None and width is None and not ref_mode
                        and isinstance(child, A.PatIdent) and not child.is_ref):
                    raise CompileError("a slice rest binding requires a reference",
                                       span=child.span, help="use `ref name @ ..`")
                test, _ = self._check_pattern(child, layout.projected_type(index), ref_mode)
                refutable |= test
            return refutable, []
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
        if isinstance(pat, A.PatRange):
            for endpoint in (pat.start, pat.end):
                if endpoint is not None:
                    self._check_pattern(endpoint, st)
            if not pat.start and pat.end and not pat.inclusive:
                spec = int_spec(base(st))
                minimum = (-(1 << (spec[0] - 1)) if spec[1] else 0) if spec else chr(0)
                if pat.end.value == minimum:
                    raise CompileError("exclusive upper bound cannot be the minimum value",
                                       code="E0579", span=pat.span)
            if pat.start and pat.end:
                a, b = pat.start.value, pat.end.value
                if type(a) is not type(b) or a > b or (a == b and not pat.inclusive):
                    raise CompileError("empty pattern range", code="E0030", span=pat.span)
            return True, []
        if isinstance(pat, A.PatLit):
            if pat.kind == "int":
                bt = base(st)
                suffix = getattr(pat, "suffix", "")
                if suffix and bt != suffix:
                    self.type_mismatch(suffix, bt, pat.span)
                self._check_int_range(pat.value, bt, pat.span)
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
                    return len(variants) > 1, [vn]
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
                refutable = len(variants) > 1
                for sub, ft in zip(pat.sub, fts):
                    test, _ = self._check_pattern(sub, subst_type(ft, subst), ref_mode)
                    refutable |= test
                return refutable, [vn]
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
