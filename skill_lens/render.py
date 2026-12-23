"""Rich presentation layer.

Formatting only: every function here takes an already-computed model and turns
it into terminal output. Descriptions are escaped with
``rich.markup.escape`` so skill text can never inject markup.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

from rich import box
from rich.cells import cell_len
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table
from rich.text import Text

from skill_lens.core import paths
from skill_lens.core.oscompat import needs_modern_windows_console
from skill_lens.core.scanner import ScanReport
from skill_lens.core.search import refit, refit_at
from skill_lens.models.changes import ChangesReport, FindingChange
from skill_lens.models.compare import CompareReport
from skill_lens.models.diff import DiffCopy, DiffFile, DiffReport
from skill_lens.models.doctor import DoctorReport
from skill_lens.models.enums import Severity
from skill_lens.models.matrix import MatrixReport
from skill_lens.models.resolution import ResolutionReport, WhyEnvelope
from skill_lens.models.search import LookupState, SearchHit, SearchReport
from skill_lens.presentation import (
    BASELINE_LABEL,
    BINARY_MARKER,
    COMPARE_EMPTY_TEXT,
    COPIES_LABEL,
    NOTE_LABEL,
    RELATION_LABEL,
    SCOPE_LABEL,
    STATE_MARK,
    STATE_STYLE,
    NoticeParts,
    baseline_text,
    copy_body,
    copy_heading,
    copy_truncation_notice,
    doctor_summary_text,
    file_notice,
    needs_listing,
    no_differences_message,
    not_found_message,
    report_truncation_notice,
    safe_display_text,
    scan_summary_text,
    unified_text,
)
from skill_lens.presentation.side_by_side import (
    SIDE_BY_SIDE_FALLBACK_NOTICE,
    SIDE_BY_SIDE_MIN_WIDTH,
    side_by_side_file_lines,
)
from skill_lens.registry.loader import AgentDefinition


def _safe(value: str) -> str:
    """Skill-derived text with control characters shown as ``?``, never emitted."""
    return safe_display_text(value)


def _safe_file(file: DiffFile) -> DiffFile:
    """A copy of ``file`` whose path and diff lines carry no control characters.

    Newline characters are replaced here too: ``unified_text`` adds the real
    line breaks, so a newline hidden in a path or hunk line cannot forge an
    extra diff line.
    """
    safe_hunks = tuple(
        replace(hunk, lines=tuple(_safe(line) for line in hunk.lines)) for hunk in file.hunks
    )
    return replace(file, path=_safe(file.path), hunks=safe_hunks)


def make_console(*, stderr: bool = False) -> Console:
    """Build one of Skill Lens's own Rich consoles.

    ``emoji=False`` is always passed so literal shortcodes such as ``:100:`` in
    skill text are never rewritten into emoji characters.

    On macOS/Linux this is ``Console(emoji=False)`` (or the ``stderr=True``
    form). On Windows a console whose stream is not a real console (a pipe, a
    file, ``NUL``) also gets ``legacy_windows=False`` so tables keep the same
    boxes as on macOS/Linux; nothing else is passed.
    """
    if needs_modern_windows_console(sys.stderr if stderr else sys.stdout):
        return (
            Console(stderr=True, emoji=False, legacy_windows=False)
            if stderr
            else Console(emoji=False, legacy_windows=False)
        )
    return Console(stderr=True, emoji=False) if stderr else Console(emoji=False)


def _short(path: str) -> str:
    """Collapse the effective home directory to ``~`` for display."""
    return paths.display(_safe(path))


def render_scan(
    report: ScanReport,
    console: Console | None = None,
    *,
    filtered: bool = False,
) -> None:
    """Render a scan report as an overview line, summary panel and table."""
    console = console or make_console()
    console.print(
        Text(scan_summary_text(report.summary, unreadable=report.unreadable, filtered=filtered))
    )
    console.print()
    summary = report.summary
    agents = ", ".join(summary.detected_agents) or "none"
    body = (
        f"[bold]Detected Agents:[/bold] {escape(_safe(agents))}\n"
        f"[bold]Canonical Library:[/bold] {summary.canonical_skill_count} skills "
        f"([bold]{summary.symlink_entrypoints}[/bold] symlink entrypoints)\n"
        f"[bold]Local Project Skills:[/bold] {summary.project_skills}  "
        f"[bold]System/Bundled:[/bold] {summary.system_skills}  "
        f"[bold]Plugin Skills:[/bold] {summary.plugin_skills}"
    )
    console.print(
        Panel(
            Text.from_markup(body, emoji=False),
            title="Skill Lens: Discovered Skills",
            expand=False,
        )
    )

    table = Table(show_header=True, header_style="bold")
    table.add_column("Skill Name")
    table.add_column("Scope")
    table.add_column("Status")
    table.add_column("Canonical Path", overflow="fold")
    table.add_column("Active Entrypoints")
    for skill in report.skills:
        if skill.traversal_complete and skill.parse_status == "valid":
            status_text = "valid"
        elif not skill.traversal_complete:
            reason = skill.error_reason or "denied"
            status_text = f"unreadable ({reason})"
        else:
            reason = (
                f" ({skill.error_reason})"
                if skill.error_reason and skill.error_reason != skill.parse_status
                else ""
            )
            status_text = f"{skill.parse_status}{reason}"
        table.add_row(
            Text(_safe(skill.name)),
            Text(_safe(SCOPE_LABEL.get(skill.scope, skill.scope.value))),
            Text(_safe(status_text)),
            Text(_safe(_short(skill.canonical_path))),
            Text(_safe(", ".join(skill.agents))),
        )
    console.print(table)

    if report.unreadable:
        console.print("[yellow]Unreadable roots:[/yellow]")
        for item in report.unreadable:
            console.print(
                f"  [yellow]![/yellow] {escape(_safe(item['path']))} "
                f"({escape(_safe(item['detail']))})",
                emoji=False,
            )


def render_why(report: ResolutionReport, console: Console | None = None) -> None:
    """Render a resolution report as a header panel plus one block per copy."""
    console = console or make_console()
    header = (
        f"[bold]Agent:[/bold] {escape(_safe(report.agent_name))}\n"
        f"[bold]Working Dir:[/bold] {escape(_safe(paths.display(_safe(report.cwd))))}\n"
        f"[bold]Collision Policy:[/bold] {escape(_safe(report.collision_policy))} "
        f"({escape(_safe(report.policy_evidence.value))})"
    )
    console.print(
        Panel(
            Text.from_markup(header, emoji=False),
            title=Text(f"Resolution: '{_safe(report.skill_name)}' for {_safe(report.agent_name)}"),
            expand=False,
        )
    )
    console.print(f"Headline: [{STATE_STYLE[report.headline]}]{report.headline.value}[/]")
    console.print()

    if not report.candidates:
        console.print(
            Text.from_markup(
                "[yellow]No copies of this skill name were found in any of "
                f"{escape(_safe(report.agent_name))}'s search roots.[/yellow]",
                emoji=False,
            )
        )
        console.print()

    for candidate in report.candidates:
        style = STATE_STYLE[candidate.state]
        mark = STATE_MARK[candidate.state]
        installation = candidate.installation
        title = Text()
        title.append(f"{mark} ", style=style)
        title.append(f"[{candidate.state.value}]", style=style)
        if installation.variant_label:
            title.append(_safe(f"  Variant {installation.variant_label}"), style=style)
        console.print(title)
        console.print(
            f"  Path:   {escape(_safe(paths.display(_safe(installation.canonical_path))))}",
            emoji=False,
        )
        # Only worth a second line when the entrypoint is genuinely a *different*
        # path -- comparing resolved paths avoids printing a link to the same
        # file twice when a parent directory is a symlink.
        try:
            same_location = paths.same_location(
                installation.entrypoint_path, installation.canonical_path
            )
        except ValueError:
            # A malformed path (an embedded NUL) cannot be inspected by Path();
            # compare the sanitized value instead of crashing the renderer.
            same_location = paths.same_location(
                _safe(installation.entrypoint_path), _safe(installation.canonical_path)
            )
        if not same_location:
            console.print(
                f"  Link:   {escape(_safe(paths.display(_safe(installation.entrypoint_path))))}",
                emoji=False,
            )
        console.print(f"  Reason: {escape(_safe(candidate.reason))}", emoji=False)
        console.print(
            f"  Rule:   {escape(_safe(candidate.rule_id))} "
            f"(Evidence: {escape(_safe(candidate.evidence.value))})",
            emoji=False,
        )
        if installation.content_hash:
            console.print(
                f"  Hash:   {escape(_safe(installation.content_hash[:23]))}...",
                emoji=False,
            )
        console.print()

    for note in report.notes:
        console.print(f"[yellow]Note:[/yellow] {escape(_safe(note))}", emoji=False)


def render_why_envelope(envelope: WhyEnvelope, console: Console | None = None) -> None:
    """Render every reaching agent's detailed block using the existing why renderer."""
    console = console or make_console()
    if not envelope.reports:
        console.print(
            Text(
                f"No copies of '{_safe(envelope.skill_name)}' were found in any"
                " agent's search roots.",
                style="yellow",
            )
        )
        return
    for index, report in enumerate(envelope.reports):
        if index:
            console.print()
        render_why(report, console)


