"""Regression tests for issue #30: diff lookup by every identity of a copy.

``diff`` used to select copies solely by the first stored folder name, so two
differently named folders declaring the same frontmatter name were invisible to
``diff <frontmatter-name>`` and, when they were selected, were labelled in
separate groups. These tests pin the identity matching, grouping and frozen
behaviour of the fix using synthetic homes only.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import skill_lens.core.diff as diff_module
from skill_lens.cli import app
from skill_lens.core.diff import build_diff_report
from skill_lens.core.discovery import (
    DiscoveredEntry,
    DiscoveryIndex,
    RootHit,
    canonical_key,
    discover,
)
from skill_lens.core.resolver import resolve_skill
from skill_lens.core.scanner import build_scan_report
from skill_lens.core.snapshot import capture_session, snapshot_diff
from skill_lens.models.enums import HeadlineState, ParseStatus, Scope
from skill_lens.models.parsing import (
    ERR_DANGLING_SYMLINK,
    CanonicalResult,
    CanonicalStatus,
    ParseResult,
)
from skill_lens.registry.loader import load_registry
from tests.fixtures.builders import make_skill, skill_markdown, symlink, write_skill
from tests.fixtures.oshelpers import make_link
from tests.fixtures.plain_runner import PlainRunner

runner = PlainRunner()


def _changed_lines(copy: dict[str, Any]) -> list[str]:
    return [
        line
        for file in copy["files"]
        for hunk in file["hunks"]
        for line in hunk["lines"]
        if line[:1] in ("-", "+")
    ]


def _relative(path: str, home: Path) -> str:
    return Path(path).relative_to(home).as_posix()


# --- CLI, aliases and why agreement ----------------------------------------


def test_alias_query_finds_differently_named_folders_and_aligns_with_why(
    mock_home: Path,
) -> None:
    """A query by frontmatter name diffs both differently named folders.

    The real CLI is driven in JSON and text mode: changed lines, baseline-first
    order, stored paths and labels must agree with ``why`` for the same query.
    """
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    project_copy = project / ".claude" / "skills" / "folder-project"
    user_copy = home / ".claude" / "skills" / "folder-user"
    make_skill(
        project_copy,
        "real-name",
        "Shared description.",
        body="# Instructions\n\nproject line\n",
    )
    make_skill(
        user_copy,
        "real-name",
        "Shared description.",
        body="# Instructions\n\nuser line\n",
    )

    diff_result = runner.invoke(
        app,
        [
            "diff",
            "real-name",
            "--sandbox",
            str(home),
            "--cwd",
            str(project),
            "--json",
        ],
    )
    assert diff_result.exit_code == 0, diff_result.output
    payload = json.loads(diff_result.stdout)
    assert payload["found"] is True
    assert payload["skill_name"] == "real-name"
    assert payload["baseline_path"] == str(project_copy.resolve())
    assert [copy["path"] for copy in payload["copies"]] == [
        str(project_copy.resolve()),
        str(user_copy.resolve()),
    ]
    assert [copy["is_baseline"] for copy in payload["copies"]] == [True, False]
    assert [copy["scope"] for copy in payload["copies"]] == ["project", "user"]
    assert [copy["variant_label"] for copy in payload["copies"]] == ["A", "B"]
    assert payload["copies"][0]["files"] == []
    assert payload["copies"][1]["files"][0]["path"] == "SKILL.md"
    assert _changed_lines(payload["copies"][1]) == ["-project line", "+user line"]
    assert payload["copies"][1]["truncated"] is False

    why_result = runner.invoke(
        app,
        [
            "why",
            "real-name",
            "--agent",
            "claude",
            "--sandbox",
            str(home),
            "--cwd",
            str(project),
            "--json",
        ],
    )
    assert why_result.exit_code == 0, why_result.output
    why_payload = json.loads(why_result.stdout)
    why_labels = {
        candidate["installation"]["canonical_path"]: candidate["installation"]["variant_label"]
        for candidate in why_payload["candidates"]
    }
    assert why_labels == {
        str(project_copy.resolve()): "A",
        str(user_copy.resolve()): "B",
    }
    why_states = {
        candidate["installation"]["canonical_path"]: candidate["state"]
        for candidate in why_payload["candidates"]
    }
    assert why_states == {
        str(project_copy.resolve()): "SHADOWED",
        str(user_copy.resolve()): "ACTIVE",
    }

    text_result = runner.invoke(
        app,
        ["diff", "real-name", "--sandbox", str(home), "--cwd", str(project)],
    )
    assert text_result.exit_code == 0, text_result.output
    assert "folder-project" in text_result.stdout
    assert "folder-user" in text_result.stdout
    assert "-project line" in text_result.stdout
    assert "+user line" in text_result.stdout


def test_merged_copy_matches_every_alias_once_and_keeps_its_stored_path(
    mock_home: Path,
) -> None:
    """Several matching paths/fields of one merged copy still yield one row."""
    home = mock_home.resolve()
    library = home / "library" / "target-name"
    make_skill(library, "real-name", "Shared description.", body="# Instructions\n\nshared\n")
    symlink(library, home / ".claude" / "skills" / "real-name")
    symlink(library, home / ".agents" / "skills" / "real-name")
    symlink(library, home / ".agents" / "skills" / "second-alias")

    for query in ("real-name", "second-alias"):
        report = build_diff_report(query, home, home)
        assert report.found is True
        assert len(report.copies) == 1
        copy = report.copies[0]
        assert copy.path == str(library.resolve())
        assert copy.is_baseline is True
        assert copy.variant_label == "A"
        assert copy.files == ()
        assert report.baseline_path == str(library.resolve())

    # The resolved target folder name is not an entrypoint alias.
    assert build_diff_report("target-name", home, home).found is False


def test_overlapping_names_are_not_followed_transitively(mock_home: Path) -> None:
    """Querying a name includes every copy that owns it, and only those copies."""
    home = mock_home.resolve()
    alpha = home / ".claude" / "skills" / "alpha"
    beta = home / ".claude" / "skills" / "beta"
    gamma = home / ".claude" / "skills" / "gamma"
    make_skill(alpha, "beta", "Alpha.", body="# Body\n\nalpha\n")
    make_skill(beta, "gamma", "Beta.", body="# Body\n\nbeta\n")
    make_skill(gamma, "gamma", "Gamma.", body="# Body\n\ngamma\n")

    beta_report = build_diff_report("beta", home, home)
    assert [copy.path for copy in beta_report.copies] == [
        str(alpha.resolve()),
        str(beta.resolve()),
    ]
    assert [copy.variant_label for copy in beta_report.copies] == ["A", "B"]

    gamma_report = build_diff_report("gamma", home, home)
    assert [copy.path for copy in gamma_report.copies] == [
        str(beta.resolve()),
        str(gamma.resolve()),
    ]
    assert [copy.variant_label for copy in gamma_report.copies] == ["A", "B"]

    alpha_report = build_diff_report("alpha", home, home)
    assert [copy.path for copy in alpha_report.copies] == [str(alpha.resolve())]


# --- Exact matching and file/directory aliases -----------------------------


def test_lookup_is_exact_case_sensitive_and_not_substring(mock_home: Path) -> None:
    home = mock_home.resolve()
    copy = home / ".claude" / "skills" / "case-name"
    make_skill(copy, "case-name", "Exact match.")

    assert build_diff_report("case-name", home, home).found is True
    for negative in ("Case-Name", "case", "name", "case-name-extra"):
        report = build_diff_report(negative, home, home)
        assert report.found is False
        assert report.copies == ()
        assert report.notes


def test_synthetic_hits_use_own_is_file_and_fallback_paths_use_entry_metadata(
    tmp_path: Path,
) -> None:
    """Each hit supplies its own file/directory flag; hitless paths use entry metadata."""
    hit_dir = RootHit(
        agent_id="test",
        root_id="root",
        rank=1,
        rule_id="rule",
        evidence="documented",
        scope=Scope.USER,
        entrypoint_path="/roots/dir.md",
        is_file=False,
    )
    hit_file = RootHit(
        agent_id="test",
        root_id="root",
        rank=1,
        rule_id="rule",
        evidence="documented",
        scope=Scope.USER,
        entrypoint_path="/roots/alias.md",
        is_file=True,
    )
    entry = DiscoveredEntry(
        entrypoint_path="/roots/dir.md",
        name="stored",
        is_file=True,
        is_symlink=False,
        canonical=CanonicalResult(
            status=CanonicalStatus.OK,
            entrypoint_path="/roots/dir.md",
            resolved_path="/target",
            is_symlink=False,
        ),
        parse=ParseResult(
            status=ParseStatus.MISSING_DESCRIPTION,
            directory_name="stored",
            body="",
            frontmatter_name="",
        ),
        content_hash=None,
        hits=(hit_dir, hit_file),
        entrypoint_paths=("/roots/dir.md", "/roots/alias.md", "/legacy/no-hit.md"),
    )
    index = DiscoveryIndex(home=str(tmp_path), cwd=str(tmp_path), entries=[entry])

    def found(query: str) -> bool:
        return build_diff_report(query, tmp_path, tmp_path, index=index, registry={}).found

    assert found("stored")
    assert found("dir.md")
    assert not found("dir")
    assert found("alias")
    assert not found("alias.md")
    assert found("no-hit")
    assert not found("no-hit.md")
    assert not found("")


def test_standalone_file_uses_stem_and_md_directory_keeps_suffix(mock_home: Path) -> None:
    """A standalone file answers to its stem; a directory ending in .md does not."""
    home = mock_home.resolve()
    standalone = home / ".gemini" / "config" / "skills" / "standalone.md"
    write_skill(
        standalone.parent,
        "---\nname: declared-name\ndescription: Standalone.\n---\n# Body\n",
        filename=standalone.name,
    )
    md_dir = home / ".pi" / "agent" / "skills" / "shortcut.md"
    make_skill(md_dir, "shortcut.md", "Directory skill.", body="# Body\n")
    target = home / "outside" / "linked-target"
    make_skill(target, "linked-target.md", "Linked directory skill.", body="# Body\n")
    linked_md_dir = home / ".pi" / "agent" / "skills" / "linked.md"
    symlink(target, linked_md_dir)

    standalone_report = build_diff_report("standalone", home, home)
    assert standalone_report.found is True
    assert [copy.path for copy in standalone_report.copies] == [str(standalone.resolve())]
    assert build_diff_report("declared-name", home, home).found is True
    assert build_diff_report("standalone.md", home, home).found is False

    for full_name, path in (
        ("shortcut.md", md_dir),
        ("linked.md", linked_md_dir),
    ):
        report = build_diff_report(full_name, home, home)
        assert report.found is True
        assert [copy.path for copy in report.copies] == [str(path.resolve())]
        assert build_diff_report(full_name.removesuffix(".md"), home, home).found is False


# --- Participants, hashes and grouping -------------------------------------


def test_equal_hash_matched_copies_share_one_label_and_show_no_diff(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    document = skill_markdown(
        "shared-hash",
        "Same description.",
        body="# Instructions\n\nSame body.\n",
    )
    first = home / ".claude" / "skills" / "folder-one"
    second = home / ".agents" / "skills" / "folder-two"
    write_skill(first, document)
    write_skill(second, document)

    report = build_diff_report("shared-hash", home, home)
    assert report.found is True
    assert [copy.path for copy in report.copies] == [str(first.resolve()), str(second.resolve())]
    assert [copy.variant_label for copy in report.copies] == ["A", "A"]
    assert len({copy.content_hash for copy in report.copies}) == 1
    assert report.has_differences is False


def test_invalid_and_unhashed_matches_participate_without_labels(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    invalid_project = project / ".claude" / "skills" / "invalid-dir"
    write_skill(
        invalid_project,
        "---\nname: broken-alias\n---\n# No description.\n",
    )
    valid_user = home / ".claude" / "skills" / "valid-dir"
    make_skill(
        valid_user,
        "broken-alias",
        "Valid description.",
        body="# Instructions\n\nvalid body\n",
    )
    dangling = home / ".agents" / "skills" / "broken-alias"
    dangling.parent.mkdir(parents=True)
    make_link(home / "missing-target", dangling, directory=True)

    report = build_diff_report("broken-alias", project, home)
    assert report.found is True
    assert report.baseline_path == str(valid_user.resolve())
    assert report.copies[0].path == str(valid_user.resolve())
    assert report.copies[0].is_baseline is True
    assert report.copies[0].variant_label == "A"

    by_path = {copy.path: copy for copy in report.copies}
    invalid = by_path[str(invalid_project.resolve())]
    assert invalid.is_baseline is False
    assert invalid.is_valid is False
    assert invalid.is_readable is True
    assert invalid.variant_label is None
    assert invalid.files, "the readable invalid copy must be diffed"

    unhashed = by_path[str(dangling)]
    assert unhashed.is_baseline is False
    assert unhashed.is_valid is False
    assert unhashed.is_readable is False
    assert unhashed.variant_label is None
    assert unhashed.content_hash is None
    assert unhashed.error == ERR_DANGLING_SYMLINK
    assert unhashed.files == ()

    # Frozen calls validate every matched key, including the unhashed copy.
    registry = load_registry()
    snapshot = capture_session(generation=1, home=home, cwd=project, registry=registry)
    dangling_key = canonical_key(
        next(entry for entry in snapshot.index.entries if entry.name == "broken-alias")
    )
    partial = {key: files for key, files in snapshot.files.items() if key != dangling_key}
    with pytest.raises(ValueError, match="missing captured files"):
        build_diff_report(
            "broken-alias",
            project,
            home,
            index=snapshot.index,
            registry=registry,
            captured_files=partial,
        )


def test_query_grouping_leaves_scan_and_unrelated_rows_unchanged(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    alpha = home / ".claude" / "skills" / "alpha"
    beta = home / ".claude" / "skills" / "beta"
    other_claude = home / ".claude" / "skills" / "other"
    other_agents = home / ".agents" / "skills" / "other"
    make_skill(alpha, "shared", "Alpha.", body="# Body\n\nalpha\n")
    make_skill(beta, "shared", "Beta.", body="# Body\n\nbeta\n")
    make_skill(other_claude, "other", "Other A.", body="# Body\n\nother a\n")
    make_skill(other_agents, "other", "Other B.", body="# Body\n\nother b\n")

    scanned = {
        _relative(skill.canonical_path, home): skill.variant_label
        for skill in build_scan_report(home, home).skills
    }
    assert scanned[".claude/skills/alpha"] == "A"
    assert scanned[".claude/skills/beta"] == "A"
    assert scanned[".claude/skills/other"] == "A"
    assert scanned[".agents/skills/other"] == "B"

    shared_report = build_diff_report("shared", home, home)
    shared_labels = {
        _relative(copy.path, home): copy.variant_label for copy in shared_report.copies
    }
    assert shared_labels == {
        ".claude/skills/alpha": "A",
        ".claude/skills/beta": "B",
    }

    other_report = build_diff_report("other", home, home)
    other_labels = {_relative(copy.path, home): copy.variant_label for copy in other_report.copies}
    assert other_labels == {
        ".claude/skills/other": "A",
        ".agents/skills/other": "B",
    }


def test_query_group_respects_the_a_to_f_label_limit(mock_home: Path) -> None:
    home = mock_home.resolve()
    folders = []
    for index in range(7):
        folder = home / ".claude" / "skills" / f"folder-{index}"
        folders.append(folder)
        make_skill(
            folder,
            "many-alias",
            "Many.",
            body=f"# Body\n\nvariant {index}\n",
        )

    report = build_diff_report("many-alias", home, home)
    assert [copy.path for copy in report.copies] == [str(path.resolve()) for path in folders]
    assert [copy.variant_label for copy in report.copies] == [
        "A",
        "B",
        "C",
        "D",
        "E",
        "F",
        None,
    ]
    assert report.baseline_path == str(folders[0].resolve())


def test_why_uses_query_group_and_keeps_agent_policy_candidate_set(
    mock_home: Path,
) -> None:
    """A narrower ``why`` group may letter a copy differently from ``diff``.

    The project copy answers to ``shared`` only by folder alias, which Codex's
    frontmatter-only identity policy ignores. ``why`` therefore has one
    candidate and labels it A; ``diff`` has both copies and labels that same
    user copy B. Resolution states are unchanged.
    """
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    project_copy = project / ".agents" / "skills" / "shared"
    user_copy = home / ".agents" / "skills" / "folder-u"
    make_skill(project_copy, "other", "Project.", body="# Body\n\nproject\n")
    make_skill(user_copy, "shared", "User.", body="# Body\n\nuser\n")

    diff_report = build_diff_report("shared", project, home)
    assert diff_report.found is True
    assert [copy.path for copy in diff_report.copies] == [
        str(project_copy.resolve()),
        str(user_copy.resolve()),
    ]
    assert [copy.variant_label for copy in diff_report.copies] == ["A", "B"]

    why_report = resolve_skill("shared", "codex", project, home)
    assert why_report.found is True
    assert len(why_report.candidates) == 1
    candidate = why_report.candidates[0]
    assert candidate.installation.canonical_path == str(user_copy.resolve())
    assert candidate.installation.variant_label == "A"
    assert candidate.state is HeadlineState.ACTIVE

    # The alias remains usable by diff even though this agent policy skips it.
    folder_alias = resolve_skill("shared", "opencode", project, home)
    assert folder_alias.found is True
    assert str(project_copy.resolve()) in {
        item.installation.canonical_path for item in folder_alias.candidates
    }


# --- Frozen selection and validation ---------------------------------------


def test_frozen_alias_parity_after_disk_changes_and_missing_key_guard(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    first = home / ".claude" / "skills" / "folder-a"
    second = home / ".agents" / "skills" / "folder-b"
    make_skill(
        first,
        "frozen-alias",
        "Frozen.",
        body="# Instructions\n\nbaseline frozen\n",
    )
    make_skill(
        second,
        "frozen-alias",
        "Frozen.",
        body="# Instructions\n\nchanged frozen\n",
    )
    registry = load_registry()
    live_before = build_diff_report("frozen-alias", home, home, registry=registry)
    assert [copy.path for copy in live_before.copies] == [
        str(first.resolve()),
        str(second.resolve()),
    ]
    assert [copy.variant_label for copy in live_before.copies] == ["A", "B"]
    assert _changed_lines(live_before.copies[1].to_dict()) == [
        "-baseline frozen",
        "+changed frozen",
    ]

    snapshot = capture_session(generation=1, home=home, cwd=home, registry=registry)
    frozen_before = build_diff_report(
        "frozen-alias",
        home,
        home,
        index=snapshot.index,
        registry=registry,
        captured_files=snapshot.files,
    )
    assert frozen_before.to_dict() == live_before.to_dict()

    key_a = canonical_key(
        next(entry for entry in snapshot.index.entries if entry.name == "folder-a")
    )
    key_b = canonical_key(
        next(entry for entry in snapshot.index.entries if entry.name == "folder-b")
    )
    snap_diff_before = snapshot_diff(snapshot, key_a)
    assert snap_diff_before.skill_name == "folder-a"
    assert [copy.path for copy in snap_diff_before.copies] == [str(first.resolve())]
    assert (
        snap_diff_before.to_dict()
        == build_diff_report(
            "folder-a",
            home,
            home,
            index=snapshot.index,
            registry=registry,
            captured_files=snapshot.files,
        ).to_dict()
    )

    # Change the captured copies on disk and add a new matching copy.
    write_skill(
        first,
        "---\nname: frozen-alias\ndescription: Mutated.\n---\nmutated disk\n",
    )
    (second / "SKILL.md").unlink()
    make_skill(
        home / ".codex" / "skills" / "folder-c",
        "frozen-alias",
        "New copy.",
        body="# Instructions\n\nnew disk copy\n",
    )

    def forbid(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("frozen diff touched the live filesystem")

    with monkeypatch.context() as mp:
        mp.setattr(diff_module, "discover", forbid)
        mp.setattr(diff_module, "load_registry", forbid)
        mp.setattr(diff_module, "_collect", forbid)
        mp.setattr(diff_module, "_read_normalized", forbid)
        mp.setattr(diff_module, "iter_files", forbid)
        mp.setattr(diff_module, "hash_file", forbid)
        mp.setattr(Path, "read_bytes", forbid)
        mp.setattr(Path, "open", forbid)
        mp.setattr(Path, "is_dir", forbid)
        mp.setattr(Path, "is_file", forbid)
        frozen_after = build_diff_report(
            "frozen-alias",
            home,
            home,
            index=snapshot.index,
            registry=registry,
            captured_files=snapshot.files,
        )
        snap_diff_after = snapshot_diff(snapshot, key_a)
    assert frozen_after.to_dict() == live_before.to_dict()
    assert snap_diff_after.to_dict() == snap_diff_before.to_dict()

    partial = {key: files for key, files in snapshot.files.items() if key != key_b}
    with pytest.raises(ValueError, match="missing captured files"):
        build_diff_report(
            "frozen-alias",
            home,
            home,
            index=snapshot.index,
            registry=registry,
            captured_files=partial,
        )

    # Sanity: discovery still sees the changed disk after the frozen checks.
    fresh_entries = discover(home, home, registry).entries
    assert any(entry.name == "folder-c" for entry in fresh_entries)
