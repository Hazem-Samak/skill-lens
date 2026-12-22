"""Inventory a discovery pass into a stable, JSON-serializable catalog.

``scan`` is the inventory view: it groups a symlink farm into one canonical
library with N entrypoints, separates user / project / system / plugin scopes,
and reports which agents can reach each skill.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path, PosixPath
from typing import Any

from skill_lens.core.advisory import extract_declarations
from skill_lens.core.discovery import (
    SCOPE_SPECIFICITY,
    DiscoveredEntry,
    DiscoveryIndex,
    RootHit,
    discover,
    entry_scope,
    labels_for_entries,
)
from skill_lens.core.health import HealthCondition, classify_entry_health
from skill_lens.core.oscompat import is_link
from skill_lens.models.enums import Scope, Severity
from skill_lens.registry.loader import AgentDefinition, load_registry

_SCOPE_ORDER = SCOPE_SPECIFICITY
_VALID_SCOPES = ", ".join(scope.value for scope in Scope)


@dataclass(frozen=True, slots=True)
class ScanEntry:
    """One row of the scan inventory."""

    name: str
    scope: Scope
    canonical_path: str
    parse_status: str
    agents: tuple[str, ...]
    entrypoint_count: int
    is_symlink: bool
    content_hash: str | None
    description: str | None = None
    variant_label: str | None = None
    traversal_complete: bool = True
    error_reason: str | None = None
    condition: HealthCondition = field(
        default_factory=lambda: HealthCondition("ok", None, True, None, "")
    )
    runnable_files: tuple[str, ...] = ()
    declarations: dict[str, Any] = field(default_factory=lambda: extract_declarations({}))

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "scope": self.scope.value,
            "canonical_path": self.canonical_path,
            "parse_status": self.parse_status,
            "agents": list(self.agents),
            "entrypoint_count": self.entrypoint_count,
            "is_symlink": self.is_symlink,
            "content_hash": self.content_hash,
            "description": self.description,
            "variant_label": self.variant_label,
            "traversal_complete": self.traversal_complete,
            "error_reason": self.error_reason,
            "health_status": self.condition.code,
            "runnable_files": list(self.runnable_files),
            "declarations": self.declarations,
        }


@dataclass(frozen=True, slots=True)
class ScanSummary:
    """Aggregate counts plus the per-scope skill totals."""

    detected_agents: tuple[str, ...]
    user_skills: int
    project_skills: int
    system_skills: int
    plugin_skills: int
    #: Size of the **canonical library** -- the shared, user-scoped skills the
    #: symlink farms point at. This is the user-scope count only: plugin and
    #: system skills are indexed separately and must never inflate it (spec
    #: section 4). The grand total is :attr:`total_skills`.
    canonical_skill_count: int
    symlink_entrypoints: int

    @property
    def total_skills(self) -> int:
        return self.user_skills + self.project_skills + self.system_skills + self.plugin_skills

    def to_dict(self) -> dict[str, Any]:
        return {
            "detected_agents": list(self.detected_agents),
            "user_skills": self.user_skills,
            "project_skills": self.project_skills,
            "system_skills": self.system_skills,
            "plugin_skills": self.plugin_skills,
            "canonical_skill_count": self.canonical_skill_count,
            "symlink_entrypoints": self.symlink_entrypoints,
            "total_skills": self.total_skills,
        }


@dataclass(frozen=True, slots=True)
class ScanReport:
    """The complete result of a scan."""

    home: str
    cwd: str
    summary: ScanSummary
    skills: tuple[ScanEntry, ...]
    unreadable: tuple[dict[str, str], ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "home": self.home,
            "cwd": self.cwd,
            "summary": self.summary.to_dict(),
            "skills": [skill.to_dict() for skill in self.skills],
            "unreadable": list(self.unreadable),
        }


def scan_severities(report: ScanReport) -> tuple[Severity, ...]:
    """Every health problem visible in a scan report, as severities.

    Pure: takes a finished report, returns the severities. This is what lets
    ``scan --fail-on`` gate a pipeline without ``cli.py`` re-deriving the rules.

    A skill that parsed cleanly contributes nothing. An unreadable *root* is a
    warning even though no entry can be produced for it, because the absence of
    skills in a blocked directory is itself the finding.
    """
    severities: list[Severity] = []
    for skill in report.skills:
        if skill.condition.severity is not None:
            severities.append(skill.condition.severity)
    severities.extend(Severity.WARNING for _ in report.unreadable)
    return tuple(severities)


def _agents_of(entry: DiscoveredEntry) -> tuple[str, ...]:
    return tuple(sorted({hit.agent_id for hit in entry.hits}))


def _is_shared_alias_hit(registry: dict[str, AgentDefinition], hit: RootHit) -> bool:
    """True when a root is a generic shared alias rather than agent-specific evidence.

    A skill reached only through ``.agents/skills`` proves the directory exists,
    not that a particular client is installed. Such roots still contribute to
    the row's reachable agents, but they must not put the agent in
    ``summary.detected_agents``.
    """
    agent = registry.get(hit.agent_id)
    root = agent.root_by_id(hit.root_id) if agent is not None else None
    return bool(root is not None and root.shared_alias)


def validate_scan_filters(
    agents: Iterable[str] | None,
    scopes: Iterable[str | Scope] | None,
    registry: dict[str, AgentDefinition],
) -> tuple[frozenset[str], frozenset[Scope]]:
    """Validate and normalise scan filters before any discovery walk.

    Repeated values form a union; duplicates collapse. Unknown, empty or
    malformed values raise before discovery so the CLI can reject them with
    exit code 2 and no partial output.
    """
    selected_agents: set[str] = set()
    known = ", ".join(sorted(registry))
    for agent_id in agents or ():
        if not agent_id.strip():
            raise ValueError(f"--agent requires a non-empty agent id. Known agents: {known}")
        if agent_id not in registry:
            raise KeyError(f"unknown agent '{agent_id}'. Known agents: {known}")
        selected_agents.add(agent_id)

    selected_scopes: set[Scope] = set()
    for scope_value in scopes or ():
        if isinstance(scope_value, Scope):
            selected_scopes.add(scope_value)
            continue
        if not scope_value.strip():
            raise ValueError(f"--scope requires a non-empty scope. Valid scopes: {_VALID_SCOPES}.")
        try:
            selected_scopes.add(Scope(scope_value))
        except ValueError:
            raise ValueError(
                f"unknown scope '{scope_value}'. Valid scopes: {_VALID_SCOPES}."
            ) from None
    return frozenset(selected_agents), frozenset(selected_scopes)


def _same_posix_parent(parent: Path, candidates: list[Path]) -> bool:
    """Confirm a POSIX parent casefold collision names one directory.

    Only called after a lexical miss with an identical filename and a parent
    that collides after casefolding, so ordinary paths never pay for a stat.
    OSError (missing or unreadable parent) means unconfirmed, not a crash.
    """
    for candidate in candidates:
        try:
            if parent.samefile(candidate):
                return True
        except OSError:
            continue
    return False


def _selected_entrypoint_paths(
    entry: DiscoveredEntry, selected_hits: list[RootHit]
) -> tuple[str, ...]:
    """Unique entrypoint paths reached by the selected agents, in hit order.

    Deduplicates first with native lexical ``Path`` equality, never by resolving
    aliases: Windows treats case and separator variants of one path as equal.
    On POSIX a case-insensitive volume can still present one directory entry
    under two parent spellings; when the parent collides after casefolding and
    the filename is identical, ``Path.samefile`` on the parent confirms they
    are one entry. The final link is never followed or compared. The first
    spelling seen is retained for display.
    """
    seen: set[Path] = set()
    posix_parents: dict[tuple[str, str], list[Path]] = {}
    paths: list[str] = []
    for hit in selected_hits:
        path = hit.entrypoint_path or entry.entrypoint_path
        if not path:
            continue
        key = Path(path)
        if key in seen:
            continue
        collision_key: tuple[str, str] | None = None
        if isinstance(key, PosixPath):
            collision_key = (key.name, str(key.parent).casefold())
            if _same_posix_parent(key.parent, posix_parents.get(collision_key, [])):
                continue
        seen.add(key)
        paths.append(path)
        if collision_key is not None:
            posix_parents.setdefault(collision_key, []).append(key.parent)
    return tuple(paths)


def _symlink_entrypoint_count(entry: DiscoveredEntry) -> int:
    """Count the entrypoint paths that are genuinely symlinks on disk.

    Counting (agent, root) hits instead would inflate the number, because a
    single real path is reached by several agent roots.
    """
    return sum(
        1 for path in entry.entrypoint_paths or (entry.entrypoint_path,) if is_link(Path(path))
    )


def _variant_labels(indexed: list[tuple[DiscoveredEntry, Scope]]) -> dict[str, str]:
    """Label same-named copies as Variant A / B, using the shared rule.

    See :func:`skill_lens.core.discovery.labels_for_entries` -- ``scan``,
    ``why`` and ``diff`` must agree, so a copy is never "Variant A" in one
    command and "B" in another.
    """
    return labels_for_entries(entry for entry, _scope in indexed)


def build_scan_report(
    home: Path,
    cwd: Path,
    index: DiscoveryIndex | None = None,
    registry: dict[str, AgentDefinition] | None = None,
    *,
    agents: Iterable[str] | None = None,
    scopes: Iterable[str | Scope] | None = None,
) -> ScanReport:
    """Turn a discovery pass into a scan report, optionally filtered.

    Discovery always runs once with the complete registry so canonical merging,
    entry names, health and ordering do not depend on the filter. Labels are
    computed over the original inventory before rows are filtered, so a visible
    variant keeps its letter. Agent selection means reachability through any
    selected agent hit; scope selection uses the row's existing
    :func:`entry_scope`, so a mixed-scope copy stays under its one displayed
    scope.
    """
    agent_registry = registry if registry is not None else load_registry()
    selected_agents, selected_scopes = validate_scan_filters(agents, scopes, agent_registry)
    discovery = index if index is not None else discover(home, cwd, agent_registry)

    indexed = [(entry, entry_scope(entry)) for entry in discovery.entries]
    labels = _variant_labels(indexed)

    skills: list[ScanEntry] = []
    detected_set: set[str] = set()
    symlink_entrypoints = 0
    for entry, scope in indexed:
        if selected_scopes and scope not in selected_scopes:
            continue
        if selected_agents and not any(hit.agent_id in selected_agents for hit in entry.hits):
            continue

        canonical = entry.canonical_path or entry.entrypoint_path
        cond = classify_entry_health(entry)
        if selected_agents:
            selected_hits = [hit for hit in entry.hits if hit.agent_id in selected_agents]
            row_agents = tuple(sorted({hit.agent_id for hit in selected_hits}))
            detected_set.update(
                hit.agent_id
                for hit in selected_hits
                if not _is_shared_alias_hit(agent_registry, hit)
            )
            selected_paths = _selected_entrypoint_paths(entry, selected_hits)
            link_flags = [is_link(Path(path)) for path in selected_paths]
            entrypoint_count = len(selected_paths)
            is_symlink = any(link_flags)
            symlink_entrypoints += sum(link_flags)
        else:
            row_agents = _agents_of(entry)
            detected_set.update(
                hit.agent_id for hit in entry.hits if not _is_shared_alias_hit(agent_registry, hit)
            )
            entrypoint_count = len(entry.entrypoint_paths) or len(entry.hits)
            is_symlink = entry.is_symlink
            symlink_entrypoints += _symlink_entrypoint_count(entry)

        skills.append(
            ScanEntry(
                name=entry.name,
                scope=scope,
                canonical_path=canonical,
                parse_status=entry.parse_status,
                agents=row_agents,
                entrypoint_count=entrypoint_count,
                is_symlink=is_symlink,
                content_hash=entry.content_hash,
                description=entry.parse.description if entry.parse else None,
                variant_label=labels.get(canonical),
                traversal_complete=entry.traversal_complete,
                error_reason=(
                    entry.traversal_error or (cond.reason if not cond.is_healthy else None)
                ),
                condition=cond,
                runnable_files=entry.runnable_files,
                declarations=extract_declarations(
                    entry.parse.frontmatter if entry.parse is not None else {}
                ),
            )
        )
    skills.sort(key=lambda s: (_SCOPE_ORDER.get(s.scope, 9), s.name))

    detected = sorted(detected_set)
    counts = {scope: 0 for scope in Scope}
    for skill in skills:
        counts[skill.scope] += 1

    summary = ScanSummary(
        detected_agents=tuple(detected),
        user_skills=counts[Scope.USER],
        project_skills=counts[Scope.PROJECT],
        system_skills=counts[Scope.SYSTEM],
        plugin_skills=counts[Scope.PLUGIN],
        canonical_skill_count=counts[Scope.USER],
        symlink_entrypoints=symlink_entrypoints,
    )

    unreadable_items: list[dict[str, str]] = []
    for root in discovery.unreadable_roots:
        if selected_agents and root.agent_id not in selected_agents:
            continue
        if selected_scopes:
            agent_definition = agent_registry.get(root.agent_id)
            root_definition = (
                agent_definition.root_by_id(root.root_id) if agent_definition is not None else None
            )
            if root_definition is None or root_definition.scope not in selected_scopes:
                continue
        unreadable_items.append(
            {
                "agent": root.agent_id,
                "root": root.root_id,
                "path": root.path,
                "detail": root.detail,
            }
        )
    unreadable = tuple(unreadable_items)

    return ScanReport(
        home=str(home),
        cwd=str(cwd),
        summary=summary,
        skills=tuple(skills),
        unreadable=unreadable,
    )
