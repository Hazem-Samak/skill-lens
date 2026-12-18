"""Regression tests for issue #28: CLI text output must stay literal and safe.

Untrusted skill text (names, descriptions, paths and diff bodies) must never
deliver terminal control characters to the user's terminal, and literal emoji
shortcodes such as ``:100:`` must not be rewritten by Rich.

Every test uses synthetic models or a temporary sandbox home; none reads the
real home directory.
"""

from __future__ import annotations

import io
import os
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console
from typer.testing import CliRunner

import skill_lens.cli as cli
from skill_lens.cli import app
from skill_lens.core.scanner import ScanEntry, ScanReport, ScanSummary
from skill_lens.models.compare import CompareEntry, CompareRelation, CompareReport
from skill_lens.models.diff import DiffChange, DiffCopy, DiffFile, DiffHunk, DiffReport
from skill_lens.models.doctor import DoctorFinding, DoctorReport
from skill_lens.models.enums import (
    Collision,
    Evidence,
    HeadlineState,
    ParseStatus,
    Scope,
    Severity,
    Visibility,
)
from skill_lens.models.installation import SkillInstallation
from skill_lens.models.resolution import CandidateResolution, ResolutionReport
from skill_lens.models.search import LookupState, MatchField, SearchHit, SearchReport
from skill_lens.registry.loader import AgentDefinition
from skill_lens.render import (
    make_console,
    render_agents,
    render_compare,
    render_diff,
    render_doctor,
    render_scan,
    render_search,
    render_why,
)
from tests.fixtures.builders import write_skill

SHORTCODE = ":100:"
ROCKET = ":rocket:"
OSC52 = "\x1b]52;c;ZGVhZA==\x07"
ANSI = "\x1b[31mINJECTED\x1b[0m"
SAFE_OSC52 = "?]52;c;ZGVhZA==?"
SAFE_ANSI = "?[31mINJECTED?[0m"
HOSTILE = f"{SHORTCODE} {OSC52} {ROCKET} {ANSI} [bold]literal[/bold]\r\n\t\x7f\x00\x9b31m"

#: Any C0/DEL/C1 control character except the line feed that separates output lines.
RAW_CONTROL = re.compile(r"[\x00-\x09\x0b-\x1f\x7f-\x9f]")
EMOJI = ("\U0001f4af", "\U0001f680")  # 💯 and 🚀

raw_runner = CliRunner()


def _render(
    renderer: Callable[..., None],
    model: object,
    *,
    terminal: bool = False,
    **kwargs: Any,
) -> str:
    """Render ``model`` into a pinned console with Rich's default emoji handling.

    The renderers themselves must keep skill text literal; they cannot rely on
    the caller having disabled emoji processing on the console.
    """
    buffer = io.StringIO()
    console = Console(
        file=buffer,
        width=300,
        force_terminal=terminal,
        color_system="truecolor" if terminal else None,
        no_color=not terminal,
        highlight=False,
    )
    renderer(model, console, **kwargs)
    return buffer.getvalue()


def _assert_safe_output(text: str, *, require_markers: bool = True) -> None:
    """No raw control characters, no ANSI/OSC injection and no emoji rewriting."""
    assert "\x1b" not in text
    assert not RAW_CONTROL.search(text), (
        f"raw control chars in output: {RAW_CONTROL.findall(text)!r}"
    )
    for emoji in EMOJI:
        assert emoji not in text
    assert SHORTCODE in text
    assert ROCKET in text
    if require_markers:
        assert SAFE_OSC52 in text
        assert SAFE_ANSI in text


def _assert_safe_bytes(data: bytes, *, require_markers: bool = True) -> str:
    """The same checks on raw command stdout bytes."""
    assert b"\x1b" not in data
    # CliRunner on Windows turns line endings into CRLF; normalize only complete
    # CRLF pairs so the shared check sees LF while lone CR stays a failure.
    text = data.decode("utf-8").replace("\r\n", "\n")
    _assert_safe_output(text, require_markers=require_markers)
    assert "\U0001f4af".encode() not in data
    assert "\U0001f680".encode() not in data
    return text


