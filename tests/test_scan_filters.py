"""Filtered scan regression tests for issue #39.

Every test builds a synthetic home under ``tmp_path`` through the ``mock_home``
fixture; no live home, config, or skill directory is touched.
"""

from __future__ import annotations

import json
import re
from dataclasses import replace
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace
from typing import Any

import pytest
from typer.testing import CliRunner

import skill_lens.cli as cli
from skill_lens.cli import app
from skill_lens.core import scanner
from skill_lens.core.discovery import (
    DiscoveryIndex,
    UnreadableRoot,
    discover,
)
from skill_lens.core.exitcodes import ExitCode
from skill_lens.core.scanner import build_scan_report, scan_severities
from skill_lens.models.enums import Scope, Severity
from skill_lens.registry.loader import AgentDefinition, load_registry
from tests.fixtures.builders import make_skill, relative_symlink, write_skill
from tests.fixtures.oshelpers import (
    IS_WINDOWS,
    deny_read,
    is_link,
    make_folder_link,
    restore_read,
    running_as_root,
)
from tests.fixtures.plain_runner import PlainRunner
from tests.fixtures.scenarios import build_scenario

runner = PlainRunner()
raw_runner = CliRunner()
windows_only = pytest.mark.skipif(not IS_WINDOWS, reason="Windows-only mixed-case regression")
case_sensitive_control = pytest.mark.skipif(
    IS_WINDOWS, reason="Windows path comparisons are case-insensitive"
)


def _build_inventory(home: Path) -> Path:
    """A synthetic inventory covering all four scopes, variants and shared rows."""
    project = home / "project"
    (project / ".git").mkdir(parents=True, exist_ok=True)

    # User-scope rows: a solo skill, a shared symlink library and two variants.
    make_skill(home / ".claude" / "skills" / "user-only", "user-only", "Claude user skill.")
    library = home / ".agents" / "skills" / "shared-lib"
    make_skill(library, "shared-lib", "Shared canonical skill.")
    for root in (".claude/skills", ".pi/agent/skills", ".qoder/skills"):
        relative_symlink(library, home / root / "shared-lib")

    make_skill(
        home / ".claude" / "skills" / "deploy",
        "deploy",
        "Personal deploy.",
        body="# Instructions\n\nPersonal body.\n",
    )
    make_skill(
        home / ".agents" / "skills" / "deploy",
        "deploy",
        "Shared deploy.",
        body="# Instructions\n\nShared body.\n",
    )

    # Project-scope rows: one plain project skill and one mixed-scope target
    # whose canonical copy is project-scoped but also has a Claude user link.
    make_skill(
        project / ".agents" / "skills" / "project-only",
        "project-only",
        "Project skill.",
    )
    mixed = project / ".agents" / "skills" / "mixed"
    make_skill(mixed, "mixed", "Project canonical mixed skill.")
    relative_symlink(mixed, home / ".claude" / "skills" / "mixed")

    # System and plugin rows reachable only by Codex.
    make_skill(
        home / ".codex" / "skills" / ".system" / "system-only",
        "system-only",
        "Codex system skill.",
    )
    make_skill(
        home / ".codex" / ".tmp" / "plugins" / "plug" / "skills" / "plugin-only",
        "plugin-only",
        "Codex plugin skill.",
    )
    return project


def _invoke(
    home: Path,
    args: list[str],
    *,
    cwd: Path | None = None,
    json_mode: bool = True,
) -> Any:
    command = ["scan", "--sandbox", str(home), "--cwd", str(cwd or home), *args]
    if json_mode:
        command.append("--json")
    return runner.invoke(app, command)


def _payload(
    home: Path,
    args: list[str],
    *,
    cwd: Path | None = None,
    expect_exit: int = 0,
) -> dict[str, Any]:
    result = _invoke(home, args, cwd=cwd)
    assert result.exit_code == expect_exit, result.output
    return json.loads(result.stdout)


def _rows_by_name(payload: dict[str, Any], name: str) -> list[dict[str, Any]]:
    return [row for row in payload["skills"] if row["name"] == name]


def _forbid_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("discovery must not run for invalid filters")

    monkeypatch.setattr(scanner, "discover", forbidden)


# ---------------------------------------------------------------------------
# Filter selection: union, intersection, duplicates, every scope, mixed scope
# ---------------------------------------------------------------------------


def test_every_scope_json_and_text(mock_home: Path) -> None:
    project = _build_inventory(mock_home)
    expected = {
        "user": ({"user-only", "shared-lib", "deploy"}, 4, "user_skills", 3),
        "project": ({"project-only", "mixed"}, 2, "project_skills", 1),
        "system": ({"system-only"}, 1, "system_skills", 0),
        "plugin": ({"plugin-only"}, 1, "plugin_skills", 0),
    }
    for scope, (names, count, key, symlinks) in expected.items():
        payload = _payload(mock_home, ["--scope", scope], cwd=project)
        assert {row["name"] for row in payload["skills"]} == names
        summary = payload["summary"]
        assert summary[key] == count
        assert summary["total_skills"] == count
        assert summary["symlink_entrypoints"] == symlinks
        assert summary["canonical_skill_count"] == (count if scope == "user" else 0)
        for other_scope in expected:
            if other_scope != scope:
                other_key = expected[other_scope][2]
                assert summary[other_key] == 0
        # Gemini's .agents/skills alias is generic shared storage: it reaches
        # rows but never claims Gemini as detected on its own.
        assert summary["detected_agents"] == sorted(
            {agent for row in payload["skills"] for agent in row["agents"] if agent != "gemini"}
        )

        text_result = _invoke(mock_home, ["--scope", scope], cwd=project, json_mode=False)
        assert text_result.exit_code == 0
        for name in names:
            assert name in text_result.stdout
        for other_name in {
            "user-only",
            "shared-lib",
            "deploy",
            "project-only",
            "mixed",
            "system-only",
            "plugin-only",
        } - names:
            assert other_name not in text_result.stdout


