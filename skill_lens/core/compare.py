"""``skill-lens compare --agent A --agent B``: pairwise capability surface.

Pure function over one discovery pass. Both agents are read from the *same*
:class:`~skill_lens.core.discovery.DiscoveryIndex` so the comparison is
consistent: each name is resolved through the same resolver rules as ``why``,
so the comparison reflects the copy each agent actually loads. A skill counts
as shared when the active winners resolve to one canonical target with complete
verified content, or -- when they are separate files -- to identical bytes.
Names with genuinely different verified content are called out as divergences,
exactly the state where ``skill-lens diff`` is the follow-up command.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from skill_lens.core.config import (
    OPENCODE_BOUNDED_DISCLOSURE_NOTE,
    ResolvedAgentControls,
    resolve_agent_controls,
)
from skill_lens.core.discovery import DiscoveredEntry, DiscoveryIndex, discover
from skill_lens.core.lookup import build_candidate_lookup
from skill_lens.core.resolver import (
    lookup_names_for_entry,
    resolve_skill,
)
from skill_lens.core.snapshot_models import FrozenDiscoveryIndex
from skill_lens.core.system import live_discovery
from skill_lens.models.compare import CompareEntry, CompareReport
from skill_lens.models.enums import CompareRelation, HeadlineState
from skill_lens.models.resolution import CandidateResolution, ResolutionReport
from skill_lens.registry.loader import AgentDefinition, load_registry


def validate_compare_agents(
    agent_a: str,
    agent_b: str,
    agents: dict[str, AgentDefinition],
) -> tuple[AgentDefinition, AgentDefinition]:
    """Validate that two distinct known agents are requested.

    Validates both agent ids against the registry before any filesystem walk or
    computation. Raises KeyError with known agents for unknown ids, or ValueError
    when comparing a known agent with itself.
    """
    definition_a = _require(agent_a, agents)
    definition_b = _require(agent_b, agents)
    if agent_a == agent_b:
        raise ValueError(f"cannot compare agent '{agent_a}' with itself")
    return definition_a, definition_b


@dataclass(frozen=True, slots=True)
class _SideOutcome:
    """Effective availability and exclusion details for one agent/name pair."""

    winner: CandidateResolution | None
    uncertain_states: tuple[str, ...]
    excluded_states: tuple[str, ...]


def build_compare_report(
    agent_a: str,
    agent_b: str,
    home: Path,
    cwd: Path,
    index: DiscoveryIndex | FrozenDiscoveryIndex | None = None,
    registry: dict[str, AgentDefinition] | None = None,
    *,
    controls: Mapping[str, ResolvedAgentControls] | None = None,
) -> CompareReport:
    """Compare the skills two agents can reach, name by name.

    Raises ``KeyError`` for an unknown agent id -- the CLI turns that into
    exit code ``2``. ``agent_a`` decides which side of every entry the ``*_a``
    fields describe, so ``claude vs codex`` and ``codex vs claude`` are honest
    mirrors of one another, not re-judged.

    ``controls`` supplies already-resolved agent controls (keyword-only). When
    omitted, live comparisons resolve each selected agent's controls once; a
    frozen index uses neutral controls unless captured controls are supplied so
    it never consults live settings.
    """
    if isinstance(index, FrozenDiscoveryIndex) and registry is None:
        raise ValueError("registry must be supplied when index is a FrozenDiscoveryIndex")

    agents = registry if registry is not None else load_registry()
    definition_a, definition_b = validate_compare_agents(agent_a, agent_b, agents)

    discovery = index if index is not None else discover(home, cwd, agents)
    frozen = isinstance(discovery, FrozenDiscoveryIndex)
    discovery_home = Path(discovery.home)
    discovery_cwd = Path(discovery.cwd)

    control_a = _control_for_agent(
        agent_a,
        definition_a,
        discovery_home,
        discovery_cwd,
        frozen=frozen,
        supplied=controls,
    )
    control_b = _control_for_agent(
        agent_b,
        definition_b,
        discovery_home,
        discovery_cwd,
        frozen=frozen,
        supplied=controls,
    )

    candidate_lookup = (
        discovery.candidate_lookup
        if isinstance(discovery, FrozenDiscoveryIndex)
        else build_candidate_lookup(discovery.entries)
    )
    entry_by_path = _entry_path_map(discovery.entries)

    names: set[str] = set()
    for entry in discovery.entries:
        names.update(lookup_names_for_entry(entry, definition_a))
        names.update(lookup_names_for_entry(entry, definition_b))

    entries: list[CompareEntry] = []
    omitted_notes: list[str] = []
    excluded_notes: list[str] = []
    verified_diverged: list[str] = []
    unverifiable_shared: dict[str, list[str]] = {}
    unverifiable_diff: dict[str, list[str]] = {}

    for name in sorted(names):
        report_a = resolve_skill(
            name,
            agent_a,
            discovery_cwd,
            discovery_home,
            index=discovery,
            registry=agents,
            controls=control_a,
            candidate_lookup=candidate_lookup,
        )
        report_b = resolve_skill(
            name,
            agent_b,
            discovery_cwd,
            discovery_home,
            index=discovery,
            registry=agents,
            controls=control_b,
            candidate_lookup=candidate_lookup,
        )
        side_a = _side_outcome(report_a)
        side_b = _side_outcome(report_b)

        uncertain_parts = _state_parts(agent_a, side_a, agent_b, side_b)
        excluded_parts = _excluded_parts(agent_a, side_a, agent_b, side_b)
        if uncertain_parts:
            omitted_notes.append(
                f"name '{name}' was omitted from comparison because "
                f"{_format_state_parts(uncertain_parts)}; "
                f"{_why_followup(agent_id for agent_id, _states in uncertain_parts)}"
            )
        if excluded_parts:
            excluded_notes.append(
                f"name '{name}' is excluded for {_format_state_parts(excluded_parts)}: "
                f"no effective copy remains; "
                f"{_why_followup(agent_id for agent_id, _states in excluded_parts)}"
            )
        if uncertain_parts:
            continue

        winner_a = side_a.winner
        winner_b = side_b.winner
        if winner_a is not None and winner_b is not None:
            source_a = _entry_for_candidate(winner_a, entry_by_path)
            source_b = _entry_for_candidate(winner_b, entry_by_path)
            path_a = winner_a.installation.entrypoint_path
            path_b = winner_b.installation.entrypoint_path
            canonical_a = winner_a.installation.canonical_path
            canonical_b = winner_b.installation.canonical_path

            complete_a = source_a is not None and source_a.traversal_complete
            complete_b = source_b is not None and source_b.traversal_complete
            hash_a = source_a.content_hash if source_a is not None else None
            hash_b = source_b.content_hash if source_b is not None else None
            error_a = source_a.traversal_error if source_a is not None else None
            error_b = source_b.traversal_error if source_b is not None else None

            if canonical_a == canonical_b:
                if complete_a and complete_b and hash_a is not None and hash_b is not None:
                    relation = CompareRelation.SHARED
                else:
                    relation = CompareRelation.DIVERGED
                    reason = (
                        (not complete_a and error_a) or (not complete_b and error_b) or "denied"
                    )
                    unverifiable_shared.setdefault(reason, []).append(name)
            else:
                if complete_a and complete_b and hash_a is not None and hash_b is not None:
                    if hash_a == hash_b:
                        relation = CompareRelation.SHARED
                    else:
                        relation = CompareRelation.DIVERGED
                        verified_diverged.append(name)
                else:
                    relation = CompareRelation.DIVERGED
                    reason = (
                        (not complete_a and error_a) or (not complete_b and error_b) or "denied"
                    )
                    unverifiable_diff.setdefault(reason, []).append(name)

            entries.append(
                CompareEntry(
                    name=name,
                    relation=relation,
                    path_a=path_a,
                    path_b=path_b,
                    canonical_a=canonical_a,
                    canonical_b=canonical_b,
                )
            )
        elif winner_a is not None:
            entries.append(
                CompareEntry(
                    name=name,
                    relation=CompareRelation.ONLY_A,
                    path_a=winner_a.installation.entrypoint_path,
                    path_b=None,
                    canonical_a=winner_a.installation.canonical_path,
                    canonical_b=None,
                )
            )
        elif winner_b is not None:
            entries.append(
                CompareEntry(
                    name=name,
                    relation=CompareRelation.ONLY_B,
                    path_a=None,
                    path_b=winner_b.installation.entrypoint_path,
                    canonical_a=None,
                    canonical_b=winner_b.installation.canonical_path,
                )
            )

    notes: list[str] = []
    if verified_diverged:
        joined = ", ".join(f"'{name}'" for name in verified_diverged)
        notes.append(
            f"names where {agent_a} and {agent_b} read different copies: {joined}. "
            "Run 'skill-lens diff <name>' to see the text differences."
        )

    for reason, names_for_reason in sorted(unverifiable_shared.items()):
        joined = ", ".join(f"'{name}'" for name in names_for_reason)
        notes.append(
            f"names where {agent_a} and {agent_b} share a canonical copy "
            f"but content is unreadable or unverifiable ({reason}): {joined}."
        )

    for reason, names_for_reason in sorted(unverifiable_diff.items()):
        joined = ", ".join(f"'{name}'" for name in names_for_reason)
        notes.append(f"names where content is unreadable or unverifiable ({reason}): {joined}.")

    notes.extend(omitted_notes)
    notes.extend(excluded_notes)
    notes.extend(_control_warning_notes(agent_a, definition_a, control_a, discovery_home))
    notes.extend(_control_warning_notes(agent_b, definition_b, control_b, discovery_home))

    return CompareReport(
        agent_a=agent_a,
        agent_b=agent_b,
        agent_a_name=definition_a.name,
        agent_b_name=definition_b.name,
        home=str(home),
        cwd=str(cwd),
        entries=tuple(entries),
        notes=tuple(notes),
    )


def _require(agent_id: str, agents: dict[str, AgentDefinition]) -> AgentDefinition:
    """Fetch one definition or raise the CLI-friendly ``KeyError``."""
    definition = agents.get(agent_id)
    if definition is None:
        known = ", ".join(sorted(agents))
        raise KeyError(f"unknown agent '{agent_id}'. Known agents: {known}")
    return definition


def _control_for_agent(
    agent_id: str,
    definition: AgentDefinition,
    home: Path,
    cwd: Path,
    *,
    frozen: bool,
    supplied: Mapping[str, ResolvedAgentControls] | None,
) -> ResolvedAgentControls:
    """Resolve one agent's controls once, or use supplied/neutral controls."""
    if supplied is not None:
        control = supplied.get(agent_id)
        if control is not None:
            return control
        return ResolvedAgentControls(agent_id=agent_id)
    if frozen:
        return ResolvedAgentControls(agent_id=agent_id)
    return resolve_agent_controls(definition, home, cwd)


