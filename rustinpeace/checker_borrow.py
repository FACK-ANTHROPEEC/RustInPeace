"""Move + borrow state for the checker (ownership tracking, NLL-lite).

Ownership flags live on `Var.moved`; borrows live on `self.borrows`. This
mixin owns the snapshots used to merge branches/loops and the last-use
expiry pass that approximates non-lexical lifetimes.
"""

from . import ast_nodes as A
from .cfg import build_cfg, definite_return_check, find_unreachable_blocks, may_move_errors
from .diagnostics import CompileError, Label
from .checker_types import Borrow, _format_compact
from .types import RefType, parse_type
from .flow import FlowState, LoopFrame
from .checker_loans import LoanMixin
from .places import JumpTargets, Place, names_in, overlaps, place_of
from .types import is_ref, is_mut_ref, strip_ref_once
from .checker_types import array_parts, base, is_tuple, type_head


def _ref_info(ty):
    """Return `(is_mut, inner_ty)` if `ty` is a reference type, else `None`."""
    if not ty:
        return None
    try:
        parsed = parse_type(ty)
    except (ValueError, KeyError):
        return None
    if isinstance(parsed, RefType):
        return parsed.mut, _format_compact(parsed.inner)
    return None


class BorrowMixin(LoanMixin):
    def _record_capture(self, place, kind, node=None):
        if not self.closure_outer:
            return
        frame = self.closure_outer[-1]
        if id(self.lookup(place.root)) in frame.outer:
            frame.record(place, kind, node)

    def active_borrows(self, name=None, kind=None, path=()):
        """Filter loans by owner identity, overlapping fields and access kind."""
        out = self.borrows
        if name is not None:
            owner = self.lookup(name)
            out = [b for b in out if b.name == name and b.region is None
                   and b.owner_id in (None, id(owner))
                   and overlaps(path, b.path)]
        if kind is not None:
            out = [b for b in out if b.kind == kind]
        return out

    def _check_partial(self, place, var, span, *, reinitializing=False):
        if self.unsafe_depth or not var.partial:
            return
        for path, moved_at in var.partial.items():
            if not overlaps(path, place.path):
                continue
            if reinitializing and path[:len(place.path)] == place.path:
                continue
            moved = Place(place.root, path)
            verb = "partially moved" if len(place.path) < len(path) else "moved"
            raise CompileError(
                f"use of {verb} value: `{place.display}`", code="E0382", span=span,
                labels=[Label(moved_at, f"`{moved.display}` moved here", False),
                        Label(span, "value used here after move", True)],
                help="borrow the field instead, clone it, or assign a new value before use")

    def read_place(self, node, access="read"):
        if self.unsafe_depth or access == "base":
            return
        place = place_of(node)
        if not place:
            return
        var = self.lookup(place.root)
        if var is None:
            return
        self.require_initialized(place.root, var, node.span)
        self._check_partial(place, var, node.span, reinitializing=access == "write")
        if access in ("write", "receiver", "borrow"):
            return
        self._record_capture(place, "shared", node)
        loans = self.active_borrows(place.root, "mut", place.path)
        if loans:
            shared = access == "shared" or "[_]" in place.path
            if shared:
                title = f"cannot borrow `{place.display}` as immutable because it is also borrowed as mutable"
            else:
                title = f"cannot use `{place.display}` because it was mutably borrowed"
            raise CompileError(
                title, code="E0502" if shared else "E0503", span=node.span,
                labels=[Label(loans[0].span, "mutable borrow occurs here", False),
                        Label(node.span, "conflicting access here", True)])

    def _not_mutable_error(self, name, span, verb="borrow"):
        if verb == "assign":
            raise CompileError(
                f"cannot assign to `{name}`, as it is not declared as mutable",
                code="E0594",
                labels=[Label(span, "cannot assign", True)],
                help=f"consider changing this to be mutable: `let mut {name} = ...`")
        raise CompileError(
            f"cannot borrow `{name}` as mutable, as it is not declared as mutable",
            code="E0596",
            labels=[Label(span, f"cannot borrow `{name}` as mutable", True)],
            help=f"consider changing this to be mutable: `let mut {name} = ...`")

    def _shared_ref_mut_error(self, name, span, code="E0596"):
        if code == "E0594":
            title = f"cannot assign to `*{name}`, which is behind a `&` reference"
            lbl = f"`{name}` is a `&` reference, so the data it refers to cannot be written"
        else:
            title = f"cannot borrow `*{name}` as mutable, as it is behind a `&` reference"
            lbl = f"`{name}` is a `&` reference, so the data it refers to cannot be borrowed as mutable"
        raise CompileError(
            title,
            code=code,
            labels=[Label(span, lbl, True)],
            note=f"`{name}` has an immutable reference type; mutable access requires `&mut`",
            help="consider changing this to be a mutable reference: `&mut ...`")

    def _check_mut_borrow_conflicts(self, name, span, path=()):
        active = self.active_borrows(name, path=path)
        if not active:
            return
        mut_borrow = next((b for b in active if b.kind in ("mut", "reserved")), None)
        if mut_borrow is not None:
            raise CompileError(
                f"cannot borrow `{name}` as mutable more than once at a time",
                code="E0499",
                labels=[Label(mut_borrow.span, "first mutable borrow occurs here", False),
                        Label(span, "second mutable borrow occurs here", True)],
                help="ensure the first mutable borrow is no longer used before borrowing again")
        shared = active[0]
        raise CompileError(
            f"cannot borrow `{name}` as mutable because it is also borrowed as immutable",
            code="E0502",
            labels=[Label(shared.span, "immutable borrow occurs here", False),
                    Label(span, "mutable borrow occurs here", True)],
            note="mutable and immutable borrows of the same value cannot overlap",
            help="ensure the immutable borrow is no longer used before borrowing mutably")

    def moved_use_error(self, name, var, span, verb="use"):
        if verb == "use":
            title = f"use of moved value: `{name}`"
            used_msg = "value used here after move"
        else:
            title = f"borrow of moved value: `{name}`"
            used_msg = "value borrowed here after move"
        labels = []
        if var.moved_at is not None:
            m = "value moved here, in previous iteration of loop" if self.loop_second_pass else "value moved here"
            labels.append(Label(var.moved_at, m, False))
        labels.append(Label(span, used_msg, True))
        raise CompileError(
            title, code="E0382", labels=labels,
            note=f"move occurs because `{name}` has type `{var.type}`, which does not implement the `Copy` trait",
            help="consider cloning the value if the performance cost is acceptable: `...clone()`")

    def snapshot_moved(self):
        return FlowState.capture(self.scopes, self.borrows)

    def restore_moved(self, snap):
        snap.restore(self)

    def merge_moved(self, snap, a, b):
        snap.join(a, b).restore(self)

    def _merge_snap(self, a, b):
        return a.join(a, b)

    def require_initialized(self, name, var, span):
        if not var.initialized:
            raise CompileError(
                f"used binding `{name}` isn't initialized", code="E0381", span=span,
                labels=[Label(var.span, "binding declared here but left uninitialized", False),
                        Label(span, "binding used here but it isn't initialized", True)],
                help="initialize the binding on every path before using it")

    def check_move_out_of_ref(self, e, ref_ty=None):
        """Reject moving a non-Copy value out of a shared or mutable reference (E0507)."""
        if self.unsafe_depth:
            return
        if not (isinstance(e, A.Unary) and e.op == "*"):
            return
        inner_ty = ref_ty if ref_ty is not None else (getattr(e.expr, "ty", "") or "")
        rinfo = _ref_info(inner_ty)
        if rinfo is None:
            return
        is_mut, val_ty = rinfo
        if not val_ty or self.type_is_copy(val_ty):
            return
        ref_kind = "mutable" if is_mut else "shared"
        target = e.expr.name if isinstance(e.expr, A.Ident) else "value"
        raise CompileError(
            f"cannot move out of `*{target}` which is behind a {ref_kind} reference",
            code="E0507",
            labels=[Label(e.span, "move occurs because value has type "
                                  f"`{val_ty}`, which does not implement the `Copy` trait", True)],
            help="consider borrowing or cloning the value instead")

    def move_if_needed(self, e):
        if self.unsafe_depth:
            return
        if isinstance(e, A.Unary) and e.op == "*":
            self.check_move_out_of_ref(e)
            return
        if isinstance(e, A.Index) and isinstance(e.index, A.Range):
            return  # bare slice views are supported as a shorthand
        place = place_of(e)
        if place is None:
            return
        var = self.lookup(place.root)
        if var is None:
            return
        # A closure stored in a local has the same signature spelling as a
        # function pointer. Its capture mode still determines whether it moves.
        if self.type_is_copy(getattr(e, "ty", None) or var.type) and (
                place.path or getattr(var, "closure_copy", True)):
            return
        if var.moved:
            self.moved_use_error(place.root, var, e.span)
        self._record_capture(place, "move", e)
        self._check_partial(place, var, e.span)
        if place.path:
            self._check_projected_move(e, place, var)
        elif place.root == "self" and self.fn_info.self_kind != "value":
            return
        active = self.active_borrows(place.root, path=place.path)
        if active:
            b = active[0]
            raise CompileError(
                f"cannot move out of `{place.display}` because it is borrowed",
                code="E0505",
                labels=[Label(b.span, f"borrow of `{place.display}` occurs here", False),
                        Label(e.span, f"move out of `{place.display}` occurs here", True)],
                help="consider cloning the value if the borrow must remain active: `...clone()`")
        if place.path:
            if is_tuple(base(var.type)) and hasattr(var, "declaration"):
                var.declaration.address_taken = True
            var.partial[place.path] = e.span
        else:
            var.moved = True
            var.moved_at = e.span
            # The moved expression retains the guard's provenance. Its
            # former binding no longer has a destructor to run.
            self.borrows = [b for b in self.borrows
                            if not (b.until_drop and b.holder_id == id(var))]
        e.moved_out = True

    def _check_projected_move(self, node, place, var):
        current = node
        while isinstance(current, (A.Field, A.Index)):
            recv_ty = getattr(current.recv, "ty", "") or var.type
            if isinstance(current, A.Index):
                array = array_parts(recv_ty) is not None
                raise CompileError(
                    f"cannot move out of indexed content of type `{recv_ty}`",
                    code="E0508" if array else "E0507", span=node.span,
                    help="borrow the element or clone it")
            if is_ref(recv_ty) or (place.root == "self" and self.fn_info.self_kind != "value"):
                raise CompileError(f"cannot move out of `{place.display}` which is behind a reference",
                                   code="E0507", span=node.span)
            if type_head(recv_ty)[0] in self.trait_impls.get("Drop", {}):
                raise CompileError(
                    f"cannot move out of type `{recv_ty}`, which implements the `Drop` trait",
                    code="E0509", span=node.span,
                    help="borrow the field or replace it with another value")
            current = current.recv
        if isinstance(current, A.Unary) and current.op == "*":
            self.check_move_out_of_ref(current)

    def borrow_shared(self, name, span, holder=None, *, path=(), through_ref=False):
        if self.unsafe_depth:
            return
        var = self.lookup(name)
        if var is None:
            return
        self.require_initialized(name, var, span)
        if var.moved:
            self.moved_use_error(name, var, span, verb="borrow")
        self._check_partial(Place(name, path), var, span)
        mut_borrows = self.active_borrows(name, kind="mut", path=path)
        if mut_borrows:
            b = mut_borrows[0]
            raise CompileError(
                f"cannot borrow `{name}` as immutable because it is also borrowed as mutable",
                code="E0502",
                labels=[Label(b.span, "mutable borrow occurs here", False),
                        Label(span, "immutable borrow occurs here", True)],
                note="immutable and mutable borrows of the same value cannot overlap",
                help="ensure the mutable borrow is no longer used before borrowing immutably")
        return self._add_loan(name, var, "shared", span, holder, path, through_ref)

    def _add_loan(self, name, var, kind, span, holder, path, through_ref):
        depth = (getattr(self, "borrow_target_depth", None) if holder else None) or len(self.scopes)
        self._record_capture(Place(name, path), kind)
        # A later same-scope shadow can remove this owner from lookup.
        # Preserve its storage lifetime even as the holder moves elsewhere.
        indirect = ((is_ref(var.type) and (through_ref or path))
                    or (name == "self" and self.fn_info.self_kind in ("ref", "mut")))
        owner_depth = 0 if indirect else self._binding_depth(name, var)
        loan = Borrow(name, kind, depth, span, holder, id(var), path,
                      through_ref=through_ref, owner_depth=owner_depth)
        self.borrows.append(loan)
        return loan

    def borrow_mut(self, name, span, holder=None, *, path=(), through_ref=False):
        if self.unsafe_depth:
            return
        var = self.lookup(name)
        if var is None:
            return
        self.require_initialized(name, var, span)
        if var.moved:
            self.moved_use_error(name, var, span, verb="borrow")
        self._check_partial(Place(name, path), var, span)
        if through_ref and is_ref(var.type):
            if not is_mut_ref(var.type):
                self._shared_ref_mut_error(name, span)
        elif not var.mutable:
            self._not_mutable_error(name, span, verb="borrow")
        else:
            var.mut_used = True
        self._check_mut_borrow_conflicts(name, span, path)
        if ((not path and not through_ref) or (path and is_tuple(base(var.type)))) and hasattr(var, "declaration"):
            var.declaration.address_taken = True
        return self._add_loan(name, var, "mut", span, holder, path, through_ref)

    def check_projection_mutability(self, place, *, assign=False):
        """A mutable reference behind a shared dereference stays read-only."""
        direct = place
        while isinstance(place, (A.Field, A.Index)) or (isinstance(place, A.Unary) and place.op == "*"):
            if getattr(place, "map_index", False):
                assign = assign and direct is place
                action = "assign to" if assign else "mutably borrow"
                raise CompileError(f"cannot {action} data in a map index",
                                   code="E0594" if assign else "E0596", span=place.span,
                                   help="use `get_mut`, `entry`, or `insert` to modify a map")
            deref = isinstance(place, A.Unary)
            place = place.expr if deref else place.recv
            # A field/index can autoderef several layers. An explicit '*'
            # traverses exactly one, even when the result is a reference.
            ty = getattr(place, "ty", "")
            while is_ref(ty):
                if not is_mut_ref(ty):
                    root = place_of(place)
                    self._shared_ref_mut_error(root.display if root else "value", direct.span,
                                               code="E0594" if assign else "E0596")
                if deref:
                    break
                ty = strip_ref_once(ty)

    def require_mut_borrow(self, recv):
        """Implicit `&mut` borrow for a mutating method call (temporary)."""
        if self.unsafe_depth:
            return
        self.check_projection_mutability(recv)
        recv_ty = getattr(recv, "ty", "") or ""
        place = place_of(recv)
        if is_ref(recv_ty) and not is_mut_ref(recv_ty):
            self._shared_ref_mut_error(place.display if place else "value", recv.span)
        if place is None:
            return
        var = self.lookup(place.root)
        if var is None:
            return
        self.require_initialized(place.root, var, recv.span)
        if var.moved:
            self.moved_use_error(place.root, var, recv.span, verb="borrow")
        if not is_mut_ref(recv_ty):
            self.check_mut_access(place.root, recv.span, verb="borrow")
        self._record_capture(place, "mut", recv)
        self._check_mut_borrow_conflicts(place.root, recv.span, place.path)

    def check_assign_borrow(self, name, span, path=(), *, rebind=False):
        """Reject assigning to `name` while any borrow of it is still active (E0506)."""
        if self.unsafe_depth:
            return
        self._record_capture(Place(name, path), "mut")
        active = self.active_borrows(name, path=path)
        if rebind and active and (path or is_ref(self.lookup(name).type)):
            # Replacing a pointer cannot invalidate a reborrow of its old
            # referent. The child's loans on that referent remain in force.
            # For projected fields distinguish &obj.view from &obj.view[..].
            def indirect(b):
                return b.through_ref and (not path or b.path == (*path, "[_]"))
            self.borrows = [b for b in self.borrows if not (indirect(b) and b in active)]
            active = [b for b in active if not indirect(b)]
        if active:
            b = active[0]
            raise CompileError(
                f"cannot assign to `{name}` because it is borrowed",
                code="E0506",
                labels=[Label(b.span, f"borrow of `{name}` occurs here", False),
                        Label(span, f"assignment to borrowed `{name}` occurs here", True)],
                help="ensure the borrow is no longer used before assigning")

    def check_mut_access(self, name, span, verb="assign"):
        """Reject mutating an immutable binding or through a shared reference (E0594/E0596)."""
        if self.unsafe_depth:
            return
        var = self.lookup(name)
        if var is None:
            return
        vinfo = _ref_info(var.type)
        if vinfo is not None:
            if vinfo[0]:
                return
            self._shared_ref_mut_error(name, span, code="E0594" if verb == "assign" else "E0596")
        if not var.mutable:
            self._not_mutable_error(name, span, verb=verb)
        var.mut_used = True

    _names_in = staticmethod(names_in)

    def _expire_borrows(self, uses, idx):
        """Keep live holders and caller-managed argument temporaries."""
        self.borrows = [loan for loan in self.borrows
                        if loan.holder is None or uses.get(loan.holder, -1) > idx]

    def _retain_live(self, live):
        self.borrows = [loan for loan in self.borrows
                        if (loan.until_drop or loan.holder is None or loan.holder in live or loan.holder_id in live
                            or loan.holder == self.borrow_target)]

    def _jump_targets(self):
        if not self.loop_stack:
            return JumpTargets(set(), set())
        return self.loop_stack[-1].live_targets(self.lookup)

    def _loop_two_passes(self, pass_fn, entry=None, *, kind="while", hint=None, targets=None):
        """Join loop entry and reachable back edges until ownership facts stabilize.

        Most loops need just one pass. Rechecking a move on the back edge
        reports the previous-iteration diagnostic. A break never feeds back.
        """
        if entry is None:
            entry = self.snapshot_moved()
        frame = LoopFrame(kind, entry, hint, depth=len(self.scopes) + 1, targets=targets)
        if targets is not None:
            frame.outer_ids = {n: id(var) for n in targets.head | targets.exit
                               if isinstance(n, str) and (var := self.lookup(n)) is not None}
        if not hasattr(self, "loop_stack"):
            self.loop_stack = []
        self.loop_stack.append(frame)
        previous_pass = self.loop_second_pass
        head = entry
        try:
            while True:
                frame.backedges.clear()
                if kind == "for":
                    frame.exits.append(head)
                if targets is not None:
                    self.live_after = targets.head
                result = pass_fn()
                if kind == "while" and not frame.exits:
                    frame.exits.append(entry)
                if result != "!":
                    frame.backedges.append(self.snapshot_moved())
                if not frame.backedges:
                    break
                # Body locals, including pattern bindings, are fresh on re-entry.
                next_head = entry.join(entry, *frame.backedges)
                if next_head.facts == head.facts and next_head.loans == head.loans:
                    break
                next_head.restore(self)
                head = next_head
                self.loop_second_pass = True
        finally:
            if targets is not None:
                self.live_after = targets.exit
            self.loop_second_pass = previous_pass
            self.loop_stack.pop()
        after = entry.join(*frame.exits)
        after.restore(self)
        return frame

    def _is_copy_name(self, name):
        """Return True if `name` is known to be Copy (or not a tracked local var)."""
        var = self.lookup(name)
        if var is not None:
            return self.type_is_copy(var.type)
        for _vid, (vname, v, _span) in getattr(self, "fn_vars", {}).items():
            if vname == name:
                return self.type_is_copy(v.type)
        return True

    def analyze_fn_cfg(self, fn):
        """Build the MIR-style CFG for `fn` and run flow-sensitive dataflow checks.

        Returns a dict with keys `cfg`, `unreachable`, `always_returns`, and
        `may_move_errors`, or `None` when `fn` has no `body` block.
        """
        if getattr(fn, "body", None) is None:
            return None
        cfg = build_cfg(fn)
        self._last_cfg = cfg
        unreachable = find_unreachable_blocks(cfg)
        always_returns = definite_return_check(cfg)
        move_issues = may_move_errors(cfg, self._is_copy_name)
        return {
            "cfg": cfg,
            "unreachable": unreachable,
            "always_returns": always_returns,
            "may_move_errors": move_issues,
        }

    def check_cfg_unreachable(self, fn):
        """Emit `unreachable_code` warnings for dead CFG blocks in `fn`."""
        report = self.analyze_fn_cfg(fn)
        if report is None:
            return None
        cfg = report["cfg"]
        for bid in report["unreachable"]:
            stmts = cfg.blocks[bid].stmts
            if not stmts:
                continue
            sp = getattr(stmts[0], "span", getattr(fn, "span", None))
            self.warn(
                "unreachable_code",
                "unreachable statement",
                sp,
                label="any code following this expression is unreachable",
            )
        return report
