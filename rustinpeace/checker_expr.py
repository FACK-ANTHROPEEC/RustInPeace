"""Expression checking: operators, indexing, fields, struct literals, closures,
adapters, macros, match/if/try and assignment."""
from . import ast_nodes as A
from .call_constraints import applied_type, variant_signature
from .types import compact_tuple
from .numeric import cast_literal_hint
from . import types as _ir
from .formatting import plan_format
from .const_eval import primitive_constant
from .places import names_in, place_of
from .pattern_ir import scalar_columns, slice_columns
from .diagnostics import CompileError, Label, name_hint
from .checker_types import (
    Var, array_parts, base, compat, fn_bound_type, fn_type_parts, is_fn_bound, int_spec, is_float, is_fn_type, is_infer_var,
    is_int, is_numeric, is_tuple, slice_elem, split_args,
    subst_type, tuple_elems, type_head, unknown,
)
from .types import is_mut_ref, is_ref, strip_ref_once, unwrap_generic, unwrap_generic_args, visible_from


class ExprMixin:
    def check_expr(self, e, hint=None, *, access="read"):
        t = self.resolve_ty(self._check_expr(e, hint))
        e.ty = t
        if isinstance(e, (A.Ident, A.Field, A.Index)) or (isinstance(e, A.Unary) and e.op == "*"):
            self.read_place(e, access)
        self._remember_loans(e, t)
        return t

    def _check_expr(self, e, hint=None):
        if isinstance(e, (A.Break, A.Continue)):
            return self.check_loop_jump(e)
        if isinstance(e, A.Loop):
            return self.check_loop(e, hint)
        if isinstance(e, A.Return):
            self.check_return(e)
            return "!"
        if isinstance(e, A.IntLit):
            ty = self._int_lit_type(e, hint)
            self._check_int_range(e.value, ty, e.span)
            return ty
        if isinstance(e, A.FloatLit):
            suf = getattr(e, "suffix", "")
            if suf and is_float(suf):
                return suf
            if hint is not None:
                hb = base(hint)
                if is_float(hb):
                    return hb
            return "f64"
        if isinstance(e, A.ByteStrLit):
            return f"&[u8;{len(e.value)}]"
        if isinstance(e, A.StrLit):
            return "str"
        if isinstance(e, A.CharLit):
            return "char"
        if isinstance(e, A.BoolLit):
            return "bool"
        if isinstance(e, A.Ident):
            return self._check_ident(e, hint=hint)
        if isinstance(e, A.Path):
            constant = primitive_constant(e.parts)
            if constant is not None:
                e.constant = constant.data
                return constant.ty
            return self._check_path(e, hint)
        if isinstance(e, A.Unary):
            return self._check_unary(e, hint)
        if isinstance(e, A.Cast):
            return self._check_cast(e)
        if isinstance(e, A.Binary):
            return self._check_binary(e, hint)
        if isinstance(e, A.Call):
            return self._check_call(e, hint)
        if isinstance(e, A.MethodCall):
            return self._check_method(e, hint=hint)
        if isinstance(e, A.Field):
            return self._check_field(e)
        if isinstance(e, A.Index):
            return self._check_index(e, hint=hint)
        if isinstance(e, A.Macro):
            return self._check_macro(e, hint=hint)
        if isinstance(e, A.WriteMacro):
            return self._check_write_macro(e)
        if isinstance(e, A.StructLit):
            return self._check_struct_lit(e, hint)
        if isinstance(e, A.IfExpr):
            return self._check_if(e, hint=hint)
        if isinstance(e, A.IfLetExpr):
            return self._check_if_let(e, hint=hint)
        if isinstance(e, A.BlockExpr):
            if not getattr(e, "unsafe", False):
                return self.check_block(e.block, tail_hint=hint, as_expr=True)
            if self._lint_level("unsafe_code", default="allow") != "allow":
                self.warn("unsafe_code", "usage of an unsafe block", e.span)
            self.unsafe_depth += 1
            try:
                return self.check_block(e.block, tail_hint=hint, as_expr=True)
            finally:
                self.unsafe_depth -= 1
        if isinstance(e, A.TryExpr):
            return self._check_try(e)
        if isinstance(e, A.TupleLit):
            return self._check_tuple(e, hint=hint)
        if isinstance(e, A.ArrayLit):
            return self._check_array(e, hint)
        if isinstance(e, A.MatchExpr):
            return self._check_match(e, hint=hint)
        if isinstance(e, A.Closure):
            return self._check_closure(e, hint=hint)
        if isinstance(e, A.Assign):
            return self._check_assign(e)
        if isinstance(e, A.Range):
            st = et = None
            if e.start is not None:
                st = base(self.check_expr(e.start))
                if not is_int(st):
                    self.type_mismatch("i64", st, e.start.span)
            if e.end is not None:
                et = base(self.check_expr(e.end, hint=st if (st and is_int(st)) else None))
                if not is_int(et):
                    self.type_mismatch("i64", et, e.end.span)
            start_unsuffixed = isinstance(e.start, A.IntLit) and not getattr(e.start, "suffix", "")
            end_unsuffixed = e.end is None or (isinstance(e.end, A.IntLit) and not getattr(e.end, "suffix", ""))
            if start_unsuffixed and end_unsuffixed and e.end is None:
                # An unbounded range can still acquire its integer width
                # through a consumer. Fall back just like a literal in Box.
                elem = self.fresh_infer()
                self.literal_defaults.append((elem, e.start, self.DEFAULT_INT))
                return f"Iter<{elem}>"
            rng_elem = st if (st and is_int(st) and (not isinstance(e.start, A.IntLit) or et is None)) else (et or self.DEFAULT_INT)
            return f"Iter<{rng_elem}>"
        raise CompileError(f"unsupported expression: {type(e).__name__}", span=getattr(e, "span", None))

    DEFAULT_INT = "i32"

    def _int_lit_type(self, e, hint):
        suf = getattr(e, "suffix", "")
        if suf and is_int(suf):
            return suf
        if hint is not None:
            hb = base(hint)
            if is_int(hb):
                return hb
        return self.DEFAULT_INT

    def _check_int_range(self, value, ty, span):
        spec = int_spec(ty)
        if spec is None:
            return
        bits, signed = spec
        if signed:
            lo, hi = -(1 << (bits - 1)), (1 << (bits - 1)) - 1
        else:
            lo, hi = 0, (1 << bits) - 1
        if value < lo or value > hi:
            raise CompileError(
                f"literal out of range for `{ty}`", span=span,
                labels=[Label(span, f"this integer literal is too large for `{ty}`", True)],
                note=f"the `{ty}` range is {lo}..={hi}",
                help="consider a wider integer type or an explicit conversion from a wider literal")

    def _refine_lit_var_hint(self, name, hb):
        """If `name` is an unconstrained int-literal variable and `hb` is a concrete
        integer type, give the variable that type (Rust's integer inference)."""
        iv = getattr(self, "int_lit_vars", None)
        var = self.lookup(name)
        if (iv and name in iv and var is not None and is_int(hb) and is_int(var.type)
                and var.type != hb):
            return self.refine_int_lit_var(name, hb)
        return False

    def _refine_flex_collection(self, name, hb):
        """Refine default-`i32` elements of a flexibly-typed container variable
        (e.g. `let v = vec![1, 2, 3];` later required to be `Vec<i64>`)."""
        var = self.lookup(name)
        if var is None or not getattr(var, "flex_default_int", False):
            return False
        def leaves(t):
            t = base(t)
            head, args = type_head(t)
            if args is None:
                return [t]
            out = []
            for a in args:
                out.extend(leaves(a))
            return out
        src_leaves = leaves(var.type)
        dst_leaves = leaves(hb)
        ints_dst = [x for x in dst_leaves if is_int(x) and x != "i32"]
        if not ints_dst or "i32" not in src_leaves:
            return False
        replacement = ints_dst[0]
        new_t = var.type.replace("i32", replacement) if "i32" in var.type else var.type
        if new_t != var.type:
            var.type = new_t
            var.flex_default_int = False
            return True
        return False

    def _check_ident(self, e, hint=None):
        var = None if e.resolved_item else self.lookup(e.name)
        if var is not None:
            if hasattr(var, "closure_kind"):
                e.closure_kind = var.closure_kind
                e.closure_copy = getattr(var, "closure_copy", True)
            if getattr(var, "has_captures", False):
                e.has_captures = True
            if e.turbofish:
                raise CompileError("type arguments are not allowed on a local variable",
                                   code="E0109", span=e.span)
            if hint is not None and self._refine_lit_var_hint(e.name, base(hint)):
                var = self.lookup(e.name)
            elif hint is not None:
                if self._refine_flex_collection(e.name, base(hint)):
                    var = self.lookup(e.name)
            if hint and unknown(var.type) and not unknown(hint):
                if self.unify_ty(var.type, hint):
                    var.type = self.resolve_ty(var.type)
            var.used = True
            self.require_initialized(e.name, var, e.span)
            if var.moved and not self.unsafe_depth:
                self.moved_use_error(e.name, var, e.span)
            return var.type
        if e.name == "None":
            e.temporary_value = True
            inner, = self._constructor_args("Option", e.turbofish, 1, e.span, hint)
            return f"Option<{inner or self.fresh_infer()}>"
        if e.name in self.consts:
            return self.consts[e.name][0]
        if e.name in self.statics:
            return self.statics[e.name][0]
        if e.name in ("Some", "Ok", "Err"):
            name, params, fields = variant_signature(e.name)
            e.fn_item_kind = "builtin_ctor"
            return self._constructor_item(e, name, params, e.turbofish, fields, hint)
        if e.name == "Self" and self.fn_info and self.fn_info.target in self.unit_structs:
            e.name = self.fn_info.target
        if e.name in self.unit_structs:
            e.unit_constructor = True
            return e.name
        if self.tuple_structs.get(e.name):
            fields = self.structs[e.name]
            ftys = [fty for _, fty in fields]
            e.fn_item_kind = "tuple_struct"
            params = self.struct_tparams.get(e.name, [])
            return self._constructor_item(e, e.name, params, e.turbofish, ftys, hint)
        if e.name in self.fns:
            fn = self.fns[e.name]
            if fn.self_kind is None:
                self.referenced.add(e.name)
                return self._function_item_type(e, fn, hint)
        if e.name in self.aliases:
            raise CompileError(f"expected value, found type alias `{e.name}`", code="E0423", span=e.span)
        if e.name == "self":
            raise CompileError("`self` is only available inside methods", code="E0424", span=e.span)
        raise CompileError(
            f"cannot find value `{e.name}` in this scope", code="E0425",
            span=e.span, labels=[Label(e.span, "not found in this scope", True)],
            help=name_hint(e.name, (n for scope in self.scopes for n in scope)))

    def _check_path(self, e, hint=None):
        parts = e.parts
        if parts == ["std", "ffi", "OsStr", "to_str"]:
            self._type_arguments("to_str", e.turbofish, 0, e.span)
            e.os_str_callback = True
            return "fn(&OsStr)->Option<&str>"
        if len(parts) >= 2 and (parts[-1] == "default" or (
                parts[-1] == "new" and parts[-2] in ("Vec", "VecDeque", "String", "HashMap", "BTreeMap", "HashSet"))):
            # A constructor used as a callback must be called only by the
            # consumer, including lazy paths such as or_insert_with(Vec::new).
            expected = fn_type_parts(hint)[1] if hint and is_fn_type(hint) else None
            call = A.Call(e, [], span=e.span)
            call.ty = self._check_path_call(call, e, [], hint=expected)
            e.constructor = call
            return f"fn()->{call.ty}"
        if parts == ["Option", "None"]:
            inner, = self._constructor_args("Option", self._variant_args(e), 1, e.span, hint)
            return f"Option<{inner or self.fresh_infer()}>"
        if parts[0] == "Self":
            if not self.fn_info or not self.fn_info.target:
                raise CompileError("cannot find `Self` in this scope", code="E0433", span=e.span)
            parts[0] = self.fn_info.target
            hint = self.fn_info.self_type
        if len(parts) == 2 and parts[0] in self.enums:
            variants = self.enums[parts[0]]
            if parts[1] not in variants:
                raise CompileError(
                    f"no variant named `{parts[1]}` found for enum `{parts[0]}`",
                    code="E0599", span=e.span)
            payload = variants[parts[1]]
            decl_tps = self.enum_tparams.get(parts[0]) or []
            explicit = self._variant_args(e)
            if payload is not None:
                e.fn_item_kind = "variant"
                return self._constructor_item(e, parts[0], decl_tps, explicit, payload, hint)
            mapping, _ = self._constructor_constraints(parts[0], decl_tps, explicit,
                                                        e.span, hint, (), ())
            self._check_bindings(e, decl_tps, mapping)
            return applied_type(parts[0], decl_tps, e.type_bindings)
        raise CompileError(
            f"cannot find value `{'::'.join(parts)}` in this scope",
            code="E0425", span=e.span)

    def _check_unary(self, e, hint=None):
        op = e.op
        if op == "-":
            if isinstance(e.expr, A.IntLit) and (
                    not getattr(e.expr, "suffix", "") or is_int(e.expr.suffix)):
                ty = self._int_lit_type(e.expr, hint)
                if not int_spec(ty)[1]:
                    raise CompileError(f"cannot apply unary operator `-` to type `{ty}`",
                                       code="E0600", span=e.span)
                self._check_int_range(-e.expr.value, ty, e.span)
                e.expr.ty = ty
                return ty
            t = base(self.check_expr(e.expr, hint=hint))
            if not is_numeric(t):
                self.type_mismatch("i64", t, e.expr.span)
            if is_int(t):
                bits, signed = int_spec(t)
                if not signed:
                    raise CompileError(f"cannot apply unary operator `-` to type `{t}`",
                                       code="E0600", span=e.span)
                lo, hi = (-(1 << (bits - 1)), (1 << (bits - 1)) - 1) if signed else (0, (1 << bits) - 1)
                v = getattr(e.expr, "value", None) if isinstance(e.expr, A.IntLit) else None
                if v is not None and not (lo <= -v <= hi):
                    raise CompileError(
                        f"literal out of range for `{t}`", span=e.span,
                        labels=[Label(e.span, f"this integer literal is too large for `{t}`", True)])
            return t
        if op == "!":
            t = base(self.check_expr(e.expr, hint=hint))
            if t != "bool" and not is_int(t):
                self.type_mismatch("bool", t, e.expr.span)
            return t
        if op == "*":
            t = self.check_expr(e.expr, access="base")
            if is_ref(t):
                inner = strip_ref_once(t)
                box_inner = unwrap_generic(inner, "Box")
                return box_inner if box_inner is not None else inner
            box_inner = unwrap_generic(t, "Box")
            if box_inner is not None:
                return box_inner
            raise CompileError(f"type `{t}` cannot be dereferenced", code="E0614", span=e.span)
        if op == "&":
            inner = e.expr
            if isinstance(inner, A.Ident) and self.lookup(inner.name) is None:
                # Borrowing a constant, unit constructor or Option::None
                # has no local owner to register in the loan table.
                return "&" + self.check_expr(inner, hint=base(hint) if hint else None, access="borrow")
            if isinstance(inner, A.Ident):
                var = self.lookup(inner.name)
                if var is None:
                    raise CompileError(f"cannot find value `{inner.name}` in this scope",
                                       code="E0425", span=inner.span)
                if hint is not None and is_ref(hint):
                    self._refine_lit_var_hint(inner.name, base(hint))
                    var = self.lookup(inner.name)
                var.used = True
                e.loan = self.borrow_shared(inner.name, e.span)
                inner.ty = var.type
                return "&" + var.type
            target_ty = self.check_expr(inner, hint=base(hint) if hint else None, access="borrow")
            e.loan = self._borrow_place_root(inner, mutable=False, span=e.span)
            return "&" + target_ty
        if op == "&mut":
            inner = e.expr
            if isinstance(inner, A.Ident):
                var = self.lookup(inner.name)
                if var is None:
                    raise CompileError(f"cannot find value `{inner.name}` in this scope",
                                       code="E0425", span=inner.span)
                if hint is not None and is_ref(hint):
                    self._refine_lit_var_hint(inner.name, base(hint))
                    var = self.lookup(inner.name)
                var.used = True
                e.loan = self.borrow_mut(inner.name, e.span)
                inner.ty = var.type
                if (is_mut_ref(var.type) and hint is not None
                        and is_mut_ref(hint)
                        and not is_mut_ref(strip_ref_once(hint))
                        and compat(var.type, hint)):
                    # `&mut r` where `r: &mut T` and `&mut T` is expected: reborrow
                    return var.type
                return "&mut " + var.type
            target_ty = self.check_expr(inner, hint=base(hint) if hint else None, access="borrow")
            self.check_projection_mutability(inner)
            e.loan = self._borrow_place_root(inner, mutable=True, span=e.span)
            return "&mut " + target_ty
        raise CompileError(f"unsupported unary operator `{op}`")

    def _borrow_place_root(self, inner, mutable, span, *, method=False):
        place = place_of(inner)
        if place is None:
            return
        borrow = self.borrow_mut if mutable else self.borrow_shared
        return borrow(place.root, span, path=place.path,
                      through_ref=(method and is_ref(getattr(inner, "ty", ""))) or not isinstance(inner, A.Ident))

    def _check_cast(self, e):
        dst = e.ty
        src = base(self.check_expr(e.expr, hint=cast_literal_hint(e.expr, dst)))
        self.declarations.validate(dst, e.span, set(self.cur_tbounds) | {"Self"})
        if dst == "bool" and src != "bool":
            raise CompileError(
                "cannot cast as `bool`", code="E0054", span=e.span,
                labels=[Label(e.span, f"cannot cast `{src}` as `bool`", True)])
        ok = False
        if dst == "bool":
            ok = src == "bool"
        elif is_float(dst):
            ok = is_numeric(src)
        elif is_int(dst):
            ok = is_numeric(src) or src in ("bool", "char")
            if src in self.enums and all(t is None for t in self.enums[src].values()):
                e.enum_discriminant = True
                ok = True
        elif dst == "char":
            ok = src in ("char", "u8")
            if not ok:
                raise CompileError(
                    f"only `u8` can be cast as `char`, not `{src}`", code="E0604", span=e.span,
                    labels=[Label(e.span, "invalid cast", True)],
                    help="consider using `char::from_u32` instead")
        if not ok:
            raise CompileError(
                f"cannot cast `{src}` as `{dst}`", code="E0605", span=e.span,
                labels=[Label(e.span, f"non-primitive cast: `{src}` as `{dst}`", True)],
                note="primitive `as` casts support numeric/bool/char -> int, numeric -> float, "
                     "and `u8`/`char` -> `char`")
        return dst

    def _check_binary(self, e, hint=None):
        op = e.op
        arithmetic = op in ("+", "-", "*", "/", "%", "<<", ">>", "&", "|", "^")
        hint = hint if arithmetic and is_numeric(hint) else None
        with self._used_later(e.right):
            lt = base(self.check_expr(e.left, hint=hint))
        if op in ("<<", ">>"):
            rt = base(self.check_expr(e.right))
            if not (is_int(lt) and is_int(rt)):
                raise CompileError(
                    f"no implementation for `{lt} {op} {rt}`", code="E0369", span=e.span,
                    labels=[Label(e.span, "cannot shift this type", True)])
            if isinstance(e.right, A.IntLit):
                bits, _signed = int_spec(lt)
                amt = e.right.value
                if amt < 0 or amt >= bits:
                    raise CompileError(
                        "this arithmetic operation will overflow", span=e.right.span,
                        labels=[Label(e.span, f"attempt to shift {'left' if op == '<<' else 'right'} "
                                             f"by `{amt}_{rt}`, which would overflow", True)])
            return lt
        comparison = op in ("<", ">", "<=", ">=", "==", "!=")
        r_hint = lt if is_numeric(lt) or (comparison and not unknown(lt)) else None
        if op in ("&&", "||"):
            entry = self.snapshot_moved()
            rt = base(self.check_expr(e.right, hint="bool"))
            if rt == "!":
                entry.restore(self)
                rt = "bool"
            else:
                self.merge_moved(entry, entry, self.snapshot_moved())
        else:
            rt = base(self.check_expr(e.right, hint=r_hint))
        if lt in self.closure_params or rt in self.closure_params:
            return self._infer_operation(e, lt, rt)
        if isinstance(e.left, A.IntLit) and not getattr(e.left, "suffix", "") and is_int(rt) and lt == "i32" and rt != "i32":
            lt = rt
            e.left.ty = rt
        elif isinstance(e.left, A.FloatLit) and not getattr(e.left, "suffix", "") and is_float(rt) and lt == "f64" and rt != "f64":
            lt = rt
            e.left.ty = rt
        elif isinstance(e.left, A.Ident) and is_int(rt) and lt != rt and getattr(self, "refine_int_lit_var", None):
            if self.refine_int_lit_var(e.left.name, rt):
                lt = rt
                e.left.ty = rt
        elif isinstance(e.right, A.Ident) and is_int(lt) and rt != lt and getattr(self, "refine_int_lit_var", None):
            if self.refine_int_lit_var(e.right.name, lt):
                rt = lt
                e.right.ty = lt
        if op in ("+", "-", "*", "/", "%"):
            if op == "+" and lt in ("String", "str") and rt in ("String", "str"):
                # `String + &str` consumes the left-hand String (and a String rhs)
                if lt == "String":
                    self.move_if_needed(e.left)
                if rt == "String":
                    self.move_if_needed(e.right)
                return "String"
            if lt == rt and lt in self.cur_tbounds and not is_numeric(lt):
                raise CompileError(
                    f"cannot apply operator `{op}` to type parameter `{lt}` in this compiler",
                    code="E0369", span=e.span,
                    labels=[Label(e.left.span, f"`{lt}` is an unconstrained type parameter here", True)],
                    note="this compiler only knows the builtin bounds `Copy`, `Clone`, `PartialOrd`, `Ord` and `Eq`")
            if lt == rt and is_numeric(lt):
                if (is_int(lt) and isinstance(e.left, A.IntLit)
                        and isinstance(e.right, A.IntLit)):
                    bits, signed = int_spec(lt)
                    if signed:
                        lo, hi = -(1 << (bits - 1)), (1 << (bits - 1)) - 1
                    else:
                        lo, hi = 0, (1 << bits) - 1
                    a, b = e.left.value, e.right.value
                    val = None
                    if op == "+":
                        val = a + b
                    elif op == "-":
                        val = a - b
                    elif op == "*":
                        val = a * b
                    if val is not None and not (lo <= val <= hi):
                        raise CompileError(
                            "this arithmetic operation will overflow", span=e.span,
                            labels=[Label(e.span, f"this arithmetic operation on `{lt}` will overflow", True)])
                return lt
            self.type_mismatch(lt, rt, e.right.span)
        if op in ("==", "!=", "<", ">", "<=", ">="):
            if not (compat(lt, rt) or compat(rt, lt)
                    or (op in ("==", "!=") and self._cross_type_equality(lt, rt))):
                self.type_mismatch(lt, rt, e.right.span)
            bound = "PartialEq" if op in ("==", "!=") else "PartialOrd"
            if not self.satisfies_bound(lt, bound):
                raise CompileError(f"binary operation `{op}` cannot be applied to type `{lt}`",
                                   code="E0369", span=e.span,
                                   help=f"implement `{bound}` or add a `{bound}` bound")
            return "bool"
        if op in ("&", "|", "^"):
            if lt == rt and (lt == "bool" or is_int(lt)):
                return lt
            self.type_mismatch(lt, rt, e.right.span)
        if op in ("&&", "||"):
            if lt != "bool":
                self.type_mismatch("bool", lt, e.left.span)
            if rt != "bool":
                self.type_mismatch("bool", rt, e.right.span)
            return "bool"
        raise CompileError(f"unsupported binary operator `{op}`")

    def _field_visible(self, head, fname):
        vis = self.struct_field_vis.get(head, {}).get(fname, "private")
        return visible_from(self.struct_module.get(head, ()), vis,
                            getattr(self, "cur_module", ()))

    def _check_field(self, e, receiver_type=None):
        rt = _ir.strip_all_refs(receiver_type or self.check_expr(e.recv, access="base"))
        head, _args = type_head(rt)
        fields = self.structs.get(head)
        if fields is None and rt.startswith("(") and rt.endswith(")") and rt != "()":
            elems = tuple_elems(rt)
            if e.name.isdigit():
                idx = int(e.name)
                if 0 <= idx < len(elems):
                    return elems[idx]
                raise CompileError(
                    f"no field `{e.name}` on type `{rt}`", code="E0609", span=e.span,
                    note=f"this tuple has {len(elems)} field{'s' if len(elems) != 1 else ''}")
            raise CompileError(
                f"no field `{e.name}` on type `{rt}`", code="E0609", span=e.span)
        if fields is None:
            raise CompileError(
                f"no field `{e.name}` on type `{rt}`", code="E0609", span=e.span)
        subst = self._struct_subst(head, rt)
        for fname, fty in fields:
            if fname == e.name:
                if not self._field_visible(head, fname):
                    raise CompileError(
                        f"field `{e.name}` of struct `{self.struct_display.get(head, head)}` is private",
                        code="E0616", span=e.span,
                        labels=[Label(e.span, "private field", True)],
                        note=f"the field `{e.name}` is defined in module `{'::'.join(self.struct_module.get(head, ())) or 'crate'}` and is not visible here")
                return subst_type(fty, subst)
        avail = ", ".join(f"`{f}`" for f, _ in fields)
        raise CompileError(
            f"no field `{e.name}` on type `{rt}`", code="E0609", span=e.span,
            note=f"available fields: {avail}" if avail else None,
            help=name_hint(e.name, (f for f, _ in fields if self._field_visible(head, f))))

    def _check_index(self, e, hint=None):
        recv_hint = None
        if isinstance(e.index, A.Range) and hint is not None:
            hsl = slice_elem(base(hint))
            if hsl is not None and hsl != "?":
                recv_hint = f"Vec<{hsl}>"
                if isinstance(e.recv, A.Ident):
                    self._refine_flex_collection(e.recv.name, recv_hint)
        rt = base(self.check_expr(e.recv, hint=recv_hint, access="base"))
        if isinstance(e.index, A.Range):
            rng = e.index
            if unwrap_generic(rt, "VecDeque") is not None:
                raise CompileError("mismatched types", code="E0308", span=rng.span,
                                   labels=[Label(rng.span, "expected `usize`, found a range")],
                                   help="use `range(...)` to iterate over part of a deque")
            for boundary in (rng.start, rng.end):
                if boundary is not None:
                    self._usize_arg(boundary, index=True)
            if unwrap_generic(rt, "Vec") is not None:
                e.slice_kind = "vec"
                return f"[{unwrap_generic(rt, 'Vec')}]"
            if array_parts(rt) is not None:
                e.slice_kind = "vec"
                return f"[{array_parts(rt)[0]}]"
            if slice_elem(rt) is not None:
                e.slice_kind = "vec"
                return rt
            if rt in ("str", "String"):
                e.slice_kind = "str"
                return "str"
            raise CompileError(
                f"cannot slice a value of type `{rt}` in this compiler (only `Vec<T>` and strings can be sliced)",
                code="E0277", span=e.span,
                labels=[Label(e.span, f"`{rt}` cannot be sliced", True)])
        head, args = type_head(rt)
        if head in ("HashMap", "BTreeMap") and args and len(args) == 2:
            self._check_map_key(e.index, rt, args[0])
            e.map_index = True
            return args[1]
        ap = array_parts(rt)
        elem = (unwrap_generic(rt, "Vec") or unwrap_generic(rt, "VecDeque")
                or (ap[0] if ap else slice_elem(rt)))
        if elem is not None:
            self._usize_arg(e.index, index=True)
            return self._collection_view_type(elem) if head == "VecDeque" else elem
        raise CompileError(
            f"type `{rt}` cannot be indexed (expected a sequence or map)",
            span=e.span)

    def _struct_subst(self, name, type_str):
        """Map a generic struct's declared type params to the args in `type_str`."""
        decl_tps = self.struct_tparams.get(name) or []
        if not decl_tps:
            return {}
        args = type_head(base(type_str))[1] or ["?" for _ in decl_tps]
        if len(args) != len(decl_tps):
            return {}
        return {tp.name: a for tp, a in zip(decl_tps, args)}

    def _check_format(self, e, args):
        try:
            plan = plan_format(e.fmt, len(args), e.format_names)
        except ValueError as exc:
            raise CompileError(str(exc), span=e.span) from None
        scope = getattr(e, "format_scope", {})
        captures = [A.Ident(name if self.lookup(name) is not None else scope.get(name, name), e.span)
                    for name in plan.captures]
        values = args + captures
        types = []
        for i, value in enumerate(self._operands(values)):
            hint = "usize" if i in plan.counts else None
            ty = base(self.check_expr(value, hint=hint, access="shared"))
            if hint and not compat(hint, ty):
                self.type_mismatch(hint, ty, value.span)
            types.append(ty)
        for field in plan.parts:
            if isinstance(field, str):
                continue
            i, options = field
            kind = options[-1]
            ty = types[i]
            if unknown(ty):
                continue
            if kind in ("x", "X", "b", "o") and not is_int(ty):
                trait = {"x": "LowerHex", "X": "UpperHex", "b": "Binary", "o": "Octal"}[kind]
            elif kind in ("e", "E") and not is_numeric(ty):
                trait = "LowerExp" if kind == "e" else "UpperExp"
            elif not kind and not self.satisfies_bound(ty, "Display"):
                trait = "Display"
            elif kind == "?" and not self.satisfies_bound(ty, "Debug"):
                trait = "Debug"
            else:
                continue
            raise CompileError(f"`{ty}` doesn't implement `std::fmt::{trait}`", code="E0277",
                               span=values[i].span,
                               help=("derive `Debug` or add a `Debug` bound" if trait == "Debug"
                                     else "use `{:?}` for debug output"))
        e.format_plan = plan
        e.format_captures = captures

    def _check_write_macro(self, e):
        marker = len(self.borrows)
        try:
            tt = self.check_expr(e.target)
            bt = base(tt)
            writable = ("String", "Formatter", "File", "Stdout", "Stderr", "io::Stdout", "io::Stderr")
            fmt = bt in ("String", "Formatter")
            trait = ("std", "fmt" if fmt else "io", "Write")
            writers = {local for local, path in self.uses.items() if path == trait}
            if bt != "Formatter" and not writers:
                raise CompileError(f"cannot write into `{tt}`", code="E0599", span=e.target.span,
                                   help=f"bring `{'::'.join(trait)}` into scope")
            self.mark_imports(*writers)
            if bt == "String" and not is_mut_ref(tt):
                e.borrow_target = True
            elif bt in ("Formatter", "File", "Stdout", "Stderr"):
                self.require_mut_borrow(e.target)
            elif unwrap_generic(bt, "Vec") is not None:
                self._require_byte_vec(bt, e.target.span)
                self.require_mut_borrow(e.target)
            elif bt not in writable:
                raise CompileError(
                    f"cannot write to `{tt}`", code="E0277", span=e.target.span,
                    labels=[Label(e.target.span, f"`{tt}` does not implement `Write`", True)],
                    help="write target must be `&mut String`, `File`, `io::Stdout`, or `io::Stderr`")
            self._check_format(e, e.args)
            if getattr(e, "borrow_target", False):
                # write_fmt reserves its receiver before formatting arguments,
                # but only activates its implicit mutable borrow at the call.
                self.require_mut_borrow(e.target)
                self._borrow_place_root(e.target, mutable=True, span=e.target.span, method=True)
            return "Result<(),fmt::Error>" if fmt else "Result<(),io::Error>"
        finally:
            del self.borrows[marker:]

    def _check_macro(self, e, hint=None):
        outer = {id(b) for b in self.borrows}
        try:
            return self._check_macro_inner(e, hint=hint)
        finally:
            self.borrows = [b for b in self.borrows if b.holder or id(b) in outer]

    def _check_macro_inner(self, e, hint=None):
        name = e.name
        if name == "matches":
            t = base(self.check_expr(e.args[0]))
            self.scopes.append({})
            try:
                self._check_pattern(e.args[1], t)
            finally:
                self.scopes.pop()
            return "bool"
        if name in ("assert", "assert_eq", "assert_ne"):
            offset = 1 if name == "assert" else 2
            if name == "assert":
                ct = base(self.check_expr(e.args[0]))
                if ct != "bool":
                    self.type_mismatch("bool", ct, e.args[0].span)
            else:
                lt = base(self.check_expr(e.args[0]))
                flexible = self._is_unsuffixed_int_lit(e.args[0])
                rt = base(self.check_expr(e.args[1], hint=None if flexible else lt))
                if flexible and is_int(rt) and lt != rt:
                    lt = self.check_expr(e.args[0], hint=rt)
                if not (compat(lt, rt) or compat(rt, lt) or self._cross_type_equality(lt, rt)):
                    self.type_mismatch(lt, rt, e.args[1].span)
            if e.fmt is not None:
                self._check_format(e, e.args[offset:])
            return "()"
        if name in ("println", "print", "eprintln", "eprint", "format", "panic", "unreachable"):
            self._check_format(e, e.args)
            if name == "format":
                return "String"
            if name in ("panic", "unreachable"):
                return "!"
            return "()"
        if name == "vec":
            elem_hint = (unwrap_generic(base(hint), "Vec") or unwrap_generic(base(hint), "VecDeque")
                         if hint is not None else None)
            if elem_hint == "?":
                elem_hint = None
            if e.repeat:
                if len(e.args) != 2:
                    raise CompileError("malformed `vec![value; count]`", span=e.span)
                vt = self.check_expr(e.args[0], hint=elem_hint)
                self.require_bound(vt, "Clone", e.args[0].span)
                self.move_if_needed(e.args[0])
                self._usize_arg(e.args[1])
                return f"Vec<{vt}>"
            if not e.args:
                return f"Vec<{self.fresh_infer()}>"
            first = self._literal_elements(e.args, elem_hint)
            if (
                self.borrow_target
                and all(isinstance(a, A.IntLit) and not getattr(a, "suffix", "") for a in e.args)
            ):
                if not hasattr(self, "_int_lit_vecs"):
                    self._int_lit_vecs = set()
                self._int_lit_vecs.add(self.borrow_target)
            return f"Vec<{first}>"
        raise CompileError(f"cannot find macro `{name}!` in this scope", span=e.span)

    def _check_struct_lit(self, e, hint=None):
        if e.name == "Self" and self.fn_info and self.fn_info.target:
            e.name = self.fn_info.target
            hint = self.fn_info.self_type
        if e.name.startswith("Self::") and self.fn_info and self.fn_info.target:
            e.name = self.fn_info.target + e.name[4:]
        variant = tuple(e.name.split("::"))
        if variant in self.variant_fields:
            name, member = variant
            e.variant = variant
            labels = self.variant_fields[variant]
            e.variant_slots = {field: "f" + str(i) for i, field in enumerate(labels)}
            fields_def = list(zip(labels, self.enums[name][member]))
            decl_tps = self.enum_tparams.get(name) or []
        else:
            name = e.name
            fields_def = self.structs.get(name)
            decl_tps = self.struct_tparams.get(name) or []
        if fields_def is None:
            raise CompileError(
                f"cannot find struct, variant or union type `{e.name}` in this scope",
                code="E0422", span=e.span)
        defmap = dict(fields_def)
        tnames = [tp.name for tp in decl_tps]
        seen = {}
        values = [value for _, value in e.fields]
        fields = [defmap.get(fname, "?") for fname, _ in e.fields]
        tmap, hints = self._constructor_constraints(name, decl_tps, e.turbofish,
                                                     e.span, hint, fields, values)
        for fexpr, (fname, _) in zip(self._operands(values, names_in(e.update)), e.fields):
            if fname not in defmap:
                raise CompileError(
                    f"struct `{e.name}` has no field named `{fname}`",
                    code="E0560", span=getattr(fexpr, "span", e.span),
                    help=name_hint(fname, (f for f in defmap if f not in seen
                                           and self._field_visible(e.name, f))))
            if fname in seen:
                raise CompileError(
                    f"field `{fname}` specified more than once", code="E0062", span=fexpr.span)
            if variant not in self.variant_fields and not self._field_visible(e.name, fname):
                raise CompileError(
                    f"field `{fname}` of struct `{self.struct_display.get(e.name, e.name)}` is private",
                    code="E0451", span=getattr(fexpr, "span", e.span),
                    labels=[Label(getattr(fexpr, "span", e.span), "private field", True)])
            seen[fname] = self._check_constructor_field(defmap[fname], fexpr, tmap, tnames, hints)
        missing = [f for f, _ in fields_def if f not in seen]
        if e.update is not None:
            # Evaluate the update last and read only fields taken from it.
            # The remaining fields of a named base stay independently usable.
            if variant in self.variant_fields:
                raise CompileError("functional record update syntax requires a struct",
                                   code="E0436", span=e.update.span)
            update_hint = name
            if tnames:
                update_hint += "<" + ",".join(tmap.get(p, "?") for p in tnames) + ">"
            source = self.check_expr(e.update, hint=update_hint, access="base")
            head, actual = type_head(source)
            if head != name or len(actual or []) != len(tnames):
                self.type_mismatch(name, source, e.update.span)
            for param, arg in zip(tnames, actual or []):
                self.unify(param, arg, tmap, tnames, e.update.span)
            e.update_fields = []
            for field in missing:
                if not self._field_visible(name, field):
                    raise CompileError(f"field `{field}` of struct `{name}` is private",
                                       code="E0451", span=e.update.span)
                projection = A.Field(e.update, field, span=e.update.span)
                projection.ty = subst_type(defmap[field], tmap)
                self.read_place(projection, "read")
                self.move_if_needed(projection)
                e.update_fields.append((field, projection.ty))
        elif missing:
            names = ", ".join(f"`{m}`" for m in missing)
            raise CompileError(
                f"missing field{'s' if len(missing) != 1 else ''} {names} in initializer of `{e.name}`",
                code="E0063", span=e.span,
                labels=[Label(e.span, f"missing field{'s' if len(missing) != 1 else ''} {names}", True)])
        self._check_bindings(e, decl_tps, tmap)
        self._constructor_regions(e, name, decl_tps, fields)
        return applied_type(name, decl_tps, e.type_bindings)

    def _join_branches(self, kind, then_t, then_span, els_t, els_span, e):
        """Join the types of the two branches of an if / if let / match."""
        if then_t == "!" and els_t == "!":
            return "!"
        if then_t == "!":
            return els_t
        if els_t == "!":
            return then_t
        if then_t == "()" and els_t == "()":
            return "()"
        if then_t == "()" or els_t == "()":
            exp, found = (then_t, els_t) if then_t != "()" else (els_t, then_t)
            raise CompileError(
                f"`{kind}` and `else` have incompatible types", code="E0308",
                labels=[Label(then_span, f"expected `{base(exp)}`, found `{base(then_t)}`", False),
                        Label(els_span, f"expected `{base(exp)}`, found `{base(els_t)}`", False)],
                span=e.span)
        if unknown(then_t) or unknown(els_t):
            unified = self.infer.join(then_t, els_t)
            if unified is not None:
                return unified
        if compat(then_t, els_t):
            return then_t
        if compat(els_t, then_t):
            return els_t
        raise CompileError(
            f"`{kind}` and `else` have incompatible types", code="E0308", span=e.span,
            labels=[Label(then_span, f"expected `{base(then_t)}`, found `{base(els_t)}`", False)])

    def _check_condition(self, cond):
        # Only the boolean result crosses a condition boundary. Receivers
        # borrowed while producing it are available again inside the body.
        outer = {id(b) for b in self.borrows}
        try:
            ct = self.check_expr(cond, hint="bool")
            if ct not in ("bool", "!"):
                self.type_mismatch("bool", ct, cond.span)
        finally:
            self.borrows = [b for b in self.borrows if b.holder or id(b) in outer]

    def _check_if(self, e, hint=None):
        with self._branch_inputs(e):
            self._check_condition(e.cond)
        snap = self.snapshot_moved()
        then_t = self.check_block(e.then, tail_hint=hint)
        then_snap = self.snapshot_moved()
        self.restore_moved(snap)
        if e.els is None:
            if then_t != "!":
                self.merge_moved(snap, then_snap, snap)
            if then_t not in ("()", "!"):
                raise CompileError(
                    "`if` may be missing an `else` clause", code="E0317", span=e.span,
                    labels=[Label(e.span, f"expected `()`, found `{base(then_t)}`", True),
                            Label(e.span, "`if` expressions without `else` evaluate to `()`", False)],
                    help="add an `else` clause, or turn the tail expression into a statement with `;`")
            return "()"
        els_hint = hint if hint is not None else (then_t if then_t != "!" else None)
        els_t = self.check_block(e.els, tail_hint=els_hint, reborrow_tail=hint is not None)
        els_snap = self.snapshot_moved()
        live = [state for state, ty in ((then_snap, then_t), (els_snap, els_t)) if ty != "!"]
        snap.join(*live).restore(self)
        if hint is None:
            if base(els_t) == self.DEFAULT_INT and is_int(then_t) and base(then_t) != self.DEFAULT_INT:
                els_t = self._coerce_block_default_int(e.els, els_t, then_t)
            elif base(then_t) == self.DEFAULT_INT and is_int(els_t) and base(els_t) != self.DEFAULT_INT:
                then_t = self._coerce_block_default_int(e.then, then_t, els_t)
        return self._join_branches("if", then_t, e.then.span, els_t, e.els.span, e)

    def _check_if_let(self, e, hint=None):
        with self._branch_inputs(e):
            vt = self.check_expr(e.value)
        snap = self.snapshot_moved()
        self.scopes.append({})
        try:
            self._check_match_binding(e.pattern, e.value, vt)
            then_t = self.check_block(e.then, tail_hint=hint, pattern_scope=True)
        finally:
            self.scopes.pop()
        then_snap = self.snapshot_moved()
        self.restore_moved(snap)
        if e.els is None:
            if then_t != "!":
                self.merge_moved(snap, then_snap, snap)
            if then_t not in ("()", "!"):
                raise CompileError(
                    "`if let` may be missing an `else` clause", code="E0317", span=e.span,
                    labels=[Label(e.span, f"expected `()`, found `{base(then_t)}`", True),
                            Label(e.span, "`if let` expressions without `else` evaluate to `()`", False)],
                    help="add an `else` clause, or turn the tail expression into a statement with `;`")
            return "()"
        els_hint = hint if hint is not None else (then_t if then_t != "!" else None)
        els_t = self.check_block(e.els, tail_hint=els_hint, reborrow_tail=hint is not None)
        els_snap = self.snapshot_moved()
        live = [state for state, ty in ((then_snap, then_t), (els_snap, els_t)) if ty != "!"]
        snap.join(*live).restore(self)
        if hint is None:
            if base(els_t) == self.DEFAULT_INT and is_int(then_t) and base(then_t) != self.DEFAULT_INT:
                els_t = self._coerce_block_default_int(e.els, els_t, then_t)
            elif base(then_t) == self.DEFAULT_INT and is_int(els_t) and base(els_t) != self.DEFAULT_INT:
                then_t = self._coerce_block_default_int(e.then, then_t, els_t)
        return self._join_branches("if let", then_t, e.then.span, els_t, e.els.span, e)

    def _from_conv_kind(self, src, dst):
        """How `?` converts an error of type `src` into `dst`, or None if no `From` impl exists."""
        s, d = base(src), base(dst)
        if unknown(s) or unknown(d) or (compat(s, d) and compat(d, s)):
            return "identity"
        if (s, d) in getattr(self, "from_impls", {}):
            return "impl"
        if d == "String" and s in ("str", "String", "char"):
            return "to_string"
        sp_s, sp_d = int_spec(s), int_spec(d)
        if sp_s is not None and sp_d is not None:
            sb, ss = sp_s
            db, ds = sp_d
            slo, shi = (-(1 << (sb - 1)), (1 << (sb - 1)) - 1) if ss else (0, (1 << sb) - 1)
            dlo, dhi = (-(1 << (db - 1)), (1 << (db - 1)) - 1) if ds else (0, (1 << db) - 1)
            if dlo <= slo and shi <= dhi:
                return "identity"
        if d == "f64" and s == "f32":
            return "identity"
        return None

    def _check_try(self, e):
        t = base(self.check_expr(e.expr))
        ret = base(getattr(self, "cur_ret", None) or self.fn_info.ret) if self.fn_info is not None else "()"
        base_msg = ("the `?` operator can only be used in a function that returns "
                    "`Result` or `Option` (or another type that implements `FromResidual`)")
        opt_inner = unwrap_generic(t, "Option")
        if opt_inner is not None:
            if self.closure_outer and ret == "?":
                self.cur_ret = ret = "Option<?>"
            if unwrap_generic(ret, "Option") is None:
                raise CompileError(
                    base_msg, code="E0277", span=e.span,
                    labels=[Label(e.span,
                                  f"this function should return `Option` to accept `?`", True)],
                    note=f"the function returns `{ret}`")
            self.move_if_needed(e.expr)
            e.try_kind = "option"
            return opt_inner
        res_args = unwrap_generic_args(t, "Result")
        if res_args is not None:
            ok_t, err_t = (list(res_args) + ["?", "?"])[:2]
            if self.closure_outer and ret == "?":
                self.cur_ret = ret = f"Result<?,{err_t}>"
            ret_res_args = unwrap_generic_args(ret, "Result")
            if ret_res_args is None:
                raise CompileError(
                    base_msg, code="E0277", span=e.span,
                    labels=[Label(e.span,
                                  f"this function should return `Result` to accept `?`", True)],
                    note=f"the function returns `{ret}`")
            rparts = list(ret_res_args)
            ret_err = rparts[1] if len(rparts) > 1 else "?"
            conv = self._from_conv_kind(err_t, ret_err)
            if conv is None:
                raise CompileError(
                    f"`?` couldn't convert the error to `{base(ret_err)}`", code="E0277", span=e.span,
                    labels=[Label(e.span, "the question mark operation (`?`) implicitly performs a conversion on the error value using the `From` trait", True)],
                    note=f"required because of the requirements on the impl of `From<{base(err_t)}>` for `{base(ret_err)}`",
                    help=f"implement `From<{base(err_t)}>` for `{base(ret_err)}`, e.g. `impl From<{base(err_t)}> for {base(ret_err)} {{ fn from(v: {base(err_t)}) -> Self {{ ... }} }}`")
            self.move_if_needed(e.expr)
            e.try_kind = "result"
            if conv != "identity":
                e.try_conv = conv
                e.try_src = base(err_t)
                e.try_dst = base(ret_err)
            return ok_t
        raise CompileError(
            "the `?` operator can only be applied to values that implement `Try`",
            code="E0277", span=e.span,
            labels=[Label(e.span, f"the `?` operator cannot be applied to type `{t}`", True)],
            note="this compiler only supports `?` on `Option<T>` and `Result<T, E>`")

    def _check_tuple(self, e, hint=None):
        if not e.items:
            return "()"
        elem_hints = (
            tuple_elems(base(hint))
            if hint is not None and is_tuple(base(hint)) and len(tuple_elems(base(hint))) == len(e.items)
            else [None] * len(e.items)
        )
        ts = []
        for it, eh in zip(self._operands(e.items), elem_hints):
            ts.append(self.check_expr(it, hint=eh))
            if not (eh and self._reborrow_argument(it, eh)):
                self.move_if_needed(it)
        return compact_tuple(ts)

    def _check_array(self, e, hint=None):
        elem_hint = None
        if hint is not None:
            hb = base(hint)
            hap = array_parts(hb)
            if hap is not None:
                elem_hint = hap[0]
            elif slice_elem(hb) is not None:
                elem_hint = slice_elem(hb)
            else:
                elem_hint = unwrap_generic(hb, "Vec") or unwrap_generic(hb, "VecDeque")
            if elem_hint == "?":
                elem_hint = None
        if e.repeat:
            vt = self.check_expr(e.items[0], hint=elem_hint)
            n = self.constants.evaluate(e.items[1], "usize").data
            e.repeat_count = n
            e.items[1].ty = "usize"
            if n <= 1:
                self.move_if_needed(e.items[0])
            elif not self.type_is_copy(vt):
                raise CompileError(
                    f"the trait bound `{base(vt)}: Copy` is not satisfied",
                    code="E0277", span=e.items[0].span,
                    labels=[Label(e.items[0].span,
                                  f"the trait `Copy` is not implemented for `{base(vt)}`", True),
                            Label(e.span, "required by a repeat expression", False)],
                    note="the repeat expression `[value; n]` requires `Copy`",
                    help=f"add `#[derive(Copy)]` to `{base(vt)}` or build a `Vec` with `vec![...]`")
            return f"[{vt};{n}]"
        if not e.items:
            if hint is not None:
                hb = base(hint)
                hap = array_parts(hb)
                if hap is not None:
                    return f"[{hap[0]};0]"
                hsl = slice_elem(hb)
                if hsl is not None:
                    return f"[{hsl};0]"
            raise CompileError(
                "type annotations needed", code="E0282", span=e.span,
                labels=[Label(e.span, "cannot infer the element type of an empty array", True)],
                help="annotate the binding, e.g. `let a: [i64; 0] = [];` (or use `Vec` for an empty list)")
        first = self._literal_elements(e.items, elem_hint)
        return f"[{first};{len(e.items)}]"

    def _literal_elements(self, items, hint):
        """Unify every element, preserving loans and the holes of None/Ok/Err.

        An explicit suffix later in a numeric literal list constrains its
        unsuffixed siblings. Values are still checked and moved left to right.
        """
        if not hint or unknown(hint):
            suffix = next((a.suffix for a in items if isinstance(a, (A.IntLit, A.FloatLit))
                           and a.suffix), None)
            if suffix and all(isinstance(a, (A.IntLit, A.FloatLit)) for a in items):
                hint = suffix
        elem = hint
        for arg in self._operands(items):
            ty = self.check_expr(arg, hint=elem)
            if elem is None:
                elem = ty
            elif compat(elem, ty):
                elem = self.infer.join(elem, ty) or (ty if unknown(elem) else elem)
            elif not self._dyn_coerce(elem, ty, arg.span):
                self.type_mismatch(elem, base(ty), arg.span)
            self.move_if_needed(arg)
        elem = self.resolve_ty(elem)
        for arg in items:
            if unknown(arg.ty) and compat(elem, arg.ty):
                arg.ty = elem
        return elem

    def _coerce_arm_default_int(self, arm, t, target):
        """Re-type a match-arm tail that is a default-integer literal to `target`."""
        if base(t) != self.DEFAULT_INT or arm.body.tail is None:
            return t
        return self._retype_default_int_tail(arm.body.tail, t, target)

    def _coerce_block_default_int(self, block, t, target):
        if base(t) != self.DEFAULT_INT or block.tail is None:
            return t
        return self._retype_default_int_tail(block.tail, t, target)

    def _retype_default_int_tail(self, tail, t, target):
        node = tail
        neg = False
        if isinstance(node, A.Unary) and node.op == "-" and isinstance(node.expr, A.IntLit):
            node = node.expr
            neg = True
        if isinstance(node, A.IntLit) and not getattr(node, "suffix", ""):
            bits, signed = int_spec(target)
            lo, hi = (-(1 << (bits - 1)), (1 << (bits - 1)) - 1) if signed else (0, (1 << bits) - 1)
            v = -node.value if neg else node.value
            self._check_int_range(v, target, tail.span)
            node.ty = target
            tail.ty = target
            return target
        if isinstance(node, A.Ident) and self._refine_lit_var_hint(node.name, target):
            tail.ty = target
            return target
        return t

    def _cover_of(self, pat):
        """Pattern shape used by the exhaustiveness matrix."""
        if isinstance(pat, A.PatRef):
            return self._cover_of(pat.sub)
        if isinstance(pat, A.PatAt):
            return self._cover_of(pat.sub)
        if isinstance(pat, (A.PatWild, A.PatIdent)):
            if getattr(pat, "unit_constructor", False):
                return ("ctor", pat.name, [])
            sub = getattr(pat, "subpat", None)
            if isinstance(pat, A.PatIdent) and sub is not None:
                return self._cover_of(sub)
            return ("wild",)
        if isinstance(pat, A.PatOr):
            return ("or", [self._cover_of(a) for a in pat.alts])
        if isinstance(pat, A.PatSlice):
            return ("slice", pat.layout, [self._cover_of(x) for x in pat.items])
        if isinstance(pat, A.PatTuple):
            return ("ctor", "tuple", [self._cover_of(x) for x in pat.items])
        if isinstance(pat, A.PatRange):
            return ("interval", pat.start and pat.start.value, pat.end and pat.end.value, pat.inclusive)
        if isinstance(pat, A.PatLit):
            if pat.kind == "bool":
                return ("ctor", "true" if pat.value else "false", [])
            return ("lit", pat.kind, pat.value)
        if isinstance(pat, A.PatPath):
            fields = getattr(pat, "coverage_fields", pat.sub)
            return ("ctor", "::".join(pat.parts), [self._cover_of(x) for x in fields])
        return ("wild",)

    def _expand_cover(self, c):
        if c[0] == "or":
            out = []
            for alt in c[1]:
                out.extend(self._expand_cover(alt))
            return out
        return [c]

    def _finite_ctors(self, ty):
        """Return [(ctor_key, arg_types)] when `ty` has finitely many constructors."""
        t = base(ty)
        if t == "bool":
            return [("true", []), ("false", [])]
        if t == "()":
            return [("tuple", [])]
        if is_tuple(t):
            return [("tuple", list(tuple_elems(t)))]
        opt = unwrap_generic(t, "Option")
        if opt is not None:
            return [("Some", [opt]), ("None", [])]
        rargs = unwrap_generic_args(t, "Result")
        if rargs is not None and len(rargs) >= 2:
            return [("Ok", [rargs[0]]), ("Err", [rargs[1]])]
        head, args = type_head(t)
        if head in self.structs:
            subst = self._struct_subst(head, t)
            return [(head, [subst_type(ty, subst) for _, ty in self.structs[head]])]
        if head in self.enums:
            decl_tps = self.enum_tparams.get(head) or []
            subst = {}
            if decl_tps and args is not None and len(args) == len(decl_tps):
                subst = {tp.name: a for tp, a in zip(decl_tps, args)}
            out = []
            for vn, fts in self.enums[head].items():
                if fts is None:
                    out.append((head + "::" + vn, []))
                else:
                    out.append((head + "::" + vn, [subst_type(ft, subst) for ft in fts]))
            return out
        return None

    def _missing_witness(self, rows, tys, depth=0):
        if not tys:
            return [] if not rows else None
        if any(all(p[0] == "wild" for p in row) for row in rows):
            return None
        if depth > 128:
            raise CompileError("pattern coverage exceeds the nesting limit")
        # Unexamined fields need no constructor expansion. This also
        # terminates recursive types underneath a wildcard.
        if rows and all(r[0][0] == "wild" for r in rows):
            tail = self._missing_witness([r[1:] for r in rows], tys[1:], depth)
            return None if tail is None else [("wild",)] + tail
        ex = []
        for r in rows:
            if not r:
                continue
            for alt in self._expand_cover(r[0]):
                ex.append([alt] + r[1:])
        rows = ex
        ty = tys[0]
        array = array_parts(base(ty))
        elem, width = array if array else (slice_elem(base(ty)), None)
        if elem is not None:
            for size, indices, sub in slice_columns(rows, width):
                n = len(indices)
                w = self._missing_witness(sub, [elem] * n + list(tys[1:]), depth + 1)
                if w is not None:
                    return [("slice", size, dict(zip(indices, w)))] + list(w[n:])
            return None
        if (is_int(base(ty)) or base(ty) == "char") and any(r[0][0] == "interval" for r in rows):
            for value, sub in scalar_columns(rows, int_spec(base(ty))):
                tail = self._missing_witness(sub, tys[1:], depth + 1)
                if tail is not None:
                    return [("scalar", value)] + tail
            return None
        ctors = self._finite_ctors(ty)
        if ctors is None:
            sub = [r[1:] for r in rows if r[0][0] == "wild"]
            w = self._missing_witness(sub, tys[1:], depth + 1)
            if w is None:
                return None
            return [("wild",)] + w
        for key, arg_tys in ctors:
            arity = len(arg_tys)
            sub = []
            for r in rows:
                p = r[0]
                if p[0] == "wild":
                    sub.append([("wild",)] * arity + r[1:])
                elif p[0] == "ctor" and p[1] == key:
                    if len(p[2]) == arity:
                        sub.append(list(p[2]) + r[1:])
            w = self._missing_witness(sub, list(arg_tys) + list(tys[1:]), depth + 1)
            if w is not None:
                return [("ctor", key, w[:arity])] + list(w[arity:])
        return None

    def _fmt_witness(self, w, nested=False):
        if w[0] == "wild":
            return "_"
        if w[0] == "scalar":
            return repr(w[1])
        if w[0] == "slice":
            if w[1] > 64:
                return f"[...; {w[1]}]"
            return "[" + ", ".join(self._fmt_witness(w[2].get(i, ("wild",)), True)
                                   for i in range(w[1])) + "]"
        if w[0] != "ctor":
            return "_"
        key, args = w[1], w[2]
        if key == "tuple":
            inner = ", ".join(self._fmt_witness(a, True) for a in args)
            if len(args) == 1:
                inner += ","
            return "(" + inner + ")"
        if not args:
            return key
        fields = self.variant_fields.get(tuple(key.split("::")))
        if key in self.structs and not self.tuple_structs.get(key):
            fields = [n for n, _ in self.structs[key]]
        if fields:
            body = [name + ": " + self._fmt_witness(w, True)
                    for name, w in zip(fields, args) if w[0] != "wild"]
            if len(body) < len(fields):
                body.append("..")
            return key + " { " + ", ".join(body) + " }"
        inner = ", ".join(self._fmt_witness(a, True) for a in args)
        return f"{key}({inner})"

    def _check_match(self, e, hint=None):
        with self._branch_inputs(e):
            scrut_ty = self.check_expr(e.scrut)
        st = base(scrut_ty)
        arm_hint = base(hint) if (hint is not None and is_int(base(hint))) else None
        entry = self.snapshot_moved()
        exits = []
        rows = []
        arm_types = []
        for i, arm in enumerate(e.arms):
            entry.restore(self)
            self.scopes.append({})
            try:
                self._check_match_binding(arm.pattern, e.scrut, scrut_ty)
                if arm.guard is not None:
                    # Failed guards continue to subsequent arms.
                    with self._used_later(arm.body, e.arms[i + 1:]):
                        self._check_condition(arm.guard)
                    # a guarded arm never counts towards exhaustiveness
                else:
                    rows.append([self._cover_of(arm.pattern)])
                t = self.check_block(arm.body, tail_hint=hint if is_ref(hint) or (hint and not is_int(base(hint))) else arm_hint,
                                     pattern_scope=True)
                if t != "!":
                    exits.append(self.snapshot_moved())
                arm_types.append([t, arm.body.span, arm])
                if arm_hint is None and is_int(base(t)) and base(t) != self.DEFAULT_INT:
                    arm_hint = base(t)
            finally:
                self.scopes.pop()
        entry.join(*exits).restore(self)
        if arm_hint is not None:
            for entry in arm_types:
                entry[0] = self._coerce_arm_default_int(entry[2], entry[0], arm_hint)
        missing = self._missing_witness(rows, [st])
        if missing is not None:
            wstr = self._fmt_witness(missing[0])
            raise CompileError(
                f"non-exhaustive patterns: `{wstr}` not covered", code="E0004",
                span=e.span,
                labels=[Label(e.span, f"`{wstr}` not covered", True)])
        live = [(t, sp) for t, sp, _arm in arm_types if t != "!"]
        if not live:
            return "!" if arm_types else "()"
        first = live[0][0]
        for t, sp in live[1:]:
            if unknown(first) or unknown(t):
                unified = self.infer.join(first, t)
                if unified is not None:
                    first = unified
                    continue
            if not (compat(first, t) or compat(t, first)):
                raise CompileError(
                    "`match` arms have incompatible types", code="E0308", span=sp,
                    labels=[Label(sp, f"expected `{base(first)}`, found `{base(t)}`", True)])
        return first

    def _check_compound_rhs(self, e, target_ty, value):
        """Check the RHS of a compound assignment (`place op= value`)."""
        lt = base(target_ty)
        vt = self.check_expr(value, hint=lt if is_numeric(lt) else None)
        rt = base(vt)
        if is_infer_var(rt) and is_numeric(lt) and self.unify_ty(rt, lt):
            rt = lt
            vt = value.ty = self.resolve_ty(vt)
            if isinstance(value, A.Unary):
                value.expr.ty = self.resolve_ty(value.expr.ty)
        if (
            lt != rt
            and is_int(rt)
            and isinstance(e.place, A.Ident)
            and getattr(self, "refine_int_lit_var", None)
            and self.refine_int_lit_var(e.place.name, rt)
        ):
            lt = rt
            e.place.ty = rt
        if e.op in ("<<", ">>"):
            if not (is_int(lt) and is_int(rt)):
                raise CompileError(
                    f"no implementation for `{lt} {e.op}= {rt}`", code="E0369", span=value.span)
            self.move_if_needed(value)
            return vt
        if e.op in ("&", "|", "^"):
            if not (lt == rt and (lt == "bool" or is_int(lt))):
                self.type_mismatch(lt, rt, value.span)
            self.move_if_needed(value)
            return vt
        if not ((e.op == "+" and lt in ("String", "str") and rt in ("String", "str"))
                or (lt == rt and is_numeric(lt))):
            self.type_mismatch(lt, rt, value.span)
        self.move_if_needed(value)
        return vt

    def _check_assign(self, e):
        place, value = e.place, e.value
        if isinstance(place, A.Unary) and place.op == "*":
            it = self.check_expr(place.expr, access="base")
            self.check_projection_mutability(place, assign=True)
            target = place_of(place)
            if not is_mut_ref(it):
                raise CompileError(
                    f"cannot assign through `{it}`: expression is not a mutable reference",
                    code="E0594", span=place.span,
                    labels=[Label(place.span, "cannot assign to this expression", True)])
            place.ty = strip_ref_once(it)
            with self._used_later(place):
                if e.op is not None:
                    self._check_compound_rhs(e, place.ty, value)
                else:
                    vt = self.check_expr(value, hint=place.ty)
                    if not compat(place.ty, vt):
                        self.type_mismatch(place.ty, base(vt), value.span)
                    self.move_if_needed(value)
            if target is not None:
                self._retain_live(self.live_after | {target.root})
                if e.op is not None:
                    self.read_place(place)
                self.check_assign_borrow(target.root, place.span, target.path)
                if e.op is None and self._carries_loan(place.ty):
                    self._store_projection(target, value)
            return "()"
        if isinstance(place, A.Ident):
            var = self.lookup(place.name)
            if var is None:
                raise CompileError(
                    f"cannot find value `{place.name}` in this scope", code="E0425", span=place.span)
            var.type = self.resolve_ty(var.type)
            place.ty = var.type
            if e.op is not None:
                self.require_initialized(place.name, var, place.span)
                if var.moved and not self.unsafe_depth:
                    self.moved_use_error(place.name, var, place.span)
            if var.assigned and not var.mutable:
                raise CompileError(
                    f"cannot assign twice to immutable variable `{place.name}`",
                    code="E0384", span=place.span,
                    labels=[Label(place.span, "cannot assign twice to immutable variable", True)],
                    help=f"consider changing this to be mutable: `let mut {place.name} = ...`")
            var.mut_used |= var.assigned
            var.used |= e.op is not None
            if e.op is not None:
                prev_target = self.borrow_target
                self.borrow_target = place.name
                try:
                    self._check_compound_rhs(e, var.type, value)
                finally:
                    self.borrow_target = prev_target
                self._retain_live(self.live_after)
                self.read_place(place)
                self.check_assign_borrow(place.name, place.span)
                return "()"
            prev_target = self.borrow_target
            self.borrow_target = place.name
            try:
                vt = self.check_expr(value, hint=var.type)
            finally:
                self.borrow_target = prev_target
            # The RHS can be the final use of a reference into the LHS.
            self._retain_live(self.live_after)
            self.check_assign_borrow(place.name, place.span, rebind=True)
            if not compat(var.type, vt):
                self.type_mismatch(var.type, base(vt), value.span)
            self._check_ref_shape(var.type, vt, value)
            self.unify_ty(var.type, vt)
            var.type = place.ty = self.resolve_ty(var.type)
            if hasattr(var, "declaration"):
                var.declaration.inferred_ty = var.type
            if not self._reborrow_argument(value, var.type):
                self.move_if_needed(value)
            self._store_loans(place.name, var, value)
            var.assigned = var.initialized = True
            var.partial.clear()
            var.moved = False
            var.moved_at = None
            return "()"
        if isinstance(place, (A.Field, A.Index)):
            ty = self.check_expr(place, access="write")
            self.check_projection_mutability(place, assign=True)
            target = place_of(place)
            var = self.lookup(target.root) if target else None
            if var is not None:
                if isinstance(place, A.Index):
                    self.require_mut_borrow(place.recv)
                else:
                    self.check_mut_access(target.root, place.span)
                    if is_tuple(base(var.type)) and hasattr(var, "declaration"):
                        var.declaration.address_taken = True
                    # A field containing an immutable slice is a copyable
                    # pointer. Replacing it leaves views into the old slice
                    # valid, but a borrow of the field itself must still block.
                    shared_view = is_ref(ty) and not is_mut_ref(ty) and (
                        strip_ref_once(ty) == "str" or slice_elem(strip_ref_once(ty)) is not None)
                    self.check_assign_borrow(target.root, place.span, target.path, rebind=shared_view)
                var.used = True
            if e.op is not None:
                if var is not None:
                    self._check_partial(target, var, place.span)
                self._check_compound_rhs(e, ty, value)
                return "()"
            vt = self.check_expr(value, hint=ty)
            if not compat(ty, vt):
                self.type_mismatch(ty, base(vt), value.span)
            self.move_if_needed(value)
            if var is not None:
                if self._carries_loan(ty):
                    self._store_projection(target, value)
                var.partial = {path: at for path, at in var.partial.items()
                               if path[:len(target.path)] != target.path}
            return "()"
        raise CompileError("invalid left-hand side of an assignment", span=getattr(place, "span", None))