def test_repeated_filters_union_and_duplicates(mock_home: Path) -> None:
    project = _build_inventory(mock_home)

    user = _payload(mock_home, ["--scope", "user"], cwd=project)
    user_duplicate = _payload(mock_home, ["--scope", "user", "--scope", "user"], cwd=project)
    assert user_duplicate == user

    combined = _payload(mock_home, ["--scope", "user", "--scope", "project"], cwd=project)
    assert {row["name"] for row in combined["skills"]} == {
        "user-only",
        "shared-lib",
        "deploy",
        "project-only",
        "mixed",
    }
    assert combined["summary"]["user_skills"] == 4
    assert combined["summary"]["project_skills"] == 2
    assert combined["summary"]["canonical_skill_count"] == 4
    assert combined["summary"]["symlink_entrypoints"] == 4

    claude = _payload(mock_home, ["--agent", "claude"], cwd=project)
    claude_duplicate = _payload(mock_home, ["--agent", "claude", "--agent", "claude"], cwd=project)
    assert claude_duplicate == claude

    both_agents = _payload(mock_home, ["--agent", "claude", "--agent", "codex"], cwd=project)
    both_agents_duplicate = _payload(
        mock_home,
        ["--agent", "claude", "--agent", "codex", "--agent", "claude"],
        cwd=project,
    )
    both_agents_reordered = _payload(
        mock_home, ["--agent", "codex", "--agent", "claude"], cwd=project
    )
    assert both_agents_duplicate == both_agents
    assert both_agents_reordered == both_agents


def test_agent_and_scope_intersect_and_filter_counts(mock_home: Path) -> None:
    project = _build_inventory(mock_home)
    payload = _payload(
        mock_home,
        ["--agent", "codex", "--scope", "user"],
        cwd=project,
    )
    assert {row["name"] for row in payload["skills"]} == {"shared-lib", "deploy"}
    summary = payload["summary"]
    assert summary == {
        "detected_agents": ["codex"],
        "user_skills": 2,
        "project_skills": 0,
        "system_skills": 0,
        "plugin_skills": 0,
        "canonical_skill_count": 2,
        "symlink_entrypoints": 0,
        "total_skills": 2,
    }
    for row in payload["skills"]:
        assert row["agents"] == ["codex"]
        assert row["entrypoint_count"] == 1
        assert row["is_symlink"] is False

    # Codex reaches the project canonical copy directly, so the mixed row
    # loses its Claude user symlink from the selected-agent metadata.
    project_payload = _payload(
        mock_home,
        ["--agent", "codex", "--scope", "project"],
        cwd=project,
    )
    assert {row["name"] for row in project_payload["skills"]} == {"project-only", "mixed"}
    assert project_payload["summary"]["detected_agents"] == ["codex"]
    mixed = _rows_by_name(project_payload, "mixed")[0]
    assert mixed["agents"] == ["codex"]
    assert mixed["entrypoint_count"] == 1
    assert mixed["is_symlink"] is False
    assert project_payload["summary"]["symlink_entrypoints"] == 0
    assert project_payload["summary"]["canonical_skill_count"] == 0

    # Scope alone keeps full metadata for the same row.
    scope_only = _payload(mock_home, ["--scope", "project"], cwd=project)
    full_mixed = _rows_by_name(scope_only, "mixed")[0]
    assert len(full_mixed["agents"]) > 1
    assert full_mixed["entrypoint_count"] == 2
    assert full_mixed["is_symlink"] is True
    assert scope_only["summary"]["symlink_entrypoints"] == 1


def test_mixed_scope_target_filters_by_row_scope(mock_home: Path) -> None:
    project = _build_inventory(mock_home)
    payload = _payload(
        mock_home,
        ["--agent", "claude", "--scope", "project"],
        cwd=project,
    )
    assert [row["name"] for row in payload["skills"]] == ["mixed"]
    row = payload["skills"][0]
    assert row["scope"] == "project"
    assert row["agents"] == ["claude"]
    assert row["entrypoint_count"] == 1
    assert row["is_symlink"] is True
    assert payload["summary"] == {
        "detected_agents": ["claude"],
        "user_skills": 0,
        "project_skills": 1,
        "system_skills": 0,
        "plugin_skills": 0,
        "canonical_skill_count": 0,
        "symlink_entrypoints": 1,
        "total_skills": 1,
    }

    user_payload = _payload(
        mock_home,
        ["--agent", "claude", "--scope", "user"],
        cwd=project,
    )
    assert "mixed" not in {row["name"] for row in user_payload["skills"]}
    assert {row["name"] for row in user_payload["skills"]} == {
        "user-only",
        "shared-lib",
        "deploy",
    }
    assert user_payload["summary"]["canonical_skill_count"] == 3
    assert user_payload["summary"]["symlink_entrypoints"] == 1


