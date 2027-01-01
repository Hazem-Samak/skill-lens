"""Project-root lookup must not cross an explicit sandbox ceiling."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from skill_lens.cli import app
from skill_lens.core import paths
from skill_lens.core.discovery import find_walk_boundary
from tests.fixtures.builders import make_skill
from tests.fixtures.plain_runner import PlainRunner

runner = PlainRunner()


def _make_marker(directory: Path, marker_name: str) -> Path:
    marker = directory / marker_name
    if marker_name == ".git":
        marker.mkdir(parents=True)
    else:
        marker.write_text("[build-system]\n", encoding="utf-8")
    return marker


def _watch_paths(monkeypatch: pytest.MonkeyPatch, watched: set[Path]) -> list[str]:
    """Record filesystem lookups at paths which must remain outside the sandbox."""
    attempts: list[str] = []
    for method_name in ("exists", "is_file", "is_dir", "open", "read_bytes", "read_text"):
        original = getattr(Path, method_name)

        def guarded(
            path: Path,
            *args: Any,
            _method_name: str = method_name,
            _original: Any = original,
            **kwargs: Any,
        ) -> Any:
            if path in watched:
                attempts.append(f"Path.{_method_name}({path})")
            return _original(path, *args, **kwargs)

        monkeypatch.setattr(Path, method_name, guarded)
    return attempts


@pytest.mark.parametrize(
    ("marker_name", "boundary_kind"),
    [(".git", "git_worktree_root"), ("pyproject.toml", "project_root_markers")],
)
def test_sandbox_boundary_does_not_probe_parent_marker(
    mock_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    marker_name: str,
    boundary_kind: str,
) -> None:
    sandbox = mock_home / "empty-child"
    nested = sandbox / "nested"
    nested.mkdir(parents=True)
    parent_marker = _make_marker(mock_home, marker_name)
    paths.set_sandbox(sandbox)
    attempts = _watch_paths(monkeypatch, {parent_marker})

    assert find_walk_boundary(nested, boundary_kind, home=mock_home) is None
    assert attempts == []


@pytest.mark.parametrize(
    ("marker_name", "boundary_kind"),
    [(".git", "git_worktree_root"), ("pyproject.toml", "project_root_markers")],
)
def test_sandbox_boundary_includes_ceiling_and_nested_projects(
    mock_home: Path,
    marker_name: str,
    boundary_kind: str,
) -> None:
    sandbox = mock_home / "empty-child"
    nested = sandbox / "project"
    nested.mkdir(parents=True)
    paths.set_sandbox(sandbox)

    _make_marker(nested, marker_name)
    assert find_walk_boundary(nested, boundary_kind, home=mock_home) == nested

    nested_marker = nested / marker_name
    if marker_name == ".git":
        nested_marker.rmdir()
    else:
        nested_marker.unlink()
    _make_marker(sandbox, marker_name)
    assert find_walk_boundary(nested, boundary_kind, home=mock_home) == sandbox


def test_boundary_without_sandbox_still_walks_to_parent(mock_home: Path) -> None:
    project = mock_home / "project"
    nested = project / "nested"
    (project / ".git").mkdir(parents=True)
    nested.mkdir()
    paths.set_sandbox(None)

    assert find_walk_boundary(nested, "git_root", home=mock_home) == project


@pytest.mark.parametrize(
    ("marker_name", "boundary_kind"),
    [(".git", "git_root"), ("pyproject.toml", "project_root_markers")],
)
def test_cwd_outside_sandbox_does_not_probe_its_marker(
    mock_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    marker_name: str,
    boundary_kind: str,
) -> None:
    sandbox = mock_home / "empty-child"
    sandbox.mkdir()
    outside = mock_home.parent / "outside-project"
    outside.mkdir()
    outside_child = outside / "nested"
    outside_child.mkdir()
    outside_marker = _make_marker(outside, marker_name)
    paths.set_sandbox(sandbox)
    attempts = _watch_paths(monkeypatch, {outside_marker})

    assert find_walk_boundary(outside_child, boundary_kind, home=mock_home) is None
    assert attempts == []


@pytest.mark.parametrize(
    ("marker_name", "agent_root"),
    [(".git", ".claude"), ("pyproject.toml", ".agents")],
)
def test_scan_sandbox_child_does_not_lookup_parent_project_data(
    mock_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    marker_name: str,
    agent_root: str,
) -> None:
    sandbox = mock_home / "empty-child"
    sandbox.mkdir()
    parent_marker = _make_marker(mock_home, marker_name)
    skill_root = mock_home / agent_root / "skills"
    skill_dir = skill_root / "parent-only-skill"
    skill_file = make_skill(skill_dir, "parent-only-skill", "Must stay outside the sandbox.")
    settings = mock_home / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text('{"skillOverrides":{"parent-only-skill":"off"}}', encoding="utf-8")
    settings_local = settings.with_name("settings.local.json")
    settings_local.write_text('{"skillOverrides":{"parent-only-skill":"off"}}', encoding="utf-8")
    attempts = _watch_paths(
        monkeypatch,
        {parent_marker, skill_root, skill_dir, skill_file, settings, settings_local},
    )

    result = runner.invoke(app, ["scan", "--sandbox", str(sandbox), "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert "parent-only-skill" not in {skill["name"] for skill in payload["skills"]}
    assert attempts == []
