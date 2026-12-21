"""Data contract for ``skill-lens matrix``: every agent's state for every copy."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from skill_lens.models.enums import Scope


@dataclass(frozen=True, slots=True)
class MatrixState:
    """One proof-backed state for a copy under one agent lookup name."""

    name: str
    state: str
    rule_id: str
    evidence: str

    def to_dict(self) -> dict[str, str]:
        return {
            "name": self.name,
            "state": self.state,
            "rule_id": self.rule_id,
            "evidence": self.evidence,
        }


@dataclass(frozen=True, slots=True)
class MatrixCell:
    """One agent's answer for one copy.

    ``reachable`` is explicit so a consumer never confuses "cannot reach this
    copy" with "has no state". Reachable copies keep every distinct state and
    its resolution proof; duplicate lookup aliases with the same proof are
    collapsed.
    """

    agent: str
    reachable: bool
    states: tuple[MatrixState, ...] = ()

    @property
    def distinct_states(self) -> tuple[str, ...]:
        seen: list[str] = []
        for item in self.states:
            if item.state not in seen:
                seen.append(item.state)
        return tuple(seen)

    @property
    def state_text(self) -> str:
        if not self.reachable:
            return "not reachable"
        return ", ".join(self.distinct_states) or "unknown"

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent": self.agent,
            "reachable": self.reachable,
            "state": None if not self.reachable else self.state_text,
            "states": [item.to_dict() for item in self.states],
        }


@dataclass(frozen=True, slots=True)
class MatrixRow:
    """One scan copy and its cells, ordered by the report's agent columns."""

    name: str
    scope: Scope
    canonical_path: str
    parse_status: str
    variant_label: str | None
    cells: tuple[MatrixCell, ...] = ()

    @property
    def diverged(self) -> bool:
        """At least two reachable agents have unequal sets of states."""
        state_sets = [
            frozenset(item.state for item in cell.states)
            for cell in self.cells
            if cell.reachable and cell.states
        ]
        return len(state_sets) >= 2 and len(set(state_sets)) > 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "scope": self.scope.value,
            "canonical_path": self.canonical_path,
            "parse_status": self.parse_status,
            "variant_label": self.variant_label,
            "cells": [cell.to_dict() for cell in self.cells],
        }


@dataclass(frozen=True, slots=True)
class MatrixReport:
    """Frozen matrix over one discovery pass."""

    home: str
    cwd: str
    agents: tuple[str, ...]
    rows: tuple[MatrixRow, ...] = ()
    only_diverged: bool = False
    unreadable: tuple[dict[str, str], ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "home": self.home,
            "cwd": self.cwd,
            "agents": list(self.agents),
            "only_diverged": self.only_diverged,
            "rows": [row.to_dict() for row in self.rows],
            "unreadable": list(self.unreadable),
        }


__all__ = ["MatrixCell", "MatrixReport", "MatrixRow", "MatrixState"]
