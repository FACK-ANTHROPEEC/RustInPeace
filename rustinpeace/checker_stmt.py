"""Statement / block / control-flow checking (fns, lets, loops, blocks)."""

from . import ast_nodes as A
from .numeric import integer_choices, numeric_bindings
from .places import JumpTargets, block_liveness, condition_successors, loop_targets
from . import types as _ir
from .diagnostics import CompileError, Label
from .checker_types import (
    InferCtx, Var, _format_compact, array_parts, base, compat, infer_slots, is_infer_var, is_int,
    is_tuple, norm_unknown, slice_elem, subst_assoc, subst_type, tuple_elems, type_head, unknown,
)


class StmtMixin:
    def check_fn(self, fn):
        self.fn_info = fn
        self._check_lifetime_signature(fn)
        self.cur_module = getattr(fn, "module", ()) or ()
        self.scopes = [{}]
        self.borrows = []
        self.unsafe_depth = 0
        self.loop_second_pass = False
        self.loop_stack = []
        self.flow_reachable = True
        self.borrow_target = None
        self.borrow_target_depth = None
        self.live_after = set()
        self.closure_outer = []
        self.cur_tbounds = {tp.name: list(self._expanded_bounds(tp.bounds, tp.name))
                            for tp in (fn.tparams or [])}
        self.cur_equalities = {(tp.name, trait, key): rhs for tp in fn.tparams or ()
                               for trait, key, rhs in tp.equalities}
        projections = {}
        for tp in fn.tparams or ():
            for bound in tp.bounds:
                name, args = type_head(bound)
                if name in ("Iterator", "IntoIterator") and args:
                    self.cur_equalities[tp.name, name, "Item"] = args[0]
        for (owner, trait, key), rhs in self.cur_equalities.items():
            projections[f"{owner}::{key}"] = rhs
            projections[f"<{owner} as {trait}>::{key}"] = rhs
        for tp in fn.tparams or ():
            for subject, bounds in tp.predicates.items():
                key = subst_assoc(subject, projections)
                self.cur_tbounds.setdefault(key, []).extend(bounds)
        td = getattr(fn, "trait_default_of", None)
        if td:
            params = self.trait_params.get(td, ())
            bound = td + ("<" + ",".join(tp.name for tp in params) + ">" if params else "")
            self.cur_tbounds["Self"] = list(self._expanded_bounds([bound], "Self"))
        self.fn_vars = {}
        self.int_lit_vars = {}
        self.infer = InferCtx()
        self.closure_params = set()
        self.literal_defaults = []
        self.closure_ops = []
        self.pending_ref_patterns = []
        self.cur_allows = self.expand_allows(getattr(fn, "allows", None) or [])
        self_type = getattr(fn, "self_type", None)
        if fn.self_kind is not None:
            # Keep the receiver's reference shape, including through aliases,
            # match ergonomics and reborrows. Only the referent is mutable
            # for `&mut self`, not the binding that points to it.
            prefix = {"ref": "&", "mut": "&mut ", "value": ""}[fn.self_kind]
            self.scopes[0]["self"] = Var(prefix + (self_type or fn.target),
                                         mutable=fn.self_kind == "value")
        selfmap = {"Self": self_type} if self_type else {}
        fn.body.self_type = self_type
        for p in fn.params:
            self._validate_dyn_in_type(p.ty, p.span)
            self.scopes[0][p.name] = self.bind_var(
                p.name, subst_type(subst_assoc(p.ty, projections), selfmap), p.mutable, p.span)
            self.scopes[0][p.name].declaration = p
        self._validate_dyn_in_type(fn.ret, getattr(fn, "span", None))
        ret_ty = subst_type(subst_assoc(fn.ret, projections), selfmap)
        self.cur_ret = ret_ty
        err_before = len(self.errors)
        try:
            tail_t = self.check_block(fn.body, tail_hint=ret_ty, function_body=True)
            if fn.body.tail is not None:
                if isinstance(fn.body.tail, A.Ident) and is_int(ret_ty):
                    if self.refine_int_lit_var(fn.body.tail.name, ret_ty):
                        tail_t = ret_ty
                    else:
                        v = self.lookup(fn.body.tail.name)
                        if v is not None:
                            tail_t = self.resolve_ty(v.type)
                if not self._compatible_return(ret_ty, tail_t):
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
            if len(self.errors) == err_before:
                self._finish_inference(fn)
                for pat in self.pending_ref_patterns:
                    self._check_borrowed_pattern(pat)
                for _, var, span in self.fn_vars.values():
                    self.drop_check.needs_drop(self.resolve_ty(var.type), span)
        finally:
            try:
                self.emit_fn_warnings(fn)
            finally:
                self.cur_tbounds = {}
                self.cur_equalities = {}
                self.cur_ret = None
                self.fn_vars = {}
                self.int_lit_vars = {}
                self.cur_allows = {}

    def block_diverges(self, block):
        if hasattr(block, "diverges"):
            return block.diverges
        if block.tail is not None:
            return self.expr_diverges(block.tail)
        if not block.stmts:
            return False
        return self.stmt_diverges(block.stmts[-1])

    def expr_diverges(self, e):
        if getattr(e, "ty", None) == "!":
            return True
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
        if isinstance(s, (A.Break, A.Continue)):
            return True
        if isinstance(s, A.Let):
            return self.expr_diverges(s.value)
        if isinstance(s, A.ExprStmt):
            return self.expr_diverges(s.expr)
        if isinstance(s, A.Loop):
            return getattr(s, "ty", None) == "!"
        if isinstance(s, A.UnsafeStmt):
            return self.block_diverges(s.body)
        return False

    def check_block(self, block, tail_hint=None, as_expr=False, function_body=False, *,
                    reborrow_tail=True, pattern_scope=False):
        self.scopes.append({})
        # Loop and arm bindings occupy the scope immediately outside
        # their body, but their storage ends on the same outgoing edge.
        depth = len(self.scopes) - int(pattern_scope)
        continuation = self.live_after
        before, after, tail_live = block_liveness(
            block, continuation, self.lookup, jumps=self._jump_targets())
        hints = numeric_bindings(block, tail_hint, constants=self.consts)
        self._retain_live(before)
        outer_temporaries = {id(b) for b in self.borrows if b.holder is None}
        reachable = self.flow_reachable
        block.diverges = False
        parent_imports = self.block_imports
        self.block_imports = getattr(block, "import_scopes", ())
        try:
            diverged = False
            warned = False
            for i, s in enumerate(block.stmts):
                if diverged and not warned:
                    warned = True
                    self.warn("unreachable_code", "unreachable statement",
                              getattr(s, "span", block.span),
                              label="any code following this expression is unreachable")
                self.flow_reachable = reachable and not diverged
                self.live_after = after[i]
                try:
                    if isinstance(s, A.Let):
                        s.numeric_hint = hints.get(id(s))
                    self.check_stmt(s)
                except CompileError as err:
                    # The rest of a lowered assignment only consumes these
                    # temporaries. Do not diagnose unbound synthetic names
                    # after their defining pattern has already failed.
                    if hasattr(s, "destinations"):
                        raise
                    self.errors.append(err)
                self.borrows = [b for b in self.borrows if b.holder or id(b) in outer_temporaries]
                self._retain_live(after[i])
                if self.stmt_diverges(s):
                    diverged = True
            self.flow_reachable = reachable and not diverged
            self.live_after = tail_live
            block.diverges = diverged
            if block.tail is not None:
                if diverged:
                    self.warn("unreachable_code", "unreachable expression",
                              block.tail.span,
                              label="any code following this expression is unreachable")
                try:
                    tail_t = self.check_expr(block.tail, hint=tail_hint)
                    if function_body:
                        self._check_pointer_target(tail_hint, block.tail)
                    # A known reference target gives block/arm tails a coercion
                    # site, just as an explicitly typed let binding would.
                    borrowed = (reborrow_tail and tail_hint and not function_body
                                and self._reborrow_argument(block.tail, tail_hint))
                    if function_body:
                        self.check_return_borrow(block.tail)
                    else:
                        self._check_block_escape(block, depth, continuation)
                    if not borrowed:
                        self.move_if_needed(block.tail)
                    block.diverges = diverged or tail_t == "!"
                    return "!" if diverged else tail_t
                except CompileError as err:
                    if as_expr and getattr(err, "code", None) == "E0597":
                        raise
                    self.errors.append(err)
                    return "?"
            if diverged:
                return "!"
            self._check_block_escape(block, depth, continuation)
            return "()"
        finally:
            self.block_imports = parent_imports
            self.flow_reachable = reachable
            self.live_after = continuation
            self.borrows = [b for b in self.borrows if b.depth < depth]
            self.scopes.pop()

    def check_stmt(self, s):
        if isinstance(s, A.Let):
            self.check_let(s)
        elif isinstance(s, A.ExprStmt):
            ty = self.check_expr(s.expr)
            if unknown(ty) and (getattr(s.expr, "temporary_value", False)
                                or (getattr(s.expr, "temporary_slot", False)
                                    and getattr(s.expr, "name", "") == "take")):
                raise CompileError("type annotations needed", code="E0282", span=s.expr.span)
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
            self.check_loop_jump(s)
        elif isinstance(s, A.UnsafeStmt):
            if self._lint_level("unsafe_code", default="allow") != "allow":
                self.warn("unsafe_code", "usage of an unsafe block", s.span)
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
            return _ir.map_children(node, _walk)

        res = _walk(parsed)
        return t if res is parsed else _format_compact(res)

    def refine_int_lit_var(self, name, new_ty):
        """Refine a local variable initialized from an unsuffixed int literal."""
        iv = getattr(self, "int_lit_vars", None)
        if not iv:
            return False
        var = iv.get(name)
        if var is None or self.lookup(name) is not var or not is_int(new_ty):
            return False
        # An unannotated let can carry a width constraint back to its
        # source, including a loop variable from an unsuffixed range.
        source = var
        while hasattr(source, "numeric_origin"):
            source = source.numeric_origin
            if source.type != "i32" and source.type != new_ty:
                return False
        value = getattr(getattr(source, "declaration", None), "value", None)
        for result in integer_choices(value):
            if self._is_unsuffixed_int_lit(result):
                n = result.value if isinstance(result, A.IntLit) else -result.expr.value
                self._check_int_range(n, new_ty, result.span)
                if isinstance(result, A.Unary):
                    result.expr.ty = new_ty
            result.ty = new_ty
        source = var
        while source is not None:
            source.type = new_ty
            declaration = getattr(source, "declaration", None)
            if isinstance(declaration, A.Let):
                declaration.inferred_ty = declaration.value.ty = new_ty
            source = getattr(source, "numeric_origin", None)
        iv.pop(name, None)
        return True

    def _is_unsuffixed_int_lit(self, node):
        if isinstance(node, A.Unary) and node.op == "-":
            node = node.expr
        return isinstance(node, A.IntLit) and not node.suffix

    def _wildcard_place(self, expr):
        """Resolve a pure local projection without reading its stored value.

        In `let _ = x.field` the type and visibility still matter. There is
        no access to the value, even when x was moved or left uninitialized.
        An index, dereference or call still needs ordinary evaluation.
        """
        if isinstance(expr, A.Ident) and not expr.turbofish and not expr.resolved_item:
            var = self.lookup(expr.name)
            if var is not None:
                expr.ty = self.resolve_ty(var.type)
                return expr.ty
        if isinstance(expr, A.Field):
            receiver = self._wildcard_place(expr.recv)
            if receiver and not _ir.is_ref(receiver):
                expr.ty = self.resolve_ty(self._check_field(expr, receiver))
                return expr.ty

    def check_let(self, s):
        if s.ty:
            self._validate_dyn_in_type(s.ty, s.span)
        # Numeric use sites guide literal inference, but never act as a
        # declaration. An explicit suffix or a concrete producer wins.
        hint = self._replace_wildcards(self.norm_type(s.ty)) if s.ty else None
        if s.ty:
            self.declarations.validate(self.norm_type(s.ty), s.span, set(self.cur_tbounds) | {"Self"})
        if s.value is None:
            if s.name == "_":
                if hint is None:
                    raise CompileError("type annotations needed", code="E0282", span=s.span)
                return
            var = self.bind_var(s.name, hint or getattr(s, "numeric_hint", None) or self.fresh_infer(), s.mutable, s.span)
            var.assigned = var.initialized = False
            var.declaration = s
            self._bind_local(s.name, var)
            self.int_lit_vars.pop(s.name, None)
            return
        prev_target, prev_depth = self.borrow_target, self.borrow_target_depth
        self.borrow_target = s.name if (s.pat is None and s.name and s.name != "_") else None
        self.borrow_target_depth = len(self.scopes)
        try:
            t = self._wildcard_place(s.value) if s.name == "_" and not s.pat else None
            s.place_only = t is not None
            if not s.place_only:
                if s.else_block:
                    with self._used_later(s.else_block):
                        t = self.check_expr(s.value, hint=hint or getattr(s, "numeric_hint", None))
                else:
                    expected = (self._assignment_hint(s.pat, s.destinations)
                                if hasattr(s, "destinations") else hint or getattr(s, "numeric_hint", None))
                    t = self.check_expr(s.value, hint=expected)
        finally:
            self.borrow_target, self.borrow_target_depth = prev_target, prev_depth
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
            self._check_ref_shape(hint, t, s.value)
            if not compat(hint, t):
                if self._dyn_coerce(hint, t, s.value.span):
                    t = hint
                else:
                    self.type_mismatch(hint, base(t), s.value.span)
            self.unify_ty(hint, t)
            t = self.resolve_ty(hint)
        else:
            t = self.resolve_ty(norm_unknown(t, hint))
            # Any structured type with named slots can be constrained by a
            # later use. Anonymous holes cannot be solved this way.
            if unknown(t) and not infer_slots(t):
                shown = s.name if s.pat is None else "(..)"
                raise CompileError(
                    "type annotations needed", code="E0282", span=s.span,
                    labels=[Label(s.span, "cannot infer type", True)],
                    help=f"add a type annotation: `let {shown}: i64 = ...`")
        if s.else_block is not None:
            # The failure path sees the old bindings and must leave this scope.
            success = self.snapshot_moved()
            try:
                else_ty = self.check_block(s.else_block)
                if else_ty != "!":
                    raise CompileError(
                        "`else` clause of `let...else` does not diverge",
                        code="E0308", span=s.else_block.span,
                        help="use a diverging expression such as `return` or `panic!(..)`")
            finally:
                self.restore_moved(success)
        if s.pat is not None:
            refutable, bindings = self._pattern_bindings(s.pat, t)
            if refutable and s.else_block is None:
                raise CompileError("refutable pattern in local binding", code="E0005",
                                   span=s.pat.span, help="handle the failure case with `let...else` or `if let`")
            self._move_pattern(s.pat, s.value, t)
            for name, var in bindings.items():
                self._bind_local(name, var)
            self._store_pattern_loans(bindings, s.value)
            return
        if s.name == "_":
            # A wildcard does not bind or move an existing place.
            return
        if not (hint and self._reborrow_argument(s.value, hint)):
            self.move_if_needed(s.value)
        var = self.bind_var(s.name, t, s.mutable, s.span)
        var.declaration = s
        self._store_loans(s.name, var, s.value)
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
        if isinstance(s.value, A.Ident):
            ckind = getattr(self.lookup(s.value.name), "closure_kind", ckind)
        if ckind is not None:
            var.closure_kind = ckind
            var.has_captures = getattr(s.value, "has_captures", False)
        iv = getattr(self, "int_lit_vars", None)
        if hint is None and is_int(t) and isinstance(s.value, A.Ident) and iv:
            origin = iv.get(s.value.name)
            if origin is not None and origin is self.lookup(s.value.name):
                var.numeric_origin = origin
        self._bind_local(s.name, var)
        if iv is not None:
            if (hint is None and not getattr(s, "numeric_hint", None)
                    and (integer_choices(s.value) or hasattr(var, "numeric_origin"))):
                iv[s.name] = var
            else:
                iv.pop(s.name, None)

    def _compatible_return(self, expected, actual):
        # An opaque iterator result hides the concrete cursor, but still
        # promises exactly its declared item type (including references).
        if expected.startswith("Iter<") and actual != "!":
            elem = self._unwrap_iter_elem(actual) or self._bound_item(actual, iterator=True)
            if not elem and type_head(actual)[0] in self.iter_items:
                elem = self._iterator_item(actual)
            if elem is not None:
                return self._same_item(elem, _ir.unwrap_generic(expected, "Iter"))
        return compat(expected, actual)

    def check_return(self, s):
        if self.cur_ret is None and self.fn_info is None:
            raise CompileError("return statement outside of function body", code="E0572", span=s.span)
        ret = self.cur_ret or self.fn_info.ret
        if s.expr is None:
            if ret == "?" and self.closure_outer:
                self.cur_ret = "()"
            elif ret != "()":
                self.type_mismatch(ret, "()", s.span)
            return
        t = self.check_expr(s.expr, hint=ret)
        self._check_pointer_target(ret, s.expr)
        if ret == "?" and self.closure_outer and t != "!":
            self.cur_ret = t
        if isinstance(s.expr, A.Ident) and is_int(ret):
            if self.refine_int_lit_var(s.expr.name, ret):
                t = ret
        if not self._compatible_return(ret, t):
            if self._dyn_coerce(ret, t, s.expr.span):
                t = ret
            else:
                self.type_mismatch(ret, base(t), s.expr.span)
        self.check_return_borrow(s.expr, s.span)
        self.move_if_needed(s.expr)

    def check_loop_jump(self, jump):
        is_break = isinstance(jump, A.Break)
        keyword = "break" if is_break else "continue"
        if not self.loop_stack:
            raise CompileError(f"`{keyword}` outside of a loop", code="E0268", span=jump.span)
        frame = self.loop_stack[-1]
        targets = self._jump_targets()
        successor = targets.exit if is_break else targets.head
        if is_break:
            if jump.value is not None and frame.kind != "loop":
                raise CompileError(f"`break` with value from a `{frame.kind}` loop",
                                   code="E0571", span=jump.span,
                                   help="only a `loop` expression can yield a value with `break`")
            t = "()"
            if jump.value is not None:
                with self._live_suffix(successor):
                    t = self.check_expr(jump.value, hint=frame.hint or frame.break_type)
                self.move_if_needed(jump.value)
            if t == "!":
                return "!"
            if frame.break_type is None:
                frame.break_type = t
            elif not compat(frame.break_type, t):
                self.type_mismatch(frame.break_type, t, jump.span)
        if self.flow_reachable:
            state = self.snapshot_moved()
            # Loans assigned to an outer binding survive a jump, but a
            # reference into the loop body's locals cannot leave the body.
            values = getattr(jump.value, "loans", ()) if is_break else ()
            escaping = [b for b in state.loans if b.holder_id in frame.entry.bindings
                        and (b.until_drop or b.holder in successor or b.holder_id in successor)]
            for loan in (*values, *escaping):
                if self._local_owner(loan, frame.depth):
                    if loan.temporary:
                        raise CompileError("temporary value dropped while borrowed",
                                           code="E0716", span=loan.span)
                    raise CompileError(f"`{loan.name}` does not live long enough",
                                       code="E0597", span=loan.span)
            for loan in values:
                if loan not in frame.break_loans:
                    frame.break_loans.append(loan)
            state.loans = tuple(b for b in state.loans
                                if (b.holder is None and b in frame.entry.loans) or b in escaping)
            (frame.exits if is_break else frame.backedges).append(state)
        return "!"

    def check_while(self, s):
        targets = loop_targets(s, self.live_after)
        successors = condition_successors(s, targets)

        def one_pass():
            with self._live_suffix(successors):
                self._check_condition(s.cond)
            self.loop_stack[-1].exits.append(self.snapshot_moved())
            return self.check_block(s.body)
        self._loop_two_passes(one_pass, kind="while", targets=targets)

    def check_loop(self, s, hint=None):
        frame = self._loop_two_passes(lambda: self.check_block(s.body),
                                      kind="loop", hint=hint, targets=loop_targets(s, self.live_after))
        s.result_loans = tuple(frame.break_loans)
        s.ty = frame.break_type or "!"
        return s.ty

    def check_while_let(self, s):
        targets = loop_targets(s, self.live_after)
        successors = condition_successors(s, targets)

        def one_pass():
            outer = {id(b) for b in self.borrows}
            try:
                with self._live_suffix(successors):
                    t = self.check_expr(s.value)
                self.loop_stack[-1].exits.append(self.snapshot_moved())
                self.scopes.append({})
                try:
                    self._check_match_binding(s.pattern, s.value, t)
                    with self._live_suffix(self._jump_targets().head):
                        return self.check_block(s.body, pattern_scope=True)
                finally:
                    self.scopes.pop()
            finally:
                self.borrows = [b for b in self.borrows if b.holder or id(b) in outer]
        self._loop_two_passes(one_pass, kind="while", targets=targets)

    def check_for(self, s):
        targets = loop_targets(s, self.live_after)
        # Desugar `for` to a hidden iterator binding. Its reference is
        # needed for the next call to next(), not after an early exit.
        # A yielded item can keep a separate loan alive beyond the loop.
        self.scopes.append({})
        depth = len(self.scopes)
        try:
            with self._live_suffix(targets.head):
                self._check_for_loop(s, targets)
            self._check_block_escape(None, depth, targets.exit)
        finally:
            self.borrows = [b for b in self.borrows if b.depth < depth]
            self.scopes.pop()

    def _check_for_loop(self, s, targets):
        it = s.iter
        elem = None
        outer = {id(b) for b in self.borrows}
        if isinstance(it, A.Range):
            if it.start is None or it.end is None:
                raise CompileError(
                    "open-ended ranges are not supported in `for` loops",
                    code="E0277", span=it.span,
                    labels=[Label(it.span, "write both ends, e.g. `0..n`", True)],
                    note="this compiler's `for` loop lowers ranges to bounded `range(start, end)`")
            a_is_lit = self._is_unsuffixed_int_lit(it.start)
            b_is_lit = self._is_unsuffixed_int_lit(it.end)
            a = base(self.resolve_ty(self.check_expr(it.start)))
            b = base(self.resolve_ty(self.check_expr(it.end, hint=a if is_int(a) and not a_is_lit else None)))
            if not is_int(a):
                self.type_mismatch("i64", a, it.start.span)
            if not is_int(b):
                self.type_mismatch("i64", b, it.end.span)
            if a_is_lit and not b_is_lit:
                elem = b
                self.check_expr(it.start, hint=b)
            elif b_is_lit and not a_is_lit:
                elem = a
                it.end.ty = a
            elif a != b:
                self.type_mismatch(a, b, it.end.span)
            else:
                elem = a
        else:
            t = self.resolve_ty(self.check_expr(it))
            it.ty = t
            elem = self._into_item(t, it.span)
            self.move_if_needed(it)
        s.elem_ty = elem
        cursor = Var(getattr(it, "ty", None) or "Range")
        self.scopes[-1]["$iterator"] = cursor
        self.borrows = [b for b in self.borrows if b.holder or id(b) in outer]
        self._store_loans("$iterator", cursor, it, extend_temporary=True)
        targets = JumpTargets(targets.head | {id(cursor)}, targets.exit)
        s.loans = self._iterator_item_loans(cursor, elem)
        flexible = isinstance(it, A.Range) and a_is_lit and b_is_lit and s.pat is None

        def one_pass():
            previous = self.int_lit_vars.get(s.var)
            self.scopes.append({})
            try:
                if s.pat is not None:
                    refutable, _ = self._check_pattern(s.pat, elem)
                    if refutable:
                        raise CompileError("refutable pattern in for loop binding",
                                           code="E0005", span=s.pat.span)
                else:
                    binding = self.bind_var(s.var, s.elem_ty, False, s.span)
                    self.scopes[-1][s.var] = binding
                    if flexible:
                        self.int_lit_vars[s.var] = binding
                if s.pat is not None:
                    self._store_pattern_loans(self.scopes[-1], s)
                elif s.loans:
                    self._store_loans(s.var, binding, s)
                with self._live_suffix(self._jump_targets().head):
                    result = self.check_block(s.body, pattern_scope=True)
                if flexible and binding.type != s.elem_ty:
                    s.elem_ty = binding.type
                    for limit in (it.start, it.end):
                        self.check_expr(limit, hint=binding.type)
                return result
            finally:
                if flexible:
                    if previous is None:
                        self.int_lit_vars.pop(s.var, None)
                    else:
                        self.int_lit_vars[s.var] = previous
                self.scopes.pop()

        self._loop_two_passes(one_pass, kind="for", targets=targets)

    def _iter_elem(self, bt, span):
        vec_elem = _ir.unwrap_generic(bt, "Vec")
        if vec_elem is not None:
            return vec_elem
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
        if head in ("Option", "Result") and args:
            return args[0]
        if head in ("HashMap", "BTreeMap") and args and len(args) == 2:
            return f"({args[0]},{args[1]})"
        if head in ("HashSet", "VecDeque") and args and len(args) == 1:
            return args[0]
        if head in self.iter_items:
            return self._iterator_item(bt)
        raise CompileError(
            f"`{bt}` is not an iterator", code="E0277", span=span,
            note="this compiler iterates over ranges, Vec<T>, VecDeque<T>, HashMap<K,V>, BTreeMap<K,V>, HashSet<T>, "
                 "arrays, &v, v.iter(), v.chars(), iterator adapters and types implementing `Iterator`")
