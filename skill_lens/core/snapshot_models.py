"""Inert snapshot data structures for TUI session capture (Assignment C2).

Specification reference: FULL_SCREEN_TUI.md §21.2.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Literal

from skill_lens.core.discovery import DiscoveredEntry, UnreadableRoot, canonical_key
from skill_lens.core.lookup import CandidateLookup, build_candidate_lookup
from skill_lens.registry.loader import AgentDefinition

if TYPE_CHECKING:
    from skill_lens.core.config import ResolvedAgentControls
    from skill_lens.core.scanner import ScanReport
    from skill_lens.models.doctor import DoctorReport


@dataclass(frozen=True, slots=True)
class CapturedFile:
    """A captured file belonging to a skill installation."""

    relative_path: str
    data: bytes
    fingerprint: str


@dataclass(frozen=True, slots=True)
class CapturedInput:
    """Captured configuration or lockfile input."""

    path: str
    data: bytes | None
    error: Literal["missing", "unreadable"] | None


@dataclass(frozen=True, slots=True)
class FrozenDiscoveryIndex:
    """Tuple-backed frozen discovery index with derived read-only lookups."""

    home: str
    cwd: str
    entries: tuple[DiscoveredEntry, ...] = ()
    unreadable_roots: tuple[UnreadableRoot, ...] = ()
    _candidate_lookup: CandidateLookup = field(init=False, compare=False, repr=False)
    _entries_by_key: Mapping[str, DiscoveredEntry] = field(init=False, compare=False, repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_candidate_lookup", build_candidate_lookup(self.entries))
        entries_by_key: dict[str, DiscoveredEntry] = {}
        for entry in self.entries:
            entries_by_key.setdefault(canonical_key(entry), entry)
        object.__setattr__(self, "_entries_by_key", MappingProxyType(entries_by_key))

    @property
    def candidate_lookup(self) -> CandidateLookup:
        """Immutable ordered resolution buckets for the frozen entries."""
        return self._candidate_lookup

    @property
    def entries_by_key(self) -> Mapping[str, DiscoveredEntry]:
        """Canonical key -> first matching entry, without rescanning."""
        return self._entries_by_key

    def all_agents(self) -> set[str]:
        """Return the set of agent IDs reached by hits across all entries."""
        return {hit.agent_id for entry in self.entries for hit in entry.hits}


@dataclass(frozen=True, slots=True)
class SessionSnapshot:
    """An inert published capture of an entire inspection session."""

    generation: int
    home: Path
    cwd: Path
    registry: tuple[AgentDefinition, ...]
    index: FrozenDiscoveryIndex
    files: Mapping[str, tuple[CapturedFile, ...]]
    config_inputs: Mapping[str, CapturedInput]
    disabled_overrides: Mapping[str, frozenset[str]]
    display_paths: Mapping[str, str]
    same_locations: frozenset[tuple[str, str]]
    scan: ScanReport
    doctor: DoctorReport
    resolved_controls: Mapping[str, ResolvedAgentControls] = field(
        default_factory=lambda: MappingProxyType({})
    )
    _registry_by_id: Mapping[str, AgentDefinition] = field(init=False, compare=False, repr=False)

    def __post_init__(self) -> None:
        registry_by_id = {agent.id: agent for agent in self.registry}
        object.__setattr__(self, "_registry_by_id", MappingProxyType(registry_by_id))

    @property
    def registry_by_id(self) -> Mapping[str, AgentDefinition]:
        """Read-only agent ID -> definition map derived once per snapshot."""
        return self._registry_by_id


__all__ = [
    "CapturedFile",
    "CapturedInput",
    "FrozenDiscoveryIndex",
    "SessionSnapshot",
]
