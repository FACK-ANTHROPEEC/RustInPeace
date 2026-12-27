"""Ownership facts at structured control-flow edges.

Binding identity matters: shadowing a name must not update the old binding.
Type inference and lint usage accumulate over the whole function, whereas
initialization, moves and outstanding loans depend on the path taken.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .checker_types import Borrow, Var
from .places import JumpTargets


@dataclass(frozen=True)
class Facts:
    initialized: bool
    assigned: bool
    moved: bool
    moved_at: object
    partial: dict

    @classmethod
    def read(cls, var):
        return cls(var.initialized, var.assigned, var.moved, var.moved_at, var.partial.copy())

    def apply(self, var):
        var.initialized = self.initialized
        var.assigned = self.assigned
        var.moved = self.moved
        var.moved_at = self.moved_at
        var.partial = self.partial.copy()

    def join(self, other):
        # Reads need initialization on every incoming edge. An immutable
        # assignment is legal only if *no* incoming edge already assigned.
        return Facts(self.initialized and other.initialized,
                     self.assigned or other.assigned,
                     self.moved or other.moved,
                     self.moved_at if self.moved else other.moved_at,
                     {**other.partial, **self.partial})


@dataclass
class FlowState:
    bindings: dict[int, tuple[dict, str, Var]]
    facts: dict[int, Facts]
    loans: tuple[Borrow, ...]

    @classmethod
    def capture(cls, scopes, loans):
        bindings = {id(var): (scope, name, var)
                    for scope in scopes for name, var in scope.items()}
        return cls(bindings, {key: Facts.read(v) for key, (_, _, v) in bindings.items()},
                   tuple(loans))

    def __iter__(self):
        # The checker also exposes a four-column move report to callers.
        for key, (scope, name, _) in self.bindings.items():
            yield scope, name, self.facts[key].moved, self.facts[key].moved_at

    def restore(self, checker):
        for key, (_, _, var) in self.bindings.items():
            self.facts[key].apply(var)
        checker.borrows = list(self.loans)

    def join(self, *incoming):
        """Merge reachable predecessors, excluding bindings local to a branch."""
        if not incoming:
            return self
        facts = {}
        loans = []
        for state in incoming:
            for key in self.bindings:
                value = state.facts.get(key, self.facts[key])
                facts[key] = facts[key].join(value) if key in facts else value
            for loan in state.loans:
                # Body-local identities are fresh on every visit. Project
                # incoming loans to owners and holders visible at this join.
                if loan not in self.loans:
                    if loan.owner_id is not None and loan.owner_id not in self.bindings:
                        continue
                    if loan.holder_id is not None and loan.holder_id not in self.bindings:
                        continue
                if loan not in loans:
                    loans.append(loan)
        return FlowState(self.bindings, facts, tuple(loans))


@dataclass
class LoopFrame:
    """Only back edges participate in the next iteration, only exits in the next statement."""
    kind: str
    entry: FlowState
    hint: str | None = None
    break_type: str | None = None
    exits: list[FlowState] = field(default_factory=list)
    backedges: list[FlowState] = field(default_factory=list)
    depth: int = 0
    break_loans: list[Borrow] = field(default_factory=list)
    targets: JumpTargets | None = None
    outer_ids: dict = field(default_factory=dict)

    def live_targets(self, lookup):
        """Identify any entry binding hidden by the current lexical scope."""
        if self.targets is None:
            return JumpTargets(set(), set())
        hidden = {name: key for name, key in self.outer_ids.items()
                  if id(lookup(name)) != key}
        return self.targets.renamed(hidden)
