"""``skill-lens doctor``: hygiene and ecosystem-health findings.

Pure diagnostics -- no Rich, no writes, no repairs. Like the rest of the
engine the module takes a finished :class:`~skill_lens.core.discovery.
DiscoveryIndex` (or builds one) and emits frozen models; the walk it reports
on already swallowed every per-directory ``OSError`` into tagged unreadable
roots, so nothing here can crash on a hostile home folder.

Provenance rule (AGENTS.md rule 6): every finding carries its ``rule_id`` and
``evidence`` level. Checks that rest on vendor documentation -- only the Codex
context budget -- are tagged ``documented`` with their source; everything else
here is observed on disk and tagged ``empirical``.
"""

from __future__ import annotations

import re
import sys
import unicodedata
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path

from skill_lens.core import paths
from skill_lens.core.advisory import (
    format_declaration_value,
    present_declaration_fields,
)
from skill_lens.core.budgets import (
    CLAUDE_BUDGET_SOURCE,
    CLAUDE_LISTING_DESC_CAP_DEFAULT,
    CODEX_BUDGET_SOURCE,
)
from skill_lens.core.cancellation import check_cancelled
from skill_lens.core.config import (
    ResolvedAgentControls,
    is_loadable_for_agent,
    resolve_agent_controls,
)
from skill_lens.core.discovery import (
    DiscoveredEntry,
    DiscoveryIndex,
    canonical_key,
    discover,
)
from skill_lens.core.health import classify_entry_health
from skill_lens.core.installer_record import installer_record_findings
from skill_lens.core.lookup import CandidateLookup, build_candidate_lookup, entrypoint_alias
from skill_lens.core.oscompat import is_link, unreadable_cause
from skill_lens.core.resolver import lookup_names_for_entry, resolve_skill
from skill_lens.core.snapshot_models import FrozenDiscoveryIndex
from skill_lens.core.system import (
    ERR_MISSING_FILE,
    ERR_NOT_JSON,
    installer_lockfile,
    live_discovery,
    read_json_guarded,
    shared_library,
)
from skill_lens.models.doctor import DoctorFinding, DoctorReport, SuggestionDetail
from skill_lens.models.enums import (
    Evidence,
    HeadlineState,
    InvocationPolicy,
    LoadabilityStatus,
    ParseStatus,
    Severity,
)
from skill_lens.models.installation import SkillInstallation
from skill_lens.models.parsing import (
    ERR_PERMISSION_DENIED,
    ERR_UNDECODABLE_TEXT,
)
from skill_lens.registry.loader import AgentDefinition, load_registry

#: Codex prepends every skill description to the model context. Vendor docs
#: describe a budget of roughly 8,000 characters; past it Codex is documented
#: to omit skills silently. Source: https://developers.openai.com/codex/skills
#: (spec section 6, check 4). Module-level so tests can lower the threshold.
CODEX_CONTEXT_BUDGET_CHARS = 8_000

#: The agent whose context budget is known to be shared across skill
#: descriptions. Others are excluded until they document the same mechanism.
_BUDGET_AGENT = "codex"

#: Any path component named this is a traversal hazard: agent search rules
#: that recurse through installed dependency trees pick up third-party skill
#: files nobody authored (spec section 6, check 5 -- observed live).
_TRAVERSAL_MARKER = "node_modules"


def _controls_getter(
    discovery: DiscoveryIndex | FrozenDiscoveryIndex,
    agents: Mapping[str, AgentDefinition],
    resolved_controls: Mapping[str, ResolvedAgentControls] | None,
) -> Callable[[str], ResolvedAgentControls | None]:
    """Return a lazy controls lookup; never re-read a frozen session."""
    cache: dict[str, ResolvedAgentControls | None] = {}

    def get(agent_id: str) -> ResolvedAgentControls | None:
        if resolved_controls is not None:
            return resolved_controls.get(agent_id)
        if isinstance(discovery, FrozenDiscoveryIndex):
            return None
        if agent_id not in agents:
            return None
        if agent_id not in cache:
            cache[agent_id] = resolve_agent_controls(
                agents[agent_id], Path(discovery.home), Path(discovery.cwd)
            )
        return cache[agent_id]

    return get


