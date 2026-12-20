"""Effective comparison regressions for issue #31.

Compare must answer what each agent will actually resolve for each name, using
the same resolver rules as ``why``. These tests reproduce the two false-shared
failures, cover exclusions and aliases, prove controls/lookup reuse and frozen
isolation, and pin the sandbox ancestor ceiling for configuration files.
"""

from __future__ import annotations

import builtins
import io
import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console
from typer.testing import CliRunner

import skill_lens.core.compare as compare_module
from skill_lens.cli import app
from skill_lens.core import paths
from skill_lens.core.compare import build_compare_report
from skill_lens.core.config import (
    ResolvedAgentControls,
    collect_agent_config_paths,
    resolve_agent_controls,
)
from skill_lens.core.discovery import DiscoveryIndex, discover
from skill_lens.core.report import build_report, run_report
from skill_lens.core.resolver import resolve_skill
from skill_lens.core.snapshot import capture_session, snapshot_compare
from skill_lens.core.snapshot_models import FrozenDiscoveryIndex
from skill_lens.models import dumps
from skill_lens.models.compare import CompareEntry, CompareReport
from skill_lens.models.enums import (
    CompareRelation,
    Evidence,
    HeadlineState,
    LoadabilityStatus,
    Scope,
)
from skill_lens.presentation import COMPARE_EMPTY_TEXT
from skill_lens.registry.loader import AgentDefinition, AgentRoot, load_registry
from skill_lens.render import render_compare
from tests.fixtures.builders import (
    make_skill,
    relative_symlink,
    skill_markdown,
    symlink,
    write_skill,
    write_text,
)

runner = CliRunner()


def _entry(report: CompareReport, name: str) -> CompareEntry:
    return next(entry for entry in report.entries if entry.name == name)


def _active(why: Any) -> Any:
    active = [candidate for candidate in why.candidates if candidate.state is HeadlineState.ACTIVE]
    assert len(active) == 1
    return active[0]


def _codex_disable(home: Path, disabled_path: Path) -> None:
    escaped = str(disabled_path).replace("\\", "\\\\").replace('"', '\\"')
    write_text(
        home / ".codex" / "config.toml",
        f'[[skills.config]]\npath = "{escaped}"\nenabled = false\n',
    )


def _render_text(report: CompareReport) -> str:
    stream = io.StringIO()
    console = Console(file=stream, force_terminal=False, width=200)
    render_compare(report, console=console)
    return stream.getvalue()


def _claude_settings(home: Path, payload: str) -> Path:
    return write_text(home / ".claude" / "settings.json", payload)


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve(strict=False).relative_to(root.resolve(strict=False))
        return True
    except (ValueError, OSError, RuntimeError):
        return False


def _forbid_reads(monkeypatch: pytest.MonkeyPatch, forbidden: Path) -> None:
    forbidden_resolved = forbidden.resolve(strict=False)
    original_read_bytes = Path.read_bytes
    original_open = Path.open
    original_read_text = Path.read_text

    def check(path: Path) -> None:
        try:
            resolved = path.resolve(strict=False)
        except (OSError, RuntimeError):
            resolved = path
        if path == forbidden or resolved == forbidden_resolved:
            raise AssertionError(f"forbidden read of outside settings: {forbidden}")

    def read_bytes(self: Path) -> bytes:
        check(self)
        return original_read_bytes(self)

    def open_file(self: Path, *args: Any, **kwargs: Any) -> Any:
        check(self)
        return original_open(self, *args, **kwargs)

    def read_text(self: Path, *args: Any, **kwargs: Any) -> str:
        check(self)
        return original_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    monkeypatch.setattr(Path, "open", open_file)
    monkeypatch.setattr(Path, "read_text", read_text)


# --- The two reported false-shared failures ---------------------------------


def _build_personal_vs_project(home: Path, *, reverse: bool = False) -> Path:
    project = home / "project"
    (project / ".git").mkdir(parents=True, exist_ok=True)

    def personal() -> None:
        make_skill(
            home / ".claude" / "skills" / "deploy",
            "deploy",
            "Claude personal deploy.",
            body="# Instructions\n\nClaude personal body.\n",
        )

    def project_copy() -> None:
        make_skill(
            project / ".claude" / "skills" / "deploy",
            "deploy",
            "Project deploy copy.",
            body="# Instructions\n\nProject body.\n",
        )

    def codex_link() -> None:
        relative_symlink(
            project / ".claude" / "skills" / "deploy",
            project / ".agents" / "skills" / "deploy",
        )

    steps: list[Callable[[], None]] = [personal, project_copy, codex_link]
    if reverse:
        steps.reverse()
    for step in steps:
        step()
    return project


@pytest.mark.parametrize("reverse_creation", [False, True])
def test_compare_uses_claude_personal_winner_not_project_copy_linked_to_codex(
    mock_home: Path, reverse_creation: bool
) -> None:
    home = mock_home.resolve()
    project = _build_personal_vs_project(home, reverse=reverse_creation)
    registry = load_registry()
    index = discover(home, project, registry)

    why_claude = resolve_skill("deploy", "claude", project, home, index=index, registry=registry)
    why_codex = resolve_skill("deploy", "codex", project, home, index=index, registry=registry)
    assert why_claude.headline is HeadlineState.ACTIVE
    assert why_codex.headline is HeadlineState.ACTIVE
    winner_claude = _active(why_claude)
    winner_codex = _active(why_codex)
    assert winner_claude.installation.entrypoint_path == str(home / ".claude" / "skills" / "deploy")
    assert winner_codex.installation.canonical_path == str(
        project / ".claude" / "skills" / "deploy"
    )
    assert winner_claude.installation.canonical_path != winner_codex.installation.canonical_path

    report = build_compare_report("claude", "codex", home, project, index=index, registry=registry)
    entry = _entry(report, "deploy")
    assert entry.relation is CompareRelation.DIVERGED
    assert entry.path_a == winner_claude.installation.entrypoint_path
    assert entry.canonical_a == winner_claude.installation.canonical_path
    assert entry.path_b == winner_codex.installation.entrypoint_path
    assert entry.canonical_b == winner_codex.installation.canonical_path
    assert report.notes == (
        "names where claude and codex read different copies: 'deploy'. "
        "Run 'skill-lens diff <name>' to see the text differences.",
    )

    backward = build_compare_report(
        "codex", "claude", home, project, index=index, registry=registry
    )
    mirror = _entry(backward, "deploy")
    assert mirror.relation is CompareRelation.DIVERGED
    assert mirror.path_a == entry.path_b
    assert mirror.path_b == entry.path_a
    assert mirror.canonical_a == entry.canonical_b
    assert mirror.canonical_b == entry.canonical_a
    assert "names where codex and claude read different copies: 'deploy'." in backward.notes[0]


