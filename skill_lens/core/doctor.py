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
from collections.abc import Callable, Mapping
from pathlib import Path

from skill_lens.core import paths
from skill_lens.core.advisory import (
    format_declaration_value,
    present_declaration_fields,
)
from skill_lens.core.config import (
    ResolvedAgentControls,
    is_loadable_for_agent,
    resolve_agent_controls,
)
from skill_lens.core.discovery import DiscoveredEntry, DiscoveryIndex, discover
from skill_lens.core.health import classify_entry_health
from skill_lens.core.installer_record import installer_record_findings
from skill_lens.core.lookup import entrypoint_alias
from skill_lens.core.oscompat import is_link, unreadable_cause
from skill_lens.core.snapshot_models import FrozenDiscoveryIndex
from skill_lens.core.system import (
    ERR_MISSING_FILE,
    ERR_NOT_JSON,
    installer_lockfile,
    live_discovery,
    read_json_guarded,
    shared_library,
)
from skill_lens.models.doctor import DoctorFinding, DoctorReport
from skill_lens.models.enums import Evidence, LoadabilityStatus, ParseStatus, Severity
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


def _codex_controls_for(
    discovery: DiscoveryIndex | FrozenDiscoveryIndex,
    registry: dict[str, AgentDefinition] | None,
    resolved_controls: Mapping[str, ResolvedAgentControls] | None,
) -> ResolvedAgentControls | None:
    """Resolve Codex controls once for live reports, or reuse pre-resolved ones."""
    if resolved_controls is not None:
        return resolved_controls.get(_BUDGET_AGENT)
    if isinstance(discovery, FrozenDiscoveryIndex):
        return None
    definitions = registry if registry is not None else load_registry()
    codex = definitions.get(_BUDGET_AGENT)
    if codex is None:
        return None
    return resolve_agent_controls(codex, Path(discovery.home), Path(discovery.cwd))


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
    discovery = index if index is not None else discover(home, cwd, registry, cancelled=cancelled)
    codex_controls = _codex_controls_for(discovery, registry, resolved_controls)

    findings: list[DoctorFinding] = []
    findings.extend(_symlink_findings(discovery))
    if registry is not None:
        findings.extend(_frontmatter_findings(discovery, registry=registry))
    else:
        findings.extend(_frontmatter_findings(discovery))
    findings.extend(_unreadable_findings(discovery))
    findings.extend(_codex_budget_findings(discovery, codex_controls=codex_controls))
    findings.extend(_traversal_findings(discovery))
    findings.extend(_farm_findings(discovery))
    findings.extend(_advisory_findings(discovery))
    findings.extend(_lockfile_findings(home))
    findings.extend(installer_record_findings(discovery, home, cancelled=cancelled))
    findings.extend(_registry_evidence_findings(registry))

    findings.sort(key=_severity_order)
    return DoctorReport(home=str(home), cwd=str(cwd), findings=tuple(findings))


def _severity_order(finding: DoctorFinding) -> tuple[int, str, str]:
    rank = {Severity.ERROR: 0, Severity.WARNING: 1, Severity.INFO: 2}[finding.severity]
    return (rank, finding.code, finding.path or "")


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
        findings.append(
            DoctorFinding(
                code="unreadable_root",
                severity=Severity.WARNING,
                message=(
                    f"{root.agent_id}'s search path '{paths.display(root.path)}' "
                    f"exists but cannot be read ({unreadable_cause()}) "
                    "-- skills there are invisible to Skill Lens."
                ),
                rule_id="doctor_tcc",
                evidence=Evidence.EMPIRICAL,
                path=root.path,
                detail=root.detail,
            )
        )
    return findings


def _codex_budget_findings(
    index: DiscoveryIndex | FrozenDiscoveryIndex,
    *,
    codex_controls: ResolvedAgentControls | None = None,
) -> list[DoctorFinding]:
    """The Codex context-budget check (⚠️, documented).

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
        total += len(entry.parse.description)
        counted += 1
    if total <= budget:
        return []
    over = total - budget
    return [
        DoctorFinding(
            code="codex_context_budget",
            severity=Severity.WARNING,
            message=(
                f"{counted} Codex-reachable skill descriptions total {total:,} characters, "
                f"about {over:,} over the ~{budget:,} documented budget "
                "-- Codex may silently omit some skills."
            ),
            rule_id="doctor_codex_context_budget",
            evidence=Evidence.DOCUMENTED,
            detail=f"https://developers.openai.com/codex/skills; counted={total}",
            suggestion=(
                "Shorten Codex-reachable skill descriptions to a combined total of "
                f"{budget:,} characters or fewer."
            ),
        )
    ]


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