def build_doctor_report(
    home: Path,
    cwd: Path,
    index: DiscoveryIndex | FrozenDiscoveryIndex | None = None,
    registry: dict[str, AgentDefinition] | None = None,
    *,
    resolved_controls: Mapping[str, ResolvedAgentControls] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> DoctorReport:
    """Run every hygiene check over one discovery pass.

    ``index`` lets callers reuse the walk ``scan`` already paid for; when it
    is ``None`` a live discovery runs first. Order of findings is fixed
    (errors, then warnings, then info) so output is stable across runs.
    """
    agents = registry if registry is not None else load_registry()
    discovery = index if index is not None else discover(home, cwd, registry, cancelled=cancelled)
    get_controls = _controls_getter(discovery, agents, resolved_controls)
    codex_controls = get_controls(_BUDGET_AGENT)

    findings: list[DoctorFinding] = []
    suggestion_details: list[SuggestionDetail] = []
    findings.extend(_symlink_findings(discovery))
    if registry is not None:
        findings.extend(_frontmatter_findings(discovery, registry=registry))
    else:
        findings.extend(_frontmatter_findings(discovery))
    findings.extend(_standard_metadata_findings(discovery, agents))
    findings.extend(_unreadable_findings(discovery))
    codex_findings, codex_details = _codex_budget_details(discovery, codex_controls=codex_controls)
    findings.extend(codex_findings)
    suggestion_details.extend(codex_details)
    claude_findings, claude_details = _claude_budget_details(
        discovery, agents, get_controls("claude")
    )
    findings.extend(claude_findings)
    suggestion_details.extend(claude_details)
    findings.extend(_never_wins_findings(discovery, agents, get_controls))
    findings.extend(_uneven_farm_findings(discovery))
    findings.extend(_broken_reference_findings(discovery, cancelled=cancelled))
    findings.extend(_identical_clones_findings(discovery))
    findings.extend(_traversal_findings(discovery))
    findings.extend(_farm_findings(discovery))
    findings.extend(_advisory_findings(discovery))
    findings.extend(_lockfile_findings(home))
    findings.extend(installer_record_findings(discovery, home, cancelled=cancelled))
    findings.extend(_registry_evidence_findings(registry))

    findings.sort(key=_severity_order)
    return DoctorReport(
        home=str(home),
        cwd=str(cwd),
        findings=tuple(findings),
        suggestion_details=tuple(suggestion_details),
    )


def _severity_order(finding: DoctorFinding) -> tuple[int, str, str, str]:
    rank = {Severity.ERROR: 0, Severity.WARNING: 1, Severity.INFO: 2}[finding.severity]
    return (rank, finding.code, finding.path or "", finding.detail or "")


def _entrypoint(entry: DiscoveredEntry) -> str:
    """The path to show: the entrypoint as written, collapsed to ``~``."""
    return paths.display(entry.entrypoint_path)


def _symlink_findings(index: DiscoveryIndex | FrozenDiscoveryIndex) -> list[DoctorFinding]:
    """Broken links, cycles, and refusals: an entrypoint that reaches nothing (❌).

    Discovery already tagged every symlink it could not resolve -- this only
    groups those tags into findings, so a link that is broken for one agent
    is never judged healthy by another. A refusal comes in two shapes: the
    link's *target* is off-limits (``ERR_PERMISSION_DENIED`` on the entry) or
    the path resolves but the file inside is refused (an ``UNREADABLE`` parse
    -- how a chmod-000 skill directory under a readable root arrives). Same
    finding either way: the agent cannot open this skill.
    """
    findings: list[DoctorFinding] = []
    for entry in index.entries:
        cond = classify_entry_health(entry)
        if cond.code in ("dangling_symlink", "symlink_cycle"):
            clause = (
                "links to a target that does not exist"
                if cond.code == "dangling_symlink"
                else "is part of a symlink loop"
            )
            shown = _entrypoint(entry)
            findings.append(
                DoctorFinding(
                    code=cond.code,
                    severity=Severity.ERROR,
                    message=(
                        f"'{shown}' {clause} -- {_reached_by(entry)} cannot load '{entry.name}'."
                    ),
                    rule_id="doctor_symlink_health",
                    evidence=Evidence.EMPIRICAL,
                    path=shown,
                    detail=cond.reason or cond.code,
                )
            )
        elif cond.code == "unreadable_skill":
            shown = _entrypoint(entry)
            if cond.reason == "denied":
                clause = "exists but the OS refuses to open it"
            elif cond.reason == "disappeared":
                clause = "or one of its files disappeared while scanning"
            elif cond.reason == "io":
                clause = "or one of its files cannot be read (I/O error)"
            else:
                clause = "or one of its files cannot be read (I/O error)"
            findings.append(
                DoctorFinding(
                    code="unreadable_skill",
                    severity=Severity.ERROR,
                    message=(
                        f"'{shown}' {clause} -- {_reached_by(entry)} cannot load '{entry.name}'."
                    ),
                    rule_id="doctor_symlink_health",
                    evidence=Evidence.EMPIRICAL,
                    path=shown,
                    detail=cond.reason or "io",
                )
            )
        elif cond.code == "undecodable_skill":
            shown = _entrypoint(entry)
            findings.append(
                DoctorFinding(
                    code="undecodable_skill",
                    severity=Severity.ERROR,
                    message=(
                        f"'{shown}' contains invalid UTF-8 and cannot be read as text "
                        f"-- {_reached_by(entry)} cannot load '{entry.name}'."
                    ),
                    rule_id="doctor_symlink_health",
                    evidence=Evidence.EMPIRICAL,
                    path=shown,
                    detail=ERR_UNDECODABLE_TEXT,
                    suggestion="Save the skill document as UTF-8.",
                )
            )
        elif cond.code == "invalid":
            shown = _entrypoint(entry)
            clause = cond.clause or "has no skill document (SKILL.md)"
            findings.append(
                DoctorFinding(
                    code="invalid_skill",
                    severity=Severity.ERROR,
                    message=(
                        f"'{shown}' {clause} -- {_reached_by(entry)} cannot load '{entry.name}'."
                    ),
                    rule_id="doctor_symlink_health",
                    evidence=Evidence.EMPIRICAL,
                    path=shown,
                    detail=cond.reason or "missing_document",
                )
            )
    return findings


def _reached_by(entry: DiscoveredEntry) -> str:
    agents = sorted({hit.agent_id for hit in entry.hits})
    return ", ".join(agents) if agents else "no agent"


def _frontmatter_findings(
    index: DiscoveryIndex | FrozenDiscoveryIndex,
    registry: dict[str, AgentDefinition] | None = None,
) -> list[DoctorFinding]:
    """Skills whose document will be rejected by any parser (❌).

    Discovery resolves the frontmatter state per *canonical target*; several
    agents reach it through the farm, so one finding names the library and
    lists who is affected.
    """
    agents = registry if registry is not None else load_registry()
    findings: list[DoctorFinding] = []
    for entry in index.entries:
        cond = classify_entry_health(entry)
        if cond.code != "malformed_frontmatter":
            continue
        if cond.reason == "malformed_yaml":
            message = (
                f"'{_entrypoint(entry)}' has no readable YAML frontmatter"
                f" -- {_reached_by(entry)} will skip '{entry.name}'."
            )
        elif cond.reason == "missing_description":
            reaching = sorted({hit.agent_id for hit in entry.hits})
            accepting: list[str] = []
            skipping: list[str] = []
            unknown: list[str] = []
            for a in reaching:
                ag = agents.get(a)
                if not ag:
                    continue
                statuses = {
                    is_loadable_for_agent(ag, entry, h)[0] for h in entry.hits if h.agent_id == a
                }
                if LoadabilityStatus.LOADABLE in statuses:
                    accepting.append(a)
                elif LoadabilityStatus.INVALID in statuses:
                    skipping.append(a)
                else:
                    unknown.append(a)
            if skipping and accepting:
                skip_str = ", ".join(skipping)
                acc_str = ", ".join(accepting)
                message = (
                    f"'{_entrypoint(entry)}' is missing the required 'description' field"
                    f" -- {skip_str} will skip '{entry.name}' (accepted at runtime by {acc_str})."
                )
            elif accepting and not skipping:
                acc_str = ", ".join(accepting)
                message = (
                    f"'{_entrypoint(entry)}' is missing the standard 'description' field"
                    f" -- portable agents will skip '{entry.name}'"
                    f" (accepted at runtime by {acc_str})."
                )
            elif skipping:
                skip_str = ", ".join(skipping)
                message = (
                    f"'{_entrypoint(entry)}' is missing the required 'description' field"
                    f" -- {skip_str} will skip '{entry.name}'."
                )
            else:
                message = (
                    f"'{_entrypoint(entry)}' is missing the required 'description' field"
                    f" -- {_reached_by(entry)} loadability is unverified."
                )
        elif cond.reason == "missing_frontmatter":
            reaching = sorted({hit.agent_id for hit in entry.hits})
            accepting = []
            skipping = []
            unknown = []
            for a in reaching:
                ag = agents.get(a)
                if not ag:
                    continue
                statuses = {
                    is_loadable_for_agent(ag, entry, h)[0] for h in entry.hits if h.agent_id == a
                }
                if LoadabilityStatus.LOADABLE in statuses:
                    accepting.append(a)
                elif LoadabilityStatus.INVALID in statuses:
                    skipping.append(a)
                else:
                    unknown.append(a)
            if skipping and accepting:
                skip_str = ", ".join(skipping)
                acc_str = ", ".join(accepting)
                message = (
                    f"'{_entrypoint(entry)}' has no YAML frontmatter fence"
                    f" -- {skip_str} will skip '{entry.name}' (accepted at runtime by {acc_str})."
                )
            elif accepting and not skipping:
                acc_str = ", ".join(accepting)
                message = (
                    f"'{_entrypoint(entry)}' has no YAML frontmatter fence"
                    f" -- portable agents will skip '{entry.name}'"
                    f" (accepted at runtime by {acc_str})."
                )
            elif skipping:
                skip_str = ", ".join(skipping)
                message = (
                    f"'{_entrypoint(entry)}' has no YAML frontmatter fence"
                    f" -- {skip_str} will skip '{entry.name}'."
                )
            else:
                message = (
                    f"'{_entrypoint(entry)}' has no YAML frontmatter fence"
                    f" -- {_reached_by(entry)} loadability is unverified."
                )
        else:
            continue
        suggestion = (
            "Add or fill in the description: field in the skill document's YAML header."
            if cond.reason == "missing_description"
            else None
        )
        findings.append(
            DoctorFinding(
                code="malformed_frontmatter",
                severity=Severity.ERROR,
                message=message,
                rule_id="doctor_frontmatter",
                evidence=Evidence.EMPIRICAL,
                path=_entrypoint(entry),
                detail=cond.reason,
                suggestion=suggestion,
            )
        )
    return findings


def _unreadable_findings(index: DiscoveryIndex | FrozenDiscoveryIndex) -> list[DoctorFinding]:
    """Roots macOS TCC (or mode bits) refuse to list (⚠️).

    This is the one finding a user cannot fix with their skills: the folder
    is there, agents are configured to read it, and the operating system says
    no. Full paths are intentional -- ``paths.display`` collapses to ``~``
    only when it is the *effective* home, so the report states exactly which
    directory was refused.
    """
    findings: list[DoctorFinding] = []
    for root in index.unreadable_roots:
        if root.detail == "depth_limit_truncated":
            findings.append(
                DoctorFinding(
                    code="depth_limit_truncated",
                    severity=Severity.WARNING,
                    message=(
                        f"{root.agent_id}'s search path '{paths.display(Path(root.path))}' "
                        "exceeded maximum recursion depth -- deeper skills were truncated."
                    ),
                    rule_id="doctor_depth_limit",
                    evidence=Evidence.EMPIRICAL,
                    path=root.path,
                    detail=root.detail,
                )
            )
            continue
        display_path = paths.display(root.path)
        if root.detail == ERR_PERMISSION_DENIED:
            message = (
                f"{root.agent_id}'s search path '{display_path}' "
                f"cannot be read ({unreadable_cause()}) "
                "-- skills there are invisible to Skill Lens."
            )
        elif root.detail == "disappeared":
            message = (
                f"{root.agent_id}'s search path '{display_path}' "
                "could not be checked because the path disappeared during discovery "
                "-- skills there may be invisible to Skill Lens."
            )
        elif root.detail == "io":
            message = (
                f"{root.agent_id}'s search path '{display_path}' "
                "could not be checked because an I/O error occurred "
                "-- skills there may be invisible to Skill Lens."
            )
        else:
            message = (
                f"{root.agent_id}'s search path '{display_path}' "
                "could not be checked completely -- skills there may be invisible to Skill Lens."
            )
        findings.append(
            DoctorFinding(
                code="unreadable_root",
                severity=Severity.WARNING,
                message=message,
                rule_id="doctor_tcc",
                evidence=Evidence.EMPIRICAL,
                path=root.path,
                detail=root.detail,
            )
        )
    return findings


def _top_contributors(
    items: Sequence[tuple[str, int, str]],
) -> tuple[tuple[str, int], ...]:
    """Up to three longest counted descriptions, stable on name then path."""
    ordered = sorted(items, key=lambda item: (-item[1], item[0], item[2]))
    return tuple((_safe_text(name), length) for name, length, _key in ordered[:3])


def _format_contributors(contributors: Sequence[tuple[str, int]]) -> str:
    return ", ".join(f"'{name}' ({length:,})" for name, length in contributors)


def _codex_budget_details(
    index: DiscoveryIndex | FrozenDiscoveryIndex,
    *,
    codex_controls: ResolvedAgentControls | None = None,
) -> tuple[list[DoctorFinding], list[SuggestionDetail]]:
    """The Codex context-budget check (⚠️, documented), plus display details.

    Sums the description length of every *valid* skill description Codex
    reaches (any scope: personal, shared farm, project, system). Invalid
    skills are skipped by Codex itself, so they consume no budget and are
    honestly excluded -- the finding says what was counted. Disabled Codex
    paths are skipped, while distinct enabled copies with the same name are
    each counted once even when reached through several aliases.
    """
    budget = CODEX_CONTEXT_BUDGET_CHARS
    total = 0
    counted = 0
    contributions: list[tuple[str, int, str]] = []
    for entry in index.entries:
        codex_hits = [hit for hit in entry.hits if hit.agent_id == _BUDGET_AGENT]
        if not codex_hits:
            continue
        if entry.parse is None or entry.parse.status is not ParseStatus.VALID:
            continue
        if not entry.parse.description:
            continue
        if codex_controls is not None:
            canonical = entry.canonical_path
            if all(
                codex_controls.is_codex_path_disabled(hit.entrypoint_path, canonical)
                for hit in codex_hits
            ):
                continue
        length = len(entry.parse.description)
        total += length
        counted += 1
        contributions.append((entry.name, length, canonical_key(entry)))
    if total <= budget:
        return [], []
    over = total - budget
    detail = f"{CODEX_BUDGET_SOURCE}; counted={total}"
    finding = DoctorFinding(
        code="codex_context_budget",
        severity=Severity.WARNING,
        message=(
            f"{counted} Codex-reachable skill descriptions total {total:,} characters, "
            f"about {over:,} over the ~{budget:,} documented budget "
            "-- Codex may silently omit some skills."
        ),
        rule_id="doctor_codex_context_budget",
        evidence=Evidence.DOCUMENTED,
        detail=detail,
        suggestion=(
            "Shorten Codex-reachable skill descriptions to a combined total of "
            f"{budget:,} characters or fewer."
        ),
    )
    details = [
        SuggestionDetail(
            code=finding.code,
            detail=finding.detail,
            contributors=_top_contributors(contributions),
        )
    ]
    return [finding], details


def _codex_budget_findings(
    index: DiscoveryIndex | FrozenDiscoveryIndex,
    *,
    codex_controls: ResolvedAgentControls | None = None,
) -> list[DoctorFinding]:
    """Compatibility wrapper returning the Codex budget findings only."""
    findings, _details = _codex_budget_details(index, codex_controls=codex_controls)
    return findings


def _claude_budget_details(
    index: DiscoveryIndex | FrozenDiscoveryIndex,
    agents: Mapping[str, AgentDefinition],
    claude_controls: ResolvedAgentControls | None,
) -> tuple[list[DoctorFinding], list[SuggestionDetail]]:
    """Claude's documented fixed-override listing-budget check (⚠️, documented)."""
    if claude_controls is None or claude_controls.claude_listing_uncertain:
        return [], []
    budget = claude_controls.claude_listing_char_budget
    if budget is None or budget <= 0:
        return [], []
    cap = claude_controls.claude_listing_max_desc_chars or CLAUDE_LISTING_DESC_CAP_DEFAULT
    if cap <= 0:
        return [], []
    claude = agents.get("claude")
    if claude is None:
        return [], []
    candidate_lookup: CandidateLookup = build_candidate_lookup(index.entries)
    report_cache: dict[str, object] = {}
    total = 0
    counted = 0
    contributions: list[tuple[str, int, str]] = []
    seen: set[str] = set()
    for entry in index.entries:
        hits = [hit for hit in entry.hits if hit.agent_id == "claude"]
        if not hits:
            continue
        if entry.parse is None or entry.parse.status is not ParseStatus.VALID:
            continue
        description = entry.parse.description
        if not description:
            continue
        key = canonical_key(entry)
        if key in seen:
            continue
        names = lookup_names_for_entry(entry, claude) or (entry.name,)
        eligible = False
        for name in names:
            report = report_cache.get(name)
            if report is None:
                report = resolve_skill(
                    name,
                    "claude",
                    Path(index.cwd),
                    Path(index.home),
                    index=index,
                    registry=agents,
                    controls=claude_controls,
                    candidate_lookup=candidate_lookup,
                )
                report_cache[name] = report
            matches = [
                candidate
                for candidate in report.candidates  # type: ignore[attr-defined]
                if _installation_matches(entry, candidate.installation)
            ]
            if any(
                candidate.state in (HeadlineState.ACTIVE, HeadlineState.COEXISTS)
                and candidate.invocation in (InvocationPolicy.ALL, InvocationPolicy.MODEL_ONLY)
                for candidate in matches
            ):
                eligible = True
                break
        if not eligible:
            continue
        seen.add(key)
        length = min(len(description), cap)
        total += length
        counted += 1
        contributions.append((entry.name, length, key))
    if total <= budget:
        return [], []
    over = total - budget
    contributors = _top_contributors(contributions)
    detail = f"{CLAUDE_BUDGET_SOURCE}; counted={total}; budget={budget}"
    suggestion = (
        "Shorten Claude-listed skill descriptions to a combined total of "
        f"{budget:,} characters or fewer."
    )
    if contributors:
        suggestion += (
            f" Start with the longest counted descriptions: {_format_contributors(contributors)}."
        )
    finding = DoctorFinding(
        code="claude_context_budget",
        severity=Severity.WARNING,
        message=(
            f"{counted} Claude-listed skill descriptions total {total:,} characters, "
            f"about {over:,} over the configured {budget:,}-character listing budget "
            "-- Claude may drop descriptions from its listing."
        ),
        rule_id="doctor_claude_context_budget",
        evidence=Evidence.DOCUMENTED,
        detail=detail,
        suggestion=suggestion,
    )
    details = [
        SuggestionDetail(code=finding.code, detail=finding.detail, contributors=contributors)
    ]
    return [finding], details


def _normalised_standard_name(name: str) -> str:
    return unicodedata.normalize("NFKC", name.strip())


def _standard_name_problem(name: str) -> str | None:
    """Return why a declared name breaks the Agent Skills naming rule, or None."""
    normalized = _normalised_standard_name(name)
    if not normalized:
        return "must be non-empty"
    if len(normalized) > 64:
        return "must be 64 characters or fewer"
    if normalized != normalized.lower():
        return "must be lowercase"
    if normalized.startswith("-") or normalized.endswith("-"):
        return "must not start or end with a hyphen"
    if "--" in normalized:
        return "must not contain doubled hyphens"
    if not all(ch.isalnum() or ch == "-" for ch in normalized):
        return "may only contain letters, digits and hyphens"
    return None


def _identity_rule_text(entry: DiscoveredEntry, agents: Mapping[str, AgentDefinition]) -> str:
    groups: dict[str, list[str]] = {}
    for agent_id in sorted({hit.agent_id for hit in entry.hits}):
        agent = agents.get(agent_id)
        if agent is None:
            continue
        if agent.identity_source == "directory_name":
            label = "by folder"
        elif agent.identity_source == "frontmatter_name":
            label = "by header"
        else:
            label = "by both"
        groups.setdefault(label, []).append(agent_id)
    parts: list[str] = []
    for label in ("by folder", "by header", "by both"):
        ids = groups.get(label)
        if not ids:
            continue
        verb = "identifies" if len(ids) == 1 else "identify"
        parts.append(f"{', '.join(ids)} {verb} {label}")
    return "; ".join(parts)


def _standard_metadata_findings(
    index: DiscoveryIndex | FrozenDiscoveryIndex,
    agents: Mapping[str, AgentDefinition],
) -> list[DoctorFinding]:
    """Agent Skills standard checks: folder/name match, name format, description length."""
    findings: list[DoctorFinding] = []
    for entry in index.entries:
        parse = entry.parse
        if parse is None or parse.status is not ParseStatus.VALID:
            continue
        shown = _safe_text(_entrypoint(entry))
        declared = parse.frontmatter_name
        if not entry.is_file and entry.canonical_path and declared is not None:
            folder = Path(entry.canonical_path).name
            if _normalised_standard_name(declared) != _normalised_standard_name(folder):
                rule_text = _identity_rule_text(entry, agents)
                suffix = f" -- {rule_text}." if rule_text else "."
                findings.append(
                    DoctorFinding(
                        code="name_folder_mismatch",
                        severity=Severity.INFO,
                        message=(
                            f"'{shown}' declares header name '{_safe_text(declared)}' but its "
                            f"folder is '{_safe_text(folder)}'{suffix}"
                        ),
                        rule_id="doctor_name_folder_mismatch",
                        evidence=Evidence.DOCUMENTED,
                        path=_entrypoint(entry),
                        detail=(f"name={_safe_text(declared)};folder={_safe_text(folder)}"),
                        suggestion="Rename the folder or header so they match.",
                    )
                )
        if declared is not None:
            problem = _standard_name_problem(declared)
            if problem is not None:
                findings.append(
                    DoctorFinding(
                        code="name_format_invalid",
                        severity=Severity.INFO,
                        message=(
                            f"'{shown}' header name '{_safe_text(declared)}' breaks the "
                            f"Agent Skills naming rule ({problem}) -- use 1-64 lowercase "
                            "letters, digits and single internal hyphens."
                        ),
                        rule_id="doctor_name_format_invalid",
                        evidence=Evidence.DOCUMENTED,
                        path=_entrypoint(entry),
                        detail=f"name={_safe_text(declared)}",
                        suggestion=(
                            "Use 1-64 lowercase letters, digits and single internal hyphens."
                        ),
                    )
                )
        description = parse.description
        if description is not None and len(description) > 1_024:
            findings.append(
                DoctorFinding(
                    code="description_too_long",
                    severity=Severity.WARNING,
                    message=(
                        f"'{shown}' description has {len(description):,} characters -- "
                        "the Agent Skills standard allows at most 1,024 characters."
                    ),
                    rule_id="doctor_description_too_long",
                    evidence=Evidence.DOCUMENTED,
                    path=_entrypoint(entry),
                    detail=f"chars={len(description)}",
                    suggestion="Shorten the description to 1,024 characters or fewer.",
                )
            )
    return findings


def _installation_matches(entry: DiscoveredEntry, installation: SkillInstallation) -> bool:
    if entry.canonical_path is not None:
        return installation.canonical_path == entry.canonical_path
    entry_paths = {entry.entrypoint_path, *entry.entrypoint_paths}
    return installation.entrypoint_path in entry_paths or installation.canonical_path in entry_paths


def _never_wins_findings(
    index: DiscoveryIndex | FrozenDiscoveryIndex,
    agents: Mapping[str, AgentDefinition],
    get_controls: Callable[[str], ResolvedAgentControls | None],
) -> list[DoctorFinding]:
    """Copies whose every reachable lookup is provably SHADOWED (info)."""
    candidate_lookup: CandidateLookup = build_candidate_lookup(index.entries)
    report_cache: dict[tuple[str, str], object] = {}
    findings: list[DoctorFinding] = []
    for entry in index.entries:
        if entry.error_code is not None:
            continue
        reaching = sorted({hit.agent_id for hit in entry.hits if hit.agent_id in agents})
        if not reaching:
            continue
        all_shadowed = True
        evidence = False
        checked_agents: list[str] = []
        for agent_id in reaching:
            agent = agents[agent_id]
            controls = get_controls(agent_id)
            if controls is None:
                all_shadowed = False
                break
            if controls.errors or controls.unsupported_controls:
                all_shadowed = False
                break
            names = lookup_names_for_entry(entry, agent) or (entry.name,)
            for name in names:
                cache_key = (agent_id, name)
                report = report_cache.get(cache_key)
                if report is None:
                    report = resolve_skill(
                        name,
                        agent_id,
                        Path(index.cwd),
                        Path(index.home),
                        index=index,
                        registry=agents,
                        controls=controls,
                        candidate_lookup=candidate_lookup,
                    )
                    report_cache[cache_key] = report
                matches = [
                    candidate
                    for candidate in report.candidates  # type: ignore[attr-defined]
                    if _installation_matches(entry, candidate.installation)
                ]
                if not matches:
                    all_shadowed = False
                    break
                if any(candidate.state is not HeadlineState.SHADOWED for candidate in matches):
                    all_shadowed = False
                    break
                evidence = True
            if not all_shadowed:
                break
            checked_agents.append(agent_id)
        if all_shadowed and evidence:
            shown = _safe_text(_entrypoint(entry))
            findings.append(
                DoctorFinding(
                    code="never_wins",
                    severity=Severity.INFO,
                    message=(
                        f"'{shown}' never wins for any agent that reaches it "
                        "(always shadowed) -- it looks like a leftover copy."
                    ),
                    rule_id="doctor_never_wins",
                    evidence=Evidence.EMPIRICAL,
                    path=_entrypoint(entry),
                    detail=f"agents={','.join(checked_agents)}",
                    suggestion=None,
                )
            )
    return findings


def _uneven_farm_findings(index: DiscoveryIndex | FrozenDiscoveryIndex) -> list[DoctorFinding]:
    """Shared-library skills linked into some participating farms but not all (info)."""
    if index.unreadable_roots or any(not entry.traversal_complete for entry in index.entries):
        return []
    try:
        library = str(shared_library(Path(index.home)).resolve())
    except OSError:
        return []
    try:
        library_path = Path(library).resolve()
    except OSError:
        return []
    shared_entries: dict[str, DiscoveredEntry] = {}
    for entry in index.entries:
        canonical = entry.canonical_path
        if not canonical or canonical == library or not _under(canonical, library):
            continue
        shared_entries.setdefault(canonical_key(entry), entry)
    target_folders: dict[str, dict[str, set[str]]] = {}
    participating_folders: set[str] = set()
    for key, entry in shared_entries.items():
        folders: dict[str, set[str]] = {}
        for hit in entry.hits:
            path_text = hit.entrypoint_path or entry.entrypoint_path
            if not path_text or _under(path_text, library):
                continue
            path = Path(path_text)
            if not is_link(path):
                continue
            try:
                farm = path.parent.resolve()
            except (OSError, RuntimeError, ValueError):
                continue
            if farm == library_path:
                continue
            folder_key = str(farm)
            folders.setdefault(folder_key, set()).add(hit.agent_id)
            participating_folders.add(folder_key)
        target_folders[key] = folders

    def folder_owner(folder_key: str, target: dict[str, set[str]]) -> str:
        owners = target.get(folder_key) or shared_folder_owners[folder_key]
        return sorted(owners)[0]

    shared_folder_owners: dict[str, set[str]] = {}
    for folders in target_folders.values():
        for folder_key, agents_for_folder in folders.items():
            shared_folder_owners.setdefault(folder_key, set()).update(agents_for_folder)
    linked_by_target: dict[str, set[str]] = {
        key: {folder_owner(folder_key, folders) for folder_key in folders}
        for key, folders in target_folders.items()
    }
    participating = {
        folder_owner(folder_key, shared_folder_owners) for folder_key in participating_folders
    }
    findings: list[DoctorFinding] = []
    for key in sorted(linked_by_target):
        entry = shared_entries[key]
        linked = linked_by_target[key]
        missing = participating - linked
        if len(linked) < 2 or not missing:
            continue
        linked_text = ", ".join(sorted(linked))
        missing_text = ", ".join(sorted(missing))
        shown = paths.display(entry.canonical_path or entry.entrypoint_path)
        findings.append(
            DoctorFinding(
                code="uneven_farm",
                severity=Severity.INFO,
                message=(
                    f"The shared-library skill '{_safe_text(entry.name)}' is linked for "
                    f"{linked_text} but missing for {missing_text}."
                ),
                rule_id="doctor_uneven_farm",
                evidence=Evidence.EMPIRICAL,
                path=shown,
                detail=f"linked={linked_text};missing={missing_text}",
                suggestion=None,
            )
        )
    return findings


_MARKDOWN_DEFINITION = re.compile(
    r"^[ \t]{0,3}\[[^\]\n]+\]:[ \t]*(<[^>\n]+>|[^\s]+)"
    r"(?:[ \t]+(?:\"[^\"\n]*\"|'[^'\n]*'|\([^)\n]*\)))?[ \t]*$",
    re.MULTILINE,
)
_QUOTED_TARGET = re.compile(r"\"([^\"\n]+)\"|'([^'\n]+)'")
_BAD_REFERENCE_CHARS = frozenset("@:?=&#%\\*[]{}$")
_COMMON_NONFILE_EXTENSIONS = frozenset(
    {"com", "org", "net", "io", "dev", "ai", "co", "edu", "gov", "pl", "uk", "de", "fr", "jp", "cn"}
)
_COMMON_FILE_EXTENSIONS = frozenset(
    {
        "adoc",
        "asc",
        "astro",
        "avif",
        "bak",
        "bash",
        "bib",
        "bz2",
        "c",
        "cc",
        "cfg",
        "conf",
        "cpp",
        "cs",
        "css",
        "csv",
        "diff",
        "dockerfile",
        "env",
        "fish",
        "gif",
        "go",
        "gql",
        "graphql",
        "gz",
        "h",
        "hpp",
        "htm",
        "html",
        "ico",
        "ini",
        "ipynb",
        "java",
        "jpeg",
        "jpg",
        "js",
        "json",
        "jsonc",
        "jsx",
        "kt",
        "kts",
        "less",
        "lock",
        "log",
        "lua",
        "md",
        "markdown",
        "mov",
        "mp3",
        "mp4",
        "org",
        "patch",
        "pdf",
        "php",
        "pl",
        "pm",
        "png",
        "proto",
        "py",
        "pyi",
        "r",
        "rb",
        "rs",
        "rst",
        "scss",
        "sh",
        "sql",
        "svg",
        "svelte",
        "swift",
        "tar",
        "tex",
        "tmp",
        "toml",
        "ts",
        "tsv",
        "tsx",
        "txt",
        "vue",
        "wasm",
        "wav",
        "webp",
        "xml",
        "xz",
        "yaml",
        "yml",
        "zsh",
        "7z",
    }
)


def _indent_columns(line: str) -> int:
    """Indentation width in columns, with four-column tab stops."""
    columns = 0
    for char in line:
        if char == " ":
            columns += 1
        elif char == "\t":
            columns += 4 - (columns % 4)
        else:
            break
    return columns


def _fence_opening(line: str) -> tuple[str, int] | None:
    """Return ``(character, run_length)`` for a Markdown opening fence."""
    if _indent_columns(line) > 3:
        return None
    stripped = line.lstrip(" ")
    if stripped.startswith("```"):
        char = "`"
    elif stripped.startswith("~~~"):
        char = "~"
    else:
        return None
    run_length = 0
    while run_length < len(stripped) and stripped[run_length] == char:
        run_length += 1
    if run_length < 3:
        return None
    info = stripped[run_length:]
    if char == "`" and "`" in info:
        return None
    return char, run_length


def _fence_closes(line: str, char: str, min_length: int) -> bool:
    """True when ``line`` is a whitespace-only closer at least as long as the opener."""
    if _indent_columns(line) > 3:
        return False
    stripped = line.lstrip(" ")
    run_length = 0
    while run_length < len(stripped) and stripped[run_length] == char:
        run_length += 1
    return run_length >= min_length and not stripped[run_length:].strip()


def _quoted_lone_identifier(target: str) -> bool:
    """True for an ambiguous quoted dotted token such as ``pathlib.Path``."""
    value = target.strip()
    if "/" in value or "\\" in value or "." not in value:
        return False
    extension = value.rpartition(".")[2].lower()
    if extension.isdigit() or extension in _COMMON_NONFILE_EXTENSIONS:
        return False
    return extension not in _COMMON_FILE_EXTENSIONS


def _is_escaped(text: str, position: int) -> bool:
    slashes = 0
    index = position - 1
    while index >= 0 and text[index] == "\\":
        slashes += 1
        index -= 1
    return slashes % 2 == 1


def _iter_body_lines(body: str, cancelled: Callable[[], bool] | None = None) -> Iterator[str]:
    """Yield lines by offset without materializing ``str.splitlines()``."""
    start = 0
    length = len(body)
    while start < length:
        check_cancelled(cancelled)
        end = body.find("\n", start)
        if end < 0:
            line = body[start:]
            start = length
        else:
            line = body[start:end]
            start = end + 1
        if line.endswith("\r"):
            line = line[:-1]
        yield line


def _find_closing_backtick_run(
    line: str,
    start: int,
    fence_length: int,
    cancelled: Callable[[], bool] | None = None,
) -> int:
    """Find the next backtick run exactly as long as the opening delimiter."""
    index = start
    length = len(line)
    while index < length:
        check_cancelled(cancelled)
        if line[index] != "`":
            index += 1
            continue
        run_end = index
        while run_end < length and line[run_end] == "`":
            run_end += 1
        if run_end - index == fence_length:
            return index
        index = run_end
    return -1


def _iter_inline_code_spans(
    line: str,
    cancelled: Callable[[], bool] | None = None,
    unmatched: list[int | None] | None = None,
) -> Iterator[tuple[int, int]]:
    """Yield inline code spans lazily so long example lines stay bounded.

    Escaped opening backticks stay literal. Closing runs must be exactly as
    long as the opener; longer runs are skipped as a unit. An opener with no
    matching closer on this line spans conservatively through the line end and
    records its run length in ``unmatched`` for multiline state.
    """
    index = 0
    length = len(line)
    while index < length:
        check_cancelled(cancelled)
        if line[index] != "`":
            index += 1
            continue
        run_end = index
        while run_end < length and line[run_end] == "`":
            run_end += 1
        if _is_escaped(line, index):
            index = run_end
            continue
        fence_length = run_end - index
        close = _find_closing_backtick_run(line, run_end, fence_length, cancelled)
        if close < 0:
            if unmatched is not None:
                unmatched[0] = fence_length
            yield (index, length)
            return
        yield (index, close + fence_length)
        index = close + fence_length


def _iter_markdown_links(
    line: str, cancelled: Callable[[], bool] | None = None
) -> Iterator[tuple[int, int, str]]:
    """Yield inline link/image spans and targets lazily with balanced parentheses.

    An optional quoted or parenthesized title remains inside the yielded link
    span, so title text is never reconsidered as a quoted file target.
    """
    length = len(line)
    index = 0
    while index < length:
        check_cancelled(cancelled)
        bracket = line.find("[", index)
        if bracket < 0:
            return
        start = bracket - 1 if bracket > 0 and line[bracket - 1] == "!" else bracket
        label_end = line.find("]", bracket + 1)
        if label_end < 0:
            return
        if label_end + 1 >= length or line[label_end + 1] != "(":
            index = bracket + 1
            continue
        cursor = label_end + 2
        while cursor < length and line[cursor].isspace():
            cursor += 1
        if cursor >= length:
            return
        if line[cursor] == "<":
            close_angle = line.find(">", cursor + 1)
            if close_angle < 0:
                index = bracket + 1
                continue
            target_raw = line[cursor : close_angle + 1]
            cursor = close_angle + 1
        else:
            target_start = cursor
            depth = 0
            while cursor < length:
                check_cancelled(cancelled)
                char = line[cursor]
                if char.isspace():
                    break
                if char == "(":
                    depth += 1
                elif char == ")":
                    if depth == 0:
                        break
                    depth -= 1
                cursor += 1
            if cursor == target_start:
                index = bracket + 1
                continue
            target_raw = line[target_start:cursor]
        while cursor < length and line[cursor].isspace():
            cursor += 1
        if cursor < length and line[cursor] in ('"', "'", "("):
            quote = line[cursor]
            if quote == "(":
                title_depth = 0
                scan = cursor
                while scan < length:
                    check_cancelled(cancelled)
                    if line[scan] == "(":
                        title_depth += 1
                    elif line[scan] == ")":
                        title_depth -= 1
                        if title_depth == 0:
                            break
                    scan += 1
                if scan >= length:
                    index = bracket + 1
                    continue
                cursor = scan + 1
            else:
                scan = cursor + 1
                while scan < length:
                    check_cancelled(cancelled)
                    if line[scan] == quote and not _is_escaped(line, scan):
                        break
                    scan += 1
                if scan >= length:
                    index = bracket + 1
                    continue
                cursor = scan + 1
            while cursor < length and line[cursor].isspace():
                cursor += 1
            if cursor >= length or line[cursor] != ")":
                index = bracket + 1
                continue
        elif cursor >= length or line[cursor] != ")":
            index = bracket + 1
            continue
        yield (start, cursor + 1, target_raw)
        index = cursor + 1


def _iter_link_spans(
    line: str, cancelled: Callable[[], bool] | None = None
) -> Iterator[tuple[int, int]]:
    """Yield Markdown link/definition spans in position order without a list."""
    links = _iter_markdown_links(line, cancelled=cancelled)
    definitions = _MARKDOWN_DEFINITION.finditer(line)
    link = next(links, None)
    definition = next(definitions, None)
    while link is not None or definition is not None:
        check_cancelled(cancelled)
        if definition is not None and (link is None or definition.start() <= link[0]):
            yield definition.span()
            definition = next(definitions, None)
        else:
            assert link is not None
            yield (link[0], link[1])
            link = next(links, None)


def _position_in_spans(
    position: int,
    spans: Iterator[tuple[int, int]],
    current: tuple[int, int] | None,
) -> tuple[bool, tuple[int, int] | None]:
    """Advance lazy sorted spans and report whether ``position`` lies in one."""
    while current is not None and current[1] <= position:
        current = next(spans, None)
    return (current is not None and current[0] <= position < current[1]), current


_DEFINITION_TITLE_LINE = re.compile(r"^[ \t]*(?:\"[^\"\n]*\"|'[^'\n]*'|\([^)\n]*\))[ \t]*$")
_HTML_COMMENT_SCAN = re.compile(r"`+|<!--")


def _blockquote_prefix(line: str) -> tuple[int, int]:
    """Count blockquote markers with an index; return (depth, content start)."""
    count = 0
    index = 0
    length = len(line)
    while True:
        indent = index
        limit = min(index + 3, length)
        while indent < limit and line[indent] == " ":
            indent += 1
        if indent >= length or line[indent] != ">":
            return count, index
        count += 1
        index = indent + 1
        if index < length and line[index] in (" ", "\t"):
            index += 1


def _strip_blockquote_prefixes(line: str) -> str:
    """Remove Markdown blockquote markers so a quoted fence can be recognized."""
    _depth, content_start = _blockquote_prefix(line)
    return line[content_start:]


def _mask_html_comments(
    line: str,
    cancelled: Callable[[], bool] | None = None,
) -> tuple[str, bool]:
    """Mask HTML comments outside inline code spans; return (line, unclosed).

    One forward compiled scan visits delimiters. Untouched ranges are copied
    only when a real comment is encountered, so long code-span-filled lines
    stay linear in time and bounded in memory.
    """
    if "<!--" not in line:
        return line, False
    length = len(line)
    out: list[str] = []
    copy_from = 0
    index = 0
    while index < length:
        check_cancelled(cancelled)
        match = _HTML_COMMENT_SCAN.search(line, index)
        if match is None:
            break
        if match.group() == "<!--":
            comment_start = match.start()
            if _is_escaped(line, comment_start):
                index = match.end()
                continue
            close = line.find("-->", comment_start + 4)
            if close < 0:
                if comment_start > copy_from:
                    out.append(line[copy_from:comment_start])
                out.append(" " * (length - comment_start))
                return "".join(out), True
            if comment_start > copy_from:
                out.append(line[copy_from:comment_start])
            out.append(" " * (close + 3 - comment_start))
            copy_from = close + 3
            index = copy_from
            continue
        tick = match.start()
        run_end = match.end()
        if _is_escaped(line, tick):
            index = run_end
            continue
        fence_length = run_end - tick
        close_tick = _find_closing_backtick_run(line, run_end, fence_length, cancelled)
        if close_tick < 0:
            break
        index = close_tick + fence_length
    if not out:
        return line, False
    if copy_from < length:
        out.append(line[copy_from:])
    return "".join(out), False


def _iter_reference_targets(
    body: str, cancelled: Callable[[], bool] | None = None
) -> Iterator[str]:
    """Yield candidate references line by line, skipping code fences/examples."""
    check_cancelled(cancelled)
    fence_char: str | None = None
    fence_length = 0
    fence_quoted = False
    fence_quote_depth = 0
    inline_fence: int | None = None
    in_html_comment = False
    definition_title_pending = False
    in_indented_code = False
    previous_blank = True
    for line in _iter_body_lines(body, cancelled=cancelled):
        check_cancelled(cancelled)
        if fence_char is not None:
            if fence_quoted:
                depth, content_start = _blockquote_prefix(line)
                if depth >= fence_quote_depth:
                    if depth == fence_quote_depth and _fence_closes(
                        line[content_start:], fence_char, fence_length
                    ):
                        fence_char = None
                        fence_length = 0
                        fence_quoted = False
                        fence_quote_depth = 0
                        previous_blank = False
                    continue
                # Reaching a shallower quote ends its fence; process this line outside.
                fence_char = None
                fence_length = 0
                fence_quoted = False
                fence_quote_depth = 0
            else:
                if _fence_closes(line, fence_char, fence_length):
                    fence_char = None
                    fence_length = 0
                    previous_blank = False
                continue
        if inline_fence is not None:
            check_cancelled(cancelled)
            if not line.strip():
                inline_fence = None
                previous_blank = True
                continue
            close = _find_closing_backtick_run(line, 0, inline_fence, cancelled)
            if close < 0:
                continue
            line = line[close + inline_fence :]
            inline_fence = None
            if not line:
                continue
        if in_html_comment:
            check_cancelled(cancelled)
            close = line.find("-->")
            if close < 0:
                continue
            line = line[close + 3 :]
            in_html_comment = False
            if not line:
                previous_blank = True
                continue
        if definition_title_pending:
            if line and _DEFINITION_TITLE_LINE.fullmatch(line):
                definition_title_pending = False
                continue
            definition_title_pending = False
        if not line.strip():
            previous_blank = True
            continue
        indent = _indent_columns(line)
        if in_indented_code:
            if indent >= 4:
                continue
            in_indented_code = False
        elif indent >= 4 and previous_blank:
            in_indented_code = True
            continue
        previous_blank = False
        depth, content_start = _blockquote_prefix(line)
        if depth:
            quoted_opening = _fence_opening(line[content_start:])
            if quoted_opening is not None:
                fence_char, fence_length = quoted_opening
                fence_quoted = True
                fence_quote_depth = depth
                continue
        opening = _fence_opening(line)
        if opening is not None:
            fence_char, fence_length = opening
            fence_quoted = False
            fence_quote_depth = 0
            continue
        line, in_html_comment = _mask_html_comments(line, cancelled)
        if not line.strip():
            previous_blank = True
            continue
        check_cancelled(cancelled)
        unmatched: list[int | None] = [None]
        for _span in _iter_inline_code_spans(line, cancelled=cancelled, unmatched=unmatched):
            check_cancelled(cancelled)
        if unmatched[0] is not None:
            inline_fence = unmatched[0]
        code_spans = _iter_inline_code_spans(line, cancelled=cancelled)
        current_code = next(code_spans, None)
        for link_start, _link_end, raw_target in _iter_markdown_links(line, cancelled=cancelled):
            check_cancelled(cancelled)
            in_code, current_code = _position_in_spans(link_start, code_spans, current_code)
            if _is_escaped(line, link_start):
                continue
            if in_code:
                continue
            raw = raw_target.strip()
            if raw.startswith("<") and raw.endswith(">"):
                raw = raw[1:-1]
            yield raw
        check_cancelled(cancelled)
        code_spans = _iter_inline_code_spans(line, cancelled=cancelled)
        current_code = next(code_spans, None)
        for match in _MARKDOWN_DEFINITION.finditer(line):
            check_cancelled(cancelled)
            start, end = match.span()
            in_code, current_code = _position_in_spans(start, code_spans, current_code)
            if _is_escaped(line, start):
                continue
            if in_code:
                continue
            if not line[match.end(1) :].strip():
                definition_title_pending = True
            raw = match.group(1).strip()
            if raw.startswith("<") and raw.endswith(">"):
                raw = raw[1:-1]
            yield raw
        check_cancelled(cancelled)
        code_spans = _iter_inline_code_spans(line, cancelled=cancelled)
        link_spans = _iter_link_spans(line, cancelled=cancelled)
        current_code = next(code_spans, None)
        current_link = next(link_spans, None)
        for match in _QUOTED_TARGET.finditer(line):
            check_cancelled(cancelled)
            start = match.start()
            in_code, current_code = _position_in_spans(start, code_spans, current_code)
            in_link, current_link = _position_in_spans(start, link_spans, current_link)
            if _is_escaped(line, start):
                continue
            if in_code:
                continue
            if in_link:
                continue
            raw = match.group(1) if match.group(1) is not None else match.group(2)
            if raw is not None and not _quoted_lone_identifier(raw):
                yield raw


def _extract_reference_targets(body: str) -> list[str]:
    return list(_iter_reference_targets(body))


def _normalize_reference_target(
    raw: str,
    *,
    platform: str | None = None,
) -> str | None:
    """Conservatively normalise one local file reference, or return None."""
    del platform  # platform case is applied when comparing against the inventory
    target = raw.strip()
    if target.startswith("<") and target.endswith(">"):
        target = target[1:-1].strip()
    if not target:
        return None
    if "#" in target:
        target = target.split("#", 1)[0]
        if not target:
            return None
    if "?" in target:
        return None
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in target):
        return None
    if any(ch.isspace() for ch in target):
        return None
    if any(ch in _BAD_REFERENCE_CHARS for ch in target):
        return None
    if target.startswith(("/", "~")):
        return None
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", target):
        return None
    parts: list[str] = []
    for part in target.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            return None
        if part in (".git", ".DS_Store") or part.startswith("._"):
            return None
        parts.append(part)
    if not parts:
        return None
    final = parts[-1]
    if "." not in final or final.startswith(".") or final.endswith("."):
        return None
    stem, _dot, extension = final.rpartition(".")
    if not stem or not extension or not extension.isalnum():
        return None
    if extension.isdigit():
        return None
    if all(part.isdigit() for part in final.split(".")):
        return None
    if "/" not in target and extension.lower() in _COMMON_NONFILE_EXTENSIONS:
        return None
    return "/".join(parts)


