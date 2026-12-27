"""Track the places a value borrows across expression and binding boundaries.

A temporary loan protects its owner while an expression is evaluated. Only
loans reachable through the expression's result are carried into its next
binding. Function signatures identify the inputs named by return lifetimes.
This is a structured approximation, without a general region constraint solver.
"""
from contextlib import contextmanager
from dataclasses import replace

from . import ast_nodes as A
from .checker_types import Borrow, is_infer_var, mentions_typevar, slice_elem, type_head
from .diagnostics import CompileError, Label
from .places import branch_successors, names_in, place_of
from .types import is_mut_ref, is_ref


def origins(node):
    return getattr(node, "loans", ())


def _unique(loans):
    result = []
    for b in loans:
        if b and b not in result:
            result.append(b)
    return tuple(result)


def _at_field(loans, field):
    """Project a known aggregate. Unattributed loans can be in any field."""
    for loan in loans:
        if not loan.holder_path:
            yield loan
        elif (loan.holder_path[0] == field
              or (loan.holder_path[0] == "[_]" and field.startswith("["))):
            yield replace(loan, holder_path=loan.holder_path[1:])


def _without_paths(loans):
    """Opaque transformations may rearrange an aggregate's fields."""
    return _unique(replace(b, holder_path=()) if b.holder_path else b for b in loans)


def _sources_of(labels, outlives):
    """All input regions which may be shortened to a result region.

    Both declaration checking and caller-side loan retention use the same
    relation. For 'a: 'b, 'b: 'c, a value returned for 'c can still refer
    to storage passed for 'a. Cyclic predicates are equality constraints.
    """
    result = set(labels)
    if not outlives:
        return result
    sources = {}
    for src, dst in outlives:
        sources.setdefault(dst, []).append(src)
    pending = list(result)
    while pending:
        for source in sources.get(pending.pop(), ()):
            if source not in result:
                result.add(source)
                pending.append(source)
    return result