# --- make_console -----------------------------------------------------------


def test_make_console_disables_emoji_rewriting(monkeypatch: pytest.MonkeyPatch) -> None:
    stream = io.StringIO()
    monkeypatch.setattr(sys, "stdout", stream)
    console = make_console()
    console.print(f"literal {SHORTCODE} then {ROCKET}")
    output = stream.getvalue()
    assert SHORTCODE in output
    assert ROCKET in output
    for emoji in EMOJI:
        assert emoji not in output


# --- direct renderer tests --------------------------------------------------


def test_render_scan_sanitizes_untrusted_fields() -> None:
    summary = ScanSummary(
        detected_agents=("claude",),
        user_skills=1,
        project_skills=0,
        system_skills=0,
        plugin_skills=0,
        canonical_skill_count=1,
        symlink_entrypoints=0,
    )
    entry = ScanEntry(
        name=HOSTILE,
        scope=Scope.USER,
        canonical_path=f"/skills/{HOSTILE}",
        parse_status="malformed_yaml",
        agents=("claude",),
        entrypoint_count=1,
        is_symlink=False,
        content_hash=None,
        error_reason=HOSTILE,
    )
    unreadable_entry = ScanEntry(
        name="broken",
        scope=Scope.USER,
        canonical_path="/skills/broken",
        parse_status="unreadable",
        agents=("claude",),
        entrypoint_count=1,
        is_symlink=False,
        content_hash=None,
        traversal_complete=False,
        error_reason=HOSTILE,
    )
    report = ScanReport(
        home="/home",
        cwd="/home",
        summary=summary,
        skills=(entry, unreadable_entry),
        unreadable=({"path": f"/roots/{HOSTILE}", "detail": HOSTILE},),
    )

    output = _render(render_scan, report)

    _assert_safe_output(output)
    assert "[bold]literal[/bold]" in output


def test_render_why_sanitizes_untrusted_fields() -> None:
    installation = SkillInstallation(
        name=HOSTILE,
        entrypoint_path=f"/entrypoints/{HOSTILE}",
        canonical_path=f"/skills/{HOSTILE}",
        scope=Scope.USER,
        parse_status=ParseStatus.VALID,
        content_hash="abcdef0123456789abcdef0123456789",
        description=HOSTILE,
        variant_label=HOSTILE,
    )
    candidate = CandidateResolution(
        state=HeadlineState.ACTIVE,
        visibility=Visibility.ACTIVE_ROOT,
        collision=Collision.WINNING_ENTRY,
        rule_id=f"rule-{HOSTILE}",
        evidence=Evidence.DOCUMENTED,
        reason=f"reason {HOSTILE}",
        rank=1,
        installation=installation,
    )
    report = ResolutionReport(
        skill_name=HOSTILE,
        agent="claude",
        agent_name=f"Claude {HOSTILE}",
        cwd=f"/cwd/{HOSTILE}",
        collision_policy=f"policy {HOSTILE}",
        policy_evidence=Evidence.DOCUMENTED,
        headline=HeadlineState.ACTIVE,
        candidates=(candidate,),
        notes=(f"note {HOSTILE}",),
    )

    output = _render(render_why, report)
    _assert_safe_output(output)
    assert "[bold]literal[/bold]" in output
    assert "Link:" in output

    empty = replace(report, candidates=(), headline=HeadlineState.UNSEARCHED)
    empty_output = _render(render_why, empty)
    _assert_safe_output(empty_output)


def test_render_agents_sanitizes_untrusted_fields() -> None:
    agent = AgentDefinition(
        id=f"agent-{HOSTILE}",
        name=HOSTILE,
        identity_source="test",
        collision_policy=f"policy {HOSTILE}",
        policy_evidence=Evidence.DOCUMENTED,
        coexist_policy="shadow",
        walk_boundary="project_root",
        unsearched_rule_id="unsearched",
    )

    output = _render(render_agents, [agent])

    _assert_safe_output(output)
    assert "[bold]literal[/bold]" in output


