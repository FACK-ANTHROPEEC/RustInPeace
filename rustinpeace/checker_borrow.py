"""Move + borrow state for the checker (ownership tracking, NLL-lite).

Ownership flags live on `Var.moved`; borrows live on `self.borrows`. This
mixin owns the snapshots used to merge branches/loops and the last-use
expiry pass that approximates non-lexical lifetimes.
"""
import dataclasses

from . import ast_nodes as A
from .cfg import build_cfg, definite_return_check, find_unreachable_blocks, may_move_errors
from .diagnostics import CompileError, Label
from .checker_types import Borrow, _format_compact
from .types import RefType, parse_type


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


class _UsesMap(dict):
    """Mapping `name -> last_stmt_idx` carrying per-statement shadow info."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.shadows = {}  # stmt_idx -> dict[name, Span]


class BorrowMixin:
    def active_borrows(self, name=None, kind=None):
        """Return currently active borrows, optionally filtered by name/kind."""
        out = self.borrows
        if name is not None:
            out = [b for b in out if b.name == name]
        if kind is not None:
            out = [b for b in out if b.kind == kind]
        return out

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

    def _check_mut_borrow_conflicts(self, name, span):
        active = self.active_borrows(name)
        if not active:
            return
        mut_borrow = next((b for b in active if b.kind == "mut"), None)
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

    @staticmethod
    def _merge_entry(m1, at1, m2, at2):
        if m1:
            return True, at1
        if m2:
            return True, at2
        return False, None

    def snapshot_moved(self):
        return [(scope, n, v.moved, v.moved_at)
                for scope in self.scopes for n, v in scope.items()]

    def restore_moved(self, snap):
        for scope, n, moved, at in snap:
            if n in scope:
                scope[n].moved = moved
                scope[n].moved_at = at

    def merge_moved(self, snap, a, b):
        ma = {(id(s), n): (m, at) for s, n, m, at in a}
        mb = {(id(s), n): (m, at) for s, n, m, at in b}
        for scope, n, _, _ in snap:
            if n not in scope:
                continue
            key = (id(scope), n)
            (m1, at1) = ma.get(key, (False, None))
            (m2, at2) = mb.get(key, (False, None))
            scope[n].moved, scope[n].moved_at = self._merge_entry(m1, at1, m2, at2)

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
        if isinstance(e, A.Unary) and e.op == "*":
            self.check_move_out_of_ref(e)
            return
        if not isinstance(e, A.Ident) or e.name == "self":
            return
        var = self.lookup(e.name)
        if var is None or self.type_is_copy(var.type):
            return
        if self.closure_outer:
            vid = id(var)
            if any(vid in s for s in self.closure_outer):
                # captured by a closure: the closure reads it later, so reading
                # it here must not count as a move out of the outer binding
                if var.moved and not self.unsafe_depth:
                    self.moved_use_error(e.name, var, e.span)
                return
        if var.moved and not self.unsafe_depth:
            self.moved_use_error(e.name, var, e.span)
        if self.unsafe_depth:
            # inside `unsafe`, ownership is your problem. (that is the joke)
            return
        active = self.active_borrows(e.name)
        if active:
            b = active[0]
            raise CompileError(
                f"cannot move out of `{e.name}` because it is borrowed",
                code="E0505",
                labels=[Label(b.span, f"borrow of `{e.name}` occurs here", False),
                        Label(e.span, f"move out of `{e.name}` occurs here", True)],
                help="consider cloning the value if the borrow must remain active: `...clone()`")
        var.moved = True
        var.moved_at = e.span

    def borrow_shared(self, name, span, holder=None):
        if self.unsafe_depth:
            return
        var = self.lookup(name)
        if var is None:
            return
        if var.moved:
            self.moved_use_error(name, var, span, verb="borrow")
        mut_borrows = self.active_borrows(name, kind="mut")
        if mut_borrows:
            b = mut_borrows[0]
            raise CompileError(
                f"cannot borrow `{name}` as immutable because it is also borrowed as mutable",
                code="E0502",
                labels=[Label(b.span, "mutable borrow occurs here", False),
                        Label(span, "immutable borrow occurs here", True)],
                note="immutable and mutable borrows of the same value cannot overlap",
                help="ensure the mutable borrow is no longer used before borrowing immutably")
        self.borrows.append(Borrow(name, "shared", len(self.scopes), span, holder))

    def borrow_mut(self, name, span, holder=None):
        if self.unsafe_depth:
            return
        var = self.lookup(name)
        if var is None:
            return
        if var.moved:
            self.moved_use_error(name, var, span, verb="borrow")
        if not var.mutable:
            self._not_mutable_error(name, span, verb="borrow")
        var.mut_used = True
        self._check_mut_borrow_conflicts(name, span)
        self.borrows.append(Borrow(name, "mut", len(self.scopes), span, holder))

    def require_mut_borrow(self, recv):
        """Implicit `&mut` borrow for a mutating method call (temporary)."""
        if self.unsafe_depth:
            return
        recv_ty = getattr(recv, "ty", "") or ""
        # mutation through a `&mut` reference (e.g. `bodies.iter_mut()` where
        # `bodies: &mut [T]`) does not need the binding itself to be `mut`
        rinfo = _ref_info(recv_ty)
        if rinfo is not None:
            is_mut, _ = rinfo
            if is_mut:
                return
            name = recv.name if isinstance(recv, A.Ident) else "value"
            self._shared_ref_mut_error(name, recv.span, code="E0596")
        root = recv
        while isinstance(root, (A.Field, A.Index)):
            root = root.recv
        if isinstance(root, A.Unary) and root.op == "*":
            inner_ty = getattr(root.expr, "ty", "") or ""
            iinfo = _ref_info(inner_ty)
            if iinfo is not None and not iinfo[0]:
                name = root.expr.name if isinstance(root.expr, A.Ident) else "value"
                self._shared_ref_mut_error(name, recv.span, code="E0596")
            return
        if isinstance(root, A.Ident) and root.name != "self":
            name = root.name
            var = self.lookup(name)
            if var is None:
                return
            vinfo = _ref_info(var.type)
            if vinfo is not None:
                if vinfo[0]:
                    return
                self._shared_ref_mut_error(name, recv.span, code="E0596")
            if var.moved:
                self.moved_use_error(name, var, recv.span, verb="borrow")
            if not var.mutable:
                self._not_mutable_error(name, recv.span, verb="borrow")
            var.mut_used = True
            self._check_mut_borrow_conflicts(name, recv.span)

    def check_assign_borrow(self, name, span):
        """Reject assigning to `name` while any borrow of it is still active (E0506)."""
        if self.unsafe_depth:
            return
        active = self.active_borrows(name)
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

    def check_return_borrow(self, expr, span=None):
        """Reject returning a reference to a local variable declared inside the function (E0515)."""
        if self.unsafe_depth or expr is None:
            return
        err_span = span if span is not None else getattr(expr, "span", None)

        def _is_local(name):
            # scopes[0] holds function parameters / `self`; scopes[1:] are local blocks
            for depth in range(len(self.scopes) - 1, 0, -1):
                if name in self.scopes[depth]:
                    return True
            return False

        if isinstance(expr, A.Unary) and expr.op in ("&", "&mut") and isinstance(expr.expr, A.Ident):
            target = expr.expr.name
            if _is_local(target):
                raise CompileError(
                    f"cannot return reference to local variable `{target}`",
                    code="E0515",
                    labels=[Label(err_span, f"returns a reference to data owned by the current function", True)],
                    help="consider returning an owned value instead")
        elif isinstance(expr, A.Ident):
            for b in self.active_borrows():
                if b.holder == expr.name and _is_local(b.name):
                    raise CompileError(
                        f"cannot return value referencing local variable `{b.name}`",
                        code="E0515",
                        labels=[Label(b.span, f"`{b.name}` is borrowed here", False),
                                Label(err_span, f"returns a value referencing data owned by the current function", True)],
                        help="consider returning an owned value instead")

    def _block_uses(self, block):
        """name -> index of the last statement (tail = len(stmts)) that mentions
        it. Used by NLL-lite: a borrow carried by `r` dies after that statement.

        Also records shadowing `let` bindings so a rebinding `let r = ...;`
        expires any earlier borrow held by `r` instead of extending it to uses
        of the new binding.
        """
        key = id(block)
        cached = self._uses_cache.get(key)
        if cached is not None:
            return cached
        uses = _UsesMap()
        seen_lets = set()
        for i, s in enumerate(block.stmts):
            for n in self._names_in(s):
                uses[n] = i
            if isinstance(s, A.Let) and s.pat is None and s.name and s.name != "_":
                sp = getattr(s, "span", None)
                if s.name in seen_lets and sp is not None:
                    uses.shadows.setdefault(i, {})[s.name] = (sp, s.value)
                seen_lets.add(s.name)
        if block.tail is not None:
            for n in self._names_in(block.tail):
                uses[n] = len(block.stmts)
        self._uses_cache[key] = uses
        return uses

    def _names_in(self, node):
        """Collect variable names *referenced* inside `node` (excluding `let` binding names)."""
        out = set()

        def walk(x):
            if isinstance(x, A.Ident):
                out.add(x.name)
            elif isinstance(x, (A.PatIdent, A.PatAt)):
                out.add(x.name)
            if dataclasses.is_dataclass(x) and not isinstance(x, type):
                for f in dataclasses.fields(x):
                    if f.name == "span":
                        continue
                    walk(getattr(x, f.name))
            elif isinstance(x, (list, tuple)):
                for y in x:
                    walk(y)

        walk(node)
        return out

    def _is_shadowed_at(self, b, shadows_at_idx):
        if not shadows_at_idx or b.holder not in shadows_at_idx:
            return False
        sh_sp, sh_val = shadows_at_idx[b.holder]
        # Re-shadowing with a copy of a reference (`let r = r;` or `let r = s;`
        # where `s` carries the same borrow) transfers/preserves the borrow
        # rather than ending it.
        if isinstance(sh_val, A.Ident):
            if sh_val.name == b.holder:
                return False
            if any(o.holder == sh_val.name and o.name == b.name
                   and o.kind == b.kind and o.span == b.span
                   for o in self.borrows):
                return False
        b_sp = b.span
        if b_sp is None or sh_sp is None:
            return False
        return (b_sp.line, b_sp.col) < (sh_sp.line, sh_sp.col)

    def _expire_borrows(self, uses, idx):
        """Drop borrows whose reference variable has had its last use or was shadowed."""
        if not self.borrows:
            return
        shadows = getattr(uses, "shadows", None)
        shadows_at_idx = shadows.get(idx) if shadows else None
        self.borrows = [
            b for b in self.borrows
            if b.holder is None
            or (uses.get(b.holder, -1) > idx and not self._is_shadowed_at(b, shadows_at_idx))
        ]

    def _merge_snap(self, a, b):
        """Pure merge of two moved-state snapshots: moved if moved in either."""
        ma = {(id(s), n): (m, at) for s, n, m, at in a}
        out = []
        for s, n, m, at in b:
            m2, at2 = ma.get((id(s), n), (False, None))
            merged_m, merged_at = self._merge_entry(m, at, m2, at2)
            out.append((s, n, merged_m, merged_at))
        return out

    def _loop_two_passes(self, pass_fn, entry=None):
        """Check a loop body twice.

        The second pass runs with the moved-state left behind by the first one,
        so a value moved in one iteration and used again is reported as
        `use of moved value ... in a previous iteration of the loop`. Variables
        declared inside the loop (loop var, pattern bindings, body locals) are
        fresh on every iteration, so their moved flag is reset between passes.
        Returns the entry snapshot and the snapshot after the second pass.
        """
        if entry is None:
            entry = self.snapshot_moved()
        entry_keys = {(id(s), n) for s, n, _, _ in entry}

        def iter_snap():
            out = []
            for s, n, m, at in self.snapshot_moved():
                if (id(s), n) in entry_keys:
                    out.append((s, n, m, at))
                else:
                    out.append((s, n, False, None))
            return out

        pass_fn()
        after1 = iter_snap()
        self.restore_moved(after1)
        self.loop_second_pass = True
        try:
            pass_fn()
        finally:
            self.loop_second_pass = False
        after2 = iter_snap()
        return entry, after2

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