def _control_warning_notes(
    agent_id: str,
    definition: AgentDefinition,
    control: ResolvedAgentControls,
    home: Path,
) -> list[str]:
    """Surface path-free configuration warnings once per selected agent."""
    warnings: list[str] = []
    seen: set[str] = set()
    for error in control.errors:
        label = error.split(": ", 1)[0]
        if label not in seen:
            seen.add(label)
            warnings.append(label)
    if not warnings:
        home_text = str(home)
        for note in control.notes:
            if note == OPENCODE_BOUNDED_DISCLOSURE_NOTE:
                continue
            path_free = note.replace(home_text, "~") if home_text else note
            if path_free not in seen:
                seen.add(path_free)
                warnings.append(path_free)
    if not warnings:
        return []
    return [f"{definition.name} ({agent_id}) configuration warning: {'; '.join(warnings)}"]


def _entry_path_map(entries: Iterable[DiscoveredEntry]) -> dict[str, DiscoveredEntry]:
    """Map every actual entrypoint and canonical path to its source entry once."""
    by_path: dict[str, DiscoveredEntry] = {}
    for entry in entries:
        paths = [entry.entrypoint_path, *entry.entrypoint_paths]
        paths.extend(hit.entrypoint_path for hit in entry.hits)
        if entry.canonical_path:
            paths.append(entry.canonical_path)
        for path in paths:
            if path:
                by_path.setdefault(path, entry)
    return by_path


