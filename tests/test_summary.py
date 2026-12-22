"""Issue #25: plain-language summaries for scan, Doctor and the Home header."""

from __future__ import annotations

import asyncio
import dataclasses
import json
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console
from textual.widgets import DataTable, Static

import skill_lens.render as render_module
from skill_lens.cli import app
from skill_lens.core.doctor import build_doctor_report
from skill_lens.core.scanner import ScanSummary, build_scan_report
from skill_lens.models.doctor import DoctorFinding, DoctorReport
from skill_lens.models.enums import Evidence, Severity
from skill_lens.presentation.summary import doctor_summary_text, scan_summary_text
from skill_lens.tui.app import SkillLensApp
from skill_lens.tui.home import HomeScreen
from tests.fixtures.builders import make_skill
from tests.fixtures.plain_runner import PlainRunner
from tests.fixtures.scenarios import build_scenario

runner = PlainRunner()


def _summary(copies: int, agents: int) -> ScanSummary:
    return ScanSummary(
        detected_agents=tuple(f"agent-{index}" for index in range(agents)),
        user_skills=copies,
        project_skills=0,
        system_skills=0,
        plugin_skills=0,
        canonical_skill_count=copies,
        symlink_entrypoints=0,
    )


def _finding(severity: Severity, code: str = "test") -> DoctorFinding:
    return DoctorFinding(
        code=code,
        severity=severity,
        message="Test finding.",
        rule_id="doctor_test",
        evidence=Evidence.EMPIRICAL,
    )


def test_scan_summary_singular_zero_filtered_and_unreadable() -> None:
    assert scan_summary_text(_summary(3, 2)) == "Found 3 skill copies across 2 agents."
    assert scan_summary_text(_summary(1, 1)) == "Found 1 skill copy across 1 agent."
    assert scan_summary_text(_summary(0, 0)) == "Found 0 skill copies across 0 agents."
    assert (
        scan_summary_text(_summary(3, 2), filtered=True)
        == "Showing 3 skill copies across 2 agents for the active filters."
    )
    assert (
        scan_summary_text(_summary(3, 2), unreadable=1) == "Found 3 skill copies across 2 agents. "
        "1 folder could not be read, so totals may be incomplete."
    )
    assert (
        scan_summary_text(_summary(1, 1), unreadable=[{"path": "a"}, {"path": "b"}], filtered=True)
        == "Showing 1 skill copy across 1 agent for the active filters. "
        "2 folders could not be read, so totals may be incomplete."
    )


def test_scan_summary_distinguishes_reach_from_detection_without_agents() -> None:
    assert scan_summary_text(_summary(1, 0), filtered=True) == (
        "Showing 1 skill copy for the active filters; it is reachable, but no agents are detected."
    )
    assert scan_summary_text(_summary(2, 0), filtered=True) == (
        "Showing 2 skill copies for the active filters; "
        "they are reachable, but no agents are detected."
    )
    assert scan_summary_text(_summary(1, 0)) == (
        "Found 1 skill copy; it is reachable, but no agents are detected."
    )
    assert scan_summary_text(_summary(1, 0), filtered=True, unreadable=1) == (
        "Showing 1 skill copy for the active filters; "
        "it is reachable, but no agents are detected. "
        "1 folder could not be read, so totals may be incomplete."
    )


def test_doctor_summary_singular_zero_info_only_and_mixed() -> None:
    assert doctor_summary_text(DoctorReport("/h", "/c", ())) == "No problems found."
    assert (
        doctor_summary_text(DoctorReport("/h", "/c", (_finding(Severity.INFO),)))
        == "No problems found. There is 1 informational note."
    )
    assert (
        doctor_summary_text(
            DoctorReport(
                "/h",
                "/c",
                tuple(_finding(Severity.INFO) for _ in range(3)),
            )
        )
        == "No problems found. There are 3 informational notes."
    )
    assert (
        doctor_summary_text(DoctorReport("/h", "/c", (_finding(Severity.ERROR),)))
        == "1 error needs attention."
    )
    assert (
        doctor_summary_text(DoctorReport("/h", "/c", (_finding(Severity.WARNING),)))
        == "1 warning needs attention."
    )
    assert (
        doctor_summary_text(
            DoctorReport(
                "/h",
                "/c",
                (
                    _finding(Severity.ERROR),
                    *(_finding(Severity.WARNING) for _ in range(2)),
                    *(_finding(Severity.INFO) for _ in range(3)),
                ),
            )
        )
        == "1 error and 2 warnings need attention. There are 3 informational notes."
    )


def _render(renderer: Any, model: Any, **kwargs: Any) -> str:
    console = Console(
        record=True,
        width=98,
        no_color=True,
        force_terminal=False,
        highlight=False,
    )
    renderer(model, console, **kwargs)
    return console.export_text()