def test_render_diff_sanitizes_skill_text_paths_and_diff_bodies() -> None:
    baseline = DiffCopy(
        path=f"/skills/base-{HOSTILE}",
        scope=Scope.USER,
        parse_status="valid",
        is_valid=True,
        is_readable=True,
        is_baseline=True,
        variant_label=HOSTILE,
    )
    changed = DiffCopy(
        path=f"/skills/copy-{HOSTILE}",
        scope=Scope.PROJECT,
        parse_status=f"valid-{HOSTILE}",
        is_valid=True,
        is_readable=True,
        variant_label=HOSTILE,
        files=(
            DiffFile(
                path=f"SKILL.md {HOSTILE}",
                change=DiffChange.MODIFIED,
                hunks=(
                    DiffHunk(
                        1,
                        1,
                        1,
                        1,
                        lines=("-old line", f"+new {HOSTILE}"),
                    ),
                ),
            ),
        ),
    )
    report = DiffReport(
        skill_name=HOSTILE,
        home="/home",
        cwd="/home",
        found=True,
        baseline_path=baseline.path,
        copies=(baseline, changed),
        notes=(f"note {HOSTILE}",),
    )

    output = _render(render_diff, report)

    _assert_safe_output(output)
    assert "[bold]literal[/bold]" in output
    assert f"--- SKILL.md {SHORTCODE}" in output

    missing = DiffReport(skill_name=HOSTILE, home="/home", cwd="/home", found=False)
    missing_output = _render(render_diff, missing)
    _assert_safe_output(missing_output)


def test_render_doctor_sanitizes_untrusted_fields() -> None:
    finding = DoctorFinding(
        code="hostile",
        severity=Severity.ERROR,
        message=f"message {HOSTILE}",
        rule_id="doctor_test",
        evidence=Evidence.EMPIRICAL,
        path=f"/findings/{HOSTILE}",
        detail=f"detail {HOSTILE}",
        suggestion=f"suggestion {HOSTILE}",
    )
    report = DoctorReport(
        home=f"/home/{HOSTILE}",
        cwd=f"/cwd/{HOSTILE}",
        findings=(finding,),
    )

    output = _render(render_doctor, report, suggest=True)

    _assert_safe_output(output)
    assert "[bold]literal[/bold]" in output


def test_render_compare_sanitizes_untrusted_fields() -> None:
    entry = CompareEntry(
        name=HOSTILE,
        relation=CompareRelation.DIVERGED,
        path_a=f"/a/{HOSTILE}",
        path_b=f"/b/{HOSTILE}",
    )
    report = CompareReport(
        agent_a="claude",
        agent_b="codex",
        agent_a_name=f"Claude {HOSTILE}",
        agent_b_name=f"Codex {HOSTILE}",
        home="/home",
        cwd="/home",
        entries=(entry,),
        notes=(f"note {HOSTILE}",),
    )

    output = _render(render_compare, report)

    _assert_safe_output(output)
    assert "[bold]literal[/bold]" in output


def test_render_search_sanitizes_untrusted_fields() -> None:
    hit = SearchHit(
        name=HOSTILE,
        match=MatchField.DESCRIPTION,
        snippet=f"snippet {HOSTILE}",
        scope=Scope.USER,
        canonical_path=f"/skills/{HOSTILE}",
        agents=("claude",),
        parse_status="valid",
        frontmatter_name=HOSTILE,
        state="ACTIVE",
        states=(LookupState("claude", HOSTILE, "ACTIVE"),),
    )
    report = SearchReport(
        query=f"query {HOSTILE}",
        home="/home",
        cwd="/home",
        results=(hit,),
        agent="claude",
        agent_name=f"Claude {HOSTILE}",
        unreadable=({"path": f"/roots/{HOSTILE}", "detail": HOSTILE},),
    )

    output = _render(render_search, report)

    _assert_safe_output(output)


# --- CLI raw stdout tests for all six text commands -------------------------


