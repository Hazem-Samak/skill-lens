"""Ordered candidate lookup for repeated resolution (#38).

The resolver used to scan every entry in a discovery index on every call. This
module builds, once per search or frozen snapshot, an immutable name -> ordered
candidate buckets map. Entries are pre-indexed by every name they can possibly
answer to; the resolver still applies the agent's existing identity, ranking and
control checks to each bucket slot so public results and ordering do not change.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from skill_lens.core.discovery import DiscoveredEntry, RootHit

_GEMINI_REPLACED_NAME_CHARS = frozenset((":", "\\", "/", "<", ">", "*", "?", '"', "|"))


def gemini_skill_name(name: str) -> str:
    """Apply Gemini CLI's frontmatter-name sanitization to a lookup identity."""
    return "".join("-" if char in _GEMINI_REPLACED_NAME_CHARS else char for char in name)


def entrypoint_alias(path: str | Path, is_file: bool = False) -> str:
    """Return the filename stem (for files) or directory name for an entrypoint path."""
    p = Path(path)
    if is_file:
        return p.stem
    return p.name


@dataclass(frozen=True, slots=True)
class SearchedCandidateSlot:
    """One agent hit of one entry, pre-indexed under its possible lookup names."""

    entry: DiscoveredEntry
    agent_id: str
    hit: RootHit
    alias: str
    frontmatter_name: str | None

    def identity_names(self, identity_source: str, agent_id: str = "") -> set[str]:
        """Exact lookup names for this hit under an agent's identity policy."""
        if self.frontmatter_name is None:
            return {self.alias}
        if agent_id == "gemini":
            return {gemini_skill_name(self.frontmatter_name)}
        if identity_source == "frontmatter_name":
            return {self.frontmatter_name}
        if identity_source == "directory_name":
            return {self.alias}
        return {self.alias, self.frontmatter_name}


@dataclass(frozen=True, slots=True)
class UnsearchedCandidateSlot:
    """One entry not reached by an agent, pre-indexed under its possible names."""

    entry: DiscoveredEntry
    aliases: frozenset[str]
    frontmatter_name: str | None
    hit_agent_ids: frozenset[str]

    def matches(self, identity_source: str, name: str, agent_id: str = "") -> bool:
        """Whether ``name`` matches this entry for an agent identity policy."""
        if agent_id == "gemini" and self.frontmatter_name:
            return name == gemini_skill_name(self.frontmatter_name)
        if identity_source == "directory_name":
            return name in self.aliases
        if identity_source == "frontmatter_name":
            if self.frontmatter_name:
                return name == self.frontmatter_name
            return name in self.aliases
        return name in self.aliases or (
            self.frontmatter_name is not None and name == self.frontmatter_name
        )

    def supported_identities(self, identity_source: str, agent_id: str = "") -> set[str]:
        """The identity name set this agent's controls should evaluate."""
        if agent_id == "gemini" and self.frontmatter_name:
            return {gemini_skill_name(self.frontmatter_name)}
        if identity_source == "directory_name":
            return set(self.aliases)
        if identity_source == "frontmatter_name":
            if self.frontmatter_name:
                return {self.frontmatter_name}
            return set(self.aliases)
        identities = set(self.aliases)
        if self.frontmatter_name is not None:
            identities.add(self.frontmatter_name)
        return identities


CandidateSlot = SearchedCandidateSlot | UnsearchedCandidateSlot


@dataclass(frozen=True, slots=True)
class CandidateLookup:
    """Immutable ordered candidate buckets keyed by lookup name."""

    buckets: Mapping[str, tuple[CandidateSlot, ...]]

    def slots_for(self, name: str) -> tuple[CandidateSlot, ...]:
        """Return the ordered candidate slots that may match ``name``."""
        return self.buckets.get(name, ())


def build_candidate_lookup(entries: Iterable[DiscoveredEntry]) -> CandidateLookup:
    """Build an ordered, immutable candidate lookup for ``entries``.

    Every entry contributes its searched hit buckets (one per reaching agent and
    deduplicated entrypoint path, in first-hit order) and one unsearched slot.
    Slots are appended in entry order so lookup preserves the resolver's original
    outer-loop ordering; duplicate names per entry or hit are added only once.
    """
    buckets: dict[str, list[CandidateSlot]] = {}

    def add(name: str, slot: CandidateSlot) -> None:
        bucket = buckets.get(name)
        if bucket is None:
            buckets[name] = [slot]
        else:
            bucket.append(slot)

    for entry in entries:
        frontmatter_name = (
            entry.parse.frontmatter_name
            if entry.parse is not None and entry.parse.frontmatter_name
            else None
        )

        hits_by_agent: dict[str, list[RootHit]] = {}
        for hit in entry.hits:
            hits_by_agent.setdefault(hit.agent_id, []).append(hit)
        hit_agent_ids = frozenset(hits_by_agent)

        for agent_id, agent_hits in hits_by_agent.items():
            best: dict[str, RootHit] = {}
            for hit in agent_hits:
                path = hit.entrypoint_path
                current = best.get(path)
                if agent_id == "opencode":
                    hit_key = (hit.rank, hit.specificity)
                    current_key = (current.rank, current.specificity) if current else (-1, -1)
                else:
                    hit_key = (hit.rank, 0)
                    current_key = (current.rank, 0) if current else (-1, 0)
                if current is None or hit_key > current_key:
                    best[path] = hit
            for hit in best.values():
                alias = entrypoint_alias(hit.entrypoint_path, hit.is_file)
                slot = SearchedCandidateSlot(
                    entry=entry,
                    agent_id=agent_id,
                    hit=hit,
                    alias=alias,
                    frontmatter_name=frontmatter_name,
                )
                names = {alias}
                if frontmatter_name is not None:
                    names.add(frontmatter_name)
                    if agent_id == "gemini":
                        names.add(gemini_skill_name(frontmatter_name))
                for name in names:
                    add(name, slot)

        aliases = {entrypoint_alias(h.entrypoint_path, h.is_file) for h in entry.hits}
        if entry.entrypoint_paths:
            aliases.update(entrypoint_alias(p, entry.is_file) for p in entry.entrypoint_paths)
        aliases.add(entry.name)
        unsearched_slot = UnsearchedCandidateSlot(
            entry=entry,
            aliases=frozenset(aliases),
            frontmatter_name=frontmatter_name,
            hit_agent_ids=hit_agent_ids,
        )
        unsearched_names = set(aliases)
        if frontmatter_name is not None:
            unsearched_names.add(frontmatter_name)
            unsearched_names.add(gemini_skill_name(frontmatter_name))
        for name in unsearched_names:
            add(name, unsearched_slot)

    return CandidateLookup(
        buckets=MappingProxyType({name: tuple(slots) for name, slots in buckets.items()})
    )


__all__ = [
    "CandidateLookup",
    "CandidateSlot",
    "SearchedCandidateSlot",
    "UnsearchedCandidateSlot",
    "build_candidate_lookup",
    "entrypoint_alias",
    "gemini_skill_name",
]