def render_agents(agents: Sequence[AgentDefinition], console: Console | None = None) -> None:
    """Render the known agent definitions as a table.

    Lives here rather than in ``cli.py`` so that every Rich layout in the tool
    sits in one module and the command layer stays presentation-free.
    """
    console = console or make_console()
    table = Table(show_header=True, header_style="bold")
    table.add_column("Agent")
    table.add_column("ID")
    table.add_column("Collision Policy")
    table.add_column("Evidence")
    table.add_column("Roots", justify="right")
    for agent in agents:
        table.add_row(
            Text(_safe(agent.name)),
            Text(_safe(agent.id)),
            Text(_safe(agent.collision_policy)),
            Text(_safe(agent.policy_evidence.value)),
            Text(str(len(agent.roots))),
        )
    console.print(table)


# --- diff ------------------------------------------------------------------


def _copy_heading(copy: DiffCopy, *, baseline_exists: bool) -> Text:
    """One copy's heading line: marker, Variant letter, path, scope, status."""
    parts = copy_heading(
        copy,
        baseline_exists=baseline_exists,
        display_path=paths.display(_safe(copy.path)),
    )
    return Text.from_markup(
        f"[{parts.style}]{parts.mark}[/] {escape(_safe(parts.path))}"
        f"{escape(_safe(parts.variant))}"
        f" [dim]({escape(_safe(parts.scope))}, {escape(_safe(parts.parse_status))})[/dim]"
        f"  [{parts.style}]{escape(_safe(parts.status))}[/]",
        emoji=False,
    )


