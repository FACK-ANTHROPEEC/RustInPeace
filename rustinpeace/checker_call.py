"""Calls: free functions, generic inference, methods, trait methods, mini-std."""
from . import ast_nodes as A
from .defaults import default_for, check_default_call
from .comparison import check_ordering
from .diagnostics import CompileError, Label
from .checker_types import (
    unknown,
    array_parts, base, compat, fn_bound_type, fn_type_parts, is_fn_bound, is_float, is_fn_type, is_infer_var, is_int,
    is_numeric, mentions_typevar, slice_elem, split_args, subst_assoc, subst_type, type_head,
)
from .trait_resolve import ResolvedMethod, TraitResolver
from .types import (
    is_mut_ref, is_ref, strip_all_refs, strip_ref_once, unwrap_generic, unwrap_generic_args,
    visible_from,
)

_PARSE_TARGETS = frozenset({
    "i64", "u64", "i32", "u32", "i16", "u16", "i8", "u8",
    "usize", "isize", "i128", "u128", "f64", "f32", "bool", "String", "char",
})

_ITER_PREFIXES = (
    "Iter<",
    "Once<",
    "iter::Once<",
    "std::iter::Once<",
    "IntoIter<",
    "vec::IntoIter<",
    "std::vec::IntoIter<",
)


def _iter_elem_type(rt):
    """Return the yielded element type for built-in iterator types, or None."""
    if rt == "Chars":
        return "char"
    if rt.endswith(">"):
        for prefix in _ITER_PREFIXES:
            if rt.startswith(prefix):
                return rt[len(prefix):-1]
    return None


