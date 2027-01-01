"""Tests for ``skill-lens matrix`` (issue #14): grid, states, proof and reads."""

from __future__ import annotations

import json
import os
import tracemalloc
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console

import skill_lens.core.hasher as hasher_module
import skill_lens.core.matrix as matrix_module
from skill_lens.cli import app
from skill_lens.core.discovery import DiscoveryReadCache, discover
from skill_lens.core.matrix import build_matrix_report, validate_matrix_agents
from skill_lens.core.resolver import resolve_skill
from skill_lens.core.scanner import build_scan_report
from skill_lens.models.enums import EntryFormat, Evidence, HeadlineState, Scope
from skill_lens.models.matrix import MatrixCell, MatrixReport, MatrixRow, MatrixState
from skill_lens.registry.loader import AgentDefinition, AgentRoot, load_registry
from skill_lens.render import render_matrix
from tests.fixtures.builders import (
    make_skill,
    relative_symlink,
    skill_markdown,
    symlink,
    write_skill,
)
from tests.fixtures.plain_runner import PlainRunner

runner = PlainRunner()
GOLDEN_DIR = Path(__file__).parent / "fixtures" / "golden" / "matrix"


def _rel(value: object, home: Path) -> object:
    if isinstance(value, str):
        for root in (str(home), str(home.resolve())):
            if value == root:
                return "."
            prefix = root + os.sep
            if value.startswith(prefix):
                return Path(value).relative_to(root).as_posix()
    return value


def _normalize(value: object, home: Path) -> object:
    if isinstance(value, dict):
        return {key: _normalize(item, home) for key, item in value.items()}
    if isinstance(value, list):
        return [_normalize(item, home) for item in value]
    if isinstance(value, str):
        return _rel(value, home)
    return value


def _golden_farm(home: Path) -> Path:
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    shared = home / ".agents" / "skills" / "shared"
    make_skill(shared, "shared", "Shared capability.")
    relative_symlink(shared, home / ".claude" / "skills" / "shared")
    relative_symlink(shared, home / ".pi" / "agent" / "skills" / "shared")
    make_skill(home / ".claude" / "skills" / "claude-only", "claude-only", "Claude only.")
    make_skill(project / ".agents" / "skills" / "project-only", "project-only", "Project only.")
    make_skill(
        home / ".codex" / ".tmp" / "plugins" / "plug" / "skills" / "plugskill",
        "plugskill",
        "Plugin helper.",
    )
    make_skill(
        project / ".claude" / "skills" / "deploy",
        "deploy",
        "Project deploy.",
        body="project body\n",
    )
    make_skill(
        home / ".claude" / "skills" / "deploy",
        "deploy",
        "Personal deploy.",
        body="personal body\n",
    )
    return project


def test_matrix_golden_groups_copies_and_cli_json(mock_home: Path, update_goldens: bool) -> None:
    home = mock_home.resolve()
    project = _golden_farm(home)
    report = build_matrix_report(
        home,
        project,
        agent_ids=["omp", "pi", "codex", "claude"],
    )
    assert report.agents == ("claude", "codex", "omp", "pi")
    normalized = _normalize(report.to_dict(), home)
    path = GOLDEN_DIR / "matrix_farm.json"
    if update_goldens:
        GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(normalized, sort_keys=True, indent=2), encoding="utf-8")
    assert path.exists(), "run --update-goldens after reviewing the matrix JSON"
    text = path.read_text(encoding="utf-8")
    expected = json.loads(text)
    assert normalized == expected
    assert text == json.dumps(expected, sort_keys=True, indent=2)
    assert str(home) not in text
    unreachable = [
        cell for row in expected["rows"] for cell in row["cells"] if cell["reachable"] is False
    ]
    assert unreachable
    assert all(cell["state"] is None and cell["states"] == [] for cell in unreachable)
    assert any(row["variant_label"] == "A" for row in expected["rows"])
    assert {row["name"] for row in expected["rows"]} >= {"deploy", "shared", "plugskill"}

    result = runner.invoke(
        app,
        [
            "matrix",
            "--sandbox",
            str(home),
            "--cwd",
            str(project),
            "--agent",
            "omp",
            "--agent",
            "pi",
            "--agent",
            "codex",
            "--agent",
            "claude",
            "--json",
        ],
    )
    assert result.exit_code == 0, result.stderr
    payload = json.loads(result.stdout)
    assert _normalize(payload, home) == normalized