def test_empty_filtered_view_has_zero_counts_and_empty_arrays(mock_home: Path) -> None:
    project = _build_inventory(mock_home)
    unfiltered = _payload(mock_home, [], cwd=project)
    empty = _payload(
        mock_home,
        ["--agent", "claude", "--scope", "system", "--fail-on", "info"],
        cwd=project,
    )
    assert set(empty) == set(unfiltered)
    assert set(empty["summary"]) == set(unfiltered["summary"])
    assert empty["skills"] == []
    assert empty["unreadable"] == []
    assert empty["summary"] == {
        "detected_agents": [],
        "user_skills": 0,
        "project_skills": 0,
        "system_skills": 0,
        "plugin_skills": 0,
        "canonical_skill_count": 0,
        "symlink_entrypoints": 0,
        "total_skills": 0,
    }
    text = _invoke(
        mock_home,
        ["--agent", "claude", "--scope", "system"],
        cwd=project,
        json_mode=False,
    )
    assert text.exit_code == 0
    assert "Detected Agents:" in text.stdout
    assert "user-only" not in text.stdout


# ---------------------------------------------------------------------------
# Entrypoint metadata: selected agents, distinct paths, variant stability
# ---------------------------------------------------------------------------


def test_selected_agent_entrypoints_are_unique_and_derived(mock_home: Path) -> None:
    project = _build_inventory(mock_home)
    shared = _rows_by_name(_payload(mock_home, ["--scope", "user"], cwd=project), "shared-lib")[0]
    assert shared["entrypoint_count"] == 4
    assert shared["is_symlink"] is True

    claude = _rows_by_name(_payload(mock_home, ["--agent", "claude"], cwd=project), "shared-lib")[0]
    assert claude["agents"] == ["claude"]
    assert claude["entrypoint_count"] == 1
    assert claude["is_symlink"] is True

    codex = _rows_by_name(_payload(mock_home, ["--agent", "codex"], cwd=project), "shared-lib")[0]
    assert codex["agents"] == ["codex"]
    assert codex["entrypoint_count"] == 1
    assert codex["is_symlink"] is False

    opencode = _rows_by_name(
        _payload(mock_home, ["--agent", "opencode"], cwd=project), "shared-lib"
    )[0]
    assert opencode["agents"] == ["opencode"]
    assert opencode["entrypoint_count"] == 2
    assert opencode["is_symlink"] is True

    selected = _payload(mock_home, ["--agent", "codex"], cwd=project)
    assert selected["summary"]["symlink_entrypoints"] == 0
    claude_payload = _payload(mock_home, ["--agent", "claude"], cwd=project)
    # Claude sees shared-lib and mixed through symlinks only.
    assert claude_payload["summary"]["symlink_entrypoints"] == 2

    # Two selected agents reaching the same path count it once; OpenCode's own
    # two roots for shared-lib still contribute two distinct paths.
    overlap = _payload(
        mock_home, ["--agent", "claude", "--agent", "opencode", "--scope", "user"], cwd=project
    )
    user_only = _rows_by_name(overlap, "user-only")[0]
    assert user_only["agents"] == ["claude", "opencode"]
    assert user_only["entrypoint_count"] == 1
    assert user_only["is_symlink"] is False
    shared_overlap = _rows_by_name(overlap, "shared-lib")[0]
    assert shared_overlap["agents"] == ["claude", "opencode"]
    assert shared_overlap["entrypoint_count"] == 2
    assert shared_overlap["is_symlink"] is True
    assert overlap["summary"]["symlink_entrypoints"] == 1


def test_duplicate_root_paths_are_counted_once(mock_home: Path) -> None:
    (mock_home / ".git").mkdir()
    make_skill(mock_home / ".agents" / "skills" / "dedupe", "dedupe", "Same path twice.")
    target = mock_home / "library" / "dedupe-link"
    make_skill(target, "dedupe-link", "Linked same path twice.")
    relative_symlink(target, mock_home / ".agents" / "skills" / "dedupe-link")

    payload = _payload(mock_home, ["--agent", "codex"])
    rows = {row["name"]: row for row in payload["skills"]}
    assert set(rows) == {"dedupe", "dedupe-link"}
    assert rows["dedupe"]["scope"] == "project"
    assert rows["dedupe"]["agents"] == ["codex"]
    assert rows["dedupe"]["entrypoint_count"] == 1
    assert rows["dedupe"]["is_symlink"] is False
    assert rows["dedupe-link"]["agents"] == ["codex"]
    assert rows["dedupe-link"]["entrypoint_count"] == 1
    assert rows["dedupe-link"]["is_symlink"] is True
    assert payload["summary"]["symlink_entrypoints"] == 1
    assert payload["summary"]["project_skills"] == 2
    assert payload["summary"]["canonical_skill_count"] == 0


