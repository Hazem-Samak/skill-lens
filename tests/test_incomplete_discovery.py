"""Regressions for incomplete filesystem discovery (#68)."""

from __future__ import annotations

import errno
import json
import os
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from skill_lens.cli import app
from skill_lens.core import oscompat
from skill_lens.core.changes import run_changes
from skill_lens.core.discovery import discover
from skill_lens.core.doctor import build_doctor_report
from skill_lens.core.report import build_report
from skill_lens.models.enums import EntryFormat, Evidence, Scope
from skill_lens.registry.loader import AgentDefinition, AgentRoot
from tests.fixtures.builders import make_skill
from tests.fixtures.oshelpers import deny_read, restore_read, running_as_root

runner = CliRunner()


def _save_report(home: Path, project: Path, name: str) -> Path:
    saved = home / name
    saved.write_text(json.dumps(build_report(home, project).to_dict()), encoding="utf-8")
    return saved


def test_walk_reports_junction_metadata_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    unknown = tmp_path / "unknown"
    unknown.mkdir()

    def fail_metadata(path: str | os.PathLike[str], _platform: str) -> bool:
        if Path(path) == unknown:
            raise PermissionError(errno.EACCES, "injected metadata denial", str(unknown))
        return False

    monkeypatch.setattr(oscompat, "_is_junction", fail_metadata)
    errors: list[OSError] = []
    walked = list(oscompat.walk(tmp_path, "win32", onerror=errors.append))

    assert [Path(dirpath) for dirpath, _dirnames, _filenames in walked] == [tmp_path]
    assert len(errors) == 1
    assert errors[0].filename == str(unknown)


def _agent(
    agent_id: str,
    root_id: str,
    path: str,
    *,
    recursive: bool = False,
    entry_format: EntryFormat = EntryFormat.DIRECTORY,
) -> AgentDefinition:
    root = AgentRoot(
        id=root_id,
        kind="global",
        path=path,
        scope=Scope.USER,
        rank=50,
        rule_id=f"{root_id}_rule",
        evidence=Evidence.DOCUMENTED,
        recursive=recursive,
        entry_format=entry_format,
    )
    return AgentDefinition(
        id=agent_id,
        name=agent_id,
        identity_source="frontmatter_name",
        collision_policy="Shadow",
        policy_evidence=Evidence.DOCUMENTED,
        coexist_policy="shadow",
        walk_boundary="git_root",
        unsearched_rule_id=f"{agent_id}_unsearched",
        roots=(root,),
    )