def _broken_reference_findings(
    index: DiscoveryIndex | FrozenDiscoveryIndex,
    *,
    cancelled: Callable[[], bool] | None = None,
) -> list[DoctorFinding]:
    """Clear local file references in skill bodies that are missing (warning)."""
    findings: list[DoctorFinding] = []
    platform = sys.platform
    for entry in index.entries:
        if entry.is_file or entry.parse is None or not entry.traversal_complete:
            continue
        if not entry.inventory_files:
            continue
        check_cancelled(cancelled)
        shown = _safe_text(_entrypoint(entry))
        body = entry.parse.body
        if not body:
            continue

        def fold(value: str) -> str:
            return value.casefold() if platform == "win32" else value

        inventory = {fold(path) for path in entry.inventory_files}
        links = {fold(path.rstrip("/")) for path in entry.inventory_links if path}
        missing: dict[str, str] = {}
        for raw in _iter_reference_targets(body, cancelled=cancelled):
            check_cancelled(cancelled)
            normalized = _normalize_reference_target(raw, platform=platform)
            if normalized is None:
                continue
            key = fold(normalized)
            if any(key == link or key.startswith(link + "/") for link in links):
                continue
            if key in inventory:
                continue
            missing.setdefault(key, normalized)
        for key in sorted(missing):
            target = _safe_text(missing[key])
            findings.append(
                DoctorFinding(
                    code="broken_reference",
                    severity=Severity.WARNING,
                    message=(
                        f"'{shown}' points to '{target}' but that file is missing "
                        "from the skill folder."
                    ),
                    rule_id="doctor_broken_reference",
                    evidence=Evidence.EMPIRICAL,
                    path=_entrypoint(entry),
                    detail=f"missing={target}",
                    suggestion=(
                        "Add the missing file or correct the reference in the skill document."
                    ),
                )
            )
    return findings