def _build_claude_disabled_codex_active(home: Path, *, reverse: bool = False) -> None:
    library = home / ".agents" / "skills" / "deploy"

    def make_library() -> None:
        make_skill(
            library,
            "deploy",
            "Shared deploy library.",
            body="# Instructions\n\nShared deploy body.\n",
        )

    def link_claude() -> None:
        relative_symlink(library, home / ".claude" / "skills" / "deploy")

    def settings() -> None:
        _claude_settings(home, '{"skillOverrides": {"deploy": false}}')

    steps: list[Callable[[], None]] = [make_library, link_claude, settings]
    if reverse:
        steps.reverse()
    for step in steps:
        step()


@pytest.mark.parametrize("reverse_creation", [False, True])
def test_compare_excludes_claude_disabled_skill_while_codex_loads_it(
    mock_home: Path, reverse_creation: bool
) -> None:
    home = mock_home.resolve()
    _build_claude_disabled_codex_active(home, reverse=reverse_creation)
    registry = load_registry()
    index = discover(home, home, registry)

    why_claude = resolve_skill("deploy", "claude", home, home, index=index, registry=registry)
    why_codex = resolve_skill("deploy", "codex", home, home, index=index, registry=registry)
    assert why_claude.headline is HeadlineState.DISABLED
    assert why_codex.headline is HeadlineState.ACTIVE
    winner_codex = _active(why_codex)

    report = build_compare_report("claude", "codex", home, home, index=index, registry=registry)
    entry = _entry(report, "deploy")
    assert entry.relation is CompareRelation.ONLY_B
    assert entry.path_a is None and entry.canonical_a is None
    assert entry.path_b == winner_codex.installation.entrypoint_path
    assert entry.canonical_b == winner_codex.installation.canonical_path
    exclusion_notes = [note for note in report.notes if "'deploy'" in note]
    assert len(exclusion_notes) == 1
    note = exclusion_notes[0]
    assert "claude" in note and "DISABLED" in note
    assert "skill-lens why <name> --agent claude" in note
    assert "skill-lens why deploy" not in note
    assert not any("different copies" in item for item in report.notes)

    backward = build_compare_report("codex", "claude", home, home, index=index, registry=registry)
    mirror = _entry(backward, "deploy")
    assert mirror.relation is CompareRelation.ONLY_A
    assert mirror.path_a == entry.path_b
    assert mirror.path_b is None and mirror.canonical_b is None
    assert any("claude" in item and "DISABLED" in item for item in backward.notes)


# --- Identity names, aliases, and vendor eligibility ------------------------


