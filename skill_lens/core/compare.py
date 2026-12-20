"""``skill-lens compare --agent A --agent B``: pairwise capability surface.

Pure function over one discovery pass. Both agents are read from the *same*
:class:`~skill_lens.core.discovery.DiscoveryIndex` so the comparison is
consistent: a skill counts as shared when the two entrypoints resolve to one
canonical target with complete verified content, or -- when they are separate
files -- to identical bytes. Names that exist in both agents with genuinely
different content are called out as divergences, exactly the state where
``skill-lens diff`` is the follow-up command.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from skill_lens.core.config import (
    ResolvedAgentControls,
    resolve_agent_controls,
)
from skill_lens.core.discovery import DiscoveredEntry, DiscoveryIndex, discover
from skill_lens.core.lookup import CandidateLookup, build_candidate_lookup
from skill_lens.core.resolver import lookup_names_for_entry, resolve_skill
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
class _SideResult:
    """The effective result of one agent for one diff-friendly query name."""

    active: CandidateResolution | None = None
    entry: DiscoveredEntry | None = None
    conflict: HeadlineState | None = None
    excluded: tuple[HeadlineState, ...] = ()


def _require(agent_id: str, agents: dict[str, AgentDefinition]) -> AgentDefinition:
    """Fetch one definition or raise the CLI-friendly ``KeyError``."""
    definition = agents.get(agent_id)
    if definition is None:
        known = ", ".join(sorted(agents))
        raise KeyError(f"unknown agent '{agent_id}'. Known agents: {known}")
    return definition


def _source_entry(
    candidate_lookup: CandidateLookup,
    name: str,
    candidate: CandidateResolution,
) -> DiscoveredEntry | None:
    """Match the resolving installation to its exact discovery entry via lookup slots."""
    installation = candidate.installation
    for slot in candidate_lookup.slots_for(name):
        entry = slot.entry
        key = entry.canonical_path or entry.entrypoint_path
        if key != installation.canonical_path:
            continue
        paths = {
            entry.entrypoint_path,
            *entry.entrypoint_paths,
            *(hit.entrypoint_path for hit in entry.hits),
        }
        if installation.entrypoint_path in paths:
            return entry
    return None


def _side_result(
    report: ResolutionReport,
    candidate_lookup: CandidateLookup,
    name: str,
) -> _SideResult:
    if not report.found:
        return _SideResult()
    conflicts = [
        candidate.state
        for candidate in report.candidates
        if candidate.state in (HeadlineState.AMBIGUOUS, HeadlineState.COEXISTS)
    ]
    if report.headline in (HeadlineState.AMBIGUOUS, HeadlineState.COEXISTS) or conflicts:
        state = (
            report.headline
            if report.headline in (HeadlineState.AMBIGUOUS, HeadlineState.COEXISTS)
            else conflicts[0]
        )
        return _SideResult(conflict=state)
    active = [
        candidate for candidate in report.candidates if candidate.state is HeadlineState.ACTIVE
    ]
    if len(active) == 1:
        return _SideResult(
            active=active[0],
            entry=_source_entry(candidate_lookup, name, active[0]),
        )
    if len(active) > 1:
        return _SideResult(conflict=HeadlineState.AMBIGUOUS)
    excluded: list[HeadlineState] = []
    for candidate in report.candidates:
        if (
            candidate.state in (HeadlineState.DISABLED, HeadlineState.INVALID)
            and candidate.state not in excluded
        ):
            excluded.append(candidate.state)
    return _SideResult(excluded=tuple(excluded))


def _verified_content(entry: DiscoveredEntry | None) -> bool:
    return entry is not None and entry.traversal_complete and entry.content_hash is not None


_SHELL_SAFE_SKILL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z")


def _why_suggestion(agent_id: str, name: str) -> str:
    if _SHELL_SAFE_SKILL_NAME.fullmatch(name):
        command = f"skill-lens why {name} --agent {agent_id}"
        return f"Run '{command}' to inspect it."
    command = f'skill-lens why "<name>" --agent {agent_id}'
    return f"Run '{command}' to inspect it (replace <name> with the skill name)."


def _conflict_note(
    agent_id: str,
    agent_name: str,
    name: str,
    state: HeadlineState,
) -> str:
    return (
        f"{agent_name} ({agent_id}) has skill '{name}' in state '{state.value}'; "
        f"excluded from comparison counts. {_why_suggestion(agent_id, name)}"
    )


def _exclusion_note(
    agent_id: str,
    agent_name: str,
    name: str,
    states: tuple[HeadlineState, ...],
) -> str:
    shown = ", ".join(state.value for state in states)
    return (
        f"Excluded from comparison for {agent_name} ({agent_id}): skill '{name}' is {shown}. "
        f"{_why_suggestion(agent_id, name)}"
    )


def _controls_error_note(
    agent_id: str,
    agent_name: str,
    controls: ResolvedAgentControls | None,
) -> str | None:
    if controls is None or not controls.errors:
        return None
    labels: list[str] = []
    for error in controls.errors:
        label = error.split(":", 1)[0].strip() or "Configuration error"
        if label not in labels:
            labels.append(label)
    return f"Configuration errors for {agent_name} ({agent_id}): {'; '.join(labels)}"


def build_compare_report(
    agent_a: str,
    agent_b: str,
    home: Path,
    cwd: Path,
    index: DiscoveryIndex | FrozenDiscoveryIndex | None = None,
    registry: dict[str, AgentDefinition] | None = None,
    *,
    controls: Mapping[str, ResolvedAgentControls] | None = None,
    disabled_overrides: Mapping[str, frozenset[str]] | None = None,
    display_paths: Mapping[str, str] | None = None,
) -> CompareReport:
    """Compare the skills two agents can reach, name by name.

    Raises ``KeyError`` for an unknown agent id -- the CLI turns that into
    exit code ``2``. ``agent_a`` decides which side of every entry the ``*_a``
    fields describe, so ``claude vs codex`` and ``codex vs claude`` are honest
    mirrors of one another, not re-judged.
    """
    if isinstance(index, FrozenDiscoveryIndex) and registry is None:
        raise ValueError("registry must be supplied when index is a FrozenDiscoveryIndex")

    agents = registry if registry is not None else load_registry()
    definition_a, definition_b = validate_compare_agents(agent_a, agent_b, agents)

    discovery = index if index is not None else discover(home, cwd, agents)
    frozen = isinstance(discovery, FrozenDiscoveryIndex)
    candidate_lookup = (
        discovery.candidate_lookup
        if isinstance(discovery, FrozenDiscoveryIndex)
        else build_candidate_lookup(discovery.entries)
    )
    effective_home = Path(discovery.home)
    effective_cwd = Path(discovery.cwd)

    def side_controls(
        agent_id: str,
        definition: AgentDefinition,
    ) -> tuple[ResolvedAgentControls | None, frozenset[str] | None]:
        captured = controls.get(agent_id) if controls is not None else None
        if captured is not None:
            return captured, None
        if disabled_overrides is not None:
            return None, disabled_overrides.get(agent_id, frozenset())
        if frozen:
            return None, frozenset()
        return resolve_agent_controls(definition, effective_home, effective_cwd), None

    controls_a, overrides_a = side_controls(agent_a, definition_a)
    controls_b, overrides_b = side_controls(agent_b, definition_b)

    names_by_agent: dict[str, set[str]] = {agent_a: set(), agent_b: set()}
    for entry in discovery.entries:
        for agent_id, definition in ((agent_a, definition_a), (agent_b, definition_b)):
            names = lookup_names_for_entry(entry, definition)
            if names:
                names_by_agent[agent_id].update(names)

    entries: list[CompareEntry] = []
    verified_diverged: list[str] = []
    unverifiable_shared: dict[str, list[str]] = {}
    unverifiable_diff: dict[str, list[str]] = {}
    conflict_notes: list[str] = []
    exclusion_notes: list[str] = []

    all_names = sorted(names_by_agent[agent_a] | names_by_agent[agent_b])
    for name in all_names:
        report_a = resolve_skill(
            name,
            agent_a,
            effective_cwd,
            effective_home,
            index=discovery,
            registry=agents,
            controls=controls_a,
            disabled_overrides=overrides_a if controls_a is None else None,
            display_paths=display_paths,
            candidate_lookup=candidate_lookup,
        )
        report_b = resolve_skill(
            name,
            agent_b,
            effective_cwd,
            effective_home,
            index=discovery,
            registry=agents,
            controls=controls_b,
            disabled_overrides=overrides_b if controls_b is None else None,
            display_paths=display_paths,
            candidate_lookup=candidate_lookup,
        )
        side_a = _side_result(report_a, candidate_lookup, name)
        side_b = _side_result(report_b, candidate_lookup, name)

        if side_a.active is None and side_a.excluded:
            exclusion_notes.append(
                _exclusion_note(agent_a, definition_a.name, name, side_a.excluded)
            )
        if side_b.active is None and side_b.excluded:
            exclusion_notes.append(
                _exclusion_note(agent_b, definition_b.name, name, side_b.excluded)
            )

        if side_a.conflict is not None or side_b.conflict is not None:
            if side_a.conflict is not None:
                conflict_notes.append(
                    _conflict_note(agent_a, definition_a.name, name, side_a.conflict)
                )
            if side_b.conflict is not None:
                conflict_notes.append(
                    _conflict_note(agent_b, definition_b.name, name, side_b.conflict)
                )
            continue

        if side_a.active is not None and side_b.active is not None:
            installation_a = side_a.active.installation
            installation_b = side_b.active.installation
            verified_a = _verified_content(side_a.entry)
            verified_b = _verified_content(side_b.entry)
            if verified_a and verified_b:
                assert side_a.entry is not None and side_b.entry is not None
                if side_a.entry.content_hash == side_b.entry.content_hash:
                    relation = CompareRelation.SHARED
                else:
                    relation = CompareRelation.DIVERGED
                    verified_diverged.append(name)
            else:
                relation = CompareRelation.DIVERGED
                if installation_a.canonical_path == installation_b.canonical_path:
                    reason = (
                        (side_a.entry.traversal_error if side_a.entry else None)
                        or (side_b.entry.traversal_error if side_b.entry else None)
                        or "denied"
                    )
                    unverifiable_shared.setdefault(reason, []).append(name)
                else:
                    reason = (
                        (
                            side_a.entry.traversal_error
                            if side_a.entry is not None and not side_a.entry.traversal_complete
                            else None
                        )
                        or (
                            side_b.entry.traversal_error
                            if side_b.entry is not None and not side_b.entry.traversal_complete
                            else None
                        )
                        or "denied"
                    )
                    unverifiable_diff.setdefault(reason, []).append(name)
            entries.append(
                CompareEntry(
                    name=name,
                    relation=relation,
                    path_a=installation_a.entrypoint_path,
                    path_b=installation_b.entrypoint_path,
                    canonical_a=installation_a.canonical_path,
                    canonical_b=installation_b.canonical_path,
                )
            )
        elif side_a.active is not None:
            installation_a = side_a.active.installation
            entries.append(
                CompareEntry(
                    name=name,
                    relation=CompareRelation.ONLY_A,
                    path_a=installation_a.entrypoint_path,
                    path_b=None,
                    canonical_a=installation_a.canonical_path,
                    canonical_b=None,
                )
            )
        elif side_b.active is not None:
            installation_b = side_b.active.installation
            entries.append(
                CompareEntry(
                    name=name,
                    relation=CompareRelation.ONLY_B,
                    path_a=None,
                    path_b=installation_b.entrypoint_path,
                    canonical_a=None,
                    canonical_b=installation_b.canonical_path,
                )
            )

    notes: list[str] = []
    if verified_diverged:
        joined = ", ".join(f"'{name}'" for name in verified_diverged)
        notes.append(
            f"names where {agent_a} and {agent_b} read different copies: {joined}. "
            "Run 'skill-lens diff <name>' to see the text differences."
        )
    for reason, reason_names in sorted(unverifiable_shared.items()):
        joined = ", ".join(f"'{name}'" for name in reason_names)
        notes.append(
            f"names where {agent_a} and {agent_b} share a canonical copy "
            f"but content is unreadable or unverifiable ({reason}): {joined}."
        )
    for reason, reason_names in sorted(unverifiable_diff.items()):
        joined = ", ".join(f"'{name}'" for name in reason_names)
        notes.append(f"names where content is unreadable or unverifiable ({reason}): {joined}.")
    notes.extend(conflict_notes)
    notes.extend(exclusion_notes)
    for agent_id, definition, used_controls in (
        (agent_a, definition_a, controls_a),
        (agent_b, definition_b, controls_b),
    ):
        error_note = _controls_error_note(agent_id, definition.name, used_controls)
        if error_note is not None:
            notes.append(error_note)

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


def run_compare(
    agent_a: str,
    agent_b: str,
    cwd: Path | None = None,
    *,
    index: DiscoveryIndex | FrozenDiscoveryIndex | None = None,
    registry: dict[str, AgentDefinition] | None = None,
    controls: Mapping[str, ResolvedAgentControls] | None = None,
    disabled_overrides: Mapping[str, frozenset[str]] | None = None,
    display_paths: Mapping[str, str] | None = None,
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
        disabled_overrides=disabled_overrides,
        display_paths=display_paths,
    )