def _canonical_skill_name(entry: DiscoveredEntry) -> str:
    if entry.canonical_path:
        path = Path(entry.canonical_path)
        return path.stem if entry.is_file else path.name
    return entry.name


def _identical_clones_findings(
    index: DiscoveryIndex | FrozenDiscoveryIndex,
) -> list[DoctorFinding]:
    """Distinct canonical skills with different names but identical contents (info)."""
    groups: dict[str, dict[str, DiscoveredEntry]] = {}
    for entry in index.entries:
        if not entry.traversal_complete or not entry.content_hash:
            continue
        by_key = groups.setdefault(entry.content_hash, {})
        key = canonical_key(entry)
        if key not in by_key:
            by_key[key] = entry
    findings: list[DoctorFinding] = []
    for _content_hash, by_key in sorted(
        groups.items(),
        key=lambda item: (min(_canonical_skill_name(e) for e in item[1].values()), item[0]),
    ):
        by_name: dict[str, DiscoveredEntry] = {}
        for key in sorted(by_key):
            entry = by_key[key]
            by_name.setdefault(_canonical_skill_name(entry), entry)
        names = sorted(by_name)
        if len(names) < 2:
            continue
        quoted = ", ".join(f"'{_safe_text(name)}'" for name in names)
        findings.append(
            DoctorFinding(
                code="identical_clones",
                severity=Severity.INFO,
                message=f"{quoted} have identical contents -- they may be duplicate copies.",
                rule_id="doctor_identical_clones",
                evidence=Evidence.EMPIRICAL,
                path=None,
                detail=f"names={','.join(_safe_text(name) for name in names)}",
                suggestion=None,
            )
        )
    return findings