def test_scan_and_doctor_prefix_removal_leaves_rest_unchanged(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    build_scenario("variant_hash_detection", mock_home)
    home = mock_home.resolve()
    scan = build_scan_report(home, home)
    summary = scan_summary_text(scan.summary, unreadable=scan.unreadable)
    rendered = _render(render_module.render_scan, scan)
    assert rendered.startswith(summary + "\n\n")
    with monkeypatch.context() as patch:
        patch.setattr(render_module, "scan_summary_text", lambda *a, **k: "")
        plain = _render(render_module.render_scan, scan)
    assert rendered.removeprefix(summary + "\n\n") == plain.removeprefix("\n\n")

    broken = mock_home / "broken-home"
    broken.mkdir()
    make_skill(broken / ".claude" / "skills" / "good", "good", "Fine.")
    doctor = build_doctor_report(broken, broken)
    doc_summary = doctor_summary_text(doctor)
    doc_rendered = _render(render_module.render_doctor, doctor, suggest=True)
    assert doc_rendered.startswith(doc_summary + "\n\n")
    with monkeypatch.context() as patch:
        patch.setattr(render_module, "doctor_summary_text", lambda *a, **k: "")
        doc_plain = _render(render_module.render_doctor, doctor, suggest=True)
    assert doc_rendered.removeprefix(doc_summary + "\n\n") == doc_plain.removeprefix("\n\n")


def test_cli_scan_filtered_and_unreadable_and_doctor_text_prefixes(
    mock_home: Path,
) -> None:
    build_scenario("claude_personal_beats_project", mock_home)
    project = str(mock_home / "project")
    plain = runner.invoke(app, ["scan", "--sandbox", str(mock_home), "--cwd", project])
    assert plain.exit_code == 0
    assert plain.stdout.startswith("Found 2 skill copies across 2 agents.\n\n")

    filtered = runner.invoke(
        app,
        ["scan", "--scope", "project", "--sandbox", str(mock_home), "--cwd", project],
    )
    assert filtered.exit_code == 0
    assert filtered.stdout.startswith(
        "Showing 1 skill copy across 2 agents for the active filters.\n\n"
    )
    assert "deploy" in filtered.stdout
    as_json = runner.invoke(
        app,
        ["scan", "--scope", "project", "--sandbox", str(mock_home), "--cwd", project, "--json"],
    )
    assert as_json.exit_code == 0
    assert "Showing" not in as_json.stdout
    assert "summary_text" not in json.loads(as_json.stdout)

    doctor = runner.invoke(app, ["doctor", "--sandbox", str(mock_home)])
    assert doctor.exit_code == 0
    assert doctor.stdout.startswith(
        doctor_summary_text(build_doctor_report(mock_home.resolve(), mock_home.resolve())) + "\n\n"
    )
    doctor_json = runner.invoke(app, ["doctor", "--sandbox", str(mock_home), "--json"])
    assert doctor_json.exit_code == 0
    assert "No problems found." not in doctor_json.stdout
    assert "informational" not in doctor_json.stdout

    # Exit thresholds still follow findings only; the prefix does not change them.
    build_scenario("malformed_frontmatter", mock_home / "bad")
    failing = runner.invoke(
        app,
        ["doctor", "--sandbox", str(mock_home / "bad"), "--fail-on", "error"],
    )
    assert failing.exit_code == 1
    assert failing.stdout.startswith("2 errors need attention.")


def test_home_header_uses_captured_scan_summary_across_filters_refresh_and_narrow(
    mock_home: Path,
) -> None:
    build_scenario("claude_personal_beats_project", mock_home)

    async def _run(size: tuple[int, int], refresh: bool) -> None:
        app = SkillLensApp(home=mock_home, cwd=mock_home / "project")
        async with app.run_test(size=size) as pilot:
            for _ in range(120):
                await pilot.pause(0.02)
                if (
                    app.controller.current is not None
                    and app.controller.status == "ready"
                    and isinstance(app.screen, HomeScreen)
                    and app.screen.query_one("#skill-table", DataTable).row_count > 0
                ):
                    break
            home = app.screen
            assert isinstance(home, HomeScreen)
            title = str(home.query_one("#home-title", Static).content)
            assert title == "HOME \u00b7 Found 2 skill copies across 2 agents."
            rendered = "\n".join(strip.text for strip in home._compositor.render_strips())
            assert "Found 2 skill copies across 2 agents." in rendered

            await pilot.press("slash")
            await pilot.press(*"personal")
            await pilot.pause(0.05)
            assert str(home.query_one("#home-title", Static).content) == title
            assert home.query_one("#skill-table", DataTable).row_count == 1
            await pilot.press("enter")

            if refresh:
                make_skill(
                    mock_home / ".claude" / "skills" / "extra",
                    "extra",
                    "Extra helper.",
                )
                await pilot.press("r")
                for _ in range(150):
                    await pilot.pause(0.02)
                    if (
                        app.controller.current is not None
                        and app.controller.current.generation == 2
                    ):
                        break
                await pilot.pause(0.05)
                assert str(home.query_one("#home-title", Static).content) == (
                    "HOME \u00b7 Found 3 skill copies across 2 agents."
                )
            await pilot.press("q")
            assert app.return_code == 0

    asyncio.run(_run((60, 24), refresh=False))
    asyncio.run(_run((100, 30), refresh=True))


def test_home_header_reports_unreadable_roots_without_claiming_complete(
    mock_home: Path,
) -> None:
    build_scenario("claude_personal_beats_project", mock_home)

    async def _run() -> None:
        app = SkillLensApp(home=mock_home, cwd=mock_home / "project")
        async with app.run_test(size=(100, 30)) as pilot:
            for _ in range(120):
                await pilot.pause(0.02)
                if (
                    app.controller.current is not None
                    and app.screen.query_one("#skill-table", DataTable).row_count > 0
                ):
                    break
            home = app.screen
            snapshot = app.controller.current
            assert snapshot is not None
            scan = dataclasses.replace(
                snapshot.scan,
                unreadable=({"path": "~/.claude/skills", "detail": "denied"},),
            )
            app.controller.current = dataclasses.replace(snapshot, scan=scan)
            home.sync_from_controller()
            title = str(home.query_one("#home-title", Static).content)
            assert "1 folder could not be read, so totals may be incomplete." in title
            await pilot.press("q")

    asyncio.run(_run())
