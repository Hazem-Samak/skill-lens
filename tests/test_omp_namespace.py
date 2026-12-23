"""Oh My Pi namespaced coexistence policy (#42).

Distinct variants resolve to an ACTIVE bare-name winner plus COEXISTS
qualified-namespace lower variants. Equal-rank ties stay AMBIGUOUS without a
fabricated winner, and the explanation distinguishes upstream deduplication of
identical documents and repeated paths. Other agents keep their policies.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console
from typer.testing import CliRunner

from skill_lens.cli import app
from skill_lens.core import paths
from skill_lens.core.compare import build_compare_report
from skill_lens.core.discovery import canonical_key
from skill_lens.core.resolver import resolve_skill
from skill_lens.core.scanner import build_scan_report
from skill_lens.core.snapshot import capture_session, snapshot_compare, snapshot_why
from skill_lens.models.enums import (
    Collision,
    Evidence,
    HeadlineState,
    LoadabilityStatus,
)
from skill_lens.registry.loader import load_registry
from skill_lens.render import render_why
from tests.fixtures.builders import make_skill, skill_markdown, symlink, write_skill
from tests.fixtures.oshelpers import toml_text

_ANSI = re.compile(rb"\x1b\[[0-9;]*m")


class _PlainRunner(CliRunner):
    """Strip colour codes so assertions are about text, whatever the shell forces."""

    def invoke(self, *args: Any, **kwargs: Any) -> Any:
        result = super().invoke(*args, **kwargs)
        result.stdout_bytes = _ANSI.sub(b"", result.stdout_bytes or b"")
        result.stderr_bytes = _ANSI.sub(b"", result.stderr_bytes or b"")
        return result


runner = _PlainRunner()


def _invoke(*args: str) -> Any:
    return runner.invoke(app, list(args))


def _omp_variants(home: Path) -> tuple[Path, Path, Path]:
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    project_copy = project / ".omp" / "skills" / "deploy"
    shared_copy = home / ".agents" / "skills" / "deploy"
    managed_copy = home / ".omp" / "agent" / "managed-skills" / "deploy"
    make_skill(project_copy, "deploy", "Project deploy.", body="project body\n")
    make_skill(shared_copy, "deploy", "Shared deploy.", body="shared body\n")
    make_skill(managed_copy, "deploy", "Managed deploy.", body="managed body\n")
    return project, project_copy, shared_copy


def test_omp_distinct_variants_resolve_active_and_namespaced_coexists(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    paths.set_sandbox(home)
    project, project_copy, shared_copy = _omp_variants(home)
    managed_copy = home / ".omp" / "agent" / "managed-skills" / "deploy"
    registry = load_registry()

    report = resolve_skill("deploy", "omp", project, home, registry=registry)

    assert report.headline is HeadlineState.COEXISTS
    assert report.policy_evidence is Evidence.DOCUMENTED
    assert len(report.candidates) == 3
    assert [candidate.rank for candidate in report.candidates] == [95, 70, 45]
    winner = report.candidates[0]
    assert winner.state is HeadlineState.ACTIVE
    assert winner.collision is Collision.WINNING_ENTRY
    assert winner.rule_id == "omp_documented_project"
    assert winner.evidence is Evidence.DOCUMENTED
    assert "Highest-priority copy" in winner.reason
    assert "bare name" in winner.reason
    assert "undocumented" not in winner.reason.lower()

    expected_rules = ["omp_documented_shared", "omp_documented_managed_last"]
    for lower, rule_id in zip(report.candidates[1:], expected_rules, strict=True):
        assert lower.state is HeadlineState.COEXISTS
        assert lower.collision is Collision.QUALIFIED_NAMESPACE
        assert lower.rule_id == rule_id
        assert lower.evidence is Evidence.DOCUMENTED
        assert "namespaced name" in lower.reason
        assert "differing" in lower.reason
        assert "identical documents" in lower.reason
        assert "repeated paths" in lower.reason
        assert "undocumented" not in lower.reason.lower()

    notes = "\n".join(report.notes)
    assert "<namespace>/<name>" in notes
    assert "deduplicates identical skill documents and repeated paths" in notes
    assert "without promising those copies separate namespaced aliases" in notes
    assert "undocumented" not in notes.lower()

    # CLI why JSON and text use the same resolution explanation.
    json_result = _invoke(
        "why",
        "deploy",
        "--agent",
        "omp",
        "--sandbox",
        str(home),
        "--cwd",
        str(project),
        "--json",
    )
    assert json_result.exit_code == 0, json_result.stderr
    assert json.loads(json_result.stdout) == report.to_dict()
    text_result = _invoke(
        "why", "deploy", "--agent", "omp", "--sandbox", str(home), "--cwd", str(project)
    )
    assert text_result.exit_code == 0, text_result.stderr
    assert "namespaced name" in text_result.stdout
    assert "bare name" in text_result.stdout
    assert "undocumented" not in text_result.stdout

    console = Console(record=True, width=140, no_color=True, force_terminal=False)
    render_why(report, console)
    rendered = " ".join(console.export_text().split())
    assert "namespaced name" in rendered
    assert "undocumented" not in rendered

    # Search --agent reports the matching state for each copy.
    search_result = _invoke(
        "search",
        "deploy",
        "--agent",
        "omp",
        "--sandbox",
        str(home),
        "--cwd",
        str(project),
        "--json",
    )
    assert search_result.exit_code == 0, search_result.stderr
    search_payload = json.loads(search_result.stdout)
    states = {hit["canonical_path"]: hit["state"] for hit in search_payload["results"]}
    assert states[str(project_copy.resolve())] == "ACTIVE"
    assert states[str(shared_copy.resolve())] == "COEXISTS"
    assert states[str(managed_copy.resolve())] == "COEXISTS"
    assert all("undocumented" not in json.dumps(hit).lower() for hit in search_payload["results"])

    # Captured/frozen resolution matches live resolution and reads no disk.
    snapshot = capture_session(
        generation=1,
        home=home,
        cwd=project,
        registry=registry,
    )
    deploy_entries = [
        entry
        for entry in snapshot.index.entries
        if entry.name == "deploy"
        and entry.canonical_path
        in {
            str(project_copy.resolve()),
            str(shared_copy.resolve()),
            str(managed_copy.resolve()),
        }
    ]
    assert len(deploy_entries) == 3

    def forbidden(*_args: object, **_kwargs: object) -> Any:
        raise AssertionError("frozen resolution reopened a file")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(Path, "open", forbidden)
        mp.setattr(Path, "read_bytes", forbidden)
        for entry in deploy_entries:
            frozen = snapshot_why(snapshot, canonical_key(entry), "omp")
            assert frozen.to_dict() == report.to_dict()


def test_omp_equal_rank_tie_is_ambiguous_without_inventing_order(mock_home: Path) -> None:
    home = mock_home.resolve()
    paths.set_sandbox(home)
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    make_skill(project / ".omp" / "skills" / "deploy-one", "deploy", "First tie.", body="one\n")
    make_skill(project / ".omp" / "skills" / "deploy-two", "deploy", "Second tie.", body="two\n")
    registry = load_registry()

    report = resolve_skill("deploy", "omp", project, home, registry=registry)

    assert report.found is True
    assert report.headline is HeadlineState.AMBIGUOUS
    assert len(report.candidates) == 2
    assert all(candidate.rank == 95 for candidate in report.candidates)
    for candidate in report.candidates:
        assert candidate.state is HeadlineState.AMBIGUOUS
        assert candidate.collision is Collision.AMBIGUOUS_TIE
        assert candidate.rule_id == "omp_duplicate_ambiguous"
        assert candidate.evidence is Evidence.DOCUMENTED
        assert "admission order cannot be inferred" in candidate.reason
        assert "no bare-name winner" in candidate.reason
        assert "undocumented" not in candidate.reason.lower()

    notes = "\n".join(report.notes)
    assert "admission order for equally ranked copies cannot be inferred" in notes
    assert "no bare-name winner is chosen for duplicate names" in notes
    assert "<namespace>/<name>" in notes
    assert "deduplicates identical skill documents and repeated paths" in notes
    assert "undocumented" not in notes.lower()
    assert "has no documented winner" not in notes

    snapshot = capture_session(generation=1, home=home, cwd=project, registry=registry)
    entry = next(
        entry
        for entry in snapshot.index.entries
        if entry.parse is not None and entry.parse.frontmatter_name == "deploy"
    )
    assert snapshot_why(snapshot, canonical_key(entry), "omp").to_dict() == report.to_dict()


def test_omp_mixed_rank_tie_marks_only_top_contenders_ambiguous(mock_home: Path) -> None:
    """A top tie must not turn lower, differing variants into ties for the bare name."""
    home = mock_home.resolve()
    paths.set_sandbox(home)
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    first_top = project / ".omp" / "skills" / "alpha"
    second_top = project / ".omp" / "skills" / "beta"
    shared = home / ".agents" / "skills" / "deploy"
    managed = home / ".omp" / "agent" / "managed-skills" / "deploy"
    make_skill(first_top, "deploy", "Alpha deploy.", body="alpha body\n")
    make_skill(second_top, "deploy", "Beta deploy.", body="beta body\n")
    make_skill(shared, "deploy", "Shared deploy.", body="shared body\n")
    make_skill(managed, "deploy", "Managed deploy.", body="managed body\n")
    registry = load_registry()

    report = resolve_skill("deploy", "omp", project, home, registry=registry)

    assert report.found is True
    assert report.headline is HeadlineState.AMBIGUOUS
    assert report.policy_evidence is Evidence.DOCUMENTED
    assert len(report.candidates) == 4
    assert [candidate.rank for candidate in report.candidates] == [95, 95, 70, 45]
    assert [candidate.state for candidate in report.candidates] == [
        HeadlineState.AMBIGUOUS,
        HeadlineState.AMBIGUOUS,
        HeadlineState.COEXISTS,
        HeadlineState.COEXISTS,
    ]
    assert [candidate.collision for candidate in report.candidates] == [
        Collision.AMBIGUOUS_TIE,
        Collision.AMBIGUOUS_TIE,
        Collision.QUALIFIED_NAMESPACE,
        Collision.QUALIFIED_NAMESPACE,
    ]
    assert all(candidate.state is not HeadlineState.ACTIVE for candidate in report.candidates)
    assert all(
        candidate.collision is not Collision.WINNING_ENTRY for candidate in report.candidates
    )

    for top in report.candidates[:2]:
        assert top.rule_id == "omp_duplicate_ambiguous"
        assert top.evidence is Evidence.DOCUMENTED
        assert "Ties at equal priority" in top.reason
        assert "admission order cannot be inferred" in top.reason
        assert "no bare-name winner" in top.reason
        assert "undocumented" not in top.reason.lower()

    expected_lower_rules = ["omp_documented_shared", "omp_documented_managed_last"]
    for lower, rule_id in zip(report.candidates[2:], expected_lower_rules, strict=True):
        assert lower.state is HeadlineState.COEXISTS
        assert lower.collision is Collision.QUALIFIED_NAMESPACE
        assert lower.rule_id == rule_id
        assert lower.evidence is Evidence.DOCUMENTED
        assert "namespaced name" in lower.reason
        assert "differing" in lower.reason
        assert "identical documents" in lower.reason
        assert "repeated paths" in lower.reason
        assert "Ties at equal priority" not in lower.reason
        assert "admission order" not in lower.reason
        assert "undocumented" not in lower.reason.lower()

    notes = "\n".join(report.notes)
    assert "admission order for equally ranked copies cannot be inferred" in notes
    assert "no bare-name winner is chosen for duplicate names" in notes
    assert "<namespace>/<name>" in notes
    assert "deduplicates identical skill documents and repeated paths" in notes
    assert "undocumented" not in notes.lower()
    assert "has no documented winner" not in notes

    # CLI why JSON and text agree with the mixed-rank explanation.
    json_result = _invoke(
        "why",
        "deploy",
        "--agent",
        "omp",
        "--sandbox",
        str(home),
        "--cwd",
        str(project),
        "--json",
    )
    assert json_result.exit_code == 0, json_result.stderr
    assert json.loads(json_result.stdout) == report.to_dict()
    text_result = _invoke(
        "why", "deploy", "--agent", "omp", "--sandbox", str(home), "--cwd", str(project)
    )
    assert text_result.exit_code == 0, text_result.stderr
    text_flat = " ".join(text_result.stdout.split())
    assert "admission order cannot be inferred" in text_flat
    assert "namespaced name" in text_flat
    assert "undocumented" not in text_flat

    console = Console(record=True, width=140, no_color=True, force_terminal=False)
    render_why(report, console)
    rendered = " ".join(console.export_text().split())
    assert "admission order cannot be inferred" in rendered
    assert "namespaced name" in rendered
    assert "undocumented" not in rendered

    # Search reports the same state per physical copy.
    search_result = _invoke(
        "search",
        "deploy",
        "--agent",
        "omp",
        "--sandbox",
        str(home),
        "--cwd",
        str(project),
        "--json",
    )
    assert search_result.exit_code == 0, search_result.stderr
    search_payload = json.loads(search_result.stdout)
    states = {hit["canonical_path"]: hit["state"] for hit in search_payload["results"]}
    assert states == {
        str(first_top.resolve()): "AMBIGUOUS",
        str(second_top.resolve()): "AMBIGUOUS",
        str(shared.resolve()): "COEXISTS",
        str(managed.resolve()): "COEXISTS",
    }
    assert all("Ties at equal priority" not in json.dumps(hit) for hit in search_payload["results"])

    # Captured/frozen resolution keeps the same mixed-rank states without disk reads.
    snapshot = capture_session(generation=1, home=home, cwd=project, registry=registry)
    deploy_entries = [
        entry
        for entry in snapshot.index.entries
        if entry.name in {"alpha", "beta", "deploy"}
        and entry.canonical_path
        in {
            str(first_top.resolve()),
            str(second_top.resolve()),
            str(shared.resolve()),
            str(managed.resolve()),
        }
    ]
    assert len(deploy_entries) == 4

    def forbidden(*_args: object, **_kwargs: object) -> Any:
        raise AssertionError("frozen resolution reopened a file")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(Path, "open", forbidden)
        mp.setattr(Path, "read_bytes", forbidden)
        for entry in deploy_entries:
            frozen = snapshot_why(snapshot, canonical_key(entry), "omp")
            assert frozen.to_dict() == report.to_dict()


def test_omp_mixed_rank_tie_preserves_excluded_controls(mock_home: Path) -> None:
    home = mock_home.resolve()
    paths.set_sandbox(home)
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    make_skill(project / ".omp" / "skills" / "alpha", "deploy", "Alpha.", body="alpha\n")
    make_skill(project / ".omp" / "skills" / "beta", "deploy", "Beta.", body="beta\n")
    shared = home / ".agents" / "skills" / "deploy"
    make_skill(shared, "deploy", "Shared.", body="shared\n")
    write_skill(
        project / ".omp" / "skills" / "disabled-deploy",
        skill_markdown("deploy", "Disabled copy.", extra={"enabled": "false"}),
    )
    write_skill(
        project / ".omp" / "skills" / "broken-deploy",
        "---\nname: deploy\n---\n# Broken\n",
    )
    claude_only = project / ".claude" / "skills" / "deploy"
    make_skill(claude_only, "deploy", "Claude-only copy.", body="claude\n")

    report = resolve_skill("deploy", "omp", project, home)

    assert report.headline is HeadlineState.AMBIGUOUS
    by_path = {candidate.installation.canonical_path: candidate for candidate in report.candidates}
    assert by_path[str((project / ".omp" / "skills" / "alpha").resolve())].state is (
        HeadlineState.AMBIGUOUS
    )
    assert by_path[str((project / ".omp" / "skills" / "beta").resolve())].state is (
        HeadlineState.AMBIGUOUS
    )
    lower = by_path[str(shared.resolve())]
    assert lower.state is HeadlineState.COEXISTS
    assert lower.collision is Collision.QUALIFIED_NAMESPACE
    disabled = by_path[str((project / ".omp" / "skills" / "disabled-deploy").resolve())]
    assert disabled.state is HeadlineState.DISABLED
    assert disabled.collision is Collision.UNVERIFIED_POLICY
    assert "namespaced name" not in disabled.reason
    invalid = by_path[str((project / ".omp" / "skills" / "broken-deploy").resolve())]
    assert invalid.state is HeadlineState.INVALID
    assert invalid.collision is Collision.UNVERIFIED_POLICY
    assert "namespaced name" not in invalid.reason
    unsearched = by_path[str(claude_only.resolve())]
    assert unsearched.state is HeadlineState.UNSEARCHED
    assert unsearched.collision is Collision.UNVERIFIED_POLICY


def test_omp_disabled_invalid_and_unsearched_candidates_stay_out_of_contention(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    paths.set_sandbox(home)
    project = home / "project"
    (project / ".git").mkdir(parents=True)

    # A disabled higher-ranked native copy does not win or tie; the lower
    # eligible shared copy takes the bare name.
    write_skill(
        project / ".omp" / "skills" / "deploy",
        skill_markdown("deploy", "Disabled native.", extra={"enabled": "false"}),
    )
    make_skill(home / ".agents" / "skills" / "deploy", "deploy", "Shared active.", body="shared\n")
    disabled = resolve_skill("deploy", "omp", project, home)
    by_state = {candidate.state: candidate for candidate in disabled.candidates}
    assert disabled.headline is HeadlineState.ACTIVE
    assert by_state[HeadlineState.ACTIVE].installation.canonical_path == str(
        (home / ".agents" / "skills" / "deploy").resolve()
    )
    assert by_state[HeadlineState.DISABLED].rule_id == "omp_frontmatter_disabled"
    assert by_state[HeadlineState.DISABLED].collision is Collision.UNVERIFIED_POLICY
    assert "namespaced name" not in by_state[HeadlineState.DISABLED].reason

    # An invalid higher-ranked native copy (no description) is not a contender.
    write_skill(
        project / ".omp" / "skills" / "broken",
        "---\nname: broken\n---\n# Broken\n",
    )
    make_skill(home / ".agents" / "skills" / "broken", "broken", "Shared valid.")
    invalid = resolve_skill("broken", "omp", project, home)
    invalid_by_state = {candidate.state: candidate for candidate in invalid.candidates}
    assert invalid.headline is HeadlineState.ACTIVE
    assert invalid_by_state[HeadlineState.INVALID].collision is Collision.UNVERIFIED_POLICY
    assert invalid_by_state[HeadlineState.ACTIVE].installation.canonical_path == str(
        (home / ".agents" / "skills" / "broken").resolve()
    )

    # A copy only another agent searches is UNSEARCHED and never a contender.
    make_skill(project / ".omp" / "skills" / "contend", "contend", "OMP native.", body="native\n")
    make_skill(
        project / ".claude" / "skills" / "contend",
        "contend",
        "Claude-only copy.",
        body="claude\n",
    )
    unsearched = resolve_skill("contend", "omp", project, home)
    unsearched_by_state = {candidate.state: candidate for candidate in unsearched.candidates}
    assert unsearched.headline is HeadlineState.ACTIVE
    assert unsearched_by_state[HeadlineState.UNSEARCHED].collision is Collision.UNVERIFIED_POLICY
    assert unsearched_by_state[HeadlineState.ACTIVE].installation.canonical_path == str(
        (project / ".omp" / "skills" / "contend").resolve()
    )


def test_omp_lone_copy_stays_active_and_unknown_loadability_note_survives(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    paths.set_sandbox(home)
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    make_skill(project / ".omp" / "skills" / "lone", "lone", "Only copy.")

    lone = resolve_skill("lone", "omp", project, home)
    assert lone.headline is HeadlineState.ACTIVE
    (candidate,) = lone.candidates
    assert candidate.state is HeadlineState.ACTIVE
    assert candidate.collision is Collision.WINNING_ENTRY
    assert "bare name" in candidate.reason
    assert "deduplicates identical" not in "\n".join(lone.notes)

    # The retained legacy root keeps its unknown-loadability warning while the
    # winner still uses the namespaced policy explanation.
    make_skill(home / ".omp" / "agent" / "legacy", "legacy", "Legacy copy.")
    make_skill(project / ".omp" / "skills" / "legacy", "legacy", "Project copy.", body="new\n")
    legacy = resolve_skill("legacy", "omp", project, home)
    assert legacy.headline is HeadlineState.COEXISTS
    lower = next(
        candidate
        for candidate in legacy.candidates
        if candidate.installation.canonical_path
        == str((home / ".omp" / "agent" / "legacy").resolve())
    )
    assert lower.state is HeadlineState.COEXISTS
    assert lower.collision is Collision.QUALIFIED_NAMESPACE
    assert lower.loadability is LoadabilityStatus.UNKNOWN
    assert any("vendor loadability is unverified" in note for note in legacy.notes)
    assert any("unverified compatibility root" in note for note in legacy.notes) is False


def test_omp_identical_documents_and_repeated_paths_keep_explanation_honest(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    paths.set_sandbox(home)
    project = home / "project"
    (project / ".git").mkdir(parents=True)

    # Two distinct paths with identical documents remain separate inventory
    # rows; the explanation distinguishes upstream deduplication instead of
    # promising them separate namespaced aliases.
    first = project / ".omp" / "skills" / "deploy"
    second = home / ".agents" / "skills" / "deploy"
    make_skill(first, "deploy", "Same deploy.", body="same body\n")
    make_skill(second, "deploy", "Same deploy.", body="same body\n")
    identical = resolve_skill("deploy", "omp", project, home)
    assert len(identical.candidates) == 2
    assert identical.candidates[0].state is HeadlineState.ACTIVE
    assert identical.candidates[1].state is HeadlineState.COEXISTS
    assert identical.candidates[1].collision is Collision.QUALIFIED_NAMESPACE
    assert "identical documents" in identical.candidates[1].reason
    assert "repeated paths" in identical.candidates[1].reason
    notes = "\n".join(identical.notes)
    assert "deduplicates identical skill documents and repeated paths" in notes
    assert "without promising those copies separate namespaced aliases" in notes
    scan = build_scan_report(home, project)
    assert len([row for row in scan.skills if row.name == "deploy"]) == 2

    # A repeated canonical path across two OMP roots is one inventory copy,
    # not two distinct skills, and the explanation keeps the upstream caveat.
    target = project / ".omp" / "skills" / "aliased"
    make_skill(target, "aliased", "Aliased copy.", body="alias body\n")
    shared_link = home / ".agents" / "skills" / "aliased"
    try:
        symlink(target, shared_link)
    except OSError:
        pytest.skip("this system cannot create symlinks")
    aliased = resolve_skill("aliased", "omp", project, home)
    assert aliased.found is True
    assert aliased.candidates
    assert {candidate.installation.canonical_path for candidate in aliased.candidates} == {
        str(target.resolve())
    }
    assert {candidate.installation.entrypoint_path for candidate in aliased.candidates} == {
        str(target),
        str(shared_link),
    }
    assert "repeated paths" in "\n".join(aliased.notes)
    assert "repeated paths" in " ".join(candidate.reason for candidate in aliased.candidates)


def test_omp_compare_stays_conservative_and_matches_frozen_snapshot(mock_home: Path) -> None:
    home = mock_home.resolve()
    paths.set_sandbox(home)
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    omp_project = project / ".omp" / "skills" / "deploy"
    omp_shared = home / ".agents" / "skills" / "deploy"
    make_skill(omp_project, "deploy", "OMP project.", body="same body\n")
    make_skill(omp_shared, "deploy", "OMP shared.", body="other body\n")
    make_skill(
        project / ".claude" / "skills" / "deploy",
        "deploy",
        "Claude project.",
        body="same body\n",
    )
    registry = load_registry()

    live = build_compare_report("omp", "claude", home, project, registry=registry)
    assert all(entry.name != "deploy" for entry in live.entries)
    assert any(
        "Oh My Pi (omp)" in note and "deploy" in note and "COEXISTS" in note and "excluded" in note
        for note in live.notes
    )
    snapshot = capture_session(generation=1, home=home, cwd=project, registry=registry)
    frozen = snapshot_compare(snapshot, "omp", "claude")
    assert frozen.to_dict() == live.to_dict()


def test_codex_ambiguous_tie_keeps_disabled_candidate_ordering(mock_home: Path) -> None:
    """Non-OMP ties retain the original DISABLED-before-AMBIGUOUS ordering."""
    home = mock_home.resolve()
    paths.set_sandbox(home)
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    alpha = project / ".agents" / "skills" / "alpha"
    beta = project / ".agents" / "skills" / "beta"
    deploy = project / ".agents" / "skills" / "deploy"
    make_skill(alpha, "deploy", "Alpha.", body="alpha body\n")
    make_skill(beta, "deploy", "Beta.", body="beta body\n")
    make_skill(deploy, "deploy", "Disabled deploy.", body="disabled body\n")
    config = home / ".codex" / "config.toml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(
        f'[[skills.config]]\npath = "{toml_text((deploy / "SKILL.md").resolve())}"\n'
        "enabled = false\n",
        encoding="utf-8",
    )
    registry = load_registry()

    report = resolve_skill("deploy", "codex", project, home, registry=registry)

    assert report.headline is HeadlineState.AMBIGUOUS
    assert [candidate.state for candidate in report.candidates] == [
        HeadlineState.DISABLED,
        HeadlineState.AMBIGUOUS,
        HeadlineState.AMBIGUOUS,
    ]
    disabled = report.candidates[0]
    assert disabled.installation.canonical_path == str(deploy.resolve())
    assert disabled.rule_id == "codex_skills_config_disabled"
    assert disabled.collision is Collision.UNVERIFIED_POLICY
    assert disabled.evidence is Evidence.DOCUMENTED
    for ambiguous in report.candidates[1:]:
        assert ambiguous.collision is Collision.AMBIGUOUS_TIE
        assert "Ties with another copy" in ambiguous.reason
        assert "namespaced" not in ambiguous.reason.lower()

    json_result = _invoke(
        "why",
        "deploy",
        "--agent",
        "codex",
        "--sandbox",
        str(home),
        "--cwd",
        str(project),
        "--json",
    )
    assert json_result.exit_code == 0, json_result.stderr
    assert json.loads(json_result.stdout) == report.to_dict()


def test_other_agents_keep_their_existing_coexistence_policies(mock_home: Path) -> None:
    home = mock_home.resolve()
    paths.set_sandbox(home)
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    make_skill(home / ".codex" / "skills" / "coexist", "coexist", "Codex A.", body="a\n")
    make_skill(home / ".agents" / "skills" / "coexist", "coexist", "Codex B.", body="b\n")
    codex = resolve_skill("coexist", "codex", project, home)
    assert codex.headline is HeadlineState.COEXISTS
    codex_lower = next(
        candidate for candidate in codex.candidates if candidate.state is HeadlineState.COEXISTS
    )
    assert codex_lower.collision is Collision.COEXISTING_MERGED
    assert "merges all roots with no documented winner" in codex_lower.reason
    assert "namespaced name" not in codex_lower.reason

    make_skill(home / ".claude" / "skills" / "shadowed", "shadowed", "Personal.", body="p\n")
    make_skill(project / ".claude" / "skills" / "shadowed", "shadowed", "Project.", body="pr\n")
    claude = resolve_skill("shadowed", "claude", project, home)
    assert claude.headline is HeadlineState.ACTIVE
    shadowed = next(
        candidate for candidate in claude.candidates if candidate.state is HeadlineState.SHADOWED
    )
    assert shadowed.collision is Collision.SUPPRESSED_SHADOW
    assert "Suppressed by the higher-priority copy" in shadowed.reason

    registry = load_registry()
    assert {agent.id: agent.coexist_policy for agent in registry.values()} == {
        "antigravity": "shadow",
        "claude": "shadow",
        "codex": "merge",
        "dsh": "shadow",
        "gemini": "shadow",
        "grok": "shadow",
        "kiro": "shadow",
        "omp": "namespace",
        "opencode": "shadow",
        "pi": "shadow",
        "qoder": "shadow",
        "windsurf": "shadow",
    }
