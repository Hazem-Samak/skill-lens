"""Nested Pi directory-link discovery regressions (#35)."""

from __future__ import annotations

from pathlib import Path

import pytest

import skill_lens.core.discovery as discovery_module
from skill_lens.core import paths
from skill_lens.core.cancellation import CaptureCancelled
from skill_lens.core.discovery import canonical_key, discover
from skill_lens.core.resolver import resolve_skill
from skill_lens.core.snapshot import capture_session
from skill_lens.models.enums import HeadlineState
from skill_lens.models.parsing import CanonicalStatus
from skill_lens.registry.loader import load_registry
from tests.fixtures.builders import make_skill, symlink, write_text
from tests.fixtures.oshelpers import deny_read, make_link, restore_read


def test_pi_nested_links_aliases_capture_and_project_root(mock_home: Path) -> None:
    home = mock_home.resolve()
    paths.set_sandbox(home)
    real = home / "outside" / "real"
    make_skill(real, "real_skill", "Real skill.")
    only = home / "outside" / "only"
    make_skill(only, "only_skill", "Nested only.")
    pi_root = home / ".pi" / "agent" / "skills"
    direct = pi_root / "direct"
    nested = pi_root / "group" / "sub" / "alias"
    only_link = pi_root / "group" / "nested-only"
    symlink(real, direct)
    symlink(real, nested)
    symlink(only, only_link)
    registry = load_registry()
    index = discover(home=home, cwd=home, registry=registry)
    real_entry = next(e for e in index.entries if e.canonical_path == str(real.resolve()))
    assert real_entry.canonical.status is CanonicalStatus.OK
    assert str(direct) in real_entry.entrypoint_paths
    assert str(nested) in real_entry.entrypoint_paths
    assert real_entry.entrypoint_path in (str(direct), str(nested))
    pi_hits = [hit for hit in real_entry.hits if hit.agent_id == "pi"]
    assert {hit.entrypoint_path for hit in pi_hits} >= {str(direct), str(nested)}
    only_entry = next(e for e in index.entries if e.canonical_path == str(only.resolve()))
    assert str(only_link) in only_entry.entrypoint_paths
    real_resolution = resolve_skill(
        "real_skill", "pi", cwd=home, home=home, index=index, registry=registry
    )
    assert real_resolution.found is True
    assert {candidate.installation.entrypoint_path for candidate in real_resolution.candidates} == {
        str(direct),
        str(nested),
    }
    only_resolution = resolve_skill(
        "only_skill", "pi", cwd=home, home=home, index=index, registry=registry
    )
    assert only_resolution.found is True
    assert only_resolution.headline is HeadlineState.ACTIVE
    assert only_resolution.candidates[0].installation.entrypoint_path == str(only_link)

    expected_total = (real / "SKILL.md").stat().st_size + (only / "SKILL.md").stat().st_size
    snapshot = capture_session(generation=1, home=home, cwd=home, registry=registry)
    captured_total = sum(len(cf.data) for cfs in snapshot.files.values() for cf in cfs)
    assert captured_total == expected_total
    key = canonical_key(real_entry)
    assert len(snapshot.files[key]) == 1

    # Project Pi root via a separate nested link into the project root.
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    project_skill = project / "outside"
    make_skill(project_skill, "project_skill", "Project skill.")
    project_link = project / ".pi" / "skills" / "deep" / "alias"
    symlink(project_skill, project_link)
    project_index = discover(home=home, cwd=project, registry=registry)
    project_entry = next(
        e for e in project_index.entries if e.canonical_path == str(project_skill.resolve())
    )
    assert str(project_link) in project_entry.entrypoint_paths
    assert any(
        hit.agent_id == "pi" and hit.entrypoint_path == str(project_link)
        for hit in project_entry.hits
    )


