"""Move + borrow state for the checker (ownership tracking, NLL-lite).

Ownership flags live on `Var.moved`; borrows live on `self.borrows`. This
mixin owns the snapshots used to merge branches/loops and the last-use
expiry pass that approximates non-lexical lifetimes.
"""
from . import ast_nodes as A
from .diagnostics import CompileError, Label
from .checker_types import Borrow


class BorrowMixin:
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
            (m1, at1), (m2, at2) = ma.get(key, (False, None)), mb.get(key, (False, None))
            scope[n].moved = m1 or m2
            scope[n].moved_at = at1 if m1 else (at2 if m2 else None)

    def move_if_needed(self, e):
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
        active = [b for b in self.borrows if b.name == e.name]
        if active:
            b = active[0]
            raise CompileError(
                f"cannot move out of `{e.name}` because it is borrowed",
                code="E0505",
                labels=[Label(b.span, f"borrow of `{e.name}` occurs here", False),
                        Label(e.span, f"move out of `{e.name}` occurs here", True)])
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
        for b in self.borrows:
            if b.name == name and b.kind == "mut":
                raise CompileError(
                    f"cannot borrow `{name}` as immutable because it is also borrowed as mutable",
                    code="E0502",
                    labels=[Label(b.span, "mutable borrow occurs here", False),
                            Label(span, "immutable borrow occurs here", True)])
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
            raise CompileError(
                f"cannot borrow `{name}` as mutable, as it is not declared as mutable",
                code="E0596",
                labels=[Label(span, f"cannot borrow `{name}` as mutable", True)],
                help=f"consider changing this to be mutable: `let mut {name} = ...`")
        var.mut_used = True
        active = [b for b in self.borrows if b.name == name]
        if active:
            if any(b.kind == "mut" for b in active):
                b = next(b for b in active if b.kind == "mut")
                raise CompileError(
                    f"cannot borrow `{name}` as mutable more than once at a time",
                    code="E0499",
                    labels=[Label(b.span, "first mutable borrow occurs here", False),
                            Label(span, "second mutable borrow occurs here", True)])
            b = active[0]
            raise CompileError(
                f"cannot borrow `{name}` as mutable because it is also borrowed as immutable",
                code="E0502",
                labels=[Label(b.span, "immutable borrow occurs here", False),
                        Label(span, "mutable borrow occurs here", True)])
        self.borrows.append(Borrow(name, "mut", len(self.scopes), span, holder))

    def require_mut_borrow(self, recv):
        """Implicit `&mut` borrow for a mutating method call (temporary)."""
        if self.unsafe_depth:
            return
        # mutation through a `&mut` reference (e.g. `bodies.iter_mut()` where
        # `bodies: &mut [T]`) does not need the binding itself to be `mut`
        if getattr(recv, "ty", "").startswith("&mut "):
            return
        root = recv
        while isinstance(root, A.Field):
            root = root.recv
        if isinstance(root, A.Ident) and root.name != "self":
            name = root.name
            var = self.lookup(name)
            if var is None:
                return
            if not var.mutable:
                raise CompileError(
                    f"cannot borrow `{name}` as mutable, as it is not declared as mutable",
                    code="E0596",
                    labels=[Label(recv.span, f"cannot borrow `{name}` as mutable", True)],
                    help=f"consider changing this to be mutable: `let mut {name} = ...`")
            var.mut_used = True
            active = [b for b in self.borrows if b.name == name]
            for b in active:
                if b.kind == "mut":
                    raise CompileError(
                        f"cannot borrow `{name}` as mutable more than once at a time",
                        code="E0499",
                        labels=[Label(b.span, "first mutable borrow occurs here", False),
                                Label(recv.span, "second mutable borrow occurs here", True)])
            for b in active:
                raise CompileError(
                    f"cannot borrow `{name}` as mutable because it is also borrowed as immutable",
                    code="E0502",
                    labels=[Label(b.span, "immutable borrow occurs here", False),
                            Label(recv.span, "mutable borrow occurs here", True)])

    def _block_uses(self, block):
        """name -> index of the last statement (tail = len(stmts)) that mentions
        it. Used by NLL-lite: a borrow carried by `r` dies after that statement."""
        key = id(block)
        cached = self._uses_cache.get(key)
        if cached is not None:
            return cached
        uses = {}
        for i, s in enumerate(block.stmts):
            for n in self._names_in(s):
                uses[n] = i
        if block.tail is not None:
            for n in self._names_in(block.tail):
                uses[n] = len(block.stmts)
        self._uses_cache[key] = uses
        return uses

    def _names_in(self, node):
        import dataclasses
        out = set()

        def walk(x):
            if isinstance(x, A.Ident):
                out.add(x.name)
            elif isinstance(x, (A.PatIdent, A.PatAt)):
                out.add(x.name)
            elif isinstance(x, A.LetPat):
                if x.name:
                    out.add(x.name)
            elif isinstance(x, A.Let):
                if x.name:
                    out.add(x.name)
            if dataclasses.is_dataclass(x) and not isinstance(x, type):
                for f in dataclasses.fields(x):
                    walk(getattr(x, f.name))
            elif isinstance(x, (list, tuple)):
                for y in x:
                    walk(y)

        walk(node)
        return out

    def _expire_borrows(self, uses, idx):
        """Drop borrows whose reference variable has had its last use."""
        if not self.borrows:
            return
        self.borrows = [
            b for b in self.borrows
            if b.holder is None or uses.get(b.holder, -1) > idx
        ]

    def _merge_snap(self, a, b):
        """Pure merge of two moved-state snapshots: moved if moved in either."""
        ma = {(id(s), n): (m, at) for s, n, m, at in a}
        out = []
        for s, n, m, at in b:
            m2, at2 = ma.get((id(s), n), (False, None))
            if m:
                out.append((s, n, m, at))
            elif m2:
                out.append((s, n, m2, at2))
            else:
                out.append((s, n, False, None))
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