def _scan_report() -> ScanReport:
    entry = ScanEntry(
        name=HOSTILE,
        scope=Scope.USER,
        canonical_path=f"/skills/{HOSTILE}",
        parse_status="malformed_yaml",
        agents=("claude",),
        entrypoint_count=1,
        is_symlink=False,
        content_hash=None,
        error_reason=HOSTILE,
    )
    summary = ScanSummary(("claude",), 1, 0, 0, 0, 1, 0)
    return ScanReport(
        home=f"/home/{HOSTILE}",
        cwd="/home",
        summary=summary,
        skills=(entry,),
        unreadable=({"path": f"/roots/{HOSTILE}", "detail": HOSTILE},),
    )


def _why_report() -> ResolutionReport:
    installation = SkillInstallation(
        name=HOSTILE,
        entrypoint_path=f"/skills/{HOSTILE}",
        canonical_path=f"/skills/{HOSTILE}",
        scope=Scope.USER,
        parse_status=ParseStatus.VALID,
        variant_label=HOSTILE,
    )
    candidate = CandidateResolution(
        state=HeadlineState.ACTIVE,
        visibility=Visibility.ACTIVE_ROOT,
        collision=Collision.WINNING_ENTRY,
        rule_id=f"rule-{HOSTILE}",
        evidence=Evidence.DOCUMENTED,
        reason=f"reason {HOSTILE}",
        rank=1,
        installation=installation,
    )
    return ResolutionReport(
        skill_name=HOSTILE,
        agent="claude",
        agent_name=f"Claude {HOSTILE}",
        cwd=f"/cwd/{HOSTILE}",
        collision_policy=f"policy {HOSTILE}",
        policy_evidence=Evidence.DOCUMENTED,
        headline=HeadlineState.ACTIVE,
        candidates=(candidate,),
        notes=(f"note {HOSTILE}",),
    )


def _diff_report() -> DiffReport:
    baseline = DiffCopy(
        path=f"/skills/base-{HOSTILE}",
        scope=Scope.USER,
        parse_status="valid",
        is_valid=True,
        is_readable=True,
        is_baseline=True,
        variant_label=HOSTILE,
    )
    changed = DiffCopy(
        path=f"/skills/copy-{HOSTILE}",
        scope=Scope.PROJECT,
        parse_status="valid",
        is_valid=True,
        is_readable=True,
        variant_label=HOSTILE,
        files=(
            DiffFile(
                path=f"SKILL.md {HOSTILE}",
                change=DiffChange.MODIFIED,
                hunks=(DiffHunk(1, 1, 1, 1, lines=("-old line", f"+new {HOSTILE}")),),
            ),
        ),
    )
    return DiffReport(
        skill_name=HOSTILE,
        home="/home",
        cwd="/home",
        found=True,
        baseline_path=baseline.path,
        copies=(baseline, changed),
        notes=(f"note {HOSTILE}",),
    )


def _doctor_report() -> DoctorReport:
    finding = DoctorFinding(
        code="hostile",
        severity=Severity.ERROR,
        message=f"message {HOSTILE}",
        rule_id="doctor_test",
        evidence=Evidence.EMPIRICAL,
        path=f"/findings/{HOSTILE}",
        detail=f"detail {HOSTILE}",
        suggestion=f"suggestion {HOSTILE}",
    )
    return DoctorReport(home=f"/home/{HOSTILE}", cwd=f"/cwd/{HOSTILE}", findings=(finding,))


def _compare_report() -> CompareReport:
    entry = CompareEntry(
        name=HOSTILE,
        relation=CompareRelation.DIVERGED,
        path_a=f"/a/{HOSTILE}",
        path_b=f"/b/{HOSTILE}",
    )
    return CompareReport(
        agent_a="claude",
        agent_b="codex",
        agent_a_name=f"Claude {HOSTILE}",
        agent_b_name=f"Codex {HOSTILE}",
        home="/home",
        cwd="/home",
        entries=(entry,),
        notes=(f"note {HOSTILE}",),
    )


