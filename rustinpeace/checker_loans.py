"""Track the places a value borrows across expression and binding boundaries.

A temporary loan protects its owner while an expression is evaluated. Only
loans reachable through the expression's result are carried into its next
binding. Function signatures identify the inputs named by return lifetimes.
This is a structured approximation, without a general region constraint solver.
"""
from dataclasses import replace

from . import ast_nodes as A
from .checker_types import Borrow, is_infer_var, slice_elem, type_head
from .diagnostics import CompileError, Label
from .places import names_in, place_of
from .types import is_mut_ref, is_ref


def origins(node):
    return getattr(node, "loans", ())


def _unique(loans):
    result = []
    for b in loans:
        if b and b not in result:
            result.append(b)
    return tuple(result)


class LoanMixin:
    def _check_lifetime_signature(self, fn):
        signature = getattr(fn.body, "borrow_signature", None)
        if signature is None:
            return
        inputs, outputs = signature
        declared = getattr(fn.body, "lifetime_params", set())
        for group in (*inputs, outputs):
            for label in group:
                if label and label != "'static" and label not in declared:
                    raise CompileError(f"use of undeclared lifetime name `{label}`",
                                       code="E0261", span=fn.span,
                                       help=f"consider introducing lifetime `{label}` here")
        if "" not in outputs or fn.self_kind in ("ref", "mut"):
            return
        names = [label for group in inputs for label in group]
        if len(names) == 1 or (names and all(names) and len(set(names)) == 1):
            return
        raise CompileError(
            "missing lifetime specifier", code="E0106", span=fn.span,
            note="the signature does not identify a single input lifetime for the returned reference",
            help="return an owned value or name the lifetime shared by the input and output")

    def _validate_return_region(self, loan, span):
        fn = getattr(self, "fn_info", None)
        signature = getattr(getattr(fn, "body", None), "borrow_signature", None)
        if loan.region is None or not signature:
            return
        _, outputs = signature
        if len(outputs) != 1 or not outputs[0] or loan.region == "'static":
            return
        lifetime = outputs[0]
        reachable = {loan.region}
        edges = getattr(fn.body, "outlives", ())
        while True:
            previous = len(reachable)
            reachable.update(dst for src, dst in edges if src in reachable)
            if previous == len(reachable):
                break
        if lifetime in reachable:
            return
        if not loan.region and lifetime != "'static" and not fn.self_kind:
            raise CompileError(f"explicit lifetime required in the type of `{loan.name}`",
                               code="E0621", span=span,
                               help=f"consider adding the lifetime `{lifetime}` to this parameter")
        raise CompileError(
            "lifetime may not live long enough", span=span,
            labels=[Label(loan.span, f"`{loan.name}` is borrowed for this input lifetime", False),
                    Label(span, f"this value must be valid for `{lifetime}`", True)],
            note="the input lifetime is not known to outlive the return lifetime")

    def _binding_depth(self, name, var):
        for depth, scope in enumerate(self.scopes, 1):
            if scope.get(name) is var:
                return depth
        return len(self.scopes)

    def _held_by(self, name, var):
        if var is None:
            return ()
        held = tuple(b for b in self.borrows
                     if b.holder_id == id(var) or (b.holder_id is None and b.holder == name))
        if not held and getattr(self, "closure_outer", ()):
            held = self.closure_outer[-1].inputs.get(id(var), ())
        param = getattr(var, "declaration", None)
        regions = getattr(param, "regions", ())
        if not held and regions and isinstance(param, A.Param) and is_ref(var.type):
            return tuple(Borrow(name, "mut" if is_mut_ref(var.type) else "shared",
                                1, var.span, owner_id=id(var), region=label, region_depth=i)
                         for i, label in enumerate(regions))
        return held

    def _carries_loan(self, ty, seen=()):
        if not ty:
            return False
        if "&" in ty or ty in ("str", "Chars") or ty.startswith(("Iter<", "Entry<", "fn(")):
            return True
        if not getattr(self, "structs", None) and not getattr(self, "enums", None):
            return False
        head = type_head(ty)[0]
        if head in seen:
            return False
        fields = self.structs.get(head, ())
        if any(self._carries_loan(ft, seen + (head,)) for _, ft in fields):
            return True
        return any(self._carries_loan(ft, seen + (head,))
                   for group in self.enums.get(head, {}).values() for ft in (group or ()))

    def _signature_loans(self, expr, nodes):
        """Project the loans on inputs to the lifetimes named by the result."""
        signature = getattr(expr, "borrow_signature", None)
        if not signature or not signature[1]:
            return None
        inputs, outputs = signature
        method = isinstance(expr, A.MethodCall)
        result = []
        for i, (regions, node) in enumerate(zip(inputs, nodes)):
            if not regions:
                continue
            # Elided method output lifetimes come from &self. For free
            # functions an elided result conservatively retains all inputs.
            elided = "" in outputs and (not method or i == 0)
            matches = [j for j, region in enumerate(regions)
                       if region and region in outputs and region != "'static"]
            if not matches and not elided:
                continue
            inner = not elided and 0 not in matches
            if method and i == 0 and not inner:
                result.append(getattr(expr, "loan", None))
            for loan in origins(node):
                # &mut &'a T -> &'a T borrows the nested referent. The
                # temporary loan of the caller's pointer ends at the call.
                if inner and loan is getattr(node, "loan", None):
                    continue
                if loan.region is not None and len(regions) > 1 and matches:
                    if isinstance(node, A.Ident) and loan.region_depth not in matches:
                        continue
                result.append(loan)
        return _unique(result)

    def _temporary_loan(self, owner, mutable, span):
        """Separate a borrowed temporary from a promoted constant or reference."""
        ty = getattr(owner, "ty", "")
        if (is_ref(ty) or ty == "str" or
                (place_of(owner) is not None and not getattr(owner, "temporary_value", False))):
            return None
        if not mutable and isinstance(owner, (A.IntLit, A.FloatLit, A.CharLit, A.BoolLit, A.StrLit)):
            return None
        if isinstance(owner, (A.ArrayLit, A.TupleLit)) and not mutable:
            if all(isinstance(x, (A.IntLit, A.FloatLit, A.CharLit, A.BoolLit, A.StrLit)) for x in owner.items):
                return None
        if isinstance(owner, A.Unary) and owner.op in ("&", "&mut"):
            return None
        return Borrow("temporary", "mut" if mutable else "shared", len(self.scopes),
                      span, temporary=True)

    def _remember_loans(self, expr, ty):
        """Attach provenance to the checked expression, even across a join."""
        expr.loans = ()
        if self.unsafe_depth:
            return
        if isinstance(expr, A.Ident):
            expr.loans = self._held_by(expr.name, self.lookup(expr.name))
            return
        if isinstance(expr, A.Unary) and expr.op in ("&", "&mut"):
            direct = getattr(expr, "loan", None)
            place = place_of(expr.expr)
            parent = self._held_by(place.root, self.lookup(place.root)) if place else origins(expr.expr)
            if not place and not direct:
                direct = self._temporary_loan(expr.expr, expr.op == "&mut", expr.span)
            expr.loans = _unique((direct, *parent))
            return
        if not self._carries_loan(ty):
            return
        nodes = ()
        extra = ()
        if isinstance(expr, A.Call):
            if getattr(expr, "call_kind", None) == "closure_call":
                extra = self._held_by(expr.callee.name, self.lookup(expr.callee.name))
                nodes = expr.args
            elif getattr(expr, "call_kind", None) in ("mem_replace", "mem_take"):
                # replace returns the value previously stored *inside* the
                # destination, not a borrow of the pointer passed to it.
                dest = expr.args[0]
                extra = [b for b in origins(dest)
                         if b is not getattr(dest, "loan", None)
                         and (b.region is None or b.region_depth or not isinstance(dest, A.Ident))]
            else:
                nodes = expr.args
        elif isinstance(expr, A.MethodCall):
            nodes = [expr.recv, *expr.args]
            extra = (getattr(expr, "loan", None),)
            if getattr(expr, "value_kind", None):
                # Option/Result invokes the callback immediately. The output
                # may retain borrows it returns, never the callback itself.
                nodes = [node for node in nodes if not isinstance(node, A.Closure)]
                extra += tuple(b for arg in expr.args for b in getattr(arg, "return_loans", ()))
        elif isinstance(expr, A.BlockExpr):
            nodes = [expr.block.tail]
        elif isinstance(expr, (A.IfExpr, A.IfLetExpr)):
            nodes = [expr.then.tail, getattr(expr.els, "tail", None)]
        elif isinstance(expr, A.MatchExpr):
            nodes = [arm.body.tail for arm in expr.arms]
        elif isinstance(expr, (A.TupleLit, A.ArrayLit)):
            nodes = expr.items
        elif isinstance(expr, A.StructLit):
            nodes = [v for _, v in expr.fields] + [expr.update]
        elif isinstance(expr, A.Macro) and expr.name == "vec":
            nodes = expr.args
        elif isinstance(expr, (A.Field, A.Index)):
            nodes = [expr.recv]
        elif isinstance(expr, (A.TryExpr, A.Unary)):
            nodes = [expr.expr]
        elif isinstance(expr, A.Closure):
            extra = getattr(expr, "capture_loans", ())
        elif isinstance(expr, A.Loop):
            extra = getattr(expr, "result_loans", ())
        selected = self._signature_loans(expr, nodes)
        expr.loans = selected if selected is not None else _unique(
            [*extra, *(loan for node in nodes for loan in origins(node))])
        # A nested call may have released its arguments already. Its returned
        # reference must remain live while later arguments are evaluated.
        for loan in expr.loans:
            if loan.region is None and loan not in self.borrows:
                self.borrows.append(replace(loan, holder=None, holder_id=None, depth=len(self.scopes)))

    def _operands(self, nodes, captures=()):
        """Liveness at each argument boundary, including macro captures.

        A loan carried by the argument's actual value lasts through the call.
        A borrow used only to *compute* it can end before the next argument.
        """
        if len(nodes) <= 1 and not captures:
            yield from nodes
            return
        continuation = self.live_after
        live = continuation | set(captures)
        after = []
        for node in reversed(nodes):
            after.append(live)
            live = live | names_in(node)
        try:
            for node, remaining in zip(nodes, reversed(after)):
                self.live_after = remaining
                yield node
                for b in origins(node):
                    if b.holder and b.holder not in remaining and b.region is None:
                        self.borrows.append(replace(b, holder=None, holder_id=None, depth=len(self.scopes)))
                self._retain_live(remaining)
        finally:
            self.live_after = continuation

    def _store_loans(self, name, var, expr):
        """Transfer the result's borrows, replacing a reassigned binding's loans."""
        depth = self._binding_depth(name, var)
        self.borrows = [b for b in self.borrows if b.holder_id != id(var)]
        for loan in origins(expr):
            if loan.owner_id == id(var):
                continue
            extended = loan.extended
            if loan.temporary and not extended:
                is_let = getattr(getattr(var, "declaration", None), "value", None) is expr
                extended = is_let and isinstance(expr, (A.Unary, A.TupleLit, A.ArrayLit, A.StructLit))
                if not extended and name in self.live_after:
                    self.errors.append(CompileError(
                        "temporary value dropped while borrowed", code="E0716", span=loan.span,
                        labels=[Label(loan.span, "creates a temporary value which is freed at the end of this statement", True)],
                        help="use a `let` binding to create a longer lived value"))
                    continue
            stored = replace(loan, depth=depth, holder=name, holder_id=id(var), extended=extended)
            if stored not in self.borrows:
                self.borrows.append(stored)

    def _store_pattern_loans(self, bindings, expr):
        for name, var in bindings.items():
            if self._carries_loan(var.type):
                pat = getattr(var, "declaration", None)
                loans = [p.pattern_loan for p in getattr(var, "alternatives", [pat])
                         if getattr(p, "pattern_loan", None)]
                if loans:
                    pat.loans = _unique((*origins(expr), *loans))
                self._store_loans(name, var, pat if loans else expr)

    def _check_ref_shape(self, expected, actual, expr):
        """References do not implicitly appear or disappear at coercion sites."""
        if (not expected or actual == "!" or is_infer_var(expected)
                or is_infer_var(actual) or expected in ("?", "_") or actual in ("?", "_")):
            return
        # The language subset represents a string literal and an already
        # borrowed slice expression as 'str' and '[T]' respectively.
        actual_ref = is_ref(actual) or actual == "str" or slice_elem(actual) is not None
        expected_ref = is_ref(expected) or expected == "str" or slice_elem(expected) is not None
        if (expected_ref != actual_ref
                or (is_mut_ref(expected) and not is_mut_ref(actual))):
            self.type_mismatch(expected, actual, expr.span)
        if expected_ref and not is_mut_ref(expected) and is_mut_ref(actual):
            expr.coerce_shared = True

    def _reborrow_argument(self, expr, expected):
        """A typed &mut argument normally reborrows instead of moving."""
        if not is_ref(expected) or not is_mut_ref(getattr(expr, "ty", "")):
            return False
        place = place_of(expr)
        if place is None:
            return False
        if is_mut_ref(expected):
            loan = self.borrow_mut(place.root, expr.span, path=place.path, through_ref=True)
        else:
            loan = self.borrow_shared(place.root, expr.span, path=place.path, through_ref=True)
        expr.loans = _unique((*origins(expr), loan))
        return True

    def _local_owner(self, loan, min_depth):
        if loan.region is not None:
            return False
        if loan.temporary:
            return min_depth == 1 or (loan.extended and loan.depth >= min_depth)
        for depth, scope in enumerate(self.scopes, 1):
            if depth < min_depth:
                continue
            owner = scope.get(loan.name)
            if owner is None or loan.owner_id not in (None, id(owner)):
                continue
            if loan.name == "self" and self.fn_info.self_kind in ("ref", "mut"):
                return False
            # Reborrowing through a reference protects the parent loan, but
            # the local pointer itself is not the referent.
            if is_ref(owner.type) and (loan.through_ref or loan.path):
                return False
            return True
        return False

    def _check_block_escape(self, block, depth, continuation):
        if self.unsafe_depth:
            return
        leaving = [b for b in self.borrows
                   if b.depth < depth and b.holder in continuation]
        for loan in (*origins(block.tail), *leaving):
            if self._local_owner(loan, depth):
                raise CompileError(
                    f"`{loan.name}` does not live long enough", code="E0597", span=loan.span,
                    labels=[Label(loan.span, "borrowed value does not live long enough", True)],
                    note=f"`{loan.name}` is dropped at the end of this block")

    def check_return_borrow(self, expr, span=None):
        if self.unsafe_depth or expr is None:
            return
        loans = origins(expr)
        if not hasattr(expr, "loans"):
            # Direct clients of the borrow checker may supply an untyped
            # place before the expression pass has attached provenance.
            if isinstance(expr, A.Unary) and expr.op in ("&", "&mut"):
                place = place_of(expr.expr)
                if place is not None:
                    loans = (Borrow(place.root, "shared", len(self.scopes), expr.span,
                                    path=place.path, through_ref=not isinstance(expr.expr, A.Ident)),)
            elif isinstance(expr, A.Ident):
                loans = tuple(b for b in self.borrows if b.holder == expr.name)
        captures = getattr(self, "closure_outer", ())
        depth = captures[-1].depth if captures else 1
        if captures:
            captures[-1].outputs.extend(loans)
        for loan in loans:
            if not captures:
                self._validate_return_region(loan, span or expr.span)
            if self._local_owner(loan, depth):
                raise CompileError(
                    f"cannot return value referencing local variable `{loan.name}`", code="E0515",
                    labels=[Label(loan.span, f"`{loan.name}` is borrowed here", False),
                            Label(span or expr.span, "returns a reference to data owned by this function", True)],
                    help="consider returning an owned value instead")