def _render_file(
    file: DiffFile,
    console: Console,
    *,
    side_by_side: bool = False,
    width: int | None = None,
) -> None:
    kind = f" [red]{BINARY_MARKER}[/red]" if file.is_binary else ""
    console.print(
        f"  [bold]{escape(_safe(file.path))}[/bold] "
        f"[yellow]{escape(_safe(file.change.value))}[/yellow]{kind}",
        emoji=False,
    )
    notice = file_notice(file)
    if notice is not None:
        # A binary payload and a text file with no printable hunk both stop here:
        # the notice says why, and the content is never printed.
        console.print(f"    [dim]{escape(_safe(notice))}[/dim]", emoji=False)
        return
    if side_by_side:
        # The layout rows are literal Text, so escaping is not re-parsed; the
        # shared pure helper already replaced controls and expanded tabs.
        available = console.width if width is None else width
        styles = {"header": "bold", "hunk": "cyan", "marker": "yellow"}
        for row in side_by_side_file_lines(file, available):
            console.print(
                Text(row.text, style=styles.get(row.kind, "")),
                soft_wrap=True,
                emoji=False,
            )
        return
    # ``Syntax`` hands the body to Pygments and never parses Rich markup, so file
    # content cannot inject markup -- the guarantee ``escape()`` provides for the
    # paths above. Escaping here instead would print literal backslashes, because
    # Pygments treats them as ordinary characters. Control characters in the path
    # and hunk lines are replaced first so no raw escape sequence can ride through
    # the lexer to the terminal.
    console.print(
        Syntax(
            unified_text(_safe_file(file)),
            "diff",
            background_color="default",
            indent_guides=False,
        )
    )