def _entry_for_candidate(
    candidate: CandidateResolution,
    entry_by_path: Mapping[str, DiscoveredEntry],
) -> DiscoveredEntry | None:
    """Map a resolver winner back to its source entry by actual path."""
    installation = candidate.installation
    entry = entry_by_path.get(installation.entrypoint_path)
    if entry is None:
        entry = entry_by_path.get(installation.canonical_path)
    return entry


def _side_outcome(report: ResolutionReport) -> _SideOutcome:
    """Summarize one resolution without selecting a winner for uncertain states."""
    states = {candidate.state for candidate in report.candidates}
    uncertain: set[str] = set()
    if report.headline in (HeadlineState.AMBIGUOUS, HeadlineState.COEXISTS):
        uncertain.add(report.headline.value)
    if HeadlineState.AMBIGUOUS in states:
        uncertain.add(HeadlineState.AMBIGUOUS.value)
    if HeadlineState.COEXISTS in states:
        uncertain.add(HeadlineState.COEXISTS.value)

    if uncertain:
        return _SideOutcome(
            winner=None,
            uncertain_states=tuple(sorted(uncertain)),
            excluded_states=(),
        )

    winner: CandidateResolution | None = None
    for candidate in report.candidates:
        if candidate.state is HeadlineState.ACTIVE:
            winner = candidate
            break

    excluded: set[str] = set()
    if winner is None:
        if HeadlineState.DISABLED in states:
            excluded.add(HeadlineState.DISABLED.value)
        if HeadlineState.INVALID in states:
            excluded.add(HeadlineState.INVALID.value)
    return _SideOutcome(
        winner=winner,
        uncertain_states=(),
        excluded_states=tuple(sorted(excluded)),
    )