def test_matrix_default_columns_follow_registry_order_and_scan_rows(mock_home: Path) -> None:
    home = mock_home.resolve()
    project = _golden_farm(home)
    registry = load_registry()
    report = build_matrix_report(home, project, registry=registry)
    scan = build_scan_report(home, project, registry=registry)
    detected = set(scan.summary.detected_agents)
    assert report.agents == tuple(agent for agent in registry if agent in detected)
    assert [row.canonical_path for row in report.rows] == [
        row.canonical_path for row in scan.skills
    ]
    assert [row.variant_label for row in report.rows] == [row.variant_label for row in scan.skills]
    assert [row.scope for row in report.rows] == [row.scope for row in scan.skills]


def test_matrix_cells_show_real_copy_states_not_heads_or_duplicate_proofs(mock_home: Path) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    make_skill(home / ".claude" / "skills" / "deploy", "deploy", "Personal.", body="personal\n")
    make_skill(project / ".claude" / "skills" / "deploy", "deploy", "Project.", body="project\n")
    report = build_matrix_report(home, project, agent_ids=["claude"], registry=load_registry())
    assert len(report.rows) == 2
    project_path = str((project / ".claude" / "skills" / "deploy").resolve())
    personal_path = str((home / ".claude" / "skills" / "deploy").resolve())
    project_row = next(row for row in report.rows if row.canonical_path == project_path)
    personal_row = next(row for row in report.rows if row.canonical_path == personal_path)
    assert project_row.diverged is False
    claude = project_row.cells[0]
    assert claude.reachable is True
    assert claude.state_text == "SHADOWED"
    (proof,) = claude.states
    assert proof.state == HeadlineState.SHADOWED.value
    assert proof.name == "deploy"
    assert proof.rule_id
    assert proof.evidence in {level.value for level in Evidence}
    assert personal_row.cells[0].state_text == "ACTIVE"

    why = resolve_skill("deploy", "claude", project, home)
    expected = next(
        candidate.state.value
        for candidate in why.candidates
        if candidate.installation.canonical_path == project_row.canonical_path
    )
    assert claude.state_text == expected
    assert why.headline is HeadlineState.ACTIVE
    assert claude.state_text != why.headline.value


