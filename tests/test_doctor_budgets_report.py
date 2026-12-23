"""Phase 3 Doctor display, capture, report and exit-code coverage (#18, #19)."""

from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from rich.console import Console

import skill_lens.core.doctor as doctor_module
from skill_lens.cli import app
from skill_lens.core.changes import build_changes_report
from skill_lens.core.config import (
    CLAUDE_LISTING_BUDGET_ENV,
    resolve_agent_controls,
)
from skill_lens.core.doctor import build_doctor_report
from skill_lens.core.report import build_report
from skill_lens.core.snapshot import capture_session
from skill_lens.models import dumps
from skill_lens.models.doctor import DoctorReport
from skill_lens.registry.loader import load_registry
from skill_lens.render import render_doctor
from skill_lens.tui.doctor import finding_detail_text
from tests.fixtures.builders import make_skill, write_text
from tests.fixtures.plain_runner import PlainRunner

runner = PlainRunner()


def _claude_settings(home: Path, obj: dict) -> None:
    write_text(home / ".claude" / "settings.json", json.dumps(obj))


def _render_doctor(report: DoctorReport, *, suggest: bool = False) -> str:
    console = Console(
        record=True,
        width=100,
        no_color=True,
        force_terminal=False,
        highlight=False,
    )
    render_doctor(report, console, suggest=suggest)
    return console.export_text()


