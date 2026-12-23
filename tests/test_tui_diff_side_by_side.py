"""Headless TUI tests for the side-by-side Diff toggle (issue #24)."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

import pytest
from textual.binding import Binding
from textual.containers import Vertical
from textual.widgets import Static

from skill_lens.tui.app import SkillLensApp
from skill_lens.tui.diff import DiffScreen, diff_plain_text
from skill_lens.tui.home import HomeScreen
from skill_lens.tui.theme import KeyBar
from tests.fixtures.builders import make_skill
from tests.fixtures.tui_timing import POLL_SECONDS


async def _wait_until(pilot: Any, predicate: Any, label: str, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        await pilot.pause(POLL_SECONDS)
    raise AssertionError(f"timed out waiting for {label}")


async def _wait_ready(pilot: Any, app: SkillLensApp) -> None:
    await _wait_until(
        pilot,
        lambda: (
            app.controller.current is not None
            and app.controller.status == "ready"
            and isinstance(app.screen, HomeScreen)
        ),
        "initial capture and home ready",
    )
    await pilot.pause(0.02)


async def _open_diff(pilot: Any, app: SkillLensApp) -> DiffScreen:
    await pilot.press("d")
    await _wait_until(
        pilot,
        lambda: isinstance(app.screen, DiffScreen) and app.screen.report is not None,
        "diff report accepted",
    )
    await pilot.pause(0.03)
    screen = app.screen
    assert isinstance(screen, DiffScreen)
    return screen


def _body_text(app: SkillLensApp) -> str:
    content = app.screen.query_one("#diff-content", Vertical)
    return "\n".join(str(widget.content) for widget in content.query(Static))


def _rendered_text(app: SkillLensApp) -> str:
    strips = app.screen._compositor.render_strips()
    return "\n".join(strip.text for strip in strips)


def _key_bar_child(screen: Any) -> Static | None:
    bar = next(iter(screen.query(KeyBar)), None)
    if bar is None:
        return None
    child = next(iter(bar.query(".key-bar")), None)
    return child if isinstance(child, Static) else None


def _diff_fixture(home: Path) -> Path:
    project = home / "project"
    (project / ".git").mkdir(parents=True, exist_ok=True)
    make_skill(
        home / ".claude" / "skills" / "deploy",
        "deploy",
        "Personal copy.",
        body="# Instructions\n\nPersonal body.\n",
    )
    make_skill(
        project / ".claude" / "skills" / "deploy",
        "deploy",
        "Project copy.",
        body="# Instructions\n\nProject body.\n",
    )
    return project


def test_side_by_side_toggle_help_keybar_fallback_resize_and_no_recompute(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _diff_fixture(mock_home.resolve())
    app_module = __import__("skill_lens.tui.app", fromlist=["x"])
    calls: list[tuple[Any, ...]] = []
    real_snapshot_diff = app_module.snapshot_diff

    def spy(*args: Any, **kwargs: Any) -> Any:
        calls.append(args)
        return real_snapshot_diff(*args, **kwargs)

    monkeypatch.setattr(app_module, "snapshot_diff", spy)

    async def _run() -> None:
        app = SkillLensApp(home=mock_home, cwd=project)
        async with app.run_test(size=(120, 30)) as pilot:
            await _wait_ready(pilot, app)
            screen = await _open_diff(pilot, app)
            report = screen.report
            assert report is not None
            initial_calls = len(calls)
            assert initial_calls == 1
            # Default ordinary view stays unified.
            assert "│ +++ SKILL.md" not in _body_text(app)
            assert screen.side_by_side is False
            assert screen.side_by_side_active is False
            # The binding is declared and shown in the key bar.
            bindings = [b for b in DiffScreen.BINDINGS if isinstance(b, Binding)]
            side_binding = next(b for b in bindings if b.key == "s")
            assert side_binding.show is True
            await _wait_until(
                pilot,
                lambda: _key_bar_child(app.screen) is not None,
                "Diff key-bar child mounted",
            )
            bar = _key_bar_child(app.screen)
            assert bar is not None
            assert "Side-by-side" in str(bar.content)

            await pilot.press("s")
            await pilot.pause()
            assert screen.side_by_side is True
            assert screen.side_by_side_active is True
            assert screen.report is report
            assert len(calls) == initial_calls
            body = _body_text(app)
            assert "│ +++ SKILL.md" in body
            assert "--- SKILL.md" in body and "@@ -1,7 +1,7 @@" in body
            assert "Side-by-side: needs at least 100 columns" not in body

            context = screen.help_context()
            assert context.mode == "side-by-side diff"
            s_row = next(row for row in context.rows if row.keys == "s")
            assert "side-by-side" in s_row.action.lower()
            # Opening the real Help overlay lists the key and dismisses cleanly.
            await pilot.press("question_mark")
            await pilot.pause()
            assert app.screen is not screen
            help_text = str(app.screen.query_one("#help-content", Static).content)
            assert "s" in help_text and "side-by-side" in help_text.lower()
            await pilot.press("escape")
            await pilot.pause()
            assert app.screen is screen

            # Toggling back restores unified without re-computing anything.
            await pilot.press("s")
            await pilot.pause()
            assert screen.side_by_side is False
            assert "│ +++ SKILL.md" not in _body_text(app)
            assert screen.report is report
            assert len(calls) == initial_calls

            # Select side-by-side again, then resize across the 100 content-col
            # threshold: available width is screen width minus 4 cells padding.
            await pilot.press("s")
            await pilot.pause()
            await pilot.resize_terminal(103, 30)  # 99 available columns
            await pilot.pause(0.15)
            assert screen.side_by_side is True
            assert screen.side_by_side_active is False
            narrow_body = _body_text(app)
            assert narrow_body.count("Side-by-side: needs at least 100 columns") == 1
            assert "│ +++ SKILL.md" not in narrow_body
            assert "--- SKILL.md" in narrow_body
            assert (
                screen.help_context().mode
                == "unified diff (side-by-side needs 100 available columns)"
            )
            assert screen.report is report
            assert len(calls) == initial_calls

            await pilot.resize_terminal(60, 24)
            await pilot.pause(0.15)
            assert screen.side_by_side_active is False
            assert _body_text(app).count("Side-by-side: needs at least 100 columns") == 1
            assert len(calls) == initial_calls

            await pilot.resize_terminal(104, 30)  # exactly 100 available columns
            await pilot.pause(0.15)
            assert screen.side_by_side_active is True
            assert "│ +++ SKILL.md" in _body_text(app)
            assert "Side-by-side: needs at least 100 columns" not in _body_text(app)
            await pilot.resize_terminal(140, 30)
            await pilot.pause(0.15)
            assert screen.side_by_side_active is True
            assert screen.report is report
            assert len(calls) == initial_calls

            # Copy still yields the unified plain-text recipe, unchanged by the
            # visual toggle.
            snapshot = app.controller.current
            assert snapshot is not None
            copied = diff_plain_text(report, snapshot)
            assert "│ +++ SKILL.md" not in copied
            assert "--- SKILL.md\n+++ SKILL.md" in copied
            import skill_lens.tui.diff as diff_module

            clipboard_texts: list[str] = []
            monkeypatch.setattr(
                diff_module.clipboard,
                "copy_decision",
                lambda text, env: diff_module.clipboard.CopyDecision.SENT,
            )
            monkeypatch.setattr(app, "copy_to_clipboard", clipboard_texts.append)
            await pilot.press("y")
            await pilot.pause()
            assert clipboard_texts == [copied]
            await pilot.press("q")

    asyncio.run(_run())


def test_side_by_side_json_mode_is_inert_and_toggle_read_only(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _diff_fixture(mock_home.resolve())

    async def _run() -> None:
        app = SkillLensApp(home=mock_home, cwd=project)
        async with app.run_test(size=(120, 30)) as pilot:
            await _wait_ready(pilot, app)
            screen = await _open_diff(pilot, app)
            report = screen.report
            assert report is not None
            await pilot.press("J")
            await pilot.pause()
            json_view = screen.query_one("#diff-json")
            before = getattr(json_view, "document", None)
            await pilot.press("s")
            await pilot.pause()
            assert screen.side_by_side is False
            assert screen.side_by_side_active is False
            assert getattr(json_view, "document", None) == before
            await pilot.press("J")
            await pilot.pause()
            assert "│ +++ SKILL.md" not in _body_text(app)

            # A selected side-by-side preference is kept while JSON is shown;
            # pressing s inside JSON mode is inert.
            await pilot.press("s")
            await pilot.pause()
            assert screen.side_by_side is True
            await pilot.press("J")
            await pilot.pause()
            assert screen.side_by_side is True
            assert screen.side_by_side_active is False
            await pilot.press("s")
            await pilot.pause()
            assert screen.side_by_side is True
            await pilot.press("J")
            await pilot.pause()
            assert screen.side_by_side is True
            assert screen.side_by_side_active is True

            # Toggle/resize is pure display: no filesystem read at all.
            originals = {
                name: getattr(Path, name) for name in ("open", "read_text", "read_bytes", "resolve")
            }

            def forbidden(name: str):
                def fail(self: Path, *args: Any, **kwargs: Any) -> Any:
                    raise AssertionError(f"display toggle read {self} via Path.{name}")

                return fail

            monkeypatch.setattr(Path, "open", forbidden("open"))
            monkeypatch.setattr(Path, "read_text", forbidden("read_text"))
            monkeypatch.setattr(Path, "read_bytes", forbidden("read_bytes"))
            monkeypatch.setattr(Path, "resolve", forbidden("resolve"))
            try:
                await pilot.press("s")
                await pilot.pause()
                assert screen.side_by_side is False
                assert "│ +++ SKILL.md" not in _body_text(app)
                await pilot.press("s")
                await pilot.pause()
                assert screen.side_by_side is True
                assert screen.side_by_side_active is True
                assert "│ +++ SKILL.md" in _body_text(app)
                await pilot.resize_terminal(60, 24)
                await pilot.pause(0.15)
                assert _body_text(app).count("Side-by-side: needs at least 100 columns") == 1
                await pilot.resize_terminal(120, 30)
                await pilot.pause(0.15)
                assert "│ +++ SKILL.md" in _body_text(app)
            finally:
                for name, value in originals.items():
                    monkeypatch.setattr(Path, name, value)
            await pilot.press("q")

    asyncio.run(_run())


def test_side_by_side_preference_survives_resize_while_json_is_open(
    mock_home: Path,
) -> None:
    project = _diff_fixture(mock_home.resolve())

    async def _run() -> None:
        app = SkillLensApp(home=mock_home, cwd=project)
        async with app.run_test(size=(120, 30)) as pilot:
            await _wait_ready(pilot, app)
            screen = await _open_diff(pilot, app)
            await pilot.press("s")
            await pilot.pause()
            assert screen.side_by_side_active is True
            await pilot.press("J")
            await pilot.pause()
            assert screen.json_mode is True
            await pilot.resize_terminal(60, 24)
            await pilot.pause(0.15)
            await pilot.resize_terminal(120, 30)
            await pilot.pause(0.15)
            await pilot.press("J")
            await pilot.pause()
            assert screen.json_mode is False
            assert screen.side_by_side is True
            assert screen.side_by_side_active is True
            assert "│ +++ SKILL.md" in _body_text(app)
            await pilot.press("q")

    asyncio.run(_run())


def test_side_by_side_identical_copies_unchanged_no_notice(mock_home: Path) -> None:
    project = mock_home / "project"
    (project / ".git").mkdir(parents=True, exist_ok=True)
    for root in (".claude/skills", ".agents/skills"):
        make_skill(
            mock_home / root / "same",
            "same",
            "Identical copy.",
            body="# Instructions\n\nSame body.\n",
        )

    async def _run() -> None:
        app = SkillLensApp(home=mock_home, cwd=project)
        async with app.run_test(size=(120, 30)) as pilot:
            await _wait_ready(pilot, app)
            screen = await _open_diff(pilot, app)
            report = screen.report
            assert report is not None and not report.has_differences
            before = _body_text(app)
            await pilot.press("s")
            await pilot.pause()
            after = _body_text(app)
            assert after == before
            assert "Side-by-side:" not in after
            assert "│" not in after
            # Narrow resize must also not invent a fallback notice for identical copies.
            await pilot.resize_terminal(60, 24)
            await pilot.pause(0.15)
            assert _body_text(app) == before
            await pilot.press("q")

    asyncio.run(_run())


def test_side_by_side_refresh_keeps_preference_and_uses_new_report(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _diff_fixture(mock_home.resolve())
    app_module = __import__("skill_lens.tui.app", fromlist=["x"])
    calls: list[tuple[Any, ...]] = []
    real_snapshot_diff = app_module.snapshot_diff

    def spy(*args: Any, **kwargs: Any) -> Any:
        calls.append(args)
        return real_snapshot_diff(*args, **kwargs)

    monkeypatch.setattr(app_module, "snapshot_diff", spy)

    async def _run() -> None:
        app = SkillLensApp(home=mock_home, cwd=project)
        async with app.run_test(size=(120, 30)) as pilot:
            await _wait_ready(pilot, app)
            screen = await _open_diff(pilot, app)
            old_report = screen.report
            assert old_report is not None
            old_generation = screen._generation
            await pilot.press("s")
            await pilot.pause()
            assert screen.side_by_side_active is True
            assert len(calls) == 1

            (project / ".claude" / "skills" / "deploy" / "SKILL.md").write_text(
                "---\nname: deploy\ndescription: Refreshed copy.\n---\n# Instructions\n\n"
                "Refreshed body.\n",
                encoding="utf-8",
            )
            await pilot.press("r")
            await _wait_until(
                pilot,
                lambda: (
                    screen.report is not None
                    and screen.report is not old_report
                    and screen._generation != old_generation
                ),
                "refreshed Diff report",
            )
            await pilot.pause(0.05)
            assert screen.side_by_side is True
            assert screen.side_by_side_active is True
            assert len(calls) == 2
            body = _body_text(app)
            assert "│ +++ SKILL.md" in body
            assert "description: Refreshed copy." in body
            assert "Refreshed body." in body
            await pilot.press("q")

    asyncio.run(_run())


def test_side_by_side_literal_controls_tabs_wide_and_combining(
    mock_home: Path,
) -> None:
    project = mock_home / "project"
    (project / ".git").mkdir(parents=True, exist_ok=True)
    literal = "<x> [bold red]not markup[/] \x1b[31mred\x1b[0m"
    baseline = "plain\ttab\ne\u0301 界\n" + "a" * 220 + "\n"
    other = literal + "\n" + "e\u0301 界\n" + "b" * 220 + "\n"
    for root, text in ((".claude/skills", baseline), (".agents/skills", other)):
        make_skill(mock_home / root / "edge", "edge", "Edge copy.")
        (mock_home / root / "edge" / "body.txt").write_text(text, encoding="utf-8")

    async def _run() -> None:
        app = SkillLensApp(home=mock_home, cwd=project)
        async with app.run_test(size=(120, 30)) as pilot:
            await _wait_ready(pilot, app)
            await _open_diff(pilot, app)
            await pilot.press("s")
            await pilot.pause()
            body = _body_text(app)
            assert "<x> [bold red]not markup[/]" in body
            assert "not markup" in body
            assert "\x1b" not in body
            assert "?" in body
            assert "e\u0301" in body
            assert "界" in body
            rendered = _rendered_text(app)
            assert "\x1b" not in rendered
            assert "not markup" in rendered
            await pilot.press("q")

    asyncio.run(_run())
