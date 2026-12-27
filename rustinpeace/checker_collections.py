"""Method signatures, argument checks and element inference for collections."""
from . import ast_nodes as A
from .defaults import default_for
from .comparison import check_comparator, check_search, SEARCH_METHODS
from .checker_types import array_parts, base, compat, is_infer_var, is_int, slice_elem, unknown
from .diagnostics import CompileError, Label
from .places import Place, place_of
from .types import is_mut_ref, is_ref, unwrap_generic


class CollectionMixin:
    @staticmethod
    def _cross_type_equality(left, right):
        if "Cow<str>" in (left, right) and ("str" in (left, right) or "String" in (left, right)):
            return True
        # Rust allows a deque on the left of an equality test against
        # vectors, arrays and slices, without coercing the collection itself.
        elem = unwrap_generic(left, "VecDeque")
        if elem is None:
            return False
        array = array_parts(right)
        other = array[0] if array else (slice_elem(right) or unwrap_generic(right, "Vec"))
        return other is not None and compat(elem, other)

    def _store_collection_element(self, recv, arg, elem):
        # A stored reference must outlive subsequent uses of the collection.
        # Index projections conservatively overlap, even across a rotation.
        if not getattr(arg, "loans", ()) or not self._carries_loan(self.resolve_ty(elem)):
            return
        place = place_of(recv)
        if place:
            self._store_projection(Place(place.root, place.path + ("[_]",)), arg)

    def _collection_argument(self, recv, arg, hint=None):
        # A method's implicit &mut self is reserved while its argument
        # runs. Shared reads (q.push_back(q.len())) are still allowed, but
        # a nested pop or a borrowed iterator retained at activation is not.
        self.require_mut_borrow(recv)
        reservation = self._borrow_place_root(recv, False, recv.span, method=True)
        if reservation:
            reservation.kind = "reserved"
        try:
            with self._used_later(recv):
                ty = self.check_expr(arg, hint=hint)
        finally:
            if reservation:
                self.borrows = [b for b in self.borrows if b is not reservation]
        self.require_mut_borrow(recv)
        return ty

    def _usize_arg(self, expr, *, index=False):
        if (index and isinstance(expr, A.Unary) and expr.op == "-"
                and self._is_unsuffixed_int_lit(expr)):
            raise CompileError("negative integers cannot be used to index a slice", span=expr.span,
                               help="use a non-negative index of type `usize`")
        ty = self.check_expr(expr, hint="usize")
        if ty not in ("usize", "!", "?", "_") and not is_infer_var(ty):
            if index:
                raise CompileError(f"the type of a slice index cannot be `{ty}`",
                                   code="E0277", span=expr.span,
                                   help="use a value or range of type `usize`")
            self.type_mismatch("usize", ty, expr.span)

    def _check_slice_view(self, e, recv, name, args, elem, vector):
        if name in ("as_chunks", "as_rchunks"):
            self._arity(0, args, e, f"method `{name}`")
            width = getattr(e, "chunk_width", None)
            if width is None:
                raise CompileError("a literal chunk width is required", code="E0284", span=e.span)
            self._check_int_range(width, "usize", e.span)
            groups, rest = f"&[[{elem};{width}]]", f"&[{elem}]"
            if name == "as_rchunks":
                groups, rest = rest, groups
            return f"({groups},{rest})"
        ends = ("first", "last", "first_mut", "last_mut")
        splits = ("split_first", "split_last", "split_first_mut", "split_last_mut")
        chunks = ("windows", "chunks", "chunks_exact", "chunks_mut", "chunks_exact_mut")
        views = ("as_slice", "as_mut_slice") if vector or array_parts(base(recv.ty)) else ()
        if name not in ends + splits + chunks + views + ("get", "get_mut"):
            return None
        mutable = name.endswith("_mut") or name == "as_mut_slice"
        if mutable:
            self.require_mut_borrow(recv)
        ref = "&mut " if mutable else "&"
        item, view = ref + elem, f"{ref}[{elem}]"
        self._arity(1 if name in chunks + ("get", "get_mut") else 0, args, e,
                    f"method `{name}`")
        if name in views:
            return view
        if name in ends:
            return f"Option<{item}>"
        if name in splits:
            return f"Option<({item},{view})>"
        if name in chunks:
            self._usize_arg(args[0])
            return f"Iter<{view}>"
        if isinstance(args[0], A.Range):
            for bound in (args[0].start, args[0].end):
                if bound is not None:
                    self._usize_arg(bound, index=True)
            return f"Option<{view}>"
        self._usize_arg(args[0], index=True)
        return f"Option<{item}>"

    def _check_deque_method(self, e, recv, name, args, rt, elem, hint):
        """A deque has no implicit slice view. Only share matching signatures."""
        e.call_kind = "builtin"
        if name in ("pop_front", "pop_back") and hint and is_infer_var(elem):
            # unwrap and expect pass a bare element, a typed binding passes Option<T>.
            target = unwrap_generic(hint, "Option") or hint
            if is_int(target):
                self.unify_ty(elem, target)
        if name not in ("push_front", "push_back", "insert", "extend", "append", "resize",
                        "len", "is_empty", "clear", "swap", "rotate_left", "rotate_right"):
            elem = self._collection_view_type(elem)
        if name in ("front", "front_mut", "back", "back_mut", "get", "get_mut"):
            indexed = name in ("get", "get_mut")
            self._arity(int(indexed), args, e, f"method `{name}`")
            if indexed:
                self._usize_arg(args[0])
            mutable = name.endswith("_mut")
            if mutable:
                self.require_mut_borrow(recv)
            ref = "&mut " if mutable else "&"
            return f"Option<{ref}{elem}>"
        if name in ("remove", "swap_remove_front", "swap_remove_back"):
            self._arity(1, args, e, f"method `{name}`")
            self._usize_arg(args[0])
            self.require_mut_borrow(recv)
            return f"Option<{elem}>"
        if name in ("range", "range_mut"):
            self._check_sequence_range(e, args, name)
            if name == "range_mut":
                self.require_mut_borrow(recv)
                return f"Iter<&mut {elem}>"
            return f"Iter<&{elem}>"
        if name == "make_contiguous":
            self._arity(0, args, e, "method `make_contiguous`")
            self.require_mut_borrow(recv)
            return f"&mut [{elem}]"
        if name in ("swap", "rotate_left", "rotate_right"):
            self._arity(2 if name == "swap" else 1, args, e, f"method `{name}`")
            for arg in args:
                self._usize_arg(arg)
            self.require_mut_borrow(recv)
            return "()"
        if name in ("len", "is_empty", "iter", "iter_mut", "into_iter", "contains",
                    "push_front", "push_back", "pop_front", "pop_back", "append",
                    "split_off", "extend", "clear", "insert", "truncate", "resize",
                    "retain", "retain_mut", "drain", "binary_search", "binary_search_by",
                    "binary_search_by_key", "partition_point"):
            return self._check_sequence_method(e, recv, name, args, rt, elem, True, deque=True)
        self.no_method(name, rt, e.span)

    def _check_sequence_range(self, e, args, name):
        self._arity(1, args, e, f"method `{name}`")
        if not isinstance(args[0], A.Range):
            raise CompileError(f"expected a range for `{name}`", code="E0277", span=args[0].span)
        for bound in (args[0].start, args[0].end):
            if bound is not None:
                self._usize_arg(bound, index=True)

    def _check_vec_update(self, e, recv, name, args, rt, elem):
        count = {"insert": 2, "remove": 1, "swap_remove": 1, "truncate": 1, "split_off": 1,
                 "append": 1, "retain": 1, "retain_mut": 1, "resize": 2}
        if name not in count:
            return None
        self._arity(count[name], args, e, f"method `{name}`")
        self.require_mut_borrow(recv)
        if name == "append":
            expected = f"&mut {rt}"
            t = self.check_expr(args[0], hint=expected, access="borrow")
            self._check_ref_shape(expected, t, args[0])
            if not compat(expected, t):
                self.type_mismatch(expected, t, args[0].span)
            self._reborrow_argument(args[0], expected)
            self.unify_ty(expected, t)
            self.require_mut_borrow(recv)
            # append moves the elements. The outer &mut loan on the source
            # ends here, while references in the elements can remain live.
            source = args[0].expr if isinstance(args[0], A.Unary) else args[0]
            if isinstance(source, A.Ident):
                self._remember_loans(source, source.ty)
            dest = place_of(recv)
            if dest and self._carries_loan(self.resolve_ty(elem)):
                self._store_projection(dest, source)
        elif name in ("retain", "retain_mut"):
            arg = ("&mut " if name == "retain_mut" else "&") + elem
            cl, output = self._adapter_closure_arg(e, arg, name)
            if output != "bool":
                self.type_mismatch("bool", output, cl.span)
            self.require_mut_borrow(recv)
        else:
            self._usize_arg(args[0])
            if name == "split_off":
                return rt
            if name in ("remove", "swap_remove"):
                return elem
            if name in ("insert", "resize"):
                t = self._collection_argument(recv, args[1], elem)
                self._check_ref_shape(elem, t, args[1])
                if not compat(elem, t):
                    self.type_mismatch(elem, t, args[1].span)
                self.unify_ty(elem, t)
                self.move_if_needed(args[1])
                self._store_collection_element(recv, args[1], elem)
                if name == "resize" and not self.satisfies_bound(self.resolve_ty(elem), "Clone"):
                    raise CompileError(f"the trait bound `{elem}: Clone` is not satisfied",
                                       code="E0599", span=e.span)
        return "()"

    def _check_sequence_method(self, e, recv, name, args, rt, elem, vector, *, deque=False):
        """Shared sequence methods. Deques opt in only to compatible operations."""
        e.call_kind = "builtin"
        if vector and name in ("reserve", "reserve_exact", "shrink_to_fit", "shrink_to"):
            self._arity(int(name != "shrink_to_fit"), args, e, f"method `{name}`")
            self.require_mut_borrow(recv)
            if args:
                self._usize_arg(args[0])
            e.exclusive_receiver = self._borrow_place_root(recv, True, e.span, method=True)
            e.call_kind = "capacity_hint"
            return "()"
        view = self._check_slice_view(e, recv, name, args, elem, vector)
        if view is not None:
            return view
        if name in ("to_vec", "len", "is_empty", "clone", "iter", "iter_mut", "into_iter"):
            self._arity(0, args, e, f"method `{name}`")
            if name == "into_iter" and is_ref(recv.ty):
                e.borrowed_iterator = True
                return f"Iter<{self._into_item(recv.ty, e.span)}>"
            if name == "iter":
                return f"Iter<&{elem}>"
            if name == "iter_mut":
                self.require_mut_borrow(recv)
                return f"Iter<&mut {elem}>"
            return {"len": "usize", "is_empty": "bool", "clone": rt,
                    "to_vec": f"Vec<{elem}>"}.get(name, f"Iter<{elem}>")
        if name in ("sort", "sort_unstable", "reverse"):
            self._arity(0, args, e, f"method `{name}`")
            self.require_mut_borrow(recv)
            if name != "reverse":
                self.require_bound(elem, "Ord", e.span)
            return "()"
        if name in SEARCH_METHODS:
            return check_search(self, e, elem)
        if name in ("sort_by", "sort_unstable_by", "sort_by_key", "sort_unstable_by_key",
                    "sort_by_cached_key"):
            self.require_mut_borrow(recv)
            # The comparator cannot capture the slice being reordered.
            e.exclusive_receiver = self._borrow_place_root(recv, True, e.span, method=True)
        if name in ("sort_by", "sort_unstable_by"):
            check_comparator(self, e, elem)
            return "()"
        if name in ("sort_by_key", "sort_unstable_by_key", "sort_by_cached_key"):
            cl, key = self._adapter_closure_arg(e, "&" + self.resolve_ty(elem), name)
            self.require_bound(key, "Ord", cl.span)
            self.move_if_needed(cl)
            return "()"
        if name in ("split_at", "split_at_mut", "swap", "rotate_left", "rotate_right"):
            self._arity(2 if name == "swap" else 1, args, e, f"method `{name}`")
            for arg in args:
                ty = base(self.check_expr(arg, hint="usize"))
                if not is_int(ty):
                    self.type_mismatch("usize", ty, arg.span)
            if name != "split_at":
                self.require_mut_borrow(recv)
            if name in ("split_at", "split_at_mut"):
                prefix = "&mut " if name == "split_at_mut" else "&"
                return f"({prefix}[{elem}],{prefix}[{elem}])"
            return "()"
        if name == "contains":
            self._arity(1, args, e, "method `contains`")
            self.require_bound(elem, "PartialEq", e.span)
            expected = "&" + elem
            actual = self.check_expr(args[0], hint=expected)
            self._check_ref_shape(expected, actual, args[0])
            if not compat(expected, actual):
                self.type_mismatch(expected, actual, args[0].span)
            return "bool"
        if name == "join" and base(elem) in ("String", "str", "Cow<str>"):
            self._arity(1, args, e, "method `join`")
            t = base(self.check_expr(args[0]))
            if t not in ("str", "String"):
                self.type_mismatch("&str", t, args[0].span)
            return "String"
        if not vector or (not deque and name in ("push_front", "push_back", "pop_front", "pop_back")):
            self.no_method(name, rt, e.span)
        update = self._check_vec_update(e, recv, name, args, rt, elem)
        if update is not None:
            return update
        if name in ("push", "push_front", "push_back"):
            self._arity(1, args, e, f"method `{name}`")
            rel = self.resolve_ty(elem)
            if deque and is_infer_var(rel) and self._is_unsuffixed_int_lit(args[0]):
                self.require_mut_borrow(recv)
                args[0].ty = rel
                self.literal_defaults.append((rel, args[0], self.DEFAULT_INT))
                return "()"
            t = self.resolve_ty(self._collection_argument(recv, args[0], elem))
            rel = self.resolve_ty(elem)
            int_lit_vars = getattr(self, "int_lit_vars", None) or set()
            if (
                not deque and isinstance(args[0], A.Ident)
                and args[0].name in int_lit_vars
                and is_infer_var(rel)
            ):
                if not hasattr(self, "_deferred_vec_lits"):
                    self._deferred_vec_lits = {}
                if isinstance(recv, A.Ident):
                    self._deferred_vec_lits.setdefault(recv.name, []).append(args[0].name)
                return "()"
            if not compat(rel, t):
                self.type_mismatch(rel, base(t), args[0].span)
            self._check_ref_shape(rel, t, args[0])
            self.unify_ty(rel, t)
            if isinstance(recv, A.Ident) and is_int(base(t)):
                deferred = getattr(self, "_deferred_vec_lits", {}).pop(recv.name, [])
                for dn in deferred:
                    if getattr(self, "refine_int_lit_var", None):
                        self.refine_int_lit_var(dn, base(t))
            self.move_if_needed(args[0])
            self._store_collection_element(recv, args[0], elem)
            return "()"
        if name in ("pop", "pop_front", "pop_back"):
            self._arity(0, args, e, f"method `{name}`")
            self.require_mut_borrow(recv)
            return f"Option<{elem}>"
        if name == "clear":
            self._arity(0, args, e, "method `clear`")
            self.require_mut_borrow(recv)
            e.call_kind = "builtin"
            return "()"
        if name == "dedup":
            self._arity(0, args, e, "method `dedup`")
            self.require_mut_borrow(recv)
            e.call_kind = "builtin"
            return "()"
        if name == "drain":
            self._check_sequence_range(e, args, name)
            self.require_mut_borrow(recv)
            e.call_kind = "builtin"
            return f"Iter<{elem}>"
        if name == "extend":
            self._arity(1, args, e, "method `extend`")
            other = self._collection_argument(recv, args[0])
            item = self._into_item(other, args[0].span)
            elem = self.resolve_ty(elem)
            if is_ref(item) and not is_ref(elem) and not unknown(elem):
                if is_mut_ref(item) or not self.type_is_copy(elem):
                    raise CompileError(f"expected an iterator over `{elem}`, found `{item}`",
                                       code="E0271", span=args[0].span)
                e.extend_copied = True
                item = base(item)
            if not compat(elem, item):
                if elem == "i32" and self._refine_iterable_int(recv, item):
                    elem = item
                elif item == "i32" and self._refine_iterable_int(args[0], elem):
                    item = elem
                else:
                    raise CompileError(f"the trait bound `{rt}: Extend<{item}>` is not satisfied",
                                       code="E0277", span=e.span)
            self.unify_ty(elem, item)
            self.move_if_needed(args[0])
            self._store_collection_element(recv, args[0], elem)
            e.call_kind = "builtin"
            return "()"
        self.no_method(name, rt, e.span)

    def _key_bounds(self, rt, key, span):
        bounds = ("Ord",) if rt.startswith("BTreeMap<") else ("Eq", "Hash")
        for bound in bounds:
            self.require_bound(key, bound, span)

    def _collection_view_type(self, key):
        """Default an integer-only element once a view exposes its concrete type."""
        key = self.resolve_ty(key)
        if is_infer_var(key) and any(self.resolve_ty(var) == key and is_int(default)
                                     for var, _, default in self.literal_defaults):
            self.unify_ty(key, self.DEFAULT_INT)
        return self.resolve_ty(key)

    def _check_map_key(self, expr, rt, key):
        expected = self.resolve_ty(key)
        actual = self.resolve_ty(self.check_expr(expr, hint="&" + expected))
        self._check_ref_shape("&" + expected, actual, expr)
        if base(expected) == "str" and base(actual) == "String":
            raise CompileError("the trait bound `&str: Borrow<String>` is not satisfied",
                               code="E0277", span=expr.span)
        if not compat(expected, actual):
            self.type_mismatch("&" + expected, actual, expr.span)
        self.unify_ty(expected, base(actual))
        self._key_bounds(rt, self.resolve_ty(expected), expr.span)

    def _check_map_method(self, e, recv, name, args, rt, rargs):
        kt, vt = rargs[0], rargs[1]
        if name in ("len", "is_empty"):
            self._arity(0, args, e, f"method `{name}`")
            e.call_kind = "builtin"
            return "usize" if name == "len" else "bool"
        if name in ("iter", "into_iter"):
            self._arity(0, args, e, f"method `{name}`")
            col_iter = self._check_collection_iter(e, rt)
            if col_iter is not None:
                return col_iter
        if name == "entry":
            self._arity(1, args, e, "method `entry`")
            self.require_mut_borrow(recv)
            at = self.resolve_ty(self.check_expr(args[0], hint=kt))
            rkt = self.resolve_ty(kt)
            if not compat(rkt, at):
                self.type_mismatch(rkt, base(at), args[0].span)
            self.unify_ty(rkt, base(at))
            self._key_bounds(rt, rkt, e.span)
            rkt = self.resolve_ty(rkt)
            rvt = self.resolve_ty(vt)
            self.move_if_needed(args[0])
            e.call_kind = "builtin"
            return f"Entry<{rkt},{rvt}>"
        if name == "insert":
            self._arity(2, args, e, "method `insert`")
            self.require_mut_borrow(recv)
            rkt = self.resolve_ty(kt)
            if is_infer_var(rkt) and self._is_unsuffixed_int_lit(args[0]):
                # A later lookup can constrain the width of an inserted integer.
                ka = args[0].ty = rkt
                self.literal_defaults.append((rkt, args[0], self.DEFAULT_INT))
            else:
                ka = self.resolve_ty(self.check_expr(args[0], hint=kt))
            if not compat(rkt, ka):
                self.type_mismatch(rkt, base(ka), args[0].span)
            self.unify_ty(rkt, base(ka))
            self._key_bounds(rt, rkt, e.span)
            va = self.resolve_ty(self.check_expr(args[1], hint=vt))
            rvt = self.resolve_ty(vt)
            if not compat(rvt, va):
                self.type_mismatch(rvt, base(va), args[1].span)
            self.unify_ty(rvt, base(va))
            rvt = self.resolve_ty(rvt)
            self.move_if_needed(args[0])
            self.move_if_needed(args[1])
            e.call_kind = "builtin"
            return f"Option<{rvt}>"
        if name in ("keys", "values", "values_mut"):
            self._arity(0, args, e, f"method `{name}`")
            if name == "values_mut":
                self.require_mut_borrow(recv)
            elem = self._collection_view_type(kt) if name == "keys" else vt
            ref = "&mut " if name == "values_mut" else "&"
            e.call_kind = "builtin"
            return f"Iter<{ref}{self.resolve_ty(elem)}>"
        if name == "clear":
            self._arity(0, args, e, "method `clear`")
            self.require_mut_borrow(recv)
            e.call_kind = "builtin"
            return "()"
        if name in ("get", "get_mut", "contains_key", "remove"):
            self._arity(1, args, e, f"method `{name}`")
            if name in ("remove", "get_mut"):
                self.require_mut_borrow(recv)
            self._check_map_key(args[0], rt, kt)
            rvt = self.resolve_ty(vt)
            e.call_kind = "builtin"
            if name == "contains_key":
                return "bool"
            prefix = {"get": "&", "get_mut": "&mut ", "remove": ""}[name]
            return f"Option<{prefix}{rvt}>"
        return None

    def _check_entry_method(self, e, name, args, rt, rargs):
        kt = rargs[0] if len(rargs) >= 2 else "?"
        vt = rargs[1] if len(rargs) >= 2 else rargs[0]
        if name == "or_default":
            self._arity(0, args, e, "method `or_default`")
            rvt = self.resolve_ty(vt)
            e.default = default_for(self, rvt, e.span)
            e.call_kind = "builtin"
            return f"&mut {rvt}"
        if name == "or_insert":
            self._arity(1, args, e, "method `or_insert`")
            at = self.resolve_ty(self.check_expr(args[0], hint=vt))
            rvt = self.resolve_ty(vt)
            if not compat(rvt, at):
                self.type_mismatch(rvt, base(at), args[0].span)
            self.unify_ty(rvt, base(at))
            rvt = self.resolve_ty(rvt)
            self.move_if_needed(args[0])
            e.call_kind = "builtin"
            return f"&mut {rvt}"
        if name == "or_insert_with":
            self._arity(1, args, e, "method `or_insert_with`")
            rvt = self.resolve_ty(vt)
            cret = self._value_callback(args[0], [], rvt)
            self.unify_ty(rvt, base(cret))
            rvt = self.resolve_ty(rvt)
            e.call_kind = "builtin"
            return f"&mut {rvt}"
        if name == "and_modify":
            self._arity(1, args, e, "method `and_modify`")
            cl = args[0]
            if not isinstance(cl, A.Closure):
                t = base(self.check_expr(cl))
                raise CompileError(
                    f"the method `and_modify` expects a closure here, found `{t}`",
                    code="E0277", span=cl.span,
                    labels=[Label(cl.span, f"`{t}` is not a closure", True)])
            rvt = self.resolve_ty(vt)
            t = self._check_closure(cl, params=[f"&mut {rvt}"])
            cl.ty = t
            e.call_kind = "builtin"
            return f"Entry<{kt},{rvt}>"
        self.no_method(name, rt, e.span)

    def _check_set_method(self, e, recv, name, args, rt, rargs):
        elem = rargs[0]
        if name in ("iter", "into_iter"):
            self._arity(0, args, e, f"method `{name}`")
            col_iter = self._check_collection_iter(e, rt)
            if col_iter is not None:
                return col_iter
        if name == "insert":
            self._arity(1, args, e, "method `insert`")
            self.require_mut_borrow(recv)
            at = self.resolve_ty(self.check_expr(args[0], hint=elem))
            rel = self.resolve_ty(elem)
            if not compat(rel, at):
                self.type_mismatch(rel, base(at), args[0].span)
            self.unify_ty(rel, base(at))
            self._key_bounds(rt, rel, e.span)
            self.move_if_needed(args[0])
            e.call_kind = "builtin"
            return "bool"
        if name == "clear":
            self._arity(0, args, e, "method `clear`")
            self.require_mut_borrow(recv)
            e.call_kind = "builtin"
            return "()"
        if name in ("contains", "remove"):
            self._arity(1, args, e, f"method `{name}`")
            if name == "remove":
                self.require_mut_borrow(recv)
            at = self.resolve_ty(self.check_expr(args[0], hint=elem))
            self._check_ref_shape("&" + elem, at, args[0])
            at = base(at)
            rel = self.resolve_ty(elem)
            if not compat(rel, at):
                self.type_mismatch(rel, at, args[0].span)
            self._key_bounds(rt, rel, e.span)
            e.call_kind = "builtin"
            return "bool"
        if name == "len":
            self._arity(0, args, e, "method `len`")
            e.call_kind = "builtin"
            return "usize"
        if name == "is_empty":
            self._arity(0, args, e, "method `is_empty`")
            e.call_kind = "builtin"
            return "bool"
        self.no_method(name, rt, e.span)
