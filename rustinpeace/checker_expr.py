"""Expression checking: operators, indexing, fields, struct literals, closures,
adapters, macros, match/if/try and assignment."""
from . import ast_nodes as A
from .diagnostics import CompileError, Label
from .checker_types import (
    Var, array_parts, base, compat, fn_bound_type, fn_type_parts, is_fn_bound, int_spec, is_float, is_fn_type, is_infer_var,
    is_int, is_numeric, is_tuple, mentions_typevar, parse_format, slice_elem, split_args,
    subst_type, tuple_elems, type_head, unknown,
)
from .types import is_mut_ref, is_ref, strip_ref_once, unwrap_generic, unwrap_generic_args, visible_from


class ExprMixin:
    def check_expr(self, e, hint=None):
        t = self.resolve_ty(self._check_expr(e, hint))
        e.ty = t
        return t

    def _check_expr(self, e, hint=None):
        if isinstance(e, (A.Break, A.Continue)):
            return "!"
        if isinstance(e, A.Return):
            self.check_return(e)
            if e.expr is not None:
                self.check_return_borrow(e.expr, e.span)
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
        if isinstance(e, A.StrLit):
            return "str"
        if isinstance(e, A.CharLit):
            return "char"
        if isinstance(e, A.BoolLit):
            return "bool"
        if isinstance(e, A.Ident):
            return self._check_ident(e, hint=hint)
        if isinstance(e, A.Path):
            return self._check_path(e, hint)
        if isinstance(e, A.Unary):
            return self._check_unary(e, hint)
        if isinstance(e, A.Cast):
            return self._check_cast(e)
        if isinstance(e, A.Binary):
            return self._check_binary(e)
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
            return self.check_block(e.block, tail_hint=hint, as_expr=True)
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
                return f"Iter<{self.fresh_infer()}>"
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
                help=f"consider using a wider integer type or a suffix such as `{value}{ty}`")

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
        var = self.lookup(e.name)
        if var is not None:
            if hint is not None and self._refine_lit_var_hint(e.name, base(hint)):
                var = self.lookup(e.name)
            elif hint is not None:
                if self._refine_flex_collection(e.name, base(hint)):
                    var = self.lookup(e.name)
            var.used = True
            if var.moved and not self.unsafe_depth:
                self.moved_use_error(e.name, var, e.span)
            return var.type
        if e.name == "None":
            return "Option<?>"
        if e.name in self.consts:
            return self.consts[e.name][0]
        if e.name in self.statics:
            return self.statics[e.name][0]
        if e.name in ("Some", "Ok", "Err"):
            arg_ty = "?"
            if hint and is_fn_type(hint):
                hpt, _ = fn_type_parts(hint)
                if len(hpt) == 1:
                    arg_ty = hpt[0]
            e.fn_item_kind = "builtin_ctor"
            if e.name == "Some":
                return f"fn({arg_ty})->Option<{arg_ty}>"
            if e.name == "Ok":
                return f"fn({arg_ty})->Result<{arg_ty},?>"
            return f"fn({arg_ty})->Result<?, {arg_ty}>".replace(" ", "")
        if e.name in self.tuple_structs and e.name in self.structs:
            fields = self.structs[e.name]
            ftys = [fty for _, fty in fields]
            e.fn_item_kind = "tuple_struct"
            return f"fn({','.join(ftys)})->{e.name}"
        if e.name in self.fns:
            fn = self.fns[e.name]
            if fn.self_kind is None:
                self.referenced.add(e.name)
                return "fn(" + ",".join(p.ty for p in fn.params) + ")->" + fn.ret
        if e.name == "self":
            raise CompileError("`self` is only available inside methods", code="E0424", span=e.span)
        raise CompileError(
            f"cannot find value `{e.name}` in this scope", code="E0425",
            span=e.span, labels=[Label(e.span, "not found in this scope", True)])

    def _check_path(self, e, hint=None):
        parts = e.parts
        if len(parts) == 2 and parts[0] in self.enums:
            variants = self.enums[parts[0]]
            if parts[1] not in variants:
                raise CompileError(
                    f"no variant named `{parts[1]}` found for enum `{parts[0]}`",
                    code="E0599", span=e.span)
            payload = variants[parts[1]]
            decl_tps = self.enum_tparams.get(parts[0]) or []
            if payload is not None:
                # Tuple enum variant used as a constructor function item (e.g. `.map(Msg::Num)`).
                e.fn_item_kind = "variant"
                if decl_tps:
                    names = [tp.name for tp in decl_tps]
                    ret_ty = f"{parts[0]}<{','.join('?' for _ in names)}>"
                else:
                    ret_ty = parts[0]
                return f"fn({','.join(payload)})->{ret_ty}"
            if decl_tps:
                names = [tp.name for tp in decl_tps]
                if hint is not None:
                    hh, hargs = type_head(base(hint))
                    if hh == parts[0] and hargs is not None and len(hargs) == len(names):
                        self.check_type_bounds(parts[0], hargs, e.span)
                        return f"{parts[0]}<{','.join(hargs)}>"
                return f"{parts[0]}<?>"
            return parts[0]
        raise CompileError(
            f"cannot find value `{'::'.join(parts)}` in this scope",
            code="E0425", span=e.span)

    def _check_unary(self, e, hint=None):
        op = e.op
        if op == "-":
            if isinstance(e.expr, A.IntLit) and (
                    not getattr(e.expr, "suffix", "") or is_int(e.expr.suffix)):
                ty = self._int_lit_type(e.expr, hint)
                self._check_int_range(-e.expr.value, ty, e.span)
                e.expr.ty = ty
                return ty
            t = base(self.check_expr(e.expr, hint=hint))
            if not is_numeric(t):
                self.type_mismatch("i64", t, e.expr.span)
            if is_int(t):
                bits, signed = int_spec(t)
                lo, hi = (-(1 << (bits - 1)), (1 << (bits - 1)) - 1) if signed else (0, (1 << bits) - 1)
                v = getattr(e.expr, "value", None) if isinstance(e.expr, A.IntLit) else None
                if v is not None and not (lo <= -v <= hi):
                    raise CompileError(
                        f"literal out of range for `{t}`", span=e.span,
                        labels=[Label(e.span, f"this integer literal is too large for `{t}`", True)])
            return t
        if op == "!":
            t = base(self.check_expr(e.expr))
            if t != "bool" and not is_int(t):
                self.type_mismatch("bool", t, e.expr.span)
            return t
        if op == "*":
            t = self.check_expr(e.expr)
            if is_ref(t):
                inner = strip_ref_once(t)
                box_inner = unwrap_generic(inner, "Box")
                return box_inner if box_inner is not None else inner
            box_inner = unwrap_generic(t, "Box")
            if box_inner is not None:
                return box_inner
            if (
                isinstance(e.expr, A.Ident)
                and e.expr.name == "self"
                and getattr(self.fn_info, "self_kind", None) in ("ref", "mut")
            ):
                return base(t)
            raise CompileError(f"type `{t}` cannot be dereferenced", code="E0614", span=e.span)
        if op == "&":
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
                self.borrow_shared(inner.name, e.span, holder=self.borrow_target)
                inner.ty = var.type
                return "&" + var.type
            self._borrow_place_root(inner, mutable=False, span=e.span)
            return "&" + base(self.check_expr(inner, hint=base(hint) if hint else None))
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
                self.borrow_mut(inner.name, e.span, holder=self.borrow_target)
                inner.ty = var.type
                if (is_mut_ref(var.type) and hint is not None
                        and is_mut_ref(hint)
                        and not is_mut_ref(strip_ref_once(hint))
                        and compat(var.type, hint)):
                    # `&mut r` where `r: &mut T` and `&mut T` is expected: reborrow
                    return var.type
                return "&mut " + var.type
            self._borrow_place_root(inner, mutable=True, span=e.span)
            return "&mut " + base(self.check_expr(inner, hint=base(hint) if hint else None))
        raise CompileError(f"unsupported unary operator `{op}`")

    def _borrow_place_root(self, inner, mutable, span):
        """Borrow the root local of a place expression (`&v[1..4]`, `&mut p.x`).

        A `let view = &mut v[..];` binds the borrow to `view` so NLL-lite ends
        it at `view`'s last use; inline borrows (arguments, temporaries) only
        check for conflicts / mark `mut` as used.
        """
        root = inner
        while isinstance(root, (A.Field, A.Index)):
            root = root.recv
        if isinstance(root, A.Unary) and root.op == "*":
            root = root.expr
            if isinstance(root, A.Ident):
                var = self.lookup(root.name)
                if var is not None and is_ref(var.type) and not is_mut_ref(var.type):
                    name = root.name
                    if mutable:
                        self._shared_ref_mut_error(name, span, code="E0596")
                    return
        if not isinstance(root, A.Ident) or root.name == "self":
            return
        var = self.lookup(root.name)
        if var is None or is_ref(var.type):
            return
        if mutable:
            if self.borrow_target is not None:
                self.borrow_mut(root.name, span, holder=self.borrow_target)
            else:
                self.require_mut_borrow(root)
        elif self.borrow_target is not None:
            self.borrow_shared(root.name, span, holder=self.borrow_target)

    def _check_cast(self, e):
        src = base(self.check_expr(e.expr))
        dst = e.ty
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

    def _check_binary(self, e):
        op = e.op
        if op in ("<<", ">>"):
            lt = base(self.check_expr(e.left))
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
        lt = base(self.check_expr(e.left))
        r_hint = lt if is_numeric(lt) else None
        rt = base(self.check_expr(e.right, hint=r_hint))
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
        if op in ("==", "!="):
            if compat(lt, rt) or compat(rt, lt):
                return "bool"
            self.type_mismatch(lt, rt, e.right.span)
        if op in ("<", ">", "<=", ">="):
            if lt == rt and (is_numeric(lt) or lt == "char"
                             or (lt in self.cur_tbounds and self.satisfies_bound(lt, "PartialOrd"))):
                return "bool"
            if lt in ("str", "String") and rt in ("str", "String"):
                return "bool"
            if lt == rt and lt in self.cur_tbounds:
                raise CompileError(
                    f"cannot apply operator `{op}` to type parameter `{lt}` in this compiler",
                    code="E0369", span=e.span,
                    labels=[Label(e.left.span, f"`{lt}` is not known to be ordered here", True)],
                    help=f"consider adding a bound: `{lt}: PartialOrd`")
            self.type_mismatch(lt, rt, e.right.span)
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

    def _check_field(self, e):
        rt = base(self.check_expr(e.recv))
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
            note=f"available fields: {avail}" if avail else None)

    def _check_index(self, e, hint=None):
        recv_hint = None
        if isinstance(e.index, A.Range) and hint is not None:
            hsl = slice_elem(base(hint))
            if hsl is not None and hsl != "?":
                recv_hint = f"Vec<{hsl}>"
                if isinstance(e.recv, A.Ident):
                    self._refine_flex_collection(e.recv.name, recv_hint)
        rt = base(self.check_expr(e.recv, hint=recv_hint))
        if isinstance(e.index, A.Range):
            rng = e.index
            if rng.start is not None:
                st = base(self.check_expr(rng.start))
                if not is_int(st):
                    self.type_mismatch("usize", st, rng.start.span)
            if rng.end is not None:
                et = base(self.check_expr(rng.end))
                if not is_int(et):
                    self.type_mismatch("usize", et, rng.end.span)
            if unwrap_generic(rt, "Vec") is not None:
                e.slice_kind = "vec"
                return f"[{unwrap_generic(rt, 'Vec')}]"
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
        it = base(self.check_expr(e.index))
        vec_elem = unwrap_generic(rt, "Vec")
        if vec_elem is not None:
            if not is_int(it):
                self.type_mismatch("usize", it, e.index.span)
            return vec_elem
        ap = array_parts(rt)
        if ap is not None:
            if not is_int(it):
                self.type_mismatch("usize", it, e.index.span)
            return ap[0]
        sl = slice_elem(rt)
        if sl is not None:
            if not is_int(it):
                self.type_mismatch("usize", it, e.index.span)
            return sl
        raise CompileError(
            f"type `{rt}` cannot be indexed (only `Vec<T>`, arrays and slices support indexing in this compiler)",
            span=e.span)

    def _check_closure(self, e, hint=None, params=None):
        """Check a closure literal. Parameter types come from the annotation,
        from an expected function type (`hint`), or from an adapter's element
        type (`params`). Returns the closure's `fn(...)->...` type."""
        expected = params
        if expected is None and hint is not None and is_fn_type(hint):
            expected = fn_type_parts(hint)[0]
        if expected is not None and len(e.params) != len(expected):
            n = len(expected)
            raise CompileError(
                f"closure is expected to take {n} argument{'s' if n != 1 else ''}, "
                f"but it takes {len(e.params)}",
                code="E0593", span=e.span,
                labels=[Label(e.span, f"expected a closure that takes {n} argument{'s' if n != 1 else ''}", True)])
        ptys = []
        for i, p in enumerate(e.params):
            pty = p.ty
            if pty is None and expected is not None:
                cand = expected[i]
                if cand and (is_infer_var(cand) or not unknown(cand)):
                    pty = cand
            if pty is None or (unknown(pty) and not is_infer_var(pty)):
                shown = p.name if p.name else "_"
                raise CompileError(
                    "type annotations needed", code="E0282", span=p.span,
                    labels=[Label(p.span, "cannot infer type", True)],
                    help=f"consider giving this closure parameter an explicit type: `|{shown}: i64|`")
            ptys.append(pty)
        marker = len(self.borrows)
        outer = {id(v) for scope in self.scopes for v in scope.values()}
        outer_vars = [v for scope in self.scopes for v in scope.values()]
        before_state = {id(v): (v.mut_used, v.moved) for v in outer_vars}
        self.closure_outer.append(outer)
        self.scopes.append({})
        try:
            for p, pty in zip(e.params, ptys):
                if p.pat is not None:
                    self._check_pattern(p.pat, pty)
                else:
                    self.scopes[-1][p.name] = self.bind_var(p.name, pty, False, p.span)
            if isinstance(e.body, A.BlockExpr):
                rt = self.check_block(e.body.block)
            else:
                rt = self.check_expr(e.body)
        finally:
            self.scopes.pop()
            self.closure_outer.pop()
            del self.borrows[marker:]
        mutated = any(v.mut_used and not before_state[id(v)][0]
                      for v in outer_vars if id(v) in before_state)
        consumed = any(v.moved and not before_state[id(v)][1] and not self.type_is_copy(v.type)
                       for v in outer_vars if id(v) in before_state)
        e.closure_kind = "once" if consumed else ("mut" if mutated else "fn")
        if getattr(e, "move", False):
            # `move` closures take ownership of every captured value; non-Copy
            # captures become moved for the rest of the enclosing scope.
            pnames = {p.name for p in e.params if p.name}
            for nm in self._captured_idents(e.body):
                if nm in pnames:
                    continue
                var = self.lookup(nm)
                if var is None:
                    continue
                if var.moved and not self.unsafe_depth:
                    self.moved_use_error(nm, var, e.span)
                if not self.type_is_copy(var.type) and not var.moved:
                    var.moved = True
                    var.moved_at = e.span
        if not consumed:
            cap_names = set()
            pnames = {p.name for p in e.params if p.name}
            for nm in self._captured_idents(e.body):
                if nm in pnames:
                    continue
                v = self.lookup(nm)
                if v is not None and id(v) in outer and not self.type_is_copy(v.type):
                    cap_names.add(nm)
            if cap_names and self._closure_moves_value(e.body, cap_names):
                consumed = True
                e.closure_kind = "once"
        e.param_types = ptys
        e.ret_ty = rt
        return f"fn({','.join(ptys)})->{rt}"

    def _closure_moves_value(self, node, names):
        import dataclasses as _dc
        if isinstance(node, A.Ident):
            return node.name in names
        if isinstance(node, (A.MethodCall,)):
            if self._closure_moves_value(node.recv, names) and not isinstance(node.recv, A.Ident):
                return True
            if isinstance(node.recv, A.Ident) and node.recv.name in names:
                pass
            else:
                if self._closure_moves_value(node.recv, names):
                    return True
            for a in node.args:
                if self._closure_moves_value(a, names):
                    return True
            return False
        if isinstance(node, A.Field):
            if isinstance(node.recv, A.Ident) and node.recv.name in names:
                return False
            return self._closure_moves_value(node.recv, names)
        if isinstance(node, A.Unary) and node.op in ("&", "&mut"):
            return False
        if isinstance(node, (list, tuple)):
            return any(self._closure_moves_value(x, names) for x in node)
        if isinstance(node, dict):
            return any(self._closure_moves_value(x, names) for x in node.values())
        if _dc.is_dataclass(node) and not isinstance(node, type):
            for f in _dc.fields(node):
                if f.name in ("span", "ty", "pat"):
                    continue
                v = getattr(node, f.name, None)
                if isinstance(v, (list, tuple, dict)) or _dc.is_dataclass(v):
                    if self._closure_moves_value(v, names):
                        return True
        return False

    def _captured_idents(self, node, out=None):
        """Best-effort list of identifier names referenced by an expression."""
        import dataclasses as _dc
        if out is None:
            out = []
        if isinstance(node, A.Ident):
            out.append(node.name)
            return out
        if isinstance(node, (list, tuple)):
            for x in node:
                self._captured_idents(x, out)
            return out
        if isinstance(node, dict):
            for x in node.values():
                self._captured_idents(x, out)
            return out
        if _dc.is_dataclass(node) and not isinstance(node, type):
            for f in _dc.fields(node):
                if f.name in ("span", "ty"):
                    continue
                v = getattr(node, f.name, None)
                if isinstance(v, (list, tuple, dict)) or _dc.is_dataclass(v):
                    self._captured_idents(v, out)
        return out

    def _check_collection_iter(self, e, rt):
        """Handle `.iter()` / `.into_iter()` on `HashSet`, `HashMap`, and `BTreeMap`."""
        name = e.name
        if name not in ("iter", "into_iter"):
            return None
        resolved = base(self.resolve_ty(rt))
        head, rargs = type_head(resolved)
        if head == "HashSet" and rargs is not None and len(rargs) == 1:
            self._arity(0, e.args, e, f"method `{name}`")
            elem = self.resolve_ty(rargs[0])
            e.call_kind = "builtin"
            return f"Iter<{elem}>"
        if head in ("HashMap", "BTreeMap") and rargs is not None and len(rargs) == 2:
            self._arity(0, e.args, e, f"method `{name}`")
            kt = self.resolve_ty(rargs[0])
            vt = self.resolve_ty(rargs[1])
            e.call_kind = "builtin"
            return f"Iter<({kt},{vt})>"
        return None

    @staticmethod
    def _unwrap_iter_elem(ty):
        if ty == "Chars":
            return "char"
        for prefix in (
            "Iter<", "Once<", "iter::Once<", "std::iter::Once<",
            "IntoIter<", "vec::IntoIter<", "std::vec::IntoIter<",
        ):
            if ty.startswith(prefix) and ty.endswith(">"):
                return ty[len(prefix):-1]
        return None

    def _adapter_closure_arg(self, e, elem, what):
        self._arity(1, e.args, e, f"method `{what}`")
        cl = e.args[0]
        if not isinstance(cl, A.Closure):
            t = self.check_expr(cl, hint=f"fn({elem})->?")
            if is_fn_type(t):
                ptys, ret = fn_type_parts(t)
                if len(ptys) != 1:
                    raise CompileError(
                        f"the method `{what}` expects a 1-argument function, found `{t}`",
                        code="E0593", span=cl.span)
                if not compat(ptys[0], elem):
                    self.type_mismatch(ptys[0], base(elem), cl.span)
                cl.ty = t
                return cl, ret
            bt = base(t)
            raise CompileError(
                f"the method `{what}` expects a closure here, found `{bt}`",
                code="E0277", span=cl.span,
                labels=[Label(cl.span, f"`{bt}` is not a closure", True)],
                help="write a closure like `|x| x * 2`")
        t = self._check_closure(cl, params=[elem])
        cl.ty = t
        return cl, fn_type_parts(t)[1]

    def _adapter_map(self, e, elem, it_t, hint):
        _cl, ret = self._adapter_closure_arg(e, elem, "map")
        e.call_kind = "builtin"
        return f"Iter<{ret}>"

    def _adapter_filter(self, e, elem, it_t, hint):
        cl, ret = self._adapter_closure_arg(e, elem, "filter")
        if ret != "bool":
            self.type_mismatch("bool", base(ret), cl.body.span)
        e.call_kind = "builtin"
        return it_t

    def _adapter_filter_map(self, e, elem, it_t, hint):
        cl, ret = self._adapter_closure_arg(e, elem, "filter_map")
        inner_opt = unwrap_generic(ret, "Option")
        if inner_opt is None:
            self.type_mismatch("Option<_>", base(ret), cl.body.span)
            inner_opt = "?"
        e.call_kind = "builtin"
        return f"Iter<{inner_opt}>"

    def _adapter_fold(self, e, elem, it_t, hint):
        args = e.args
        self._arity(2, args, e, "method `fold`")
        acc_ty = base(self.check_expr(args[0]))
        cl = args[1]
        if not isinstance(cl, A.Closure):
            t = base(self.check_expr(cl))
            raise CompileError(
                f"the method `fold` expects a closure here, found `{t}`",
                code="E0277", span=cl.span,
                labels=[Label(cl.span, f"`{t}` is not a closure", True)],
                help="write a closure like `|acc, x| acc + x`")
        t = self._check_closure(cl, params=[acc_ty, elem])
        cl.ty = t
        ret = fn_type_parts(t)[1]
        if not compat(acc_ty, ret):
            self.type_mismatch(acc_ty, base(ret), cl.body.span)
        self.move_if_needed(args[0])
        e.call_kind = "builtin"
        return acc_ty

    def _adapter_scan(self, e, elem, it_t, hint):
        args = e.args
        self._arity(2, args, e, "method `scan`")
        init_t = base(self.check_expr(args[0]))
        cl = args[1]
        if not isinstance(cl, A.Closure):
            t = base(self.check_expr(cl))
            raise CompileError(
                f"the method `scan` expects a closure here, found `{t}`",
                code="E0277", span=cl.span,
                labels=[Label(cl.span, f"`{t}` is not a closure", True)],
                help="write a closure like `|state, x| Some(x)`")
        t = self._check_closure(cl, params=[f"&mut {init_t}", elem])
        cl.ty = t
        ret = fn_type_parts(t)[1]
        inner_opt = unwrap_generic(ret, "Option")
        if inner_opt is None:
            self.type_mismatch("Option<_>", base(ret), cl.body.span)
            inner_opt = "?"
        self.move_if_needed(args[0])
        e.call_kind = "builtin"
        return f"Iter<{inner_opt}>"

    def _adapter_other_iter(self, e, elem, what):
        self._arity(1, e.args, e, f"method `{what}`")
        ot = base(self.resolve_ty(self.check_expr(e.args[0])))
        oel = self._unwrap_iter_elem(ot)
        if oel is None:
            raise CompileError(
                f"the method `{what}` expects an iterator, found `{ot}`",
                code="E0277", span=e.args[0].span)
        return ot, oel

    def _adapter_chain(self, e, elem, it_t, hint):
        ot, oel = self._adapter_other_iter(e, elem, "chain")
        if not (compat(elem, oel) or compat(oel, elem) or "?" in oel or "?" in elem):
            self.type_mismatch(f"Iter<{elem}>", ot, e.args[0].span)
        e.call_kind = "builtin"
        return it_t

    def _adapter_zip(self, e, elem, it_t, hint):
        _ot, oel = self._adapter_other_iter(e, elem, "zip")
        e.call_kind = "builtin"
        return f"Iter<({elem},{oel})>"

    def _adapter_eq(self, e, elem, it_t, hint):
        ot, oel = self._adapter_other_iter(e, elem, "eq")
        if not (compat(elem, oel) or compat(oel, elem) or "?" in oel or "?" in elem):
            self.type_mismatch(f"Iter<{elem}>", ot, e.args[0].span)
        e.call_kind = "builtin"
        return "bool"

    def _adapter_sum(self, e, elem, it_t, hint):
        self._arity(0, e.args, e, "method `sum`")
        if not is_numeric(elem):
            raise CompileError(
                f"the trait `Sum` is not implemented for `{elem}`",
                code="E0277", span=e.span,
                labels=[Label(e.span, f"`{elem}` values cannot be summed in this compiler", True)])
        e.call_kind = "builtin"
        return elem

    def _adapter_collect(self, e, elem, it_t, hint):
        self._arity(0, e.args, e, "method `collect`")
        e.call_kind = "builtin"
        target = self.norm_type(e.turbofish[0]) if e.turbofish else (base(hint) if hint is not None else None)
        if target is not None:
            target = self.resolve_ty(target)
            thead, targs = type_head(target)
            helper = self.resolve_from_iter(target, elem)
            if thead == "HashSet":
                e.from_iter_fn = helper or "_rp_collect_set"
                if targs and len(targs) == 1 and not unknown(targs[0]):
                    t_el = base(targs[0])
                    if not (compat(t_el, elem) or compat(elem, t_el) or "?" in elem):
                        self.type_mismatch(f"HashSet<{t_el}>", f"HashSet<{elem}>", e.span)
                    return f"HashSet<{t_el}>"
                return f"HashSet<{elem}>"
            if helper is not None:
                e.from_iter_fn = helper
                if thead == "Vec":
                    return f"Vec<{elem}>"
                if thead in ("HashMap", "BTreeMap"):
                    if not is_tuple(elem) or len(tuple_elems(elem)) != 2:
                        self.type_mismatch("(K,V)", elem, e.span)
                    k_ty, v_ty = tuple_elems(elem)
                    return f"{thead}<{base(k_ty)},{base(v_ty)}>"
                return target
            if not unknown(target) and target != "()":
                raise CompileError(
                    f"a value of type `{target}` cannot be built from an iterator over elements of type `{elem}`",
                    code="E0277", span=e.span,
                    labels=[Label(e.span, f"value of type `{target}` cannot be built from `Iter<{elem}>`", True)],
                    help="consider collecting into `Vec<_>`, `String`, `HashMap<_, _>`, `BTreeMap<_, _>`, or `HashSet<_>`")
        e.from_iter_fn = self.resolve_from_iter(f"Vec<{elem}>", elem)
        return f"Vec<{elem}>"

    def _adapter_pred(self, e, elem, it_t, hint):
        cl, ret = self._adapter_closure_arg(e, elem, e.name)
        if ret != "bool":
            self.type_mismatch("bool", base(ret), cl.body.span)
        e.call_kind = "builtin"
        return "bool"

    def _adapter_for_each(self, e, elem, it_t, hint):
        self._adapter_closure_arg(e, elem, "for_each")
        e.call_kind = "builtin"
        return "()"

    def _adapter_take_skip(self, e, elem, it_t, hint):
        self._arity(1, e.args, e, f"method `{e.name}`")
        n = base(self.check_expr(e.args[0]))
        if not is_int(n):
            self.type_mismatch("usize", n, e.args[0].span)
        e.call_kind = "builtin"
        return it_t

    _ADAPTER_HANDLERS = {
        "map": _adapter_map,
        "filter": _adapter_filter,
        "filter_map": _adapter_filter_map,
        "fold": _adapter_fold,
        "scan": _adapter_scan,
        "chain": _adapter_chain,
        "zip": _adapter_zip,
        "eq": _adapter_eq,
        "sum": _adapter_sum,
        "collect": _adapter_collect,
        "all": _adapter_pred,
        "any": _adapter_pred,
        "for_each": _adapter_for_each,
        "take": _adapter_take_skip,
        "skip": _adapter_take_skip,
    }

    _SIMPLE_ADAPTERS = {
        "enumerate": lambda elem, it_t: f"Iter<(usize,{elem})>",
        "last": lambda elem, it_t: f"Option<{elem}>",
        "count": lambda elem, it_t: "i64",
        "rev": lambda elem, it_t: it_t,
    }

    def _check_adapter(self, e, elem, hint=None):
        """Eager iterator adapters on `Iter<T>` / `Chars`. Returns the result
        type, or None when `e.name` is not an adapter."""
        name = e.name
        elem = self.resolve_ty(elem)
        it_t = f"Iter<{elem}>"
        handler = self._ADAPTER_HANDLERS.get(name)
        if handler is not None:
            return handler(self, e, elem, it_t, hint)
        simple = self._SIMPLE_ADAPTERS.get(name)
        if simple is not None:
            self._arity(0, e.args, e, f"method `{name}`")
            e.call_kind = "builtin"
            return simple(elem, it_t)
        return None

    def _struct_subst(self, name, type_str):
        """Map a generic struct's declared type params to the args in `type_str`."""
        decl_tps = self.struct_tparams.get(name) or []
        if not decl_tps:
            return {}
        args = type_head(base(type_str))[1] or ["?" for _ in decl_tps]
        if len(args) != len(decl_tps):
            return {}
        return {tp.name: a for tp, a in zip(decl_tps, args)}

    def _check_write_macro(self, e):
        marker = len(self.borrows)
        try:
            tt = self.check_expr(e.target)
            bt = base(tt)
            writable = ("String", "File", "Stdout", "Stderr", "io::Stdout", "io::Stderr")
            if bt == "String" and not is_mut_ref(tt):
                self.type_mismatch("&mut String", tt, e.target.span)
            elif bt not in writable:
                raise CompileError(
                    f"cannot write to `{tt}`", code="E0277", span=e.target.span,
                    labels=[Label(e.target.span, f"`{tt}` does not implement `Write`", True)],
                    help="write target must be `&mut String`, `File`, `io::Stdout`, or `io::Stderr`")
            for a in e.args:
                self.check_expr(a)
            if e.fmt is not None:
                try:
                    parts = parse_format(e.fmt)
                except ValueError as ex:
                    raise CompileError(str(ex), span=e.span)
                slots = sum(1 for p in parts if p[0] == "slot" and p[1] == "")
                captures = [p[1] for p in parts if p[0] == "slot" and p[1]]
                if slots != len(e.args):
                    was = "was" if len(e.args) == 1 else "were"
                    raise CompileError(
                        f"{slots} positional argument{'s' if slots != 1 else ''} in format string, "
                        f"but there {was} {len(e.args)} argument{'s' if len(e.args) != 1 else ''}",
                        span=e.span)
                for cname in captures:
                    var = self.lookup(cname)
                    if var is None:
                        raise CompileError(
                            f"cannot find value `{cname}` in this scope", code="E0425", span=e.span,
                            labels=[Label(e.span, "not found in this scope", True)],
                            help=f"inline format captures only see local variables; declare `{cname}` or pass it as an argument")
                    if var.moved and not self.unsafe_depth:
                        self.moved_use_error(cname, var, e.span)
            return "Result<(),io::Error>"
        finally:
            del self.borrows[marker:]

    def _check_macro(self, e, hint=None):
        marker = len(self.borrows)
        try:
            return self._check_macro_inner(e, hint=hint)
        finally:
            del self.borrows[marker:]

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
                rt = base(self.check_expr(e.args[1]))
                if not (compat(lt, rt) or compat(rt, lt)):
                    self.type_mismatch(lt, rt, e.args[1].span)
            fmt_args = e.args[offset:]
            if e.fmt is not None:
                try:
                    parts = parse_format(e.fmt)
                except ValueError as ex:
                    raise CompileError(str(ex), span=e.span)
                slots = sum(1 for p in parts if p[0] == "slot" and p[1] == "")
                if slots != len(fmt_args):
                    was = "was" if len(fmt_args) == 1 else "were"
                    raise CompileError(
                        f"{slots} positional argument{'s' if slots != 1 else ''} in format string, "
                        f"but there {was} {len(fmt_args)} argument{'s' if len(fmt_args) != 1 else ''}",
                        span=e.span)
                for p in parts:
                    if p[0] == "slot" and p[1]:
                        cname = p[1]
                        var = self.lookup(cname)
                        if var is None:
                            raise CompileError(
                                f"cannot find value `{cname}` in this scope", code="E0425", span=e.span,
                                labels=[Label(e.span, "not found in this scope", True)])
                        if var.moved and not self.unsafe_depth:
                            self.moved_use_error(cname, var, e.span)
                for a in fmt_args:
                    self.check_expr(a)
            return "()"
        if name in ("println", "print", "eprintln", "eprint", "format", "panic", "unreachable"):
            fmt = e.fmt or ""
            for a in e.args:
                self.check_expr(a)      # no moves: formatting borrows its args
            try:
                parts = parse_format(fmt)
            except ValueError as ex:
                raise CompileError(str(ex), span=e.span)
            slots = sum(1 for p in parts if p[0] == "slot" and p[1] == "")
            captures = [p[1] for p in parts if p[0] == "slot" and p[1]]
            if slots != len(e.args):
                was = "was" if len(e.args) == 1 else "were"
                raise CompileError(
                    f"{slots} positional argument{'s' if slots != 1 else ''} in format string, "
                    f"but there {was} {len(e.args)} argument{'s' if len(e.args) != 1 else ''}",
                    span=e.span)
            for cname in captures:
                var = self.lookup(cname)
                if var is None:
                    raise CompileError(
                        f"cannot find value `{cname}` in this scope", code="E0425", span=e.span,
                        labels=[Label(e.span, "not found in this scope", True)],
                        help=f"inline format captures only see local variables; declare `{cname}` or pass it as an argument")
                if var.moved and not self.unsafe_depth:
                    self.moved_use_error(cname, var, e.span)
            if name == "format":
                return "String"
            if name in ("panic", "unreachable"):
                return "!"
            return "()"
        if name == "vec":
            elem_hint = unwrap_generic(base(hint), "Vec") if hint is not None else None
            if elem_hint == "?":
                elem_hint = None
            if e.repeat:
                if len(e.args) != 2:
                    raise CompileError("malformed `vec![value; count]`", span=e.span)
                vt = self.check_expr(e.args[0], hint=elem_hint)
                self.move_if_needed(e.args[0])
                nt = base(self.check_expr(e.args[1]))
                if not is_int(nt):
                    self.type_mismatch("usize", nt, e.args[1].span)
                return f"Vec<{vt}>"
            if not e.args:
                return f"Vec<{self.fresh_infer()}>"
            ts = [self.check_expr(e.args[0], hint=elem_hint)]
            rest_hint = elem_hint
            if rest_hint is None and not unknown(base(ts[0])):
                if isinstance(e.args[0], A.IntLit) and getattr(e.args[0], "suffix", ""):
                    rest_hint = base(ts[0])
                elif not is_int(base(ts[0])):
                    rest_hint = base(ts[0])
            ts += [self.check_expr(a, hint=rest_hint) for a in e.args[1:]]
            if elem_hint is not None:
                for i, t in enumerate(ts):
                    if not compat(elem_hint, t) and self._dyn_coerce(elem_hint, t, e.args[i].span):
                        ts[i] = elem_hint
            first = ts[0]
            for a, t in zip(e.args[1:], ts[1:]):
                if not compat(first, t):
                    if elem_hint is not None and self._dyn_coerce(elem_hint, t, a.span):
                        continue
                    self.type_mismatch(first, base(t), a.span)
            for a in e.args:
                self.move_if_needed(a)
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
        fields_def = self.structs.get(e.name)
        if fields_def is None:
            raise CompileError(
                f"cannot find struct, variant or union type `{e.name}` in this scope",
                code="E0422", span=e.span)
        defmap = dict(fields_def)
        decl_tps = self.struct_tparams.get(e.name) or []
        tnames = [tp.name for tp in decl_tps]
        tmap = {}
        if decl_tps and hint is not None:
            hh, hargs = type_head(base(hint))
            if hh == e.name and hargs is not None and len(hargs) == len(tnames):
                for n, a in zip(tnames, hargs):
                    self.unify(n, a, tmap, tnames, e.span)
        seen = {}
        for fname, fexpr in e.fields:
            if fname not in defmap:
                raise CompileError(
                    f"struct `{e.name}` has no field named `{fname}`",
                    code="E0560", span=getattr(fexpr, "span", e.span))
            if fname in seen:
                raise CompileError(
                    f"field `{fname}` specified more than once", code="E0062", span=fexpr.span)
            if not self._field_visible(e.name, fname):
                raise CompileError(
                    f"field `{fname}` of struct `{self.struct_display.get(e.name, e.name)}` is private",
                    code="E0451", span=getattr(fexpr, "span", e.span),
                    labels=[Label(getattr(fexpr, "span", e.span), "private field", True)])
            expected = subst_type(defmap[fname], tmap)
            hint_f = expected if not mentions_typevar(expected, tnames) else None
            t = self.check_expr(fexpr, hint=hint_f)
            self.unify(defmap[fname], t, tmap, tnames, fexpr.span)
            self.move_if_needed(fexpr)
            seen[fname] = t
        missing = [f for f, _ in fields_def if f not in seen]
        if missing:
            names = ", ".join(f"`{m}`" for m in missing)
            raise CompileError(
                f"missing field{'s' if len(missing) != 1 else ''} {names} in initializer of `{e.name}`",
                code="E0063", span=e.span,
                labels=[Label(e.span, f"missing field{'s' if len(missing) != 1 else ''} {names}", True)])
        if tnames:
            unresolved = [n for n in tnames if n not in tmap]
            if unresolved:
                unames = ", ".join(f"`{n}`" for n in unresolved)
                raise CompileError(
                    "type annotations needed", code="E0282", span=e.span,
                    labels=[Label(e.span, f"cannot infer type parameter {unames}", True)],
                    help=f"this compiler has no turbofish; annotate the binding, e.g. `let x: {e.name}<i64> = ...`")
            self.check_tp_bounds(decl_tps, tmap, e.span)
            return e.name + "<" + ",".join(subst_type(n, tmap) for n in tnames) + ">"
        return e.name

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
        if compat(then_t, els_t):
            return then_t
        if compat(els_t, then_t):
            return els_t
        raise CompileError(
            f"`{kind}` and `else` have incompatible types", code="E0308", span=e.span,
            labels=[Label(then_span, f"expected `{base(then_t)}`, found `{base(els_t)}`", False)])

    def _check_if(self, e, hint=None):
        ct = base(self.check_expr(e.cond))
        if ct != "bool":
            self.type_mismatch("bool", ct, e.cond.span)
        snap = self.snapshot_moved()
        then_t = self.check_block(e.then, tail_hint=hint)
        then_snap = self.snapshot_moved()
        self.restore_moved(snap)
        if e.els is None:
            self.merge_moved(snap, then_snap, snap)
            if then_t not in ("()", "!"):
                raise CompileError(
                    "`if` may be missing an `else` clause", code="E0317", span=e.span,
                    labels=[Label(e.span, f"expected `()`, found `{base(then_t)}`", True),
                            Label(e.span, "`if` expressions without `else` evaluate to `()`", False)],
                    help="add an `else` clause, or turn the tail expression into a statement with `;`")
            return "()"
        els_hint = hint if hint is not None else (then_t if then_t != "!" else None)
        els_t = self.check_block(e.els, tail_hint=els_hint)
        els_snap = self.snapshot_moved()
        self.merge_moved(snap, then_snap, els_snap)
        if hint is None:
            if base(els_t) == self.DEFAULT_INT and is_int(then_t) and base(then_t) != self.DEFAULT_INT:
                els_t = self._coerce_block_default_int(e.els, els_t, then_t)
            elif base(then_t) == self.DEFAULT_INT and is_int(els_t) and base(els_t) != self.DEFAULT_INT:
                then_t = self._coerce_block_default_int(e.then, then_t, els_t)
        return self._join_branches("if", then_t, e.then.span, els_t, e.els.span, e)

    def _check_if_let(self, e, hint=None):
        vt = base(self.check_expr(e.value))
        if self._pat_moves(e.pattern):
            self.move_if_needed(e.value)
        snap = self.snapshot_moved()
        self.scopes.append({})
        try:
            self._check_pattern(e.pattern, vt)
            then_t = self.check_block(e.then, tail_hint=hint)
        finally:
            self.scopes.pop()
        then_snap = self.snapshot_moved()
        self.restore_moved(snap)
        if e.els is None:
            self.merge_moved(snap, then_snap, snap)
            if then_t not in ("()", "!"):
                raise CompileError(
                    "`if let` may be missing an `else` clause", code="E0317", span=e.span,
                    labels=[Label(e.span, f"expected `()`, found `{base(then_t)}`", True),
                            Label(e.span, "`if let` expressions without `else` evaluate to `()`", False)],
                    help="add an `else` clause, or turn the tail expression into a statement with `;`")
            return "()"
        els_hint = hint if hint is not None else (then_t if then_t != "!" else None)
        els_t = self.check_block(e.els, tail_hint=els_hint)
        els_snap = self.snapshot_moved()
        self.merge_moved(snap, then_snap, els_snap)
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
        for it, eh in zip(e.items, elem_hints):
            ts.append(self.check_expr(it, hint=eh))
            self.move_if_needed(it)
        return "(" + ",".join(ts) + ")"

    def _check_array(self, e, hint=None):
        elem_hint = None
        if hint is not None:
            hb = base(hint)
            hap = array_parts(hb)
            if hap is not None:
                elem_hint = hap[0]
            elif slice_elem(hb) is not None:
                elem_hint = slice_elem(hb)
            elif unwrap_generic(hb, "Vec") is not None:
                elem_hint = unwrap_generic(hb, "Vec")
            if elem_hint == "?":
                elem_hint = None
        if e.repeat:
            vt = self.check_expr(e.items[0], hint=elem_hint)
            nt = base(self.check_expr(e.items[1]))
            if not is_int(nt):
                self.type_mismatch("usize", nt, e.items[1].span)
            cnt = e.items[1]
            if isinstance(cnt, A.IntLit):
                n = cnt.value
            elif isinstance(cnt, A.Ident) and cnt.name in self.consts:
                n = self.consts[cnt.name][1]
            else:
                raise CompileError(
                    "array repeat count must be a constant integer literal in this compiler",
                    code="E0435", span=cnt.span,
                    labels=[Label(cnt.span, "not a constant", True)])
            if n < 0:
                raise CompileError(
                    "array repeat count must be non-negative", span=e.items[1].span,
                    labels=[Label(e.items[1].span, "negative repeat count", True)])
            if not self.type_is_copy(vt):
                raise CompileError(
                    f"the trait bound `{base(vt)}: Copy` is not satisfied",
                    code="E0277", span=e.items[0].span,
                    labels=[Label(e.items[0].span,
                                  f"the trait `Copy` is not implemented for `{base(vt)}`", True),
                            Label(e.span, "required by a repeat expression", False)],
                    note="the repeat expression `[value; n]` requires `Copy`",
                    help=f"add `#[derive(Copy)]` to `{base(vt)}` or build a `Vec` with `vec![...]`")
            return f"[{base(vt)};{n}]"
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
        ts = [self.check_expr(e.items[0], hint=elem_hint)]
        rest_hint = elem_hint
        if rest_hint is None and not unknown(base(ts[0])):
            if isinstance(e.items[0], A.IntLit) and getattr(e.items[0], "suffix", ""):
                rest_hint = base(ts[0])
            elif not is_int(base(ts[0])):
                rest_hint = base(ts[0])
        for a in e.items[1:]:
            ts.append(self.check_expr(a, hint=rest_hint))
        if elem_hint is not None:
            for i, t in enumerate(ts):
                if not compat(elem_hint, t) and self._dyn_coerce(elem_hint, t, e.items[i].span):
                    ts[i] = elem_hint
        first = base(ts[0])
        for a, t in zip(e.items[1:], ts[1:]):
            if not compat(first, t):
                if elem_hint is not None and self._dyn_coerce(elem_hint, t, a.span):
                    continue
                self.type_mismatch(first, base(t), a.span)
        for a in e.items:
            self.move_if_needed(a)
        return f"[{first};{len(e.items)}]"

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
            sub = getattr(pat, "subpat", None)
            if isinstance(pat, A.PatIdent) and sub is not None:
                return self._cover_of(sub)
            return ("wild",)
        if isinstance(pat, A.PatOr):
            return ("or", [self._cover_of(a) for a in pat.alts])
        if isinstance(pat, A.PatTuple):
            return ("ctor", "tuple", [self._cover_of(x) for x in pat.items])
        if isinstance(pat, A.PatLit):
            if pat.kind == "bool":
                return ("ctor", "true" if pat.value else "false", [])
            return ("lit", pat.kind, pat.value)
        if isinstance(pat, A.PatPath):
            parts = pat.parts
            if len(parts) == 1 and parts[0] in ("None", "Some", "Ok", "Err"):
                return ("ctor", parts[0], [self._cover_of(x) for x in pat.sub])
            if len(parts) == 2:
                return ("ctor", parts[0] + "::" + parts[1],
                        [self._cover_of(x) for x in pat.sub])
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
        if depth > 64:
            return None
        if not tys:
            return [] if not rows else None
        ex = []
        for r in rows:
            if not r:
                continue
            for alt in self._expand_cover(r[0]):
                ex.append([alt] + r[1:])
        rows = ex
        ty = tys[0]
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
        inner = ", ".join(self._fmt_witness(a, True) for a in args)
        return f"{key}({inner})"

    def _check_match(self, e, hint=None):
        st = base(self.check_expr(e.scrut))
        arm_hint = base(hint) if (hint is not None and is_int(base(hint))) else None
        if isinstance(e.scrut, A.Ident) and any(self._pat_moves(a.pattern) for a in e.arms):
            self.move_if_needed(e.scrut)
        rows = []
        arm_types = []
        for arm in e.arms:
            self.scopes.append({})
            try:
                self._check_pattern(arm.pattern, st)
                if arm.guard is not None:
                    gt = base(self.check_expr(arm.guard))
                    if not compat("bool", gt):
                        self.type_mismatch("bool", gt, arm.guard.span)
                    # a guarded arm never counts towards exhaustiveness
                else:
                    rows.append([self._cover_of(arm.pattern)])
                t = self.check_block(arm.body, tail_hint=arm_hint)
                arm_types.append([t, arm.body.span, arm])
                if arm_hint is None and is_int(base(t)) and base(t) != self.DEFAULT_INT:
                    arm_hint = base(t)
            finally:
                self.scopes.pop()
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
            it = self.check_expr(place.expr)
            if not is_mut_ref(it):
                raise CompileError(
                    f"cannot assign through `{it}`: expression is not a mutable reference",
                    code="E0594", span=place.span,
                    labels=[Label(place.span, "cannot assign to this expression", True)])
            place.ty = strip_ref_once(it)
            vt = self.check_expr(value, hint=place.ty)
            if not compat(place.ty, vt):
                self.type_mismatch(place.ty, base(vt), value.span)
            self.move_if_needed(value)
            return "()"
        if isinstance(place, A.Ident):
            var = self.lookup(place.name)
            if var is None:
                raise CompileError(
                    f"cannot find value `{place.name}` in this scope", code="E0425", span=place.span)
            place.ty = var.type
            if not var.mutable:
                raise CompileError(
                    f"cannot assign twice to immutable variable `{place.name}`",
                    code="E0384", span=place.span,
                    labels=[Label(place.span, "cannot assign twice to immutable variable", True)],
                    help=f"consider changing this to be mutable: `let mut {place.name} = ...`")
            var.mut_used = True
            var.used = True
            if e.op is not None:
                prev_target = self.borrow_target
                self.borrow_target = place.name
                try:
                    self._check_compound_rhs(e, var.type, value)
                finally:
                    self.borrow_target = prev_target
                return "()"
            if not self.unsafe_depth:
                for b in self.borrows:
                    if b.name == place.name:
                        raise CompileError(
                            f"cannot assign to `{place.name}` because it is borrowed",
                            code="E0506",
                            labels=[Label(b.span, f"borrow of `{place.name}` occurs here", False),
                                    Label(place.span, f"assignment to borrowed `{place.name}` occurs here", True)])
            prev_target = self.borrow_target
            self.borrow_target = place.name
            try:
                vt = self.check_expr(value, hint=var.type)
            finally:
                self.borrow_target = prev_target
            if not compat(var.type, vt):
                self.type_mismatch(var.type, base(vt), value.span)
            self.move_if_needed(value)
            var.moved = False
            var.moved_at = None
            return "()"
        if isinstance(place, A.Field):
            rt = base(self.check_expr(place.recv))
            head, _args = type_head(rt)
            fields = self.structs.get(head)
            subst = self._struct_subst(head, rt)
            fty = None
            if fields is not None:
                for fn, ft in fields:
                    if fn == place.name:
                        fty = subst_type(ft, subst)
            if fty is None:
                raise CompileError(
                    f"no field `{place.name}` on type `{rt}`", code="E0609", span=place.span)
            place.ty = fty
            root = place.recv
            while isinstance(root, (A.Field, A.Index)):
                root = root.recv
            if isinstance(root, A.Ident):
                v = self.lookup(root.name)
                if v is not None and not v.mutable and not is_mut_ref(v.type):
                    raise CompileError(
                        f"cannot assign to `{root.name}.{place.name}`, as `{root.name}` is not declared as mutable",
                        code="E0594", span=place.span,
                        labels=[Label(place.span, "cannot assign to this expression", True)],
                        help=f"consider changing this to be mutable: `let mut {root.name} = ...`")
                if v is not None:
                    v.mut_used = True
                    v.used = True
            if e.op is not None:
                self._check_compound_rhs(e, fty, value)
                return "()"
            vt = self.check_expr(value, hint=fty)
            if not compat(fty, vt):
                self.type_mismatch(fty, base(vt), value.span)
            self.move_if_needed(value)
            return "()"
        if isinstance(place, A.Index):
            rt = base(self.check_expr(place.recv))
            it = base(self.check_expr(place.index))
            elem = unwrap_generic(rt, "Vec")
            if elem is None:
                ap = array_parts(rt)
                if ap is not None:
                    elem = ap[0]
                else:
                    elem = slice_elem(rt)
                    if elem is None:
                        raise CompileError(
                            f"type `{rt}` cannot be indexed (only `Vec<T>`, arrays and slices support indexing in this compiler)",
                            span=place.span)
            if not is_int(it):
                self.type_mismatch("usize", it, place.index.span)
            place.ty = elem
            root = place.recv
            while isinstance(root, (A.Field, A.Index)):
                root = root.recv
            if isinstance(root, A.Ident):
                v = self.lookup(root.name)
                if v is not None and not v.mutable and not is_mut_ref(v.type):
                    raise CompileError(
                        f"cannot borrow `{root.name}` as mutable, as it is not declared as mutable",
                        code="E0596", span=place.span)
                if v is not None:
                    v.mut_used = True
                    v.used = True
            if e.op is not None:
                self._check_compound_rhs(e, elem, value)
                return "()"
            vt = self.check_expr(value, hint=elem)
            if not compat(elem, vt):
                self.type_mismatch(elem, base(vt), value.span)
            self.move_if_needed(value)
            return "()"
        raise CompileError("invalid left-hand side of an assignment", span=getattr(place, "span", None))