def _no_differences_message(report: DiffReport) -> str:
    """The headline when nothing differs -- which is not the same as 'identical'.

    With no baseline nothing was compared at all, so the honest headline is that
    no comparison happened, not that the copies match.
    """
    notice = no_differences_message(report)
    return (
        f"[{notice.style}]{escape(_safe(notice.label))}[/{notice.style}]"
        f"{escape(_safe(notice.body))}"
    )


def _notice_line(notice: NoticeParts, *, indent: str = "") -> str:
    """One notice banner, styled by its part and never parsing its body."""
    label = f"[{notice.style}]{escape(_safe(notice.label))}[/{notice.style}]"
    return f"{indent}{label}{escape(_safe(notice.body))}"


def _print_notes(report: DiffReport, console: Console) -> None:
    for note in report.notes:
        console.print(f"[yellow]{NOTE_LABEL}[/yellow] {escape(_safe(note))}", emoji=False)


def render_diff(
    report: DiffReport,
    console: Console | None = None,
    *,
    side_by_side: bool = False,
) -> None:
    """Render a diff report: a summary panel, then one block per copy.

    Formatting only -- every decision (which copy is the baseline, what differs,
    what was truncated) is already recorded in the model. ``side_by_side`` asks
    for the two-column layout; below 100 available columns, or for identical /
    single / missing reports, the ordinary unified output is used (with one
    notice only when differing copies would have been shown side by side).
    """
    console = console or make_console()

    if not report.found:
        # The model's note says the same thing for ``--json`` consumers, where it
        # travels with the data; printing it here as well would just repeat this.
        console.print(f"[yellow]{escape(_safe(not_found_message(report)))}[/yellow]", emoji=False)
        return

    baseline = next((copy for copy in report.copies if copy.is_baseline), None)
    baseline_display = paths.display(_safe(baseline.path)) if baseline is not None else None
    header = (
        f"[bold]{COPIES_LABEL}[/bold] {len(report.copies)}\n"
        f"[bold]{BASELINE_LABEL}[/bold] "
        f"{escape(_safe(baseline_text(baseline, display_path=baseline_display)))}"
    )
    console.print(
        Panel(
            Text.from_markup(header, emoji=False),
            title=Text(f"Diff: '{_safe(report.skill_name)}'"),
            expand=False,
        )
    )
    console.print()

    active_side_by_side = (
        side_by_side and report.has_differences and console.width >= SIDE_BY_SIDE_MIN_WIDTH
    )
    fallback_notice = (
        side_by_side and report.has_differences and console.width < SIDE_BY_SIDE_MIN_WIDTH
    )
    if fallback_notice:
        console.print(_notice_line(SIDE_BY_SIDE_FALLBACK_NOTICE), emoji=False)
        console.print()

    # A report with no baseline states its reason in the headline below, and the
    # model's note says the same thing for ``--json`` consumers -- so the terminal
    # skips it rather than repeating itself.
    show_notes = report.baseline_path is not None

    if not report.has_differences:
        console.print(_no_differences_message(report), emoji=False)
        if not needs_listing(report):
            if show_notes:
                _print_notes(report, console)
            return
        console.print()

    baseline_exists = report.baseline_path is not None
    for copy in report.copies:
        console.print(_copy_heading(copy, baseline_exists=baseline_exists))
        body = copy_body(copy, baseline_exists=baseline_exists)
        if body is not None:
            console.print(f"  [dim]{escape(_safe(body))}[/dim]", emoji=False)
        else:
            for file in copy.files:
                _render_file(
                    file,
                    console,
                    side_by_side=active_side_by_side,
                    width=console.width,
                )
        truncation = copy_truncation_notice(copy)
        if truncation is not None:
            console.print(_notice_line(truncation, indent="  "), emoji=False)
        console.print()

    truncation = report_truncation_notice(report)
    if truncation is not None:
        console.print(_notice_line(truncation), emoji=False)
    if show_notes:
        _print_notes(report, console)


_SEVERITY_STYLE = {
    Severity.ERROR: "red",
    Severity.WARNING: "yellow",
    Severity.INFO: "dim",
}

_SEVERITY_MARK = {
    Severity.ERROR: "✗",
    Severity.WARNING: "!",
    Severity.INFO: "i",
}


