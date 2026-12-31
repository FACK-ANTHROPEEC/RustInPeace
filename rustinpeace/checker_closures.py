"""Infer closure captures from resolved place accesses in the checked body."""
from dataclasses import dataclass, field, fields, is_dataclass, replace

from . import ast_nodes as A
from .checker_types import base, compat, fn_type_parts, infer_slots, is_float, is_fn_type, is_infer_var, is_int, is_numeric, unknown
from .diagnostics import CompileError, Label
from .places import Place, overlaps
from .types import is_mut_ref


@dataclass
class CaptureFrame:
    outer: set
    uses: dict = field(default_factory=dict)
    depth: int = 0
    inputs: dict = field(default_factory=dict)
    outputs: list = field(default_factory=list)

    def record(self, place, kind, node):
        # Disjoint fields can be captured independently. When accesses
        # overlap, keep the common parent with the strongest access mode.
        rank = {"shared": 0, "mut": 1, "move": 2}
        for old, (mode, source) in list(self.uses.items()):
            if old.root != place.root or not overlaps(old.path, place.path):
                continue
            del self.uses[old]
            if len(old.path) < len(place.path):
                place = old
            if rank[mode] > rank[kind]:
                kind, node = mode, source
        self.uses[place] = (kind, node)


class ClosureMixin:
    def _callback_signature(self, arg, ty, required):
        """Check call capability separately from the argument and result types."""
        bound = self._fn_bound_of(ty)
        if bound:
            params, result, kind = bound
        else:
            parts = fn_type_parts(ty)
            if not parts:
                raise CompileError(f"expected a closure, found `{ty}`",
                                   code="E0277", span=arg.span)
            params, result = parts
            kind = getattr(arg, "closure_kind", "fn")
        kinds = {"fn": "Fn", "mut": "FnMut", "once": "FnOnce"}
        if ((kind == "once" and required != "FnOnce")
                or (kind == "mut" and required == "Fn")):
            raise CompileError(f"expected a `{required}` closure, found `{kinds[kind]}`",
                               code="E0525", span=arg.span)
        return params, result

    def _check_callback(self, arg, inputs, output=None, *, required="FnMut"):
        """Combinators take a callback by value. Check the exact parameter
        shapes even when a normal call would allow borrowing or autoderef.
        """
        if isinstance(arg, A.Closure):
            arg.ty = self._check_closure(arg, params=inputs)
        else:
            hint = f"fn({','.join(inputs)})->{output or '?'}"
            arg.ty = self.check_expr(arg, hint=hint)
            self.move_if_needed(arg)
        params, result = self._callback_signature(arg, arg.ty, required)
        if len(params) != len(inputs):
            raise CompileError(f"expected a closure taking {len(inputs)} arguments",
                               code="E0593", span=arg.span)
        for param, expected in zip(params, inputs):
            param = self.norm_type(param)
            # Literal strings in inferred containers use the short type str.
            if (param, expected) in (("&str", "str"), ("&&str", "&str")):
                continue
            if not self.unify_ty(param, expected):
                self.type_mismatch(expected, param, arg.span)
        if output and not self.unify_ty(output, result) and not compat(output, result):
            self.type_mismatch(output, result, arg.span)
        self._solve_pending_calls()
        return self.resolve_ty(result)

    def _check_pointer_target(self, expected, expr):
        if expected and is_fn_type(expected) and getattr(expr, "has_captures", False):
            raise CompileError("capturing closure cannot be coerced to a function pointer",
                               code="E0308", span=expr.span,
                               note="a function pointer has no storage for captured values")

    def _finish_captures(self, e, frame):
        loans = []
        e.has_captures = bool(frame.uses)
        e.closure_copy = True
        e.owned_captures = {}
        e.closure_kind = "fn"
        for place, (access, node) in frame.uses.items():
            name, var = place.root, self.lookup(place.root)
            if var is None:
                continue
            loans.extend(self._held_by(name, var))
            if access == "move":
                e.closure_kind = "once"
            elif access == "mut" and e.closure_kind == "fn":
                e.closure_kind = "mut"
            if (e.move or access == "move") and not self.type_is_copy(var.type):
                e.closure_copy = False
            if not e.move and access == "mut":
                e.closure_copy = False
            if e.move or access == "move":
                if name not in e.owned_captures:
                    e.owned_captures[name] = var.type
                    captured = A.Ident(name, span=e.span)
                    captured.ty = var.type
                    self.move_if_needed(captured)
                    self._record_capture(Place(name), "shared")
            elif access == "mut":
                loans.append(self.borrow_mut(name, e.span, path=place.path,
                                             through_ref=is_mut_ref(var.type)))
            else:
                loans.append(self.borrow_shared(name, e.span, path=place.path,
                                                through_ref=is_mut_ref(var.type)))
        e.capture_loans = tuple(loan for loan in loans if loan is not None)
        e.loans = e.capture_loans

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
            if pty is None:
                pty = expected[i] if expected is not None else self.fresh_infer()
            # Tuple fields, dereferences and container elements can all
            # constrain the parameter through an operation in the body.
            slots = infer_slots(pty)
            self.closure_params.update(slots)
            if (pty is None or (unknown(pty) and not slots)
                    or (is_infer_var(pty) and isinstance(p.pat, A.PatSlice))):
                shown = p.name if p.name else "_"
                raise CompileError(
                    "type annotations needed", code="E0282", span=p.span,
                    labels=[Label(p.span, "cannot infer type", True)],
                    help=f"consider giving this closure parameter an explicit type: `|{shown}: i64|`")
            ptys.append(pty)
        outer = self.snapshot_moved()
        captures = CaptureFrame(set(outer.bindings), depth=len(self.scopes) + 1)
        # The body has its own borrow state. Keep provenance for references
        # copied from outside it, separate from the loans needed to call it.
        for scope in self.scopes:
            for name, var in scope.items():
                held = self._held_by(name, var)
                if held:
                    captures.inputs[id(var)] = held
        enclosing_ret = self.cur_ret
        output = self.norm_type(e.return_type) if e.return_type else None
        if not output and hint and is_fn_type(hint):
            candidate = fn_type_parts(hint)[1]
            if not unknown(candidate):
                output = candidate
        self.cur_ret = output or "?"

        loops, self.loop_stack = self.loop_stack, []
        self.closure_outer.append(captures)
        self.scopes.append({})
        # Creating the closure does not execute its body. Check the body in
        # isolation, then commit only its captures to the surrounding scope.
        self.borrows = []
        try:
            for p, pty in zip(e.params, ptys):
                if p.pat is not None:
                    refutable, _ = self._check_pattern(p.pat, pty)
                    if refutable:
                        raise CompileError("refutable pattern in closure argument", code="E0005",
                                           span=p.pat.span)
                else:
                    var = self.bind_var(p.name, pty, p.mutable, p.span)
                    var.declaration = p
                    self.scopes[-1][p.name] = var
            if isinstance(e.body, A.BlockExpr):
                previous_errors = len(self.errors)
                rt = self.check_block(e.body.block, tail_hint=output, function_body=True)
                if rt == "?" and len(self.errors) > previous_errors:
                    raise self.errors.pop()
                e.body.ty = rt
            else:
                rt = self.check_expr(e.body, hint=output)
                self.check_return_borrow(e.body)
                self.move_if_needed(e.body)
            if self.cur_ret != "?":
                if not compat(self.cur_ret, rt):
                    self.type_mismatch(self.cur_ret, base(rt), e.body.span)
                if rt == "!" or not unknown(self.cur_ret):
                    rt = self.cur_ret
        finally:
            self.cur_ret = enclosing_ret
            self.scopes.pop()
            self.closure_outer.pop()
            self.loop_stack = loops
            outer.restore(self)
        self._finish_captures(e, captures)
        ptys = [self.resolve_ty(t) for t in ptys]
        rt = self.resolve_ty(rt)
        e.param_types = ptys
        e.return_loans = tuple(captures.outputs)
        e.ret_ty = rt
        return f"fn({','.join(ptys)})->{rt}"

    def _infer_operation(self, e, lt, rt):
        """Constrain the operands of an unannotated closure without defaulting early."""
        if lt not in self.closure_params and rt not in self.closure_params:
            return None
        if e.op in ("&&", "||"):
            for t in (lt, rt):
                if not self.unify_ty(t, "bool"):
                    self.type_mismatch("bool", t, e.span)
            return "bool"
        variable, other, arg = (lt, rt, e.right) if lt in self.closure_params else (rt, lt, e.left)
        comparison = e.op in ("==", "!=", ">", ">=", "<", "<=")
        if (isinstance(arg, (A.IntLit, A.FloatLit)) and not arg.suffix
                or self._is_unsuffixed_int_lit(arg)):
            self.closure_ops.append((variable, e, arg, other))
        else:
            if not self.unify_ty(variable, other):
                self.type_mismatch(variable, other, arg.span)
            if not comparison:
                self.closure_ops.append((variable, e, None, None))
        return "bool" if comparison else self.resolve_ty(variable)

    def _finish_inference(self, fn):
        """Resolve locals by binding identity, including shadowed names and tail blocks."""
        self._solve_pending_calls()
        for var, arg, default in self.literal_defaults:
            if unknown(self.resolve_ty(var)):
                self.unify_ty(var, default)
            self._set_inferred_literal(arg, self.resolve_ty(var), default)
        for var, expr, arg, default in self.closure_ops:
            ty = self.resolve_ty(var)
            if unknown(ty):
                raise CompileError("type annotations needed", code="E0284", span=expr.span,
                                   help="specify the numeric type on the closure parameter")
            if arg is not None:
                self._set_inferred_literal(arg, ty, default, op=expr.op)
            elif not is_numeric(ty) and ty not in ("String", "str", "bool"):
                raise CompileError(f"cannot apply `{expr.op}` to `{ty}`", code="E0369", span=expr.span)
        self._solve_pending_calls()
        self._solve_projections(final=True)
        self._finish_generic_calls()
        for name, var, span in self.fn_vars.values():
            decl = getattr(var, "declaration", None)
            if not isinstance(decl, A.Let):
                continue
            var.type = decl.inferred_ty = self.resolve_ty(var.type)
            if unknown(var.type):
                raise CompileError("type annotations needed", code="E0282", span=span,
                                   labels=[Label(span, "cannot infer type", True)],
                                   help=f"add a type annotation for `{name}`")
        if self.closure_params or self.literal_defaults or self.infer.pending_calls:
            # Place concrete widths in the HIR before generating arithmetic,
            # copying, formatting or destruction for the closure body.
            pending = [fn.body]
            while pending:
                node = pending.pop()
                if isinstance(node, (list, tuple)):
                    pending.extend(node)
                elif is_dataclass(node) and not isinstance(node, A.Span):
                    for attr in ("ty", "matched_ty", "bound_ty"):
                        ty = getattr(node, attr, None)
                        if ty and "?" in ty:
                            setattr(node, attr, self.resolve_ty(ty))
                    if isinstance(node, A.PatSlice) and hasattr(node, "layout"):
                        elem = self.resolve_ty(node.layout.element)
                        node.layout = replace(node.layout, element=elem)
                    if isinstance(node, A.Closure):
                        node.param_types = [self.resolve_ty(t) for t in node.param_types]
                        node.ret_ty = self.resolve_ty(node.ret_ty)
                    pending.extend(getattr(node, f.name) for f in fields(node) if f.name != "span")

    def _set_inferred_literal(self, arg, ty, default, *, op=None):
        if is_int(ty) != is_int(default) or is_float(ty) != is_float(default):
            if op:
                raise CompileError(f"no implementation for `{ty} {op} {default}`",
                                   code="E0277", span=arg.span)
            self.type_mismatch(default, ty, arg.span)
        arg.ty = ty
        if is_int(ty):
            if isinstance(arg, A.Unary):
                arg.expr.ty = ty
                n = -arg.expr.value
            else:
                n = arg.value
            self._check_int_range(n, ty, arg.span)
