"""``skill-lens matrix``: one row per scan copy, one column per agent.

The engine is pure over one discovery pass and imports no Rich or Typer. Each
cell carries the actual resolution states and provenance for the physical copy,
using the same alias-aware lookup as ``search`` and ``why``.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from skill_lens.core.config import ResolvedAgentControls, resolve_agent_controls
from skill_lens.core.discovery import (
    DiscoveredEntry,
    DiscoveryIndex,
    DiscoveryReadCache,
    canonical_key,
    discover,
)
from skill_lens.core.lookup import CandidateLookup, build_candidate_lookup
from skill_lens.core.resolver import lookup_names_for_entry, resolve_skill
from skill_lens.core.scanner import ScanEntry, build_scan_report
from skill_lens.core.system import live_discovery
from skill_lens.models.matrix import MatrixCell, MatrixReport, MatrixRow, MatrixState
from skill_lens.models.resolution import CandidateResolution, ResolutionReport
from skill_lens.registry.loader import AgentDefinition, load_registry


def validate_matrix_agents(
    agent_ids: Iterable[str] | None,
    registry: dict[str, AgentDefinition],
) -> tuple[str, ...] | None:
    """Validate explicit columns and return them in registry order.

    ``None`` or an empty selection means auto-detect from the inventory.
    Unknown, empty or malformed ids raise before any discovery walk.
    """
    if agent_ids is None:
        return None
    supplied = list(agent_ids)
    if not supplied:
        return None
    known = ", ".join(sorted(registry))
    selected: set[str] = set()
    for agent_id in supplied:
        if not isinstance(agent_id, str) or not agent_id.strip():
            raise ValueError(f"--agent requires a non-empty agent id. Known agents: {known}")
        if agent_id not in registry:
            raise KeyError(f"unknown agent '{agent_id}'. Known agents: {known}")
        selected.add(agent_id)
    return tuple(agent_id for agent_id in registry if agent_id in selected)


def _matching_candidates(report: ResolutionReport, key: str) -> list[CandidateResolution]:
    """The resolution candidates for this exact copy, with entrypoint fallback."""
    matches = [c for c in report.candidates if c.installation.canonical_path == key]
    if not matches:
        matches = [c for c in report.candidates if c.installation.entrypoint_path == key]
    return matches


def _cell_for(
    row: ScanEntry,
    entry: DiscoveredEntry | None,
    agent: AgentDefinition,
    *,
    agents: dict[str, AgentDefinition],
    discovery: DiscoveryIndex,
    home: Path,
    cwd: Path,
    controls_cache: dict[str, ResolvedAgentControls],
    report_cache: dict[tuple[str, str], ResolutionReport],
    candidate_lookup: CandidateLookup,
) -> MatrixCell:
    if agent.id not in row.agents:
        return MatrixCell(agent=agent.id, reachable=False)
    controls = controls_cache.get(agent.id)
    if controls is None:
        controls = resolve_agent_controls(agent, home, cwd)
        controls_cache[agent.id] = controls
    names = lookup_names_for_entry(entry, agent) if entry is not None else ()
    if not names:
        names = (row.name,)
    proofs: list[MatrixState] = []
    seen: set[tuple[str, str, str, str]] = set()
    for name in sorted(set(names)):
        key = (agent.id, name)
        report = report_cache.get(key)
        if report is None:
            report = resolve_skill(
                name,
                agent.id,
                cwd,
                home,
                index=discovery,
                registry=agents,
                controls=controls,
                candidate_lookup=candidate_lookup,
            )
            report_cache[key] = report
        for candidate in _matching_candidates(report, row.canonical_path):
            proof = MatrixState(
                name=name,
                state=candidate.state.value,
                rule_id=candidate.rule_id,
                evidence=candidate.evidence.value,
            )
            proof_key = (proof.name, proof.state, proof.rule_id, proof.evidence)
            if proof_key not in seen:
                seen.add(proof_key)
                proofs.append(proof)
    return MatrixCell(agent=agent.id, reachable=bool(proofs), states=tuple(proofs))


def build_matrix_report(
    home: Path,
    cwd: Path,
    *,
    agent_ids: Iterable[str] | None = None,
    only_diverged: bool = False,
    index: DiscoveryIndex | None = None,
    registry: dict[str, AgentDefinition] | None = None,
) -> MatrixReport:
    """Build the matrix for every scan copy from one discovery pass."""
    agents = registry if registry is not None else load_registry()
    explicit = validate_matrix_agents(agent_ids, agents)
    discovery = (
        index if index is not None else discover(home, cwd, agents, read_cache=DiscoveryReadCache())
    )
    scan = build_scan_report(home, cwd, index=discovery, registry=agents)
    if explicit is not None:
        columns = explicit
    else:
        detected = set(scan.summary.detected_agents)
        columns = tuple(agent_id for agent_id in agents if agent_id in detected)

    entries = {canonical_key(entry): entry for entry in discovery.entries}
    candidate_lookup = build_candidate_lookup(discovery.entries)
    controls_cache: dict[str, ResolvedAgentControls] = {}
    report_cache: dict[tuple[str, str], ResolutionReport] = {}
    rows: list[MatrixRow] = []
    for scan_row in scan.skills:
        entry = entries.get(scan_row.canonical_path)
        cells: list[MatrixCell] = []
        for agent_id in columns:
            agent = agents[agent_id]
            cells.append(
                _cell_for(
                    scan_row,
                    entry,
                    agent,
                    agents=agents,
                    discovery=discovery,
                    home=home,
                    cwd=cwd,
                    controls_cache=controls_cache,
                    report_cache=report_cache,
                    candidate_lookup=candidate_lookup,
                )
            )
        row = MatrixRow(
            name=scan_row.name,
            scope=scan_row.scope,
            canonical_path=scan_row.canonical_path,
            parse_status=scan_row.parse_status,
            variant_label=scan_row.variant_label,
            cells=tuple(cells),
        )
        if not only_diverged or row.diverged:
            rows.append(row)

    return MatrixReport(
        home=str(home),
        cwd=str(cwd),
        agents=columns,
        rows=tuple(rows),
        only_diverged=only_diverged,
        unreadable=scan.unreadable,
    )


def run_matrix(
    cwd: Path | None = None,
    *,
    agent_ids: Iterable[str] | None = None,
    only_diverged: bool = False,
    registry: dict[str, AgentDefinition] | None = None,
) -> MatrixReport:
    """Live entry point used by the CLI: validate columns, then discover once."""
    agents = registry if registry is not None else load_registry()
    validate_matrix_agents(agent_ids, agents)
    discovery = live_discovery(cwd, agents, read_cache=DiscoveryReadCache())
    return build_matrix_report(
        Path(discovery.home),
        Path(discovery.cwd),
        agent_ids=agent_ids,
        only_diverged=only_diverged,
        index=discovery,
        registry=agents,
    )


__all__ = ["build_matrix_report", "run_matrix", "validate_matrix_agents"]
