"""Calls: free functions, generic inference, methods, trait methods, mini-std."""
from . import ast_nodes as A
from .call_constraints import ArgumentHints, variant_signature
from .defaults import default_for, check_default_call
from .comparison import check_ordering
from .diagnostics import CompileError, Label, name_hint
from .checker_types import (
    unknown,
    array_parts, base, compat, fn_bound_type, fn_type_parts, is_fn_bound, is_float, is_fn_type, is_infer_var, is_int,
    is_numeric, slice_elem, split_args, subst_assoc, subst_type, type_head,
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
        # An immediate closure has no expected function signature. Its body
        # must resolve member lookups before argument types are available.
        # The callee is itself an operand. Its side effects and captured
        # loans precede argument evaluation, even for a nested call.
        with self._used_later(*args):
            ty = self.check_expr(callee)
        signature = fn_type_parts(strip_all_refs(ty))
        if not signature:
            raise CompileError(f"expected function, found `{ty}`", code="E0618", span=e.span)
        e.call_kind = "indirect_call"
        return self._check_callable_args(e, *signature, hint, "this function")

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
        e.call_kind = "closure_call"
        return self._check_callable_args(e, ptys, rty, hint, f"closure `{name}`")

    def _check_callable_args(self, e, ptys, rty, hint, display):
        args = e.args
        if len(args) != len(ptys):
            self._arity(len(ptys), args, e, display)
        if hint and unknown(rty):
            self.unify_ty(rty, hint)
        hints = ArgumentHints(self, ptys, args)
        for pt, a in zip(ptys, self._operands(args)):
            pt = self.resolve_ty(pt)
            t = self.check_expr(a, hint=hints.resolve(pt))
            self._check_ref_shape(pt, t, a)
            literal = self._is_unsuffixed_int_lit(a) or isinstance(a, A.FloatLit) and not a.suffix
            if is_infer_var(pt) and literal and not hint:
                self.literal_defaults.append((pt, a, t))
            elif self.unify_ty(pt, t):
                pt = self.resolve_ty(pt)
            else:
                # Preserve reference layers inside generic arguments. The
                # more permissive operator compatibility rule strips them.
                self.unify(pt, t, {}, (), a.span)
            if not self._reborrow_argument(a, pt):
                self.move_if_needed(a)
        self._solve_pending_calls()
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
        cvar = None if callee.resolved_item else self.lookup(name)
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
                if cvar.moved and not self.unsafe_depth:
                    self.moved_use_error(name, cvar, callee.span)
                if bkind == "once":
                    callee.ty = cvar.type
                    self.move_if_needed(callee)
                return self._check_closure_var_call(cvar, name, callee, args, e, ptys, rty, hint=hint)
        if cvar is not None and is_fn_type(strip_all_refs(cvar.type)):
            ptys, rty = fn_type_parts(strip_all_refs(cvar.type))
            return self._check_closure_var_call(
                cvar, name, callee, args, e, ptys, rty, check_moved=True, hint=hint)
        if cvar is not None:
            raise CompileError(f"expected function, found `{cvar.type}`", code="E0618",
                               span=callee.span)
        if name == "drop" and name not in self.fns and name not in self.uses:
            return self._check_mini_std_call(("std", "mem", "drop"), args, e)
        if name in ("Some", "Ok", "Err"):
            return self._check_builtin_constructor(name, callee.turbofish, args, e, hint)
        if name in self.structs and self.tuple_structs.get(name):
            fields = self.structs[name]
            self._arity(len(fields), args, e, f"tuple struct `{name}`")
            params = self.struct_tparams.get(name, [])
            e.call_kind = "tuple_struct"
            return self._check_constructor(e, name, params, callee.turbofish,
                                           [ty for _, ty in fields], hint)
        fn = self.fns.get(name)
        if fn is None:
            path = self.uses.get(name)
            if path is not None:
                self.mark_imports(name)
                if len(path) == 2 and path[0] in self.enums and path[1] in self.enums[path[0]]:
                    e.callee = A.Path([path[0], path[1]], callee.span, turbofish=callee.turbofish)
                    return self._check_call_inner(e, hint=hint)
                return self._check_mini_std_call(path, args, e)
            if name in self.aliases:
                raise CompileError(f"expected function, tuple struct or tuple variant, found type alias `{name}`",
                                   code="E0423", span=callee.span)
            raise CompileError(
                f"cannot find function `{name}` in this scope", code="E0425", span=callee.span,
                help=name_hint(name, self.fns))
        self.referenced.add(name)
        e.call_kind = "fn"
        if fn.tparams:
            return self._check_generic_call(fn, args, e, hint=hint)
        self._type_arguments(name, callee.turbofish, 0, e.span)
        self._check_call_args(fn, args, e)
        return fn.ret

    def _check_builtin_constructor(self, name, explicit, args, e, hint):
        self._arity(1, args, e, "this function")
        head, params, fields = variant_signature(name)
        e.call_kind = name.lower()
        return self._check_constructor(e, head, params, explicit, fields, hint)

    def _check_path_call(self, e, callee, args, hint=None):
        parts = callee.parts
        full = tuple(parts)
        if parts and parts[0] in self.uses:
            self.mark_imports(parts[0])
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
        # A local type can share a standard collection's name. Its inherent
        # constructor has its own arity, generic parameters and return type.
        if len(parts) == 2 and (parts[0] in self.structs or parts[0] in self.enums) and (
                parts[0], item) in self.assoc:
            return self._check_assoc_call(parts[0], item, args, e, hint=hint)
        if item == "from" and owner in self.declarations.nominal:
            matches = [(key, fn) for key, fn in self.from_impls.items() if fn.target == owner]
            if len(matches) == 1:
                e.from_key, fn = matches[0]
                e.call_kind = "from_impl"
                if fn.tparams:
                    return self._check_generic_call(fn, args, e, hint=hint)
                self._type_arguments(owner, callee.owner_args, 0, e.span)
                self._type_arguments(item, callee.turbofish, 0, e.span)
                self._check_call_args(fn, args, e)
                return fn.ret
        if item == "default" and (owner, item) not in self.assoc:
            return check_default_call(self, owner, e, hint)
        if (owner, item) in (("Option", "Some"), ("Result", "Ok"), ("Result", "Err")):
            return self._check_builtin_constructor(item, self._variant_args(callee), args, e, hint)
        if owner in ("Vec", "VecDeque", "Box", "HashMap", "BTreeMap", "HashSet", "String"):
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
        if full == ("std", "hint", "unreachable_unchecked"):
            self._arity(0, args, e, "function `unreachable_unchecked`")
            if not self.unsafe_depth:
                raise CompileError("call to unsafe function requires an unsafe block", code="E0133", span=e.span)
            e.call_kind = "unreachable_unchecked"
            return "!"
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
        if full[-1] == "from_iter" and full[:-1] in (
                ("Vec",), ("std", "vec", "Vec"), ("VecDeque",),
                ("std", "collections", "VecDeque"), ("std", "collections", "vec_deque", "VecDeque")):
            owner = full[-2]
            self._arity(1, args, e, f"function `{owner}::from_iter`")
            source = self.check_expr(args[0])
            item = self._into_item(source, args[0].span)
            elem = unwrap_generic(base(hint), owner) if hint else None
            if elem and not unknown(elem):
                if item == "i32" and self._refine_iterable_int(args[0], elem):
                    item = elem
                if not compat(elem, item) or (is_ref(item) != is_ref(elem) and item != "str"):
                    raise CompileError(f"expected an iterator over `{elem}`, found `{item}`",
                                       code="E0277", span=e.span)
            self.move_if_needed(args[0])
            e.call_kind = "sequence_from_iter"
            e.from_iter_fn = self.resolve_from_iter(owner, item)
            return f"{owner}<{item}>"
        if full[:-1] in (("VecDeque",), ("std", "collections", "VecDeque"),
                         ("std", "collections", "vec_deque", "VecDeque")):
            if full[-1] in ("new", "with_capacity"):
                self._arity(int(full[-1] == "with_capacity"), args, e, f"function `VecDeque::{full[-1]}`")
                if args:
                    self._usize_arg(args[0])
                e.call_kind = "deque_new"
                return hint or f"VecDeque<{self.fresh_infer()}>"
            if full[-1] == "from":
                return self._check_vec_from_call(args, e, hint=hint, target="VecDeque")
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
        if parts in (["String", "new"], ["String", "with_capacity"]):
            self._arity(int(parts[1] == "with_capacity"), args, e, f"function `String::{parts[1]}`")
            if args:
                self._usize_arg(args[0])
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
        if parts in (["String", "from_utf8"], ["String", "from_utf8_unchecked"]):
            self._arity(1, args, e, f"function `String::{parts[1]}`")
            if parts[1] == "from_utf8_unchecked" and not self.unsafe_depth:
                raise CompileError("call to unsafe function requires an unsafe block", code="E0133", span=e.span)
            t = base(self.check_expr(args[0]))
            self._require_byte_vec(t, args[0].span, "Vec<u8>")
            self.move_if_needed(args[0])
            e.call_kind = parts[1]
            return "String" if parts[1] == "from_utf8_unchecked" else "Result<String,String>"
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

    def _check_vec_from_call(self, args, e, hint=None, target="Vec"):
        self._arity(1, args, e, f"function `{target}::from`")
        elem = unwrap_generic(base(hint), target) if hint else None
        # Array literals and vec! use the element type of the destination.
        arg_hint = None
        if elem and not unknown(elem):
            arg_hint = f"[{elem}]" if isinstance(args[0], A.ArrayLit) else f"Vec<{elem}>"
        actual = self.resolve_ty(self.check_expr(args[0], hint=arg_hint))
        t = base(actual)
        ap = array_parts(t)
        se = slice_elem(t)
        source, params = type_head(t)
        if not is_ref(actual) and source in ("Vec", "VecDeque") and params:
            res_t = f"{target}<{params[0]}>"
        elif not is_ref(actual) and ap is not None:
            res_t = f"{target}<{ap[0]}>"
        elif target == "VecDeque" or source == "VecDeque":
            raise CompileError(f"the trait bound `{target}<_>: From<{actual}>` is not satisfied",
                               code="E0277", span=e.span,
                               note="use an owned vector, deque or fixed-size array")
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
        e.call_kind = "deque_from" if target == "VecDeque" else "vec_from"
        return res_t

    def _check_enum_variant_call(self, en, vn, args, e, hint=None):
        variants = self.enums[en]
        fts = variants[vn] or []
        self._arity(len(fts), args, e, f"enum variant `{en}::{vn}`")
        decl_tps = self.enum_tparams.get(en) or []
        e.call_kind = "enum_variant"
        return self._check_constructor(e, en, decl_tps, self._variant_args(e.callee), fts, hint)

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

    def _check_call_args(self, fn, args, e, subst=None, *, param_types=None):
        e.borrow_signature = self._call_regions(fn)
        e.outlives = getattr(fn.body, "outlives", ())
        if len(args) != len(fn.params):
            self._arity(len(fn.params), args, e, f"function `{fn.name}`")
        if param_types is None:
            param_types = (subst_type(p.ty, subst or {}) for p in fn.params)
        for a, pty in zip(self._operands(args), param_types):
            t = self.check_expr(a, hint=pty, access="borrow" if is_ref(pty) else "read")
            self._check_ref_shape(pty, t, a)
            if unknown(pty) and self.unify_ty(pty, t):
                pty = self.resolve_ty(pty)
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
            for bound in self._expanded_bounds(self.cur_tbounds[head], head):
                trait, _ = type_head(bound)
                if trait in self.traits and name in self.traits[trait]:
                    hits.append((bound, self.traits[trait][name]))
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
            self.mark_imports(dh)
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
        if getattr(e, "by_value", False) or (getattr(e, "call_kind", None) == "builtin" and e.name == "into_iter"
                                             and not getattr(e, "borrowed_iterator", False)):
            self.move_if_needed(e.recv)
        elif getattr(e, "returns_slot", False) or getattr(e, "call_kind", None) == "slice_view" or (getattr(e, "call_kind", None) == "builtin" and e.name in (
                "iter", "iter_mut", "by_ref", "peek", "peek_mut", "split_at", "split_at_mut", "as_str", "trim", "chars",
                "bytes", "get", "get_mut", "entry", "keys", "values", "values_mut",
                "first", "last", "first_mut", "last_mut", "split_first", "split_last",
                "front", "back", "front_mut", "back_mut", "make_contiguous", "drain",
                "range", "range_mut",
                "split_first_mut", "split_last_mut", "windows", "chunks", "chunks_mut",
                "chunks_exact", "chunks_exact_mut", "as_chunks", "as_rchunks", "as_slice", "as_mut_slice",
                "as_ref", "as_mut", "get_or_insert", "get_or_insert_with", "lines",
                "split", "rsplit", "split_terminator", "rsplit_terminator",
                "split_inclusive", "split_at_checked", "matches", "split_whitespace", "split_ascii_whitespace",
                "split_once", "rsplit_once", "strip_prefix", "strip_suffix",
                "trim_start", "trim_end", "as_bytes", "char_indices")) or getattr(
                    e, "borrowed_iterator", False) or (
                getattr(e, "call_kind", None) in ("method", "trait_method") and is_ref(result)) or (
                getattr(e, "call_kind", None) in ("path_method", "os_str") and "&" in result):
            mutable = is_mut_ref(result) or e.name.endswith("_mut") or e.name in (
                "peek", "entry", "as_mut_slice", "drain", "get_or_insert", "get_or_insert_with") or (
                    getattr(e, "borrowed_iterator", False) and is_mut_ref(e.recv.ty))
            e.loan = self._borrow_place_root(e.recv, mutable, e.span, method=True)
            if e.loan is None and self._carries_loan(result):
                e.loan = self._temporary_loan(e.recv, mutable, e.span)
        return result

    def _collect_elem_hint(self, hint):
        """Element type an iterator must yield to `collect()` into `hint`."""
        hb = base(hint)
        head, args = type_head(hb)
        if head in ("Vec", "VecDeque", "HashSet") and args is not None and len(args) == 1:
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
            he = self._unwrap_iter_elem(hb)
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
                # Borrowing views insert a reference layer. Only the
                # underlying element can constrain the container literal.
                elem_hint = strip_ref_once(he) if name != "into_iter" and is_ref(he) else he
                recv_hint = f"Vec<{elem_hint}>"
            elif he and name in ("rev", "take", "skip", "step_by", "fuse", "peekable",
                                 "cycle", "take_while", "skip_while", "filter", "inspect"):
                recv_hint = f"Iter<{he}>"
        # An explicit callback input constrains the producer even without
        # an expected result. Preserve the distinction between Item and
        # &Item through predicates and adapters which retain their input.
        if len(args) == 1 and isinstance(args[0], A.Closure) and len(args[0].params) == 1:
            annotated = args[0].params[0].ty
            if annotated:
                item = self.norm_type(annotated)
                if name in ("filter", "find", "take_while", "skip_while", "inspect",
                            "min_by_key", "max_by_key"):
                    item = strip_ref_once(item) if is_ref(item) else None
                elif name not in ("map", "map_while", "filter_map", "flat_map", "position",
                                  "find_map", "all", "any", "for_each"):
                    item = None
                if item and isinstance(recv, (A.MethodCall, A.Range)):
                    recv_hint = f"Iter<{item}>"
        if isinstance(recv, A.Range) and name == "contains":
            self._arity(1, args, e, "method `contains`")
            self._type_arguments(name, e.turbofish, 0, e.span)
            ty = self.check_expr(args[0])
            if not is_ref(ty):
                self.type_mismatch("&_", ty, args[0].span)
            item = strip_ref_once(ty)
            if not (is_int(item) or item == "char" or is_float(item)):
                self.no_method(name, item, e.span)
            for bound in (recv.start, recv.end):
                if bound is not None:
                    found = self.check_expr(bound, hint=item)
                    if found != item:
                        self.type_mismatch(item, found, bound.span)
            recv.ty = f"Iter<{item}>"
            e.call_kind = "range_contains"
            return "bool"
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
        # User methods win before library visibility is considered. For
        # example a no_std type can define its own inherent to_string().
        if getattr(e, "no_to_string_trait", False):
            self.no_method(name, rt, e.span)
        if getattr(e, "no_alloc", False):
            sequence = rt.startswith("[") and name in (
                "to_vec", "sort", "sort_by", "sort_by_key", "sort_by_cached_key")
            string = rt == "str" and name in ("to_uppercase", "to_lowercase", "replace", "repeat")
            if sequence or string:
                self.no_method(name, rt, e.span)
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
        if head == "VecDeque" and rargs and len(rargs) == 1:
            return self._check_deque_method(e, recv, name, args, rt, rargs[0], hint)
        vec_elem = unwrap_generic(rt, "Vec")
        ap = array_parts(rt)
        elem = vec_elem or (ap[0] if ap is not None else slice_elem(rt))
        if elem is not None:
            if name == "into" and hint and unwrap_generic(hint, "Vec") and is_ref(recv.ty) and not vec_elem:
                self._arity(0, args, e, "method `into`")
                self.require_bound(elem, "Clone", e.span)
                e.call_kind = "slice_to_vec"
                return f"Vec<{elem}>"
            return self._check_sequence_method(e, recv, name, args, rt, elem, vec_elem is not None)
        if self._unwrap_iter_elem(rt) is not None:
            res = self._check_iter_method(e, recv, name, args, rt, hint=hint)
            if res is not None:
                return res
        if rt in ("String", "str") and name == "to_owned":
            self._arity(0, args, e, "method `to_owned`")
            e.call_kind = "string_conversion"
            return "String"
        if rt in ("String", "str") and name == "into" and hint in ("Cow<str>", "String"):
            self._arity(0, args, e, "method `into`")
            e.call_kind = "string_conversion"
            e.by_value = not is_ref(recv.ty)
            return hint
        if rt == "Cow<str>":
            if name in ("into_owned", "as_ref"):
                self._arity(0, args, e, f"method `{name}`")
                e.by_value = name == "into_owned"
                e.call_kind = "string_conversion" if e.by_value else "builtin"
                if not e.by_value:
                    e.string_view = True
                return "String" if e.by_value else "&str"
            return self._check_str_method(e, recv, name, args, "str", hint=hint)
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
                    for tp, ra in zip(fn.tparams[:fn.impl_param_count], r_args):
                        subst[tp.name] = ra
            e.call_kind = "method"
            e.method_target = head
            e.by_value = fn.self_kind == "value"
            if e.by_value and self.type_is_copy(rt):
                e.recv_copy = True
            projected = "::" in fn.ret or any("::" in p.ty for p in fn.params)
            if fn.tparams and (len(fn.tparams) > fn.impl_param_count or projected):
                return self._check_generic_call(fn, args, e, selfmap=subst, hint=hint)
            self._type_arguments(name, e.turbofish, 0, e.span)
            self._check_call_args(fn, args, e, subst=subst)
            subst = {key: self.resolve_ty(t) for key, t in subst.items()}
            self.check_tp_bounds(fn.tparams, subst, e.span)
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
            if not self._satisfies_impl_bound(rt, trait_name):
                self.no_method(name, rt, e.span)
            e.call_kind = "trait_method"
            e.trait_name = trait_name
            e.method_target = head
            e.by_value = tm.self_kind == "value"
            if e.by_value and self.type_is_copy(rt):
                e.recv_copy = True
            subst = resolved.subst
            if getattr(tm, "trait_default_of", None):
                values = self.impl_trait_args[(trait_name, head)]
                subst = self._trait_bindings(trait_name, [subst_type(x, subst) for x in values], e.span)
                subst["Self"] = rt
            if any(tp.name not in subst for tp in tm.tparams or ()):
                return self._check_generic_call(tm, args, e, selfmap=subst, hint=hint)
            self._type_arguments(name, e.turbofish, 0, e.span)
            self._check_call_args(tm, args, e, param_types=resolved.param_types)
            if trait_name == "Iterator" and name == "next" and head in getattr(self, "iter_items", {}):
                return f"Option<{self._iterator_item(rt)}>"
            return resolved.ret_type

        if head in self.cur_tbounds:
            item = self._bound_item(recv.ty, iterator=name != "into_iter")
            if item is None and is_ref(recv.ty):
                item = self._bound_item(rt, iterator=name != "into_iter")
            if item and name == "into_iter":
                self._arity(0, args, e, "method `into_iter`")
                self._type_arguments(name, e.turbofish, 0, e.span)
                e.call_kind = "generic_into_iter"
                e.by_value = True
                return f"Iter<{item}>"
            if item:
                result = self._check_iter_method(e, recv, name, args, rt, hint, elem=item)
                if result is not None:
                    return result
            if name == "into" and "Into" not in self.traits:
                targets = {type_head(b)[1][0] for b in self.cur_tbounds[head]
                           if b in ("Into<Cow<str>>", "Into<String>") or b.startswith("Into<Option<")}
                if targets and (hint in targets or len(targets) == 1):
                    self._arity(0, args, e, "method `into`")
                    dest = hint if hint in targets else next(iter(targets))
                    e.call_kind = "option_conversion" if dest.startswith("Option<") else "string_conversion"
                    e.by_value = True
                    return dest
            if name == "as_ref" and "AsRef" not in self.traits:
                targets = {"&" + type_head(b)[1][0] for b in self.cur_tbounds[head]
                           if b == "AsRef<str>" or b.startswith("AsRef<[")}
                if targets:
                    self._arity(0, args, e, "method `as_ref`")
                    if len(targets) > 1 and hint not in targets:
                        raise CompileError("type annotations needed for `as_ref`", code="E0283", span=e.span)
                    result = hint if hint in targets else next(iter(targets))
                    e.string_view = result == "&str"
                    e.call_kind = "builtin" if e.string_view else "slice_view"
                    return result
        trait_hit = self._trait_method_candidates(head, name) if head in self.cur_tbounds else []
        if len(trait_hit) > 1:
            names = ", ".join(f"`{t}`" for t, _ in trait_hit)
            raise CompileError(
                "multiple applicable items in scope", code="E0034", span=e.span,
                labels=[Label(e.span, f"multiple `{name}` candidates found for type `{rt}`", True)],
                note=f"candidate traits: {names}")
        if len(trait_hit) == 1:
            bound, tm = trait_hit[0]
            trait_name, trait_args = type_head(bound)
            if trait_name == "Clone":
                # Concrete T can be a primitive, a derive, or a handwritten impl.
                return None
            if tm.self_kind == "mut":
                self.require_mut_borrow(recv)
            subst = self._trait_bindings(trait_name, trait_args or (), e.span)
            subst["Self"] = head
            e.call_kind = "trait_method"
            e.trait_name = trait_name
            e.method_target = head
            e.by_value = tm.self_kind == "value"
            if e.by_value and self.type_is_copy(rt):
                e.recv_copy = True
            if len(tm.tparams or ()) > tm.impl_param_count:
                return self._check_generic_call(tm, args, e, selfmap=subst, hint=hint)
            self._type_arguments(name, e.turbofish, 0, e.span)
            assoc = {f"{head}::{key}": self.cur_equalities.get(
                        (head, bound, key), self._abstract_projection(head, bound, key))
                     for key in self.trait_assoc.get(trait_name, ())}

            def project(text):
                return subst_assoc(subst_type(text, subst), assoc)

            self._check_call_args(tm, args, e, param_types=[project(p.ty) for p in tm.params])
            return project(tm.ret)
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
        elem = elem or self._unwrap_iter_elem(rt)
        if rt.startswith("Peekable<") and name in ("peek", "peek_mut", "next_if", "next_if_eq"):
            return self._check_peekable_method(e, elem)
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
        if name in ("split_at", "split_at_checked", "is_char_boundary"):
            self._arity(1, args, e, f"method `{name}`")
            self._usize_arg(args[0])
            e.call_kind = "builtin"
            if name == "is_char_boundary":
                return "bool"
            return "(&str,&str)" if name == "split_at" else "Option<(&str,&str)>"
        if name == "truncate" and rt == "String":
            self._arity(1, args, e, "method `truncate`")
            self.require_mut_borrow(recv)
            self._usize_arg(args[0])
            self._borrow_place_root(recv, mutable=True, span=e.span, method=True)
            e.call_kind = "str_mutation"
            return "()"
        if name in ("push", "push_str", "clear", "pop") and rt == "String":
            self._arity(int(name.startswith("push")), args, e, f"method `{name}`")
            self.require_mut_borrow(recv)
            if args:
                t = self.check_expr(args[0])
                if name == "push" and t != "char":
                    self.type_mismatch("char", t, args[0].span)
                if name == "push_str" and base(t) not in ("str", "String") and t != "&Cow<str>":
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
        if name in ("split", "rsplit", "split_terminator", "rsplit_terminator",
                    "split_inclusive", "matches"):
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
            if rt == "u8" and name == "is_ascii":
                self._arity(0, args, e, "method `is_ascii`")
                e.call_kind = "builtin"
                return "bool"
            if rt.startswith("i") and name == "unsigned_abs":
                self._arity(0, args, e, "method `unsigned_abs`")
                e.call_kind = "builtin"
                return "u" + rt[1:]
            if rt.startswith("u") and name in ("div_ceil", "is_multiple_of"):
                self._arity(1, args, e, f"method `{name}`")
                ty = self.check_expr(args[0], hint=rt)
                if ty != rt:
                    self.type_mismatch(rt, ty, args[0].span)
                e.call_kind = "builtin"
                return rt if name == "div_ceil" else "bool"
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
            if name in ("sqrt", "abs", "floor", "ceil", "round", "round_ties_even", "trunc"):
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
