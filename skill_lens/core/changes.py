"""``skill-lens changes --against FILE``: compare now with a saved report.

Pure engine over two validated :class:`ReportModel` values, plus one guarded
baseline loader. It imports no Rich and no Typer and never opens any path named
inside the saved report.
"""

from __future__ import annotations

import json
import stat
from collections import Counter
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from skill_lens.core.report import run_report
from skill_lens.models.changes import (
    AgentCoverageChange,
    ChangesReport,
    ChangesSnapshot,
    ContentChange,
    CopyPresence,
    FindingChange,
    UnverifiedChange,
)
from skill_lens.models.doctor import DoctorFinding
from skill_lens.models.enums import Severity
from skill_lens.models.report import ReportModel, validate_report_payload
from skill_lens.registry.loader import AgentDefinition

_MAX_REPORT_DEPTH = 64


class BaselineReportError(ValueError):
    """The supplied saved report cannot safely be compared."""


def _check_depth(value: Any, limit: int = _MAX_REPORT_DEPTH) -> None:
    stack: list[tuple[Any, int]] = [(value, 1)]
    while stack:
        current, depth = stack.pop()
        if depth > limit:
            raise BaselineReportError("baseline report is nested too deeply.")
        if isinstance(current, dict):
            stack.extend((item, depth + 1) for item in current.values())
        elif isinstance(current, list):
            stack.extend((item, depth + 1) for item in current)


def load_baseline_report(path: Path) -> ReportModel:
    """Read and strictly validate one saved report before any discovery walk."""
    try:
        info = path.stat()
    except FileNotFoundError:
        raise BaselineReportError(f"baseline report '{path}' does not exist.") from None
    except PermissionError:
        raise BaselineReportError(
            f"baseline report '{path}' cannot be read (permission denied)."
        ) from None
    except OSError as exc:
        detail = exc.strerror or str(exc)
        raise BaselineReportError(f"baseline report '{path}' cannot be read: {detail}.") from None
    if not stat.S_ISREG(info.st_mode):
        raise BaselineReportError(f"baseline report '{path}' is not a regular file.")
    try:
        with path.open("rb") as handle:
            data = handle.read()
    except PermissionError:
        raise BaselineReportError(
            f"baseline report '{path}' cannot be read (permission denied)."
        ) from None
    except OSError as exc:
        detail = exc.strerror or str(exc)
        raise BaselineReportError(f"baseline report '{path}' cannot be read: {detail}.") from None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise BaselineReportError(f"baseline report '{path}' is not valid UTF-8.") from None
    try:
        parsed = json.loads(text)
    except RecursionError:
        raise BaselineReportError(f"baseline report '{path}' is nested too deeply.") from None
    except json.JSONDecodeError as exc:
        raise BaselineReportError(
            f"baseline report '{path}' is not valid JSON (line {exc.lineno})."
        ) from None
    _check_depth(parsed)
    if not isinstance(parsed, dict):
        raise BaselineReportError(f"baseline report '{path}' is not a Skill Lens report.")
    try:
        validate_report_payload(parsed)
        return ReportModel.from_dict(parsed)
    except RecursionError:
        raise BaselineReportError(f"baseline report '{path}' is nested too deeply.") from None
    except (KeyError, TypeError, ValueError) as exc:
        raise BaselineReportError(
            f"baseline report '{path}' is not a valid Skill Lens report: {exc}"
        ) from None


def _snapshot(model: ReportModel, home: str) -> ChangesSnapshot:
    return ChangesSnapshot(
        generated_at=model.meta.generated_at,
        skill_lens_version=model.meta.skill_lens_version,
        platform=model.meta.platform,
        home=home,
    )


def _scan_rows(model: ReportModel) -> list[dict[str, Any]]:
    raw = model.scan.get("skills")
    if not isinstance(raw, list):
        return []
    return [row for row in raw if isinstance(row, dict)]


def _row_key(row: Mapping[str, Any]) -> str:
    canonical = row.get("canonical_path")
    if isinstance(canonical, str) and canonical:
        return canonical
    fallback = row.get("entrypoint_path")
    if isinstance(fallback, str) and fallback:
        return fallback
    return str(row.get("name", ""))


def _agent_set(row: Mapping[str, Any]) -> tuple[str, ...]:
    raw = row.get("agents")
    if not isinstance(raw, (list, tuple)):
        return ()
    return tuple(sorted({str(agent) for agent in raw}))


def _copy_presence(row: Mapping[str, Any]) -> CopyPresence:
    content_hash = row.get("content_hash")
    return CopyPresence(
        name=str(row.get("name", "")),
        scope=str(row.get("scope", "")),
        canonical_path=_row_key(row),
        agents=_agent_set(row),
        content_hash=content_hash if isinstance(content_hash, str) else None,
        parse_status=str(row.get("parse_status", "")),
    )


def _finding_identity(finding: DoctorFinding) -> tuple[str, str, str | None, str]:
    return (finding.code, finding.rule_id, finding.path, finding.severity.value)


def _finding_change(finding: DoctorFinding) -> FindingChange:
    return FindingChange(
        code=finding.code,
        severity=finding.severity.value,
        rule_id=finding.rule_id,
        evidence=finding.evidence.value,
        path=finding.path,
        message=finding.message,
    )


_SEVERITY_RANK = {Severity.ERROR: 0, Severity.WARNING: 1, Severity.INFO: 2}