def _traversal_findings(index: DiscoveryIndex | FrozenDiscoveryIndex) -> list[DoctorFinding]:
    """Recursive roots that walk through dependency trees (⚠️).

    Observed live: a recursive plugin/profile root descended into
    ``node_modules`` and surfaced third-party skills nobody installed on
    purpose. One finding per affected agent/root pair, shown against the
    risky entrypoint path that root actually used -- a clean path merged
    onto the same entry never hides or borrows the warning.

    Scope note: discovery only descends into directories named ``skills``
    (spec section 5 forbids unbounded crawls), so a ``SKILL.md`` inside
    ``node_modules`` that is *not* under a ``skills/`` folder is never even
    collected -- the hazard this check reports is a recursive ``skills``
    root punching through a dependency tree, the realistic live shape.
    """
    findings: list[DoctorFinding] = []
    seen: set[tuple[str, str]] = set()
    for entry in index.entries:
        for hit in entry.hits:
            if _TRAVERSAL_MARKER not in Path(hit.entrypoint_path).parts:
                continue
            key = (hit.agent_id, hit.root_id)
            if key in seen:
                continue
            seen.add(key)
            findings.append(
                DoctorFinding(
                    code="traversal_hazard",
                    severity=Severity.WARNING,
                    message=(
                        f"{hit.agent_id}'s root '{hit.root_id}' recursed through a "
                        f"'{_TRAVERSAL_MARKER}' tree and found "
                        f"'{entrypoint_alias(hit.entrypoint_path, hit.is_file)}' -- "
                        "third-party skill files may load unintentionally."
                    ),
                    rule_id="doctor_traversal_hazard",
                    evidence=Evidence.EMPIRICAL,
                    path=paths.display(hit.entrypoint_path),
                    detail=_TRAVERSAL_MARKER,
                )
            )
    return findings


