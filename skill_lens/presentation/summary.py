"""Plain-language overviews for scan, Doctor and the Home header (issue #25).

These are pure presentation helpers over existing models: no discovery, no
extra diagnostics and no changes to JSON contracts. Each overview is at most
two short sentences and states only counts already computed by the engines.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from skill_lens.core.scanner import ScanSummary
from skill_lens.models.doctor import DoctorReport


def _count_word(count: int, singular: str, plural: str | None = None) -> str:
    return f"{count} {singular if count == 1 else (plural or singular + 's')}"


def scan_summary_text(
    summary: ScanSummary,
    *,
    unreadable: int | Sequence[Any] = 0,
    filtered: bool = False,
) -> str:
    """Plain overview of an existing ScanSummary.

    ``unreadable`` accepts either a count or the report's unreadable-root
    sequence. Unreadable roots add a second sentence so the counts never imply
    complete access. ``filtered`` states that the counts describe the active
    filter view rather than the whole home.
    """
    copies = summary.total_skills
    agents = len(summary.detected_agents)
    copy_text = _count_word(copies, "skill copy", "skill copies")
    agent_text = _count_word(agents, "agent")
    if copies > 0 and agents == 0:
        shown = "it is" if copies == 1 else "they are"
        if filtered:
            first = (
                f"Showing {copy_text} for the active filters; "
                f"{shown} reachable, but no agents are detected."
            )
        else:
            first = f"Found {copy_text}; {shown} reachable, but no agents are detected."
    elif filtered:
        first = f"Showing {copy_text} across {agent_text} for the active filters."
    else:
        first = f"Found {copy_text} across {agent_text}."
    unreadable_count = unreadable if isinstance(unreadable, int) else len(unreadable)
    if unreadable_count > 0:
        verb = "was" if unreadable_count == 1 else "were"
        root_text = _count_word(unreadable_count, "root")
        second = f"{root_text} {verb} unreadable, so totals may be incomplete."
        return f"{first} {second}"
    return first


def doctor_summary_text(report: DoctorReport) -> str:
    """Plain overview of an existing DoctorReport: errors, warnings and notes."""
    counts = report.counts_by_severity()
    errors = counts["error"]
    warnings = counts["warning"]
    notes = counts["info"]
    if errors == 0 and warnings == 0:
        first = "No problems found."
    else:
        parts: list[str] = []
        if errors:
            parts.append(_count_word(errors, "error"))
        if warnings:
            parts.append(_count_word(warnings, "warning"))
        total = errors + warnings
        verb = "needs" if total == 1 else "need"
        first = f"{' and '.join(parts)} {verb} attention."
    if notes:
        verb = "is" if notes == 1 else "are"
        note_text = _count_word(notes, "informational note")
        return f"{first} There {verb} {note_text}."
    return first


__all__ = ["doctor_summary_text", "scan_summary_text"]