def test_pi_nested_links_diagnostics_ignored_and_stop_at_skill(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    home = mock_home.resolve()
    paths.set_sandbox(home)
    pi_root = home / ".pi" / "agent" / "skills"
    group = pi_root / "group"
    group.mkdir(parents=True)
    valid = pi_root / "valid"
    make_skill(valid, "valid_sibling", "Still visible.")
    real = home / "outside" / "real"
    make_skill(real, "real_target", "Target.")
    symlink(valid, group / "good")
    make_link(home / "missing-target", group / "dangling")
    make_link("self", group / "self")
    make_link("mutual-b", group / "mutual-a")
    make_link("mutual-a", group / "mutual-b")
    make_link(group, group / "ancestor")
    write_text(home / "loose.md", "---\nname: loose\ndescription: Loose.\n---\nbody\n")
    make_link(home / "loose.md", group / "loose-link.md", directory=False)
    write_text(group / "plain.md", "---\nname: nested_loose\ndescription: Nested.\n---\nbody\n")
    hidden_target = home / "outside" / "hidden"
    make_skill(hidden_target, "hidden_target", "Hidden.")
    make_link(hidden_target, group / ".hidden-link")
    node_target = home / "outside" / "node"
    make_skill(node_target, "node_target", "Node.")
    (group / "node_modules").mkdir()
    make_link(node_target, group / "node_modules" / "nested")
    hidden_dir = group / ".hidden-dir"
    hidden_dir.mkdir()
    make_link(node_target, hidden_dir / "inside")
    skill_parent = group / "top"
    make_skill(skill_parent, "top_skill", "Top.")
    below = skill_parent / "below"
    make_link(real, below)
    below_broken = skill_parent / "below-broken"
    make_link(skill_parent / "missing-below-target", below_broken)
    wrong = home / "outside" / "wrongcase"
    wrong.mkdir(parents=True)
    (wrong / "skill.md").write_text(
        "---\nname: wrong\ndescription: Wrong case.\n---\n", encoding="utf-8"
    )
    make_link(wrong, group / "wrong-case")
    denied = home / "outside" / "denied"
    denied.mkdir(parents=True)
    make_link(denied, group / "denied-link")
    deny_read(denied)
    registry = load_registry()
    try:
        index = discover(home=home, cwd=home, registry=registry)
    finally:
        restore_read(denied, 0o755)
    entrypoint_paths = {path for entry in index.entries for path in entry.entrypoint_paths}
    assert str(valid) in entrypoint_paths
    assert str(group / "good") in entrypoint_paths
    assert any(entry.canonical_path == str(valid.resolve()) for entry in index.entries)
    for forbidden in (
        group / "plain.md",
        group / "loose-link.md",
        group / ".hidden-link",
        group / "node_modules" / "nested",
        hidden_dir / "inside",
        below,
        below_broken,
        group / "wrong-case",
        group / "ancestor",
    ):
        assert str(forbidden) not in entrypoint_paths
    assert str(group / "top") in entrypoint_paths
    diagnostics = {
        e.entrypoint_path: e for e in index.entries if e.canonical.status is not CanonicalStatus.OK
    }
    for broken in (group / "dangling", group / "self", group / "mutual-a", group / "mutual-b"):
        assert str(broken) in diagnostics
    denied_entry = next(
        (e for e in index.entries if str(group / "denied-link") in e.entrypoint_paths),
        None,
    )
    assert denied_entry is not None


def test_pi_nested_link_depth_limits_cancellation_and_junction_skip(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    paths.set_sandbox(home)
    base = home / ".pi" / "agent" / "skills"
    target15 = home / "outside" / "target15"
    target16 = home / "outside" / "target16"
    target17 = home / "outside" / "target17"
    make_skill(target15, "cap_target15", "Cap target 15.")
    make_skill(target16, "cap_target16", "Cap target 16.")
    make_skill(target17, "cap_target17", "Cap target 17.")
    parent = base
    for depth_index in range(14):
        parent = parent / f"d{depth_index}"
    parent.mkdir(parents=True)
    link15 = parent / "link15"
    symlink(target15, link15)
    parent16 = parent / "n16"
    parent16.mkdir()
    link16 = parent16 / "link16"
    symlink(target16, link16)
    parent17 = parent16 / "n17"
    parent17.mkdir()
    link17 = parent17 / "link17"
    symlink(target17, link17)
    registry = load_registry()
    index = discover(home=home, cwd=home, registry=registry)
    paths_found = {e.entrypoint_path for e in index.entries}
    assert str(link15) in paths_found
    assert str(link16) in paths_found
    assert str(link17) not in paths_found
    assert any(root.detail == "depth_limit_truncated" for root in index.unreadable_roots)

    # Cancellation during nested link candidate iteration aborts promptly.
    calls = 0
    original_is_link = discovery_module.is_link

    def tracking_is_link(path: Path) -> bool:
        nonlocal calls
        calls += 1
        return original_is_link(path)

    monkeypatch.setattr(discovery_module, "is_link", tracking_is_link)
    with pytest.raises(CaptureCancelled):
        discover(
            home=home,
            cwd=home,
            registry=registry,
            cancelled=lambda: calls >= 4,
        )


def test_pi_root_file_symlink_discovery_capture_and_incidental_rejection(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    paths.set_sandbox(home)
    source = home / "source.md"
    source.write_text(
        "---\nname: linked_skill\ndescription: Linked standalone.\n---\nbody\n",
        encoding="utf-8",
    )
    pi_root = home / ".pi" / "agent" / "skills"
    pi_root.mkdir(parents=True)
    link = pi_root / "linked.md"
    make_link(source, link, directory=False)
    incidental_target = home / "notes.txt"
    incidental_target.write_text("Just notes, no frontmatter.\n", encoding="utf-8")
    incidental_link = pi_root / "notes.md"
    make_link(incidental_target, incidental_link, directory=False)
    registry = load_registry()
    index = discover(home=home, cwd=home, registry=registry)
    entries = [
        entry
        for entry in index.entries
        if str(link) in entry.entrypoint_paths or entry.entrypoint_path == str(link)
    ]
    assert len(entries) == 1
    entry = entries[0]
    assert entry.is_file is True
    assert entry.canonical_path == str(source.resolve())
    resolution = resolve_skill(
        "linked_skill", "pi", cwd=home, home=home, index=index, registry=registry
    )
    assert resolution.found is True
    assert resolution.headline is HeadlineState.ACTIVE
    assert resolution.candidates[0].installation.entrypoint_path == str(link)
    assert not any(
        str(incidental_link) in candidate.entrypoint_paths
        or candidate.entrypoint_path == str(incidental_link)
        for candidate in index.entries
    )
    payload = source.stat().st_size
    snapshot = capture_session(
        generation=1,
        home=home,
        cwd=home,
        registry=registry,
        max_snapshot_bytes=payload,
    )
    captured_entry = next(
        candidate for candidate in snapshot.index.entries if str(link) in candidate.entrypoint_paths
    )
    assert captured_entry.is_file is True
    files = snapshot.files[canonical_key(captured_entry)]
    assert len(files) == 1
    assert files[0].data == source.read_bytes()
    assert sum(len(item.data) for values in snapshot.files.values() for item in values) == payload


def test_pi_depth_limit_only_reports_pruned_directory_candidates(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    paths.set_sandbox(home)
    base = home / ".pi" / "agent" / "skills"
    deep = base
    for depth_index in range(16):
        deep = deep / f"d{depth_index}"
    deep.mkdir(parents=True)
    (deep / "README.txt").write_text("ordinary file, not a directory\n", encoding="utf-8")
    registry = load_registry()
    clean = discover(home=home, cwd=home, registry=registry)
    assert not any(
        root.detail == "depth_limit_truncated" and root.path == str(base)
        for root in clean.unreadable_roots
    )
    target = home / "outside" / "depth17"
    make_skill(target, "depth17", "Too deep.")
    link17 = deep / "link17"
    symlink(target, link17)
    truncated = discover(home=home, cwd=home, registry=registry)
    assert any(
        root.detail == "depth_limit_truncated" and root.path == str(base)
        for root in truncated.unreadable_roots
    )
    assert not any(entry.canonical_path == str(target.resolve()) for entry in truncated.entries)