def render_doctor(
    report: DoctorReport,
    console: Console | None = None,
    *,
    suggest: bool = False,
) -> None:
    """Render a doctor report: one line per finding, sorted by severity.

    Formatting only -- the model already sorted findings and phrased every
    message; this chooses colours and marks. ``suggest`` adds the advisory
    hint from the finding, never a new diagnosis or a repair command.
    """
    console = console or make_console()
    console.print(Text(doctor_summary_text(report)))
    console.print()
    counts = report.counts_by_severity()
    verdict = (
        "No problems found."
        if report.healthy
        else (f"{counts['error']} error(s), {counts['warning']} warning(s), {counts['info']} info.")
    )
    header = (
        f"[bold]Home:[/bold] {escape(_safe(paths.display(_safe(report.home))))}\n"
        f"[bold]Cwd:[/bold] {escape(_safe(paths.display(_safe(report.cwd))))}\n"
        f"[bold]{escape(_safe(verdict))}[/bold]"
    )
    console.print(
        Panel(Text.from_markup(header, emoji=False), title="Skill Lens: Doctor", expand=False)
    )
    console.print()

    if not report.findings:
        console.print("[green]Skill folders look healthy.[/green]")
    for finding in report.findings:
        style = _SEVERITY_STYLE[finding.severity]
        mark = _SEVERITY_MARK[finding.severity]
        location = f" [dim]{escape(_safe(finding.path))}[/dim]" if finding.path else ""
        detail = f" [dim]({escape(_safe(finding.detail))})[/dim]" if finding.detail else ""
        console.print(
            f"[{style}]{mark}[/] {escape(_safe(finding.message))}{location}{detail}",
            emoji=False,
        )
        if suggest:
            hint = finding.suggestion
            contributors = report.contributors_for(finding)
            if hint is None and not contributors:
                if finding.severity is Severity.INFO:
                    continue
                hint = "Manual inspection needed."
            if hint is not None:
                console.print(f"[dim]Suggestion:[/dim] {escape(_safe(hint))}", emoji=False)
            if contributors:
                listed = ", ".join(f"'{name}' ({length:,})" for name, length in contributors)
                console.print(
                    f"[dim]Longest counted descriptions:[/dim] {escape(_safe(listed))}",
                    emoji=False,
                )


def render_compare(report: CompareReport, console: Console | None = None) -> None:
    """Render a pairwise capability comparison as a table grouped by relation."""
    console = console or make_console()
    counts = report.counts_by_relation()
    header = (
        f"[bold]A:[/bold] {escape(_safe(report.agent_a_name))} "
        f"({escape(_safe(report.agent_a))})  "
        f"[bold]B:[/bold] {escape(_safe(report.agent_b_name))} "
        f"({escape(_safe(report.agent_b))})\n"
        f"[bold]Shared:[/bold] {counts['shared']}  "
        f"[bold]Diverged:[/bold] {counts['diverged']}  "
        f"[bold]A only:[/bold] {counts['only_a']}  "
        f"[bold]B only:[/bold] {counts['only_b']}"
    )
    console.print(
        Panel(
            Text.from_markup(header, emoji=False),
            title=Text(f"Skill Lens: Compare {_safe(report.agent_a)} vs {_safe(report.agent_b)}"),
            expand=False,
        )
    )
    console.print()

    if not report.entries and not report.notes:
        console.print(f"[dim]{COMPARE_EMPTY_TEXT}[/dim]")
        return

    if report.entries:
        table = Table(show_header=True, header_style="bold")
        table.add_column("Skill Name")
        table.add_column("Relation")
        table.add_column("Path A", overflow="fold")
        table.add_column("Path B", overflow="fold")
        for entry in report.entries:
            label, style = RELATION_LABEL[entry.relation]
            table.add_row(
                Text(_safe(entry.name)),
                Text(label, style=style),
                Text(_safe(_short(entry.path_a))) if entry.path_a else Text("-"),
                Text(_safe(_short(entry.path_b))) if entry.path_b else Text("-"),
            )
        console.print(table)

    for note in report.notes:
        console.print(f"[yellow]Note:[/yellow] {escape(_safe(note))}", emoji=False)