def _farm_findings(index: DiscoveryIndex | FrozenDiscoveryIndex) -> list[DoctorFinding]:
    """Symlink farm health (info).

    The ecosystem pattern is one shared library (``~/.agents/skills``) linked
    into each agent's folder. A skill is "farmed" when its canonical target
    sits in that library and agents reach it through symlinked entrypoints
    stored elsewhere. This states the numbers plainly: N farmed skills behind
    K links. It is informational -- a farm is healthy by design -- but it
    explains why the same skill shows up under several agents in ``scan``.
    """
    # Resolve the library to a canonical path or a symlinked home (macOS
    # ``/tmp`` is ``/private/tmp``) would compare two spellings of one place.
    library = str(shared_library(Path(index.home)).resolve())
    farmed = 0
    link_count = 0
    for entry in index.entries:
        canonical = entry.canonical_path
        if not canonical or not _under(canonical, library):
            continue
        links = [
            path
            for path in (entry.entrypoint_paths or (entry.entrypoint_path,))
            if is_link(Path(path)) and not _under(path, library)
        ]
        if not links:
            continue
        farmed += 1
        link_count += len(links)
    if not farmed:
        return []
    return [
        DoctorFinding(
            code="symlink_farm",
            severity=Severity.INFO,
            message=(
                f"{farmed} skills are shared through symlink farms "
                f"({link_count} links point into one library) -- that is the "
                "installer's normal layout, not a defect."
            ),
            rule_id="doctor_symlink_farm",
            evidence=Evidence.EMPIRICAL,
            detail=f"library={paths.display(library)}",
        )
    ]