def _mixed_case_codex_registry() -> dict[str, AgentDefinition]:
    """Codex with a shared-global root spelled in another case."""
    codex = load_registry()["codex"]
    roots = tuple(
        replace(root, path=".AGENTS/skills") if root.id == "codex_shared_global" else root
        for root in codex.roots
    )
    return {"codex": replace(codex, roots=roots)}


@windows_only
def test_windows_mixed_case_duplicate_root_junction_counted_once(mock_home: Path) -> None:
    (mock_home / ".git").mkdir()
    target = mock_home / "library" / "linked"
    make_skill(target, "linked", "Linked Windows skill.")
    link = make_folder_link(target, mock_home / ".agents" / "skills" / "linked")
    assert is_link(link)
    if not (mock_home / ".AGENTS").exists():
        pytest.skip("mixed-case duplicate roots require a case-insensitive volume")

    registry = _mixed_case_codex_registry()
    index = discover(mock_home, mock_home, registry)
    entries = [entry for entry in index.entries if entry.name == "linked"]
    assert len(entries) == 1
    raw_paths = {hit.entrypoint_path for hit in entries[0].hits}
    assert len(entries[0].hits) == 2
    assert len(raw_paths) == 2
    assert len({Path(path) for path in raw_paths}) == 1

    report = build_scan_report(
        mock_home,
        mock_home,
        index=index,
        registry=registry,
        agents=("codex",),
    )
    assert len(report.skills) == 1
    row = report.skills[0]
    assert row.name == "linked"
    assert row.scope is Scope.PROJECT
    assert row.agents == ("codex",)
    assert row.entrypoint_count == 1
    assert row.is_symlink is True
    assert report.summary.symlink_entrypoints == 1


@case_sensitive_control
def test_posix_mixed_case_duplicate_roots_stay_distinct(mock_home: Path) -> None:
    (mock_home / ".git").mkdir()
    target = mock_home / "library" / "linked"
    make_skill(target, "linked", "Linked POSIX skill.")
    make_folder_link(target, mock_home / ".agents" / "skills" / "linked")
    if (mock_home / ".AGENTS").exists():
        pytest.skip("case-insensitive filesystem cannot store .agents and .AGENTS separately")
    make_folder_link(target, mock_home / ".AGENTS" / "skills" / "linked")

    registry = _mixed_case_codex_registry()
    index = discover(mock_home, mock_home, registry)
    entries = [entry for entry in index.entries if entry.name == "linked"]
    assert len(entries) == 1
    raw_paths = {hit.entrypoint_path for hit in entries[0].hits}
    assert len(entries[0].hits) == 2
    assert len(raw_paths) == 2
    assert len({Path(path) for path in raw_paths}) == 2

    report = build_scan_report(
        mock_home,
        mock_home,
        index=index,
        registry=registry,
        agents=("codex",),
    )
    assert len(report.skills) == 1
    row = report.skills[0]
    assert row.agents == ("codex",)
    assert row.entrypoint_count == 2
    assert row.is_symlink is True
    assert report.summary.symlink_entrypoints == 2


def test_case_insensitive_volume_single_link_counted_once(mock_home: Path) -> None:
    (mock_home / ".git").mkdir()
    target = mock_home / "library" / "linked"
    make_skill(target, "linked", "Linked case-insensitive skill.")
    link = make_folder_link(target, mock_home / ".agents" / "skills" / "linked")
    assert is_link(link)
    if not (mock_home / ".AGENTS").exists():
        pytest.skip("single-link regression requires a case-insensitive volume")

    registry = _mixed_case_codex_registry()
    index = discover(mock_home, mock_home, registry)
    entries = [entry for entry in index.entries if entry.name == "linked"]
    assert len(entries) == 1
    raw_paths = {hit.entrypoint_path for hit in entries[0].hits}
    assert len(entries[0].hits) == 2
    assert len(raw_paths) == 2

    report = build_scan_report(
        mock_home,
        mock_home,
        index=index,
        registry=registry,
        agents=("codex",),
    )
    assert len(report.skills) == 1
    row = report.skills[0]
    assert row.name == "linked"
    assert row.scope is Scope.PROJECT
    assert row.agents == ("codex",)
    assert row.entrypoint_count == 1
    assert row.is_symlink is True
    assert report.summary.symlink_entrypoints == 1


@pytest.mark.skipif(IS_WINDOWS, reason="POSIX equivalent-parent simulation")
def test_posix_equivalent_parent_directories_counted_once(mock_home: Path) -> None:
    (mock_home / ".git").mkdir()
    target = mock_home / "library" / "linked"
    make_skill(target, "linked", "Linked equivalent-parent skill.")
    make_folder_link(target, mock_home / ".agents" / "skills" / "linked")
    if (mock_home / ".AGENTS").exists():
        pytest.skip("requires a case-sensitive filesystem for a separate .AGENTS link")
    make_folder_link(mock_home / ".agents", mock_home / ".AGENTS")
    assert (mock_home / ".AGENTS" / "skills" / "linked").exists()

    registry = _mixed_case_codex_registry()
    index = discover(mock_home, mock_home, registry)
    entries = [entry for entry in index.entries if entry.name == "linked"]
    assert len(entries) == 1
    raw_paths = {hit.entrypoint_path for hit in entries[0].hits}
    assert len(entries[0].hits) == 2
    assert len(raw_paths) == 2
    assert len({Path(path) for path in raw_paths}) == 2

    report = build_scan_report(
        mock_home,
        mock_home,
        index=index,
        registry=registry,
        agents=("codex",),
    )
    assert len(report.skills) == 1
    row = report.skills[0]
    assert row.agents == ("codex",)
    assert row.entrypoint_count == 1
    assert row.is_symlink is True
    assert report.summary.symlink_entrypoints == 1


