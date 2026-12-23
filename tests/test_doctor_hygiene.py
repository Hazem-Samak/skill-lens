"""Phase 3 Doctor hygiene checks (#18): positive, negative and boundary cases."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

import skill_lens.core.doctor as doctor_module
from skill_lens.core.config import (
    CLAUDE_LISTING_BUDGET_ENV,
    decode_claude_listing_policy,
    decode_claude_settings_with_status,
    decode_opencode_permissions_with_status,
    resolve_agent_controls,
)
from skill_lens.core.discovery import discover
from skill_lens.core.doctor import build_doctor_report
from skill_lens.models.doctor import DoctorFinding
from skill_lens.models.enums import Evidence, Severity
from skill_lens.registry.loader import load_registry
from tests.fixtures.builders import (
    make_skill,
    relative_symlink,
    skill_markdown,
    symlink,
    write_skill,
    write_text,
)
from tests.fixtures.farm import build_acceptance_farm


def _by_code(report, code: str) -> list[DoctorFinding]:
    return [finding for finding in report.findings if finding.code == code]


def _finding(report, code: str, *, contains: str | None = None) -> DoctorFinding:
    matches = _by_code(report, code)
    if contains is not None:
        matches = [
            finding
            for finding in matches
            if contains in finding.message or contains in (finding.detail or "")
        ]
    assert matches, f"missing {code} ({contains!r}) in {[f.code for f in report.findings]}"
    return matches[0]


# --- Standard metadata checks (#18.1-3) -------------------------------------


def test_name_folder_mismatch_explains_identity_rules_and_uses_canonical_folder(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    canonical = home / ".agents" / "skills" / "real-name"
    make_skill(canonical, "declared-name", "Mismatch.")
    symlink(canonical, home / ".claude" / "skills" / "alias-folder")
    alias = home / ".claude" / "skills" / "alias-folder"
    # An alias whose own folder name differs from the target must not create noise:
    # the actual target folder is real-name, and the declared header is declared-name.
    finding = _finding(
        build_doctor_report(home, home), "name_folder_mismatch", contains="real-name"
    )
    assert finding.severity is Severity.INFO
    assert finding.rule_id == "doctor_name_folder_mismatch"
    assert finding.evidence is Evidence.DOCUMENTED
    assert finding.suggestion
    assert "declared-name" in finding.message
    assert "header" in finding.message and "folder" in finding.message
    assert "claude" in finding.message and "by both" in finding.message
    assert "codex" in finding.message and "by header" in finding.message
    assert str(alias) not in finding.message
    assert finding.path == "~/.claude/skills/alias-folder"


def test_name_folder_mismatch_excludes_matching_and_standalone_skills(mock_home: Path) -> None:
    home = mock_home.resolve()
    make_skill(home / ".claude" / "skills" / "same-name", "same-name", "Matching.")
    standalone = home / ".gemini" / "config" / "skills" / "single.md"
    write_skill(
        standalone.parent,
        skill_markdown("other-name", "Standalone."),
        filename="single.md",
    )
    report = build_doctor_report(home, home)
    assert _by_code(report, "name_folder_mismatch") == []


@pytest.mark.parametrize(
    ("name", "invalid"),
    [
        ("a", False),
        ("a" * 64, False),
        ("café", False),
        ("技能-审查", False),
        ("a-b", False),
        ("Bad", True),
        ("É", True),
        ("bad_name", True),
        ("-leading", True),
        ("trailing-", True),
        ("double--hyphen", True),
        ("a" * 65, True),
        ("has space", True),
    ],
)
def test_name_format_invalid_boundaries_and_unicode(
    mock_home: Path, name: str, invalid: bool
) -> None:
    home = mock_home.resolve()
    skill = home / ".claude" / "skills" / f"fmt-{abs(hash(name)) % 100000}"
    make_skill(skill, name, "Fine.")
    findings = _by_code(build_doctor_report(home, home), "name_format_invalid")
    assert bool(findings) is invalid, (name, findings)
    if findings:
        finding = findings[0]
        assert finding.severity is Severity.INFO
        assert finding.rule_id == "doctor_name_format_invalid"
        assert finding.evidence is Evidence.DOCUMENTED
        assert name in finding.message
        assert finding.suggestion


def test_name_format_invalid_skips_unreadable_malformed_and_missing_description(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    write_text(
        home / ".claude" / "skills" / "bad-yaml" / "SKILL.md",
        "---\nname: Bad_Name\ndescription: [\n---\nbody\n",
    )
    write_text(
        home / ".claude" / "skills" / "missing-desc" / "SKILL.md",
        "---\nname: Bad_Name\n---\nbody\n",
    )
    (home / ".claude" / "skills" / "binary" / "SKILL.md").parent.mkdir(parents=True)
    (home / ".claude" / "skills" / "binary" / "SKILL.md").write_bytes(b"\xff\xfe\x00")
    report = build_doctor_report(home, home)
    assert _by_code(report, "name_format_invalid") == []
    assert _by_code(report, "description_too_long") == []


def test_description_too_long_counts_characters_and_boundaries(mock_home: Path) -> None:
    home = mock_home.resolve()
    make_skill(home / ".claude" / "skills" / "at-limit", "at-limit", "x" * 1_024)
    make_skill(home / ".claude" / "skills" / "over-limit", "over-limit", "x" * 1_025)
    make_skill(home / ".claude" / "skills" / "multibyte-ok", "multibyte-ok", "é" * 1_024)
    make_skill(home / ".claude" / "skills" / "multibyte-over", "multibyte-over", "é" * 1_025)
    report = build_doctor_report(home, home)
    findings = _by_code(report, "description_too_long")
    details = {finding.detail for finding in findings}
    assert details == {"chars=1025"}
    assert len(findings) == 2
    for finding in findings:
        assert finding.severity is Severity.WARNING
        assert finding.rule_id == "doctor_description_too_long"
        assert finding.evidence is Evidence.DOCUMENTED
        assert "1,025" in finding.message
        assert finding.suggestion == "Shorten the description to 1,024 characters or fewer."


# --- never_wins (#18.4) -----------------------------------------------------


def test_never_wins_flags_only_a_provably_always_shadowed_copy(mock_home: Path) -> None:
    home = mock_home.resolve()
    make_skill(home / ".grok" / "skills" / "dup", "dup", "User wins.")
    make_skill(home / ".grok" / "bundled" / "skills" / "dup", "dup", "Bundled loses.")
    report = build_doctor_report(home, home)
    findings = _by_code(report, "never_wins")
    assert len(findings) == 1
    finding = findings[0]
    assert finding.severity is Severity.INFO
    assert finding.rule_id == "doctor_never_wins"
    assert finding.evidence is Evidence.EMPIRICAL
    assert finding.suggestion is None
    assert "always shadowed" in finding.message
    assert finding.path.endswith(".grok/bundled/skills/dup")
    assert finding.detail == "agents=grok"


def test_never_wins_is_prevented_by_alias_win_coexist_disabled_or_invalid(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    # Winning / coexisting alternative: codex merges its own folder with shared.
    make_skill(home / ".codex" / "skills" / "next", "next", "Codex copy.")
    make_skill(home / ".agents" / "skills" / "next", "next", "Shared copy.")
    # Multiple aliases: the losing plugin copy also has an active Claude alias.
    plugin = home / ".codex" / ".tmp" / "plugins" / "plug" / "skills" / "alias-win"
    make_skill(plugin, "alias-win", "Plugin copy.")
    make_skill(home / ".agents" / "skills" / "alias-win", "alias-win", "Shared copy.")
    symlink(plugin, home / ".claude" / "skills" / "alias-win")
    # Disabled top copy: shared copy disabled for codex leaves the plugin copy active.
    plugin_disabled = home / ".codex" / ".tmp" / "plugins" / "plug" / "skills" / "unblocked"
    make_skill(plugin_disabled, "unblocked", "Plugin copy.")
    shared_unblocked = home / ".agents" / "skills" / "unblocked"
    make_skill(shared_unblocked, "unblocked", "Shared copy.")
    write_text(
        home / ".codex" / "config.toml",
        '[[skills.config]]\npath = "' + str(shared_unblocked).replace("\\", "\\\\") + '"\n'
        "enabled = false\n",
    )
    # Invalid top copy: only active valid copies win; invalid plugin copy is not shadowed.
    make_skill(home / ".agents" / "skills" / "invalid", "invalid", "Shared copy.")
    write_text(
        home / ".codex" / ".tmp" / "plugins" / "plug" / "skills" / "invalid" / "SKILL.md",
        "---\nname: invalid\ndescription: [\n---\n",
    )
    report = build_doctor_report(home, home)
    assert _by_code(report, "never_wins") == []


def test_never_wins_skips_unknown_controls_on_frozen_index(mock_home: Path) -> None:
    home = mock_home.resolve()
    make_skill(home / ".agents" / "skills" / "dup", "dup", "Shared.")
    make_skill(
        home / ".codex" / ".tmp" / "plugins" / "plug" / "skills" / "dup",
        "dup",
        "Plugin.",
    )
    from skill_lens.core.snapshot_models import FrozenDiscoveryIndex

    index = discover(home, home)
    frozen = FrozenDiscoveryIndex(
        home=index.home,
        cwd=index.cwd,
        entries=tuple(index.entries),
        unreadable_roots=tuple(index.unreadable_roots),
    )
    assert _by_code(build_doctor_report(home, home, index=frozen), "never_wins") == []


def test_never_wins_ambiguous_equal_rank_copy_is_not_flagged(mock_home: Path) -> None:
    home = mock_home.resolve()
    from skill_lens.core.discovery import DiscoveredEntry, DiscoveryIndex, RootHit
    from skill_lens.models.enums import ParseStatus, Scope
    from skill_lens.models.parsing import CanonicalResult, CanonicalStatus, ParseResult
    from skill_lens.registry.loader import AgentDefinition
    from tests.fixtures.builders import write_skill

    agent = AgentDefinition(
        id="custom",
        name="Custom",
        identity_source="directory_name",
        collision_policy="Shadow",
        policy_evidence=Evidence.EMPIRICAL,
        coexist_policy="shadow",
        walk_boundary="git_root",
        unsearched_rule_id="custom_roots",
        roots=(),
    )
    entries = []
    for idx in (1, 2):
        path = home / f"skill{idx}"
        write_skill(path, skill_markdown("dup", "Dup."))
        hit = RootHit(
            agent_id="custom",
            root_id=f"r{idx}",
            rank=50,
            rule_id="custom_rule",
            evidence="empirical",
            scope=Scope.USER,
            entrypoint_path=str(path),
            is_file=False,
        )
        entries.append(
            DiscoveredEntry(
                entrypoint_path=str(path),
                name="dup",
                is_file=False,
                is_symlink=False,
                canonical=CanonicalResult(
                    status=CanonicalStatus.OK,
                    entrypoint_path=str(path),
                    resolved_path=str(path.resolve()),
                    is_symlink=False,
                ),
                parse=ParseResult(
                    status=ParseStatus.VALID,
                    directory_name="dup",
                    body="# Body\n",
                    frontmatter_name="dup",
                    description="Dup.",
                    source_path=str(path / "SKILL.md"),
                ),
                content_hash="sha256:" + "a" * 64,
                hits=(hit,),
                entrypoint_paths=(str(path),),
            )
        )
    # Give the custom agent two searched roots at equal rank so resolution is ambiguous.
    from dataclasses import replace

    from skill_lens.registry.loader import AgentRoot

    roots = (
        AgentRoot(
            id="r1",
            kind="global",
            path="skill1",
            scope=Scope.USER,
            rank=50,
            rule_id="custom_rule",
            evidence=Evidence.EMPIRICAL,
        ),
        AgentRoot(
            id="r2",
            kind="global",
            path="skill2",
            scope=Scope.USER,
            rank=50,
            rule_id="custom_rule",
            evidence=Evidence.EMPIRICAL,
        ),
    )
    agent = replace(agent, roots=roots)
    index = DiscoveryIndex(home=str(home), cwd=str(home), entries=entries)
    report = build_doctor_report(home, home, index=index, registry={"custom": agent})
    assert _by_code(report, "never_wins") == []


def test_never_wins_skips_uncertain_controls_and_keeps_empty_config(mock_home: Path) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    make_skill(home / ".config" / "opencode" / "skills" / "dup", "dup", "User dup.")
    make_skill(project / ".opencode" / "skills" / "dup", "dup", "Project dup.")
    config = home / ".config" / "opencode" / "opencode.json"
    write_text(config, "{}")
    findings = _by_code(build_doctor_report(home, project), "never_wins")
    assert len(findings) == 1
    assert findings[0].path == "~/.config/opencode/skills/dup"
    assert findings[0].detail == "agents=opencode"

    write_text(config, '{"permissions":')
    assert _by_code(build_doctor_report(home, project), "never_wins") == []
    write_text(
        config,
        json.dumps({"permissions": [{"action": "skill", "resource": "dup", "effect": "deny"}]}),
    )
    assert _by_code(build_doctor_report(home, project), "never_wins") == []


def test_deep_claude_and_opencode_json_are_malformed_and_doctor_does_not_crash(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    make_skill(home / ".config" / "opencode" / "skills" / "dup", "dup", "Opencode dup.")
    config = home / ".config" / "opencode" / "opencode.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text('{"extra":' + "[" * 10000 + "]" * 10000 + "}", encoding="utf-8")
    deep = b'{"extra":' + b"[" * 10000 + b"]" * 10000 + b"}"
    assert decode_opencode_permissions_with_status(deep) == ([], [], "malformed")
    assert decode_claude_settings_with_status(deep) == ({}, "malformed")
    assert decode_claude_listing_policy(deep).error == "malformed"

    from skill_lens.cli import app
    from tests.fixtures.plain_runner import PlainRunner

    result = PlainRunner().invoke(
        app, ["doctor", "--sandbox", str(home), "--cwd", str(home), "--json"]
    )
    assert result.exit_code == 0, result.stdout + result.stderr
    payload = json.loads(result.stdout)
    assert payload["findings"]
    assert all(finding["code"] != "never_wins" for finding in payload["findings"])


def test_claude_and_opencode_decoders_treat_decoder_recursion_as_malformed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import skill_lens.core.config as config_module

    def raise_recursion(*args: object, **kwargs: object) -> object:
        raise RecursionError

    monkeypatch.setattr(config_module.json, "loads", raise_recursion)
    assert decode_claude_settings_with_status(b'{"ok":true}') == ({}, "malformed")
    assert decode_opencode_permissions_with_status(b'{"ok":true}') == ([], [], "malformed")
    assert decode_claude_listing_policy(b'{"ok":true}').error == "malformed"


def test_claude_and_opencode_decoders_check_nesting_before_json_loads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import skill_lens.core.config as config_module

    calls = 0
    original_loads = config_module.json.loads

    def counting_loads(*args: object, **kwargs: object) -> object:
        nonlocal calls
        calls += 1
        return original_loads(*args, **kwargs)

    monkeypatch.setattr(config_module.json, "loads", counting_loads)
    over_limit = b'{"extra":' + b"[" * 64 + b"0" + b"]" * 64 + b"}"
    assert decode_claude_settings_with_status(over_limit) == ({}, "malformed")
    assert decode_claude_listing_policy(over_limit).error == "malformed"
    assert decode_opencode_permissions_with_status(over_limit) == ([], [], "malformed")
    assert calls == 0
    assert decode_claude_settings_with_status(b'{"ok":true}') == ({}, None)
    assert decode_claude_listing_policy(b'{"ok":true}').error is None
    assert decode_opencode_permissions_with_status(b'{"ok":true}') == ([], [], None)
    assert calls == 3


def test_claude_and_opencode_settings_enforce_64_container_nesting_bound() -> None:
    # The root object counts as the first container.
    arrays_at_limit = "[" * 63 + "0" + "]" * 63
    arrays_over_limit = "[" * 64 + "0" + "]" * 64
    claude_allowed = ('{"skillOverrides":{"dup":"off"},"extra":' + arrays_at_limit + "}").encode()
    claude_rejected = (
        '{"skillOverrides":{"dup":"off"},"extra":' + arrays_over_limit + "}"
    ).encode()
    assert decode_claude_settings_with_status(claude_allowed) == ({"dup": "off"}, None)
    assert decode_claude_settings_with_status(claude_rejected) == ({}, "malformed")

    listing_prefix = '{"env":{"' + CLAUDE_LISTING_BUDGET_ENV + '":"900"},"extra":'
    listing_allowed = (listing_prefix + arrays_at_limit + "}").encode()
    listing_rejected = (listing_prefix + arrays_over_limit + "}").encode()
    allowed_policy = decode_claude_listing_policy(listing_allowed)
    assert allowed_policy.error is None
    assert allowed_policy.char_budget == 900
    assert allowed_policy.char_budget_seen is True
    assert allowed_policy.char_budget_invalid is False
    rejected_policy = decode_claude_listing_policy(listing_rejected)
    assert rejected_policy.error == "malformed"
    assert rejected_policy.char_budget is None

    opencode_prefix = (
        '{"permissions":[{"action":"skill","resource":"dup","effect":"deny"}],"extra":'
    )
    opencode_allowed = (opencode_prefix + arrays_at_limit + "}").encode()
    opencode_rejected = (opencode_prefix + arrays_over_limit + "}").encode()
    rules, unsupported, status = decode_opencode_permissions_with_status(opencode_allowed)
    assert [(rule.resource, rule.effect) for rule in rules] == [("dup", "deny")]
    assert unsupported == []
    assert status is None
    assert decode_opencode_permissions_with_status(opencode_rejected) == ([], [], "malformed")


def test_claude_and_opencode_settings_ignore_brackets_in_jsonc_comments_and_strings() -> None:
    brackets = "[" * 2_000 + "]" * 2_000
    note = 'escaped "quotes" and \\ slash ' + brackets
    valid = (
        '// line comment with a quote " and ' + brackets + "\n"
        '/* block comment with a quote " and ' + brackets + " */\n"
        "{\n"
        f'  "env": {{"{CLAUDE_LISTING_BUDGET_ENV}": "900"}},\n'
        '  "skillOverrides": {"dup": "off"},\n'
        '  "note": ' + json.dumps(note) + ",\n"
        '  "extra": ' + "[" * 63 + "0" + "]" * 63 + ",\n"
        "}\n"
    ).encode()
    assert decode_claude_settings_with_status(valid) == ({"dup": "off"}, None)
    assert decode_opencode_permissions_with_status(valid) == ([], [], None)
    policy = decode_claude_listing_policy(valid)
    assert policy.error is None
    assert policy.char_budget == 900

    over_limit = (
        '// comment with a quote " and brackets ' + brackets + "\n"
        '{"extra":' + "[" * 64 + "0" + "]" * 64 + "}"
    ).encode()
    assert decode_claude_settings_with_status(over_limit) == ({}, "malformed")
    assert decode_opencode_permissions_with_status(over_limit) == ([], [], "malformed")
    assert decode_claude_listing_policy(over_limit).error == "malformed"


# --- uneven_farm (#18.5) ----------------------------------------------------


def test_uneven_farm_reports_missing_participating_agent_but_skips_nonparticipants(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    library = home / ".agents" / "skills"
    shared = library / "shared"
    make_skill(shared, "shared", "Shared.")
    other = library / "other"
    make_skill(other, "other", "Other.")
    relative_symlink(shared, home / ".claude" / "skills" / "shared")
    relative_symlink(shared, home / ".pi" / "agent" / "skills" / "shared")
    relative_symlink(other, home / ".qoder" / "skills" / "other")
    # codex reaches the shared library directly; it is not a participating link farm.
    report = build_doctor_report(home, home)
    findings = _by_code(report, "uneven_farm")
    assert len(findings) == 1
    by_name = {finding.detail: finding for finding in findings}
    assert any("missing=qoder" in detail for detail in by_name)
    finding = next(f for f in findings if "'shared'" in f.message)
    assert finding.severity is Severity.INFO
    assert finding.rule_id == "doctor_uneven_farm"
    assert finding.evidence is Evidence.EMPIRICAL
    assert finding.suggestion is None
    assert "linked for claude, pi" in finding.message
    assert "missing for qoder" in finding.message
    assert "codex" not in finding.message


def test_uneven_farm_even_farm_and_direct_shared_discovery_quiet(mock_home: Path) -> None:
    home = mock_home.resolve()
    build_acceptance_farm(home)
    report = build_doctor_report(home, home)
    assert _by_code(report, "uneven_farm") == []


def test_uneven_farm_skips_incomplete_observations(mock_home: Path) -> None:
    home = mock_home.resolve()
    library = home / ".agents" / "skills"
    shared = library / "shared"
    make_skill(shared, "shared", "Shared.")
    other = library / "other"
    make_skill(other, "other", "Other.")
    relative_symlink(shared, home / ".claude" / "skills" / "shared")
    relative_symlink(shared, home / ".pi" / "agent" / "skills" / "shared")
    relative_symlink(other, home / ".qoder" / "skills" / "other")
    index = discover(home, home)
    from dataclasses import replace

    from skill_lens.core.discovery import UnreadableRoot

    index.entries = [replace(index.entries[0], traversal_complete=False), *index.entries[1:]]
    index.unreadable_roots.append(
        UnreadableRoot(
            agent_id="qoder",
            root_id="qoder_global",
            path=str(home / ".qoder" / "skills"),
            detail="permission_denied",
        )
    )
    assert _by_code(build_doctor_report(home, home, index=index), "uneven_farm") == []


# --- broken_reference (#18.6) ----------------------------------------------


def test_broken_reference_matches_only_clear_local_targets(mock_home: Path) -> None:
    home = mock_home.resolve()
    skill = home / ".claude" / "skills" / "refs"
    body = (
        "# Instructions\n"
        "Missing [guide](references/GUIDE.md#intro) and [again](references/GUIDE.md#other).\n"
        "Quoted 'scripts/missing.sh' and \"scripts/gone.py\".\n"
        'Present [script](scripts/run.sh) and "scripts/run.sh".\n'
        "Ignore [url](https://example.com/a.py), [abs](/etc/a.py), [up](../x.py), "
        "[mail](mailto:a@b.com), "
        '"a@b.com", [git](.git/config.py), "".\n'
        'Ignore "linkdir/run.sh", "linkfile.py", "unclear/noext", plain.sh.\n'
        "[ref]: references/DEF.md\n"
    )
    make_skill(skill, "refs", "Refs.", body=body)
    (skill / "scripts").mkdir()
    (skill / "scripts" / "run.sh").write_text("echo hi\n", encoding="utf-8")
    (skill / ".git").mkdir()
    (skill / ".git" / "config.py").write_text("x\n", encoding="utf-8")
    symlink(skill / "scripts", skill / "linkdir")
    symlink(skill / "scripts" / "run.sh", skill / "linkfile.py")
    report = build_doctor_report(home, home)
    findings = _by_code(report, "broken_reference")
    details = sorted(finding.detail or "" for finding in findings)
    assert details == [
        "missing=references/DEF.md",
        "missing=references/GUIDE.md",
        "missing=scripts/gone.py",
        "missing=scripts/missing.sh",
    ]
    for finding in findings:
        assert finding.severity is Severity.WARNING
        assert finding.rule_id == "doctor_broken_reference"
        assert finding.evidence is Evidence.EMPIRICAL
        assert finding.suggestion
        assert "missing" in finding.message
        assert finding.path == "~/.claude/skills/refs"


@pytest.mark.parametrize(
    "body",
    [
        'Use version "1.2.3" or later.\n',
        '[docs](https://example.com "example.com")\n',
        '[docs](https://example.com "examples/title.md")\n',
        "escaped literal \\[link](examples/missing.md)\n",
        'Match files with "scripts/*.py".\n',
        '```json\n{\n  "version": "1.2.3",\n  "path": "examples/missing.md"\n}\n```\n',
        'Inline example `[link](examples/missing.md)` and `"1.2.3"`.\n',
    ],
)
def test_broken_reference_rejects_ambiguous_quoted_glob_escaped_titles_and_examples(
    mock_home: Path, body: str
) -> None:
    home = mock_home.resolve()
    make_skill(home / ".claude" / "skills" / "dup", "dup", "Dup.", body=body)
    report = build_doctor_report(home, home)
    assert _by_code(report, "broken_reference") == []


@pytest.mark.parametrize(
    "body",
    [
        '[doc]: https://example.com "docs/v2.md"\n',
        "````markdown\n```md\n[guide](sample.md)\n```\n[also-inside](inside-again.md)\n````\n",
        "Paragraph.\n\n    [example](examples/foo.md)\n",
        'Use class "pathlib.Path".\n',
    ],
    ids=["definition-title", "nested-fence", "indented-code", "lone-dotted-identifier"],
)
def test_broken_reference_excludes_definition_titles_nested_fences_code_and_dotted_identifiers(
    mock_home: Path, body: str
) -> None:
    from skill_lens.cli import app
    from tests.fixtures.plain_runner import PlainRunner

    home = mock_home.resolve()
    make_skill(home / ".claude" / "skills" / "safe", "safe", "Safe.", body=body)
    report = build_doctor_report(home, home)
    assert _by_code(report, "broken_reference") == []
    result = PlainRunner().invoke(
        app, ["doctor", "--sandbox", str(home), "--cwd", str(home), "--fail-on", "warning"]
    )
    assert result.exit_code == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    "body",
    [
        'Read "$HOME/docs/guide.md".\n',
        'Read "$PROJECT_DIR/docs/guide.md".\n',
        "[guide](docs/(old.md)/guide.md)\n",
        '[guide](https://site.test/a(b) "docs/guide.md")\n',
        "Use `multi\n[x](demo.md)\nline`\n",
    ],
    ids=[
        "home-variable",
        "project-variable",
        "balanced-parentheses",
        "link-title",
        "multiline-code",
    ],
)
def test_broken_reference_skips_dynamic_multiline_and_nested_link_cases(
    mock_home: Path, body: str
) -> None:
    from skill_lens.cli import app
    from tests.fixtures.plain_runner import PlainRunner

    home = mock_home.resolve()
    skill = home / ".claude" / "skills" / "safe"
    make_skill(skill, "safe", "Safe.", body=body)
    if "docs/(old.md)/guide.md" in body:
        nested = skill / "docs" / "(old.md)"
        nested.mkdir(parents=True)
        (nested / "guide.md").write_text("guide\n", encoding="utf-8")
    assert _by_code(build_doctor_report(home, home), "broken_reference") == []
    result = PlainRunner().invoke(
        app,
        [
            "doctor",
            "--sandbox",
            str(home),
            "--cwd",
            str(home),
            "--fail-on",
            "warning",
            "--json",
        ],
    )
    assert result.exit_code == 0, result.stdout + result.stderr
    payload = json.loads(result.stdout)
    assert all(finding["code"] != "broken_reference" for finding in payload["findings"])


@pytest.mark.parametrize(
    "body",
    [
        "Press \\` for the console and read [guide](docs/guide.md).\n",
        "Press \\` for the console.\n\nRead [guide](docs/guide.md).\n",
        "Run `sample\n\n## Next\n[guide](docs/guide.md).\n",
        "To open a fence, type ` ``` `, then read [guide](docs/guide.md).\n",
        "Use `multi\n`` still inside [blocked](blocked.md)\nline` then [guide](docs/guide.md).\n",
    ],
    ids=[
        "escaped-backtick-same-line",
        "escaped-backtick-paragraph",
        "blank-paragraph-reset",
        "triple-run-inside-single-code",
        "longer-closing-run-skipped",
    ],
)
def test_broken_reference_finds_cli_warning_after_inline_code_edge_cases(
    mock_home: Path, body: str
) -> None:
    from skill_lens.cli import app
    from tests.fixtures.plain_runner import PlainRunner

    home = mock_home.resolve()
    make_skill(home / ".claude" / "skills" / "demo", "demo", "Sample.", body=body)
    result = PlainRunner().invoke(
        app,
        [
            "doctor",
            "--sandbox",
            str(home),
            "--cwd",
            str(home),
            "--fail-on",
            "warning",
            "--json",
        ],
    )
    assert result.exit_code == 1, result.stdout + result.stderr
    payload = json.loads(result.stdout)
    refs = [finding for finding in payload["findings"] if finding["code"] == "broken_reference"]
    assert [finding["detail"] for finding in refs] == ["missing=docs/guide.md"]


def test_broken_reference_inline_code_spans_require_exact_closing_run() -> None:
    from skill_lens.core.doctor import _iter_inline_code_spans, _iter_reference_targets

    line = "`a```b` then [x](demo.md)"
    assert list(_iter_inline_code_spans(line)) == [(0, 7)]
    assert list(_iter_reference_targets(line)) == ["demo.md"]


def test_broken_reference_masker_skips_escaped_comment_openers() -> None:
    from skill_lens.core.doctor import _iter_reference_targets, _mask_html_comments

    line = "Use \\<!-- escaped [a](a.md) and \\\\<!-- [b](b.md) --> [c](c.md)"
    masked, unclosed = _mask_html_comments(line)
    assert not unclosed
    assert "\\<!-- escaped [a](a.md)" in masked
    assert "[b](b.md)" not in masked
    assert "[c](c.md)" in masked
    assert list(_iter_reference_targets(line)) == ["a.md", "c.md"]


@pytest.mark.parametrize(
    ("body", "expected_detail"),
    [
        (
            "> ~~~markdown\n> > ~~~\n> [example](demo.md)\n> ~~~\n> See [guide](docs/guide.md).\n",
            "missing=docs/guide.md",
        ),
        (
            "> ~~~markdown\n> > ~~~\n> [example](demo.md)\n> ~~~\n",
            None,
        ),
    ],
    ids=["deeper-quoted-fence-literal", "closed-fence-has-no-link"],
)
def test_broken_reference_quoted_fence_closes_only_at_opening_depth(
    mock_home: Path, body: str, expected_detail: str | None
) -> None:
    from skill_lens.cli import app
    from tests.fixtures.plain_runner import PlainRunner

    home = mock_home.resolve()
    make_skill(home / ".claude" / "skills" / "demo", "demo", "Sample.", body=body)
    report_details = [
        finding.detail for finding in _by_code(build_doctor_report(home, home), "broken_reference")
    ]
    result = PlainRunner().invoke(
        app,
        [
            "doctor",
            "--sandbox",
            str(home),
            "--cwd",
            str(home),
            "--fail-on",
            "warning",
            "--json",
        ],
    )
    payload = json.loads(result.stdout)
    cli_details = [
        finding["detail"]
        for finding in payload["findings"]
        if finding["code"] == "broken_reference"
    ]
    expected = [] if expected_detail is None else [expected_detail]
    assert report_details == expected
    assert cli_details == expected
    assert result.exit_code == (0 if expected_detail is None else 1), result.stdout + result.stderr


@pytest.mark.parametrize(
    "body",
    [
        '[ref]: https://example.com\n  "docs/v2.md"\n\nHere is [ref].\n',
        "> ~~~markdown\n> [example](demo.md)\n> ~~~\n",
        "<!-- [example](demo.md) -->\n",
        "<!--\n[example](demo.md)\n-->\n",
        "<!-- `literal` [example](demo.md) -->\n",
    ],
    ids=[
        "continuation-title",
        "quoted-fence",
        "html-comment",
        "multiline-html-comment",
        "comment-with-backticks",
    ],
)
def test_broken_reference_excludes_comment_quote_and_title_contexts(
    mock_home: Path, body: str
) -> None:
    from skill_lens.cli import app
    from tests.fixtures.plain_runner import PlainRunner

    home = mock_home.resolve()
    make_skill(home / ".claude" / "skills" / "sample", "sample", "Sample.", body=body)
    assert _by_code(build_doctor_report(home, home), "broken_reference") == []
    result = PlainRunner().invoke(
        app,
        [
            "doctor",
            "--sandbox",
            str(home),
            "--cwd",
            str(home),
            "--fail-on",
            "warning",
            "--json",
        ],
    )
    assert result.exit_code == 0, result.stdout + result.stderr
    payload = json.loads(result.stdout)
    assert all(finding["code"] != "broken_reference" for finding in payload["findings"])


@pytest.mark.parametrize(
    "body",
    [
        "Type `<!--` to start a comment.\n\nRead [guide](docs/guide.md).\n",
        "    <!--\n\nRead [guide](docs/guide.md).\n",
        "> ~~~markdown\n> [example](demo.md)\n\nRead [guide](docs/guide.md).\n",
        '[ref]: https://example.com\n\n"docs/guide.md"\n',
        "Use \\<!-- to start a comment.\n\nRead [guide](docs/guide.md).\n",
        "> > ~~~markdown\n> > [example](demo.md)\n>\n> See [guide](docs/guide.md).\n",
    ],
    ids=[
        "inline-code-comment-opener",
        "indented-code-comment-opener",
        "quoted-fence-leaves-quote",
        "blank-expires-definition-title",
        "escaped-comment-opener",
        "nested-quoted-fence-leaves-quote",
    ],
)
def test_broken_reference_cli_warns_after_code_comment_and_title_edges(
    mock_home: Path, body: str
) -> None:
    from skill_lens.cli import app
    from tests.fixtures.plain_runner import PlainRunner

    home = mock_home.resolve()
    make_skill(home / ".claude" / "skills" / "demo", "demo", "Sample.", body=body)
    report = build_doctor_report(home, home)
    assert [finding.detail for finding in _by_code(report, "broken_reference")] == [
        "missing=docs/guide.md"
    ]
    result = PlainRunner().invoke(
        app,
        [
            "doctor",
            "--sandbox",
            str(home),
            "--cwd",
            str(home),
            "--fail-on",
            "warning",
            "--json",
        ],
    )
    assert result.exit_code == 1, result.stdout + result.stderr
    payload = json.loads(result.stdout)
    refs = [finding for finding in payload["findings"] if finding["code"] == "broken_reference"]
    assert [finding["detail"] for finding in refs] == ["missing=docs/guide.md"]


def test_broken_reference_preserves_prose_quotes_and_local_definition_targets(
    mock_home: Path,
) -> None:
    from skill_lens.cli import app
    from tests.fixtures.plain_runner import PlainRunner

    home = mock_home.resolve()
    body = (
        '[ref]: scripts/missing.md\n  "docs/v2.md"\n'
        "> See [quote-real](quote.md).\n"
        "> ~~~\n> [ignored](ignored.md)\n> ~~~\n"
        "<!-- [ignored](ignored.md) -->\n"
        "Before [before](before.md) <!-- [ignored](ignored.md) -->\n"
        "After [after](after.md).\n"
    )
    make_skill(home / ".claude" / "skills" / "sample", "sample", "Sample.", body=body)
    report = build_doctor_report(home, home)
    assert sorted(finding.detail or "" for finding in _by_code(report, "broken_reference")) == [
        "missing=after.md",
        "missing=before.md",
        "missing=quote.md",
        "missing=scripts/missing.md",
    ]
    result = PlainRunner().invoke(
        app,
        [
            "doctor",
            "--sandbox",
            str(home),
            "--cwd",
            str(home),
            "--fail-on",
            "warning",
            "--json",
        ],
    )
    assert result.exit_code == 1, result.stdout + result.stderr
    payload = json.loads(result.stdout)
    assert {
        finding["detail"]
        for finding in payload["findings"]
        if finding["code"] == "broken_reference"
    } == {
        "missing=after.md",
        "missing=before.md",
        "missing=quote.md",
        "missing=scripts/missing.md",
    }


def test_broken_reference_comment_masker_long_line_is_linear_and_bounded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import re
    import tracemalloc

    import skill_lens.core.doctor as doctor_module

    class _ScanSpy:
        def __init__(self, pattern: re.Pattern[str]) -> None:
            self._pattern = pattern
            self.calls = 0
            self.scanned = 0

        def search(self, text: str, pos: int = 0) -> re.Match[str] | None:
            self.calls += 1
            match = self._pattern.search(text, pos)
            self.scanned += (match.start() - pos) if match is not None else (len(text) - pos)
            return match

    class _CountingText(str):
        def __new__(cls, value: str) -> _CountingText:
            instance = super().__new__(cls, value)
            instance.find_calls = 0
            return instance

        def find(self, sub: str, start: int = 0, end: int | None = None) -> int:
            self.find_calls += 1
            return super().find(sub, start, end)

    spans = "`x` " * 50_000
    leading_comment = "<!-- lead -->"
    for raw_text, expected in (
        (spans + "<!-- final -->", spans + " " * len("<!-- final -->")),
        (leading_comment + " " + spans, " " * len(leading_comment) + " " + spans),
    ):
        text = _CountingText(raw_text)
        spy = _ScanSpy(doctor_module._HTML_COMMENT_SCAN)
        monkeypatch.setattr(doctor_module, "_HTML_COMMENT_SCAN", spy)
        tracemalloc.start()
        try:
            masked, unclosed = doctor_module._mask_html_comments(text)
            _current, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        assert not unclosed
        assert masked == expected
        assert spy.calls > 0
        assert spy.scanned <= len(text), (spy.calls, spy.scanned, len(text))
        assert text.find_calls <= 4, f"repeated delimiter rescans: {text.find_calls}"
        assert peak < 2_000_000, f"masker allocated {peak} bytes"

    body = "<!-- lead --> " + spans + " [doc](missing.md)\n"
    spy = _ScanSpy(doctor_module._HTML_COMMENT_SCAN)
    monkeypatch.setattr(doctor_module, "_HTML_COMMENT_SCAN", spy)
    assert list(doctor_module._iter_reference_targets(body)) == ["missing.md"]
    assert spy.calls > 0
    assert spy.scanned <= 2 * len(body)


def test_broken_reference_comment_and_quote_contexts_stay_bounded(
    mock_home: Path,
) -> None:
    import tracemalloc

    from skill_lens.core.cancellation import CaptureCancelled
    from skill_lens.core.doctor import _iter_reference_targets

    body = "<!-- [example](demo.md) -->\n" * 100_000
    tracemalloc.start()
    try:
        assert list(_iter_reference_targets(body)) == []
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 2_000_000, f"comment context scan allocated {peak} bytes"
    with pytest.raises(CaptureCancelled):
        list(_iter_reference_targets(body, cancelled=lambda: True))


def test_broken_reference_keeps_adjacent_real_missing_after_new_exclusions(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    skill = home / ".claude" / "skills" / "refs"
    (skill / "docs" / "(old.md)").mkdir(parents=True)
    (skill / "docs" / "(old.md)" / "guide.md").write_text("guide\n", encoding="utf-8")
    body = (
        'Read "$HOME/docs/generated.md".\n'
        "Before [real](missing/before.md). Use `multi\n"
        "[x](demo.md)\n"
        "line`\n"
        "[guide](docs/(old.md)/guide.md)\n"
        "[gone](docs/(missing.md)/gone.md)\n"
        '[guide](https://site.test/a(b) "docs/guide.md")\n'
        "After [real](missing/after.md).\n"
    )
    make_skill(skill, "refs", "Refs.", body=body)
    findings = _by_code(build_doctor_report(home, home), "broken_reference")
    assert sorted(finding.detail or "" for finding in findings) == [
        "missing=docs/(missing.md)/gone.md",
        "missing=missing/after.md",
        "missing=missing/before.md",
    ]


def test_broken_reference_keeps_genuine_targets_after_exclusions(mock_home: Path) -> None:
    home = mock_home.resolve()
    body = (
        '[ref]: references/missing.md "docs/title.md"\n'
        "See [after](sample.md).\n"
        "````markdown\n"
        "```md\n"
        "[inside](inside.md)\n"
        "```\n"
        "````\n"
        'Use class "pathlib.Path" or "some.module" and "scripts/gone.py".\n'
        "\n"
        "    [indented](examples/foo.md)\n"
    )
    make_skill(home / ".claude" / "skills" / "refs", "refs", "Refs.", body=body)
    findings = _by_code(build_doctor_report(home, home), "broken_reference")
    assert sorted(finding.detail or "" for finding in findings) == [
        "missing=references/missing.md",
        "missing=sample.md",
        "missing=scripts/gone.py",
    ]


def test_broken_reference_fences_need_matching_char_length_and_whitespace_closer(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    body = (
        "~~~~\n"
        "```\n"
        "[wrong](wrong.md)\n"
        "~~~\n"
        "~~~~ trailing text\n"
        "[still](still.md)\n"
        "~~~~\n"
        "[after](after.md)\n"
    )
    make_skill(home / ".claude" / "skills" / "fences", "fences", "Fences.", body=body)
    findings = _by_code(build_doctor_report(home, home), "broken_reference")
    assert [finding.detail for finding in findings] == ["missing=after.md"]


def test_broken_reference_cancellation_is_responsive(mock_home: Path) -> None:
    home = mock_home.resolve()
    body = "\n".join(f"See [missing](examples/missing{i}.md)." for i in range(20))
    make_skill(home / ".claude" / "skills" / "cancel", "cancel", "Cancel.", body=body)
    index = discover(home, home)
    from skill_lens.core.cancellation import CaptureCancelled
    from skill_lens.core.doctor import _broken_reference_findings

    with pytest.raises(CaptureCancelled):
        _broken_reference_findings(index, cancelled=lambda: True)


_DOCTOR_CANCELLATION_MEASUREMENT = r"""
import json
import os
import sys
import tracemalloc
from pathlib import Path

