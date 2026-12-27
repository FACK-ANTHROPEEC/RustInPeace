"""Structural lowering shared by patterns, ownership, coverage and emission."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from . import ast_nodes as A
from .diagnostics import CompileError


def scalar_columns(rows, spec):
    """Partition a scalar column at pattern boundaries, without enumerating values.

    All points in one interval activate exactly the same matrix rows. A single
    representative therefore suffices even for a 128-bit range in a tuple.
    """
    if spec is None:
        domains = ((0, 0xD800), (0xE000, 0x110000))  # Unicode excludes surrogates
    else:
        bits, signed = spec
        stop = 1 << (bits - int(signed))
        domains = ((-stop if signed else 0, stop),)

    def number(value):
        return ord(value) if isinstance(value, str) else value

    for start, stop in domains:
        events = {start: [], stop: []}
        for index, (head, *_) in enumerate(rows):
            lo, hi = start, stop
            if head[0] == "lit":
                lo = number(head[2])
                hi = lo + 1
            elif head[0] == "interval":
                _, left, right, inclusive = head
                if left is not None:
                    lo = number(left)
                if right is not None:
                    hi = number(right) + int(inclusive)
            elif head[0] != "wild":
                continue
            lo, hi = max(lo, start), min(hi, stop)
            if lo < hi:
                events.setdefault(lo, []).append((index, True))
                events.setdefault(hi, []).append((index, False))
        active = set()
        for point in sorted(events):
            if point == stop:
                break
            for index, add in events[point]:
                if add:
                    active.add(index)
                else:
                    active.remove(index)
            yield chr(point) if spec is None else point, [rows[i][1:] for i in active]


def lower_assignment(left, right):
    """Lower an assignee expression to one irrefutable binding and ordered stores.

    Temporary names contain a character impossible in Rust identifiers. Each
    destructuring operation owns a lexical block, even when nested in another
    assignment. In particular, never evaluate a destination index before the
    entire RHS, or evaluate any RHS projection more than once.
    """
    stores = []

    def lower(node):
        span = node.span
        if isinstance(node, A.Ident) and node.name == "_":
            return A.PatWild(span)
        if isinstance(node, A.TupleLit):
            return A.PatTuple([lower(child) for child in node.items], span)
        if isinstance(node, A.ArrayLit) and not node.repeat:
            parts, rest = [], None
            for child in node.items:
                if isinstance(child, A.Range) and child.start is child.end is None:
                    if rest is not None:
                        raise CompileError("multiple rest patterns in assignment", span=child.span)
                    rest = len(parts)
                    parts.append(A.PatWild(child.span))
                else:
                    parts.append(lower(child))
            return A.PatSlice(parts, span, rest)
        if isinstance(node, A.StructLit) and node.update is None:
            return A.PatPath(node.name.split("::"), [lower(v) for _, v in node.fields],
                             span, [k for k, _ in node.fields])
        if isinstance(node, A.Call) and isinstance(node.callee, (A.Ident, A.Path)):
            parts = node.callee.parts if isinstance(node.callee, A.Path) else [node.callee.name]
            return A.PatPath(parts, [lower(v) for v in node.args], span)
        if (isinstance(node, (A.Ident, A.Field, A.Index))
                or isinstance(node, A.Unary) and node.op == "*"):
            name = f"_$slot{len(stores)}"
            stores.append(A.ExprStmt(A.Assign(node, A.Ident(name, span), span), span))
            return A.PatIdent(name, span)
        raise CompileError("invalid left-hand side of an assignment", span=span)

    if isinstance(left, A.Ident) and left.name == "_":
        binding = A.Let("_", None, right, False, left.span)
    elif isinstance(left, (A.TupleLit, A.ArrayLit, A.StructLit, A.Call)):
        binding = A.Let(None, None, right, False, left.span, lower(left))
        binding.destinations = {stmt.expr.value.name: stmt.expr.place for stmt in stores}
    else:
        return A.Assign(left, right, span=left.span)
    return A.BlockExpr(A.Block([binding, *stores], None, left.span), left.span)


@dataclass(frozen=True)
class SliceLayout:
    """A runtime length test plus disjoint prefix, middle and suffix projections.

    Negative indices count from the end. None designates the rest slot.
    Fixed arrays also retain the static width for typing the middle array.
    """
    element: str
    width: Optional[int]
    prefix: int
    suffix: int
    has_rest: bool

    @classmethod
    def build(cls, pattern, element, width):
        rest = pattern.rest_index
        count = len(pattern.items)
        prefix = count if rest is None else rest
        suffix = 0 if rest is None else count - rest - 1
        layout = cls(element, width, prefix, suffix, rest is not None)
        if width is not None and not layout.accepts(width):
            needed = layout.minimum
            if layout.has_rest:
                raise CompileError(f"pattern requires at least {needed} elements but array has {width}",
                                   code="E0528", span=pattern.span)
            raise CompileError(f"pattern requires {needed} elements but array has {width}",
                               code="E0527", span=pattern.span)
        return layout

    @property
    def minimum(self):
        return self.prefix + self.suffix

    def accepts(self, length):
        return length >= self.minimum if self.has_rest else length == self.minimum

    def projections(self):
        yield from range(self.prefix)
        if self.has_rest:
            yield None
            yield from range(-self.suffix, 0)

    def projected_type(self, index):
        if index is not None:
            return self.element
        if self.width is None:
            return f"[{self.element}]"
        return f"[{self.element};{self.width - self.minimum}]"


def slice_columns(rows, width):
    """Specialize slice patterns without enumerating unbounded slice lengths.

    Once every exact pattern is too short and the largest prefix and suffix
    are disjoint, additional middle positions are unconstrained in every row.
    Only materialize columns inspected by a pattern, even for huge arrays.
    """
    layouts = [row[0][1] for row in rows if row[0][0] == "slice"]
    prefix = max((s.prefix for s in layouts if s.has_rest), default=0)
    suffix = max((s.suffix for s in layouts), default=0)
    bound = max(prefix + suffix,
                max((s.minimum + 1 for s in layouts if not s.has_rest), default=0))
    for size in (range(bound + 1) if width is None else (width,)):
        applicable = [r for r in rows if r[0][0] == "wild" or
                      r[0][0] == "slice" and r[0][1].accepts(size)]
        columns = set()
        for row in applicable:
            if row[0][0] == "slice":
                for i in row[0][1].projections():
                    if i is not None:
                        columns.add(i if i >= 0 else size + i)
        indices = sorted(columns)
        slots = {k: i for i, k in enumerate(indices)}
        sub = []
        for pat, *tail in applicable:
            fields = [("wild",)] * len(indices)
            if pat[0] == "slice":
                for i, child in zip(pat[1].projections(), pat[2]):
                    if i is not None:
                        fields[slots[i if i >= 0 else size + i]] = child
            sub.append(fields + tail)
        yield size, indices, sub