@pytest.mark.skipif(IS_WINDOWS, reason="POSIX casefold parent probe")
@pytest.mark.parametrize(
    "error",
    [PermissionError("denied"), FileNotFoundError("missing")],
    ids=["unreadable", "missing"],
)
def test_selected_entrypoint_paths_tolerates_parent_probe_failure(
    monkeypatch: pytest.MonkeyPatch, error: OSError
) -> None:
    def fail_samefile(self: Path, other: object) -> bool:
        raise error

    monkeypatch.setattr(Path, "samefile", fail_samefile)
    entry = SimpleNamespace(entrypoint_path="")
    hits = [
        SimpleNamespace(entrypoint_path="/home/me/.agents/skills/link"),
        SimpleNamespace(entrypoint_path="/home/me/.AGENTS/skills/link"),
    ]
    assert scanner._selected_entrypoint_paths(entry, hits) == (
        "/home/me/.agents/skills/link",
        "/home/me/.AGENTS/skills/link",
    )


@pytest.mark.skipif(IS_WINDOWS, reason="POSIX casefold probe guard")
def test_selected_entrypoint_paths_does_not_probe_ordinary_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def forbidden_samefile(self: Path, other: object) -> bool:
        raise AssertionError("samefile must only run for a POSIX casefold collision")

    monkeypatch.setattr(Path, "samefile", forbidden_samefile)
    entry = SimpleNamespace(entrypoint_path="")
    hits = [
        SimpleNamespace(entrypoint_path="/home/me/.agents/skills/one"),
        SimpleNamespace(entrypoint_path="/home/me/.agents/skills/one"),
        SimpleNamespace(entrypoint_path="/home/me/.agents/skills/two"),
        SimpleNamespace(entrypoint_path="/home/me/.claude/skills/one"),
        SimpleNamespace(entrypoint_path="/home/me/.agents/skills/One"),
    ]
    assert scanner._selected_entrypoint_paths(entry, hits) == (
        "/home/me/.agents/skills/one",
        "/home/me/.agents/skills/two",
        "/home/me/.claude/skills/one",
        "/home/me/.agents/skills/One",
    )