home = Path(sys.argv[1])
cancel_on = int(sys.argv[2])
os.environ["HOME"] = str(home)
os.environ.pop("XDG_CONFIG_HOME", None)
if os.name == "nt":
    drive, rest = os.path.splitdrive(str(home))
    os.environ["USERPROFILE"] = str(home)
    os.environ["HOMEDRIVE"] = drive
    os.environ["HOMEPATH"] = rest or "\\"

from skill_lens.core import paths
from skill_lens.core.cancellation import CaptureCancelled
from skill_lens.core.discovery import discover
from skill_lens.core.doctor import build_doctor_report

paths.set_sandbox(home)
index = discover(home, home)
calls = 0


def cancelled():
    global calls
    calls += 1
    return calls >= cancel_on


# PYTHONTRACEMALLOC can start tracing before imports and discovery.
tracemalloc.stop()
tracemalloc.start()
try:
    try:
        build_doctor_report(home, home, index=index, cancelled=cancelled)
    except CaptureCancelled:
        pass
    else:
        raise AssertionError("expected CaptureCancelled")
    _current, peak = tracemalloc.get_traced_memory()
finally:
    tracemalloc.stop()
print(json.dumps({"calls": calls, "peak": peak}))
"""


def _measure_cancelled_doctor_allocation(home: Path, cancel_on: int) -> tuple[int, int]:
    """Measure a cancelled doctor scan in a fresh interpreter.

    tracemalloc counts every allocation in the process, including coverage and
    pytest bookkeeping, so isolate the measured scan from that process noise.
    """
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            _DOCTOR_CANCELLATION_MEASUREMENT,
            str(home),
            str(cancel_on),
        ],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    payload = json.loads(result.stdout)
    return int(payload["calls"]), int(payload["peak"])


@pytest.mark.parametrize("cancel_on", [2, 100])
def test_broken_reference_cancellation_does_not_split_large_body(
    mock_home: Path, cancel_on: int
) -> None:
    home = mock_home.resolve()
    make_skill(
        home / ".claude" / "skills" / "ship",
        "ship",
        "Ship.",
        body="example\n" * 524288,
    )
    calls, peak = _measure_cancelled_doctor_allocation(home, cancel_on)
    assert calls >= cancel_on
    assert peak < 1_000_000, f"cancelled doctor reference scan allocated {peak} bytes"


def test_broken_reference_cancellation_measurement_is_isolated_from_process_noise(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import tracemalloc

    home = mock_home.resolve()
    make_skill(
        home / ".claude" / "skills" / "ship",
        "ship",
        "Ship.",
        body="example\n" * 524288,
    )
    monkeypatch.setenv("PYTHONTRACEMALLOC", "1")
    already_tracing = tracemalloc.is_tracing()
    if not already_tracing:
        tracemalloc.start()
    try:
        noise = bytearray(2_000_000)
        assert tracemalloc.get_traced_memory()[1] >= len(noise)
        calls, peak = _measure_cancelled_doctor_allocation(home, 100)
    finally:
        if not already_tracing:
            tracemalloc.stop()
    assert calls >= 100
    assert peak < 1_000_000, f"cancelled doctor reference scan allocated {peak} bytes"


def test_broken_reference_large_example_line_does_not_accumulate_spans() -> None:
    import tracemalloc

    from skill_lens.core.doctor import _iter_reference_targets

    body = "`examples/missing.md` " * 50000

    tracemalloc.start()
    try:
        targets = list(_iter_reference_targets(body))
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert targets == []
    assert peak < 2_000_000, f"large example line allocated {peak} bytes"


def test_broken_reference_large_link_line_does_not_accumulate_link_spans() -> None:
    import tracemalloc

    from skill_lens.core.doctor import _iter_reference_targets

    body = "[x](missing.md) " * 50000

    tracemalloc.start()
    try:
        count = sum(1 for _ in _iter_reference_targets(body))
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert count == 50000
    assert peak < 2_000_000, f"large link line allocated {peak} bytes"


def test_broken_reference_platform_case_and_incomplete_reads(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dataclasses import replace
    from types import SimpleNamespace

    home = mock_home.resolve()
    skill = home / ".claude" / "skills" / "case"
    make_skill(skill, "case", "Case.", body="See [run](scripts/run.sh).\n")
    (skill / "Scripts").mkdir()
    (skill / "Scripts" / "Run.sh").write_text("echo hi\n", encoding="utf-8")
    index = discover(home, home)
    monkeypatch.setattr(doctor_module, "sys", SimpleNamespace(platform="linux"))
    posix = _by_code(build_doctor_report(home, home, index=index), "broken_reference")
    assert len(posix) == 1 and posix[0].detail == "missing=scripts/run.sh"
    monkeypatch.setattr(doctor_module, "sys", SimpleNamespace(platform="win32"))
    windows = _by_code(build_doctor_report(home, home, index=index), "broken_reference")
    assert windows == []
    monkeypatch.setattr(doctor_module, "sys", SimpleNamespace(platform="linux"))
    incomplete = [replace(index.entries[0], traversal_complete=False)]
    assert (
        _by_code(
            build_doctor_report(
                home,
                home,
                index=type(index)(
                    home=index.home, cwd=index.cwd, entries=incomplete, unreadable_roots=[]
                ),
            ),
            "broken_reference",
        )
        == []
    )


def test_broken_reference_does_not_probe_referenced_paths(mock_home: Path, monkeypatch) -> None:
    home = mock_home.resolve()
    skill = home / ".claude" / "skills" / "probe"
    make_skill(skill, "probe", "Probe.", body="See [gone](never/created/file.py).\n")
    index = discover(home, home)
    original_exists = Path.exists

    def guarded(self: Path, *args, **kwargs):
        if "never" in self.parts:
            raise AssertionError(f"live probe of referenced path: {self}")
        return original_exists(self, *args, **kwargs)

    monkeypatch.setattr(Path, "exists", guarded)
    findings = _by_code(build_doctor_report(home, home, index=index), "broken_reference")
    assert [finding.detail for finding in findings] == ["missing=never/created/file.py"]


# --- identical_clones (#18.7) ----------------------------------------------


def test_identical_clones_groups_distinct_names_and_excludes_same_name(mock_home: Path) -> None:
    home = mock_home.resolve()
    raw = skill_markdown("shared-name", "Same bytes.")[6:]
    write_skill(home / ".claude" / "skills" / "alpha", "---\n" + raw)
    write_skill(home / ".claude" / "skills" / "beta", "---\n" + raw)
    raw_same = skill_markdown("deploy", "Same-name bytes.")
    write_skill(home / ".claude" / "skills" / "deploy", raw_same)
    write_skill(home / ".agents" / "skills" / "deploy", raw_same)
    report = build_doctor_report(home, home)
    findings = _by_code(report, "identical_clones")
    assert len(findings) == 1
    finding = findings[0]
    assert finding.severity is Severity.INFO
    assert finding.rule_id == "doctor_identical_clones"
    assert finding.evidence is Evidence.EMPIRICAL
    assert finding.path is None
    assert "alpha" in finding.message and "beta" in finding.message
    assert "deploy" not in finding.message
    assert finding.detail == "names=alpha,beta"


def test_identical_clones_skip_aliases_missing_hashes_and_incomplete(mock_home: Path) -> None:
    home = mock_home.resolve()
    raw = skill_markdown("shared", "Same bytes.")
    canonical = home / ".agents" / "skills" / "alpha"
    write_skill(canonical, raw)
    symlink(canonical, home / ".claude" / "skills" / "alias")
    write_skill(home / ".claude" / "skills" / "beta", raw)
    index = discover(home, home)
    findings = _by_code(build_doctor_report(home, home, index=index), "identical_clones")
    assert len(findings) == 1
    assert "alpha" in findings[0].message and "beta" in findings[0].message
    assert "alias" not in findings[0].message
    from dataclasses import replace

    entries = list(index.entries)
    entries[0] = replace(entries[0], content_hash=None)
    from skill_lens.core.discovery import DiscoveryIndex

    no_hash = DiscoveryIndex(home=index.home, cwd=index.cwd, entries=entries)
    assert _by_code(build_doctor_report(home, home, index=no_hash), "identical_clones") == []


# --- Claude listing budget (#19) ------------------------------------------


def _claude_settings(home: Path, obj: dict) -> None:
    write_text(home / ".claude" / "settings.json", json.dumps(obj))


def test_claude_budget_requires_positive_fixed_override_and_respects_boundaries(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    monkeypatch.delenv(CLAUDE_LISTING_BUDGET_ENV, raising=False)
    make_skill(home / ".claude" / "skills" / "alpha", "alpha", "a" * 600)
    make_skill(home / ".claude" / "skills" / "beta", "beta", "b" * 600)
    assert _by_code(build_doctor_report(home, home), "claude_context_budget") == []

    _claude_settings(home, {"env": {CLAUDE_LISTING_BUDGET_ENV: "1200"}})
    assert _by_code(build_doctor_report(home, home), "claude_context_budget") == []
    _claude_settings(home, {"env": {CLAUDE_LISTING_BUDGET_ENV: "1199"}})
    finding = _finding(build_doctor_report(home, home), "claude_context_budget")
    assert finding.severity is Severity.WARNING
    assert finding.rule_id == "doctor_claude_context_budget"
    assert finding.evidence is Evidence.DOCUMENTED
    assert "1 over the configured 1,199" in finding.message
    assert "may drop descriptions" in finding.message
    assert "disappeared" not in finding.message.lower()
    assert "alpha" in finding.suggestion and "beta" in finding.suggestion
    assert "1,200" not in finding.suggestion
    assert finding.detail.startswith("https://code.claude.com/docs/en/skills; counted=1200")


@pytest.mark.parametrize("value", ["0", "-5", "abc", "1.5", "4000_000", "", "9" * 100])
def test_claude_budget_skips_unset_invalid_and_uncertain_values(
    mock_home: Path, value: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    monkeypatch.delenv(CLAUDE_LISTING_BUDGET_ENV, raising=False)
    make_skill(home / ".claude" / "skills" / "alpha", "alpha", "a" * 100)
    _claude_settings(home, {"env": {CLAUDE_LISTING_BUDGET_ENV: value}})
    assert _by_code(build_doctor_report(home, home), "claude_context_budget") == []


def test_claude_budget_captures_environment_override_and_settings_precedence(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    make_skill(home / ".claude" / "skills" / "alpha", "alpha", "a" * 100)
    monkeypatch.setenv(CLAUDE_LISTING_BUDGET_ENV, "99")
    finding = _finding(build_doctor_report(home, home), "claude_context_budget")
    assert "99" in finding.message
    _claude_settings(home, {"env": {CLAUDE_LISTING_BUDGET_ENV: "100"}})
    assert _by_code(build_doctor_report(home, home), "claude_context_budget") == []
    _claude_settings(home, {"env": {"OTHER": "1"}})
    finding = _finding(build_doctor_report(home, home), "claude_context_budget")
    assert "99" in finding.message


def test_claude_budget_malformed_or_unreadable_settings_skip_check(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    monkeypatch.delenv(CLAUDE_LISTING_BUDGET_ENV, raising=False)
    make_skill(home / ".claude" / "skills" / "alpha", "alpha", "a" * 100)
    write_text(home / ".claude" / "settings.json", "{not json")
    monkeypatch.setenv(CLAUDE_LISTING_BUDGET_ENV, "99")
    assert _by_code(build_doctor_report(home, home), "claude_context_budget") == []
    controls = resolve_agent_controls(load_registry()["claude"], home, home)
    assert controls.claude_listing_uncertain is True
    assert decode_claude_listing_policy(b"{bad").error == "malformed"


def test_claude_budget_excludes_manual_only_disabled_name_only_and_duplicates(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    monkeypatch.delenv(CLAUDE_LISTING_BUDGET_ENV, raising=False)
    make_skill(home / ".claude" / "skills" / "kept", "kept", "k" * 100)
    make_skill(
        home / ".claude" / "skills" / "manual",
        "manual",
        "m" * 100,
        extra={"disable-model-invocation": "true"},
    )
    make_skill(home / ".claude" / "skills" / "off", "off", "o" * 100)
    make_skill(home / ".claude" / "skills" / "name-only", "name-only", "n" * 100)
    canonical = home / ".claude" / "skills" / "alias-target"
    make_skill(canonical, "alias-target", "d" * 100)
    symlink(canonical, home / ".claude" / "skills" / "alias")
    _claude_settings(
        home,
        {
            "skillOverrides": {"off": "off", "name-only": "name-only"},
            "env": {CLAUDE_LISTING_BUDGET_ENV: "200"},
        },
    )
    assert _by_code(build_doctor_report(home, home), "claude_context_budget") == []
    _claude_settings(
        home,
        {
            "skillOverrides": {"off": "off", "name-only": "name-only"},
            "env": {CLAUDE_LISTING_BUDGET_ENV: "199"},
        },
    )
    finding = _finding(build_doctor_report(home, home), "claude_context_budget")
    assert "2 Claude-listed" in finding.message
    assert "200" in finding.message
    assert "kept" in finding.suggestion
    for excluded in ("'manual'", "'off' (", "'name-only'"):
        assert excluded not in finding.suggestion


def test_claude_budget_counts_only_resolved_active_copy_across_project_and_personal(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    monkeypatch.delenv(CLAUDE_LISTING_BUDGET_ENV, raising=False)
    make_skill(home / ".claude" / "skills" / "dup", "dup", "p" * 60)
    make_skill(project / ".claude" / "skills" / "dup", "dup", "q" * 60)
    _claude_settings(home, {"env": {CLAUDE_LISTING_BUDGET_ENV: "100"}})
    report = build_doctor_report(home, project)
    assert _by_code(report, "claude_context_budget") == []
    _claude_settings(home, {"env": {CLAUDE_LISTING_BUDGET_ENV: "60"}})
    assert _by_code(build_doctor_report(home, project), "claude_context_budget") == []
    _claude_settings(home, {"env": {CLAUDE_LISTING_BUDGET_ENV: "59"}})
    finding = _finding(build_doctor_report(home, project), "claude_context_budget")
    assert "1 Claude-listed" in finding.message
    assert "60" in finding.message
    assert "counted=60" in finding.detail


def test_claude_budget_applies_per_entry_cap_setting(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    monkeypatch.delenv(CLAUDE_LISTING_BUDGET_ENV, raising=False)
    make_skill(home / ".claude" / "skills" / "big", "big", "x" * 2000)
    _claude_settings(
        home,
        {
            "skillListingMaxDescChars": 500,
            "env": {CLAUDE_LISTING_BUDGET_ENV: "500"},
        },
    )
    assert _by_code(build_doctor_report(home, home), "claude_context_budget") == []
    _claude_settings(
        home,
        {
            "skillListingMaxDescChars": 500,
            "env": {CLAUDE_LISTING_BUDGET_ENV: "499"},
        },
    )
    finding = _finding(build_doctor_report(home, home), "claude_context_budget")
    assert "counted=500" in finding.detail
    assert "big" in finding.suggestion and "500" in finding.suggestion


def test_budget_table_is_dated_sourced_and_covers_registry() -> None:
    from skill_lens.core.budgets import (
        BUDGET_EXCLUSIONS,
        DOCUMENTED_BUDGETS,
        SOURCE_CHECKED,
    )

    registry_ids = set(load_registry())
    budget_ids = {entry.agent_id for entry in DOCUMENTED_BUDGETS}
    exclusion_ids = {entry.agent_id for entry in BUDGET_EXCLUSIONS}
    assert registry_ids <= budget_ids | exclusion_ids
    assert budget_ids == {"codex", "claude"}
    assert {"gemini", "kiro"} <= exclusion_ids
    for entry in (*DOCUMENTED_BUDGETS, *BUDGET_EXCLUSIONS):
        assert entry.source.startswith("https://")
        assert entry.checked == SOURCE_CHECKED
    codex = next(entry for entry in DOCUMENTED_BUDGETS if entry.agent_id == "codex")
    claude = next(entry for entry in DOCUMENTED_BUDGETS if entry.agent_id == "claude")
    assert codex.limit_chars == 8_000
    assert claude.limit_chars is None
    assert {entry.agent_id for entry in BUDGET_EXCLUSIONS} >= {"antigravity", "qoder"}


def test_unknown_agent_has_no_numeric_budget_finding(mock_home: Path) -> None:
    home = mock_home.resolve()
    custom = home / "custom-skills" / "big"
    make_skill(custom, "big", "x" * 9000)
    from dataclasses import replace

    from skill_lens.core.discovery import discover
    from skill_lens.registry.loader import AgentRoot

    base = load_registry()["claude"]
    root = AgentRoot(
        id="custom_root",
        kind="global",
        path="custom-skills",
        scope=base.roots[0].scope,
        rank=100,
        rule_id="custom_rule",
        evidence=Evidence.EMPIRICAL,
    )
    custom_agent = replace(base, id="custom", name="Custom", roots=(root,))
    registry = {"custom": custom_agent}
    index = discover(home, home, registry)
    report = build_doctor_report(home, home, index=index, registry=registry)
    assert _by_code(report, "codex_context_budget") == []
    assert _by_code(report, "claude_context_budget") == []