def _under(path_str: str, parent_str: str) -> bool:
    """True when ``path_str`` sits inside ``parent_str`` (component-safe)."""
    try:
        Path(path_str).relative_to(parent_str)
    except ValueError:
        return False
    return True


_CONTROL_TEXT = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def _safe_text(value: str) -> str:
    return _CONTROL_TEXT.sub("?", value)


def _advisory_findings(
    index: DiscoveryIndex | FrozenDiscoveryIndex,
) -> list[DoctorFinding]:
    """Informational facts about runnable files and declared header fields.

    These report only what is on disk or written in the header. Nothing is
    executed, enforced or judged for safety.
    """
    findings: list[DoctorFinding] = []
    for entry in index.entries:
        shown = _safe_text(_entrypoint(entry))
        if entry.runnable_files:
            listed = ", ".join(_safe_text(path) for path in entry.runnable_files)
            findings.append(
                DoctorFinding(
                    code="runnable_files",
                    severity=Severity.INFO,
                    message=(
                        f"'{shown}' contains {len(entry.runnable_files)} runnable file(s): "
                        f"{listed} -- Skill Lens lists them and never runs them."
                    ),
                    rule_id="doctor_runnable_files",
                    evidence=Evidence.EMPIRICAL,
                    path=_entrypoint(entry),
                    detail=f"count={len(entry.runnable_files)}",
                    suggestion=None,
                )
            )
        if entry.parse is not None:
            present = present_declaration_fields(entry.parse.frontmatter)
            if present:
                rendered = "; ".join(
                    f"{key}: {_safe_text(format_declaration_value(value))}"
                    for key, value in present.items()
                )
                findings.append(
                    DoctorFinding(
                        code="declarations",
                        severity=Severity.INFO,
                        message=(
                            f"'{shown}' declares {rendered} -- these are declared header values, "
                            "not enforced or verified by Skill Lens."
                        ),
                        rule_id="doctor_declarations",
                        evidence=Evidence.EMPIRICAL,
                        path=_entrypoint(entry),
                        detail=f"fields={','.join(present)}",
                        suggestion=None,
                    )
                )
    return findings