def render_matrix(report: MatrixReport, console: Console | None = None) -> None:
    """Render one agent matrix with explicit unreachable markers.

    Every skill name, path, agent id and state goes through ``Text`` and the
    shared safe-text filter, so skill-derived text cannot inject markup or
    terminal control sequences. Columns fold at narrow widths; an unreachable
    cell is always the literal ``not reachable`` rather than a blank.
    """
    console = console or make_console()
    header = Text()
    header.append("Copies: ", style="bold")
    header.append(str(len(report.rows)))
    header.append("   Columns: ", style="bold")
    header.append(_safe(", ".join(report.agents)) if report.agents else "none")
    if report.only_diverged:
        header.append("\nOnly rows where at least two reachable agents differ.")
    console.print(
        Panel(
            header,
            title=Text("Skill Lens: Agent Matrix"),
            expand=False,
            box=box.SQUARE,
        )
    )
    console.print()

    if not report.rows:
        message = "No diverged skill copies." if report.only_diverged else "No skill copies found."
        console.print(Text(message, style="dim"))
    elif console.width < 7 * (len(report.agents) + 1):
        for row in report.rows:
            heading = Text()
            heading.append(_safe(row.name), style="bold")
            if row.variant_label:
                heading.append(_safe(f" [Variant {row.variant_label}]"), style="dim")
            console.print(heading)
            console.print(Text(_safe(f"  {_short(row.canonical_path)}"), style="dim"))
            for cell in row.cells:
                line = Text(f"  {cell.agent}: ")
                line.append(
                    _safe(cell.state_text),
                    style="dim" if not cell.reachable else "",
                )
                console.print(line)
            console.print()
    else:
        table = Table(show_header=True, header_style="bold", box=box.SQUARE)
        table.add_column("Skill", no_wrap=False, overflow="fold")
        for agent_id in report.agents:
            table.add_column(_safe(agent_id), no_wrap=False, overflow="fold", min_width=1)
        for row in report.rows:
            skill = Text()
            skill.append(_safe(row.name))
            if row.variant_label:
                skill.append(_safe(f" [Variant {row.variant_label}]"), style="dim")
            skill.append("\n")
            skill.append(_safe(_short(row.canonical_path)), style="dim")
            cells = [
                Text(_safe(cell.state_text))
                if cell.reachable
                else Text(_safe(cell.state_text), style="dim")
                for cell in row.cells
            ]
            table.add_row(skill, *cells)
        console.print(table)

    if report.unreadable:
        console.print(Text("Unreadable roots:", style="yellow"))
        for item in report.unreadable:
            line = Text("  ! ", style="yellow")
            line.append(_safe(f"{item['path']} ({item['detail']})"))
            console.print(line)


def _changes_short(path: str) -> str:
    """Collapse home lexically for report-derived paths without touching disk."""
    if path == "~" or path.startswith("~/"):
        return path
    root = paths.home()
    roots = (root, Path(os.path.realpath(str(root))))
    target = Path(path)
    for candidate in roots:
        try:
            relative = target.relative_to(candidate)
        except ValueError:
            continue
        return "~" if relative == Path(".") else f"~/{relative.as_posix()}"
    return path


def _finding_line(finding: FindingChange) -> Text:
    line = Text("  ")
    line.append(_safe(_changes_short(finding.path or finding.code)))
    line.append("  ")
    line.append(_safe(finding.message))
    return line