def _finding_sort_key(finding: FindingChange) -> tuple[int, str, str, str, str]:
    rank = _SEVERITY_RANK.get(Severity(finding.severity), 9)
    return (rank, finding.code, finding.rule_id, finding.path or "", finding.message)


def _finding_deltas(
    before: tuple[DoctorFinding, ...],
    after: tuple[DoctorFinding, ...],
    *,
    added: bool,
) -> tuple[FindingChange, ...]:
    before_counts = Counter(_finding_identity(finding) for finding in before)
    after_counts = Counter(_finding_identity(finding) for finding in after)
    if added:
        remaining = after_counts - before_counts
        source = after
    else:
        remaining = before_counts - after_counts
        source = before
    changes: list[FindingChange] = []
    for finding in source:
        key = _finding_identity(finding)
        if remaining[key] > 0:
            changes.append(_finding_change(finding))
            remaining[key] -= 1
    changes.sort(key=_finding_sort_key)
    return tuple(changes)


def build_changes_report(previous: ReportModel, current: ReportModel) -> ChangesReport:
    """Compare one validated saved report with one current report."""
    baseline_home = str(previous.scan.get("home", ""))
    current_home = str(current.scan.get("home", ""))
    warnings: list[str] = []
    if previous.meta.skill_lens_version != current.meta.skill_lens_version:
        warnings.append(
            f"Saved report was written by Skill Lens {previous.meta.skill_lens_version}; "
            f"this run is {current.meta.skill_lens_version}."
        )
    if previous.meta.platform != current.meta.platform:
        warnings.append(
            f"Saved report was written on {previous.meta.platform}; "
            f"this run is on {current.meta.platform}."
        )
    if baseline_home != current_home:
        warnings.append(
            f"Saved report was for home '{baseline_home}'; this run is for home '{current_home}'."
        )

    before_rows = _scan_rows(previous)
    after_rows = _scan_rows(current)
    before_by_key = {_row_key(row): row for row in before_rows}
    after_by_key = {_row_key(row): row for row in after_rows}

    added = tuple(_copy_presence(row) for row in after_rows if _row_key(row) not in before_by_key)
    removed = tuple(_copy_presence(row) for row in before_rows if _row_key(row) not in after_by_key)

    changed: list[ContentChange] = []
    coverage: list[AgentCoverageChange] = []
    unverified: list[UnverifiedChange] = []
    for after_row in after_rows:
        key = _row_key(after_row)
        before_row = before_by_key.get(key)
        if before_row is None:
            continue
        name = str(after_row.get("name", before_row.get("name", "")))
        canonical = key
        before_hash = before_row.get("content_hash")
        after_hash = after_row.get("content_hash")
        before_complete = before_row.get("traversal_complete", True) is True
        after_complete = after_row.get("traversal_complete", True) is True
        before_has_hash = isinstance(before_hash, str) and bool(before_hash)
        after_has_hash = isinstance(after_hash, str) and bool(after_hash)
        if not before_complete or not after_complete:
            sides: list[str] = []
            if not before_complete:
                sides.append("the saved report")
            if not after_complete:
                sides.append("this run")
            reason = "Traversal was incomplete in " + " and ".join(sides) + "."
            unverified.append(UnverifiedChange(name=name, canonical_path=canonical, reason=reason))
        elif not before_has_hash or not after_has_hash:
            missing = (
                "both reports"
                if not before_has_hash and not after_has_hash
                else ("the saved report" if not before_has_hash else "this run")
            )
            unverified.append(
                UnverifiedChange(
                    name=name,
                    canonical_path=canonical,
                    reason=f"Content hash is missing from {missing}.",
                )
            )
        elif before_hash != after_hash:
            assert isinstance(before_hash, str) and isinstance(after_hash, str)
            changed.append(
                ContentChange(
                    name=name,
                    scope=str(after_row.get("scope", "")),
                    canonical_path=canonical,
                    before_hash=before_hash,
                    after_hash=after_hash,
                )
            )

        before_agents = set(_agent_set(before_row))
        after_agents = set(_agent_set(after_row))
        lost = tuple(sorted(before_agents - after_agents))
        gained = tuple(sorted(after_agents - before_agents))
        if lost or gained:
            coverage.append(
                AgentCoverageChange(
                    name=name,
                    canonical_path=canonical,
                    lost_agents=lost,
                    gained_agents=gained,
                )
            )

    return ChangesReport(
        baseline=_snapshot(previous, baseline_home),
        current=_snapshot(current, current_home),
        warnings=tuple(warnings),
        added=added,
        removed=removed,
        changed=tuple(changed),
        newly_broken=_finding_deltas(previous.doctor.findings, current.doctor.findings, added=True),
        fixed=_finding_deltas(previous.doctor.findings, current.doctor.findings, added=False),
        agent_coverage=tuple(coverage),
        unverified=tuple(unverified),
    )


def run_changes(
    against: Path,
    cwd: Path | None = None,
    *,
    registry: dict[str, AgentDefinition] | None = None,
    generated_at: datetime | None = None,
    platform_text: str | None = None,
) -> ChangesReport:
    """Validate the saved report, then compute one current report and compare."""
    previous = load_baseline_report(against)
    current = run_report(
        cwd=cwd,
        registry=registry,
        generated_at=generated_at,
        platform_text=platform_text,
    )
    return build_changes_report(previous, current)


__all__ = [
    "BaselineReportError",
    "build_changes_report",
    "load_baseline_report",
    "run_changes",
]