def _lockfile_findings(home: Path) -> list[DoctorFinding]:
    """Installer lockfile status (ℹ️, or ⚠️ when unparseable).

    ``~/.agents/.skill-lock.json`` records how the shared library was
    installed. Missing is normal (no installer ever ran); invalid JSON means
    an installer wrote garbage and will mis-read it later, which is worth a
    warning; a readable file gets an informational line so the user knows
    Skill Lens saw it.
    """
    lockfile = installer_lockfile(home)
    value, error = read_json_guarded(lockfile)
    shown = paths.display(lockfile)
    if error == ERR_MISSING_FILE:
        return [
            DoctorFinding(
                code="installer_lockfile",
                severity=Severity.INFO,
                message=f"No installer lockfile at '{shown}' (normal if you never ran one).",
                rule_id="doctor_installer_lockfile",
                evidence=Evidence.EMPIRICAL,
                path=shown,
                detail=ERR_MISSING_FILE,
            )
        ]
    if error == ERR_PERMISSION_DENIED:
        return [
            DoctorFinding(
                code="installer_lockfile",
                severity=Severity.WARNING,
                message=f"'{shown}' exists but cannot be read (file permissions).",
                rule_id="doctor_installer_lockfile",
                evidence=Evidence.EMPIRICAL,
                path=shown,
                detail=error,
            )
        ]
    if error == ERR_NOT_JSON:
        return [
            DoctorFinding(
                code="installer_lockfile",
                severity=Severity.WARNING,
                message=f"'{shown}' is not valid JSON -- the installer may mis-read it.",
                rule_id="doctor_installer_lockfile",
                evidence=Evidence.EMPIRICAL,
                path=shown,
                detail=ERR_NOT_JSON,
            )
        ]
    entries = len(value) if isinstance(value, (list, dict)) else 0
    return [
        DoctorFinding(
            code="installer_lockfile",
            severity=Severity.INFO,
            message=f"Installer lockfile '{shown}' parses cleanly ({entries} top-level keys).",
            rule_id="doctor_installer_lockfile",
            evidence=Evidence.EMPIRICAL,
            path=shown,
            detail="ok",
        )
    ]


def _registry_evidence_findings(
    registry: dict[str, AgentDefinition] | None = None,
) -> list[DoctorFinding]:
    """Report agents whose behaviour Skill Lens cannot cite (ℹ️).

    Every other check in this module reports something about the *user's* setup.
    This one reports something about *ours*: an agent whose precedence Skill Lens
    had to infer, because no primary documentation could be found for it. Any
    resolution reported for such an agent is an informed guess rather than a
    verified answer, and the user is entitled to know that before trusting it.

    Only ``inferred`` agents are reported. ``empirical`` means somebody observed
    the real behaviour, which is genuine evidence even without a vendor doc, and
    ``documented`` is a citation. Reporting those would cry wolf on every agent
    in the registry and teach the user to ignore the check.

    Severity is ``info`` deliberately. This is a limitation of our knowledge,
    not a fault on the user's disk, so it must never make ``--fail-on warning``
    or ``--fail-on error`` trip. It shows up under ``--fail-on info`` alongside
    genuine informational notes.

    With the registry as shipped today this returns nothing, because every agent
    is either documented or empirically verified. That is the intended quiet
    state: the check exists to catch a regression, and a guard that is always
    loud is a guard nobody reads.
    """
    if registry is None:
        from skill_lens.registry.loader import list_agents  # noqa: PLC0415

        definitions = list_agents()
    else:
        # ``load_registry`` returns {id: AgentDefinition}; iterating that
        # directly yields the *keys*, so take the values explicitly.
        items = registry.values() if isinstance(registry, dict) else registry
        definitions = sorted(items, key=lambda agent: agent.id)

    uncited = sorted(
        agent.id for agent in definitions if agent.policy_evidence is Evidence.INFERRED
    )
    if not uncited:
        return []
    listed = ", ".join(uncited)
    return [
        DoctorFinding(
            code="registry_uncited_agent",
            severity=Severity.INFO,
            message=(
                f"Skill Lens cannot cite primary documentation for {len(uncited)} "
                f"agent(s): {listed}. Their precedence is inferred, so treat "
                "resolution for them as an informed guess."
            ),
            rule_id="doctor_registry_evidence",
            evidence=Evidence.INFERRED,
            path=None,
            detail=f"uncited={','.join(uncited)}",
        )
    ]


def run_doctor(
    cwd: Path | None = None,
    *,
    index: DiscoveryIndex | FrozenDiscoveryIndex | None = None,
    registry: dict[str, AgentDefinition] | None = None,
    resolved_controls: Mapping[str, ResolvedAgentControls] | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> DoctorReport:
    """One-call entry point used by the CLI: live discovery, then report."""
    discovery = index if index is not None else live_discovery(cwd, registry, cancelled=cancelled)
    return build_doctor_report(
        Path(discovery.home),
        Path(discovery.cwd),
        discovery,
        registry=registry,
        resolved_controls=resolved_controls,
        cancelled=cancelled,
    )