def render_changes(report: ChangesReport, console: Console | None = None) -> None:
    """Render a saved-report comparison in a fixed, safe group order."""
    console = console or make_console()
    console.print(
        Text(
            f"Compared with the report saved on {_safe(report.baseline.generated_at)} "
            f"(skill-lens {_safe(report.baseline.skill_lens_version)}).",
            style="bold",
        )
    )
    for warning in report.warnings:
        line = Text("Warning: ", style="yellow")
        line.append(_safe(warning))
        console.print(line)
    console.print()

    if not report.has_differences and not report.unverified:
        console.print(Text("No differences compared with the saved report.", style="green"))
        return
    if not report.has_differences:
        console.print(
            Text("No proven differences; some comparisons could not be verified.", style="yellow")
        )
        console.print()
    console.print(
        Text(
            f"Added {len(report.added)}  Removed {len(report.removed)}  "
            f"Changed {len(report.changed)}  Findings added {len(report.newly_broken)}  "
            f"Findings cleared {len(report.fixed)}  Agent coverage {len(report.agent_coverage)}"
        )
    )
    console.print()

    if report.added:
        console.print(Text(f"Added ({len(report.added)})", style="bold"))
        for added_item in report.added:
            line = Text(f"  {_safe(_changes_short(added_item.canonical_path))}")
            if added_item.agents:
                line.append(_safe(f"  reached by: {', '.join(added_item.agents)}"), style="dim")
            console.print(line)
        console.print()
    if report.removed:
        console.print(Text(f"Removed ({len(report.removed)})", style="bold"))
        for removed_item in report.removed:
            line = Text(f"  {_safe(_changes_short(removed_item.canonical_path))}")
            if removed_item.agents:
                line.append(
                    _safe(f"  previously reached by: {', '.join(removed_item.agents)}"),
                    style="dim",
                )
            console.print(line)
        console.print()
    if report.changed:
        console.print(Text(f"Changed ({len(report.changed)})", style="bold"))
        for changed_item in report.changed:
            console.print(
                Text(
                    f"  {_safe(_changes_short(changed_item.canonical_path))}  "
                    "contents differ from the saved report"
                )
            )
        console.print()

    damage_new = [finding for finding in report.newly_broken if finding.severity != "info"]
    info_new = [finding for finding in report.newly_broken if finding.severity == "info"]
    if damage_new:
        console.print(Text(f"Newly broken ({len(damage_new)})", style="bold"))
        for finding in damage_new:
            console.print(_finding_line(finding))
        console.print()
    if info_new:
        console.print(Text(f"New informational findings ({len(info_new)})", style="bold"))
        for finding in info_new:
            console.print(_finding_line(finding))
        console.print()

    damage_fixed = [finding for finding in report.fixed if finding.severity != "info"]
    info_fixed = [finding for finding in report.fixed if finding.severity == "info"]
    if damage_fixed:
        console.print(Text(f"Fixed ({len(damage_fixed)})", style="bold"))
        for finding in damage_fixed:
            console.print(_finding_line(finding))
        console.print()
    if info_fixed:
        console.print(Text(f"Informational findings cleared ({len(info_fixed)})", style="bold"))
        for finding in info_fixed:
            console.print(_finding_line(finding))
        console.print()

    if report.agent_coverage:
        console.print(Text(f"Agent coverage ({len(report.agent_coverage)})", style="bold"))
        for coverage_item in report.agent_coverage:
            pieces: list[str] = []
            if coverage_item.lost_agents:
                pieces.append(f"lost: {', '.join(coverage_item.lost_agents)}")
            if coverage_item.gained_agents:
                pieces.append(f"gained: {', '.join(coverage_item.gained_agents)}")
            console.print(
                Text(
                    f"  {_safe(_changes_short(coverage_item.canonical_path))}  "
                    f"{_safe('; '.join(pieces))}"
                )
            )
        console.print()

    if report.unverified:
        console.print(Text(f"Could not verify ({len(report.unverified)})", style="bold"))
        for unverified_item in report.unverified:
            console.print(
                Text(
                    f"  {_safe(_changes_short(unverified_item.canonical_path))}: "
                    f"{_safe(unverified_item.reason)}"
                )
            )


def _widest_line(cell: Text) -> int:
    """Display width of the longest line in a possibly multi-line cell."""
    return max((cell_len(line) for line in cell.plain.split("\n")), default=0)


def _state_cell(report: SearchReport, hit: SearchHit) -> Text:
    """The State or Agents/States cell, keeping aliases distinguishable.

    A selected agent's ordinary single-name answer stays the familiar compact
    state. When the copy resolves differently through several aliases, each
    alias name is shown, because a bare list of states would hide which name
    produced which answer. Without ``--agent``, one alias per agent keeps the
    compact ``agent: STATE`` form; several aliases are all named.
    """
    if report.agent is not None:
        selected = [state for state in hit.states if state.agent == report.agent]
        if len({state.state for state in selected}) > 1:
            return Text("\n".join(_safe(f"{state.name}: {state.state}") for state in selected))
        return Text(_safe(hit.state or "unknown"))
    if not hit.states:
        return Text(_safe(", ".join(hit.agents)) or "-")
    lines: list[str] = []
    by_agent: dict[str, list[LookupState]] = {}
    for state in hit.states:
        by_agent.setdefault(state.agent, []).append(state)
    for agent, aliases in by_agent.items():
        if len(aliases) == 1:
            lines.append(_safe(f"{agent}: {aliases[0].state}"))
        else:
            lines.extend(_safe(f"{agent}: {alias.name} {alias.state}") for alias in aliases)
    return Text("\n".join(lines))