def _state_parts(
    agent_a: str,
    outcome_a: _SideOutcome,
    agent_b: str,
    outcome_b: _SideOutcome,
) -> list[tuple[str, tuple[str, ...]]]:
    parts: list[tuple[str, tuple[str, ...]]] = []
    if outcome_a.uncertain_states:
        parts.append((agent_a, outcome_a.uncertain_states))
    if outcome_b.uncertain_states:
        parts.append((agent_b, outcome_b.uncertain_states))
    return parts


def _excluded_parts(
    agent_a: str,
    outcome_a: _SideOutcome,
    agent_b: str,
    outcome_b: _SideOutcome,
) -> list[tuple[str, tuple[str, ...]]]:
    parts: list[tuple[str, tuple[str, ...]]] = []
    if outcome_a.winner is None and outcome_a.excluded_states:
        parts.append((agent_a, outcome_a.excluded_states))
    if outcome_b.winner is None and outcome_b.excluded_states:
        parts.append((agent_b, outcome_b.excluded_states))
    return parts


def _format_state_parts(parts: list[tuple[str, tuple[str, ...]]]) -> str:
    return "; ".join(f"{agent_id} ({', '.join(states)})" for agent_id, states in parts)


def _why_followup(agent_ids: Iterable[str]) -> str:
    commands = " or ".join(f"'skill-lens why <name> --agent {agent_id}'" for agent_id in agent_ids)
    return f"run {commands} to inspect it."


def run_compare(
    agent_a: str,
    agent_b: str,
    cwd: Path | None = None,
    *,
    index: DiscoveryIndex | FrozenDiscoveryIndex | None = None,
    registry: dict[str, AgentDefinition] | None = None,
    controls: Mapping[str, ResolvedAgentControls] | None = None,
) -> CompareReport:
    """Compare two agents against the live machine (used by the CLI).

    Agent ids are validated *before* the filesystem walk, so a typo costs an
    error message, not a crawl. The loaded registry is handed down, too.
    """
    if isinstance(index, FrozenDiscoveryIndex) and registry is None:
        raise ValueError("registry must be supplied when index is a FrozenDiscoveryIndex")

    agents = registry if registry is not None else load_registry()
    validate_compare_agents(agent_a, agent_b, agents)
    chosen_index = index if index is not None else live_discovery(cwd, agents)
    return build_compare_report(
        agent_a,
        agent_b,
        Path(chosen_index.home),
        Path(chosen_index.cwd),
        index=chosen_index,
        registry=agents,
        controls=controls,
    )
