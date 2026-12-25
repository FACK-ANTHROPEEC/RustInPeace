"""Statement / block / control-flow checking (fns, lets, loops, blocks)."""
from . import ast_nodes as A
from . import types as _ir
from .diagnostics import CompileError, Label
from .checker_types import (
    Borrow, InferCtx, Var, _format_compact, array_parts, base, compat, is_infer_var, is_int,
    is_tuple, norm_unknown, slice_elem, subst_type, tuple_elems, type_head, unknown,
)


class StmtMixin:
    def check_fn(self, fn):
        self.fn_info = fn
        self.cur_module = getattr(fn, "module", ()) or ()
        self.scopes = [{}]
        self.borrows = []
        self.unsafe_depth = 0
        self.loop_second_pass = False
        self.borrow_target = None
        self.closure_outer = []
        self.cur_tbounds = {tp.name: list(tp.bounds) for tp in (fn.tparams or [])}
        td = getattr(fn, "trait_default_of", None)
        if td:
            sup = list(getattr(self, "trait_supertraits", {}).get(td, []))
            self.cur_tbounds["Self"] = [td] + sup
        self.fn_vars = {}
        self.int_lit_vars = {}
        self.infer = InferCtx()
        self.cur_allows = self.expand_allows(getattr(fn, "allows", None) or [])
        self_type = getattr(fn, "self_type", None)
        if fn.self_kind is not None:
            self.scopes[0]["self"] = Var(
                self_type or fn.target, mutable=fn.self_kind in ("mut", "value"))
        selfmap = {"Self": self_type} if self_type else {}
        for p in fn.params:
            self._validate_dyn_in_type(p.ty, p.span)
            self.scopes[0][p.name] = self.bind_var(
                p.name, subst_type(p.ty, selfmap), p.mutable, p.span)
        self._validate_dyn_in_type(fn.ret, getattr(fn, "span", None))
        ret_ty = subst_type(fn.ret, selfmap)
        self.cur_ret = ret_ty
        err_before = len(self.errors)
        try:
            tail_t = self.check_block(fn.body, tail_hint=ret_ty)
            if fn.body.tail is not None:
                if isinstance(fn.body.tail, A.Ident) and is_int(ret_ty):
                    if self.refine_int_lit_var(fn.body.tail.name, ret_ty):
                        tail_t = ret_ty
                    else:
                        v = self.lookup(fn.body.tail.name)
                        if v is not None:
                            tail_t = self.resolve_ty(v.type)
                if not compat(ret_ty, tail_t):
                    self.type_mismatch(ret_ty, base(tail_t), fn.body.tail.span)
            elif ret_ty == "()":
                pass
            elif tail_t == "!" or self.block_diverges(fn.body):
                pass
            elif len(self.errors) > err_before:
                pass        # an error inside the body already explains the missing tail
            else:
                raise CompileError(
                    "mismatched types", code="E0308", span=fn.body.span,
                    labels=[Label(fn.body.span, f"expected `{ret_ty}`, found `()`", True)],
                    note="function has no tail expression and not all control paths return a value")
        finally:
            try:
                self.emit_fn_warnings(fn)
            finally:
                self.cur_tbounds = {}
                self.cur_ret = None
                self.fn_vars = {}
                self.int_lit_vars = {}
                self.cur_allows = set()

    def block_diverges(self, block):
        if block.tail is not None:
            return self.expr_diverges(block.tail)
        if not block.stmts:
            return False
        return self.stmt_diverges(block.stmts[-1])

    def expr_diverges(self, e):
        if isinstance(e, (A.Return, A.Break, A.Continue)):
            return True
        if isinstance(e, (A.IfExpr, A.IfLetExpr)):
            return (e.els is not None and self.block_diverges(e.then)
                    and self.block_diverges(e.els))
        if isinstance(e, A.MatchExpr):
            return bool(e.arms) and all(self.block_diverges(a.body) for a in e.arms)
        if isinstance(e, A.BlockExpr):
            return self.block_diverges(e.block)
        if isinstance(e, A.Macro) and e.name in ("panic", "unreachable"):
            return True
        if isinstance(e, A.Call):
            if getattr(e, "call_kind", None) == "process_exit":
                return True
            if isinstance(e.callee, A.Path):
                parts = e.callee.parts
                full = tuple(parts)
                if parts and parts[0] in self.uses:
                    full = tuple(self.uses[parts[0]]) + tuple(parts[1:])
                if full == ("std", "process", "exit"):
                    return True
        return False

    def stmt_diverges(self, s):
        if isinstance(s, A.Return):
            return True
        if isinstance(s, A.Break):
            return True
        if isinstance(s, A.ExprStmt):
            return self.expr_diverges(s.expr)
        if isinstance(s, A.Loop):
            return not self.has_break(s.body)
        if isinstance(s, A.UnsafeStmt):
            return self.block_diverges(s.body)
        return False

    def has_break(self, block):
        for s in block.stmts:
            if isinstance(s, A.Break):
                return True
            if isinstance(s, (A.While, A.Loop, A.For)):
                continue        # breaks inside an inner loop belong to that loop
            if isinstance(s, A.UnsafeStmt) and self.has_break(s.body):
                return True
            if isinstance(s, A.Let) and self._expr_has_break(s.value):
                return True
            if isinstance(s, A.ExprStmt) and self._expr_has_break(s.expr):
                return True
        return block.tail is not None and self._expr_has_break(block.tail)

    def _expr_has_break(self, e):
        """Does this expression contain a `break`/`continue` for the enclosing loop?"""
        if isinstance(e, (A.Break, A.Continue)):
            return True
        if isinstance(e, (A.While, A.Loop, A.For)):
            return False        # targets the inner loop
        if isinstance(e, A.Block):
            return self.has_break(e)
        if isinstance(e, A.BlockExpr):
            return self.has_break(e.block)
        if isinstance(e, (A.IfExpr, A.IfLetExpr)):
            return self._expr_has_break(e.then) or (e.els is not None and self._expr_has_break(e.els))
        if isinstance(e, A.MatchExpr):
            return any(self._expr_has_break(a.body) for a in e.arms)
        if isinstance(e, A.Let):
            return self._expr_has_break(e.value)
        for attr in ("expr", "left", "right", "value", "cond", "iter", "scrut"):
            child = getattr(e, attr, None)
            if child is not None and not isinstance(child, (int, float, str, bool)) \
                    and self._expr_has_break(child):
                return True
        return False

    def _borrow_of_local(self, node, locals_):
        import dataclasses as _dc
        if isinstance(node, A.Unary) and node.op in ("&", "&mut") and isinstance(node.expr, A.Ident):
            if node.expr.name in locals_:
                return node.expr.name
        if isinstance(node, A.Unary) and node.op in ("&", "&mut"):
            return None
        if isinstance(node, A.Ident) and node.name in locals_:
            return None
        if isinstance(node, (list, tuple)):
            for x in node:
                hit = self._borrow_of_local(x, locals_)
                if hit is not None:
                    return hit
            return None
        if isinstance(node, dict):
            for x in node.values():
                hit = self._borrow_of_local(x, locals_)
                if hit is not None:
                    return hit
            return None
        if _dc.is_dataclass(node) and not isinstance(node, type):
            for f in _dc.fields(node):
                if f.name in ("span", "ty"):
                    continue
                v = getattr(node, f.name, None)
                if isinstance(v, (list, tuple, dict)) or _dc.is_dataclass(v):
                    hit = self._borrow_of_local(v, locals_)
                    if hit is not None:
                        return hit
        return None

    def check_block(self, block, tail_hint=None, as_expr=False):
        self.scopes.append({})
        depth = len(self.scopes)
        uses = self._block_uses(block)
        try:
            diverged = False
            warned = False
            for i, s in enumerate(block.stmts):
                if diverged and not warned:
                    warned = True
                    self.warn("unreachable_code", "unreachable statement",
                              getattr(s, "span", block.span),
                              label="any code following this expression is unreachable")
                try:
                    self.check_stmt(s)
                except CompileError as err:
                    self.errors.append(err)
                self._expire_borrows(uses, i)
                if self.stmt_diverges(s):
                    diverged = True
            if block.tail is not None:
                if diverged:
                    self.warn("unreachable_code", "unreachable expression",
                              block.tail.span,
                              label="any code following this expression is unreachable")
                try:
                    tail_t = self.check_expr(block.tail, hint=tail_hint)
                    if as_expr and _ir.is_ref(tail_t):
                        hit = self._borrow_of_local(block.tail, set(self.scopes[-1].keys()))
                        if hit is not None:
                            raise CompileError(
                                f"`{hit}` does not live long enough",
                                code="E0597", span=block.tail.span,
                                labels=[Label(block.tail.span, "borrowed value does not live long enough", True)],
                                note=f"`{hit}` is dropped at the end of this block")
                    return tail_t
                except CompileError as err:
                    if as_expr and getattr(err, "code", None) == "E0597":
                        raise
                    self.errors.append(err)
                    return "?"
            if block.stmts and self.stmt_diverges(block.stmts[-1]):
                return "!"
            for vname, v in self.scopes[-1].items():
                resolved = self.resolve_ty(v.type)
                v.type = resolved
                if unknown(resolved):
                    raise CompileError(
                        "type annotations needed", code="E0282", span=v.span,
                        labels=[Label(v.span, "cannot infer type", True)],
                        help=f"add a type annotation: `let {vname}: Vec<i64> = ...`")
            return "()"
        finally:
            self.borrows = [b for b in self.borrows if b.depth < depth]
            self.scopes.pop()

    def check_stmt(self, s):
        if isinstance(s, A.Let):
            self.check_let(s)
        elif isinstance(s, A.ExprStmt):
            self.check_expr(s.expr)
        elif isinstance(s, A.WriteMacro):
            self.check_expr(s)
        elif isinstance(s, A.Return):
            self.check_return(s)
        elif isinstance(s, A.While):
            self.check_while(s)
        elif isinstance(s, A.WhileLet):
            self.check_while_let(s)
        elif isinstance(s, A.Loop):
            self.check_loop(s)
        elif isinstance(s, A.For):
            self.check_for(s)
        elif isinstance(s, (A.Break, A.Continue)):
            pass
        elif isinstance(s, A.UnsafeStmt):
            self.unsafe_depth += 1
            try:
                self.check_block(s.body)
            finally:
                self.unsafe_depth -= 1
        else:
            raise CompileError(f"unsupported statement: {type(s).__name__}", span=getattr(s, "span", None))

    def _replace_wildcards(self, t):
        """Replace every `_` wildcard in a type annotation with a fresh infer var."""
        if "_" not in t:
            return t
        try:
            parsed = _ir.parse_type(t)
        except ValueError:
            return t

        def _walk(node):
            if isinstance(node, _ir.WildcardType):
                return _ir.InferVar(int(self.fresh_infer()[1:]))
            if isinstance(node, _ir.RefType):
                ni = _walk(node.inner)
                return node if ni is node.inner else _ir.RefType(ni, mut=node.mut)
            if isinstance(node, _ir.TupleType):
                ne = tuple(_walk(x) for x in node.elems)
                return node if ne == node.elems else _ir.TupleType(ne)
            if isinstance(node, _ir.ArrayType):
                ne = _walk(node.elem)
                return node if ne is node.elem else _ir.ArrayType(ne, node.length)
            if isinstance(node, _ir.SliceType):
                ne = _walk(node.elem)
                return node if ne is node.elem else _ir.SliceType(ne)
            if isinstance(node, _ir.NamedType):
                if not node.args:
                    return node
                na = tuple(_walk(a) for a in node.args)
                return node if na == node.args else _ir.NamedType(node.name, na)
            if isinstance(node, _ir.AssocType):
                nb = _walk(node.base)
                return node if nb is node.base else _ir.AssocType(nb, node.name, node.trait)
            if isinstance(node, _ir.FnType):
                np = tuple(_walk(p) for p in node.params)
                nr = _walk(node.ret)
                return node if (np == node.params and nr is node.ret) else _ir.FnType(np, nr)
            return node

        res = _walk(parsed)
        return t if res is parsed else _format_compact(res)

    def refine_int_lit_var(self, name, new_ty):
        """Refine a local variable initialized from an unsuffixed int literal."""
        iv = getattr(self, "int_lit_vars", None)
        if not iv:
            return False
        var = iv.get(name)
        if var is None or not is_int(new_ty):
            return False
        var.type = new_ty
        iv.pop(name, None)
        return True

    def _is_unsuffixed_int_lit(self, node):
        return isinstance(node, A.IntLit) or (
            isinstance(node, A.Unary) and node.op == "-" and isinstance(node.expr, A.IntLit)
        )

    def check_let(self, s):
        if s.ty:
            self._validate_dyn_in_type(s.ty, s.span)
        hint = self._replace_wildcards(self.norm_type(s.ty)) if s.ty else None
        prev_target = self.borrow_target
        self.borrow_target = s.name if (s.pat is None and s.name and s.name != "_") else None
        try:
            t = self.check_expr(s.value, hint=hint)
        finally:
            self.borrow_target = prev_target
        hint_se = slice_elem(base(hint)) if hint is not None else None
        if hint_se is not None and (hint_se == "_" or is_infer_var(hint_se)):
            a = base(t)
            ap = array_parts(a)
            elem_src = None
            if ap is not None:
                elem_src = ap[0]
            elif slice_elem(a) is not None:
                elem_src = slice_elem(a)
            elif _ir.unwrap_generic(a, "Vec") is not None:
                elem_src = _ir.unwrap_generic(a, "Vec")
            if elem_src is not None:
                if is_infer_var(hint_se):
                    self.unify_ty(hint_se, elem_src)
                    hint = self.resolve_ty(hint)
                else:
                    hint = hint.replace("[_]", f"[{elem_src}]")
        if hint is not None:
            if not compat(hint, t):
                if self._dyn_coerce(hint, t, s.value.span):
                    t = hint
                else:
                    self.type_mismatch(hint, base(t), s.value.span)
            self.unify_ty(hint, t)
            t = self.resolve_ty(hint)
        else:
            t = self.resolve_ty(norm_unknown(t, hint))
            thead, targs = type_head(t)
            defer_infer = targs is not None and thead in ("Vec", "HashMap", "BTreeMap", "HashSet", "Iter", "Once", "Box")
            if unknown(t) and not defer_infer:
                shown = s.name if s.pat is None else "(..)"
                raise CompileError(
                    "type annotations needed", code="E0282", span=s.span,
                    labels=[Label(s.span, "cannot infer type", True)],
                    help=f"add a type annotation: `let {shown}: i64 = ...`")
        if s.pat is not None:
            self.move_if_needed(s.value)
            self._bind_let_pat(s.pat, base(t))
            return
        if s.name == "_":
            self.move_if_needed(s.value)
            return
        if isinstance(s.value, A.Ident):
            # `let s = r;` copies a reference: the new binding carries the same
            # borrows as the old one (so the borrow outlives `r`'s last use)
            for b in list(self.borrows):
                if b.holder == s.value.name:
                    self.borrows.append(
                        Borrow(b.name, b.kind, len(self.scopes), b.span, holder=s.name))
        self.move_if_needed(s.value)
        var = self.bind_var(s.name, t, s.mutable, s.span)
        # Untyped collection literals / `.collect()` chains whose element type
        # fell back to the default `i32` stay flexible until a later use pins
        # the concrete integer type (Rust's integer inference).
        if "i32" in t:
            hv = s.value
            is_vec_lit = isinstance(hv, A.Macro) and getattr(hv, "name", "") == "vec" and all(
                isinstance(a, A.IntLit) and not getattr(a, "suffix", "") for a in hv.args
            ) and not getattr(hv, "repeat", False)
            is_chain = isinstance(hv, A.MethodCall) and hv.name in ("collect", "into_iter", "iter")
            if (is_vec_lit or is_chain) and (hint is None or "_" in (s.ty or "")):
                var.flex_default_int = True
        ckind = getattr(s.value, "closure_kind", None)
        if ckind is not None:
            var.closure_kind = ckind
        self.scopes[-1][s.name] = var
        iv = getattr(self, "int_lit_vars", None)
        if iv is not None:
            if hint is None and self._is_unsuffixed_int_lit(s.value):
                iv[s.name] = var
            else:
                iv.pop(s.name, None)

    def _bind_let_pat(self, pat, t):
        if pat.items is None:
            if pat.name == "_":
                return
            self.scopes[-1][pat.name] = self.bind_var(pat.name, t, pat.mutable, pat.span)
            return
        elems = tuple_elems(t)
        if not is_tuple(t) and t != "()":
            self.type_mismatch("(..)", t, pat.span)
        if len(elems) != len(pat.items):
            raise CompileError(
                f"this pattern has {len(pat.items)} field{'s' if len(pat.items) != 1 else ''}, "
                f"but the value has {len(elems)}",
                code="E0023", span=pat.span)
        for item, et in zip(pat.items, elems):
            if item.items is not None:
                raise CompileError(
                    "nested tuple patterns in `let` are not supported in this compiler",
                    span=item.span)
            if item.name == "_":
                continue
            self.scopes[-1][item.name] = self.bind_var(item.name, et, item.mutable, item.span)

    def check_return(self, s):
        ret = getattr(self, "cur_ret", None) or self.fn_info.ret
        if s.expr is None:
            if ret != "()":
                self.type_mismatch(ret, "()", s.span)
            return
        t = self.check_expr(s.expr, hint=ret)
        if isinstance(s.expr, A.Ident) and is_int(ret):
            if self.refine_int_lit_var(s.expr.name, ret):
                t = ret
        if not compat(ret, t):
            if self._dyn_coerce(ret, t, s.expr.span):
                t = ret
            else:
                self.type_mismatch(ret, base(t), s.expr.span)
        self.move_if_needed(s.expr)

    def check_while(self, s):
        def one_pass():
            marker = len(self.borrows)
            try:
                t = self.check_expr(s.cond)
                if base(t) != "bool":
                    self.type_mismatch("bool", base(t), s.cond.span)
                self.check_block(s.body)
            finally:
                del self.borrows[marker:]
        entry, after = self._loop_two_passes(one_pass)
        self.restore_moved(self._merge_snap(entry, after))

    def check_loop(self, s):
        def one_pass():
            marker = len(self.borrows)
            try:
                self.check_block(s.body)
            finally:
                del self.borrows[marker:]
        entry, after = self._loop_two_passes(one_pass)
        self.restore_moved(self._merge_snap(entry, after))

    def check_while_let(self, s):
        self.scopes.append({})
        try:
            def one_pass():
                marker = len(self.borrows)
                try:
                    t = base(self.check_expr(s.value))
                    self._check_pattern(s.pattern, t)
                    if self._pat_moves(s.pattern):
                        self.move_if_needed(s.value)
                    self.check_block(s.body)
                finally:
                    del self.borrows[marker:]
            entry, after = self._loop_two_passes(one_pass)
        finally:
            self.scopes.pop()
        self.restore_moved(self._merge_snap(entry, after))

    def check_for(self, s):
        it = s.iter
        elem = None
        marker = len(self.borrows)
        if isinstance(it, A.Range):
            if it.start is None or it.end is None:
                raise CompileError(
                    "open-ended ranges are not supported in `for` loops",
                    code="E0277", span=it.span,
                    labels=[Label(it.span, "write both ends, e.g. `0..n`", True)],
                    note="this compiler's `for` loop lowers ranges to bounded `range(start, end)`")
            def _is_int_lit(node):
                return isinstance(node, A.IntLit) or (
                    isinstance(node, A.Unary) and node.op == "-" and isinstance(node.expr, A.IntLit)
                )

            a_is_lit = _is_int_lit(it.start)
            b_is_lit = _is_int_lit(it.end)
            a = base(self.resolve_ty(self.check_expr(it.start)))
            b = base(self.resolve_ty(self.check_expr(it.end)))
            if not is_int(a):
                self.type_mismatch("i64", a, it.start.span)
            if not is_int(b):
                self.type_mismatch("i64", b, it.end.span)
            if a_is_lit and not b_is_lit:
                elem = b
                it.start.ty = b
            elif b_is_lit and not a_is_lit:
                elem = a
                it.end.ty = a
            elif a != b:
                self.type_mismatch(a, b, it.end.span)
            else:
                elem = a
        elif isinstance(it, A.Unary) and it.op in ("&", "&mut"):
            inner = it.expr
            if isinstance(inner, A.Ident):
                if it.op == "&":
                    self.borrow_shared(inner.name, it.span)
                else:
                    self.borrow_mut(inner.name, it.span)
            resolved = self.resolve_ty(self.check_expr(inner))
            inner.ty = resolved
            it.ty = it.op + resolved
            bt = base(resolved)
            elem = self._iter_elem(bt, it.span)
            if it.op == "&":
                elem = "&" + elem
            elif it.op == "&mut":
                elem = "&mut " + elem
        else:
            t = self.resolve_ty(self.check_expr(it))
            it.ty = t
            bt = base(t)
            elem = self._iter_elem(bt, it.span)
            if isinstance(it, A.Ident):
                self.move_if_needed(it)
        s.elem_ty = elem
        entry = self.snapshot_moved()
        self.scopes.append({})
        try:
            if s.pat is not None:
                self._check_pattern(s.pat, elem)
            else:
                self.scopes[-1][s.var] = self.bind_var(s.var, elem, False, s.span)
            entry, after = self._loop_two_passes(
                lambda: self.check_block(s.body), entry=entry)
        finally:
            self.scopes.pop()
            del self.borrows[marker:]
        self.restore_moved(self._merge_snap(entry, after))

    def _iter_elem(self, bt, span):
        vec_elem = _ir.unwrap_generic(bt, "Vec")
        if vec_elem is not None:
            return vec_elem
        if bt in ("str", "String"):
            return "str"
        iter_elem = _ir.unwrap_generic(bt, "Iter")
        if iter_elem is not None:
            return iter_elem
        if bt == "Chars":
            return "char"
        ap = array_parts(bt)
        if ap is not None:
            return ap[0]
        sl = slice_elem(bt)
        if sl is not None:
            return sl
        head, args = type_head(bt)
        if head in ("HashMap", "BTreeMap") and args and len(args) == 2:
            return f"({args[0]},{args[1]})"
        if head == "HashSet" and args and len(args) == 1:
            return args[0]
        if head in getattr(self, "iter_items", {}):
            return self.iter_items[head]
        raise CompileError(
            f"`{bt}` is not an iterator", code="E0277", span=span,
            note="this compiler iterates over ranges, Vec<T>, HashMap<K,V>, BTreeMap<K,V>, HashSet<T>, "
                 "arrays, strings, &v, v.iter(), v.chars(), iterator adapters and types implementing `Iterator`")