def render_search(report: SearchReport, console: Console | None = None) -> None:
    """Render search results as a summary panel plus one table row per matching copy.

    Every piece of skill text, every path and the query itself goes into a
    ``Text`` object, never a markup string, so nothing a skill file contains can
    restyle the output or reach the terminal as an escape sequence. Excerpts
    are cut to the column width and state cells can use more than one line.
    Control characters (an ESC sequence hidden in a folder name, say) are
    replaced by ``?`` first, because ``Text`` alone would pass them through.
    """
    console = console or make_console()
    counts = report.counts()
    header = Text()
    header.append("Matches: ", style="bold")
    header.append(
        f"{report.total}  (name {counts['name']}, description {counts['description']}, "
        f"body {counts['body']})"
    )
    if report.agent is not None:
        header.append("\n")
        header.append("Agent: ", style="bold")
        header.append(_safe(f"{report.agent_name or report.agent} ({report.agent})"))
    query = _safe(report.query)
    title = Text.assemble("Skill Lens: Search '", query, "'")
    console.print(Panel(header, title=title, expand=False, box=box.SQUARE))
    console.print()

    if not report.results:
        console.print(Text.assemble("No skills match '", query, "'.", style="dim"))
    else:
        rows: list[tuple[Text, Text, Text, Text, str, int | None]] = []
        for hit in report.results:
            skill = Text(_safe(hit.name))
            if hit.frontmatter_name is not None:
                skill.append(_safe(f" ({hit.frontmatter_name})"), style="dim")
            fourth = _state_cell(report, hit)
            match_label = f"{hit.match.value} (fuzzy)" if hit.fuzzy else hit.match.value
            rows.append(
                (
                    skill,
                    Text(match_label, style="yellow" if hit.fuzzy else ""),
                    Text(SCOPE_LABEL.get(hit.scope, hit.scope.value)),
                    fourth,
                    hit.snippet,
                    hit.snippet_match_offset,
                )
            )
        fourth_header = "State" if report.agent is not None else "Agents / States"
        # Short columns get what their content needs, with the skill column capped
        # only where the frontmatter suffix can be abbreviated. The agent/state
        # column has no permanent cap: at a narrow width it folds, so every
        # reachable agent and state stays visible instead of disappearing behind
        # an ellipsis.
        widths = [
            min(24, max(len("Skill"), *(r[0].cell_len for r in rows))),
            max(len("description"), *(r[1].cell_len for r in rows)),
            max(len("Project"), *(r[2].cell_len for r in rows)),
        ]
        fourth_width = max(len(fourth_header), *(_widest_line(r[3]) for r in rows))
        borders = 3 * 5 + 1
        available = console.width - sum(widths) - borders - 12
        fourth_width = max(1, min(fourth_width, available))
        excerpt = max(12, console.width - sum(widths) - borders - fourth_width)
        table = Table(show_header=True, header_style="bold", box=box.SQUARE)
        for heading, width in zip(("Skill", "Match", "Scope"), widths, strict=True):
            table.add_column(heading, no_wrap=True, overflow="ellipsis", width=width)
        table.add_column(
            fourth_header,
            no_wrap=False,
            overflow="fold",
            width=fourth_width,
        )
        table.add_column("Excerpt", no_wrap=True, overflow="ellipsis", width=excerpt)
        for skill_cell, match_cell, scope_cell, fourth_cell, excerpt_text, match_offset in rows:
            fitted = (
                refit_at(excerpt_text, match_offset, excerpt)
                if match_offset is not None
                else refit(excerpt_text, report.query, excerpt)
            )
            table.add_row(
                skill_cell,
                match_cell,
                scope_cell,
                fourth_cell,
                Text(_safe(fitted), style="dim"),
            )
        console.print(table)

    if report.unreadable:
        console.print(Text("Unreadable roots (not searched):", style="yellow"))
        for item in report.unreadable:
            line = Text("  ! ", style="yellow")
            line.append(_safe(f"{item['path']} ({item['detail']})"))
            console.print(line)