def test_compare_uses_hybrid_folder_and_frontmatter_names_and_file_aliases(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    same_body = "# Instructions\n\nSame bytes.\n"
    make_skill(
        home / ".claude" / "skills" / "folder-alias",
        "declared-name",
        "Alias copy.",
        body=same_body,
    )
    make_skill(
        home / ".codex" / "skills" / "folder-alias",
        "declared-name",
        "Alias copy.",
        body=same_body,
    )

    report = build_compare_report("claude", "codex", home, home)
    by_name = {entry.name: entry for entry in report.entries}
    assert set(by_name) == {"folder-alias", "declared-name"}
    assert by_name["folder-alias"].relation is CompareRelation.ONLY_A
    assert by_name["folder-alias"].path_a == str(home / ".claude" / "skills" / "folder-alias")
    assert by_name["folder-alias"].path_b is None
    assert by_name["declared-name"].relation is CompareRelation.SHARED
    assert by_name["declared-name"].canonical_a != by_name["declared-name"].canonical_b

    backward = build_compare_report("codex", "claude", home, home)
    back_by_name = {entry.name: entry for entry in backward.entries}
    assert back_by_name["folder-alias"].relation is CompareRelation.ONLY_B
    assert back_by_name["folder-alias"].path_b == by_name["folder-alias"].path_a
    assert back_by_name["declared-name"].relation is CompareRelation.SHARED


def test_compare_uses_file_alias_and_keeps_unknown_loadability_eligible(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    file_path = write_skill(
        home / ".gemini" / "config" / "skills",
        skill_markdown("declared-file", "Standalone file skill."),
        filename="legacy.md",
    )
    registry = load_registry()
    index = discover(home, home, registry)
    why = resolve_skill("legacy", "antigravity", home, home, index=index, registry=registry)
    assert why.headline is HeadlineState.ACTIVE
    assert why.candidates[0].loadability is LoadabilityStatus.UNKNOWN

    report = build_compare_report(
        "antigravity", "claude", home, home, index=index, registry=registry
    )
    by_name = {entry.name: entry for entry in report.entries}
    assert set(by_name) == {"legacy", "declared-file"}
    for name in ("legacy", "declared-file"):
        entry = by_name[name]
        assert entry.relation is CompareRelation.ONLY_A
        assert entry.path_a == str(file_path)
        assert entry.canonical_a == str(file_path.resolve())
        assert entry.path_b is None and entry.canonical_b is None


def test_compare_does_not_add_folder_only_rows_for_frontmatter_only_agents(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    body = "# Instructions\n\nSame bytes.\n"
    make_skill(home / ".agents" / "skills" / "alias-folder", "declared-skill", "Copy.", body=body)
    make_skill(
        home / ".pi" / "agent" / "skills" / "alias-folder", "declared-skill", "Copy.", body=body
    )

    report = build_compare_report("codex", "pi", home, home)
    assert [entry.name for entry in report.entries] == ["declared-skill"]
    entry = report.entries[0]
    assert entry.relation is CompareRelation.SHARED
    assert entry.path_a == str(home / ".agents" / "skills" / "alias-folder")
    assert entry.path_b == str(home / ".pi" / "agent" / "skills" / "alias-folder")


# --- Disabled/invalid exclusions and fallbacks ------------------------------


def test_disabled_contender_is_ignored_when_enabled_fallback_exists(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    make_skill(
        home / ".claude" / "skills" / "deploy",
        "retired-personal",
        "Disabled personal copy.",
        body="# Instructions\n\nPersonal body.\n",
    )
    make_skill(
        project / ".claude" / "skills" / "deploy",
        "deploy",
        "Enabled project copy.",
        body="# Instructions\n\nProject body.\n",
    )
    relative_symlink(
        project / ".claude" / "skills" / "deploy",
        project / ".agents" / "skills" / "deploy",
    )
    _claude_settings(home, '{"skillOverrides": {"retired-personal": false}}')

    registry = load_registry()
    index = discover(home, project, registry)
    why = resolve_skill("deploy", "claude", project, home, index=index, registry=registry)
    assert why.headline is HeadlineState.ACTIVE
    states = {
        candidate.installation.entrypoint_path: candidate.state for candidate in why.candidates
    }
    assert states[str(home / ".claude" / "skills" / "deploy")] is HeadlineState.DISABLED
    assert states[str(project / ".claude" / "skills" / "deploy")] is HeadlineState.ACTIVE
    winner = _active(why)
    assert winner.installation.entrypoint_path == str(project / ".claude" / "skills" / "deploy")

    report = build_compare_report("claude", "codex", home, project, index=index, registry=registry)
    entry = _entry(report, "deploy")
    assert entry.relation is CompareRelation.SHARED
    assert entry.path_a == str(project / ".claude" / "skills" / "deploy")
    assert entry.path_b == str(project / ".agents" / "skills" / "deploy")
    assert (
        entry.canonical_a
        == entry.canonical_b
        == str((project / ".claude" / "skills" / "deploy").resolve())
    )
    # The disabled folder alias still exists under its own disabled frontmatter
    # identity, which gets an exclusion note; the compared `deploy` name does not.
    assert not any("'deploy'" in note for note in report.notes)
    assert any("'retired-personal'" in note for note in report.notes)


def test_both_disabled_rows_are_omitted_with_exclusion_note_and_notes_only_render(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    library = home / ".claude" / "skills" / "deploy"
    make_skill(library, "deploy", "Disabled everywhere.")
    symlink(library, home / ".agents" / "skills" / "deploy")
    _claude_settings(home, '{"skillOverrides": {"deploy": false}}')
    _codex_disable(home, home / ".agents" / "skills" / "deploy" / "SKILL.md")

    report = build_compare_report("claude", "codex", home, home)
    assert report.entries == ()
    assert report.counts_by_relation() == {
        "shared": 0,
        "diverged": 0,
        "only_a": 0,
        "only_b": 0,
    }
    assert len(report.notes) == 1
    note = report.notes[0]
    assert "deploy" in note
    assert "claude (DISABLED)" in note and "codex (DISABLED)" in note
    assert "skill-lens why <name> --agent claude" in note
    assert "skill-lens why <name> --agent codex" in note

    rendered = _render_text(report)
    assert note in rendered
    assert COMPARE_EMPTY_TEXT not in rendered
    assert "Neither agent has any skills installed" not in rendered

    empty_report = CompareReport(
        agent_a="claude",
        agent_b="codex",
        agent_a_name="Claude Code",
        agent_b_name="OpenAI Codex",
        home=str(home),
        cwd=str(home),
    )
    assert COMPARE_EMPTY_TEXT in _render_text(empty_report)


def test_invalid_only_skill_is_omitted_with_invalid_exclusion_note(mock_home: Path) -> None:
    home = mock_home.resolve()
    broken = "---\nname: [unclosed\ndescription: nope\n---\nbody\n"
    write_skill(home / ".claude" / "skills" / "broken", broken)
    write_skill(home / ".codex" / "skills" / "broken", broken)

    report = build_compare_report("claude", "codex", home, home)
    assert report.entries == ()
    assert len(report.notes) == 1
    note = report.notes[0]
    assert "broken" in note
    assert "claude (INVALID)" in note and "codex (INVALID)" in note
    assert "skill-lens why <name> --agent claude" in note
    assert "skill-lens why <name> --agent codex" in note


def test_invalid_side_is_excluded_while_active_side_remains_one_sided(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    write_skill(home / ".claude" / "skills" / "broken", "---\nname: [unclosed\n---\n")
    make_skill(home / ".codex" / "skills" / "broken", "broken", "Codex copy.")

    report = build_compare_report("claude", "codex", home, home)
    entry = _entry(report, "broken")
    assert entry.relation is CompareRelation.ONLY_B
    assert entry.path_a is None and entry.canonical_a is None
    assert entry.path_b == str(home / ".codex" / "skills" / "broken")
    assert len(report.notes) == 1
    assert "claude (INVALID)" in report.notes[0]
    assert "skill-lens why <name> --agent claude" in report.notes[0]


# --- Ambiguous and coexisting resolutions ----------------------------------


def test_coexisting_codex_with_active_candidate_is_omitted_not_one_sided(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    make_skill(home / ".claude" / "skills" / "deploy", "deploy", "Claude copy.")
    make_skill(home / ".codex" / "skills" / "deploy", "deploy", "Codex global copy.")
    make_skill(project / ".agents" / "skills" / "deploy", "deploy", "Codex project copy.")

    registry = load_registry()
    index = discover(home, project, registry)
    why_codex = resolve_skill("deploy", "codex", project, home, index=index, registry=registry)
    assert why_codex.headline is HeadlineState.COEXISTS
    states = {candidate.state for candidate in why_codex.candidates}
    assert HeadlineState.ACTIVE in states
    assert HeadlineState.COEXISTS in states

    report = build_compare_report("claude", "codex", home, project, index=index, registry=registry)
    assert report.entries == ()
    assert report.counts_by_relation()["only_a"] == 0
    assert report.counts_by_relation()["only_b"] == 0
    assert len(report.notes) == 1
    note = report.notes[0]
    assert "'deploy'" in note and "codex (COEXISTS)" in note
    assert "skill-lens why <name> --agent codex" in note
    assert "skill-lens why deploy" not in note


def test_disabled_and_coexisting_reasons_are_both_reported_for_one_name(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    make_skill(home / ".claude" / "skills" / "deploy", "deploy", "Claude disabled.")
    make_skill(home / ".codex" / "skills" / "deploy", "deploy", "Codex global copy.")
    make_skill(project / ".agents" / "skills" / "deploy", "deploy", "Codex project copy.")
    _claude_settings(home, '{"skillOverrides": {"deploy": false}}')

    registry = load_registry()
    index = discover(home, project, registry)
    why_claude = resolve_skill("deploy", "claude", project, home, index=index, registry=registry)
    why_codex = resolve_skill("deploy", "codex", project, home, index=index, registry=registry)
    assert why_claude.headline is HeadlineState.DISABLED
    assert why_codex.headline is HeadlineState.COEXISTS

    report = build_compare_report("claude", "codex", home, project, index=index, registry=registry)
    assert report.entries == ()
    assert report.counts_by_relation() == {
        "shared": 0,
        "diverged": 0,
        "only_a": 0,
        "only_b": 0,
    }
    assert len(report.notes) == 2
    combined = "\n".join(report.notes)
    assert "claude (DISABLED)" in combined
    assert "codex (COEXISTS)" in combined
    assert "skill-lens why <name> --agent claude" in combined
    assert "skill-lens why <name> --agent codex" in combined


def test_ambiguous_resolution_is_omitted_with_note(mock_home: Path) -> None:
    home = mock_home.resolve()
    make_skill(home / ".claude" / "skills" / "dup", "dup", "Claude copy.")
    make_skill(home / ".amb1" / "dup", "dup", "Ambiguous one.")
    make_skill(home / ".amb2" / "dup", "dup", "Ambiguous two.")
    roots = (
        AgentRoot(
            id="amb1",
            kind="user",
            path=".amb1",
            scope=Scope.USER,
            rank=5,
            rule_id="amb1",
            evidence=Evidence.DOCUMENTED,
        ),
        AgentRoot(
            id="amb2",
            kind="user",
            path=".amb2",
            scope=Scope.USER,
            rank=5,
            rule_id="amb2",
            evidence=Evidence.DOCUMENTED,
        ),
    )
    agent = AgentDefinition(
        id="amb",
        name="Ambiguous Agent",
        identity_source="hybrid",
        collision_policy="undocumented",
        policy_evidence=Evidence.INFERRED,
        coexist_policy="shadow",
        walk_boundary="git_root",
        unsearched_rule_id="amb_search_roots",
        ambiguous_rule_id="amb_tie",
        roots=roots,
    )
    registry = {**load_registry(), "amb": agent}
    index = discover(home, home, registry)
    why_amb = resolve_skill("dup", "amb", home, home, index=index, registry=registry)
    assert why_amb.headline is HeadlineState.AMBIGUOUS

    report = build_compare_report("claude", "amb", home, home, index=index, registry=registry)
    assert report.entries == ()
    assert len(report.notes) == 1
    note = report.notes[0]
    assert "'dup'" in note and "amb (AMBIGUOUS)" in note
    assert "skill-lens why <name> --agent amb" in note
    assert "skill-lens why dup" not in note

    backward = build_compare_report("amb", "claude", home, home, index=index, registry=registry)
    assert backward.entries == ()
    assert "amb (AMBIGUOUS)" in backward.notes[0]


# --- Diagnostics use the selected winner ------------------------------------


def test_unverifiable_diagnostics_use_selected_winners_not_other_copies(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    personal = home / ".claude" / "skills" / "deploy"
    project_copy = project / ".claude" / "skills" / "deploy"
    make_skill(personal, "deploy", "Personal incomplete.", body="#\nPersonal.\n")
    make_skill(project_copy, "deploy", "Project complete.", body="#\nProject.\n")
    relative_symlink(project_copy, project / ".agents" / "skills" / "deploy")

    registry = load_registry()
    index = discover(home, project, registry)
    # Make the selected Claude winner incomplete; the shadowed project copy stays complete.
    patched_entries = []
    for entry in index.entries:
        if entry.canonical_path == str(personal.resolve()):
            patched_entries.append(
                replace(
                    entry,
                    traversal_complete=False,
                    traversal_error="denied",
                    content_hash=None,
                )
            )
        else:
            patched_entries.append(entry)
    patched_index = DiscoveryIndex(
        home=index.home, cwd=index.cwd, entries=patched_entries, unreadable_roots=[]
    )

    report = build_compare_report(
        "claude", "codex", home, project, index=patched_index, registry=registry
    )
    entry = _entry(report, "deploy")
    assert entry.relation is CompareRelation.DIVERGED
    assert entry.path_a == str(personal)
    assert entry.path_b == str(project / ".agents" / "skills" / "deploy")
    assert report.notes == (
        "names where content is unreadable or unverifiable (denied): 'deploy'.",
    )


# --- Controls, lookup reuse, frozen isolation -------------------------------


def test_live_compare_resolves_controls_once_and_each_agent_name_once(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    for name in ("alpha", "beta"):
        make_skill(home / ".claude" / "skills" / name, name, f"Claude {name}.")
        make_skill(home / ".codex" / "skills" / name, name, f"Codex {name}.")
    registry = load_registry()
    index = discover(home, home, registry)

    resolve_calls: list[tuple[str, str, object, object]] = []
    original_resolve = compare_module.resolve_skill

    def spy_resolve(
        name: str,
        agent_id: str,
        cwd: Path,
        home_arg: Path,
        **kwargs: Any,
    ) -> Any:
        resolve_calls.append(
            (agent_id, name, kwargs.get("candidate_lookup"), kwargs.get("controls"))
        )
        return original_resolve(name, agent_id, cwd, home_arg, **kwargs)

    build_calls: list[object] = []
    original_build_lookup = compare_module.build_candidate_lookup

    def spy_build_lookup(entries: Any) -> Any:
        result = original_build_lookup(entries)
        build_calls.append(result)
        return result

    controls_calls: list[str] = []
    original_controls = compare_module.resolve_agent_controls

    def spy_controls(
        definition: AgentDefinition, home_arg: Path, cwd_arg: Path
    ) -> ResolvedAgentControls:
        controls_calls.append(definition.id)
        return original_controls(definition, home_arg, cwd_arg)

    monkeypatch.setattr(compare_module, "resolve_skill", spy_resolve)
    monkeypatch.setattr(compare_module, "build_candidate_lookup", spy_build_lookup)
    monkeypatch.setattr(compare_module, "resolve_agent_controls", spy_controls)

    report = build_compare_report("claude", "codex", home, home, index=index)
    assert [entry.name for entry in report.entries] == ["alpha", "beta"]
    assert controls_calls == ["claude", "codex"]
    assert len(build_calls) == 1
    assert [pair[:2] for pair in resolve_calls] == [
        ("claude", "alpha"),
        ("codex", "alpha"),
        ("claude", "beta"),
        ("codex", "beta"),
    ]
    assert all(call[2] is build_calls[0] for call in resolve_calls)
    controls_by_agent = {
        agent_id: next(call[3] for call in resolve_calls if call[0] == agent_id)
        for agent_id in ("claude", "codex")
    }
    assert controls_by_agent["claude"] is not controls_by_agent["codex"]


def test_frozen_compare_reuses_frozen_lookup_with_neutral_or_empty_controls(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    for name in ("alpha", "beta"):
        make_skill(home / ".claude" / "skills" / name, name, f"Shared {name}.")
        make_skill(home / ".codex" / "skills" / name, name, f"Shared {name}.")
    registry = load_registry()
    live_index = discover(home, home, registry)
    frozen_index = FrozenDiscoveryIndex(
        home=str(home),
        cwd=str(home),
        entries=tuple(live_index.entries),
        unreadable_roots=(),
    )
    expected = build_compare_report(
        "claude", "codex", home, home, index=live_index, registry=registry
    )

    def forbid(*args: object, **kwargs: object) -> object:
        raise AssertionError("frozen compare consulted live state")

    monkeypatch.setattr(compare_module, "resolve_agent_controls", forbid)
    monkeypatch.setattr(compare_module, "build_candidate_lookup", forbid)
    monkeypatch.setattr("skill_lens.core.resolver.resolve_agent_controls", forbid)
    monkeypatch.setattr("skill_lens.core.resolver._load_disabled_overrides", forbid)
    monkeypatch.setattr("skill_lens.core.paths.home", forbid)
    monkeypatch.setattr(Path, "read_bytes", forbid)
    monkeypatch.setattr(Path, "open", forbid)
    monkeypatch.setattr(builtins, "open", forbid)

    bare = build_compare_report(
        "claude", "codex", home, home, index=frozen_index, registry=registry
    )
    empty_controls = build_compare_report(
        "claude", "codex", home, home, index=frozen_index, registry=registry, controls={}
    )
    assert bare.to_dict() == expected.to_dict()
    assert empty_controls.to_dict() == expected.to_dict()


def test_supplied_controls_drive_live_and_frozen_compare_without_live_reads(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    library = home / ".agents" / "skills" / "deploy"
    make_skill(library, "deploy", "Shared deploy.")
    symlink(library, home / ".claude" / "skills" / "deploy")
    registry = load_registry()
    index = discover(home, home, registry)
    frozen_index = FrozenDiscoveryIndex(
        home=str(home),
        cwd=str(home),
        entries=tuple(index.entries),
        unreadable_roots=(),
    )
    controls = {
        "claude": ResolvedAgentControls(agent_id="claude", disabled_names=frozenset({"deploy"})),
        "codex": ResolvedAgentControls(agent_id="codex"),
    }

    def forbid(*args: object, **kwargs: object) -> object:
        raise AssertionError("supplied controls must not consult live configuration")

    monkeypatch.setattr(compare_module, "resolve_agent_controls", forbid)
    monkeypatch.setattr("skill_lens.core.resolver.resolve_agent_controls", forbid)

    live_report = build_compare_report(
        "claude", "codex", home, home, index=index, registry=registry, controls=controls
    )
    frozen_report = build_compare_report(
        "claude", "codex", home, home, index=frozen_index, registry=registry, controls=controls
    )
    assert live_report.to_dict() == frozen_report.to_dict()
    entry = _entry(live_report, "deploy")
    assert entry.relation is CompareRelation.ONLY_B
    assert entry.path_a is None and entry.canonical_a is None
    assert entry.path_b == str(home / ".agents" / "skills" / "deploy")
    assert any("claude (DISABLED)" in note for note in live_report.notes)


@pytest.mark.parametrize("mode", ["malformed", "unreadable"])
def test_control_warnings_surface_once_per_agent_without_contents(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    home = mock_home.resolve()
    for name in ("one", "two"):
        make_skill(home / ".claude" / "skills" / name, name, f"Claude {name}.")
        make_skill(home / ".codex" / "skills" / name, name, f"Codex {name}.")
    claude_settings = home / ".claude" / "settings.json"
    codex_config = home / ".codex" / "config.toml"
    secrets = ("CLAUDE_SECRET_CONTENT", "CODEX_SECRET_CONTENT")
    if mode == "malformed":
        write_text(
            claude_settings,
            '{"skillOverrides": {"one": false}, "secret": "CLAUDE_SECRET_CONTENT"',
        )
        write_text(codex_config, '[[skills.config]\npath = "CODEX_SECRET_CONTENT"\n')
    else:
        write_text(claude_settings, '{"secret": "CLAUDE_SECRET_CONTENT"}')
        write_text(codex_config, 'secret = "CODEX_SECRET_CONTENT"\n')
        original_read_bytes = Path.read_bytes
        original_open = Path.open

        def read_bytes(self: Path) -> bytes:
            if self in (claude_settings, codex_config):
                raise PermissionError("denied")
            return original_read_bytes(self)

        def open_file(self: Path, *args: Any, **kwargs: Any) -> Any:
            if self in (claude_settings, codex_config):
                raise PermissionError("denied")
            return original_open(self, *args, **kwargs)

        monkeypatch.setattr(Path, "read_bytes", read_bytes)
        monkeypatch.setattr(Path, "open", open_file)

    registry = load_registry()
    index = discover(home, home, registry)
    report = build_compare_report("claude", "codex", home, home, index=index, registry=registry)
    warnings = [note for note in report.notes if "configuration warning" in note]
    assert len(warnings) == 2
    assert sum("Claude Code (claude)" in note for note in warnings) == 1
    assert sum("OpenAI Codex (codex)" in note for note in warnings) == 1
    claude_warning = next(note for note in warnings if "Claude Code (claude)" in note)
    codex_warning = next(note for note in warnings if "OpenAI Codex (codex)" in note)
    if mode == "malformed":
        assert "Malformed user settings" in claude_warning
        assert "Malformed codex config" in codex_warning
    else:
        assert "Unreadable user settings" in claude_warning
        assert "Unreadable codex config" in codex_warning
    haystack = "\n".join(report.notes) + dumps(report.to_dict()) + _render_text(report)
    assert str(home) not in "\n".join(report.notes)
    for secret in secrets:
        assert secret not in haystack

    snapshot = capture_session(generation=1, home=home, cwd=home, registry=registry)
    frozen_report = snapshot_compare(snapshot, "claude", "codex")
    assert frozen_report.to_dict() == report.to_dict()
    assert str(home) not in "\n".join(frozen_report.notes)


# --- CLI JSON and notes-only rendering --------------------------------------


def test_cli_json_effective_compare_reverses_cleanly_and_keeps_keys(mock_home: Path) -> None:
    home = mock_home.resolve()
    project = _build_personal_vs_project(home)
    forward = runner.invoke(
        app,
        [
            "compare",
            "--agent",
            "claude",
            "--agent",
            "codex",
            "--sandbox",
            str(home),
            "--cwd",
            str(project),
            "--json",
        ],
    )
    assert forward.exit_code == 0, forward.stdout + forward.stderr
    payload = json.loads(forward.stdout)
    assert set(payload) == {
        "agent_a",
        "agent_b",
        "agent_a_name",
        "agent_b_name",
        "home",
        "cwd",
        "entries",
        "notes",
    }
    assert set(payload["entries"][0]) == {
        "name",
        "relation",
        "path_a",
        "path_b",
        "canonical_a",
        "canonical_b",
    }
    assert payload["entries"][0]["name"] == "deploy"
    assert payload["entries"][0]["relation"] == "diverged"
    assert "Claude personal" not in payload["entries"][0]["path_a"]
    assert payload["entries"][0]["path_a"] == str(home / ".claude" / "skills" / "deploy")
    assert payload["entries"][0]["path_b"] == str(project / ".agents" / "skills" / "deploy")
    assert payload["notes"] == [
        "names where claude and codex read different copies: 'deploy'. "
        "Run 'skill-lens diff <name>' to see the text differences."
    ]

    backward = runner.invoke(
        app,
        [
            "compare",
            "--agent",
            "codex",
            "--agent",
            "claude",
            "--sandbox",
            str(home),
            "--cwd",
            str(project),
            "--json",
        ],
    )
    assert backward.exit_code == 0
    back_payload = json.loads(backward.stdout)
    assert back_payload["entries"][0]["path_a"] == payload["entries"][0]["path_b"]
    assert back_payload["entries"][0]["path_b"] == payload["entries"][0]["path_a"]
    assert back_payload["entries"][0]["relation"] == "diverged"


def test_cli_json_and_human_notes_only_report_do_not_claim_nothing_installed(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    library = home / ".claude" / "skills" / "deploy"
    make_skill(library, "deploy", "Disabled everywhere.")
    symlink(library, home / ".agents" / "skills" / "deploy")
    _claude_settings(home, '{"skillOverrides": {"deploy": false}}')
    _codex_disable(home, home / ".agents" / "skills" / "deploy" / "SKILL.md")

    json_result = runner.invoke(
        app,
        [
            "compare",
            "--agent",
            "claude",
            "--agent",
            "codex",
            "--sandbox",
            str(home),
            "--json",
        ],
    )
    assert json_result.exit_code == 0
    payload = json.loads(json_result.stdout)
    assert payload["entries"] == []
    assert len(payload["notes"]) == 1
    assert "claude (DISABLED)" in payload["notes"][0]
    assert "codex (DISABLED)" in payload["notes"][0]

    human = runner.invoke(
        app,
        ["compare", "--agent", "claude", "--agent", "codex", "--sandbox", str(home)],
    )
    assert human.exit_code == 0
    assert "claude (DISABLED)" in human.stdout
    assert "skill-lens why <name> --agent claude" in human.stdout
    assert "skill-lens why <name> --agent codex" in human.stdout
    assert "skill-lens why deploy" not in human.stdout
    assert COMPARE_EMPTY_TEXT not in human.stdout

    empty_home = home / "empty"
    empty_home.mkdir()
    paths.set_sandbox(empty_home)
    try:
        empty = runner.invoke(
            app,
            ["compare", "--agent", "claude", "--agent", "codex", "--sandbox", str(empty_home)],
        )
    finally:
        paths.set_sandbox(home)
    assert empty.exit_code == 0
    assert COMPARE_EMPTY_TEXT in empty.stdout


def test_untrusted_skill_names_render_literally_in_generated_notes(mock_home: Path) -> None:
    home = mock_home.resolve()
    hostile = "deploy[bold]x[/bold]"
    write_skill(
        home / ".claude" / "skills" / "deploy",
        '---\nname: "deploy[bold]x[/bold]"\ndescription: Hostile name.\n---\n# Body\n',
    )
    symlink(home / ".claude" / "skills" / "deploy", home / ".agents" / "skills" / "deploy")
    _claude_settings(home, '{"skillOverrides": {"deploy[bold]x[/bold]": false}}')
    _codex_disable(home, home / ".agents" / "skills" / "deploy" / "SKILL.md")

    report = build_compare_report("claude", "codex", home, home)
    assert report.entries == ()
    hostile_notes = [note for note in report.notes if hostile in note]
    assert len(hostile_notes) == 1
    rendered = _render_text(report)
    assert hostile in rendered
    assert "skill-lens why <name> --agent claude" in rendered
    assert f"skill-lens why {hostile}" not in rendered
    assert "skill-lens why deploy" not in rendered
    assert "\x1b" not in rendered


# --- Sandbox configuration ceiling ------------------------------------------


@pytest.mark.parametrize("marker_above", [False, True])
def test_sandbox_ceiling_never_reads_parent_claude_override(
    mock_home: Path, marker_above: bool
) -> None:
    home = mock_home.resolve()
    parent = home.parent
    parent_settings = write_text(
        parent / ".claude" / "settings.json",
        '{"skillOverrides": {"deploy": false}}',
    )
    if marker_above:
        (parent / ".git").mkdir(exist_ok=True)
    project = home / "project"
    project.mkdir()
    deploy = home / ".claude" / "skills" / "deploy"
    make_skill(deploy, "deploy", "Sandbox deploy.")
    registry = load_registry()
    claude = registry["claude"]

    controlled = resolve_agent_controls(claude, home, project)
    assert controlled.disabled_names == frozenset()
    collected = collect_agent_config_paths(claude, home, project)
    assert parent_settings not in collected
    assert project / ".claude" / "settings.json" in collected

    index = discover(home, project, registry)
    why = resolve_skill("deploy", "claude", project, home, index=index, registry=registry)
    assert why.headline is HeadlineState.ACTIVE
    report = build_compare_report("claude", "codex", home, project, index=index, registry=registry)
    entry = _entry(report, "deploy")
    assert entry.relation is CompareRelation.ONLY_A
    assert entry.path_a == str(deploy)

    model = run_report(cwd=project, compare_agents=("claude", "codex"))
    assert model.compare is not None
    embedded = _entry(model.compare, "deploy")
    assert embedded.relation is CompareRelation.ONLY_A
    assert all(str(parent_settings) not in note for note in model.compare.notes)

    snapshot = capture_session(generation=1, home=home, cwd=project, registry=registry)
    assert str(parent_settings) not in snapshot.config_inputs
    assert snapshot.resolved_controls["claude"].disabled_names == frozenset()
    assert snapshot_compare(snapshot, "claude", "codex").to_dict() == report.to_dict()

    result = runner.invoke(
        app,
        [
            "compare",
            "--agent",
            "claude",
            "--agent",
            "codex",
            "--sandbox",
            str(home),
            "--cwd",
            str(project),
            "--json",
        ],
    )
    assert result.exit_code == 0, result.stdout + result.stderr
    payload = json.loads(result.stdout)
    payload_entry = next(item for item in payload["entries"] if item["name"] == "deploy")
    assert payload_entry["relation"] == "only_a"


def test_sandbox_ceiling_stops_at_nearer_in_sandbox_project_marker(mock_home: Path) -> None:
    home = mock_home.resolve()
    workspace = home / "workspace"
    project = workspace / "project"
    (project / ".git").mkdir(parents=True)
    make_skill(home / ".claude" / "skills" / "deploy", "deploy", "Sandbox deploy.")
    make_skill(home / ".claude" / "skills" / "near", "near", "Claude near.")
    make_skill(home / ".agents" / "skills" / "near", "near", "Codex near.")
    intermediate = write_text(
        workspace / ".claude" / "settings.json",
        '{"skillOverrides": {"deploy": false}}',
    )
    nearer = write_text(
        project / ".claude" / "settings.json",
        '{"skillOverrides": {"near": false}}',
    )

    registry = load_registry()
    claude = registry["claude"]
    controlled = resolve_agent_controls(claude, home, project)
    assert controlled.disabled_names == frozenset({"near"})
    collected = collect_agent_config_paths(claude, home, project)
    assert intermediate not in collected
    assert nearer in collected

    index = discover(home, project, registry)
    report = build_compare_report("claude", "codex", home, project, index=index, registry=registry)
    by_name = {entry.name: entry for entry in report.entries}
    assert by_name["deploy"].relation is CompareRelation.ONLY_A
    assert by_name["deploy"].path_a == str(home / ".claude" / "skills" / "deploy")
    assert by_name["near"].relation is CompareRelation.ONLY_B
    assert by_name["near"].path_b == str(home / ".agents" / "skills" / "near")
    assert any("claude (DISABLED)" in note and "near" in note for note in report.notes)

    snapshot = capture_session(generation=1, home=home, cwd=project, registry=registry)
    assert str(intermediate) not in snapshot.config_inputs
    assert str(nearer) in snapshot.config_inputs
    assert snapshot.resolved_controls["claude"].disabled_names == frozenset({"near"})
    assert snapshot_compare(snapshot, "claude", "codex").to_dict() == report.to_dict()


def test_opencode_keeps_existing_sandbox_config_rule(mock_home: Path) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    opencode = load_registry()["opencode"]
    collected = collect_agent_config_paths(opencode, home, project)
    # OpenCode's existing rule keeps its ancestor chain rooted at the sandbox
    # root rather than narrowing to the project marker.
    assert home / "opencode.json" in collected
    assert project / "opencode.json" in collected
    assert home.parent / "opencode.json" not in collected


@pytest.mark.parametrize("relative_cwd", [Path("."), Path("project")])
def test_relative_cwd_direct_and_embedded_compare_use_discovery_location(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch, relative_cwd: Path
) -> None:
    home = mock_home.resolve()
    (home / "project").mkdir()
    make_skill(home / ".claude" / "skills" / "deploy", "deploy", "Claude deploy.")
    outside = home.parent / "outside_process"
    (outside / ".git").mkdir(parents=True)
    outside_settings = write_text(
        outside / ".claude" / "settings.json",
        '{"skillOverrides": {"deploy": false}}',
    )
    monkeypatch.chdir(outside)
    _forbid_reads(monkeypatch, outside_settings)

    direct = build_compare_report("claude", "codex", home, relative_cwd)
    direct_entry = _entry(direct, "deploy")
    assert direct_entry.relation is CompareRelation.ONLY_A
    assert direct_entry.path_a == str(home / ".claude" / "skills" / "deploy")
    assert not any("configuration warning" in note for note in direct.notes)

    embedded = build_report(home, relative_cwd, compare_agents=("claude", "codex"))
    assert embedded.compare is not None
    assert embedded.compare.to_dict() == direct.to_dict()
    embedded_entry = _entry(embedded.compare, "deploy")
    assert embedded_entry.relation is CompareRelation.ONLY_A
    assert embedded_entry.path_a == str(home / ".claude" / "skills" / "deploy")


def test_sandbox_outside_alias_uses_actual_in_sandbox_ancestors_and_forbids_outside_reads(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    project.mkdir()
    for name in ("deploy", "near"):
        library = home / ".agents" / "skills" / name
        make_skill(library, name, f"Shared {name} library.")
        symlink(library, home / ".claude" / "skills" / name)
    project_settings = write_text(
        project / ".claude" / "settings.json",
        '{"skillOverrides": {"deploy": false}}',
    )
    outside = home.parent / "outside_alias_root"
    outside.mkdir()
    outside_settings = write_text(
        outside / ".claude" / "settings.json",
        '{"skillOverrides": {"near": false}}',
    )
    (outside / ".git").mkdir()
    alias = outside / "linked_project"
    symlink(project, alias)
    _forbid_reads(monkeypatch, outside_settings)

    registry = load_registry()
    claude = registry["claude"]
    controlled = resolve_agent_controls(claude, home, alias)
    assert controlled.disabled_names == frozenset({"deploy"})
    collected = collect_agent_config_paths(claude, home, alias)
    assert project_settings in collected
    assert outside_settings not in collected
    assert all(_is_within(path, home) for path in collected)

    opencode_paths = collect_agent_config_paths(registry["opencode"], home, alias)
    assert project / "opencode.json" in opencode_paths
    assert all(_is_within(path, home) for path in opencode_paths)

    report = build_compare_report("claude", "codex", home, alias, registry=registry)
    by_name = {entry.name: entry for entry in report.entries}
    assert by_name["deploy"].relation is CompareRelation.ONLY_B
    assert by_name["deploy"].path_a is None
    assert by_name["near"].relation is CompareRelation.SHARED
    assert any("claude (DISABLED)" in note and "deploy" in note for note in report.notes)

    snapshot = capture_session(generation=1, home=home, cwd=alias, registry=registry)
    assert str(outside_settings) not in snapshot.config_inputs
    assert all(_is_within(Path(key), home) for key in snapshot.config_inputs)
    assert snapshot.resolved_controls["claude"].disabled_names == frozenset({"deploy"})
    frozen = snapshot_compare(snapshot, "claude", "codex")
    assert frozen.entries == report.entries
    assert frozen.notes == report.notes


@pytest.mark.parametrize("outbound_alias", [False, True])
def test_sandbox_noncontained_cwd_skips_project_ancestors_and_keeps_user_settings(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch, outbound_alias: bool
) -> None:
    home = mock_home.resolve()
    make_skill(home / ".claude" / "skills" / "deploy", "deploy", "Personal deploy.")
    make_skill(
        home / ".claude" / "skills" / "personal-off",
        "personal-off",
        "Disabled personal skill.",
    )
    user_settings = _claude_settings(home, '{"skillOverrides": {"personal-off": false}}')
    outside = home.parent / "outside_noncontained"
    outside.mkdir()
    (outside / ".git").mkdir()
    outside_settings = write_text(
        outside / ".claude" / "settings.json",
        '{"skillOverrides": {"deploy": false}}',
    )
    if outbound_alias:
        cwd = home / "link"
        symlink(outside, cwd)
    else:
        cwd = outside
    _forbid_reads(monkeypatch, outside_settings)

    registry = load_registry()
    claude = registry["claude"]
    controlled = resolve_agent_controls(claude, home, cwd)
    assert controlled.disabled_names == frozenset({"personal-off"})
    collected = collect_agent_config_paths(claude, home, cwd)
    assert user_settings in collected
    assert outside_settings not in collected
    assert all(_is_within(path, home) for path in collected)

    opencode_paths = collect_agent_config_paths(registry["opencode"], home, cwd)
    assert all(_is_within(path, home) for path in opencode_paths)

    report = build_compare_report("claude", "codex", home, cwd, registry=registry)
    by_name = {entry.name: entry for entry in report.entries}
    assert by_name["deploy"].relation is CompareRelation.ONLY_A
    assert by_name["deploy"].path_a == str(home / ".claude" / "skills" / "deploy")
    assert "personal-off" not in by_name
    assert any("claude (DISABLED)" in note and "personal-off" in note for note in report.notes)
    assert not any("'deploy'" in note for note in report.notes)

    snapshot = capture_session(generation=1, home=home, cwd=cwd, registry=registry)
    assert str(outside_settings) not in snapshot.config_inputs
    assert all(_is_within(Path(key), home) for key in snapshot.config_inputs)
    assert snapshot.resolved_controls["claude"].disabled_names == frozenset({"personal-off"})
    frozen = snapshot_compare(snapshot, "claude", "codex")
    assert frozen.entries == report.entries
    assert frozen.notes == report.notes


def test_unsandboxed_config_ancestor_policy_unchanged(mock_home: Path) -> None:
    home = mock_home.resolve()
    make_skill(home / ".claude" / "skills" / "deploy", "deploy", "Personal deploy.")
    outside = home.parent / "outside_unsandboxed"
    outside.mkdir()
    outside_settings = write_text(
        outside / ".claude" / "settings.json",
        '{"skillOverrides": {"deploy": false}}',
    )
    registry = load_registry()
    claude = registry["claude"]
    paths.set_sandbox(None)
    try:
        collected = collect_agent_config_paths(claude, home, outside)
        assert outside_settings in collected
        controlled = resolve_agent_controls(claude, home, outside)
        assert controlled.disabled_names == frozenset({"deploy"})
    finally:
        paths.set_sandbox(home)