def test_selected_entrypoint_paths_uses_windows_lexical_equality(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(scanner, "Path", PureWindowsPath)
    entry = SimpleNamespace(entrypoint_path="")
    hits = [
        SimpleNamespace(entrypoint_path="C:/Users/User/.agents/skills/link"),
        SimpleNamespace(entrypoint_path="C:/Users/USER/.agents/skills/link"),
        SimpleNamespace(entrypoint_path=r"C:\Users\User\.agents\skills\link"),
        SimpleNamespace(entrypoint_path="C:/Users/User/.agents/skills/other"),
        SimpleNamespace(entrypoint_path="C:/Users/User/library/link"),
    ]
    assert scanner._selected_entrypoint_paths(entry, hits) == (
        "C:/Users/User/.agents/skills/link",
        "C:/Users/User/.agents/skills/other",
        "C:/Users/User/library/link",
    )


def test_variant_label_stays_stable_after_agent_filter(mock_home: Path) -> None:
    project = _build_inventory(mock_home)
    unfiltered = _payload(mock_home, [], cwd=project)
    labels = {
        row["canonical_path"]: row["variant_label"]
        for row in unfiltered["skills"]
        if row["name"] == "deploy"
    }
    assert set(labels.values()) == {"A", "B"}

    for agent_id in ("claude", "codex"):
        filtered = _payload(mock_home, ["--agent", agent_id], cwd=project)
        rows = _rows_by_name(filtered, "deploy")
        assert len(rows) == 1
        assert rows[0]["variant_label"] == labels[rows[0]["canonical_path"]]
    codex_row = _rows_by_name(_payload(mock_home, ["--agent", "codex"], cwd=project), "deploy")[0]
    assert codex_row["variant_label"] == "B"


def test_agent_filter_ignores_disabled_settings(mock_home: Path) -> None:
    build_scenario("disabled_override", mock_home)
    result = _invoke(mock_home, ["--agent", "claude"])
    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    rows = _rows_by_name(payload, "legacy")
    assert len(rows) == 1
    assert rows[0]["agents"] == ["claude"]


def test_injected_index_fallback_path_and_scope_enum(mock_home: Path) -> None:
    make_skill(mock_home / ".claude" / "skills" / "fallback", "fallback", "Fallback path.")
    index = discover(mock_home, mock_home)
    entry = index.entries[0]
    hit = replace(entry.hits[0], entrypoint_path="")
    synthetic = DiscoveryIndex(
        home=index.home,
        cwd=index.cwd,
        entries=[replace(entry, hits=(hit,))],
        unreadable_roots=[],
    )
    report = build_scan_report(
        mock_home,
        mock_home,
        index=synthetic,
        agents=("claude",),
        scopes=(Scope.USER,),
    )
    assert len(report.skills) == 1
    assert report.skills[0].entrypoint_count == 1
    assert report.skills[0].agents == ("claude",)


# ---------------------------------------------------------------------------
# Health findings and exit thresholds follow the visible view
# ---------------------------------------------------------------------------


def _build_health_home(home: Path) -> None:
    make_skill(home / ".claude" / "skills" / "clean", "clean", "Clean Claude skill.")
    write_skill(
        home / ".codex" / "skills" / "broken-codex",
        "---\nname: broken-codex\ndescription: [unclosed\n---\nbody\n",
    )


def test_excluded_health_findings_do_not_fail_threshold(mock_home: Path) -> None:
    _build_health_home(mock_home)
    unfiltered = _invoke(mock_home, ["--fail-on", "error"])
    assert unfiltered.exit_code == int(ExitCode.FINDINGS)
    assert "broken-codex" in unfiltered.stdout

    excluded = _invoke(mock_home, ["--agent", "claude", "--fail-on", "error"])
    assert excluded.exit_code == int(ExitCode.OK)
    payload = json.loads(excluded.stdout)
    assert [row["name"] for row in payload["skills"]] == ["clean"]
    assert payload["summary"]["detected_agents"] == ["claude"]
    text = _invoke(mock_home, ["--agent", "claude"], json_mode=False)
    assert "broken-codex" not in text.stdout

    included = _invoke(mock_home, ["--agent", "codex", "--fail-on", "error"])
    assert included.exit_code == int(ExitCode.FINDINGS)
    included_payload = json.loads(included.stdout)
    broken = _rows_by_name(included_payload, "broken-codex")
    assert len(broken) == 1
    assert broken[0]["health_status"] == "malformed_frontmatter"
    assert included_payload["summary"]["detected_agents"] == ["codex"]

    scope_excluded = _invoke(
        mock_home,
        ["--agent", "codex", "--scope", "project", "--fail-on", "error"],
    )
    assert scope_excluded.exit_code == int(ExitCode.OK)
    assert json.loads(scope_excluded.stdout)["skills"] == []


# ---------------------------------------------------------------------------
# Unreadable roots, depth truncation and blocked-root-only views
# ---------------------------------------------------------------------------


def _root_warnings() -> DiscoveryIndex:
    return DiscoveryIndex(
        home="/h",
        cwd="/h",
        entries=[],
        unreadable_roots=[
            UnreadableRoot("claude", "claude_personal", "/h/.claude/skills", "permission"),
            UnreadableRoot("codex", "codex_global", "/h/.codex/skills", "depth_limit_truncated"),
            UnreadableRoot("claude", "missing_root", "/h/.claude/unknown", "permission"),
            UnreadableRoot("unknown_agent", "whatever", "/h/unknown", "permission"),
        ],
    )


def test_unreadable_root_filtering_by_agent_and_scope(mock_home: Path) -> None:
    index = _root_warnings()
    unfiltered = build_scan_report(mock_home, mock_home, index=index)
    assert len(unfiltered.unreadable) == 4
    assert scan_severities(unfiltered) == (Severity.WARNING,) * 4

    claude_only = build_scan_report(mock_home, mock_home, index=index, agents=("claude",))
    assert [item["root"] for item in claude_only.unreadable] == [
        "claude_personal",
        "missing_root",
    ]
    assert scan_severities(claude_only) == (Severity.WARNING, Severity.WARNING)

    claude_user = build_scan_report(
        mock_home,
        mock_home,
        index=index,
        agents=("claude",),
        scopes=("user",),
    )
    assert [item["root"] for item in claude_user.unreadable] == ["claude_personal"]

    user_only = build_scan_report(mock_home, mock_home, index=index, scopes=("user",))
    assert [item["root"] for item in user_only.unreadable] == [
        "claude_personal",
        "codex_global",
    ]
    assert any(item["detail"] == "depth_limit_truncated" for item in user_only.unreadable)

    project_only = build_scan_report(mock_home, mock_home, index=index, scopes=("project",))
    assert project_only.unreadable == ()
    assert project_only.skills == ()
    assert project_only.summary.detected_agents == ()
    assert project_only.summary.total_skills == 0
    assert scan_severities(project_only) == ()

    codex_project = build_scan_report(
        mock_home,
        mock_home,
        index=index,
        agents=("codex",),
        scopes=("project",),
    )
    assert codex_project.unreadable == ()


def test_blocked_root_only_view_keeps_warning_and_zero_rows(mock_home: Path) -> None:
    index = _root_warnings()
    report = build_scan_report(
        mock_home,
        mock_home,
        index=index,
        agents=("claude",),
        scopes=("user",),
    )
    payload = report.to_dict()
    assert payload["skills"] == []
    assert payload["unreadable"] == [
        {
            "agent": "claude",
            "root": "claude_personal",
            "path": "/h/.claude/skills",
            "detail": "permission",
        }
    ]
    assert payload["summary"] == {
        "detected_agents": [],
        "user_skills": 0,
        "project_skills": 0,
        "system_skills": 0,
        "plugin_skills": 0,
        "canonical_skill_count": 0,
        "symlink_entrypoints": 0,
        "total_skills": 0,
    }
    assert scan_severities(report) == (Severity.WARNING,)


@pytest.mark.skipif(running_as_root(), reason="root bypasses file permissions")
def test_cli_unreadable_root_thresholds_and_text(mock_home: Path) -> None:
    make_skill(mock_home / ".grok" / "skills" / "clean", "clean", "Clean Grok skill.")
    blocked = mock_home / ".claude" / "skills"
    blocked.mkdir(parents=True)
    make_skill(blocked / "hidden", "hidden", "Hidden by blocked root.")
    deny_read(blocked)
    try:
        unfiltered = _invoke(mock_home, ["--fail-on", "warning"])
        assert unfiltered.exit_code == int(ExitCode.FINDINGS)
        payload = json.loads(unfiltered.stdout)
        assert payload["unreadable"]

        grok = _invoke(
            mock_home,
            ["--agent", "grok", "--scope", "user", "--fail-on", "warning"],
        )
        assert grok.exit_code == int(ExitCode.OK)
        grok_payload = json.loads(grok.stdout)
        assert grok_payload["unreadable"] == []
        assert [row["name"] for row in grok_payload["skills"]] == ["clean"]

        claude = _invoke(
            mock_home,
            ["--agent", "claude", "--scope", "user", "--fail-on", "warning"],
        )
        assert claude.exit_code == int(ExitCode.FINDINGS)
        claude_payload = json.loads(claude.stdout)
        assert claude_payload["skills"] == []
        assert len(claude_payload["unreadable"]) == 1
        assert claude_payload["unreadable"][0]["agent"] == "claude"
        assert claude_payload["summary"]["detected_agents"] == []

        claude_project = _invoke(
            mock_home,
            ["--agent", "claude", "--scope", "project", "--fail-on", "warning"],
        )
        assert claude_project.exit_code == int(ExitCode.OK)
        assert json.loads(claude_project.stdout)["unreadable"] == []

        text = _invoke(
            mock_home,
            ["--agent", "claude", "--scope", "user"],
            json_mode=False,
        )
        assert text.exit_code == 0
        assert "Unreadable roots:" in text.stdout
        assert "hidden" not in text.stdout
    finally:
        restore_read(blocked, 0o755)


# ---------------------------------------------------------------------------
# Validation before discovery and literal diagnostics
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (["--agent", "nope"], "unknown agent 'nope'. Known agents:"),
        (["--agent", "claude", "--agent", "nope"], "unknown agent 'nope'. Known agents:"),
        (["--agent", ""], "--agent requires a non-empty agent id."),
        (["--agent", "   "], "--agent requires a non-empty agent id."),
        (["--agent", "claude,codex"], "unknown agent 'claude,codex'. Known agents:"),
        (
            ["--scope", "global"],
            "unknown scope 'global'. Valid scopes: user, project, system, plugin.",
        ),
        (
            ["--scope", "user", "--scope", "bogus"],
            "unknown scope 'bogus'. Valid scopes: user, project, system, plugin.",
        ),
        (
            ["--scope", ""],
            "--scope requires a non-empty scope. Valid scopes: user, project, system, plugin.",
        ),
        (
            ["--scope", "   "],
            "--scope requires a non-empty scope. Valid scopes: user, project, system, plugin.",
        ),
        (["--scope", "User"], "unknown scope 'User'. Valid scopes: user, project, system, plugin."),
        (
            ["--agent", "claude", "--scope", "nope"],
            "unknown scope 'nope'. Valid scopes: user, project, system, plugin.",
        ),
    ],
)
def test_invalid_filters_exit_2_before_discovery(
    mock_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    args: list[str],
    expected: str,
) -> None:
    _forbid_discovery(monkeypatch)
    result = raw_runner.invoke(
        app,
        ["scan", "--sandbox", str(mock_home), *args, "--json"],
    )
    assert result.exit_code == int(ExitCode.USAGE)
    assert result.stdout_bytes == b""
    stderr = result.stderr_bytes.decode("utf-8")
    assert f"Error: {expected}" in stderr
    assert "Traceback" not in stderr
    assert "MarkupError" not in stderr