class LoanMixin:
    def _check_lifetime_signature(self, fn):
        signature = getattr(fn.body, "borrow_signature", None)
        if signature is None:
            return
        inputs, outputs = signature
        declared = getattr(fn.body, "lifetime_params", set())
        edges = getattr(fn.body, "outlives", ())
        for group in (*inputs, outputs, *sorted(edges), sorted(getattr(fn.body, "header_regions", ())),
                      getattr(fn.body, "pointer_lifetimes", ())):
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
        edges = getattr(fn.body, "outlives", ())
        if loan.region in _sources_of(outputs, edges):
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
        if not held and name == "self" and is_ref(var.type):
            # Method collection removes self from the ordinary parameters.
            # Preserve its lifetime when returning self or a direct reborrow.
            fn = getattr(self, "fn_info", None)
            signature = getattr(getattr(fn, "body", None), "borrow_signature", None)
            if signature and signature[0] and signature[0][0]:
                return (Borrow(name, "mut" if is_mut_ref(var.type) else "shared",
                               1, fn.span, owner_id=id(var), region=signature[0][0][0]),)
        return held

    def _carries_loan(self, ty, seen=()):
        if not ty:
            return False
        if "&" in ty or ty in ("str", "Chars", "Cow<str>") or ty.startswith(("Iter<", "Peekable<", "Fuse<", "Entry<", "fn(")):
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

    @staticmethod
    def _call_regions(fn):
        signature = getattr(fn.body, "borrow_signature", None)
        receiver = getattr(fn.body, "receiver_regions", ())
        if not signature or not receiver or fn.self_kind not in ("ref", "mut"):
            return signature
        inputs, outputs = signature
        # A reference stored in the receiver can outlive the borrow
        # of the receiver itself. Keep the two origins separate at calls.
        return ((inputs[0] + receiver, *inputs[1:]), outputs)

    def _instantiate_outlives(self, fn, expr):
        """Give borrowed type arguments their own region at this call.

        In &'x T where T: 'static, only the references inside T are
        constrained. The borrow of the slot itself can be short.
        """
        if expr.borrow_signature and any(p.outlives for p in fn.tparams):
            self._type_regions(expr, fn.tparams, [p.ty for p in fn.params])

    def _constructor_regions(self, expr, name, params, fields):
        """Named and tuple constructors impose the same obligations as calls."""
        if not any(p.outlives for p in params):
            return
        decl = self.declarations.nominal.get(name)
        expr.outlives = getattr(decl, "outlives", ())
        expr.borrow_signature = (tuple(("",) * t.count("&") for t in fields), ())
        self._type_regions(expr, params, fields)

    def _type_regions(self, expr, params, fields):
        inputs, outputs = expr.borrow_signature
        groups = list(inputs)
        edges = set(expr.outlives)
        static = _sources_of(("'static",), edges)
        caller = self.fn_info
        caller_static = _sources_of(("'static",), getattr(getattr(caller, "body", None), "outlives", ()))
        # A well-formed &'static U parameter already implies U: 'static.
        implied = {tp.name for tp in getattr(caller, "tparams", ()) or ()
                   for p in caller.params if is_ref(p.ty)
                   and getattr(p, "regions", ()) and p.regions[0] in caller_static
                   and mentions_typevar(p.ty, {tp.name})}
        for tp in params:
            if not tp.outlives:
                continue
            actual = expr.type_bindings[tp.name]
            if static.intersection(tp.outlives):
                for outer in getattr(caller, "tparams", ()) or ():
                    if (outer.name not in implied and mentions_typevar(actual, {outer.name})
                            and not caller_static.intersection(outer.outlives)):
                        raise CompileError(f"the parameter type `{outer.name}` may not live long enough",
                                           code="E0310", span=expr.span,
                                           help=f"consider adding `{outer.name}: 'static`")
            if not self._carries_loan(actual):
                continue
            marker = f"@type:{tp.name}"
            edges.update((marker, bound) for bound in tp.outlives)
            offset = len(groups) - len(fields)
            for i, ty in enumerate(fields, offset):
                if mentions_typevar(ty, {tp.name}):
                    groups[i] += (marker,) * max(1, actual.count("&"))
        expr.borrow_signature = tuple(groups), outputs
        expr.outlives = edges

    def _signature_loans(self, expr, nodes):
        """Project the loans on inputs to the lifetimes named by the result."""
        signature = getattr(expr, "borrow_signature", None)
        if not signature or not signature[1]:
            return None
        inputs, outputs = signature
        sources = _sources_of(outputs, getattr(expr, "outlives", ()))
        method = isinstance(expr, A.MethodCall)
        result = []
        for i, (regions, node) in enumerate(zip(inputs, nodes)):
            if not regions:
                continue
            # Elided method output lifetimes come from &self. For free
            # functions an elided result conservatively retains all inputs.
            elided = "" in outputs and (not method or i == 0)
            matches = [j for j, region in enumerate(regions)
                       if region and region in sources and region != "'static"]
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

    def _check_static_inputs(self, expr):
        """Reject a local borrow passed where the signature requires 'static.

        A function consuming the reference without returning it still imposes
        the requirement, so this runs independently of output loan tracking.
        """
        signature = getattr(expr, "borrow_signature", None)
        if not signature:
            return
        edges = getattr(expr, "outlives", ())
        inputs, _ = signature
        if not edges and not any("'static" in group for group in inputs):
            return
        constrained = _sources_of(("'static",), edges)
        method = isinstance(expr, A.MethodCall)
        if isinstance(expr, A.StructLit):
            args = [value for _, value in expr.fields]
        else:
            args = [expr.recv, *expr.args] if method else expr.args
        for i, (regions, arg) in enumerate(zip(inputs, args)):
            required = {j for j, label in enumerate(regions) if label in constrained}
            if not required:
                continue
            caller = getattr(getattr(self, "fn_info", None), "body", None)
            allowed = _sources_of(("'static",), getattr(caller, "outlives", ()))
            loans = origins(arg)
            if method and i == 0:
                loans = _unique((*loans, getattr(expr, "loan", None)))
            for loan in loans:
                if loan.region is not None:
                    if loan.region_depth not in required or loan.region in allowed:
                        continue
                    raise CompileError("borrowed data escapes outside of function",
                                       code="E0521", span=arg.span,
                                       note="the argument requires a 'static borrow")
                if loan is getattr(arg, "loan", None) and 0 not in required:
                    continue
                if self._local_owner(loan, 1):
                    raise CompileError(f"`{loan.name}` does not live long enough",
                                       code="E0597", span=arg.span,
                                       note="the argument requires a 'static borrow")

    def _temporary_loan(self, owner, mutable, span):
        """Separate a borrowed temporary from a promoted constant or reference."""
        ty = getattr(owner, "ty", "")
        root = owner
        while isinstance(root, (A.Index, A.Field)):
            root = root.recv
        # Module items are excluded from local place paths. Their storage
        # still outlives any function borrowing a projected field.
        if isinstance(root, A.Ident) and root.resolved_item and (
                root.name in self.statics or not mutable and root.name in self.consts):
            return None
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
        if isinstance(expr, (A.Call, A.MethodCall, A.StructLit)):
            self._check_static_inputs(expr)
        if isinstance(expr, A.Ident):
            if not expr.resolved_item:
                expr.loans = self._held_by(expr.name, self.lookup(expr.name))
            return
        if isinstance(expr, A.Unary) and expr.op in ("&", "&mut"):
            direct = getattr(expr, "loan", None)
            place = place_of(expr.expr)
            parent = self._held_by(place.root, self.lookup(place.root)) if place else origins(expr.expr)
            if place:
                for key in place.path:
                    parent = tuple(_at_field(parent, key))
            if (isinstance(expr.expr, A.Index) and isinstance(expr.expr.index, A.Range)
                    and is_ref(expr.expr.recv.ty) and not is_mut_ref(expr.expr.recv.ty)):
                # Slicing through a copied shared reference borrows its
                # original referent, not the short-lived reference slot.
                parent = origins(expr.expr.recv)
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
            elif getattr(expr, "call_kind", None) == "indirect_call":
                nodes = expr.args
                extra = (expr.callee.return_loans if isinstance(expr.callee, A.Closure)
                         else origins(expr.callee))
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
            direct = getattr(expr, "loan", None)
            if direct and expr.name == "drain" and getattr(expr, "call_kind", None) == "builtin":
                # Drain repairs its source when destroyed. An ordinary
                # iterator's borrow can expire on the last call to next().
                direct = replace(direct, until_drop=True)
            extra = (direct,)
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
        elif isinstance(expr, (A.TupleLit, A.ArrayLit, A.StructLit)):
            if isinstance(expr, A.StructLit):
                fields = expr.fields
                updated = {key for key, _ in fields}
                extra = tuple(b for b in origins(expr.update)
                              if not b.holder_path or b.holder_path[0] not in updated)
            else:
                fields = ((str(i) if isinstance(expr, A.TupleLit) else "[_]", item)
                          for i, item in enumerate(expr.items))
            extra += tuple(replace(b, holder_path=(key, *b.holder_path))
                           for key, value in fields for b in origins(value))
        elif isinstance(expr, A.Macro) and expr.name == "vec":
            nodes = expr.args
        elif isinstance(expr, (A.Field, A.Index)):
            key = expr.name if isinstance(expr, A.Field) else "[_]"
            extra = tuple(_at_field(origins(expr.recv), key))
            # Copying a reference stored in a receiver is distinct from
            # borrowing its field with &self.field, handled above.
            if isinstance(expr.recv, A.Ident) and expr.recv.name == "self" and is_ref(ty):
                decl = self.declarations.nominal.get(self.fn_info.target)
                index = getattr(decl, "shared_fields", {}).get(key)
                regions = getattr(self.fn_info.body, "receiver_regions", ())
                if index is not None and index < len(regions):
                    extra = tuple(replace(b, region=regions[index], region_depth=0)
                                  if b.region is not None else b for b in extra)
                else:
                    extra = tuple(b for b in extra if b.region is None)
        elif isinstance(expr, A.Unary) and expr.op == "*" and is_ref(ty):
            # Dereferencing &&'a T copies the inner reference. Its region is
            # independent of the caller's shorter borrow of the pointer.
            extra = tuple(replace(b, region_depth=b.region_depth - 1)
                          if b.region is not None else b for b in origins(expr.expr)
                          if b.region is None or b.region_depth)
        elif isinstance(expr, (A.TryExpr, A.Unary)):
            nodes = [expr.expr]
        elif isinstance(expr, A.Closure):
            extra = getattr(expr, "capture_loans", ())
        elif isinstance(expr, A.Loop):
            extra = getattr(expr, "result_loans", ())
        selected = self._signature_loans(expr, nodes)
        expr.loans = selected if selected is not None else _unique(
            [*extra, *(loan for node in nodes for loan in origins(node))])
        if isinstance(expr, (A.Call, A.MethodCall, A.Macro, A.TryExpr, A.Closure)):
            expr.loans = _without_paths(expr.loans)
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
            live = live | names_in(node, jumps=self._jump_targets())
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

    @contextmanager
    def _live_suffix(self, live):
        continuation, self.live_after = self.live_after, live
        try:
            yield
        finally:
            self.live_after = continuation

    def _used_later(self, *nodes):
        """Nested blocks and calls must see the enclosing expression's suffix."""
        return self._live_suffix(self.live_after | names_in(nodes, jumps=self._jump_targets()))

    def _branch_inputs(self, node):
        return self._live_suffix(branch_successors(node, self.live_after, self._jump_targets()))

    def _bind_local(self, name, var):
        """Expire loans carried only by the shadowed binding, after its RHS."""
        if self.borrows:
            old = self.lookup(name)
            if old is not None and id(old) not in self.live_after:
                self.borrows = [b for b in self.borrows if b.until_drop or b.holder_id != id(old)]
        self.scopes[-1][name] = var

    def _store_projection(self, target, expr):
        """Writing through a reference can install a loan on the caller's slot.

        Keep the new provenance on the pointer for subsequent reads through
        it, and on every possible local destination after the pointer dies.
        """
        var = self.lookup(target.root)
        if var is None:
            return
        if is_mut_ref(var.type):
            for loan in self._held_by(target.root, var):
                if loan.kind != "mut" or loan.region is not None or loan.holder_path:
                    continue
                for scope in reversed(self.scopes):
                    owner = scope.get(loan.name)
                    if owner is not None and id(owner) == loan.owner_id:
                        # A slot and the value it formerly pointed at can both
                        # occur in the chain. A scalar cannot hold a reference.
                        if self._carries_loan(owner.type):
                            self._store_loans(loan.name, owner, expr, loan.path + target.path, merge=True)
                        break
        self._store_loans(target.root, var, expr, target.path, merge=True)

    def _store_loans(self, name, var, expr, path=(), *, merge=False, extend_temporary=False):
        """Transfer the result's borrows, replacing a reassigned binding's loans."""
        depth = self._binding_depth(name, var)
        # Whole-binding assignment kills prior loans. A partial write joins
        # old and new origins for the field's region, as in rustc.
        if not merge:
            self.borrows = [b for b in self.borrows if b.holder_id != id(var)]
        for loan in origins(expr):
            if loan.owner_id == id(var):
                continue
            extended = loan.extended
            if loan.temporary and not extended:
                is_let = getattr(getattr(var, "declaration", None), "value", None) is expr
                extended = extend_temporary or (is_let and isinstance(
                    expr, (A.Unary, A.TupleLit, A.ArrayLit, A.StructLit)))
                if extended:
                    # The temporary lives in the extending declaration's
                    # scope even if references are copied to other holders.
                    loan = replace(loan, owner_depth=depth)
                if not extended and name in self.live_after:
                    self.errors.append(CompileError(
                        "temporary value dropped while borrowed", code="E0716", span=loan.span,
                        labels=[Label(loan.span, "creates a temporary value which is freed at the end of this statement", True)],
                        help="use a `let` binding to create a longer lived value"))
                    continue
            stored = replace(loan, depth=depth, holder=name, holder_id=id(var), extended=extended,
                             holder_path=path + loan.holder_path)
            if stored not in self.borrows:
                self.borrows.append(stored)

    def _iterator_item_loans(self, iterator, elem):
        # An item may retain borrows of the iterator inputs after the
        # cursor itself is dead. The cursor's field layout is unrelated to
        # the yielded value (e.g. enumerate, zip, and user iterators).
        if not self._carries_loan(elem):
            return ()
        loans = []
        for loan in self._held_by("$iterator", iterator):
            if loan.until_drop:
                continue
            owner = self.lookup(loan.name)
            if (is_ref(iterator.type) and owner is not None and id(owner) == loan.owner_id
                    and self.drop_check.iterator(owner.type)):
                # Iterating through &mut I borrows the cursor during next(),
                # but the lifetime of I::Item is independent of that call.
                continue
            loans.append(loan)
        return _without_paths(loans)

    def _store_pattern_loans(self, bindings, expr):
        for name, var in bindings.items():
            if self._carries_loan(var.type):
                pat = getattr(var, "declaration", None)
                loans = []
                for p in getattr(var, "alternatives", [pat]):
                    projected = origins(expr)
                    for key in getattr(p, "loan_path", ()):
                        projected = tuple(_at_field(projected, key))
                    loans.extend(projected)
                    if isinstance(expr, A.For) and getattr(p, "is_ref", False) and not is_ref(expr.elem_ty):
                        # ref bindings borrow the iteration's temporary
                        # item, whose storage ends on either outgoing edge.
                        kind = "mut" if p.is_mut else "shared"
                        depth = len(self.scopes)
                        loans.append(Borrow("temporary", kind, depth, p.span, temporary=True,
                                            extended=True, owner_depth=depth))
                    else:
                        loans.append(getattr(p, "pattern_loan", None))
                pat.loans = _unique(loans)
                self._store_loans(name, var, pat)

    def _check_ref_shape(self, expected, actual, expr):
        """References do not implicitly appear or disappear at coercion sites."""
        self._check_pointer_target(expected, expr)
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
        if loan.owner_depth is not None:
            return loan.owner_depth >= min_depth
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
                   if b.depth < depth and (b.until_drop or b.holder in continuation
                                           or b.holder_id in continuation)]
        for loan in (*origins(getattr(block, "tail", None)), *leaving):
            if self._local_owner(loan, depth):
                if loan.temporary:
                    raise CompileError("temporary value dropped while borrowed",
                                       code="E0716", span=loan.span)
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
