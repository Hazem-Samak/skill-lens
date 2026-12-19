"""Diff copy lookup by stored, declared and entrypoint names (#30)."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from skill_lens.cli import app
from skill_lens.core import paths
from skill_lens.core.diff import build_diff_report
from skill_lens.core.discovery import (
    DiscoveryIndex,
    canonical_key,
    discover,
    labels_for_entries,
)
from skill_lens.core.resolver import resolve_skill
from skill_lens.core.snapshot import capture_session, snapshot_diff
from skill_lens.registry.loader import load_registry
from tests.fixtures.builders import make_link, write_text


def _write_declared(path: Path, declared: str, body: str = "body\n") -> None:
    path.mkdir(parents=True, exist_ok=True)
    (path / "SKILL.md").write_text(
        f"---\nname: {declared}\ndescription: Same description.\n---\n{body}",
        encoding="utf-8",
    )


def test_diff_matches_declared_name_both_copies_cli_and_why_labels(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    paths.set_sandbox(home)
    _write_declared(home / ".codex" / "skills" / "first", "real-name", "first body\n")
    _write_declared(home / ".agents" / "skills" / "second", "real-name", "second body\n")
    registry = load_registry()
    index = discover(home, home, registry)
    report = build_diff_report("real-name", home, home, index=index, registry=registry)
    assert report.found is True
    assert len(report.copies) == 2
    labels = {copy.path: copy.variant_label for copy in report.copies}
    assert set(labels.values()) == {"A", "B"}
    assert sum(copy.is_baseline for copy in report.copies) == 1
    baseline = next(copy for copy in report.copies if copy.is_baseline)
    other = next(copy for copy in report.copies if not copy.is_baseline)
    assert baseline.variant_label == "A"
    changed = [line for f in other.files for h in f.hunks for line in h.lines]
    assert any("first body" in line for line in changed)
    assert any("second body" in line for line in changed)
    why = resolve_skill("real-name", "codex", cwd=home, home=home, index=index, registry=registry)
    why_labels = {
        candidate.installation.entrypoint_path: candidate.installation.variant_label
        for candidate in why.candidates
    }
    assert why_labels == labels
    runner = CliRunner()
    result = runner.invoke(app, ["diff", "real-name", "--sandbox", str(home), "--json"])
    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["found"] is True
    assert len(payload["copies"]) == 2
    assert {c["variant_label"] for c in payload["copies"]} == {"A", "B"}
    missing_case = build_diff_report("REAL-NAME", home, home, index=index, registry=registry)
    assert missing_case.found is False


def test_diff_lookup_overlapping_names_alias_and_single_entry(mock_home: Path) -> None:
    home = mock_home.resolve()
    paths.set_sandbox(home)
    root = home / ".codex" / "skills"
    _write_declared(root / "first", "real-name", "first\n")
    _write_declared(root / "real-name", "extra", "second\n")
    _write_declared(root / "third", "extra", "third\n")
    registry = load_registry()
    index = discover(home, home, registry)
    by_declared = build_diff_report("real-name", home, home, index=index, registry=registry)
    assert by_declared.found is True
    assert {Path(copy.path).name for copy in by_declared.copies} == {"first", "real-name"}
    by_extra = build_diff_report("extra", home, home, index=index, registry=registry)
    assert by_extra.found is True
    assert {Path(copy.path).name for copy in by_extra.copies} == {"real-name", "third"}
    # Multiple matching fields on one entry still yield one copy with one label.
    single = build_diff_report("first", home, home, index=index, registry=registry)
    assert single.found is True
    assert len(single.copies) == 1
    assert single.copies[0].variant_label == "A"
    # Stored-name inventory labels remain grouped by stored name.
    inventory_labels = labels_for_entries(index.entries)
    assert all(label in {"A", "B", "C", "D", "E", "F"} for label in inventory_labels.values())

    # Non-first link alias matches through the hit alias, not the canonical target.
    real = home / ".agents" / "skills" / "base"
    _write_declared(real, "declared-only", "real body\n")
    alias = home / ".codex" / "skills" / "alias-link"
    make_link(real, alias)
    index2 = discover(home, home, registry)
    for query in ("alias-link", "base"):
        alias_report = build_diff_report(query, home, home, index=index2, registry=registry)
        assert alias_report.found is True, query
        assert len(alias_report.copies) == 1
        assert alias_report.copies[0].path == str(real.resolve())
        assert alias_report.copies[0].variant_label == "A"

    # Stored-name lookup is a distinct match source from declared and alias names.
    stored_entry = next(
        entry for entry in index.entries if entry.entrypoint_path == str(root / "first")
    )
    renamed = replace(
        stored_entry,
        name="stored-only",
        parse=replace(stored_entry.parse, frontmatter_name="declared-other"),
        hits=(),
        entrypoint_paths=(),
    )
    manual_index = DiscoveryIndex(
        home=str(home), cwd=str(home), entries=[renamed], unreadable_roots=[]
    )
    stored_report = build_diff_report(
        "stored-only", home, home, index=manual_index, registry=registry
    )
    assert stored_report.found is True
    assert len(stored_report.copies) == 1


def test_diff_lookup_standalone_stem_md_directory_and_invalid(mock_home: Path) -> None:
    home = mock_home.resolve()
    paths.set_sandbox(home)
    standalone = home / ".agents" / "skills" / "solo.md"
    write_text(
        standalone,
        "---\nname: solo_declared\ndescription: Standalone.\n---\nbody\n",
    )
    md_dir = home / ".codex" / "skills" / "folder.md"
    _write_declared(md_dir, "inside", "dir body\n")
    registry = load_registry()
    index = discover(home, home, registry)
    for query in ("solo", "solo_declared", "folder.md", "inside"):
        report = build_diff_report(query, home, home, index=index, registry=registry)
        assert report.found is True, query
    assert build_diff_report("solo.md", home, home, index=index, registry=registry).found is False
    assert build_diff_report("folder", home, home, index=index, registry=registry).found is False

    bad = home / ".codex" / "skills" / "mixed-invalid"
    bad.mkdir(parents=True)
    (bad / "SKILL.md").write_text(
        "---\nname: mixed-invalid\ndescription: [bad\n---\n", encoding="utf-8"
    )
    valid = home / ".agents" / "skills" / "good"
    _write_declared(valid, "mixed-invalid", "valid body\n")
    index2 = discover(home, home, registry)
    report = build_diff_report("mixed-invalid", home, home, index=index2, registry=registry)
    assert report.found is True
    assert len(report.copies) == 2
    labels = {copy.path: copy.variant_label for copy in report.copies}
    assert labels[str(valid.resolve())] == "A"
    assert labels[str(bad.resolve())] is None
    assert report.baseline_path == str(valid.resolve())


def test_diff_scope_order_identical_bodies_and_frozen_offline(mock_home: Path) -> None:
    home = mock_home.resolve()
    paths.set_sandbox(home)
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    user_copy = home / ".claude" / "skills" / "user-copy"
    project_copy = project / ".claude" / "skills" / "project-copy"
    _write_declared(user_copy, "shared-scope", "user scope body\n")
    _write_declared(project_copy, "shared-scope", "project scope body\n")
    same_user = home / ".claude" / "skills" / "same-user"
    same_project = project / ".claude" / "skills" / "same-project"
    _write_declared(same_user, "identical-scope", "scope body\n")
    _write_declared(same_project, "identical-scope", "scope body\n")
    registry = load_registry()
    index = discover(home, project, registry)
    report = build_diff_report("shared-scope", project, home, index=index, registry=registry)
    assert report.found is True
    assert len(report.copies) == 2
    assert report.copies[0].scope.value == "project"
    assert report.copies[0].is_baseline is True
    assert report.copies[0].variant_label == "A"
    assert report.copies[0].path == str(project_copy.resolve())
    assert report.copies[1].scope.value == "user"
    assert report.copies[1].variant_label == "B"
    same_report = build_diff_report(
        "identical-scope", project, home, index=index, registry=registry
    )
    assert same_report.found is True
    assert len(same_report.copies) == 2
    assert {copy.variant_label for copy in same_report.copies} == {"A"}
    assert same_report.has_differences is False

    # Frozen snapshot uses captured bytes only and rejects missing selected keys.
    snapshot = capture_session(generation=1, home=home, cwd=project, registry=registry)
    first_key = canonical_key(
        next(e for e in snapshot.index.entries if e.canonical_path == str(project_copy.resolve()))
    )
    second_key = canonical_key(
        next(e for e in snapshot.index.entries if e.canonical_path == str(user_copy.resolve()))
    )
    expected = build_diff_report(
        "shared-scope",
        snapshot.cwd,
        snapshot.home,
        index=snapshot.index,
        registry=dict(snapshot.registry_by_id),
        captured_files=snapshot.files,
    )
    project_copy.joinpath("SKILL.md").write_text("changed after capture\n", encoding="utf-8")
    user_copy.joinpath("SKILL.md").unlink()
    forbidden = AssertionError("frozen diff must not read disk")

    def guarded_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        raise forbidden

    def guarded_read(self: Path) -> bytes:
        raise forbidden

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(Path, "open", guarded_open)
        mp.setattr(Path, "read_bytes", guarded_read)
        frozen = build_diff_report(
            "shared-scope",
            snapshot.cwd,
            snapshot.home,
            index=snapshot.index,
            registry=dict(snapshot.registry_by_id),
            captured_files=snapshot.files,
        )
    assert frozen.to_dict() == expected.to_dict()
    assert frozen.found is True
    with pytest.raises(ValueError, match="missing captured files"):
        partial = {k: v for k, v in snapshot.files.items() if k != first_key}
        build_diff_report(
            "shared-scope",
            snapshot.cwd,
            snapshot.home,
            index=snapshot.index,
            registry=dict(snapshot.registry_by_id),
            captured_files=partial,
        )
    with pytest.raises(ValueError, match="missing captured files"):
        partial = {k: v for k, v in snapshot.files.items() if k != second_key}
        build_diff_report(
            "shared-scope",
            snapshot.cwd,
            snapshot.home,
            index=snapshot.index,
            registry=dict(snapshot.registry_by_id),
            captured_files=partial,
        )
    # Even byte-identical copies must all be present in captured_files.
    identical_key = canonical_key(
        next(
            entry
            for entry in snapshot.index.entries
            if entry.canonical_path == str(same_project.resolve())
        )
    )
    missing_identical = {k: v for k, v in snapshot.files.items() if k != identical_key}
    with pytest.raises(ValueError, match="missing captured files"):
        build_diff_report(
            "identical-scope",
            snapshot.cwd,
            snapshot.home,
            index=snapshot.index,
            registry=dict(snapshot.registry_by_id),
            captured_files=missing_identical,
        )
    # snapshot_diff keeps the entry's stored query name.
    stored = snapshot_diff(snapshot, first_key)
    assert stored.found is True