def test_shared_root_list_error_keeps_cause_and_retries_for_other_agent(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    base = home / ".shared" / "skills"
    make_skill(base / "skill", "skill", "Shared root skill.")
    registry = {
        "a1": _agent("a1", "root-one", ".shared/skills"),
        "a2": _agent("a2", "root-two", ".shared/skills"),
    }
    original_listdir = os.listdir
    calls: list[Path] = []

    def fail_first_list(path: str | os.PathLike[str]) -> list[str]:
        if Path(path) == base:
            calls.append(base)
            if len(calls) == 1:
                raise OSError(errno.EIO, "injected root-list I/O failure", str(base))
        return original_listdir(path)

    monkeypatch.setattr(os, "listdir", fail_first_list)
    index = discover(home, home, registry)

    assert calls[:2] == [base, base]
    assert {
        (item.agent_id, item.root_id, item.path, item.detail) for item in index.unreadable_roots
    } == {("a1", "root-one", str(base), "io")}
    shared = next(entry for entry in index.entries if entry.name == "skill")
    assert {(hit.agent_id, hit.root_id) for hit in shared.hits} == {("a2", "root-two")}


def test_shared_root_stat_permission_failure_retries_for_other_agent(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    base = home / ".shared" / "skills"
    make_skill(base / "skill", "skill", "Shared root skill.")
    registry = {
        "a1": _agent("a1", "root-one", ".shared/skills"),
        "a2": _agent("a2", "root-two", ".shared/skills"),
    }
    original_stat = os.stat
    calls: list[Path] = []

    def fail_first_stat(path: str | os.PathLike[str], *args: Any, **kwargs: Any) -> os.stat_result:
        if Path(path) == base:
            calls.append(base)
            if len(calls) == 1:
                raise PermissionError(errno.EACCES, "injected root-stat denial", str(base))
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", fail_first_stat)
    index = discover(home, home, registry)

    assert calls[:2] == [base, base]
    assert {
        (item.agent_id, item.root_id, item.path, item.detail) for item in index.unreadable_roots
    } == {("a1", "root-one", str(base), "permission_denied")}
    shared = next(entry for entry in index.entries if entry.name == "skill")
    assert {(hit.agent_id, hit.root_id) for hit in shared.hits} == {("a2", "root-two")}


@pytest.mark.skipif(running_as_root(), reason="root bypasses file permissions")
def test_denied_agent_parent_reports_the_configured_search_root(mock_home: Path) -> None:
    home = mock_home.resolve()
    parent = home / ".claude"
    search_root = parent / "skills"
    parent.mkdir()
    make_skill(search_root / "hidden", "hidden", "Hidden behind a denied parent.")
    deny_read(parent)
    try:
        index = discover(home, home)
    finally:
        restore_read(parent, 0o755)

    assert any(
        (item.agent_id, item.root_id, item.path, item.detail)
        == ("claude", "claude_personal", str(search_root), "permission_denied")
        for item in index.unreadable_roots
    )


def test_project_candidate_survives_a_false_path_predicate(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    search_root = project / ".claude" / "skills"
    make_skill(search_root / "project-skill", "project-skill", "Project capability.")
    original_exists = Path.exists

    def false_for_project_root(path: Path) -> bool:
        if path == search_root:
            return False
        return original_exists(path)

    monkeypatch.setattr(Path, "exists", false_for_project_root)
    index = discover(home, project)

    assert any(
        entry.name == "project-skill"
        and any(hit.agent_id == "claude" and hit.root_id == "claude_project" for hit in entry.hits)
        for entry in index.entries
    )


def test_pi_walk_failure_reports_subtree_and_keeps_healthy_sibling(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    base = home / ".pi" / "agent" / "skills"
    blocked = base / "group"
    make_skill(blocked / "hidden", "hidden", "Nested behind a denied group.")
    make_skill(base / "healthy", "healthy", "Readable sibling.")
    original_scandir = os.scandir

    def fail_group(path: str | os.PathLike[str]) -> os.ScandirIterator[str]:
        if Path(path) == blocked:
            raise PermissionError(errno.EACCES, "injected access denial", str(blocked))
        return original_scandir(path)

    monkeypatch.setattr(os, "scandir", fail_group)
    index = discover(home, home)

    assert any(entry.name == "healthy" for entry in index.entries)
    assert not any(entry.name == "hidden" for entry in index.entries)
    assert any(
        item.agent_id == "pi" and item.path == str(blocked) and item.detail == "permission_denied"
        for item in index.unreadable_roots
    )


@pytest.mark.parametrize("policy", ["standard", "opencode"])
def test_standard_and_opencode_walk_failures_keep_healthy_siblings(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch, policy: str
) -> None:
    home = mock_home.resolve()
    if policy == "standard":
        base = home / ".shared"
        blocked = base / "group"
        make_skill(blocked / "skills" / "hidden", "hidden", "Hidden below the failed subtree.")
        make_skill(base / "healthy" / "skills" / "healthy", "healthy", "Readable sibling.")
        agent = _agent("a1", "recursive", ".shared", recursive=True)
    else:
        base = home / ".opencode" / "skills"
        blocked = base / "group"
        make_skill(blocked / "hidden", "hidden", "Hidden below the failed subtree.")
        make_skill(base / "healthy", "healthy", "Readable sibling.")
        agent = _agent("a1", "opencode", ".opencode/skills", entry_format=EntryFormat.OPENCODE_V2)
    original_scandir = os.scandir

    def fail_group(path: str | os.PathLike[str]) -> os.ScandirIterator[str]:
        if Path(path) == blocked:
            raise PermissionError(errno.EACCES, "injected access denial", str(blocked))
        return original_scandir(path)

    monkeypatch.setattr(os, "scandir", fail_group)
    index = discover(home, home, {"a1": agent})

    expected = "healthy"
    assert any(entry.name == expected for entry in index.entries)
    assert not any(entry.name == "hidden" for entry in index.entries)
    assert any(
        item.agent_id == "a1"
        and item.root_id == agent.roots[0].id
        and item.path == str(blocked)
        and item.detail == "permission_denied"
        for item in index.unreadable_roots
    )


def test_doctor_does_not_guess_permission_for_an_io_failure(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    base = home / ".pi" / "agent" / "skills"
    affected = base / "group"
    make_skill(affected / "hidden", "hidden", "Nested behind an I/O failure.")
    original_scandir = os.scandir

    def fail_group(path: str | os.PathLike[str]) -> os.ScandirIterator[str]:
        if Path(path) == affected:
            raise OSError(errno.EIO, "injected I/O failure", str(affected))
        return original_scandir(path)

    monkeypatch.setattr(os, "scandir", fail_group)
    report = build_doctor_report(home, home)
    finding = next(
        item
        for item in report.findings
        if item.code == "unreadable_root" and item.path == str(affected)
    )

    assert finding.detail == "io"
    assert "I/O error" in finding.message
    assert "permissions" not in finding.message


def test_doctor_does_not_claim_unverified_nested_roots_exist(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    parent = home / ".pi"
    parent.mkdir()
    expected_paths = {
        str(parent / "agent" / "skills"),
        str(parent / "skills"),
    }

    normal_report = build_doctor_report(home, home)
    normal_findings = [item for item in normal_report.findings if item.code == "unreadable_root"]
    assert not any(item.path in expected_paths for item in normal_findings)

    original_stat = os.stat

    def fail_nested_root_stat(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        try:
            candidate = os.fsdecode(os.fspath(path))
        except TypeError:
            return original_stat(path, *args, **kwargs)
        if candidate in expected_paths:
            raise PermissionError(errno.EACCES, "injected nested-root stat denial", candidate)
        return original_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", fail_nested_root_stat)
    report = build_doctor_report(home, home)

    findings = [item for item in report.findings if item.code == "unreadable_root"]
    assert {item.path for item in findings} == expected_paths
    assert all(item.detail == "permission_denied" for item in findings)
    assert all("exists but" not in item.message for item in findings)
    assert all("cannot be read (" in item.message for item in findings)
    assert all("-- skills there are invisible to Skill Lens." in item.message for item in findings)


@pytest.mark.parametrize("block_root", [False, True], ids=["parent", "root"])
@pytest.mark.skipif(running_as_root(), reason="root bypasses file permissions")
def test_current_incomplete_root_keeps_true_removals_and_marks_hidden_changes_unverified(
    mock_home: Path, block_root: bool
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    parent = home / ".claude"
    search_root = parent / "skills"
    hidden = search_root / "hidden"
    hidden_bad = search_root / "hidden-bad"
    parent.mkdir()
    make_skill(hidden, "hidden", "Previously visible.")
    hidden_bad.mkdir(parents=True)
    (hidden_bad / "SKILL.md").write_text(
        "---\nname: hidden-bad\n---\n# missing description\n", encoding="utf-8"
    )
    gone = home / ".codex" / "skills" / "gone"
    make_skill(gone, "gone", "A readable skill that will be removed.")
    saved = _save_report(home, project, "complete.json")
    shutil.rmtree(gone)

    blocked = search_root if block_root else parent
    deny_read(blocked)
    try:
        scan = runner.invoke(
            app,
            [
                "scan",
                "--sandbox",
                str(home),
                "--cwd",
                str(project),
                "--json",
                "--fail-on",
                "warning",
            ],
        )
        current = build_report(home, project)
        changes = run_changes(saved, cwd=project)
    finally:
        restore_read(blocked, 0o755)

    scan_payload: Any = json.loads(scan.stdout)
    assert scan.exit_code == 1
    assert any(
        item["agent"] == "claude"
        and item["path"] == str(search_root)
        and item["detail"] == "permission_denied"
        for item in scan_payload["unreadable"]
    )
    warning = next(
        item
        for item in current.doctor.findings
        if item.code == "unreadable_root" and item.path == str(search_root)
    )
    assert warning.severity.value == "warning"
    assert [item.name for item in changes.removed] == ["gone"]
    assert not any(item.name in {"hidden", "hidden-bad"} for item in changes.removed)
    assert not any(item.path and "hidden-bad" in item.path for item in changes.fixed)
    assert any(
        item.canonical_path == str(hidden) and "as removed" in item.reason
        for item in changes.unverified
    )


@pytest.mark.parametrize("block_root", [False, True], ids=["parent", "root"])
@pytest.mark.skipif(running_as_root(), reason="root bypasses file permissions")
def test_incomplete_saved_root_keeps_true_additions_and_marks_hidden_additions_unverified(
    mock_home: Path, block_root: bool
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    parent = home / ".claude"
    search_root = parent / "skills"
    hidden = search_root / "hidden"
    parent.mkdir()
    make_skill(hidden, "hidden", "Present while the saved side is incomplete.")

    blocked = search_root if block_root else parent
    deny_read(blocked)
    try:
        saved = _save_report(home, project, "incomplete.json")
    finally:
        restore_read(blocked, 0o755)

    make_skill(search_root / "new-hidden", "new-hidden", "New under the formerly hidden root.")
    make_skill(home / ".codex" / "skills" / "new-visible", "new-visible", "Readable addition.")
    changes = run_changes(saved, cwd=project)

    assert [item.name for item in changes.added] == ["new-visible"]
    assert not any(item.name in {"hidden", "new-hidden"} for item in changes.added)
    assert any(
        item.canonical_path == str(hidden) and "as added" in item.reason
        for item in changes.unverified
    )
    assert any(
        item.canonical_path == str(search_root / "new-hidden") and "as added" in item.reason
        for item in changes.unverified
    )


def test_incomplete_pi_subtree_keeps_sibling_and_saved_comparison_evidence(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    base = home / ".pi" / "agent" / "skills"
    blocked = base / "group"
    hidden = blocked / "hidden"
    make_skill(hidden, "hidden", "Hidden below the failed subtree.")
    make_skill(base / "healthy", "healthy", "Readable sibling.")
    gone = base / "gone"
    make_skill(gone, "gone", "Readable skill removed outside the failed subtree.")
    saved = _save_report(home, project, "pi-complete.json")
    shutil.rmtree(gone)
    original_scandir = os.scandir

    def fail_group(path: str | os.PathLike[str]) -> os.ScandirIterator[str]:
        if Path(path) == blocked:
            raise PermissionError(errno.EACCES, "injected access denial", str(blocked))
        return original_scandir(path)

    with monkeypatch.context() as patch:
        patch.setattr(os, "scandir", fail_group)
        scan = runner.invoke(
            app,
            [
                "scan",
                "--sandbox",
                str(home),
                "--cwd",
                str(project),
                "--json",
                "--fail-on",
                "warning",
            ],
        )
        current = build_report(home, project)
        changes = run_changes(saved, cwd=project)

    scan_payload: Any = json.loads(scan.stdout)
    assert scan.exit_code == 1
    assert any(
        item["agent"] == "pi"
        and item["path"] == str(blocked)
        and item["detail"] == "permission_denied"
        for item in scan_payload["unreadable"]
    )
    assert any(row["name"] == "healthy" for row in current.scan["skills"])
    assert not any(row["name"] == "hidden" for row in current.scan["skills"])
    assert any(
        item["agent"] == "pi"
        and item["path"] == str(blocked)
        and item["detail"] == "permission_denied"
        for item in current.scan["unreadable"]
    )
    assert any(
        finding.code == "unreadable_root" and finding.path == str(blocked)
        for finding in current.doctor.findings
    )
    assert [item.name for item in changes.removed] == ["gone"]
    assert any(
        item.canonical_path == str(hidden) and "as removed" in item.reason
        for item in changes.unverified
    )


@pytest.mark.parametrize("budgeted", [False, True])
def test_shared_direct_listing_failure_is_cached_and_replayed_per_root(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch, budgeted: bool
) -> None:
    home = mock_home.resolve()
    base = home / ".shared" / "skills"
    make_skill(base / "skill", "skill", "Shared root.")
    registry = {
        "a1": _agent("a1", "root-one", ".shared/skills"),
        "a2": _agent("a2", "root-two", ".shared/skills"),
    }
    original_iterdir = Path.iterdir
    calls: list[Path] = []

    def fail_shared_root(path: Path) -> Iterator[Path]:
        if path == base:
            calls.append(path)
            raise PermissionError(errno.EACCES, "injected listing failure", str(base))
        return original_iterdir(path)

    monkeypatch.setattr(Path, "iterdir", fail_shared_root)
    index = discover(home, home, registry, max_payload_bytes=1024 if budgeted else None)

    assert calls == ([base, base] if budgeted else [base])
    assert {
        (item.agent_id, item.root_id, item.path, item.detail) for item in index.unreadable_roots
    } == {
        ("a1", "root-one", str(base), "permission_denied"),
        ("a2", "root-two", str(base), "permission_denied"),
    }


def test_shared_recursive_walk_failure_replays_its_subtree_for_each_root(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    base = home / ".shared"
    blocked = base / "group"
    make_skill(blocked / "skills" / "hidden", "hidden", "Hidden below the failed subtree.")
    make_skill(base / "healthy" / "skills" / "healthy", "healthy", "Readable sibling.")
    registry = {
        "a1": _agent("a1", "root-one", ".shared", recursive=True),
        "a2": _agent("a2", "root-two", ".shared", recursive=True),
    }
    original_scandir = os.scandir
    calls: list[Path] = []

    def fail_group(path: str | os.PathLike[str]) -> os.ScandirIterator[str]:
        if Path(path) == blocked:
            calls.append(blocked)
            raise PermissionError(errno.EACCES, "injected access denial", str(blocked))
        return original_scandir(path)

    monkeypatch.setattr(os, "scandir", fail_group)
    index = discover(home, home, registry)

    assert calls == [blocked]
    assert any(entry.name == "healthy" for entry in index.entries)
    assert not any(entry.name == "hidden" for entry in index.entries)
    assert {
        (item.agent_id, item.root_id, item.path, item.detail) for item in index.unreadable_roots
    } == {
        ("a1", "root-one", str(blocked), "permission_denied"),
        ("a2", "root-two", str(blocked), "permission_denied"),
    }