def test_matrix_alias_mixed_states_use_search_lookup_and_never_invent_a_winner(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    working = home / ".claude" / "skills" / "working-alias"
    make_skill(working, "working-alias", "Working alias.", body="run\n")
    make_skill(home / ".config" / "opencode" / "skills" / "primary", "primary", "Primary.")
    try:
        symlink(working, home / ".agents" / "skills" / "primary")
    except OSError:
        pytest.skip("this system cannot create symlinks")
    report = build_matrix_report(
        home, home, agent_ids=["opencode", "codex"], registry=load_registry()
    )
    row = next(row for row in report.rows if row.canonical_path == str(working.resolve()))
    cells = {cell.agent: cell for cell in row.cells}
    opencode = cells["opencode"]
    assert opencode.reachable is True
    assert set(opencode.distinct_states) == {"ACTIVE", "SHADOWED"}
    assert set(opencode.state_text.split(", ")) == {"ACTIVE", "SHADOWED"}
    by_name = {proof.name: proof for proof in opencode.states}
    assert set(by_name) == {"primary", "working-alias"}
    assert {proof.state for proof in opencode.states} == {"ACTIVE", "SHADOWED"}
    assert all(proof.rule_id and proof.evidence for proof in opencode.states)


def test_matrix_divergence_needs_two_reachable_agents_with_unequal_state_sets(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    make_skill(home / ".claude" / "skills" / "shared", "shared", "Shared.")
    make_skill(home / ".claude" / "skills" / "private", "private", "Private.")
    make_skill(home / ".codex" / "skills" / "shared", "shared", "Codex shared.")
    registry = load_registry()
    report = build_matrix_report(home, home, registry=registry)
    by_name = {row.name: row for row in report.rows}
    # Both reach 'shared' as ACTIVE -> equal sets, no divergence.
    assert all(cell.state_text == "ACTIVE" for cell in by_name["shared"].cells if cell.reachable)
    assert by_name["shared"].diverged is False
    # 'private' is reachable by one agent only -> unequal? no second reachable agent.
    assert by_name["private"].diverged is False

    # Direct model check: duplicate aliases and state order do not create divergence.
    cells = (
        MatrixCell(
            agent="a",
            reachable=True,
            states=(
                MatrixState("one", "ACTIVE", "r", "documented"),
                MatrixState("two", "SHADOWED", "r", "documented"),
                MatrixState("three", "ACTIVE", "r", "documented"),
            ),
        ),
        MatrixCell(
            agent="b",
            reachable=True,
            states=(
                MatrixState("only", "SHADOWED", "r", "documented"),
                MatrixState("alias", "ACTIVE", "r", "documented"),
            ),
        ),
        MatrixCell(agent="c", reachable=False),
    )
    row = MatrixRow(
        name="order",
        scope=Scope.USER,
        canonical_path="/x/order",
        parse_status="valid",
        variant_label=None,
        cells=cells,
    )
    assert row.diverged is False
    diverged_row = MatrixRow(
        name="differs",
        scope=Scope.USER,
        canonical_path="/x/differs",
        parse_status="valid",
        variant_label=None,
        cells=(
            MatrixCell(agent="a", reachable=True, states=(MatrixState("x", "ACTIVE", "r", "d"),)),
            MatrixCell(agent="b", reachable=True, states=(MatrixState("x", "SHADOWED", "r", "d"),)),
        ),
    )
    assert diverged_row.diverged is True

    # Real fixture: only-diverged keeps rows where claude and codex disagree.
    make_skill(home / ".claude" / "skills" / "split", "split", "Claude split.")
    make_skill(project / ".codex" / "skills" / "split2", "split2", "Codex project.")
    report2 = build_matrix_report(
        home,
        home,
        agent_ids=["claude", "codex"],
        only_diverged=True,
        registry=registry,
    )
    assert all(row.diverged for row in report2.rows)
    assert all(json.loads(json.dumps(row.to_dict())) == row.to_dict() for row in report2.rows)


def test_matrix_unknown_and_empty_agent_ids_fail_before_discovery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = load_registry()

    def forbidden(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("discovery must not run for invalid matrix columns")

    monkeypatch.setattr(matrix_module, "live_discovery", forbidden)
    with pytest.raises(KeyError):
        validate_matrix_agents(["nope"], registry)
    with pytest.raises(ValueError):
        validate_matrix_agents([""], registry)
    with pytest.raises(KeyError):
        matrix_module.run_matrix(Path("/tmp"), agent_ids=["nope"], registry=registry)
    result = runner.invoke(
        app,
        ["matrix", "--sandbox", str(Path("/tmp")), "--agent", "nope", "--json"],
    )
    assert result.exit_code == 2
    assert result.stdout == ""
    assert "unknown agent 'nope'" in result.stderr


def test_matrix_known_agent_with_no_hits_keeps_its_column(mock_home: Path) -> None:
    home = mock_home.resolve()
    make_skill(home / ".claude" / "skills" / "only-claude", "only-claude", "Only Claude.")
    report = build_matrix_report(
        home, home, agent_ids=["codex", "claude"], registry=load_registry()
    )
    assert report.agents == ("claude", "codex")
    (row,) = report.rows
    cells = {cell.agent: cell for cell in row.cells}
    assert cells["claude"].reachable is True
    assert cells["codex"].reachable is False
    assert cells["codex"].state_text == "not reachable"


def test_matrix_text_snapshot_pins_wide_table(mock_home: Path, update_snapshots: bool) -> None:
    home = mock_home.resolve()
    project = _golden_farm(home)
    report = build_matrix_report(home, project, agent_ids=["omp", "pi", "codex", "claude"])
    console = Console(
        record=True,
        width=100,
        no_color=True,
        force_terminal=False,
        highlight=False,
    )
    render_matrix(report, console)
    rendered = console.export_text()
    path = Path(__file__).parent / "fixtures" / "snapshots" / "matrix_farm.txt"
    if update_snapshots:
        path.write_text(rendered, encoding="utf-8")
    assert path.exists(), "run --update-snapshots after reviewing the matrix text"
    assert rendered == path.read_text(encoding="utf-8")
    assert str(home) not in rendered


def test_matrix_empty_inventory_exits_zero_and_keeps_explicit_agent_columns(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    result = runner.invoke(
        app,
        ["matrix", "--sandbox", str(home), "--cwd", str(home), "--json"],
    )
    assert result.exit_code == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["agents"] == []
    assert payload["rows"] == []

    selected = build_matrix_report(home, home, agent_ids=["codex"], registry=load_registry())
    assert selected.agents == ("codex",)
    assert selected.rows == ()


def test_matrix_reads_each_skill_document_once_across_shapes_and_aliases(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    shared = home / ".agents" / "skills" / "shared"
    make_skill(shared, "shared", "Shared.", body="shared body\n")
    (shared / "support.txt").write_text("support\n", encoding="utf-8")
    symlink(shared, home / ".claude" / "skills" / "shared")
    symlink(shared, home / ".pi" / "agent" / "skills" / "shared")
    plain = home / ".claude" / "skills" / "plain"
    make_skill(plain, "plain", "Plain.", body="plain body\n")
    nested_cwd = project / "apps" / "web"
    nested = nested_cwd / ".claude" / "skills" / "nested"
    make_skill(nested, "nested", "Nested.", body="nested body\n")
    standalone = home / ".gemini" / "config" / "skills" / "standalone.md"
    write_skill(
        standalone.parent,
        skill_markdown("standalone", "Standalone.", body="standalone body\n"),
        filename="standalone.md",
    )
    qualified = home / ".pi" / "agent" / "skills" / "qualified.md"
    write_skill(
        qualified.parent,
        skill_markdown("qualified", "Qualified.", body="qualified body\n"),
        filename="qualified.md",
    )

    original_open = Path.open
    opens: Counter[str] = Counter()

    def tracking_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        opens[os.path.realpath(str(self))] += 1
        return original_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", tracking_open)
    original_hash_open = hasher_module._open_regular_file

    def tracking_hash_open(path: Path) -> Any:
        opens[os.path.realpath(str(path))] += 1
        return original_hash_open(path)

    monkeypatch.setattr(hasher_module, "_open_regular_file", tracking_hash_open)
    report = build_matrix_report(home, nested_cwd, registry=load_registry())
    assert {row.name for row in report.rows} >= {
        "shared",
        "plain",
        "nested",
        "standalone",
        "qualified",
    }

    for document in (
        shared / "SKILL.md",
        plain / "SKILL.md",
        nested / "SKILL.md",
        standalone,
        qualified,
    ):
        assert opens[os.path.realpath(str(document))] == 1, document
    # Support files are streamed once too, but never retained in the cache.
    assert opens[os.path.realpath(str(shared / "support.txt"))] == 1


def test_matrix_shares_embedded_document_reads_in_either_discovery_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def make_agent(agent_id: str, path: str) -> AgentDefinition:
        root = AgentRoot(
            id=f"{agent_id}_root",
            kind="global",
            path=path,
            scope=Scope.USER,
            rank=50,
            rule_id=f"{agent_id}_rule",
            evidence=Evidence.DOCUMENTED,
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

    original_open = Path.open
    original_hash_open = hasher_module._open_regular_file

    def tracked_open(opens: Counter[str]) -> Any:
        def open_path(self: Path, *args: Any, **kwargs: Any) -> Any:
            opens[os.path.realpath(str(self))] += 1
            return original_open(self, *args, **kwargs)

        return open_path

    def tracked_hash_open(opens: Counter[str]) -> Any:
        def open_path(path: Path) -> Any:
            opens[os.path.realpath(str(path))] += 1
            return original_hash_open(path)

        return open_path

    for case, order in enumerate((("claude", "agents"), ("agents", "claude"))):
        home = tmp_path / f"case-{case}"
        project = home / "project"
        (project / ".git").mkdir(parents=True)
        parent = home / ".agents" / "skills" / "parent"
        make_skill(parent, "parent", "Parent.", body="parent body\n")
        embedded = parent / "embedded"
        make_skill(embedded, "embedded", "Embedded.", body="embedded body\n")
        symlink(embedded, home / ".claude" / "skills" / "child")
        registry = {}
        for agent_id in order:
            path = ".claude/skills" if agent_id == "claude" else ".agents/skills"
            registry[agent_id] = make_agent(agent_id, path)

        opens: Counter[str] = Counter()
        with monkeypatch.context() as patch:
            patch.setattr(Path, "open", tracked_open(opens))
            patch.setattr(hasher_module, "_open_regular_file", tracked_hash_open(opens))
            report = build_matrix_report(
                home,
                project,
                agent_ids=list(registry),
                registry=registry,
            )
        assert {row.canonical_path for row in report.rows} == {
            str(parent.resolve()),
            str(embedded.resolve()),
        }
        assert opens[os.path.realpath(str(parent / "SKILL.md"))] == 1
        assert opens[os.path.realpath(str(embedded / "SKILL.md"))] == 1


def test_matrix_shares_qualified_standalone_document_reads_in_either_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def make_agent(
        agent_id: str,
        path: str,
        *,
        recursive: bool = False,
        entry_format: EntryFormat = EntryFormat.DIRECTORY,
    ) -> AgentDefinition:
        root = AgentRoot(
            id=f"{agent_id}_root",
            kind="global",
            path=path,
            scope=Scope.USER,
            rank=50,
            rule_id=f"{agent_id}_rule",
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

    original_open = Path.open
    original_hash_open = hasher_module._open_regular_file

    def tracked_open(opens: Counter[str]) -> Any:
        def open_path(self: Path, *args: Any, **kwargs: Any) -> Any:
            opens[os.path.realpath(str(self))] += 1
            return original_open(self, *args, **kwargs)

        return open_path

    def tracked_hash_open(opens: Counter[str]) -> Any:
        def open_path(path: Path) -> Any:
            opens[os.path.realpath(str(path))] += 1
            return original_hash_open(path)

        return open_path

    for case, order in enumerate((("agents", "pi"), ("pi", "agents"))):
        home = tmp_path / f"case-{case}"
        project = home / "project"
        (project / ".git").mkdir(parents=True)
        parent = home / ".agents" / "skills" / "parent"
        make_skill(parent, "parent", "Parent.", body="parent body\n")
        child_doc = write_skill(
            parent,
            "---\nname: child\ndescription: test\n---\n# child\n",
            filename="child.md",
        )
        (parent / "support.md").write_text("# notes only\n", encoding="utf-8")
        symlink(child_doc, home / ".pi" / "agent" / "skills" / "child.md")
        registry = {}
        for agent_id in order:
            if agent_id == "agents":
                registry[agent_id] = make_agent(agent_id, ".agents/skills")
            else:
                registry[agent_id] = make_agent(
                    "pi",
                    ".pi/agent/skills",
                    recursive=True,
                    entry_format=EntryFormat.QUALIFIED_STANDALONE_MD,
                )

        opens: Counter[str] = Counter()
        with monkeypatch.context() as patch:
            patch.setattr(Path, "open", tracked_open(opens))
            patch.setattr(hasher_module, "_open_regular_file", tracked_hash_open(opens))
            report = build_matrix_report(
                home,
                project,
                agent_ids=list(registry),
                registry=registry,
            )
        assert {row.canonical_path for row in report.rows} == {
            str(parent.resolve()),
            str(child_doc.resolve()),
        }
        assert opens[os.path.realpath(str(child_doc))] == 1
        assert opens[os.path.realpath(str(parent / "SKILL.md"))] == 1


def test_matrix_streams_invalid_and_deep_support_markdown_without_parsing(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    parent = home / ".claude" / "skills" / "parent"
    make_skill(parent, "parent", "Parent.")
    references = parent / "references"
    references.mkdir()
    (references / "dated-notes.md").write_text(
        "---\ndate: 2026-02-29\n---\n# Notes\n", encoding="utf-8"
    )
    (references / "deep-metadata.md").write_text(
        "---\ndescription: support doc only\nmetadata: "
        + "[" * 2000
        + "]" * 2000
        + "\n---\n# Deep\n",
        encoding="utf-8",
    )
    scan_result = runner.invoke(
        app,
        ["scan", "--sandbox", str(home), "--cwd", str(project), "--json"],
    )
    assert scan_result.exit_code == 0, scan_result.stderr
    result = runner.invoke(
        app,
        [
            "matrix",
            "--sandbox",
            str(home),
            "--cwd",
            str(project),
            "--json",
        ],
    )
    assert result.exit_code == 0, result.stderr
    payload = json.loads(result.stdout)
    assert len(payload["rows"]) == 1
    assert payload["rows"][0]["name"] == "parent"


def test_matrix_cli_cached_qualification_skips_incidental_invalid_yaml(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    make_skill(home / ".claude" / "skills" / "deploy", "deploy", "Deploy.")
    pi_root = home / ".pi" / "agent" / "skills"
    pi_root.mkdir(parents=True)
    (pi_root / "README.md").write_text("---\ndate: 2026-02-29\n---\n# Notes\n", encoding="utf-8")
    (pi_root / "deep-notes.md").write_text(
        "---\ndescription: support doc only\nmetadata: "
        + "[" * 2000
        + "]" * 2000
        + "\n---\n# Deep notes\n",
        encoding="utf-8",
    )
    for command in (["scan"], ["matrix"], ["matrix", "--agent", "claude"]):
        result = runner.invoke(
            app,
            [
                *command,
                "--sandbox",
                str(home),
                "--cwd",
                str(project),
                "--json",
            ],
        )
        assert result.exit_code == 0, (command, result.stderr)
        payload = json.loads(result.stdout)
        rows = payload["rows"] if "rows" in payload else payload["skills"]
        assert [row["name"] for row in rows] == ["deploy"]


def test_matrix_cli_keeps_valid_standalone_and_malformed_declared_documents(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    make_skill(home / ".claude" / "skills" / "deploy", "deploy", "Deploy.")
    pi_root = home / ".pi" / "agent" / "skills"
    pi_root.mkdir(parents=True)
    (pi_root / "valid.md").write_text(
        "---\nname: valid\ndescription: Valid standalone.\n---\n# Valid\n",
        encoding="utf-8",
    )
    (pi_root / "SKILL.md").write_text(
        "---\ndate: 2026-02-29\n---\n# Malformed declared document\n",
        encoding="utf-8",
    )
    for command in (["scan"], ["matrix"], ["matrix", "--agent", "claude"]):
        result = runner.invoke(
            app,
            [
                *command,
                "--sandbox",
                str(home),
                "--cwd",
                str(project),
                "--json",
            ],
        )
        assert result.exit_code == 0, (command, result.stderr)
        payload = json.loads(result.stdout)
        rows = payload["rows"] if "rows" in payload else payload["skills"]
        by_name = {row["name"]: row for row in rows}
        assert set(by_name) == {"SKILL", "deploy", "valid"}
        assert by_name["valid"]["parse_status"] == "valid"
        assert by_name["SKILL"]["parse_status"] == "malformed_yaml"
        assert by_name["deploy"]["parse_status"] == "valid"


def test_matrix_bounds_support_markdown_memory_and_cache(mock_home: Path) -> None:
    home = mock_home.resolve()
    parent = home / ".claude" / "skills" / "parent"
    make_skill(parent, "parent", "Parent.")
    references = parent / "references"
    references.mkdir()
    notes = []
    for index in range(10):
        note = references / f"note-{index}.md"
        note.write_bytes(b"---\ndescription: support doc only\n---\n" + b"x" * (1024 * 1024))
        notes.append(note)

    tracemalloc.start()
    report = build_matrix_report(home, home)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert len(report.rows) == 1
    assert report.rows[0].name == "parent"
    assert peak < 5 * 1024 * 1024

    cache = DiscoveryReadCache()
    index = discover(home, home, load_registry(), read_cache=cache)
    assert [entry.name for entry in index.entries] == ["parent"]
    assert cache.peek(parent / "SKILL.md") is not None
    assert all(cache.peek(note) is None for note in notes)


def test_matrix_caches_controls_and_resolution_per_agent_name(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    project = _golden_farm(home)
    original_resolve = matrix_module.resolve_skill
    original_controls = matrix_module.resolve_agent_controls
    resolution_calls: list[tuple[str, str]] = []
    control_calls: list[str] = []

    def tracking_resolve(*args: Any, **kwargs: Any) -> Any:
        resolution_calls.append((args[1], args[0]))
        return original_resolve(*args, **kwargs)

    def tracking_controls(agent: Any, *args: Any, **kwargs: Any) -> Any:
        control_calls.append(agent.id)
        return original_controls(agent, *args, **kwargs)

    monkeypatch.setattr(matrix_module, "resolve_skill", tracking_resolve)
    monkeypatch.setattr(matrix_module, "resolve_agent_controls", tracking_controls)
    build_matrix_report(
        home, project, agent_ids=["claude", "codex", "pi"], registry=load_registry()
    )
    assert len(resolution_calls) == len(set(resolution_calls))
    assert len(control_calls) == len(set(control_calls))
    assert ("claude", "deploy") in resolution_calls


def test_matrix_narrow_terminal_keeps_all_columns_and_safe_text() -> None:
    states = tuple(
        MatrixCell(
            agent=agent,
            reachable=agent != "windsurf",
            states=() if agent == "windsurf" else (MatrixState("deploy", "ACTIVE", "r", "d"),),
        )
        for agent in ("claude", "codex", "grok", "omp", "opencode", "pi", "qoder", "windsurf")
    )
    row = MatrixRow(
        name="deploy :100: [bold]",
        scope=Scope.USER,
        canonical_path="/home/me/.agents/skills/deploy",
        parse_status="valid",
        variant_label="A",
        cells=states,
    )
    report = MatrixReport(
        home="/home/me",
        cwd="/home/me",
        agents=tuple(cell.agent for cell in states),
        rows=(row,),
    )
    console = Console(record=True, width=40, no_color=True, force_terminal=False, highlight=False)
    render_matrix(report, console)
    text = console.export_text()
    assert "\x1b" not in text
    assert "claude" in text and "windsurf" in text
    assert "deploy" in text and "Variant A" in text
    assert "not reachable" in " ".join(text.split())
    assert ":100:" in text  # literal shortcode, not an emoji substitution


def test_matrix_renderer_empty_and_diverged_states() -> None:
    console = Console(record=True, width=80, no_color=True, force_terminal=False, highlight=False)
    render_matrix(
        MatrixReport(home="/h", cwd="/h", agents=("claude",), only_diverged=True), console
    )
    text = console.export_text()
    assert "No diverged skill copies." in text