def test_codex_budget_finding_stays_identical_with_sidecar_contributors(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    make_skill(home / ".codex" / "skills" / "zeta", "zeta", "x" * 700)
    make_skill(home / ".codex" / "skills" / "alpha", "alpha", "y" * 700)
    make_skill(home / ".codex" / "skills" / "beta", "beta", "z" * 600)
    make_skill(home / ".codex" / "skills" / "fourth", "fourth", "w" * 500)
    monkeypatch.setattr(doctor_module, "CODEX_CONTEXT_BUDGET_CHARS", 1_000)
    report = build_doctor_report(home, home)
    finding = next(item for item in report.findings if item.code == "codex_context_budget")
    assert finding.message == (
        "4 Codex-reachable skill descriptions total 2,500 characters, about 1,500 over "
        "the ~1,000 documented budget -- Codex may silently omit some skills."
    )
    assert finding.suggestion == (
        "Shorten Codex-reachable skill descriptions to a combined total of "
        "1,000 characters or fewer."
    )
    assert finding.detail == ("https://developers.openai.com/codex/skills; counted=2500")
    assert report.contributors_for(finding) == (
        ("alpha", 700),
        ("zeta", 700),
        ("beta", 600),
    )
    payload = report.to_dict()
    raw = dumps(payload)
    assert "suggestion_details" not in raw
    assert "contributors" not in raw
    finding_payload = next(
        item for item in payload["findings"] if item["code"] == "codex_context_budget"
    )
    assert set(finding_payload) == {
        "code",
        "severity",
        "message",
        "rule_id",
        "evidence",
        "path",
        "detail",
        "suggestion",
    }
    suggested = _render_doctor(report, suggest=True)
    assert "Longest counted descriptions:" in suggested
    assert "'alpha' (700)" in suggested
    assert "'zeta' (700)" in suggested
    assert "'beta' (600)" in suggested
    assert "'fourth'" not in suggested
    assert "Longest counted descriptions" not in _render_doctor(report)


def test_claude_budget_capture_snapshot_and_detail_are_no_reread(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    monkeypatch.delenv(CLAUDE_LISTING_BUDGET_ENV, raising=False)
    make_skill(home / ".claude" / "skills" / "alpha", "alpha", "a" * 500)
    make_skill(home / ".claude" / "skills" / "beta", "beta", "b" * 500)
    (home / ".claude" / "skills" / "alpha" / "scripts").mkdir()
    (home / ".claude" / "skills" / "alpha" / "scripts" / "run.sh").write_text("echo hi\n")
    _claude_settings(home, {"env": {CLAUDE_LISTING_BUDGET_ENV: "900"}})
    snapshot = capture_session(generation=1, home=home, cwd=home)
    assert snapshot.resolved_controls["claude"].claude_listing_char_budget == 900
    finding = next(
        item for item in snapshot.doctor.findings if item.code == "claude_context_budget"
    )
    contributors = snapshot.doctor.contributors_for(finding)
    assert contributors == (("alpha", 500), ("beta", 500))
    detail = finding_detail_text(finding, contributors)
    assert "Longest counted descriptions: 'alpha' (500), 'beta' (500)" in detail
    assert "contributors" not in dumps(snapshot.doctor.to_dict())
    # Changing settings or the skill folder after capture cannot alter this snapshot.
    _claude_settings(home, {"env": {CLAUDE_LISTING_BUDGET_ENV: "10000"}})
    (home / ".claude" / "skills" / "alpha" / "scripts" / "run.sh").unlink()
    assert snapshot.doctor == snapshot.doctor
    assert snapshot.doctor.contributors_for(finding) == contributors
    refreshed = capture_session(generation=2, home=home, cwd=home)
    assert all(item.code != "claude_context_budget" for item in refreshed.doctor.findings)


def test_claude_budget_report_roundtrip_changes_and_json_are_stable(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    monkeypatch.delenv(CLAUDE_LISTING_BUDGET_ENV, raising=False)
    make_skill(home / ".claude" / "skills" / "alpha", "alpha", "a" * 200)
    _claude_settings(home, {"env": {CLAUDE_LISTING_BUDGET_ENV: "200"}})
    baseline = build_report(
        home,
        home,
        generated_at=datetime(2026, 1, 1, tzinfo=UTC),
        platform_text="Test",
    )
    _claude_settings(home, {"env": {CLAUDE_LISTING_BUDGET_ENV: "199"}})
    current = build_report(
        home,
        home,
        generated_at=datetime(2026, 1, 2, tzinfo=UTC),
        platform_text="Test",
    )
    report = current.doctor
    finding = next(item for item in report.findings if item.code == "claude_context_budget")
    assert DoctorReport.from_dict(report.to_dict()) == report
    assert dumps(report.to_dict()) == dumps(DoctorReport.from_dict(report.to_dict()).to_dict())
    changes = build_changes_report(baseline, current)
    assert any(item.code == "claude_context_budget" for item in changes.newly_broken)
    assert not changes.fixed
    assert report.contributors_for(finding)
    assert finding.suggestion is not None
    assert "alpha" in finding.suggestion


def test_claude_budget_capture_counts_only_active_copy_and_uses_captured_controls(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    monkeypatch.delenv(CLAUDE_LISTING_BUDGET_ENV, raising=False)
    make_skill(home / ".claude" / "skills" / "dup", "dup", "p" * 60)
    make_skill(project / ".claude" / "skills" / "dup", "dup", "q" * 60)
    _claude_settings(home, {"env": {CLAUDE_LISTING_BUDGET_ENV: "100"}})
    snapshot = capture_session(generation=1, home=home, cwd=project)
    assert all(item.code != "claude_context_budget" for item in snapshot.doctor.findings)
    assert snapshot.resolved_controls["claude"].claude_listing_char_budget == 100
    _claude_settings(home, {"env": {CLAUDE_LISTING_BUDGET_ENV: "59"}})
    assert all(item.code != "claude_context_budget" for item in snapshot.doctor.findings)
    refreshed = capture_session(generation=2, home=home, cwd=project)
    finding = next(
        item for item in refreshed.doctor.findings if item.code == "claude_context_budget"
    )
    assert "1 Claude-listed" in finding.message
    assert "counted=60" in finding.detail


def test_claude_budget_preserves_qualifying_alias_and_counts_once(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    monkeypatch.delenv(CLAUDE_LISTING_BUDGET_ENV, raising=False)
    make_skill(home / ".claude" / "skills" / "folder-name", "header-name", "x" * 100)
    _claude_settings(home, {"env": {CLAUDE_LISTING_BUDGET_ENV: "99"}})
    finding = next(
        item
        for item in build_doctor_report(home, home).findings
        if item.code == "claude_context_budget"
    )
    assert "1 Claude-listed" in finding.message
    assert "counted=100" in finding.detail


def test_claude_budget_missing_description_and_user_invocable_false_boundaries(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    monkeypatch.delenv(CLAUDE_LISTING_BUDGET_ENV, raising=False)
    make_skill(
        home / ".claude" / "skills" / "model-only",
        "model-only",
        "m" * 100,
        extra={"user-invocable": "false"},
    )
    make_skill(
        home / ".claude" / "skills" / "manual-only",
        "manual-only",
        "u" * 100,
        extra={"disable-model-invocation": "true"},
    )
    _claude_settings(home, {"env": {CLAUDE_LISTING_BUDGET_ENV: "99"}})
    finding = next(
        f for f in build_doctor_report(home, home).findings if f.code == "claude_context_budget"
    )
    assert "1 Claude-listed" in finding.message
    assert "model-only" in finding.suggestion


def test_capture_session_environment_override_is_captured_once(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    monkeypatch.setenv(CLAUDE_LISTING_BUDGET_ENV, "99")
    make_skill(home / ".claude" / "skills" / "alpha", "alpha", "a" * 100)
    snapshot = capture_session(generation=1, home=home, cwd=home)
    assert snapshot.resolved_controls["claude"].claude_listing_char_budget == 99
    assert any(f.code == "claude_context_budget" for f in snapshot.doctor.findings)
    monkeypatch.setenv(CLAUDE_LISTING_BUDGET_ENV, "10000")
    assert any(f.code == "claude_context_budget" for f in snapshot.doctor.findings)


def test_unreadable_claude_settings_make_budget_uncertain(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Direct captured-input path avoids relying on filesystem permissions in tests.
    from skill_lens.core.snapshot_models import CapturedInput

    home = mock_home.resolve()
    cwd = home / "project"
    cwd.mkdir()
    monkeypatch.delenv(CLAUDE_LISTING_BUDGET_ENV, raising=False)
    plan_path = str(home / ".claude" / "settings.json")
    controls = resolve_agent_controls(
        load_registry()["claude"],
        home,
        cwd,
        config_inputs={plan_path: CapturedInput(path=plan_path, data=None, error="unreadable")},
    )
    assert controls.claude_listing_uncertain is True
    assert controls.claude_listing_char_budget is None


def test_doctor_fail_on_thresholds_for_new_info_and_warning_checks(mock_home: Path) -> None:
    home = mock_home.resolve()
    make_skill(home / ".claude" / "skills" / "fmt", "Bad_Name", "Fine.")
    info_only = runner.invoke(
        app, ["doctor", "--sandbox", str(home), "--cwd", str(home), "--fail-on", "info"]
    )
    assert info_only.exit_code == 1
    warning_gate = runner.invoke(
        app, ["doctor", "--sandbox", str(home), "--cwd", str(home), "--fail-on", "warning"]
    )
    assert warning_gate.exit_code == 0

    make_skill(
        home / ".claude" / "skills" / "refs", "refs", "Refs.", body='See "scripts/missing.sh".\n'
    )
    warning = runner.invoke(
        app, ["doctor", "--sandbox", str(home), "--cwd", str(home), "--fail-on", "warning"]
    )
    assert warning.exit_code == 1
    error_gate = runner.invoke(
        app, ["doctor", "--sandbox", str(home), "--cwd", str(home), "--fail-on", "error"]
    )
    assert error_gate.exit_code == 0


def test_new_checks_are_repeatable_and_fixed_order(mock_home: Path) -> None:
    home = mock_home.resolve()
    make_skill(
        home / ".claude" / "skills" / "Bad_Name", "Bad_Name", "é" * 1025, body='See "x.sh".\n'
    )
    first = build_doctor_report(home, home)
    second = build_doctor_report(home, home)
    assert dumps(first.to_dict()) == dumps(second.to_dict())
    ranks = [doctor_module._severity_order(f)[0] for f in first.findings]
    assert ranks == sorted(ranks)
    codes = {f.code for f in first.findings}
    assert {"name_format_invalid", "description_too_long", "broken_reference"} <= codes


def test_tui_doctor_detail_shows_captured_contributors_without_changing_json(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from textual.widgets import DataTable, Static

    from skill_lens.core.snapshot import capture_session as real_capture
    from skill_lens.tui.app import SkillLensApp
    from skill_lens.tui.doctor import DoctorScreen
    from skill_lens.tui.json_view import JsonView
    from tests.fixtures.doctor_farm import build_budget_farm
    from tests.fixtures.tui_timing import POLL_SECONDS

    home = mock_home.resolve()
    monkeypatch.delenv(CLAUDE_LISTING_BUDGET_ENV, raising=False)
    build_budget_farm(home)
    snapshot = real_capture(generation=1, home=home, cwd=home)
    expected_document = dumps(snapshot.doctor.to_dict())

    async def _wait(pilot, predicate, label: str) -> None:
        deadline = time.monotonic() + 6.0
        while time.monotonic() < deadline:
            if predicate():
                return
            await pilot.pause(POLL_SECONDS)
        raise AssertionError(f"timed out waiting for {label}")

    async def _run() -> None:
        app = SkillLensApp(home=home, cwd=home)
        async with app.run_test(size=(100, 30)) as pilot:
            await _wait(
                pilot,
                lambda: (
                    app.controller.current is not None
                    and app.controller.pending_generation is None
                    and app.controller.status == "ready"
                ),
                "captured session",
            )
            await pilot.press("h")
            await _wait(pilot, lambda: isinstance(app.screen, DoctorScreen), "Doctor")
            screen = app.screen
            assert isinstance(screen, DoctorScreen)
            table = screen.query_one("#doctor-findings", DataTable)
            findings = app.controller.current.doctor.findings
            row = next(i for i, item in enumerate(findings) if item.code == "claude_context_budget")
            table.move_cursor(row=row, column=0, animate=False)
            await pilot.pause()
            detail = screen.query_one("#doctor-detail", Static).content.plain
            assert (
                "Longest counted descriptions: 'alpha' (700), 'beta' (400), 'gamma' (300)" in detail
            )
            await pilot.press("J")
            await pilot.pause()
            view = screen.query_one("#doctor-json", JsonView)
            assert view.document == expected_document
            assert "contributors" not in (view.document or "")
            await pilot.press("q")

    asyncio.run(_run())