def _search_report() -> SearchReport:
    hit = SearchHit(
        name=HOSTILE,
        match=MatchField.DESCRIPTION,
        snippet=f"snippet {HOSTILE}",
        scope=Scope.USER,
        canonical_path=f"/skills/{HOSTILE}",
        agents=("claude",),
        parse_status="valid",
        frontmatter_name=HOSTILE,
        state="ACTIVE",
        states=(LookupState("claude", HOSTILE, "ACTIVE"),),
    )
    return SearchReport(
        query=f"query {HOSTILE}",
        home="/home",
        cwd="/home",
        results=(hit,),
        agent="claude",
        agent_name=f"Claude {HOSTILE}",
        unreadable=({"path": f"/roots/{HOSTILE}", "detail": HOSTILE},),
    )


@pytest.mark.parametrize(
    ("command", "args", "target", "report"),
    [
        ("scan", ["scan"], "build_scan_report", _scan_report),
        ("why", ["why", "deploy", "--agent", "claude"], "resolve_skill", _why_report),
        ("diff", ["diff", "deploy"], "build_diff_report", _diff_report),
        ("doctor", ["doctor", "--suggest"], "run_doctor", _doctor_report),
        (
            "compare",
            ["compare", "--agent", "claude", "--agent", "codex"],
            "run_compare",
            _compare_report,
        ),
        ("search", ["search", "deploy"], "run_search", _search_report),
    ],
)
def test_cli_text_commands_never_emit_raw_controls_or_emoji(
    command: str,
    args: list[str],
    target: str,
    report: Callable[[], Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("COLUMNS", "300")
    monkeypatch.setattr(cli, target, lambda *a, **k: report())

    result = raw_runner.invoke(app, [*args, "--sandbox", str(home)])

    assert result.exit_code == 0, result.stderr
    assert result.stderr_bytes == b""
    _assert_safe_bytes(result.stdout_bytes)


# --- real fixture end-to-end (description and diff body) --------------------


def _write_hostile_skill(root: Path, body_line: str) -> None:
    """A valid skill whose description and body carry escapes and shortcodes."""
    document = (
        "---\n"
        "name: hostile\n"
        'description: "Reaches :100: \\x1b]52;c;ZGVhZA==\\x07 :rocket: '
        'and \\x1b[31mINJECTED\\x1b[0m"\n'
        "---\n"
        "# Instructions\n\n"
        f"{body_line}\n"
    )
    write_skill(root, document)


def test_real_fixture_diff_and_search_output_is_sanitized(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("COLUMNS", "300")
    home = tmp_path / "home"
    _write_hostile_skill(
        home / ".claude" / "skills" / "hostile",
        "Old line :100: \x1b[31mINJECTED\x1b[0m",
    )
    _write_hostile_skill(
        home / ".agents" / "skills" / "hostile",
        "New line :rocket: \x1b]52;c;ZGVhZA==\x07",
    )

    for args in (
        ["diff", "hostile", "--sandbox", str(home)],
        ["search", "Reaches", "--sandbox", str(home)],
    ):
        result = raw_runner.invoke(app, args)
        assert result.exit_code == 0, result.stderr
        assert result.stderr_bytes == b""
        _assert_safe_bytes(result.stdout_bytes, require_markers=False)


def test_subprocess_pipe_diff_output_has_no_raw_escapes(tmp_path: Path) -> None:
    home = tmp_path / "home"
    _write_hostile_skill(
        home / ".claude" / "skills" / "hostile",
        "Old line :100: \x1b[31mINJECTED\x1b[0m",
    )
    _write_hostile_skill(
        home / ".agents" / "skills" / "hostile",
        "New line :rocket: \x1b]52;c;ZGVhZA==\x07",
    )
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in {"PYTHONIOENCODING", "PYTHONUTF8"}
    }
    env["HOME"] = str(home)
    env["XDG_CONFIG_HOME"] = str(tmp_path / "xdg")
    env["COLUMNS"] = "300"
    repo = Path(__file__).resolve().parents[1]
    env["PYTHONPATH"] = str(repo) + (
        os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
    )
    child = subprocess.run(
        [sys.executable, "-m", "skill_lens.cli", "diff", "hostile", "--sandbox", str(home)],
        cwd=str(home),
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=120,
        check=False,
    )
    assert child.returncode == 0, child.stderr
    assert child.stderr == b""
    _assert_safe_bytes(child.stdout)
