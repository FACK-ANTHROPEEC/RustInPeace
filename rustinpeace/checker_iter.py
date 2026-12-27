"""Method typing and ownership for the built-in Iterator subset."""
from . import ast_nodes as A
from .checker_types import (
    base, compat, fn_type_parts, is_fn_type, is_int, is_numeric,
    is_tuple, tuple_elems, type_head, unknown,
)
from .diagnostics import CompileError, Label
from .comparison import check_comparator
from .types import is_mut_ref, is_ref, unwrap_generic


class IteratorMixin:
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
            return f"Iter<&{elem}>" if name == "iter" else f"Iter<{elem}>"
        if head in ("HashMap", "BTreeMap") and rargs is not None and len(rargs) == 2:
            self._arity(0, e.args, e, f"method `{name}`")
            kt = self._collection_view_type(rargs[0])
            vt = self.resolve_ty(rargs[1])
            e.call_kind = "builtin"
            return f"Iter<(&{kt},&{vt})>" if name == "iter" else f"Iter<({kt},{vt})>"
        return None

    def _unwrap_iter_elem(self, ty):
        """Project Iterator::Item through adapters that retain their cursor type.

        Iter<T> denotes an erased producer of T. Peekable<I> and Fuse<I>
        carry their input cursor instead, including borrowed and custom I.
        """
        wrapped = False
        while ty.startswith(("Peekable<", "Fuse<")) and ty.endswith(">"):
            wrapped = True
            ty = ty[ty.index("<") + 1:-1]
            while is_mut_ref(ty):
                ty = base(ty)
        if wrapped and type_head(ty)[0] in self.iter_items:
            return self._iterator_item(ty)
        if ty == "Chars":
            return "char"
        for prefix in (
            "Iter<", "Once<", "iter::Once<", "std::iter::Once<",
            "IntoIter<", "vec::IntoIter<", "std::vec::IntoIter<",
        ):
            if ty.startswith(prefix) and ty.endswith(">"):
                return ty[len(prefix):-1]
        return None

    def _check_peekable_method(self, e, elem):
        name = e.name
        e.call_kind = "builtin"
        e.iterator_method = True
        e.iterator_item = self.resolve_ty(elem)
        self.require_mut_borrow(e.recv)
        if name in ("peek", "peek_mut"):
            self._arity(0, e.args, e, f"method `{name}`")
            # Both operations fill the lookahead slot through &mut self.
            # Even a shared result prevents advancing until its last use.
            ref = "&mut " if name == "peek_mut" else "&"
            return f"Option<{ref}{elem}>"
        self._arity(1, e.args, e, f"method `{name}`")
        e.exclusive_receiver = self._borrow_place_root(e.recv, True, e.span, method=True)
        if name == "next_if":
            pred, ret = self._adapter_closure_arg(e, "&" + elem, name)
            if ret not in ("bool", "!"):
                self.type_mismatch("bool", ret, pred.span)
        else:
            arg = e.args[0]
            ty = self.check_expr(arg, hint="&" + elem)
            if (not is_ref(ty) and ty != "str") or not compat(elem, base(ty)):
                self.type_mismatch("&" + elem, ty, arg.span)
            if is_ref(elem) != is_ref(base(ty)) and "str" not in (base(elem), base(ty)):
                self.type_mismatch("&" + elem, ty, arg.span)
            self.require_bound(elem, "PartialEq", arg.span)
        return f"Option<{elem}>"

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
                self._check_iterator_input(ptys[0], elem, cl.span)
                cl.ty = self.resolve_ty(t)
                return cl, self.resolve_ty(ret)
            bt = base(t)
            raise CompileError(
                f"the method `{what}` expects a closure here, found `{bt}`",
                code="E0277", span=cl.span,
                labels=[Label(cl.span, f"`{bt}` is not a closure", True)],
                help="write a closure like `|x| x * 2`")
        t = self._check_closure(cl, params=[elem])
        cl.ty = t
        params, ret = fn_type_parts(t)
        self._check_iterator_input(params[0], elem, cl.span)
        return cl, ret

    def _check_iterator_input(self, param, elem, span):
        # FnMut receives the precise item (or &Item for a predicate).
        # General call-site auto-deref would accept an incompatible callback.
        expected = self.norm_type(param)
        if self.unify_ty(expected, elem):
            return
        # String literals in inferred containers use the short type str.
        if (expected, elem) in (("&str", "str"), ("&&str", "&str")):
            return
        self.type_mismatch(elem, expected, span)

    def _adapter_map(self, e, elem, it_t, hint):
        _cl, ret = self._adapter_closure_arg(e, elem, "map")
        e.call_kind = "builtin"
        return f"Iter<{ret}>"

    def _adapter_filter(self, e, elem, it_t, hint):
        cl, ret = self._adapter_closure_arg(e, "&" + elem, "filter")
        if ret != "bool":
            self.type_mismatch("bool", base(ret), cl.span)
        e.call_kind = "builtin"
        return it_t

    def _adapter_filter_map(self, e, elem, it_t, hint):
        cl, ret = self._adapter_closure_arg(e, elem, e.name)
        inner_opt = unwrap_generic(ret, "Option")
        if inner_opt is None:
            self.type_mismatch("Option<_>", base(ret), cl.span)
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
            self.type_mismatch(acc_ty, base(ret), cl.span)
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
            self.type_mismatch("Option<_>", base(ret), cl.span)
            inner_opt = "?"
        self.move_if_needed(args[0])
        e.call_kind = "builtin"
        return f"Iter<{inner_opt}>"

    def _adapter_other_iter(self, e, elem, what):
        self._arity(1, e.args, e, f"method `{what}`")
        other = e.args[0]
        ot = self.resolve_ty(self.check_expr(other))
        oel = self._into_item(ot, other.span)
        e.other_item = oel
        self.move_if_needed(other)
        return ot, oel

    def _refine_iterable_int(self, node, target):
        """Apply a later element constraint to a source made of integer literals."""
        if not is_int(target) or target == "i32":
            return False
        if isinstance(node, A.MethodCall) and node.name == "into_iter":
            if not self._refine_iterable_int(node.recv, target):
                return False
        elif isinstance(node, A.Ident):
            if not self._refine_flex_collection(node.name, f"Vec<{target}>"):
                return False
        else:
            if isinstance(node, A.Macro) and node.name == "vec":
                items = node.args[:1] if node.repeat else node.args
            elif isinstance(node, A.ArrayLit):
                items = node.items[:1] if node.repeat else node.items
            elif isinstance(node, A.Range):
                items = [n for n in (node.start, node.end) if n is not None]
            elif isinstance(node, A.Call) and getattr(node, "call_kind", None) in ("some", "ok"):
                items = node.args
            else:
                return False
            if not items or not all(self._is_unsuffixed_int_lit(x) for x in items):
                return False
            for item in items:
                self.check_expr(item, hint=target)
        node.ty = node.ty.replace("i32", target)
        return True

    def _adapter_chain(self, e, elem, it_t, hint):
        ot, oel = self._adapter_other_iter(e, elem, "chain")
        if not compat(elem, oel):
            if elem == "i32" and self._refine_iterable_int(e.recv, oel):
                it_t = f"Iter<{oel}>"
            elif not (oel == "i32" and self._refine_iterable_int(e.args[0], elem)):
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

    def _bound_item(self, ty, *, iterator=False):
        """Return the element guaranteed by an associated Item equality."""
        for bound in self.cur_tbounds.get(ty, ()):
            name, args = type_head(bound)
            if name == "Iterator" or (name == "IntoIterator" and not iterator):
                return args[0] if args else f"{ty}::Item"
        return None

    def _into_item(self, ty, span):
        """Element produced by an IntoIterator argument, including arrays."""
        constrained = self._bound_item(ty)
        if constrained:
            return constrained
        inner = base(ty)
        head, args = type_head(inner)
        if head in self.trait_impls.get("IntoIterator", {}) and not is_ref(ty):
            associated = self._trait_resolver().resolve_assoc("IntoIterator", inner, "Item")
            if associated:
                return associated
        if inner in ("str", "String"):
            raise CompileError(f"`{ty}` is not an iterator", code="E0277", span=span,
                               help="iterate over the characters with `.chars()`")
        if head in ("HashMap", "BTreeMap", "VecDeque") and args:
            self._collection_view_type(args[0])
            inner = self.resolve_ty(inner)
            head, args = type_head(inner)
        item = self._unwrap_iter_elem(inner) or self._iter_elem(inner, span)
        if not is_ref(ty):
            return item
        mutable = is_mut_ref(ty)
        ref = "&mut " if mutable else "&"
        if head in ("HashMap", "BTreeMap") and args:
            return f"(&{args[0]},{ref}{args[1]})"
        if head in self.iter_items or self._unwrap_iter_elem(inner):
            if mutable:
                return item
        elif not (head == "HashSet" and mutable):
            return ref + item
        raise CompileError(f"`{ty}` is not an iterator", code="E0277", span=span)

    def _adapter_numeric(self, e, elem, it_t, hint):
        self._arity(0, e.args, e, f"method `{e.name}`")
        target = base(elem)
        if not is_numeric(target):
            raise CompileError(
                f"the trait `{e.name.title()}` is not implemented for `{elem}`",
                code="E0277", span=e.span,
                labels=[Label(e.span, f"cannot compute the {e.name} of `{elem}`", True)])
        e.call_kind = "builtin"
        return target

    def _adapter_copy(self, e, elem, it_t, hint):
        self._arity(0, e.args, e, f"method `{e.name}`")
        if not is_ref(elem) or is_mut_ref(elem):
            raise CompileError(
                f"expected an iterator that yields references, but it yields `{elem}`",
                code="E0271", span=e.span)
        target = base(elem)
        bound = "Copy" if e.name == "copied" else "Clone"
        if not self.satisfies_bound(target, bound):
            raise CompileError(f"the trait bound `{target}: {bound}` is not satisfied",
                               code="E0277", span=e.span)
        e.call_kind = "builtin"
        return f"Iter<{target}>"

    def _adapter_flatten(self, e, elem, it_t, hint):
        if e.name == "flat_map":
            _, elem = self._adapter_closure_arg(e, elem, e.name)
        else:
            self._arity(0, e.args, e, "method `flatten`")
        item = self._into_item(elem, e.span)
        e.flatten_source = elem
        e.call_kind = "builtin"
        return f"Iter<{item}>"

    def _adapter_select(self, e, elem, it_t, hint):
        """Predicates take a reference when the adapter retains the item."""
        name = e.name
        if name in ("min_by", "max_by"):
            check_comparator(self, e, elem)
            return f"Option<{elem}>"
        arg = elem if name in ("position", "find_map") else "&" + elem
        cl, output = self._adapter_closure_arg(e, arg, name)
        e.call_kind = "builtin"
        if name == "find_map":
            if unwrap_generic(output, "Option") is None:
                self.type_mismatch("Option<_>", output, cl.span)
            return output
        if name in ("min_by_key", "max_by_key"):
            self.require_bound(output, "Ord", cl.span)
            return f"Option<{elem}>"
        expected = "()" if name == "inspect" else "bool"
        if not compat(expected, output):
            self.type_mismatch(expected, output, cl.span)
        if name == "position":
            return "Option<usize>"
        if name == "find":
            return f"Option<{elem}>"
        return it_t

    def _adapter_reduce(self, e, elem, it_t, hint):
        self._arity(1, e.args, e, "method `reduce`")
        f = e.args[0]
        f.ty = self.check_expr(f, hint=f"fn({elem},{elem})->{elem}")
        if not is_fn_type(f.ty):
            self.type_mismatch(f"fn({elem},{elem})->{elem}", f.ty, f.span)
        params, ret = fn_type_parts(f.ty)
        if len(params) != 2 or not all(compat(elem, t) for t in (*params, ret)):
            self.type_mismatch(f"fn({elem},{elem})->{elem}", f.ty, f.span)
        e.call_kind = "builtin"
        return f"Option<{elem}>"

    def _collect_fallible(self, e, elem, head, args):
        """Short-circuit on the first None or Err and collect the success items."""
        item_head, parts = type_head(elem)
        count = 1 if head == "Option" else 2
        if item_head != head or not parts or len(parts) != count or len(args) != count:
            raise CompileError(f"cannot collect `{elem}` into `{head}`", code="E0277", span=e.span)
        inner_head, inner_args = type_head(args[0])
        success = parts[0]
        helper = self.resolve_from_iter(args[0], success)
        if not helper:
            raise CompileError(f"cannot collect `{success}` into `{args[0]}`",
                               code="E0277", span=e.span)
        if inner_head in ("Vec", "VecDeque", "HashSet"):
            if inner_args and not unknown(inner_args[0]) and not compat(inner_args[0], success):
                self.type_mismatch(inner_args[0], success, e.span)
            if inner_head == "HashSet":
                self._key_bounds(args[0], success, e.span)
            collected = f"{inner_head}<{success}>"
        elif inner_head in ("BTreeMap", "HashMap"):
            if not is_tuple(success) or len(tuple_elems(success)) != 2:
                self.type_mismatch("(K,V)", success, e.span)
            self._key_bounds(args[0], tuple_elems(success)[0], e.span)
            collected = f"{inner_head}<{','.join(tuple_elems(success))}>"
        else:
            collected = args[0]
        e.collect_wrapper = head
        e.success_type = success
        e.from_iter_fn = helper
        if head == "Option":
            return f"Option<{collected}>"
        if not compat(parts[1], args[1]):
            self.type_mismatch(args[1], parts[1], e.span)
        return f"Result<{collected},{parts[1]}>"

    def _adapter_collect(self, e, elem, it_t, hint):
        self._arity(0, e.args, e, "method `collect`")
        e.call_kind = "builtin"
        target = self.norm_type(e.turbofish[0]) if e.turbofish else (base(hint) if hint is not None else None)
        if target is not None:
            target = self.resolve_ty(target)
            thead, targs = type_head(target)
            if thead in ("Option", "Result") and targs:
                return self._collect_fallible(e, elem, thead, targs)
            helper = self.resolve_from_iter(target, elem)
            if thead in ("HashSet", "Vec", "VecDeque") and targs and not unknown(targs[0]):
                declared = targs[0]
                if elem == "i32" and self._refine_iterable_int(e.recv, declared):
                    elem = declared
                if ((is_ref(declared) != is_ref(elem) and elem != "str" and declared != "str")
                        or not compat(declared, elem)):
                    raise CompileError(
                        f"a value of type `{target}` cannot be built from an iterator over `{elem}`",
                        code="E0277", span=e.span,
                        help="use `.copied()` or `.cloned()` when collecting references into owned values"
                             if is_ref(elem) and not is_ref(declared) else None)
            if thead == "HashSet":
                self._key_bounds(target, elem, e.span)
                e.from_iter_fn = helper or "_rp_collect_set"
                if targs and len(targs) == 1 and not unknown(targs[0]):
                    t_el = targs[0]
                    if not (compat(t_el, elem) or compat(elem, t_el) or "?" in elem):
                        self.type_mismatch(f"HashSet<{t_el}>", f"HashSet<{elem}>", e.span)
                    return f"HashSet<{t_el}>"
                return f"HashSet<{elem}>"
            if helper is not None:
                e.from_iter_fn = helper
                if thead in ("Vec", "VecDeque"):
                    return f"{thead}<{elem}>"
                if thead in ("HashMap", "BTreeMap"):
                    if not is_tuple(elem) or len(tuple_elems(elem)) != 2:
                        self.type_mismatch("(K,V)", elem, e.span)
                    k_ty, v_ty = tuple_elems(elem)
                    self._key_bounds(target, k_ty, e.span)
                    return f"{thead}<{k_ty},{v_ty}>"
                return target
            if not unknown(target) and target != "()":
                raise CompileError(
                    f"a value of type `{target}` cannot be built from an iterator over elements of type `{elem}`",
                    code="E0277", span=e.span,
                    labels=[Label(e.span, f"value of type `{target}` cannot be built from `Iter<{elem}>`", True)],
                    help="consider collecting into `Vec<_>`, `VecDeque<_>`, `String`, `HashMap<_, _>`, `BTreeMap<_, _>`, or `HashSet<_>`")
        e.from_iter_fn = self.resolve_from_iter(f"Vec<{elem}>", elem)
        return f"Vec<{elem}>"

    def _adapter_pred(self, e, elem, it_t, hint):
        cl, ret = self._adapter_closure_arg(e, elem, e.name)
        if ret != "bool":
            self.type_mismatch("bool", base(ret), cl.span)
        e.call_kind = "builtin"
        return "bool"

    def _adapter_for_each(self, e, elem, it_t, hint):
        self._adapter_closure_arg(e, elem, "for_each")
        e.call_kind = "builtin"
        return "()"

    def _adapter_take_skip(self, e, elem, it_t, hint):
        self._arity(1, e.args, e, f"method `{e.name}`")
        self._usize_arg(e.args[0])
        e.call_kind = "builtin"
        return it_t

    _ADAPTER_HANDLERS = {
        "map": _adapter_map,
        "filter": _adapter_filter,
        "filter_map": _adapter_filter_map,
        "map_while": _adapter_filter_map,
        "fold": _adapter_fold,
        "scan": _adapter_scan,
        "chain": _adapter_chain,
        "zip": _adapter_zip,
        "eq": _adapter_eq,
        "sum": _adapter_numeric,
        "product": _adapter_numeric,
        "copied": _adapter_copy,
        "cloned": _adapter_copy,
        "flatten": _adapter_flatten,
        "flat_map": _adapter_flatten,
        "find": _adapter_select,
        "find_map": _adapter_select,
        "position": _adapter_select,
        "inspect": _adapter_select,
        "take_while": _adapter_select,
        "skip_while": _adapter_select,
        "min_by": _adapter_select,
        "max_by": _adapter_select,
        "min_by_key": _adapter_select,
        "max_by_key": _adapter_select,
        "reduce": _adapter_reduce,
        "step_by": _adapter_take_skip,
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
        "count": lambda elem, it_t: "usize",
        "min": lambda elem, it_t: f"Option<{elem}>",
        "max": lambda elem, it_t: f"Option<{elem}>",
        "cycle": lambda elem, it_t: it_t,
        "rev": lambda elem, it_t: it_t,
    }

    def _check_adapter(self, e, elem, hint=None):
        """Lazy adapters and consuming operations on `Iter<T>` / `Chars`. Returns the result
        type, or None when `e.name` is not an adapter."""
        name = e.name
        elem = self.resolve_ty(elem)
        it_t = f"Iter<{elem}>"
        if name == "size_hint":
            self._arity(0, e.args, e, "method `size_hint`")
            e.iterator_method = True
            e.iterator_item = elem
            e.call_kind = "builtin"
            return "(usize,Option<usize>)"
        if name in ("peekable", "fuse"):
            self._arity(0, e.args, e, f"method `{name}`")
            e.iterator_method = True
            e.iterator_item = elem
            e.by_value = True
            e.call_kind = "builtin"
            adapter = "Peekable" if name == "peekable" else "Fuse"
            return f"{adapter}<{self.resolve_ty(e.recv.ty)}>"
        if name not in self._ADAPTER_HANDLERS and name not in self._SIMPLE_ADAPTERS:
            return None
        e.iterator_method = True
        e.iterator_item = elem
        if name in ("min", "max"):
            self.require_bound(elem, "Ord", e.span)
        if name in ("find", "find_map", "position", "any", "all"):
            self.require_mut_borrow(e.recv)
        else:
            e.by_value = True
        handler = self._ADAPTER_HANDLERS.get(name)
        if handler is not None:
            return handler(self, e, elem, it_t, hint)
        simple = self._SIMPLE_ADAPTERS.get(name)
        if simple is not None:
            self._arity(0, e.args, e, f"method `{name}`")
            e.call_kind = "builtin"
            return simple(elem, it_t)
        return None