class CallMixin:
    def _trait_resolver(self):
        """Return a TraitResolver synced with this checker's impl/trait tables."""
        builder = getattr(self, "build_trait_resolver", None)
        if builder is not None:
            return builder()
        return TraitResolver.from_checker(self)

    def _require_byte_vec(self, t, span, expected_desc="Vec<u8>"):
        resolved = self.resolve_ty(t)
        elem = unwrap_generic(resolved, "Vec")
        if elem is not None:
            elem = self.resolve_ty(elem)
            if elem == "u8":
                return True
            if is_infer_var(elem) or elem == "?":
                self.unify_ty(elem, "u8")
                return True
        self.type_mismatch(expected_desc, resolved, span)
        return False

    def _check_call(self, e, hint=None):
        # borrows created by call arguments are temporaries: they end with the call
        outer = {id(b) for b in self.borrows}
        try:
            return self._check_call_inner(e, hint)
        finally:
            self.borrows = [b for b in self.borrows if b.holder or id(b) in outer]

    def _check_call_inner(self, e, hint=None):
        callee, args = e.callee, e.args
        if isinstance(callee, A.Ident):
            return self._check_ident_call(e, callee, args, hint=hint)
        if isinstance(callee, A.Path):
            return self._check_path_call(e, callee, args, hint=hint)
        self.check_expr(callee)
        raise CompileError("this expression is not callable", code="E0618", span=e.span)

    def _check_closure_var_call(self, cvar, name, callee, args, e, ptys, rty,
                                check_moved=False, hint=None):
        cvar.used = True
        ckind = getattr(cvar, "closure_kind", None)
        if ckind == "mut" and not cvar.mutable:
            raise CompileError(
                f"cannot borrow `{name}` as mutable, as it is not declared as mutable",
                code="E0596", span=callee.span,
                labels=[Label(callee.span, f"cannot borrow `{name}` as mutable", True)],
                help=f"consider changing this to be mutable: `let mut {name} = ...`")
        if ckind is not None:
            cvar.mut_used = True
        if check_moved and (cvar.moved or ckind == "once") and not self.unsafe_depth:
            if cvar.moved:
                self.moved_use_error(name, cvar, callee.span)
        if ckind == "once" and check_moved:
            cvar.moved = True
            cvar.moved_at = e.span
        if len(args) != len(ptys):
            self._arity(len(ptys), args, e, f"closure `{name}`")
        for pt, a in zip(ptys, self._operands(args)):
            pt = self.resolve_ty(pt)
            t = self.check_expr(a, hint=pt)
            literal = self._is_unsuffixed_int_lit(a) or isinstance(a, A.FloatLit) and not a.suffix
            if pt in self.closure_params and literal and not hint:
                self.literal_defaults.append((pt, a, t))
            elif unknown(pt) and self.unify_ty(pt, t):
                pt = self.resolve_ty(pt)
            elif not compat(pt, t):
                self.type_mismatch(pt, base(t), a.span)
            if not self._reborrow_argument(a, pt):
                self.move_if_needed(a)
        e.call_kind = "closure_call"
        result = self.resolve_ty(rty)
        if (hint and not unknown(hint) and not compat(hint, result)
                and any(variable == rty for variable, *_ in self.closure_ops)):
            raise CompileError(f"type mismatch resolving closure output: expected `{hint}`, found `{result}`",
                               code="E0271", span=e.span)
        return result

    def _check_ident_call(self, e, callee, args, hint=None):
        name = callee.name
        if name == "Self" and self.fn_info and self.fn_info.target:
            name = callee.name = self.fn_info.target
            hint = self.fn_info.self_type
        cvar = self.lookup(name)
        if cvar is not None and callee.turbofish:
            raise CompileError("type arguments are not allowed on a local variable",
                               code="E0109", span=callee.span)
        if cvar is not None and not is_fn_type(cvar.type):
            bound_fn = self._fn_bound_of(cvar.type)
            if bound_fn is not None:
                ptys, rty, bkind = bound_fn
                if bkind == "mut" and not cvar.mutable:
                    raise CompileError(
                        f"cannot borrow `{name}` as mutable, as it is not declared as mutable",
                        code="E0596", span=callee.span,
                        labels=[Label(callee.span, f"cannot borrow `{name}` as mutable", True)],
                        help=f"consider changing this to be mutable: `let mut {name} = ...`")
                return self._check_closure_var_call(cvar, name, callee, args, e, ptys, rty)
        if cvar is not None and is_fn_type(cvar.type):
            ptys, rty = fn_type_parts(cvar.type)
            return self._check_closure_var_call(
                cvar, name, callee, args, e, ptys, rty, check_moved=True, hint=hint)
        if name == "drop" and name not in self.fns and name not in self.uses:
            return self._check_mini_std_call(("std", "mem", "drop"), args, e)
        if name in ("Some", "Ok", "Err"):
            return self._check_builtin_constructor(name, callee.turbofish, args, e, hint)
        if name in self.structs and self.tuple_structs.get(name):
            fields = self.structs[name]
            self._arity(len(fields), args, e, f"tuple struct `{name}`")
            params = self.struct_tparams.get(name, [])
            names = [p.name for p in params]
            tmap = self._type_bindings(name, params, callee.turbofish, e.span, hint)
            for (_, ty), a in zip(fields, self._operands(args)):
                expected = subst_type(ty, tmap)
                give_hint = not mentions_typevar(expected, [n for n in names if n not in tmap])
                t = self.check_expr(a, hint=expected if give_hint else None)
                if give_hint:
                    self._check_ref_shape(expected, t, a)
                self.unify(ty, t, tmap, names, a.span)
                self.move_if_needed(a)
            e.call_kind = "tuple_struct"
            if not names:
                return name
            self.check_tp_bounds(params, tmap, e.span)
            return name + "<" + ",".join(tmap.get(n, "?") for n in names) + ">"
        fn = self.fns.get(name)
        if fn is None:
            path = self.uses.get(name)
            if path is not None:
                self.used_imports.add(name)
                if len(path) == 2 and path[0] in self.enums and path[1] in self.enums[path[0]]:
                    e.callee = A.Path([path[0], path[1]], callee.span, turbofish=callee.turbofish)
                    return self._check_call_inner(e, hint=hint)
                return self._check_mini_std_call(path, args, e)
            if name in self.aliases:
                raise CompileError(f"expected function, tuple struct or tuple variant, found type alias `{name}`",
                                   code="E0423", span=callee.span)
            raise CompileError(
                f"cannot find function `{name}` in this scope", code="E0425", span=callee.span)
        self.referenced.add(name)
        e.call_kind = "fn"
        if fn.tparams:
            return self._check_generic_call(fn, args, e, hint=hint)
        self._type_arguments(name, callee.turbofish, 0, e.span)
        self._check_call_args(fn, args, e)
        return fn.ret

    def _check_builtin_constructor(self, name, explicit, args, e, hint):
        self._arity(1, args, e, "this function")
        head, count = ("Option", 1) if name == "Some" else ("Result", 2)
        types = self._constructor_args(head, explicit, count, e.span, hint)
        index = 1 if name == "Err" else 0
        expected = types[index]
        t = self.check_expr(args[0], hint=expected)
        if expected and not unknown(expected):
            self._check_ref_shape(expected, t, args[0])
            if not compat(expected, t):
                self.type_mismatch(expected, t, args[0].span)
        else:
            types[index] = t
        self.move_if_needed(args[0])
        e.call_kind = name.lower()
        return head + "<" + ",".join(x or "?" for x in types) + ">"

    def _check_path_call(self, e, callee, args, hint=None):
        parts = callee.parts
        full = tuple(parts)
        if parts and parts[0] in self.uses:
            self.used_imports.add(parts[0])
            full = tuple(self.uses[parts[0]]) + tuple(parts[1:])
        if len(full) >= 4 and full[:2] in (("std", "vec"), ("std", "string"), ("std", "boxed"),
                                          ("std", "option"), ("std", "result")):
            parts = list(full[2:])
        if parts[0] == "Self":
            if not self.fn_info or not self.fn_info.target:
                raise CompileError("cannot find `Self` in this scope", code="E0433", span=callee.span)
            parts[0] = self.fn_info.target
            full = tuple(parts)
        owner, item = full[-2:]
        if item == "default" and (owner, item) not in self.assoc:
            return check_default_call(self, owner, e, hint)
        if (owner, item) in (("Option", "Some"), ("Result", "Ok"), ("Result", "Err")):
            return self._check_builtin_constructor(item, self._variant_args(callee), args, e, hint)
        if owner in ("Vec", "Box", "HashMap", "BTreeMap", "HashSet", "String"):
            n = 2 if owner in ("HashMap", "BTreeMap") else int(owner != "String")
            self._type_arguments(item, callee.turbofish, 0, e.span)
            types = self._constructor_args(owner, callee.owner_args, n, e.span, hint)
            if types:
                hint = owner + "<" + ",".join(t or self.fresh_infer() for t in types) + ">"
        std_res = self._check_std_path_call(full, parts, args, e, hint=hint)
        if std_res is not None:
            if callee.owner_args and hint and type_head(std_res)[0] == owner:
                if not compat(hint, std_res) and not unknown(std_res):
                    self.type_mismatch(hint, std_res, e.span)
                self.unify_ty(hint, std_res)
                return self.resolve_ty(hint)
            return std_res
        if len(parts) == 2 and parts[0] in self.enums and parts[1] in self.enums[parts[0]]:
            return self._check_enum_variant_call(parts[0], parts[1], args, e, hint=hint)
        if len(parts) == 2 and (parts[0], parts[1]) in self.assoc:
            return self._check_assoc_call(parts[0], parts[1], args, e, hint=hint)
        if len(parts) == 2 and parts[0] in self.enums:
            en, vn = parts
            raise CompileError(
                f"no variant named `{vn}` found for enum `{en}`", code="E0599", span=callee.span)
        raise CompileError(
            f"cannot find function `{'::'.join(parts)}` in this scope",
            code="E0425", span=callee.span)

    def _check_std_path_call(self, full, parts, args, e, hint=None):
        if parts == ["char", "from_u32"]:
            self._arity(1, args, e, "function `char::from_u32`")
            t = base(self.check_expr(args[0], hint="u32"))
            if not is_int(t):
                self.type_mismatch("u32", t, args[0].span)
            e.call_kind = "char_from_u32"
            return "Option<char>"
        if parts == ["char", "from_digit"]:
            self._arity(2, args, e, "function `char::from_digit`")
            t0 = base(self.check_expr(args[0], hint="u32"))
            t1 = base(self.check_expr(args[1], hint="u32"))
            if not is_int(t0) or not is_int(t1):
                self.type_mismatch("u32", t0 if not is_int(t0) else t1,
                                   args[0].span if not is_int(t0) else args[1].span)
            e.call_kind = "char_from_digit"
            return "Option<char>"
        io_type = self._check_io_call(full, args, e)
        if io_type is not None:
            return io_type
        if full == ("std", "process", "exit"):
            self._arity(1, args, e, "function `std::process::exit`")
            t = base(self.check_expr(args[0]))
            if not is_int(t):
                self.type_mismatch("i32", t, args[0].span)
            e.call_kind = "process_exit"
            return "!"
        if full == ("std", "env", "args"):
            self._arity(0, args, e, "function `std::env::args`")
            e.call_kind = "env_args"
            return "Iter<String>"
        if full in (
            ("BTreeMap", "new"),
            ("std", "collections", "BTreeMap", "new"),
            ("std", "collections", "btree_map", "BTreeMap", "new"),
        ):
            self._arity(0, args, e, "function `BTreeMap::new`")
            e.call_kind = "btreemap_new"
            return f"BTreeMap<{self.fresh_infer()},{self.fresh_infer()}>"
        if full in (
            ("HashMap", "new"),
            ("std", "collections", "HashMap", "new"),
            ("std", "collections", "hash_map", "HashMap", "new"),
        ):
            self._arity(0, args, e, "function `HashMap::new`")
            e.call_kind = "hashmap_new"
            return f"HashMap<{self.fresh_infer()},{self.fresh_infer()}>"
        if full in (
            ("HashSet", "new"),
            ("std", "collections", "HashSet", "new"),
            ("std", "collections", "hash_set", "HashSet", "new"),
        ):
            self._arity(0, args, e, "function `HashSet::new`")
            e.call_kind = "hashset_new"
            return f"HashSet<{self.fresh_infer()}>"
        if tuple(parts) in (("std", "cmp", "max"), ("std", "cmp", "min")):
            return self._check_mini_std_call(tuple(parts), args, e)
        if parts == ["std", "env", "args_os"]:
            self._arity(0, args, e, "function `std::env::args_os`")
            e.call_kind = "args_os"
            return "ArgsOs"
        if full[:-1] in (("std", "mem"), ("mem",), ("core", "mem")):
            return self._check_mem_call(full[-1], args, e)
        if parts == ["Vec", "from"]:
            return self._check_vec_from_call(args, e, hint=hint)
        if full in (("Box", "new"), ("std", "boxed", "Box", "new")):
            self._arity(1, args, e, "function `Box::new`")
            inner_hint = unwrap_generic(base(hint), "Box") if hint else None
            if inner_hint and not unknown(inner_hint):
                t = self.check_expr(args[0], hint=inner_hint)
            elif isinstance(args[0], A.IntLit) and not getattr(args[0], "suffix", ""):
                iv = self.fresh_infer()
                args[0].ty = iv
                self.literal_defaults.append((iv, args[0], self.DEFAULT_INT))
                t = iv
            else:
                t = self.check_expr(args[0])
            self.move_if_needed(args[0])
            e.call_kind = "box_new"
            return f"Box<{base(t)}>"
        if full in (("Box", "into_inner"), ("std", "boxed", "Box", "into_inner")):
            self._arity(1, args, e, "function `Box::into_inner`")
            t = self.resolve_ty(base(self.check_expr(args[0])))
            inner = unwrap_generic(t, "Box")
            if inner is None:
                self.type_mismatch("Box<_>", t, args[0].span)
                return "?"
            self.move_if_needed(args[0])
            e.call_kind = "box_into_inner"
            return inner
        if parts == ["String", "new"]:
            self._arity(0, args, e, "function `String::new`")
            e.call_kind = "string_new"
            return "String"
        if full in (("iter", "once"), ("std", "iter", "once")):
            self._arity(1, args, e, "function `std::iter::once`")
            inner_hint = unwrap_generic(base(hint), "Box") if hint else None
            if inner_hint and not unknown(inner_hint):
                t = self.check_expr(args[0], hint=inner_hint)
            elif isinstance(args[0], A.IntLit) and not getattr(args[0], "suffix", ""):
                iv = self.fresh_infer()
                args[0].ty = iv
                t = iv
            else:
                t = self.check_expr(args[0])
            self.move_if_needed(args[0])
            e.call_kind = "iter_once"
            return f"Once<{base(t)}>"
        if parts == ["String", "from"]:
            self._arity(1, args, e, "function `String::from`")
            t = base(self.check_expr(args[0]))
            if t not in ("str", "String", "char"):
                self.type_mismatch("&str", t, args[0].span)
            e.call_kind = "string_from"
            return "String"
        if parts == ["String", "from_utf8"]:
            self._arity(1, args, e, "function `String::from_utf8`")
            t = base(self.check_expr(args[0]))
            self._require_byte_vec(t, args[0].span, "Vec<u8>")
            self.move_if_needed(args[0])
            e.call_kind = "from_utf8"
            return "Result<String,String>"
        if parts == ["Vec", "new"]:
            self._arity(0, args, e, "function `Vec::new`")
            e.call_kind = "vec_new"
            return f"Vec<{self.fresh_infer()}>"
        if parts == ["Vec", "with_capacity"]:
            self._arity(1, args, e, "function `Vec::with_capacity`")
            t = base(self.check_expr(args[0]))
            if not is_int(t):
                self.type_mismatch("usize", t, args[0].span)
            e.call_kind = "vec_new"
            return f"Vec<{self.fresh_infer()}>"
        return None

    def _check_mem_call(self, name, args, e):
        if name == "swap":
            return self._check_mem_swap_call(args, e)
        if name == "replace":
            return self._check_mem_replace_call(args, e)
        if name not in ("take", "drop"):
            raise CompileError(f"cannot find function `std::mem::{name}`", code="E0425", span=e.span)
        self._arity(1, args, e, f"function `std::mem::{name}`")
        t = self.check_expr(args[0])
        e.call_kind = "mem_" + name
        if name == "drop":
            self.move_if_needed(args[0])
            return "()"
        if not is_mut_ref(t):
            self.type_mismatch("&mut _", t, args[0].span)
        dst = strip_ref_once(t)
        e.default = default_for(self, dst, e.span)
        return dst

    def _check_mem_swap_call(self, args, e):
        self._arity(2, args, e, "function `std::mem::swap`")
        t0 = self.resolve_ty(self.check_expr(args[0]))
        t1 = self.resolve_ty(self.check_expr(args[1]))
        if not is_mut_ref(t0):
            raise CompileError(
                "mismatched types", code="E0308", span=args[0].span,
                labels=[Label(args[0].span, f"expected `&mut T`, found `{t0}`", True)])
        if not is_mut_ref(t1):
            raise CompileError(
                "mismatched types", code="E0308", span=args[1].span,
                labels=[Label(args[1].span, f"expected `&mut T`, found `{t1}`", True)])
        if not compat(strip_ref_once(t0), strip_ref_once(t1)):
            self.type_mismatch(t0, t1, args[1].span)
        e.call_kind = "mem_swap"
        return "()"

    def _check_mem_replace_call(self, args, e):
        self._arity(2, args, e, "function `std::mem::replace`")
        t0 = self.check_expr(args[0])
        if not is_mut_ref(t0):
            raise CompileError(
                "mismatched types", code="E0308", span=args[0].span,
                labels=[Label(args[0].span, f"expected `&mut T`, found `{t0}`", True)])
        dst = strip_ref_once(t0)
        t1 = self.check_expr(args[1], hint=dst)
        if not compat(dst, t1):
            self.type_mismatch(dst, base(t1), args[1].span)
        self.move_if_needed(args[1])
        e.call_kind = "mem_replace"
        return dst

    def _check_vec_from_call(self, args, e, hint=None):
        self._arity(1, args, e, "function `Vec::from`")
        arg_hint = base(hint) if (hint is not None and unwrap_generic(base(hint), "Vec") is not None) else None
        t = self.resolve_ty(base(self.check_expr(args[0], hint=arg_hint)))
        ap = array_parts(t)
        se = slice_elem(t)
        if unwrap_generic(t, "Vec") is not None:
            res_t = t
        elif ap is not None:
            res_t = f"Vec<{ap[0]}>"
        elif se is not None:
            res_t = f"Vec<{se}>"
        elif t in ("str", "String"):
            res_t = "Vec<u8>"
        else:
            raise CompileError(
                f"the trait bound `Vec<_>: From<{t}>` is not satisfied",
                code="E0277", span=e.span,
                labels=[Label(e.span, f"`{t}` cannot be converted into a `Vec` in this compiler", True)],
                note="supported `Vec::from` sources: `Vec<T>`, `[T; N]`, `&[T]`, `&str`, `String`")
        self.move_if_needed(args[0])
        e.call_kind = "vec_from"
        return res_t

    def _check_enum_variant_call(self, en, vn, args, e, hint=None):
        variants = self.enums[en]
        fts = variants[vn] or []
        self._arity(len(fts), args, e, f"enum variant `{en}::{vn}`")
        decl_tps = self.enum_tparams.get(en) or []
        tnames = [tp.name for tp in decl_tps]
        tmap = self._type_bindings(en, decl_tps, self._variant_args(e.callee), e.span, hint)
        for ft, a in zip(fts, args):
            if mentions_typevar(ft, tnames) and all(n in tmap for n in tnames):
                hint_f = subst_type(ft, tmap)
            else:
                hint_f = ft if not mentions_typevar(ft, tnames) else None
            t = self.check_expr(a, hint=hint_f)
            self.unify(ft, t, tmap, tnames, a.span)
            self.move_if_needed(a)
        if tnames:
            missing = [n for n in tnames if n not in tmap]
            if missing:
                if any(
                    (ve := unwrap_generic(a_ty, "Vec")) is not None
                    and (ve == "?" or ve == "_" or is_infer_var(ve))
                    for a_ty in (self.resolve_ty(base(getattr(a, "ty", "") or "")) for a in args)
                ) or (hint is None and args and all(
                    isinstance(a, A.Macro) and a.name == "vec" and not a.args for a in args
                )):
                    for m in missing:
                        tmap[m] = self.fresh_infer()
                else:
                    names = ", ".join(f"`{m}`" for m in missing)
                    raise CompileError(
                        "type annotations needed", code="E0282", span=e.span,
                        labels=[Label(e.span, f"cannot infer type parameter {names}", True)],
                        help=f"supply type arguments or annotate the binding, e.g. `let x: {en}<i64> = ...`")
            self.check_tp_bounds(decl_tps, tmap, e.span)
            res_t = en + "<" + ",".join(subst_type(n, tmap) for n in tnames) + ">"
            self.check_type_bounds(en, type_head(res_t)[1], e.span)
            e.call_kind = "enum_variant"
            return res_t
        e.call_kind = "enum_variant"
        return en

    def _check_method_visible(self, fn, name, span, kind="method"):
        vis = getattr(fn, "visibility", "pub")
        if not visible_from(getattr(fn, "module", ()) or (), vis, getattr(self, "cur_module", ()) or ()):
            raise CompileError(
                f"{kind} `{name}` is private", code="E0624", span=span,
                labels=[Label(span, f"private {kind}", True)],
                note=f"the {kind} `{name}` is defined in another module and is not visible here")

    def _check_assoc_call(self, target, method, args, e, hint=None):
        fn = self.assoc[(target, method)]
        self._check_method_visible(fn, method, e.span, kind="associated function")
        e.call_kind = "assoc"
        if fn.tparams:
            selfmap = {"Self": fn.self_type} if fn.self_type else {}
            return self._check_generic_call(fn, args, e, selfmap=selfmap, hint=hint)
        self._type_arguments(target, e.callee.owner_args, 0, e.span)
        self._type_arguments(method, e.callee.turbofish, 0, e.span)
        mapping = {"Self": fn.self_type} if fn.self_type else {}
        self._check_call_args(fn, args, e, subst=mapping)
        return subst_type(fn.ret, mapping)

    def _fn_bound_of(self, ty):
        for b in getattr(self, "cur_tbounds", {}).get(ty, []):
            if is_fn_bound(b):
                kind = "mut" if b.startswith("FnMut(") else ("once" if b.startswith("FnOnce(") else "fn")
                parts = fn_type_parts(fn_bound_type(b))
                if parts is None:
                    continue
                return parts[0], parts[1], kind
        return None

    def _check_mini_std_call(self, path, args, e):
        name = path[-1]
        if path in (("std", "cmp", "max"), ("std", "cmp", "min")):
            self._arity(2, args, e, f"function `std::cmp::{name}`")
            t1 = self.check_expr(args[0])
            self.move_if_needed(args[0])
            t2 = self.check_expr(args[1], hint=t1)
            if not compat(t1, t2):
                self.type_mismatch(t1, t2, args[1].span)
            result = self.infer.join(t1, t2) or t1
            self.require_bound(result, "Ord", e.span)
            self.move_if_needed(args[1])
            e.call_kind = "builtin_fn"
            e.builtin_fn = name
            return result
        io_type = self._check_io_call(path, args, e)
        if io_type is not None:
            return io_type
        if path[:-1] in (("std", "mem"), ("mem",), ("core", "mem")):
            return self._check_mem_call(path[-1], args, e)
        if path == ("std", "process", "exit"):
            self._arity(1, args, e, "function `std::process::exit`")
            t = base(self.check_expr(args[0]))
            if not is_int(t):
                self.type_mismatch("i32", t, args[0].span)
            e.call_kind = "process_exit"
            return "!"
        if path == ("std", "env", "args"):
            self._arity(0, args, e, "function `std::env::args`")
            e.call_kind = "env_args"
            return "Iter<String>"
        if path == ("std", "iter", "once"):
            return self._check_std_path_call(path, list(path), args, e)
        if path == ("std", "vec", "Vec"):
            raise CompileError("`Vec` is a type, not a function", span=e.span)
        raise CompileError(
            f"cannot find function `{'::'.join(path)}` in this scope",
            code="E0425", span=e.span)

    def _arity(self, expected, args, e, what):
        if len(args) != expected:
            was = "was" if len(args) == 1 else "were"
            supplied = len(args)
            raise CompileError(
                f"{what} takes {expected} argument{'s' if expected != 1 else ''} but {supplied} {was} supplied",
                code="E0061", span=e.span,
                labels=[Label(e.span, f"expected {expected} argument{'s' if expected != 1 else ''}, found {supplied}", True)])

    def _check_call_args(self, fn, args, e, subst=None):
        e.borrow_signature = getattr(fn.body, "borrow_signature", None)
        if len(args) != len(fn.params):
            self._arity(len(fn.params), args, e, f"function `{fn.name}`")
        for a, p in zip(self._operands(args), fn.params):
            pty = subst_type(p.ty, subst or {})
            t = self.check_expr(a, hint=pty, access="borrow" if is_ref(pty) else "read")
            self._check_ref_shape(pty, t, a)
            if unknown(t) and not unknown(pty):
                self.unify_ty(base(t), base(pty))
                t = a.ty = self.resolve_ty(t)
            if not compat(pty, t):
                bt = base(t)
                pbase = base(pty)
                if is_infer_var(bt) and is_int(pbase):
                    self.unify_ty(bt, pbase)
                    t = pbase
                elif (
                    isinstance(a, A.Ident)
                    and is_int(pbase)
                    and (
                        (getattr(self, "refine_int_lit_var", None) and self.refine_int_lit_var(a.name, pbase))
                        or a.name in getattr(self, "_deferred_parse_vars", set())
                    )
                ):
                    if a.name in getattr(self, "_deferred_parse_vars", set()):
                        v = self.lookup(a.name)
                        if v is not None:
                            v.type = pbase
                        self._deferred_parse_vars.discard(a.name)
                    a.ty = pbase
                    t = pbase
                elif (
                    isinstance(a, A.Unary)
                    and a.op in ("&", "&mut")
                    and isinstance(a.expr, A.Ident)
                    and a.expr.name in getattr(self, "_int_lit_vecs", set())
                    and slice_elem(pbase) is not None
                    and is_int(slice_elem(pbase))
                ):
                    el = slice_elem(pbase)
                    v = self.lookup(a.expr.name)
                    if v is not None:
                        v.type = f"Vec<{el}>"
                    a.expr.ty = v.type
                    a.ty = a.op + v.type
                    t = a.ty
                    self._int_lit_vecs.discard(a.expr.name)
                elif (bx := unwrap_generic(bt, "Box")) is not None and compat(pty, bx):
                    pass
                elif self._dyn_coerce(pty, t, a.span):
                    pass
                else:
                    self.type_mismatch(pty, bt, a.span)
            if is_ref(pty):
                self._reborrow_argument(a, pty)
            else:
                self.move_if_needed(a)

    def _trait_method_candidates(self, head, name):
        """Trait methods named `name` visible for a receiver of type `head`
        (a type variable with bounds, or a concrete type with trait impls)."""
        hits = []
        if head in self.cur_tbounds:
            seen = set()
            stack = list(self.cur_tbounds[head])
            while stack:
                t = stack.pop()
                if t in seen:
                    continue
                seen.add(t)
                if t in self.traits and name in self.traits[t]:
                    hits.append((t, self.traits[t][name]))
                stack.extend(getattr(self, "trait_supertraits", {}).get(t, []))
            return hits
        for t, by_type in self.trait_impls.items():
            if t in self.traits and head in by_type and name in self.traits[t]:
                hits.append((t, self.traits[t][name]))
        return hits

    def _apply_turbofish(self, e, actual):
        """Method turbofish `x.collect::<Vec<String>>()`: validate the declared
        type argument against the method's inferred return type."""
        if not e.turbofish:
            return actual
        declared = self.norm_type(e.turbofish[0])
        dh, dargs = type_head(declared)
        if dh in self.uses:
            self.used_imports.add(dh)
        # Replace `_` wildcard placeholders with `?` so `HashMap<_, _>` unifies with `HashMap<K, V>`.
        dh, dargs = type_head(declared)
        if dargs is not None and any(a.strip() == "_" for a in dargs):
            pat = dh + "<" + ",".join("?" if a.strip() == "_" else a for a in dargs) + ">"
            if not compat(pat, base(actual)):
                self.type_mismatch(declared, base(actual), e.span)
            return actual
        if declared == "_":
            return actual
        if not compat(declared, base(actual)):
            self.type_mismatch(declared, base(actual), e.span)
        return declared

    def _check_method(self, e, hint=None):
        outer = {id(b) for b in self.borrows}
        try:
            result = self._check_method_inner(e, hint=hint)
            # Mutating String methods and advancing &[u8] readers have
            # already taken an exclusive loan on the receiver's slot.
            if not (getattr(e, "exclusive_receiver", None) or getattr(e, "reader_slice", False) or
                    getattr(e, "call_kind", None) == "str_mutation"):
                self.read_place(e.recv, "shared")
        finally:
            self.borrows = [b for b in self.borrows if b.holder or id(b) in outer]
        if getattr(e, "by_value", False) or (getattr(e, "call_kind", None) == "builtin" and e.name == "into_iter"):
            self.move_if_needed(e.recv)
        elif (getattr(e, "call_kind", None) == "builtin" and e.name in (
                "iter", "iter_mut", "by_ref", "split_at", "split_at_mut", "as_str", "trim", "chars",
                "bytes", "get", "get_mut", "entry", "keys", "values", "values_mut",
                "first", "last", "first_mut", "last_mut", "split_first", "split_last",
                "split_first_mut", "split_last_mut", "windows", "chunks", "chunks_mut",
                "chunks_exact", "chunks_exact_mut", "as_slice", "as_mut_slice",
                "as_ref", "as_mut", "get_or_insert", "get_or_insert_with", "lines",
                "split", "matches", "split_whitespace", "split_ascii_whitespace",
                "split_once", "rsplit_once", "strip_prefix", "strip_suffix",
                "trim_start", "trim_end", "as_bytes", "char_indices")) or (
                getattr(e, "call_kind", None) in ("method", "trait_method") and is_ref(result)):
            mutable = is_mut_ref(result) or e.name.endswith("_mut") or e.name in (
                "entry", "as_mut_slice", "get_or_insert", "get_or_insert_with")
            e.loan = self._borrow_place_root(e.recv, mutable, e.span, method=True)
            if e.loan is None and self._carries_loan(result):
                e.loan = self._temporary_loan(e.recv, mutable, e.span)
        return result

    def _collect_elem_hint(self, hint):
        """Element type an iterator must yield to `collect()` into `hint`."""
        hb = base(hint)
        head, args = type_head(hb)
        if head in ("Vec", "HashSet") and args is not None and len(args) == 1:
            return args[0]
        if head in ("HashMap", "BTreeMap") and args is not None and len(args) == 2:
            return f"({args[0]},{args[1]})"
        if hb in ("String", "str"):
            return "char"
        return None

    def _peek_map_input(self, arg, out_ty):
        """Static guess of the element type flowing into `.map(arg)` when the
        map's result element type `out_ty` is already known."""
        if isinstance(arg, A.Closure):
            if len(arg.params) != 1:
                return None
            p = arg.params[0]
            if p.ty is not None:
                return self.norm_type(p.ty)
            body = arg.body
            if isinstance(body, A.BlockExpr) and len(body.block.stmts) == 0 and body.block.tail is not None:
                body = body.block.tail
            if isinstance(body, A.Ident):
                if p.pat is None and body.name == p.name:
                    return out_ty
                # |&x| x : the reference pattern binds `x` to the element itself
                # in this checker's iterator model, so the input element is out_ty.
                pat = p.pat
                if getattr(pat, "sub", None) is not None:
                    sub = pat.sub
                    if getattr(sub, "name", None) == body.name:
                        return out_ty
            return None
        if isinstance(arg, A.Ident):
            nm = arg.name
            if nm == "Some":
                inner = unwrap_generic(base(out_ty), "Option")
                return inner if inner not in (None, "?") else None
            if nm in self.fns:
                fn = self.fns[nm]
                if len(fn.params) == 1 and not fn.tparams:
                    return fn.params[0].ty
            if nm in getattr(self, "tuple_structs", {}) and nm in self.structs:
                fields = self.structs[nm]
                if len(fields) == 1:
                    return fields[0][1]
        if isinstance(arg, A.Path) and len(arg.parts) == 2 and arg.parts[0] in self.enums:
            en, vn = arg.parts
            variants = self.enums.get(en) or {}
            payload = variants.get(vn)
            decl_tps = self.enum_tparams.get(en) or []
            if payload is not None and len(payload) == 1 and not decl_tps:
                return payload[0]
            if payload is not None and len(payload) == 1 and decl_tps and len(decl_tps) == 1:
                inner = unwrap_generic(base(out_ty), en)
                if inner not in (None, "?"):
                    return subst_type(payload[0], {decl_tps[0].name: inner})
        return None

    def _check_method_inner(self, e, hint=None):
        recv, name, args = e.recv, e.name, e.args
        recv_hint = hint if (hint is not None and name in ("unwrap_or", "unwrap_or_else", "unwrap", "expect")) else None
        if hint is not None:
            hb = base(hint)
            he = _iter_elem_type(hb)
            if name in ("take", "replace") and unwrap_generic(hb, "Option"):
                recv_hint = hb
            if name == "collect":
                ce = self._collect_elem_hint(hb)
                if ce is not None and ce != "?":
                    recv_hint = f"Iter<{ce}>"
            elif name == "map" and he is not None and len(args) == 1:
                in_hint = self._peek_map_input(args[0], he)
                if in_hint is not None and in_hint != "?":
                    recv_hint = f"Iter<{in_hint}>"
            elif name in ("iter", "iter_mut", "into_iter") and he is not None:
                recv_hint = f"Vec<{he}>"
        rt = strip_all_refs(base(self.check_expr(recv, hint=recv_hint, access="receiver")))
        if rt in self.closure_params:
            raise CompileError("type annotations needed", code="E0282", span=recv.span,
                               help="specify the closure parameter type to resolve this method")
        head, rargs = type_head(rt)

        dyn_name = self._dyn_of(rt)
        if dyn_name is not None:
            return self._check_dyn_method(e, recv, dyn_name, name, args, rt)
        if name == "drop" and not args and rt in self.trait_impls.get("Drop", {}):
            raise CompileError(
                "explicit destructor calls not allowed", code="E0040", span=e.span,
                labels=[Label(e.span, "explicit destructor calls not allowed", True)],
                note="consider using `std::mem::drop` if you need to drop a value earlier")
        user_res = self._check_user_method(e, recv, name, args, rt, head, rargs, hint=hint)
        if user_res is not None:
            return user_res
        if e.turbofish:
            count = 1 if name in ("parse", "sum", "product", "collect") else 0
            self._type_arguments(name, e.turbofish, count, e.span)
        comparison = check_ordering(self, e, rt)
        if comparison is not None:
            return comparison
        if name == "clone" and head not in self.structs and head not in self.enums:
            self._arity(0, args, e, "method `clone`")
            self.require_bound(rt, "Clone", e.span, code="E0599")
            e.call_kind = "builtin"
            return rt
        if name == "to_string" and self.satisfies_bound(rt, "Display"):
            self._arity(0, args, e, "method `to_string`")
            e.call_kind = "builtin"
            return "String"
        if rt == "Formatter":
            return self._check_formatter_method(e)
        if head in self.structs or head in self.enums:
            return self._check_struct_enum_clone(e, name, args, rt, head)

        io_type = self._check_io_method(e, recv, name, args, rt)
        if io_type is not None:
            return io_type
        vec_elem = unwrap_generic(rt, "Vec")
        ap = array_parts(rt)
        elem = vec_elem or (ap[0] if ap is not None else slice_elem(rt))
        if elem is not None:
            return self._check_sequence_method(e, recv, name, args, rt, elem, vec_elem is not None)
        if _iter_elem_type(rt) is not None:
            res = self._check_iter_method(e, recv, name, args, rt, hint=hint)
            if res is not None:
                return res
        if rt in ("String", "str"):
            return self._check_str_method(e, recv, name, args, rt, hint=hint)
        if rt == "char":
            return self._check_char_method(e, name, args, rt)
        if head in ("HashMap", "BTreeMap") and rargs is not None and len(rargs) == 2:
            res = self._check_map_method(e, recv, name, args, rt, rargs)
            if res is not None:
                return res
        if head == "Entry" and rargs is not None:
            return self._check_entry_method(e, name, args, rt, rargs)
        if head == "HashSet" and rargs is not None and len(rargs) == 1:
            return self._check_set_method(e, recv, name, args, rt, rargs)
        if is_numeric(rt) or rt == "bool":
            return self._check_scalar_method(e, name, args, rt)
        if head in ("Option", "Result") and rargs:
            expected = 1 if head == "Option" else 2
            if len(rargs) != expected:
                self._type_arguments(head, rargs, expected, e.span)
            return self._check_value_method(e, head, rargs)
        if rt in ("ArgsOs", "OsString"):
            return self._check_os_arg_method(e, name, args, rt)

        self.no_method(name, rt, e.span)

    def _check_formatter_method(self, e):
        queries = {"width": "Option<usize>", "precision": "Option<usize>",
                   "fill": "char", "sign_plus": "bool", "sign_minus": "bool",
                   "alternate": "bool", "sign_aware_zero_pad": "bool"}
        e.call_kind = "formatter"
        if e.name in queries:
            self._arity(0, e.args, e, f"method `{e.name}`")
            return queries[e.name]
        if e.name in ("write_str", "write_char", "pad"):
            self._arity(1, e.args, e, f"method `{e.name}`")
            self.require_mut_borrow(e.recv)
            expected = "char" if e.name == "write_char" else "&str"
            ty = self.check_expr(e.args[0], hint=expected)
            if not compat(expected, ty):
                self.type_mismatch(expected, ty, e.args[0].span)
            return "Result<(),fmt::Error>"
        self.no_method(e.name, "Formatter", e.span)

    def _check_dyn_method(self, e, recv, dyn_name, name, args, rt):
        self._validate_dyn_name(dyn_name, e.span)
        hit = self._dyn_method_lookup(dyn_name, name)
        if hit is None:
            self.no_method(name, rt, e.span)
        trait_name, tm = hit
        if tm.self_kind == "mut":
            self.require_mut_borrow(recv)
        subst = {"Self": f"dyn {dyn_name}"}
        self._check_call_args(tm, args, e, subst=subst)
        e.call_kind = "trait_method"
        e.trait_name = trait_name
        return subst_type(tm.ret, subst)

    def _check_user_method(self, e, recv, name, args, rt, head, rargs, hint=None):
        """Resolve inherent impls, custom Iterator items, and trait methods."""
        resolver = self._trait_resolver()
        resolved = resolver.resolve_method(rt, name) if head not in self.cur_tbounds else None

        if isinstance(resolved, ResolvedMethod) and resolved.trait_name is None:
            fn = resolved.fn_info
            self._check_method_visible(fn, name, e.span)
            if fn.self_kind == "mut":
                self.require_mut_borrow(recv)
            subst = dict(resolved.subst)
            if fn.tparams:
                decl_tps = (self.struct_tparams.get(fn.target)
                            or self.enum_tparams.get(fn.target) or [])
                r_args = rargs if rargs is not None else ["?" for _ in decl_tps]
                if len(r_args) == len(decl_tps):
                    for tp, ra in zip(decl_tps, r_args):
                        subst[tp.name] = ra
            e.call_kind = "method"
            e.method_target = head
            e.by_value = fn.self_kind == "value"
            if e.by_value and self.type_is_copy(rt):
                e.recv_copy = True
            if len(fn.tparams or ()) > fn.impl_param_count:
                return self._check_generic_call(fn, args, e, selfmap=subst, hint=hint)
            self._type_arguments(name, e.turbofish, 0, e.span)
            self.check_tp_bounds(fn.tparams, subst, e.span)
            self._check_call_args(fn, args, e, subst=subst)
            return subst_type(fn.ret, subst)

        if head in getattr(self, "iter_items", {}):
            iter_res = self._check_iter_method(e, recv, name, args, rt, hint=hint,
                                               elem=self._iterator_item(rt))
            if iter_res is not None:
                return iter_res

        if isinstance(resolved, list):
            names = ", ".join(f"`{r.trait_name}`" for r in resolved)
            raise CompileError(
                "multiple applicable items in scope", code="E0034", span=e.span,
                labels=[Label(e.span, f"multiple `{name}` candidates found for type `{rt}`", True)],
                note=f"candidate traits: {names}")

        if isinstance(resolved, ResolvedMethod) and resolved.trait_name is not None:
            trait_name, tm = resolved.trait_name, resolved.fn_info
            if tm.self_kind == "mut":
                self.require_mut_borrow(recv)
            subst = dict(resolved.subst)
            self._check_call_args(tm, args, e, subst=subst)
            e.call_kind = "trait_method"
            e.trait_name = trait_name
            e.method_target = head
            e.by_value = tm.self_kind == "value"
            if e.by_value and self.type_is_copy(rt):
                e.recv_copy = True
            if trait_name == "Iterator" and name == "next" and head in getattr(self, "iter_items", {}):
                return f"Option<{self._iterator_item(rt)}>"
            ret = subst_type(tm.ret, subst)
            if resolved.assoc_map:
                ret = subst_assoc(ret, resolved.assoc_map)
            return ret

        trait_hit = self._trait_method_candidates(head, name) if head in self.cur_tbounds else []
        if len(trait_hit) > 1:
            names = ", ".join(f"`{t}`" for t, _ in trait_hit)
            raise CompileError(
                "multiple applicable items in scope", code="E0034", span=e.span,
                labels=[Label(e.span, f"multiple `{name}` candidates found for type `{rt}`", True)],
                note=f"candidate traits: {names}")
        if len(trait_hit) == 1:
            trait_name, tm = trait_hit[0]
            if trait_name == "Clone":
                # Concrete T can be a primitive, a derive, or a handwritten impl.
                return None
            if tm.self_kind == "mut":
                self.require_mut_borrow(recv)
            subst = {"Self": head}
            self._check_call_args(tm, args, e, subst=subst)
            e.call_kind = "trait_method"
            e.trait_name = trait_name
            e.method_target = head
            e.by_value = tm.self_kind == "value"
            if e.by_value and self.type_is_copy(rt):
                e.recv_copy = True
            return subst_type(tm.ret, subst)
        return None

    def _iterator_item(self, rt):
        concrete = self._trait_resolver().resolve_assoc("Iterator", rt, "Item")
        return concrete or self.iter_items[type_head(rt)[0]]

    def _check_struct_enum_clone(self, e, name, args, rt, head):
        if name == "clone":
            self._arity(0, args, e, "method `clone`")
            derives = self.struct_derives.get(head) or self.enum_derives.get(head) or set()
            if "Clone" not in derives or not self.satisfies_bound(rt, "Clone"):
                raise CompileError(
                    f"no method named `clone` found for type `{rt}` in the current scope",
                    code="E0599", span=e.span,
                    labels=[Label(e.span, f"the trait `Clone` is not implemented for `{head}`", True)],
                    help=f"add `#[derive(Clone)]` above the declaration of `{head}`")
            e.call_kind = "builtin"
            return rt
        self.no_method(name, rt, e.span)

    def _check_iter_method(self, e, recv, name, args, rt, hint=None, *, elem=None):
        elem = elem or _iter_elem_type(rt)
        if name in ("into_iter", "by_ref"):
            self._arity(0, args, e, f"method `{name}`")
            e.call_kind = "builtin"
            e.identity_iterator = True
            if name == "by_ref":
                self.require_mut_borrow(recv)
                return "&mut " + rt
            e.by_value = True
            return recv.ty
        if name in ("next", "nth"):
            self._arity(int(name == "nth"), args, e, f"method `{name}`")
            self.require_mut_borrow(recv)
            if args:
                self._usize_arg(args[0])
            e.call_kind = "builtin"
            return f"Option<{elem}>"
        adapted = self._check_adapter(e, elem, hint=hint)
        if adapted is not None:
            return self._apply_turbofish(e, adapted)
        return None

    def _check_str_parse(self, e, hint=None):
        target = None
        if e.turbofish:
            declared = base(self.norm_type(e.turbofish[0]))
            if declared in _PARSE_TARGETS:
                target = declared
            else:
                raise CompileError(
                    f"the trait bound `{declared}: FromStr` is not satisfied",
                    code="E0277", span=e.span,
                    labels=[Label(e.span, f"cannot parse `&str` into `{declared}`", True)])
        elif hint is not None:
            hb = base(hint)
            hparts = unwrap_generic_args(hb, "Result")
            if hparts:
                cand = base(hparts[0])
                if cand in _PARSE_TARGETS:
                    target = cand
            elif hb in _PARSE_TARGETS:
                target = hb
        if target is None:
            target = "i64"
        e.call_kind = "builtin"
        e.parse_target = target
        return f"Result<{target}, String>"

    def _check_str_method(self, e, recv, name, args, rt, hint=None):
        if name in ("lines", "split_whitespace", "split_ascii_whitespace", "trim_start", "trim_end"):
            self._arity(0, args, e, f"method `{name}`")
            e.call_kind = "builtin"
            return "&str" if name.startswith("trim") else "Iter<&str>"
        if name in ("split_once", "rsplit_once", "strip_prefix", "strip_suffix"):
            self._arity(1, args, e, f"method `{name}`")
            needle = base(self.check_expr(args[0]))
            if needle not in ("char", "str", "String"):
                self.type_mismatch("&str", needle, args[0].span)
            e.call_kind = "builtin"
            return "Option<(&str,&str)>" if name.endswith("_once") else "Option<&str>"
        if name == "len":
            self._arity(0, args, e, "method `len`")
            e.call_kind = "builtin"
            return "usize"
        if name == "is_empty":
            self._arity(0, args, e, "method `is_empty`")
            e.call_kind = "builtin"
            return "bool"
        if name == "to_string":
            self._arity(0, args, e, "method `to_string`")
            e.call_kind = "builtin"
            return "String"
        if name == "clone":
            self._arity(0, args, e, "method `clone`")
            e.call_kind = "builtin"
            return rt
        if name == "chars":
            self._arity(0, args, e, "method `chars`")
            e.call_kind = "builtin"
            return "Chars"
        if name in ("push", "push_str", "clear", "pop") and rt == "String":
            self._arity(int(name.startswith("push")), args, e, f"method `{name}`")
            self.require_mut_borrow(recv)
            if args:
                t = self.check_expr(args[0])
                if name == "push" and t != "char":
                    self.type_mismatch("char", t, args[0].span)
                if name == "push_str" and base(t) not in ("str", "String"):
                    self.type_mismatch("&str", t, args[0].span)
            self._borrow_place_root(recv, mutable=True, span=e.span, method=True)
            e.call_kind = "str_mutation"
            return "Option<char>" if name == "pop" else "()"
        if name == "as_str" and rt == "String":
            self._arity(0, args, e, "method `as_str`")
            e.call_kind = "builtin"
            return "&str"
        if name == "trim":
            self._arity(0, args, e, "method `trim`")
            e.call_kind = "builtin"
            return "str"
        if name in ("to_uppercase", "to_lowercase"):
            self._arity(0, args, e, f"method `{name}`")
            e.call_kind = "builtin"
            return "String"
        if name in ("contains", "starts_with", "ends_with"):
            self._arity(1, args, e, f"method `{name}`")
            t = base(self.check_expr(args[0]))
            if t not in ("str", "String", "char"):
                self.type_mismatch("&str", t, args[0].span)
            e.call_kind = "builtin"
            return "bool"
        if name in ("split", "matches"):
            self._arity(1, args, e, f"method `{name}`")
            t = base(self.check_expr(args[0]))
            if t not in ("str", "String", "char"):
                self.type_mismatch("&str", t, args[0].span)
            e.call_kind = "builtin"
            return "Iter<str>"
        if name == "replace":
            self._arity(2, args, e, "method `replace`")
            t0 = base(self.check_expr(args[0]))
            if t0 not in ("str", "String", "char"):
                self.type_mismatch("&str", t0, args[0].span)
            t1 = base(self.check_expr(args[1]))
            if t1 not in ("str", "String"):
                self.type_mismatch("&str", t1, args[1].span)
            e.call_kind = "builtin"
            return "String"
        if name == "parse":
            self._arity(0, args, e, "method `parse`")
            return self._check_str_parse(e, hint=hint)
        if name == "repeat":
            self._arity(1, args, e, "method `repeat`")
            t = base(self.check_expr(args[0]))
            if not is_int(t):
                self.type_mismatch("usize", t, args[0].span)
            e.call_kind = "builtin"
            return "String"
        if name == "as_bytes":
            self._arity(0, args, e, "method `as_bytes`")
            e.call_kind = "builtin"
            return "&[u8]"
        if name == "bytes":
            self._arity(0, args, e, "method `bytes`")
            e.call_kind = "builtin"
            return "Iter<u8>"
        if name == "char_indices":
            self._arity(0, args, e, "method `char_indices`")
            e.call_kind = "builtin"
            return "Iter<(usize,char)>"
        if name in ("find", "rfind"):
            self._arity(1, args, e, f"method `{name}`")
            t = base(self.check_expr(args[0]))
            if t not in ("str", "String", "char"):
                self.type_mismatch("&str", t, args[0].span)
            e.call_kind = "builtin"
            return "Option<usize>"
        self.no_method(name, rt, e.span)

    def _check_char_method(self, e, name, args, rt):
        if name == "to_string":
            self._arity(0, args, e, "method `to_string`")
            e.call_kind = "builtin"
            return "String"
        if name in (
            "is_ascii", "is_ascii_digit", "is_ascii_alphabetic",
            "is_ascii_alphanumeric", "is_ascii_uppercase", "is_ascii_lowercase",
            "is_ascii_hexdigit", "is_ascii_whitespace", "is_ascii_punctuation",
            "is_alphabetic", "is_alphanumeric", "is_numeric", "is_uppercase",
            "is_lowercase", "is_whitespace", "is_control",
        ):
            self._arity(0, args, e, f"method `{name}`")
            e.call_kind = "builtin"
            return "bool"
        if name in ("len_utf8", "len_utf16"):
            self._arity(0, args, e, f"method `{name}`")
            e.call_kind = "builtin"
            return "usize"
        if name == "to_digit":
            self._arity(1, args, e, "method `to_digit`")
            t = base(self.check_expr(args[0]))
            if not is_int(t):
                self.type_mismatch("u32", t, args[0].span)
            e.call_kind = "builtin"
            return "Option<u32>"
        if name == "clone":
            self._arity(0, args, e, "method `clone`")
            e.call_kind = "builtin"
            return "char"
        self.no_method(name, rt, e.span)

    def _check_scalar_method(self, e, name, args, rt):
        if is_int(rt):
            if name == "abs":
                self._arity(0, args, e, "method `abs`")
                e.call_kind = "builtin"
                return rt
            if name in ("min", "max", "wrapping_add", "wrapping_sub",
                        "wrapping_mul", "saturating_add", "saturating_sub",
                        "saturating_mul"):
                self._arity(1, args, e, f"method `{name}`")
                it = base(self.check_expr(args[0], hint=rt))
                if it != rt:
                    self.type_mismatch(rt, it, args[0].span)
                e.call_kind = "builtin"
                return rt
            if name in ("checked_add", "checked_sub", "checked_mul", "checked_div",
                        "checked_rem"):
                self._arity(1, args, e, f"method `{name}`")
                it = base(self.check_expr(args[0], hint=rt))
                if it != rt:
                    self.type_mismatch(rt, it, args[0].span)
                e.call_kind = "builtin"
                return f"Option<{rt}>"
            if name in ("overflowing_add", "overflowing_sub", "overflowing_mul",
                        "overflowing_div", "overflowing_rem"):
                self._arity(1, args, e, f"method `{name}`")
                it = base(self.check_expr(args[0], hint=rt))
                if it != rt:
                    self.type_mismatch(rt, it, args[0].span)
                e.call_kind = "builtin"
                return f"({rt},bool)"
            if name in ("checked_neg", "wrapping_neg", "saturating_neg"):
                self._arity(0, args, e, f"method `{name}`")
                e.call_kind = "builtin"
                return f"Option<{rt}>" if name == "checked_neg" else rt
            if name == "overflowing_neg":
                self._arity(0, args, e, f"method `{name}`")
                e.call_kind = "builtin"
                return f"({rt},bool)"
            if name == "pow":
                self._arity(1, args, e, "method `pow`")
                it = base(self.check_expr(args[0]))
                if not is_int(it):
                    self.type_mismatch("u32", it, args[0].span)
                e.call_kind = "builtin"
                return rt
        if is_float(rt):
            if name in ("sqrt", "abs", "floor", "ceil", "round"):
                self._arity(0, args, e, f"method `{name}`")
                e.call_kind = "builtin"
                return rt
            if name == "powi":
                self._arity(1, args, e, "method `powi`")
                it = base(self.check_expr(args[0]))
                if not is_int(it):
                    self.type_mismatch("i32", it, args[0].span)
                e.call_kind = "builtin"
                return rt
        if name == "to_string":
            self._arity(0, args, e, "method `to_string`")
            e.call_kind = "builtin"
            return "String"
        if name == "clone":
            self._arity(0, args, e, "method `clone`")
            e.call_kind = "builtin"
            return rt
        self.no_method(name, rt, e.span)

    def _check_os_arg_method(self, e, name, args, rt):
        if rt == "ArgsOs" and name == "nth":
            self._arity(1, args, e, "method `nth`")
            it = base(self.check_expr(args[0]))
            if not is_int(it):
                self.type_mismatch("usize", it, args[0].span)
            e.call_kind = "builtin"
            return "Option<OsString>"
        if rt == "OsString" and name == "into_string":
            self._arity(0, args, e, "method `into_string`")
            e.call_kind = "builtin"
            return "Result<String, OsString>"
        self.no_method(name, rt, e.span)