def test_invalid_filter_text_mode_emits_nothing_on_stdout(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _forbid_discovery(monkeypatch)
    result = raw_runner.invoke(
        app,
        ["scan", "--sandbox", str(mock_home), "--agent", "nope"],
    )
    assert result.exit_code == int(ExitCode.USAGE)
    assert result.stdout_bytes == b""
    assert b"unknown agent 'nope'" in result.stderr_bytes


@pytest.mark.parametrize(
    "token",
    [
        "[/]",
        "[bold red]",
        "[link=http://evil.com]pwn[/link]",
        "brackets[inside]here",
        ":100:[x]",
    ],
)
def test_markup_looking_filter_values_are_literal(
    mock_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    token: str,
) -> None:
    _forbid_discovery(monkeypatch)
    agent_result = raw_runner.invoke(
        app,
        ["scan", "--sandbox", str(mock_home), "--agent", token, "--json"],
    )
    assert agent_result.exit_code == int(ExitCode.USAGE)
    assert agent_result.stdout_bytes == b""
    stderr = agent_result.stderr_bytes.decode("utf-8")
    assert "Traceback" not in stderr and "MarkupError" not in stderr
    assert f"Error: unknown agent '{token}'. Known agents:" in stderr

    scope_result = raw_runner.invoke(
        app,
        ["scan", "--sandbox", str(mock_home), "--scope", token, "--json"],
    )
    assert scope_result.exit_code == int(ExitCode.USAGE)
    assert scope_result.stdout_bytes == b""
    stderr = scope_result.stderr_bytes.decode("utf-8")
    assert "Traceback" not in stderr and "MarkupError" not in stderr
    assert f"Error: unknown scope '{token}'. Valid scopes: user, project, system, plugin." in stderr


_RAW_CONTROL_EXCEPT_LF = re.compile(r"[\x00-\x09\x0b-\x1f\x7f-\x9f]")


def _sanitized_stderr(result: Any) -> str:
    text = result.stderr_bytes.decode("utf-8").replace("\r\n", "\n")
    assert "\x1b" not in text
    assert not _RAW_CONTROL_EXCEPT_LF.search(text), (
        f"raw control chars in stderr: {_RAW_CONTROL_EXCEPT_LF.findall(text)!r}"
    )
    assert text.endswith("\n")
    assert text.count("\n") == 1
    assert "Traceback" not in text and "MarkupError" not in text
    return text


@pytest.mark.parametrize(
    ("flag", "expected"),
    [
        (
            "--agent",
            "Error: unknown agent 'bad?[31mcolor?[0m'. Known agents:",
        ),
        (
            "--scope",
            "Error: unknown scope 'bad?[31mcolor?[0m'. "
            "Valid scopes: user, project, system, plugin.",
        ),
    ],
)
def test_control_escapes_in_filter_diagnostics_are_sanitized(
    mock_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    flag: str,
    expected: str,
) -> None:
    _forbid_discovery(monkeypatch)
    result = raw_runner.invoke(
        app,
        [
            "scan",
            "--sandbox",
            str(mock_home),
            flag,
            "bad\x1b[31mcolor\x1b[0m",
            "--json",
        ],
    )
    assert result.exit_code == int(ExitCode.USAGE)
    assert result.stdout_bytes == b""
    stderr = _sanitized_stderr(result)
    assert expected in stderr
    assert b"\x1b[31mcolor" not in result.stderr_bytes


@pytest.mark.parametrize("flag", ["--agent", "--scope"])
def test_filter_newlines_and_controls_are_sanitized_keeping_literals(
    mock_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    flag: str,
) -> None:
    _forbid_discovery(monkeypatch)
    token = "bad\nforged\rline\t\x00\x07\x7f\x9b[bold red]:100:[/]"
    result = raw_runner.invoke(
        app,
        [
            "scan",
            "--sandbox",
            str(mock_home),
            flag,
            token,
            "--json",
        ],
    )
    assert result.exit_code == int(ExitCode.USAGE)
    assert result.stdout_bytes == b""
    stderr = _sanitized_stderr(result)
    assert "bad?forged?line?????[bold red]:100:[/]" in stderr
    assert "\U0001f4af" not in stderr
    assert token.encode("utf-8") not in result.stderr_bytes


def test_core_validation_happens_before_discovery(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _forbid_discovery(monkeypatch)
    with pytest.raises(KeyError, match="unknown agent 'nope'"):
        build_scan_report(mock_home, mock_home, agents=("nope",))
    with pytest.raises(ValueError, match="unknown scope 'bogus'"):
        build_scan_report(mock_home, mock_home, scopes=("bogus",))
    with pytest.raises(ValueError, match="non-empty agent"):
        build_scan_report(mock_home, mock_home, agents=(" ",))


def test_sandbox_and_fail_on_validation_are_kept(
    mock_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    _forbid_discovery(monkeypatch)
    sandbox_result = raw_runner.invoke(
        app,
        [
            "scan",
            "--sandbox",
            str(mock_home),
            "--cwd",
            str(outside),
            "--agent",
            "claude",
            "--json",
        ],
    )
    assert sandbox_result.exit_code != 0
    assert "sandbox" in (sandbox_result.stdout + sandbox_result.stderr).lower()
    assert sandbox_result.stdout_bytes == b""

    fail_on_result = raw_runner.invoke(
        app,
        ["scan", "--sandbox", str(mock_home), "--fail-on", "nope", "--json"],
    )
    assert fail_on_result.exit_code == int(ExitCode.USAGE)
    assert fail_on_result.stdout_bytes == b""


def test_cli_passes_validated_registry_and_filters_to_core(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _build_inventory(mock_home)
    captured: dict[str, Any] = {}
    original = cli.build_scan_report

    def spy(*args: Any, **kwargs: Any) -> Any:
        captured["args"] = args
        captured["kwargs"] = kwargs
        return original(*args, **kwargs)

    monkeypatch.setattr(cli, "build_scan_report", spy)
    result = _invoke(
        mock_home,
        ["--agent", "claude", "--agent", "codex", "--scope", "user"],
        cwd=project,
    )
    assert result.exit_code == 0
    assert captured["kwargs"]["agents"] == frozenset({"claude", "codex"})
    assert captured["kwargs"]["scopes"] == frozenset({Scope.USER})
    assert "registry" in captured["kwargs"]
