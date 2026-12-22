"""Evidence-backed registry additions: Gemini CLI and Kiro IDE (issue #20).

These tests use synthetic homes only and pin the vendor-backed root order,
detection limits, identity rules, deactivation controls and the local static
discovery boundaries for both additions.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from skill_lens.core.compare import build_compare_report
from skill_lens.core.config import (
    decode_gemini_settings_with_status,
    resolve_agent_controls,
)
from skill_lens.core.discovery import canonical_key, discover
from skill_lens.core.doctor import build_doctor_report
from skill_lens.core.matrix import build_matrix_report
from skill_lens.core.report import build_report
from skill_lens.core.resolver import resolve_skill
from skill_lens.core.scanner import build_scan_report
from skill_lens.core.search import build_search_report
from skill_lens.core.snapshot import capture_session, snapshot_why
from skill_lens.models.enums import (
    Evidence,
    HeadlineState,
    LoadabilityStatus,
    PermissionEffect,
    Scope,
)
from skill_lens.registry import REGISTRY_DIR
from skill_lens.registry.loader import load_agent, load_registry
from tests.fixtures.builders import make_skill, write_skill, write_text


def _agents(home: Path, cwd: Path | None = None) -> tuple[str, ...]:
    return build_scan_report(home, cwd or home).summary.detected_agents


def test_gemini_registry_contract() -> None:
    agent = load_agent("gemini")
    assert agent.policy_evidence is Evidence.DOCUMENTED
    assert agent.identity_source == "frontmatter_name"
    assert agent.coexist_policy == "shadow"
    assert agent.walk_boundary == "workspace_root"
    assert agent.source.startswith("https://geminicli.com/")
    assert agent.disabled_rule_id == "gemini_skills_disabled"
    assert agent.disabled_settings == ".gemini/settings.json"
    assert agent.disabled_key == "skills.disabled"
    by_id = {root.id: root for root in agent.roots}
    assert set(by_id) == {
        "gemini_project_agents",
        "gemini_project",
        "gemini_shared_global",
        "gemini_user",
    }
    assert {root.path for root in agent.roots} == {".gemini/skills", ".agents/skills"}
    assert all(root.entry_format.value == "directory" for root in agent.roots)
    # Workspace > user, and within a tier the .agents/skills alias beats native.
    assert (
        by_id["gemini_project_agents"].rank
        > by_id["gemini_project"].rank
        > by_id["gemini_shared_global"].rank
        > by_id["gemini_user"].rank
    )
    assert by_id["gemini_project_agents"].scope is Scope.PROJECT
    assert by_id["gemini_project"].scope is Scope.PROJECT
    assert by_id["gemini_shared_global"].scope is Scope.USER
    assert by_id["gemini_user"].scope is Scope.USER
    assert by_id["gemini_project_agents"].shared_alias is True
    assert by_id["gemini_shared_global"].shared_alias is True
    assert by_id["gemini_project"].shared_alias is False
    assert by_id["gemini_user"].shared_alias is False


def test_kiro_registry_contract() -> None:
    agent = load_agent("kiro")
    assert agent.policy_evidence is Evidence.DOCUMENTED
    assert agent.identity_source == "hybrid"
    assert agent.coexist_policy == "shadow"
    assert agent.walk_boundary == "workspace_root"
    assert agent.source.startswith("https://kiro.dev/")
    assert agent.disabled_settings is None
    by_id = {root.id: root for root in agent.roots}
    assert set(by_id) == {"kiro_workspace", "kiro_global"}
    assert by_id["kiro_workspace"].path == ".kiro/skills"
    assert by_id["kiro_global"].path == ".kiro/skills"
    assert by_id["kiro_workspace"].scope is Scope.PROJECT
    assert by_id["kiro_global"].scope is Scope.USER
    assert by_id["kiro_workspace"].rank > by_id["kiro_global"].rank
    assert all(root.path == ".kiro/skills" for root in agent.roots)
    assert all(root.entry_format.value == "directory" for root in agent.roots)


def test_empty_unrelated_and_shared_only_homes_keep_detection_honest(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    # 1. Empty home claims no agent.
    assert _agents(home) == ()
    # 2. An unrelated Claude-only home claims the existing Claude/OpenCode
    # readers, never Gemini or Kiro.
    make_skill(home / ".claude" / "skills" / "only", "only", "Unrelated copy.")
    assert _agents(home) == ("claude", "opencode")
    # 3. A shared-only home keeps exactly the pre-existing shared-root agents;
    # adding Gemini and Kiro did not add either one as "detected".
    shared_home = home / "shared-home"
    shared_home.mkdir()
    library = shared_home / ".agents" / "skills" / "shared"
    make_skill(library, "shared", "Generic shared capability.")
    full = build_scan_report(shared_home, shared_home)
    for absent_ids in (("gemini",), ("kiro",), ("gemini", "kiro")):
        reduced = load_registry()
        for agent_id in absent_ids:
            reduced.pop(agent_id)
        before = build_scan_report(shared_home, shared_home, registry=reduced)
        assert full.summary.detected_agents == before.summary.detected_agents, absent_ids
        assert before.summary.detected_agents == ("codex", "dsh", "omp", "opencode")
    assert "gemini" not in full.summary.detected_agents
    assert "kiro" not in full.summary.detected_agents
    # Reach is preserved: the shared row still lists Gemini as a reader of its
    # documented `.agents/skills` alias, without turning that into detection.
    row = full.skills[0]
    assert "gemini" in row.agents
    assert "kiro" not in row.agents


def test_native_roots_detect_gemini_and_kiro(mock_home: Path) -> None:
    home = mock_home.resolve()
    make_skill(home / ".gemini" / "skills" / "gem", "gem", "Gemini native.")
    make_skill(home / ".kiro" / "skills" / "kir", "kir", "Kiro native.")
    assert _agents(home) == ("gemini", "kiro")


def test_gemini_same_tier_alias_and_workspace_precedence(mock_home: Path) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    for root, label in (
        (home / ".gemini" / "skills", "user-native"),
        (home / ".agents" / "skills", "user-alias"),
        (project / ".gemini" / "skills", "workspace-native"),
        (project / ".agents" / "skills", "workspace-alias"),
    ):
        make_skill(root / "deploy", "deploy", f"{label} deploy.")

    report = resolve_skill("deploy", "gemini", project, home)
    assert report.headline is HeadlineState.ACTIVE
    active = next(c for c in report.candidates if c.state is HeadlineState.ACTIVE)
    assert active.installation.entrypoint_path == str(project / ".agents" / "skills" / "deploy")
    assert active.rule_id == "gemini_workspace_agent_skills_alias"
    assert len(report.candidates) == 4

    # Outside a workspace (cwd = home, so no project roots apply) the user
    # tier decides and its alias still beats the native root.
    user_only = resolve_skill("deploy", "gemini", home, home)
    active_user = next(c for c in user_only.candidates if c.state is HeadlineState.ACTIVE)
    assert active_user.installation.entrypoint_path == str(home / ".agents" / "skills" / "deploy")


def test_gemini_disabled_names_union_casefold_and_enabled_false(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    make_skill(home / ".gemini" / "skills" / "alpha", "alpha", "Alpha copy.")
    make_skill(project / ".gemini" / "skills" / "beta", "beta", "Beta copy.")
    # JSONC comments are accepted; disabled lists union across scopes and names
    # match case-insensitively against the declared skill name.
    write_text(
        home / ".gemini" / "settings.json",
        '{\n  // user disable\n  "skills": {"disabled": ["ALPHA"]}\n}\n',
    )
    write_text(
        project / ".gemini" / "settings.json",
        '{"skills": {"disabled": ["beta"]}}',
    )
    controls = resolve_agent_controls(load_agent("gemini"), home, project)
    assert controls.disabled_names == frozenset({"ALPHA", "beta"})
    assert controls.errors == ()
    for name in ("alpha", "beta"):
        report = resolve_skill(name, "gemini", project, home)
        assert report.headline is HeadlineState.DISABLED
        assert report.candidates[0].rule_id == "gemini_skills_disabled"
        assert report.candidates[0].permission is PermissionEffect.DENY

    # skills.enabled=false disables every Gemini skill; workspace true overrides
    # user false, while workspace false overrides user true.
    write_text(home / ".gemini" / "settings.json", '{"skills": {"enabled": false}}')
    write_text(project / ".gemini" / "settings.json", '{"skills": {"enabled": true}}')
    assert resolve_skill("alpha", "gemini", project, home).headline is HeadlineState.ACTIVE
    write_text(home / ".gemini" / "settings.json", '{"skills": {"enabled": true}}')
    write_text(project / ".gemini" / "settings.json", '{"skills": {"enabled": false}}')
    assert resolve_skill("alpha", "gemini", project, home).headline is HeadlineState.DISABLED


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (b'{"skills": {"disabled": ["a", "B"]}}', (("a", "B"), None, None)),
        (b'{"skills": {"enabled": false}}', ((), False, None)),
        (b'{"skills": []}', ((), None, "malformed")),
        (b'{"skills": {"disabled": "a"}}', ((), None, "malformed")),
        (b'{"skills": {"disabled": ["a", 2]}}', (("a",), None, "malformed")),
        (b'{"skills": {"enabled": "yes"}}', ((), None, "malformed")),
        (b'{"skills": {"disabled": ["a",]}}', ((), None, "malformed")),
        (b"{not json", ((), None, "malformed")),
        (b"", ((), None, "malformed")),
        (b"[]", ((), None, "malformed")),
    ],
)
def test_gemini_settings_decoder_is_tolerant_only_where_vendor_is(
    body: bytes, expected: tuple[tuple[str, ...], bool | None, str | None]
) -> None:
    assert decode_gemini_settings_with_status(body) == expected


def test_gemini_settings_nesting_bound_comments_strings_and_decoder_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import skill_lens.core.config as config_module

    at_limit = "[" * 63 + "0" + "]" * 63
    over_limit = "[" * 64 + "0" + "]" * 64
    brackets = "[" * 2000 + "]" * 2000
    valid = (
        '// comment quote " and ' + brackets + "\n"
        '/* block quote " and ' + brackets + " */\n"
        "{\n"
        '  "skills": {"disabled": ["deploy"], "enabled": true},\n'
        '  "url": "https://example.test",\n'
        '  "note": ' + json.dumps('escaped "quotes" \\ slash ' + brackets) + ",\n"
        '  "extra": ' + at_limit + "\n"
        "}\n"
    ).encode()
    assert decode_gemini_settings_with_status(valid) == (("deploy",), True, None)
    rejected = ('// comment quote "\n{"ignored":' + over_limit + "}").encode()
    assert decode_gemini_settings_with_status(rejected) == ((), None, "malformed")
    deep = ('{"ignored":' + "[" * 10000 + "]" * 10000 + "}").encode()
    assert decode_gemini_settings_with_status(deep) == ((), None, "malformed")

    calls = 0
    original_loads = config_module.json.loads

    def counting_loads(*args: object, **kwargs: object) -> object:
        nonlocal calls
        calls += 1
        return original_loads(*args, **kwargs)

    monkeypatch.setattr(config_module.json, "loads", counting_loads)
    assert decode_gemini_settings_with_status(rejected) == ((), None, "malformed")
    assert calls == 0
    assert decode_gemini_settings_with_status(b'{"skills": {"enabled": false}}') == (
        (),
        False,
        None,
    )
    assert calls == 1

    def raise_recursion(*args: object, **kwargs: object) -> object:
        raise RecursionError

    monkeypatch.setattr(config_module.json, "loads", raise_recursion)
    assert decode_gemini_settings_with_status(b'{"skills": {"disabled": ["deploy"]}}') == (
        (),
        None,
        "malformed",
    )


def test_gemini_deep_settings_do_not_crash_resolve_or_capture(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    make_skill(project / ".gemini" / "skills" / "deploy", "deploy", "Gemini deploy.")
    write_text(
        home / ".gemini" / "settings.json",
        '{"ignored":' + "[" * 10000 + "]" * 10000 + "}",
    )
    controls = resolve_agent_controls(load_agent("gemini"), home, project)
    assert any("Malformed Gemini" in error for error in controls.errors)
    report = resolve_skill("deploy", "gemini", project, home)
    assert report.headline is HeadlineState.ACTIVE
    assert report.candidates[0].permission is PermissionEffect.UNKNOWN
    snapshot = capture_session(generation=1, home=home, cwd=project)
    assert snapshot.resolved_controls["gemini"].errors
    assert str(home / ".gemini" / "settings.json") in snapshot.config_inputs


def test_gemini_malformed_settings_mark_control_confidence_unknown(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    make_skill(home / ".gemini" / "skills" / "deploy", "deploy", "Gemini deploy.")
    write_text(home / ".gemini" / "settings.json", "{not json")
    controls = resolve_agent_controls(load_agent("gemini"), home, home)
    assert controls.errors
    assert any("malformed" in note.lower() for note in controls.notes)
    report = resolve_skill("deploy", "gemini", home, home)
    assert report.headline is HeadlineState.ACTIVE
    assert report.candidates[0].permission is PermissionEffect.UNKNOWN


def test_gemini_requires_frontmatter_name(mock_home: Path) -> None:
    home = mock_home.resolve()
    write_skill(
        home / ".gemini" / "skills" / "no-name",
        "---\ndescription: Missing name.\n---\n# Body\n",
    )
    report = resolve_skill("no-name", "gemini", home, home)
    assert report.headline is HeadlineState.INVALID
    candidate = report.candidates[0]
    assert candidate.loadability is LoadabilityStatus.INVALID
    assert "frontmatter name" in candidate.reason
    assert candidate.invocation.value == "none"


def test_gemini_sanitizes_special_name_characters_and_documents_root_skill_limit(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    make_skill(home / ".gemini" / "skills" / "ship", "tools:ship", "Colon skill.")
    report = resolve_skill("tools-ship", "gemini", home, home)
    assert report.headline is HeadlineState.ACTIVE
    assert report.candidates[0].installation.entrypoint_path == str(
        home / ".gemini" / "skills" / "ship"
    )
    assert resolve_skill("tools:ship", "gemini", home, home).found is False
    write_text(
        home / ".gemini" / "settings.json",
        '{"skills": {"disabled": ["tools-ship"]}}',
    )
    disabled = resolve_skill("tools-ship", "gemini", home, home)
    assert disabled.headline is HeadlineState.DISABLED
    assert disabled.candidates[0].rule_id == "gemini_skills_disabled"
    # The vendor loader globs a root SKILL.md too; directory-only static
    # discovery documents that unsupported form instead of claiming it.
    write_text(
        home / ".gemini" / "skills" / "SKILL.md",
        "---\nname: native\ndescription: Root skill.\n---\n# Body\n",
    )
    assert resolve_skill("native", "gemini", home, home).found is False
    toml = (REGISTRY_DIR / "gemini.toml").read_text(encoding="utf-8")
    assert "root `SKILL.md`" in toml


def test_searched_slot_one_argument_identity_names_sanitizes_gemini(
    mock_home: Path,
) -> None:
    from skill_lens.core.lookup import SearchedCandidateSlot, build_candidate_lookup

    home = mock_home.resolve()
    make_skill(home / ".gemini" / "skills" / "ship", "tools:ship", "Sample.")
    index = discover(home, home)
    lookup = build_candidate_lookup(index.entries)
    slots = [
        slot
        for slot in lookup.slots_for("tools-ship")
        if isinstance(slot, SearchedCandidateSlot) and slot.agent_id == "gemini"
    ]
    assert len(slots) == 1
    slot = slots[0]
    assert slot.frontmatter_name == "tools:ship"
    assert slot.identity_names("frontmatter_name") == {"tools-ship"}
    assert "tools:ship" not in slot.identity_names("frontmatter_name")
    raw_slots = [
        slot
        for slot in lookup.slots_for("tools:ship")
        if isinstance(slot, SearchedCandidateSlot) and slot.agent_id == "gemini"
    ]
    assert raw_slots
    assert raw_slots[0].identity_names("frontmatter_name") == {"tools-ship"}


def test_gemini_alias_reach_never_detects_or_breaks_other_agents(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    make_skill(home / ".agents" / "skills" / "shared", "shared", "Shared copy.")
    make_skill(project / ".agents" / "skills" / "proj", "proj", "Project shared copy.")
    report = build_scan_report(home, project)
    assert "gemini" not in report.summary.detected_agents
    assert "gemini" in next(row for row in report.skills if row.name == "shared").agents
    assert "gemini" in next(row for row in report.skills if row.name == "proj").agents
    why = resolve_skill("proj", "gemini", project, home)
    assert why.headline is HeadlineState.ACTIVE
    assert why.candidates[0].rule_id == "gemini_workspace_agent_skills_alias"
    filtered = build_scan_report(home, project, agents=("gemini",))
    assert filtered.skills
    assert filtered.summary.detected_agents == ()


def test_kiro_workspace_override_no_upward_walk_and_unrelated_workspace(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    nested = project / "packages" / "app"
    nested.mkdir(parents=True)
    other = home / "other"
    (other / ".git").mkdir(parents=True)
    make_skill(home / ".kiro" / "skills" / "deploy", "deploy", "Global Kiro copy.")
    make_skill(project / ".kiro" / "skills" / "deploy", "deploy", "Workspace Kiro copy.")

    workspace = resolve_skill("deploy", "kiro", project, home)
    assert workspace.headline is HeadlineState.ACTIVE
    active = next(c for c in workspace.candidates if c.state is HeadlineState.ACTIVE)
    assert active.installation.entrypoint_path == str(project / ".kiro" / "skills" / "deploy")
    assert any(c.state is HeadlineState.SHADOWED for c in workspace.candidates)

    # The workspace is the effective cwd, not an invented upward git-root walk.
    from_nested = resolve_skill("deploy", "kiro", nested, home)
    assert all(
        ".kiro/skills/deploy" in c.installation.entrypoint_path
        and "project" not in c.installation.entrypoint_path
        for c in from_nested.candidates
    )
    # An unrelated workspace sees only the global copy.
    unrelated = resolve_skill("deploy", "kiro", other, home)
    assert [c.installation.entrypoint_path for c in unrelated.candidates] == [
        str(home / ".kiro" / "skills" / "deploy")
    ]


def test_kiro_ignores_cli_only_shared_alias_and_custom_agent_assumptions(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    make_skill(home / ".agents" / "skills" / "shared", "shared", "Shared alias.")
    make_skill(project / ".agents" / "skills" / "proj-shared", "proj-shared", "Project alias.")
    make_skill(project / ".kiro" / "skills" / "native", "native", "Native Kiro skill.")
    # A custom-agent profile is not a default-agent root.
    write_text(
        project / ".kiro" / "agents" / "custom.json",
        '{"name": "custom", "resources": ["skill://.kiro/skills/*/SKILL.md"]}',
    )
    for lookup in ("shared", "proj-shared"):
        report = resolve_skill(lookup, "kiro", project, home)
        assert report.headline is HeadlineState.UNSEARCHED
        assert report.candidates
        assert all(c.state is HeadlineState.UNSEARCHED for c in report.candidates)
        assert all(c.rule_id == "kiro_search_roots" for c in report.candidates)
    scan = build_scan_report(home, project)
    native = next(row for row in scan.skills if row.name == "native")
    assert "kiro" in native.agents
    shared = next(row for row in scan.skills if row.name == "shared")
    assert "kiro" not in shared.agents


def test_kiro_name_directory_mismatch_and_missing_name_are_invalid(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    write_skill(
        project / ".kiro" / "skills" / "folder-name",
        "---\nname: declared-name\ndescription: Mismatch.\n---\n# Body\n",
    )
    write_skill(
        project / ".kiro" / "skills" / "no-name",
        "---\ndescription: Missing name.\n---\n# Body\n",
    )
    for lookup in ("folder-name", "declared-name"):
        report = resolve_skill(lookup, "kiro", project, home)
        assert report.found is True
        assert report.headline is HeadlineState.INVALID
        candidate = report.candidates[0]
        assert candidate.rule_id == "kiro_name_directory_mismatch"
        assert candidate.loadability is LoadabilityStatus.INVALID
        assert "match the folder name" in candidate.reason
    missing = resolve_skill("no-name", "kiro", project, home)
    assert missing.headline is HeadlineState.INVALID
    assert missing.candidates[0].rule_id == "kiro_name_directory_mismatch"
    assert missing.candidates[0].loadability is LoadabilityStatus.INVALID


def test_kiro_name_format_rules_and_matching_folder(mock_home: Path) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    for name in ("valid", "deploy-2", "a" * 64):
        make_skill(project / ".kiro" / "skills" / name, name, f"Valid {name}.")
        report = resolve_skill(name, "kiro", project, home)
        assert report.headline is HeadlineState.ACTIVE
        assert report.candidates[0].rule_id == "kiro_workspace_skills"
        assert report.candidates[0].loadability is LoadabilityStatus.LOADABLE
    for name in (
        "Bad_NAME",
        "UPPER",
        "under_score",
        "bad--name",
        "-leading",
        "trailing-",
        "a" * 65,
        "with space",
    ):
        make_skill(project / ".kiro" / "skills" / name, name, f"Invalid {name}.")
        report = resolve_skill(name, "kiro", project, home)
        assert report.headline is HeadlineState.INVALID, name
        candidate = report.candidates[0]
        assert candidate.rule_id == "kiro_name_format_invalid", name
        assert candidate.loadability is LoadabilityStatus.INVALID, name
        assert "lowercase letters, numbers and hyphens" in candidate.reason, name


def test_gemini_settings_captured_session_parity_and_sandbox_boundary(
    mock_home: Path, tmp_path: Path
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    make_skill(project / ".gemini" / "skills" / "deploy", "deploy", "Gemini deploy.")
    settings = project / ".gemini" / "settings.json"
    write_text(settings, '{"skills": {"disabled": ["deploy"]}}')
    registry = load_registry()
    index = discover(home, project, registry)
    entry = next(entry for entry in index.entries if entry.name == "deploy")
    live = resolve_skill("deploy", "gemini", project, home, index=index, registry=registry)
    assert live.headline is HeadlineState.DISABLED
    snapshot = capture_session(generation=1, home=home, cwd=project, registry=registry)
    assert str(settings) in snapshot.config_inputs
    assert snapshot.resolved_controls["gemini"].disabled_names == frozenset({"deploy"})
    frozen = snapshot_why(snapshot, canonical_key(entry), "gemini")
    assert frozen.headline is HeadlineState.DISABLED
    # A live edit after capture cannot change the frozen answer.
    write_text(settings, '{"skills": {"disabled": []}}')
    assert resolve_skill("deploy", "gemini", project, home).headline is HeadlineState.ACTIVE
    assert snapshot_why(snapshot, canonical_key(entry), "gemini").headline is HeadlineState.DISABLED

    # Workspace settings outside the active sandbox are never read.
    external = tmp_path / "outside-workspace"
    external.mkdir()
    write_text(external / ".gemini" / "settings.json", '{"skills": {"disabled": ["deploy"]}}')
    controls = resolve_agent_controls(load_agent("gemini"), home, external)
    assert controls.disabled_names == frozenset()
    assert controls.errors == ()


def test_new_agents_check_doctor_search_compare_matrix_and_changes_inputs(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    make_skill(home / ".gemini" / "skills" / "gem", "gem", "Gemini searchable token.")
    make_skill(project / ".kiro" / "skills" / "kir", "kir", "Kiro searchable token.")
    make_skill(home / ".claude" / "skills" / "shared-name", "shared-name", "Shared.")

    doctor = build_doctor_report(home, project)
    assert not any(f.code == "registry_uncited_agent" for f in doctor.findings)
    assert any(f.rule_id == "doctor_registry_evidence" for f in doctor.findings) is False

    hits = build_search_report("searchable", home, project)
    assert {hit.name for hit in hits.results} == {"gem", "kir"}
    assert {agent for hit in hits.results for agent in hit.agents} >= {"gemini", "kiro"}

    matrix = build_matrix_report(home, project)
    assert {"gemini", "kiro"} <= set(matrix.agents)

    compare = build_compare_report("gemini", "kiro", home, project)
    relations = {entry.name: entry.relation.value for entry in compare.entries}
    assert relations["gem"] == "only_a"
    assert relations["kir"] == "only_b"

    report = build_report(home, project)
    report_agents = {agent["id"] for agent in report.agents}
    assert len(report.agents) == 12
    assert {"gemini", "kiro"} <= report_agents

    # Core registry has exactly 12 entries including both new ids.
    assert {"gemini", "kiro"} <= set(load_registry())
