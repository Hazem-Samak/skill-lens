"""Standalone HTML rendering for the combined ``skill-lens report`` document.

Pure presentation: no Rich, Typer, writes or disk access. All dynamic text is
HTML-escaped and no script, external asset or user-provided link is emitted.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from html import escape as _html_escape
from typing import Any

from skill_lens.models.compare import CompareReport
from skill_lens.models.enums import CompareRelation
from skill_lens.models.report import ReportModel
from skill_lens.presentation.state import SCOPE_LABEL
from skill_lens.presentation.text import safe_display_text

_SCOPE_LABELS = {scope.value: label for scope, label in SCOPE_LABEL.items()}


def _detected_ids(scan: dict[str, Any]) -> tuple[str, ...]:
    summary = scan.get("summary")
    if not isinstance(summary, dict):
        return ()
    raw = summary.get("detected_agents")
    if not isinstance(raw, (list, tuple)):
        return ()
    return tuple(str(agent_id) for agent_id in raw)


def _skills(scan: dict[str, Any]) -> tuple[dict[str, Any], ...]:
    raw = scan.get("skills")
    if not isinstance(raw, (list, tuple)):
        return ()
    return tuple(skill for skill in raw if isinstance(skill, dict))


def escape_html(value: str) -> str:
    """Escape one dynamic string for HTML text content (including quotes)."""
    return _html_escape(value, quote=True)


def _html_cell(value: object) -> str:
    """One escaped HTML table cell; ``None`` renders as an empty cell."""
    if value is None:
        return ""
    return escape_html(str(value))


def _html_path_cell(raw: object, display: Callable[[str], str]) -> str:
    """A display-collapsed, escaped, wrapping path cell; ``None`` stays empty."""
    if raw is None:
        return ""
    return f'<span class="path">{escape_html(display(str(raw)))}</span>'


def _html_safe_cell(value: object) -> str:
    """One escaped Compare cell with control characters replaced, like Markdown."""
    if value is None:
        return ""
    return escape_html(safe_display_text(str(value)))


def _html_safe_path_cell(raw: object, display: Callable[[str], str]) -> str:
    """A shortened, control-safe, escaped Compare path cell."""
    if raw is None:
        return ""
    return f'<span class="path">{escape_html(safe_display_text(display(str(raw))))}</span>'


def _html_table(
    caption: str,
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
) -> str:
    """A semantic HTML table with a caption, header cells and pre-escaped cells."""
    lines = [
        "<table>",
        f"  <caption>{escape_html(caption)}</caption>",
        "  <thead>",
        "    <tr>" + "".join(f"<th>{escape_html(header)}</th>" for header in headers) + "</tr>",
        "  </thead>",
        "  <tbody>",
    ]
    for row in rows:
        lines.append("    <tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>")
    lines.extend(["  </tbody>", "</table>"])
    return "\n".join(lines)


def _indent_html(block: str, spaces: int = 2) -> str:
    prefix = " " * spaces
    return "\n".join(prefix + line for line in block.splitlines())


def _html_metadata_section(model: ReportModel, display: Callable[[str], str]) -> list[str]:
    scan = model.scan
    rows = [
        [_html_cell("Generated (UTC)"), _html_cell(model.meta.generated_at)],
        [_html_cell("Skill Lens version"), _html_cell(model.meta.skill_lens_version)],
        [_html_cell("Platform"), _html_cell(model.meta.platform)],
        [_html_cell("Home"), _html_path_cell(scan.get("home"), display)],
        [_html_cell("Cwd"), _html_path_cell(scan.get("cwd"), display)],
    ]
    return [
        "<h2>Metadata</h2>",
        _html_table("Report metadata", ("Field", "Value"), rows),
    ]


def _html_detected_section(model: ReportModel, detected: tuple[str, ...]) -> list[str]:
    lines = ["<h2>Detected agents</h2>"]
    if not detected:
        lines.append("<p>No agents detected on this machine.</p>")
        return lines
    summaries = {str(agent["id"]): agent for agent in model.agents}
    rows: list[tuple[str, ...]] = []
    for agent_id in detected:
        summary = summaries.get(agent_id)
        if summary is None:
            rows.append((_html_cell(agent_id), "", "", "", ""))
            continue
        rows.append(
            (
                _html_cell(summary["id"]),
                _html_cell(summary["name"]),
                _html_cell(summary["collision_policy"]),
                _html_cell(summary["policy_evidence"]),
                _html_cell(summary["roots"]),
            )
        )
    lines.append(
        _html_table(
            "Detected agents",
            ("Agent", "Name", "Collision policy", "Evidence", "Roots"),
            rows,
        )
    )
    return lines


def _html_known_agents_section(model: ReportModel, detected: tuple[str, ...]) -> list[str]:
    rows = [
        (
            _html_cell(agent["id"]),
            _html_cell(agent["name"]),
            _html_cell(agent["collision_policy"]),
            _html_cell(agent["policy_evidence"]),
            _html_cell(agent["roots"]),
            "yes" if str(agent["id"]) in detected else "no",
        )
        for agent in model.agents
    ]
    table = _html_table(
        "Known agents and precedence",
        ("Agent", "Name", "Collision policy", "Evidence", "Roots", "Detected"),
        rows,
    )
    return [
        "<h2>Known agents and precedence</h2>",
        '<details class="known-agents" open>',
        f"  <summary>Agents and precedence ({len(model.agents)})</summary>",
        _indent_html(table),
        "</details>",
    ]


def _html_library_section(model: ReportModel) -> list[str]:
    summary = model.scan.get("summary")
    values: dict[str, Any] = summary if isinstance(summary, dict) else {}
    rows = [
        [
            _html_cell("Canonical library (user-scope skills)"),
            _html_cell(values.get("canonical_skill_count")),
        ],
        [_html_cell("Project skills"), _html_cell(values.get("project_skills"))],
        [_html_cell("System skills"), _html_cell(values.get("system_skills"))],
        [_html_cell("Plugin skills"), _html_cell(values.get("plugin_skills"))],
        [_html_cell("Total skills (all scopes)"), _html_cell(values.get("total_skills"))],
        [_html_cell("Symlink entrypoints"), _html_cell(values.get("symlink_entrypoints"))],
    ]
    return [
        "<h2>Canonical library summary</h2>",
        _html_table("Canonical library summary", ("Measure", "Value"), rows),
    ]


def _html_state_cell(skill: dict[str, Any]) -> str:
    parse_status = str(skill.get("parse_status") or "")
    health_status = str(skill.get("health_status") or "")
    if health_status in ("", "ok"):
        return escape_html(parse_status)
    return escape_html(f"{parse_status} ({health_status})")


def _html_inventory_section(model: ReportModel, display: Callable[[str], str]) -> list[str]:
    detected = _detected_ids(model.scan)
    skills = _skills(model.scan)
    lines = ["<h2>Per-agent skill inventory</h2>"]
    if not detected:
        lines.append("<p>No skills detected on this machine.</p>")
        return lines
    for agent_id in detected:
        owned = [skill for skill in skills if agent_id in (skill.get("agents") or ())]
        lines.append('<details class="agent" open>')
        lines.append(f"  <summary><h3>{escape_html(agent_id)}</h3></summary>")
        if not owned:
            lines.append("  <p>No skills for this agent.</p>")
            lines.append("</details>")
            continue
        rows = [
            (
                _html_cell(skill.get("name")),
                _html_cell(_SCOPE_LABELS.get(str(skill.get("scope") or ""), skill.get("scope"))),
                _html_cell(skill.get("variant_label")),
                _html_state_cell(skill),
                _html_cell(skill.get("description")),
                _html_path_cell(skill.get("canonical_path"), display),
            )
            for skill in owned
        ]
        table = _html_table(
            f"Skills for {agent_id}",
            (
                "Name",
                "Scope",
                "Variant",
                "State",
                "Description",
                "Canonical path",
            ),
            rows,
        )
        lines.append(_indent_html(table))
        lines.append("</details>")
    return lines


def _html_doctor_section(model: ReportModel, display: Callable[[str], str]) -> list[str]:
    findings = model.doctor.findings
    lines = ["<h2>Doctor findings</h2>"]
    if not findings:
        lines.append("<p>No findings.</p>")
        return lines
    rows = [
        (
            '<span class="severity severity-'
            f'{escape_html(finding.severity.value)}">'
            f"{escape_html(finding.severity.value)}</span>",
            _html_cell(finding.evidence.value),
            _html_cell(finding.rule_id),
            _html_cell(finding.code),
            _html_cell(finding.message),
            _html_path_cell(finding.path, display),
            _html_cell(finding.detail),
        )
        for finding in findings
    ]
    table = _html_table(
        "Doctor findings",
        ("Severity", "Evidence", "Rule", "Code", "Message", "Path", "Detail"),
        rows,
    )
    lines.extend(
        [
            '<details class="doctor-findings" open>',
            f"  <summary>Findings ({len(findings)})</summary>",
            _indent_html(table),
            "</details>",
        ]
    )
    suggestions = [finding for finding in findings if finding.suggestion is not None]
    if suggestions:
        lines.extend(
            [
                '<details class="suggestions" open>',
                f"  <summary>Suggestions ({len(suggestions)})</summary>",
                "  <ul>",
            ]
        )
        for finding in suggestions:
            lines.append(
                "    <li>"
                f"<strong>{escape_html(finding.code)}</strong>: "
                f"{escape_html(finding.suggestion or '')}"
                "</li>"
            )
        lines.extend(["  </ul>", "</details>"])
    return lines


def _html_compare_section(compare: CompareReport, display: Callable[[str], str]) -> list[str]:
    counts = compare.counts_by_relation()
    count_rows = [
        [_html_cell(relation.value), _html_cell(counts[relation.value])]
        for relation in CompareRelation
    ]
    lines = [
        "<h2>Compare highlights</h2>",
        "<p>Comparing "
        f"<strong>{_html_safe_cell(compare.agent_a_name)}</strong> "
        f"({_html_safe_cell(compare.agent_a)}) with "
        f"<strong>{_html_safe_cell(compare.agent_b_name)}</strong> "
        f"({_html_safe_cell(compare.agent_b)}).</p>",
        _html_table("Compare relation counts", ("Relation", "Count"), count_rows),
    ]
    rows = [
        (
            _html_safe_cell(entry.name),
            _html_safe_cell(entry.relation.value),
            _html_safe_path_cell(entry.path_a, display),
            _html_safe_path_cell(entry.path_b, display),
        )
        for entry in compare.entries
        if entry.relation is not CompareRelation.SHARED
    ]
    if rows:
        lines.append(
            _html_table("Compare entries", ("Skill", "Relation", "Path A", "Path B"), rows)
        )
    if compare.notes:
        lines.append("<p>Notes:</p>")
        lines.append("<ul>")
        lines.extend(f"  <li>{_html_safe_cell(note)}</li>" for note in compare.notes)
        lines.append("</ul>")
    return lines


_HTML_STYLE = """
:root {
  color-scheme: light dark;
  --bg: #ffffff;
  --fg: #1f2328;
  --muted: #57606a;
  --surface: #f6f8fa;
  --border: #d0d7de;
  --accent: #0b5cad;
  --error: #b42318;
  --warning: #8a4b00;
  --info: #0969da;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0d1117;
    --fg: #e6edf3;
    --muted: #9da7b3;
    --surface: #161b22;
    --border: #30363d;
    --accent: #79c0ff;
    --error: #ff8b82;
    --warning: #f0b429;
    --info: #79c0ff;
  }
}
* { box-sizing: border-box; }
body {
  margin: 0;
  background: var(--bg);
  color: var(--fg);
  font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
  line-height: 1.5;
}
main { max-width: 1100px; margin: 0 auto; padding: 1.5rem; }
h1, h2, h3 { line-height: 1.25; }
h2 { margin-top: 1.75rem; border-bottom: 1px solid var(--border); padding-bottom: 0.2rem; }
table { border-collapse: collapse; width: 100%; margin: 0.75rem 0 1.25rem; }
caption { text-align: left; font-weight: 600; padding: 0.25rem 0; }
th, td {
  border: 1px solid var(--border);
  padding: 0.4rem 0.55rem;
  text-align: left;
  vertical-align: top;
  overflow-wrap: anywhere;
  word-break: break-word;
}
th { background: var(--surface); }
.path { overflow-wrap: anywhere; word-break: break-word; }
details {
  border: 1px solid var(--border);
  border-radius: 0.35rem;
  padding: 0.35rem 0.6rem;
  margin: 0.65rem 0;
  background: var(--surface);
}
summary { cursor: pointer; font-weight: 600; color: var(--accent); }
summary h3 { display: inline; font-size: 1rem; margin: 0; color: inherit; }
.severity { font-weight: 700; }
.severity-error { color: var(--error); }
.severity-warning { color: var(--warning); }
.severity-info { color: var(--info); }
p, ul { margin: 0.5rem 0; }
li { overflow-wrap: anywhere; }
""".strip()


def html_text(model: ReportModel, display: Callable[[str], str]) -> str:
    """Render one report as a standalone HTML document, without a trailing newline.

    The emission layer adds exactly one trailing newline. All dynamic text is
    escaped; styles are inline and no script, external asset or user-provided
    link is emitted.
    """
    detected = _detected_ids(model.scan)
    body: list[str] = ["<h1>Skill Lens Report</h1>"]
    body.extend(_html_metadata_section(model, display))
    body.extend(_html_detected_section(model, detected))
    body.extend(_html_known_agents_section(model, detected))
    body.extend(_html_library_section(model))
    body.extend(_html_inventory_section(model, display))
    body.extend(_html_doctor_section(model, display))
    if model.compare is not None:
        body.extend(_html_compare_section(model.compare, display))
    lines = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        "<title>Skill Lens Report</title>",
        "<style>",
        _HTML_STYLE,
        "</style>",
        "</head>",
        "<body>",
        "<main>",
        *body,
        "</main>",
        "</body>",
        "</html>",
    ]
    return "\n".join(lines)


__all__ = ["escape_html", "html_text"]
