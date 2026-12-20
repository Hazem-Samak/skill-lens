"""Compare uses each agent's effective resolution, controls and captured state (#31)."""

from __future__ import annotations

import json
from collections.abc import Iterator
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
from skill_lens.core.discovery import DiscoveryIndex, discover
from skill_lens.core.report import build_report, run_report
from skill_lens.core.resolver import resolve_skill
from skill_lens.core.snapshot import capture_session, snapshot_compare
from skill_lens.core.snapshot_models import FrozenDiscoveryIndex
from skill_lens.models import dumps
from skill_lens.models.compare import CompareEntry, CompareReport
from skill_lens.models.enums import CompareRelation, HeadlineState
from skill_lens.presentation import markdown_text
from skill_lens.registry.loader import load_registry
from skill_lens.render import render_compare
from tests.fixtures.builders import make_skill, symlink, write_text
from tests.fixtures.oshelpers import deny_read, restore_read, toml_text


def _entry(report: CompareReport, name: str) -> Any:
    return next(entry for entry in report.entries if entry.name == name)


def test_compare_uses_effective_winners_disabled_and_cli(mock_home: Path) -> None:
    home = mock_home.resolve()
    paths.set_sandbox(home)
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    personal = home / ".claude" / "skills" / "shared"
    project_copy = project / ".claude" / "skills" / "shared"
    codex_link = home / ".codex" / "skills" / "shared"
    make_skill(personal, "shared", "Personal.", body="personal body\n")
    make_skill(project_copy, "shared", "Project.", body="project body\n")
    symlink(project_copy, codex_link)
    registry = load_registry()
    why_claude = resolve_skill("shared", "claude", project, home, registry=registry)
    assert why_claude.headline is HeadlineState.ACTIVE
    active_claude = next(c for c in why_claude.candidates if c.state is HeadlineState.ACTIVE)
    assert active_claude.installation.entrypoint_path == str(personal)
    why_codex = resolve_skill("shared", "codex", project, home, registry=registry)
    assert why_codex.headline is HeadlineState.ACTIVE
    active_codex = next(c for c in why_codex.candidates if c.state is HeadlineState.ACTIVE)
    assert active_codex.installation.entrypoint_path == str(codex_link)

    report = build_compare_report("claude", "codex", home, project, registry=registry)
    entry = _entry(report, "shared")
    assert entry.relation is CompareRelation.DIVERGED
    assert entry.path_a == str(personal)
    assert entry.canonical_a == str(personal.resolve())
    assert entry.path_b == str(codex_link)
    assert entry.canonical_b == str(project_copy.resolve())
    assert report.counts_by_relation()["diverged"] == 1
    assert any("skill-lens diff" in note for note in report.notes)

    reversed_report = build_compare_report("codex", "claude", home, project, registry=registry)
    reverse = _entry(reversed_report, "shared")
    assert reverse.relation is CompareRelation.DIVERGED
    assert reverse.path_a == entry.path_b
    assert reverse.path_b == entry.path_a
    assert reverse.canonical_a == entry.canonical_b
    assert reverse.canonical_b == entry.canonical_a

    runner = CliRunner()
    cli_result = runner.invoke(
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
    assert cli_result.exit_code == 0
    payload = json.loads(cli_result.stdout)
    assert payload == report.to_dict()

    settings = home / ".claude" / "settings.json"
    write_text(settings, '{"skillOverrides":{"shared":"off"}}')
    disabled_why = resolve_skill("shared", "claude", project, home, registry=registry)
    assert disabled_why.headline is HeadlineState.DISABLED
    disabled_report = build_compare_report("claude", "codex", home, project, registry=registry)
    disabled = _entry(disabled_report, "shared")
    assert disabled.relation is CompareRelation.ONLY_B
    assert disabled.path_a is None and disabled.canonical_a is None
    assert disabled.path_b == str(codex_link)
    assert disabled.canonical_b == str(project_copy.resolve())
    assert any(
        "DISABLED" in note and "claude" in note and "why" in note for note in disabled_report.notes
    )
    assert disabled_report.counts_by_relation()["only_b"] == 1


def test_compare_disabled_alternative_both_disabled_invalid_and_coexist(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    paths.set_sandbox(home)
    registry = load_registry()
    # Disabled contender must not mask another active Codex copy.
    claude_copy = home / ".claude" / "skills" / "alt"
    codex_disabled = home / ".codex" / "skills" / "alt"
    codex_enabled = home / ".agents" / "skills" / "alt"
    text = "---\nname: alt\ndescription: Same.\n---\nsame body\n"
    for directory in (claude_copy, codex_disabled, codex_enabled):
        directory.mkdir(parents=True)
        (directory / "SKILL.md").write_text(text, encoding="utf-8")
    config = home / ".codex" / "config.toml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(
        f'[[skills.config]]\npath = "{toml_text((codex_disabled / "SKILL.md").resolve())}"\n'
        "enabled = false\n",
        encoding="utf-8",
    )
    report = build_compare_report("claude", "codex", home, home, registry=registry)
    alt = _entry(report, "alt")
    assert alt.relation is CompareRelation.SHARED
    assert alt.path_b == str(codex_enabled)
    assert alt.canonical_b == str(codex_enabled.resolve())

    # Both sides disabled -> omitted row with explanatory notes.
    write_text(home / ".claude" / "settings.json", '{"skillOverrides":{"alt":"off"}}')
    config.write_text(
        "".join(
            f'[[skills.config]]\npath = "{toml_text((directory / "SKILL.md").resolve())}"\n'
            "enabled = false\n"
            for directory in (codex_disabled, codex_enabled)
        ),
        encoding="utf-8",
    )
    both = build_compare_report("claude", "codex", home, home, registry=registry)
    assert not any(entry.name == "alt" for entry in both.entries)
    notes = "\n".join(both.notes)
    assert "claude" in notes and "codex" in notes and "disabled" in notes.lower()
    assert "why" in notes

    # Invalid copy is excluded on its side; one active side remains only_b.
    write_text(home / ".claude" / "settings.json", '{"skillOverrides":{}}')
    config.unlink()
    invalid = home / ".claude" / "skills" / "invalid-copy"
    invalid.mkdir(parents=True)
    (invalid / "SKILL.md").write_text("---\nname: [bad\n---\n", encoding="utf-8")
    valid = home / ".codex" / "skills" / "invalid-copy"
    make_skill(valid, "invalid-copy", "Valid.")
    invalid_report = build_compare_report("claude", "codex", home, home, registry=registry)
    row = _entry(invalid_report, "invalid-copy")
    assert row.relation is CompareRelation.ONLY_B
    assert row.path_a is None and row.canonical_a is None
    assert row.path_b is not None and Path(row.path_b) == valid
    assert any("invalid" in note.lower() and "claude" in note for note in invalid_report.notes)

    # Codex merge policy coexists even though one candidate says ACTIVE.
    coex_a = home / ".codex" / "skills" / "coexist"
    coex_b = home / ".agents" / "skills" / "coexist"
    make_skill(coex_a, "coexist", "Coexist A.", body="a\n")
    make_skill(coex_b, "coexist", "Coexist B.", body="b\n")
    claude_coex = home / ".claude" / "skills" / "coexist"
    make_skill(claude_coex, "coexist", "Claude.", body="c\n")
    why = resolve_skill("coexist", "codex", home, home, registry=registry)
    assert why.headline is HeadlineState.COEXISTS
    assert {cand.state for cand in why.candidates} >= {
        HeadlineState.ACTIVE,
        HeadlineState.COEXISTS,
    }
    coexist_report = build_compare_report("claude", "codex", home, home, registry=registry)
    assert not any(entry.name == "coexist" for entry in coexist_report.entries)
    coexist_notes = "\n".join(coexist_report.notes)
    assert "codex" in coexist_notes and "coexist" in coexist_notes and "COEXISTS" in coexist_notes
    assert "why" in coexist_notes


def test_compare_ambiguous_omitted_and_notes_only_rendering(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    paths.set_sandbox(home)
    for root, desc in (
        (".config/opencode/skills/dup", "Native dup."),
        (".agents/skills/dup", "Shared dup."),
    ):
        make_skill(home / root, "dup", desc)
    base = resolve_skill("dup", "opencode", home, home)
    ambiguous = replace(
        base,
        headline=HeadlineState.AMBIGUOUS,
        candidates=tuple(
            replace(candidate, state=HeadlineState.AMBIGUOUS) for candidate in base.candidates
        ),
    )
    original = compare_module.resolve_skill

    def patched(name: str, agent_id: str, *args: Any, **kwargs: Any) -> Any:
        if agent_id == "opencode" and name == "dup":
            return ambiguous
        return original(name, agent_id, *args, **kwargs)

    monkeypatch.setattr(compare_module, "resolve_skill", patched)
    report = build_compare_report("opencode", "pi", home, home)
    assert all(entry.name != "dup" for entry in report.entries)
    assert report.counts_by_relation() == {
        "shared": 0,
        "diverged": 0,
        "only_a": 0,
        "only_b": 0,
    }
    assert any(
        "opencode" in note and "dup" in note and "ambiguous" in note.lower() and "why" in note
        for note in report.notes
    )
    console = Console(record=True, width=100, no_color=True, force_terminal=False)
    render_compare(report, console)
    rendered = console.export_text()
    assert "Neither agent has any skills installed." not in rendered
    assert "Note:" in rendered and "ambiguous" in rendered.lower()
    # True empty comparison still prints the legacy empty message.
    empty_home = home / "empty"
    empty_home.mkdir()
    paths.set_sandbox(empty_home)
    empty = build_compare_report("claude", "codex", empty_home, empty_home)
    assert empty.entries == () and empty.notes == ()
    empty_console = Console(record=True, width=100, no_color=True, force_terminal=False)
    render_compare(empty, empty_console)
    assert "Neither agent has any skills installed." in empty_console.export_text()
    # Markup-like untrusted names and notes stay literal in notes-only output.
    malicious = CompareReport(
        agent_a="claude",
        agent_b="codex",
        agent_a_name="Claude",
        agent_b_name="Codex",
        home=str(home),
        cwd=str(home),
        entries=(),
        notes=("bad [bold red]name[/] </script>",),
    )
    malicious_console = Console(record=True, width=100, no_color=True, force_terminal=False)
    render_compare(malicious, malicious_console)
    malicious_text = malicious_console.export_text()
    assert "bad [bold red]name[/] </script>" in malicious_text
    assert "Neither agent has any skills installed." not in malicious_text


def test_compare_aliases_pi_standalone_and_unverifiable_same_path(mock_home: Path) -> None:
    home = mock_home.resolve()
    paths.set_sandbox(home)
    # Hybrid Claude alias and declared names both appear; Codex frontmatter-only
    # identity gets no synthetic folder-name row.
    claude_skill = home / ".claude" / "skills" / "folder-alias"
    make_skill(claude_skill, "declared-name", "Claude hybrid.")
    codex_only = home / ".codex" / "skills" / "codex-folder"
    make_skill(codex_only, "codex-declared", "Codex only.")
    report = build_compare_report("claude", "codex", home, home)
    names = {entry.name for entry in report.entries}
    assert "folder-alias" in names and "declared-name" in names
    assert "codex-declared" in names
    assert "codex-folder" not in names

    # Pi standalone declared name is the compare row; stem remains diff/scan name.
    pi_file = home / ".pi" / "agent" / "skills" / "standalone.md"
    write_text(
        pi_file,
        "---\nname: standalone_skill\ndescription: Standalone.\n---\nbody\n",
    )
    pi_report = build_compare_report("pi", "claude", home, home)
    assert "standalone_skill" in {entry.name for entry in pi_report.entries}
    assert "standalone" not in {entry.name for entry in pi_report.entries}

    # Incomplete traversal at one shared canonical copy is conservative diverged.
    shared = home / ".claude" / "skills" / "unverifiable"
    make_skill(shared, "unverifiable", "Unverifiable.", body="body\n")
    assets = shared / "assets"
    assets.mkdir()
    (assets / "data.txt").write_text("data\n", encoding="utf-8")
    symlink(shared, home / ".codex" / "skills" / "unverifiable")
    deny_read(assets)
    try:
        index = discover(home, home, load_registry())
        incomplete = build_compare_report(
            "claude", "codex", home, home, index=index, registry=load_registry()
        )
    finally:
        restore_read(assets, 0o755)
    entry = _entry(incomplete, "unverifiable")
    assert entry.relation is CompareRelation.DIVERGED
    assert entry.canonical_a == entry.canonical_b == str(shared.resolve())
    assert any(
        "share a canonical copy" in note and "unreadable or unverifiable" in note
        for note in incomplete.notes
    )
    assert not any("skill-lens diff" in note for note in incomplete.notes)


def test_compare_controls_calls_sandbox_frozen_legacy_and_malformed(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    paths.set_sandbox(home)
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    skill = project / ".claude" / "skills" / "one"
    make_skill(skill, "one", "One.")
    make_skill(home / ".codex" / "skills" / "one", "one", "Codex one.")
    registry = load_registry()

    calls: list[tuple[str, str]] = []
    original_resolve = compare_module.resolve_skill

    def tracking_resolve(name: str, agent_id: str, *args: Any, **kwargs: Any) -> Any:
        calls.append((name, agent_id))
        return original_resolve(name, agent_id, *args, **kwargs)

    control_calls = 0
    original_controls = compare_module.resolve_agent_controls

    def tracking_controls(agent: Any, home_arg: Path, cwd_arg: Path) -> Any:
        nonlocal control_calls
        control_calls += 1
        return original_controls(agent, home_arg, cwd_arg)

    monkeypatch.setattr(compare_module, "resolve_skill", tracking_resolve)
    monkeypatch.setattr(compare_module, "resolve_agent_controls", tracking_controls)
    build_compare_report("claude", "codex", home, project, registry=registry)
    assert control_calls == 2
    assert len(calls) == len(set(calls))
    assert all(calls.count(pair) == 1 for pair in calls)

    # Parent settings above an explicit sandbox are never read.
    root = (home / "sandbox").resolve()
    inner_project = root / "repo"
    (inner_project / ".git").mkdir(parents=True)
    nested = inner_project / "sub"
    nested.mkdir()
    make_skill(nested / ".claude" / "skills" / "scoped", "scoped", "Scoped.")
    make_skill(root / ".codex" / "skills" / "scoped", "scoped", "Scoped B.", body="b\n")
    parent_config = home / ".claude" / "settings.json"
    parent_config.parent.mkdir(parents=True, exist_ok=True)
    parent_config.write_text('{"skillOverrides":{"scoped":"off"}}', encoding="utf-8")
    paths.set_sandbox(root)
    reads: list[Path] = []
    original_read = Path.read_bytes

    def guarded_read(self: Path) -> bytes:
        if not self.is_relative_to(root):
            raise AssertionError(f"read outside sandbox: {self}")
        reads.append(self)
        return original_read(self)

    monkeypatch.setattr(Path, "read_bytes", guarded_read)
    try:
        inside = build_compare_report("claude", "codex", root, nested, registry=registry)
        scoped = _entry(inside, "scoped")
        assert scoped.relation is not CompareRelation.ONLY_B
        assert parent_config not in reads
        # In-project control inside the allowed tree still applies.
        project_cfg = inner_project / ".claude" / "settings.json"
        project_cfg.parent.mkdir(parents=True)
        project_cfg.write_text('{"skillOverrides":{"scoped":"off"}}', encoding="utf-8")
        disabled_inside = build_compare_report("claude", "codex", root, nested, registry=registry)
        assert _entry(disabled_inside, "scoped").relation is CompareRelation.ONLY_B
        assert project_cfg in reads
    finally:
        paths.set_sandbox(home)
        monkeypatch.setattr(Path, "read_bytes", original_read)

    # Malformed controls surface once per agent without leaking file contents.
    secret = "SYNTHETIC_SECRET_CONFIG_31"
    settings = home / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(f'{{"secret":"{secret}"', encoding="utf-8")
    malformed = build_compare_report("claude", "codex", home, project, registry=registry)
    control_notes = [note for note in malformed.notes if "Configuration errors" in note]
    assert len(control_notes) == 1
    assert "Malformed user settings" in control_notes[0]
    assert secret not in dumps(malformed.to_dict())
    settings.unlink()

    # Captured controls, legacy fallback, bare frozen neutral and offline frozen.
    write_text(settings, '{"skillOverrides":{"scoped":"off","one":"off"}}')
    # Give the captured snapshot a matching scoped project copy for parity.
    paths.set_sandbox(home)
    snapshot = capture_session(generation=1, home=home, cwd=project, registry=registry)
    captured = snapshot_compare(snapshot, "claude", "codex")
    assert _entry(captured, "one").relation is CompareRelation.ONLY_B
    legacy = replace(snapshot, resolved_controls={})
    legacy_report = snapshot_compare(legacy, "claude", "codex")
    assert legacy_report.to_dict() == captured.to_dict()

    frozen = FrozenDiscoveryIndex(
        home=snapshot.index.home,
        cwd=snapshot.index.cwd,
        entries=snapshot.index.entries,
        unreadable_roots=snapshot.index.unreadable_roots,
    )
    forbidden = AssertionError("frozen compare must not read disk")

    def blocked_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        raise forbidden

    def blocked_read(self: Path) -> bytes:
        raise forbidden

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(Path, "open", blocked_open)
        mp.setattr(Path, "read_bytes", blocked_read)
        mp.setattr(
            compare_module,
            "resolve_agent_controls",
            lambda *a, **k: (_ for _ in ()).throw(forbidden),
        )
        frozen_captured = build_compare_report(
            "claude",
            "codex",
            home,
            project,
            index=frozen,
            registry=registry,
            controls=snapshot.resolved_controls,
            disabled_overrides=snapshot.disabled_overrides,
            display_paths=snapshot.display_paths,
        )
        assert frozen_captured.to_dict() == captured.to_dict()
        bare = build_compare_report(
            "claude", "codex", home, project, index=frozen, registry=registry
        )
        assert _entry(bare, "one").relation is not CompareRelation.ONLY_B
        assert _entry(bare, "one").path_a is not None

    # One live discovery pass serves the combined report and compare resolution.
    combined = run_report(cwd=project, compare_agents=("claude", "codex"))
    assert combined.compare is not None
    assert (
        combined.compare.to_dict()
        == build_compare_report("claude", "codex", home, project, registry=registry).to_dict()
    )


def test_compare_respects_nearest_git_boundary_over_parent_claude_config(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    paths.set_sandbox(home)
    registry = load_registry()
    project = home / "a" / "b"
    (project / ".git").mkdir(parents=True)
    personal = home / ".claude" / "skills" / "deploy"
    make_skill(personal, "deploy", "Personal deploy.", body="personal body\n")
    codex_link = home / ".codex" / "skills" / "deploy"
    symlink(personal, codex_link)
    write_text(home / "a" / ".claude" / "settings.json", '{"skillOverrides":{"deploy":"off"}}')
    write_text(
        home / "a" / ".claude" / "settings.local.json",
        '{"skillOverrides":{"deploy":"off"}}',
    )

    for agent_id, expected in (("claude", personal), ("codex", codex_link)):
        why = resolve_skill("deploy", agent_id, project, home, registry=registry)
        assert why.headline is HeadlineState.ACTIVE
        active = next(
            candidate for candidate in why.candidates if candidate.state is HeadlineState.ACTIVE
        )
        assert active.installation.entrypoint_path == str(expected)

    live = build_compare_report("claude", "codex", home, project, registry=registry)
    deploy = _entry(live, "deploy")
    assert deploy.relation is CompareRelation.SHARED
    assert deploy.path_a == str(personal)
    assert deploy.path_b == str(codex_link)
    combined = run_report(cwd=project, compare_agents=("claude", "codex"), registry=registry)
    assert combined.compare is not None
    assert combined.compare.to_dict() == live.to_dict()
    snapshot = capture_session(generation=1, home=home, cwd=project, registry=registry)
    assert snapshot_compare(snapshot, "claude", "codex").to_dict() == live.to_dict()

    # Project settings at the nearest Git boundary still apply.
    project_settings = project / ".claude" / "settings.json"
    write_text(project_settings, '{"skillOverrides":{"deploy":"off"}}')
    why_disabled = resolve_skill("deploy", "claude", project, home, registry=registry)
    assert why_disabled.headline is HeadlineState.DISABLED
    disabled = build_compare_report("claude", "codex", home, project, registry=registry)
    disabled_entry = _entry(disabled, "deploy")
    assert disabled_entry.relation is CompareRelation.ONLY_B
    assert disabled_entry.path_a is None
    assert any(
        "deploy" in note and "claude" in note and "DISABLED" in note for note in disabled.notes
    )


def test_compare_skips_project_configs_outside_explicit_sandbox(mock_home: Path) -> None:
    home = mock_home.resolve()
    paths.set_sandbox(home)
    registry = load_registry()
    personal = home / ".claude" / "skills" / "deploy"
    make_skill(personal, "deploy", "Personal deploy.", body="personal body\n")
    codex_link = home / ".codex" / "skills" / "deploy"
    symlink(personal, codex_link)
    external = (home.parent / "external").resolve()
    external.mkdir()
    assert not external.is_relative_to(home)
    write_text(external / ".claude" / "settings.json", '{"skillOverrides":{"deploy":"off"}}')
    write_text(
        external / ".claude" / "settings.local.json",
        '{"skillOverrides":{"deploy":"off"}}',
    )
    linked = home / "linked-external"
    symlink(external, linked)

    for cwd in (external, linked):
        why = resolve_skill("deploy", "claude", cwd, home, registry=registry)
        assert why.headline is HeadlineState.ACTIVE
        live = build_compare_report("claude", "codex", home, cwd, registry=registry)
        deploy = _entry(live, "deploy")
        assert deploy.relation is CompareRelation.SHARED
        assert deploy.path_a == str(personal)
        assert deploy.path_b == str(codex_link)
        combined = run_report(cwd=cwd, compare_agents=("claude", "codex"), registry=registry)
        assert combined.compare is not None
        snapshot = capture_session(generation=1, home=home, cwd=cwd, registry=registry)
        assert snapshot.resolved_controls["claude"].disabled_names == frozenset()
        captured = snapshot_compare(snapshot, "claude", "codex")
        for report in (combined.compare, captured):
            assert report.entries == live.entries
            assert report.notes == live.notes
            assert report.counts_by_relation() == live.counts_by_relation()


def test_compare_declared_name_coexists_then_diverged_then_shared(mock_home: Path) -> None:
    home = mock_home.resolve()
    paths.set_sandbox(home)
    registry = load_registry()
    first = home / ".agents" / "skills" / "first"
    second = home / ".codex" / "skills" / "second"
    make_skill(first, "deploy", "First deploy.", body="first body\n")
    make_skill(second, "deploy", "Second deploy.", body="second body\n")
    claude_link = home / ".claude" / "skills" / "deploy"
    symlink(first, claude_link)
    config = home / ".codex" / "config.toml"

    def reports() -> tuple[CompareReport, CompareReport]:
        live = build_compare_report("claude", "codex", home, home, registry=registry)
        combined = run_report(cwd=home, compare_agents=("claude", "codex"), registry=registry)
        assert combined.compare is not None
        assert combined.compare.to_dict() == live.to_dict()
        snapshot = capture_session(generation=1, home=home, cwd=home, registry=registry)
        captured = snapshot_compare(snapshot, "claude", "codex")
        assert captured.to_dict() == live.to_dict()
        return live, captured

    why = resolve_skill("deploy", "codex", home, home, registry=registry)
    assert why.headline is HeadlineState.COEXISTS
    live, captured = reports()
    for report in (live, captured):
        assert not any(entry.name == "deploy" for entry in report.entries)
        notes = "\n".join(report.notes)
        assert "codex" in notes and "deploy" in notes and "COEXISTS" in notes and "why" in notes

    write_text(
        config,
        f'[[skills.config]]\npath = "{toml_text((first / "SKILL.md").resolve())}"\n'
        "enabled = false\n",
    )
    live, captured = reports()
    for report in (live, captured):
        deploy = _entry(report, "deploy")
        assert deploy.relation is CompareRelation.DIVERGED
        assert deploy.path_a == str(claude_link)
        assert deploy.path_b == str(second)
        assert deploy.canonical_b == str(second.resolve())

    write_text(
        config,
        f'[[skills.config]]\npath = "{toml_text((second / "SKILL.md").resolve())}"\n'
        "enabled = false\n",
    )
    live, captured = reports()
    for report in (live, captured):
        deploy = _entry(report, "deploy")
        assert deploy.relation is CompareRelation.SHARED
        assert deploy.path_a == str(claude_link)
        assert deploy.path_b == str(first)
        assert deploy.canonical_a == deploy.canonical_b == str(first.resolve())


@pytest.mark.parametrize(
    ("disable_second", "expected_relation"),
    [
        (False, CompareRelation.SHARED),
        (True, CompareRelation.DIVERGED),
    ],
)
def test_report_forwards_captured_controls_to_compare_after_config_cleared(
    mock_home: Path,
    disable_second: bool,
    expected_relation: CompareRelation,
) -> None:
    home = mock_home.resolve()
    paths.set_sandbox(home)
    registry = load_registry()
    first = home / ".codex" / "skills" / "deploy"
    second = home / ".agents" / "skills" / "deploy"
    make_skill(first, "deploy", "First deploy.", body="first body\n")
    make_skill(second, "deploy", "Second deploy.", body="second body\n")
    claude_link = home / ".claude" / "skills" / "deploy"
    symlink(second, claude_link)
    disabled = second if disable_second else first
    expected_codex = first if disable_second else second
    config = home / ".codex" / "config.toml"
    write_text(
        config,
        f'[[skills.config]]\npath = "{toml_text((disabled / "SKILL.md").resolve())}"\n'
        "enabled = false\n",
    )
    snapshot = capture_session(generation=1, home=home, cwd=home, registry=registry)
    captured_controls = snapshot.resolved_controls
    config.unlink()

    without_captured = build_report(
        home, home, compare_agents=("claude", "codex"), registry=registry
    )
    assert without_captured.compare is not None
    assert not any(entry.name == "deploy" for entry in without_captured.compare.entries)
    assert any("codex" in note and "COEXISTS" in note for note in without_captured.compare.notes)

    captured_report = build_report(
        home,
        home,
        compare_agents=("claude", "codex"),
        registry=registry,
        resolved_controls=captured_controls,
    )
    assert captured_report.compare is not None
    deploy = _entry(captured_report.compare, "deploy")
    assert deploy.relation is expected_relation
    assert deploy.path_a == str(claude_link)
    assert deploy.path_b == str(expected_codex)
    assert deploy.canonical_b == str(expected_codex.resolve())
    live_report = run_report(
        cwd=home,
        compare_agents=("claude", "codex"),
        registry=registry,
        resolved_controls=captured_controls,
    )
    assert live_report.compare is not None
    assert live_report.compare.to_dict() == captured_report.compare.to_dict()
    assert (
        snapshot_compare(snapshot, "claude", "codex").to_dict() == captured_report.compare.to_dict()
    )


def test_report_partial_live_controls_fall_back_for_missing_agent(mock_home: Path) -> None:
    home = mock_home.resolve()
    paths.set_sandbox(home)
    registry = load_registry()
    first = home / ".codex" / "skills" / "deploy"
    second = home / ".agents" / "skills" / "deploy"
    make_skill(first, "deploy", "First deploy.", body="first body\n")
    make_skill(second, "deploy", "Second deploy.", body="second body\n")
    claude_link = home / ".claude" / "skills" / "deploy"
    symlink(second, claude_link)
    config = home / ".codex" / "config.toml"
    write_text(
        config,
        f'[[skills.config]]\npath = "{toml_text((first / "SKILL.md").resolve())}"\n'
        "enabled = false\n",
    )
    snapshot = capture_session(generation=1, home=home, cwd=home, registry=registry)
    partial = {"claude": snapshot.resolved_controls["claude"]}

    expected = build_report(home, home, compare_agents=("claude", "codex"), registry=registry)
    assert expected.compare is not None
    expected_deploy = _entry(expected.compare, "deploy")
    assert expected_deploy.relation is CompareRelation.SHARED
    partial_report = build_report(
        home,
        home,
        compare_agents=("claude", "codex"),
        registry=registry,
        resolved_controls=partial,
    )
    assert partial_report.compare is not None
    assert partial_report.compare.to_dict() == expected.compare.to_dict()
    partial_live = run_report(
        cwd=home,
        compare_agents=("claude", "codex"),
        registry=registry,
        resolved_controls=partial,
    )
    assert partial_live.compare is not None
    assert partial_live.compare.to_dict() == expected.compare.to_dict()

    frozen = FrozenDiscoveryIndex(
        home=snapshot.index.home,
        cwd=snapshot.index.cwd,
        entries=snapshot.index.entries,
        unreadable_roots=snapshot.index.unreadable_roots,
    )
    forbidden = AssertionError("frozen compare must not read disk")

    def blocked_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        raise forbidden

    def blocked_read(self: Path) -> bytes:
        raise forbidden

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(Path, "open", blocked_open)
        mp.setattr(Path, "read_bytes", blocked_read)
        mp.setattr(
            compare_module,
            "resolve_agent_controls",
            lambda *a, **k: (_ for _ in ()).throw(forbidden),
        )
        frozen_partial = build_compare_report(
            "claude",
            "codex",
            home,
            home,
            index=frozen,
            registry=registry,
            controls=partial,
        )
    assert not any(entry.name == "deploy" for entry in frozen_partial.entries)
    assert any("codex" in note and "COEXISTS" in note for note in frozen_partial.notes)


def test_compare_notes_do_not_interpolate_unsafe_names_into_commands(mock_home: Path) -> None:
    home = mock_home.resolve()
    paths.set_sandbox(home)
    registry = load_registry()
    make_skill(home / ".codex" / "skills" / "first", "two words", "First.", body="first\n")
    make_skill(home / ".agents" / "skills" / "second", "two words", "Second.", body="second\n")
    make_skill(home / ".claude" / "skills" / "two disabled", "two disabled", "Disabled spaced.")
    make_skill(home / ".codex" / "skills" / "two disabled", "two disabled", "Disabled spaced.")
    make_skill(home / ".claude" / "skills" / "plain", "plain", "Plain disabled.")
    make_skill(home / ".codex" / "skills" / "plain", "plain", "Plain disabled.")
    write_text(
        home / ".claude" / "settings.json",
        '{"skillOverrides":{"two disabled":"off","plain":"off"}}',
    )

    report = build_compare_report("claude", "codex", home, home, registry=registry)
    assert not any(entry.name == "two words" for entry in report.entries)
    assert _entry(report, "two disabled").relation is CompareRelation.ONLY_B
    assert _entry(report, "plain").relation is CompareRelation.ONLY_B
    notes = "\n".join(report.notes)
    assert "skill 'two words' in state 'COEXISTS'" in notes
    assert 'skill-lens why "<name>" --agent codex' in notes
    assert "why two words" not in notes
    assert "skill 'two disabled' is DISABLED" in notes
    assert 'skill-lens why "<name>" --agent claude' in notes
    assert "why two disabled" not in notes
    assert "Run 'skill-lens why plain --agent claude' to inspect it." in notes


def test_compare_source_entry_uses_candidate_lookup_without_rescanning_entries(
    mock_home: Path,
) -> None:
    class CountingEntries(list[Any]):
        def __init__(self, items: list[Any]) -> None:
            super().__init__(items)
            self.iterations = 0

        def __iter__(self) -> Iterator[Any]:
            self.iterations += 1
            return super().__iter__()

    home = mock_home.resolve()
    paths.set_sandbox(home)
    registry = load_registry()
    for index in range(10):
        source = home / ".claude" / "skills" / f"skill-{index}"
        make_skill(source, f"skill-{index}", f"Skill {index}.", body=f"body {index}\n")
        symlink(source, home / ".codex" / "skills" / f"skill-{index}")
    discovery = discover(home, home, registry)
    counted_entries = CountingEntries(discovery.entries)
    counted_index = DiscoveryIndex(
        home=discovery.home,
        cwd=discovery.cwd,
        entries=counted_entries,
        unreadable_roots=discovery.unreadable_roots,
    )
    report = build_compare_report(
        "claude", "codex", home, home, index=counted_index, registry=registry
    )
    assert report.counts_by_relation()["shared"] == 10
    assert counted_entries.iterations <= 2


def test_compare_conflict_keeps_other_agent_exclusion_reason(mock_home: Path) -> None:
    home = mock_home.resolve()
    paths.set_sandbox(home)
    registry = load_registry()
    make_skill(home / ".claude" / "skills" / "deploy", "deploy", "Claude deploy.")
    make_skill(home / ".codex" / "skills" / "first", "deploy", "First.", body="first\n")
    make_skill(home / ".agents" / "skills" / "second", "deploy", "Second.", body="second\n")
    write_text(home / ".claude" / "settings.json", '{"skillOverrides":{"deploy":"off"}}')

    for agent_a, agent_b, excluded_name, conflict_name in (
        ("claude", "codex", "Claude", "OpenAI Codex"),
        ("codex", "claude", "OpenAI Codex", "Claude"),
    ):
        report = build_compare_report(agent_a, agent_b, home, home, registry=registry)
        assert not any(entry.name == "deploy" for entry in report.entries)
        assert report.counts_by_relation() == {
            "shared": 0,
            "diverged": 0,
            "only_a": 0,
            "only_b": 0,
        }
        notes = "\n".join(report.notes)
        assert f"{excluded_name}" in notes and "skill 'deploy' is DISABLED" in notes
        assert f"{conflict_name}" in notes and "skill 'deploy' in state 'COEXISTS'" in notes
        assert "why deploy --agent claude" in notes
        assert "why deploy --agent codex" in notes


def test_compare_control_errors_are_path_free_deduplicated_in_markdown(mock_home: Path) -> None:
    home = mock_home.resolve()
    paths.set_sandbox(home)
    registry = load_registry()
    project = home / "a" / "b"
    (project / ".git").mkdir(parents=True)
    write_text(home / "a" / "opencode.json", '{"bad":')
    write_text(project / "opencode.json", '{"bad":')
    opencode = build_compare_report("opencode", "claude", home, project, registry=registry)
    opencode_notes = [note for note in opencode.notes if "Configuration errors" in note]
    assert len(opencode_notes) == 1
    assert opencode_notes[0].count("Malformed OpenCode project config") == 1
    assert str(home) not in opencode_notes[0]
    assert "opencode.json" not in opencode_notes[0]
    assert '{"bad":' not in opencode_notes[0]

    secret = "SYNTHETIC_SECRET_COMPARE_31"
    write_text(home / ".claude" / "settings.json", f'{{"secret":"{secret}"')
    model = build_report(home, project, compare_agents=("claude", "codex"), registry=registry)
    assert model.compare is not None
    claude_notes = [note for note in model.compare.notes if "Configuration errors" in note]
    assert len(claude_notes) == 1
    assert "Malformed user settings" in claude_notes[0]
    assert str(home) not in claude_notes[0]
    assert secret not in claude_notes[0]
    text = markdown_text(model, paths.display)
    assert "Malformed user settings" in text
    assert str(home) not in text
    assert secret not in text


def test_compare_display_control_filtering_keeps_json_identity_exact(mock_home: Path) -> None:
    home = mock_home.resolve()
    paths.set_sandbox(home)
    registry = load_registry()
    write_text(
        home / ".claude" / "skills" / "first" / "SKILL.md",
        '---\nname: "two\\x07words"\ndescription: First.\n---\nfirst\n',
    )
    write_text(
        home / ".codex" / "skills" / "second" / "SKILL.md",
        '---\nname: "two\\x07words"\ndescription: Second.\n---\nsecond\n',
    )
    write_text(
        home / ".claude" / "skills" / "hidden" / "SKILL.md",
        '---\nname: "hidden\\x07words"\ndescription: Hidden.\n---\nhidden\n',
    )
    write_text(
        home / ".codex" / "skills" / "hidden" / "SKILL.md",
        '---\nname: "hidden\\x07words"\ndescription: Hidden.\n---\nhidden\n',
    )
    write_text(
        home / ".claude" / "settings.json",
        json.dumps({"skillOverrides": {"hidden\x07words": "off"}}),
    )
    model = build_report(home, home, compare_agents=("claude", "codex"), registry=registry)
    assert model.compare is not None
    compare = model.compare
    assert {entry.name for entry in compare.entries} >= {"two\x07words", "hidden\x07words"}
    assert any("hidden\x07words" in note for note in compare.notes)
    payload = dumps(model.to_dict())
    assert "two\\u0007words" in payload
    assert "hidden\\u0007words" in payload

    text = markdown_text(model, paths.display)
    assert "\x07" not in text
    assert "two?words" in text
    assert "hidden?words" in text
    note_line = next(
        line for line in text.splitlines() if "hidden?words" in line and line.startswith("- ")
    )
    assert "hidden?words" in note_line

    raw_path = str(home / "bad\x07folder" / "SKILL.md")
    synthetic = replace(
        compare,
        entries=(
            CompareEntry(name="path-skill", relation=CompareRelation.ONLY_A, path_a=raw_path),
        ),
        notes=("path note \x07",),
    )
    synthetic_text = markdown_text(replace(model, compare=synthetic), paths.display)
    assert "\x07" not in synthetic_text
    assert "~/bad?folder/SKILL.md" in synthetic_text
    assert "path note ?" in synthetic_text
    assert synthetic.to_dict()["entries"][0]["path_a"] == raw_path
