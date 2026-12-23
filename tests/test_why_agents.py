"""Issue #41: `why` without --agent explains every genuinely reaching agent."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

import skill_lens.core.resolver as resolver_module
from skill_lens.cli import app
from skill_lens.core.config import (
    decode_claude_settings_with_status,
    decode_codex_config_with_status,
    decode_opencode_permissions_with_status,
    resolve_agent_controls,
)
from skill_lens.models.resolution import WhyEnvelope
from skill_lens.registry.loader import load_registry
from tests.fixtures.builders import make_skill
from tests.fixtures.oshelpers import toml_text
from tests.fixtures.plain_runner import PlainRunner
from tests.fixtures.scenarios import build_scenario, private_multi_agent_symlink_farm

runner = PlainRunner()
GOLDEN_DIR = Path(__file__).parent / "fixtures" / "golden" / "why"


def _normalize(value: object, home: Path) -> object:
    if isinstance(value, dict):
        return {key: _normalize(item, home) for key, item in value.items()}
    if isinstance(value, list):
        return [_normalize(item, home) for item in value]
    if isinstance(value, str):
        for root in (str(home), str(home.resolve())):
            if value == root:
                return "."
            prefix = root + os.sep
            if value.startswith(prefix):
                return Path(value).relative_to(root).as_posix()
    return value


def _write_codex_config(home: Path, config_kind: str) -> None:
    if config_kind == "deep":
        text = "unrelated = " + "[" * 600 + "1" + "]" * 600 + "\n"
    elif config_kind == "bigint":
        text = "n = " + "9" * 5000 + "\n"
    else:
        path_value = toml_text(home / ".codex" / "skills" / "ship") + "\\u0000bad"
        text = f'[[skills.config]]\npath = "{path_value}"\nenabled = false\n'
    config_path = home / ".codex" / "config.toml"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(text, encoding="utf-8")


def _invoke(home: Path, *args: str, cwd: Path | None = None):
    command = ["why", *args, "--sandbox", str(home)]
    if cwd is not None:
        command.extend(["--cwd", str(cwd)])
    return runner.invoke(app, command)


def test_multi_agent_json_matches_explicit_reports_and_omits_unsearched(
    mock_home: Path,
) -> None:
    build_scenario("symlink_farm_multi_agent", mock_home)
    home = mock_home.resolve()
    result = _invoke(home, "shared", "--json")
    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert list(payload) == ["cwd", "reports", "skill_name"]
    assert payload["skill_name"] == "shared"
    assert payload["cwd"] == str(home)

    agent_ids = [report["agent"] for report in payload["reports"]]
    assert agent_ids == sorted(agent_ids)
    assert len(agent_ids) >= 2

    for report in payload["reports"]:
        explicit = _invoke(home, "shared", "--agent", report["agent"], "--json")
        assert explicit.exit_code == 0
        assert json.loads(explicit.stdout) == report

    # Agents whose only candidates are unsearched roots are never reported,
    # even though explicit why for them still returns an UNSEARCHED report.
    excluded_unsearched = 0
    for agent_id in sorted(load_registry()):
        if agent_id in agent_ids:
            continue
        explicit_unsearched = resolver_module.resolve_skill("shared", agent_id, home, home)
        if explicit_unsearched.candidates:
            assert all(
                c.visibility.value == "unsearched_root" for c in explicit_unsearched.candidates
            )
            excluded_unsearched += 1
    assert excluded_unsearched >= 1


def test_multi_agent_shares_private_shared_alias_and_nested_copies(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    make_skill(home / ".claude" / "skills" / "private-cloud", "private-cloud", "Claude only.")
    canonical = home / ".agents" / "skills" / "cloud"
    make_skill(canonical, "cloud", "Shared cloud helper.")
    from tests.fixtures.builders import symlink

    symlink(canonical, home / ".claude" / "skills" / "cloud")
    symlink(canonical, home / ".codex" / "skills" / "cloud")
    make_skill(home / ".codex" / "skills" / "alias-one", "shared", "Alias copy.")
    nested = home / ".agents" / "skills" / "team-pack" / "nested-skill"
    make_skill(nested, "nested-skill", "Nested copy.")

    for name in ("private-cloud", "cloud", "shared", "nested-skill"):
        result = _invoke(home, name, "--json")
        assert result.exit_code == 0, result.stdout + result.stderr
        payload = json.loads(result.stdout)
        assert [r["agent"] for r in payload["reports"]] == sorted(
            r["agent"] for r in payload["reports"]
        )
        assert payload["reports"]
        for report in payload["reports"]:
            explicit = _invoke(home, name, "--agent", report["agent"], "--json")
            assert explicit.exit_code == 0
            assert json.loads(explicit.stdout) == report
        if name == "private-cloud":
            assert "claude" in [r["agent"] for r in payload["reports"]]
            assert "codex" not in [r["agent"] for r in payload["reports"]]
        if name == "shared":
            assert [r["agent"] for r in payload["reports"]] == ["codex"]
        if name == "nested-skill":
            assert [r["agent"] for r in payload["reports"]] == ["opencode"]


def test_multi_agent_walk_count_is_one_and_text_uses_existing_blocks(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    build_scenario("symlink_farm_multi_agent", mock_home)
    home = mock_home.resolve()
    real_discover = resolver_module.discover
    calls: list[tuple[object, ...]] = []

    def counting_discover(*args, **kwargs):
        calls.append(args)
        return real_discover(*args, **kwargs)

    monkeypatch.setattr(resolver_module, "discover", counting_discover)
    result = _invoke(home, "shared", "--json")
    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert len(payload["reports"]) >= 2
    assert len(calls) == 1

    human = _invoke(home, "shared")
    assert human.exit_code == 0
    positions: list[int] = []
    for report in payload["reports"]:
        explicit = _invoke(home, "shared", "--agent", report["agent"])
        assert explicit.exit_code == 0
        block = explicit.stdout.rstrip("\n")
        assert block in human.stdout
        positions.append(human.stdout.index(block))
    assert positions == sorted(positions)
    assert human.stdout.count("Resolution: 'shared'") == len(payload["reports"])


def test_multi_agent_missing_skill_is_empty_and_zero_exit(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    build_scenario("claude_personal_beats_project", mock_home)

    result = _invoke(mock_home, "nope", "--json")
    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload == {
        "cwd": str(mock_home.resolve()),
        "reports": [],
        "skill_name": "nope",
    }
    human = _invoke(mock_home, "nope")
    assert human.exit_code == 0
    assert "No copies of 'nope' were found in any agent's search roots." in human.stdout
    assert "Resolution:" not in human.stdout


def test_zero_capture_and_explicit_unknown_agent_remain_unchanged(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    empty = _invoke(home, "anything", "--json")
    assert empty.exit_code == 0
    assert json.loads(empty.stdout)["reports"] == []

    build_scenario("claude_personal_beats_project", home)
    unknown = _invoke(home, "deploy", "--agent", "nope")
    assert unknown.exit_code == 2
    assert "unknown agent 'nope'" in unknown.stderr
    zero = _invoke(home, "deploy", "--agent", "claude", "--json")
    assert zero.exit_code == 0
    assert json.loads(zero.stdout)["agent"] == "claude"


def test_envelope_round_trip_and_registry_order() -> None:
    ids = sorted(load_registry())
    assert ids == sorted(ids)
    envelope = WhyEnvelope("x", "/tmp/cwd", ())
    assert envelope.to_dict() == {"skill_name": "x", "cwd": "/tmp/cwd", "reports": []}
    assert WhyEnvelope.from_dict(envelope.to_dict()) == envelope


@pytest.mark.parametrize("config_kind", ["deep", "bigint", "nul"])
def test_multi_agent_skips_unrelated_codex_config_errors(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch, config_kind: str
) -> None:
    home = mock_home.resolve()
    make_skill(home / ".claude" / "skills" / "ship", "ship", "Claude ship.")
    _write_codex_config(home, config_kind)
    resolved_agents: list[str] = []
    real_resolve_controls = resolver_module.resolve_agent_controls

    def tracking_resolve_controls(agent, home_path, cwd, *args, **kwargs):
        resolved_agents.append(agent.id)
        return real_resolve_controls(agent, home_path, cwd, *args, **kwargs)

    monkeypatch.setattr(resolver_module, "resolve_agent_controls", tracking_resolve_controls)

    result = _invoke(home, "ship", "--json")
    assert result.exit_code == 0, result.stdout + result.stderr
    payload = json.loads(result.stdout)
    agent_ids = [report["agent"] for report in payload["reports"]]
    assert "claude" in agent_ids
    assert "codex" not in agent_ids
    assert agent_ids == sorted(agent_ids)
    assert set(resolved_agents) == set(agent_ids)
    for report in payload["reports"]:
        explicit = _invoke(home, "ship", "--agent", report["agent"], "--json")
        assert explicit.exit_code == 0, explicit.stdout + explicit.stderr
        assert json.loads(explicit.stdout) == report
    assert "unrelated =" not in result.stdout
    assert "\\u0000" not in result.stdout
    assert "9" * 100 not in result.stdout

    resolved_agents.clear()
    missing = _invoke(home, "missing", "--json")
    assert missing.exit_code == 0, missing.stdout + missing.stderr
    assert json.loads(missing.stdout)["reports"] == []
    assert resolved_agents == []


@pytest.mark.parametrize("config_kind", ["deep", "bigint", "nul"])
def test_multi_agent_reached_codex_config_errors_match_explicit(
    mock_home: Path, config_kind: str
) -> None:
    home = mock_home.resolve()
    make_skill(home / ".codex" / "skills" / "ship", "ship", "Codex ship.")
    _write_codex_config(home, config_kind)
    controls = resolve_agent_controls(load_registry()["codex"], home, home)
    if config_kind in ("deep", "bigint"):
        assert controls.errors
        assert any("malformed" in note for note in controls.notes)
    else:
        assert "Unresolvable path in Codex config is unsupported" in controls.unsupported_controls
        assert any("could not be resolved" in note for note in controls.notes)

    result = _invoke(home, "ship", "--json")
    assert result.exit_code == 0, result.stdout + result.stderr
    payload = json.loads(result.stdout)
    assert [report["agent"] for report in payload["reports"]] == ["codex"]
    for report in payload["reports"]:
        explicit = _invoke(home, "ship", "--agent", report["agent"], "--json")
        assert explicit.exit_code == 0, explicit.stdout + explicit.stderr
        assert json.loads(explicit.stdout) == report
    codex_report = payload["reports"][0]
    assert [candidate["permission"] for candidate in codex_report["candidates"]] == ["unknown"]
    expected_note = (
        "is malformed; configuration confidence is unknown."
        if config_kind in ("deep", "bigint")
        else "Path in Codex config could not be resolved"
    )
    assert any(expected_note in note for note in codex_report["notes"])
    assert "unrelated =" not in result.stdout
    assert "\\u0000" not in result.stdout
    assert "9" * 100 not in result.stdout


def test_codex_config_decoder_treats_excessive_nesting_as_malformed() -> None:
    data = b"unrelated = " + b"[" * 600 + b"1" + b"]" * 600 + b"\n"
    assert decode_codex_config_with_status(data) == ({}, [], "malformed")


@pytest.mark.parametrize(
    ("relative", "content"),
    [
        (".claude/settings.json", '{"extra":' + "[" * 10000 + "]" * 10000 + "}"),
        (".config/opencode/opencode.json", '{"extra":' + "[" * 10000 + "]" * 10000 + "}"),
    ],
)
def test_multi_agent_why_survives_deep_claude_and_opencode_configs(
    mock_home: Path, relative: str, content: str
) -> None:
    home = mock_home.resolve()
    make_skill(home / ".claude" / "skills" / "dup", "dup", "Dup skill.")
    baseline = _invoke(home, "dup", "--json")
    assert baseline.exit_code == 0
    baseline_ids = [report["agent"] for report in json.loads(baseline.stdout)["reports"]]
    assert baseline_ids == ["claude", "opencode"]

    config_path = home / relative
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(content, encoding="utf-8")
    result = _invoke(home, "dup", "--json")
    assert result.exit_code == 0, result.stdout + result.stderr
    payload = json.loads(result.stdout)
    assert [report["agent"] for report in payload["reports"]] == baseline_ids
    for report in payload["reports"]:
        explicit = _invoke(home, "dup", "--agent", report["agent"], "--json")
        assert explicit.exit_code == 0, explicit.stdout + explicit.stderr
        assert json.loads(explicit.stdout) == report
    assert "extra" not in result.stdout
    assert "1" * 100 not in result.stdout
    config_path.write_text('{"extra":[1]}', encoding="utf-8")
    shallow = _invoke(home, "dup", "--json")
    assert shallow.exit_code == 0
    assert [report["agent"] for report in json.loads(shallow.stdout)["reports"]] == baseline_ids


def test_claude_and_opencode_decoders_treat_deep_json_as_malformed() -> None:
    deep = b'{"extra":' + b"[" * 10000 + b"]" * 10000 + b"}"
    assert decode_claude_settings_with_status(deep) == ({}, "malformed")
    assert decode_opencode_permissions_with_status(deep) == ([], [], "malformed")


def test_claude_and_opencode_decoders_treat_decoder_recursion_as_malformed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import skill_lens.core.config as config_module

    def raise_recursion(*args: object, **kwargs: object) -> object:
        raise RecursionError

    monkeypatch.setattr(config_module.json, "loads", raise_recursion)
    assert decode_claude_settings_with_status(b'{"ok":true}') == ({}, "malformed")
    assert decode_opencode_permissions_with_status(b'{"ok":true}') == ([], [], "malformed")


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
    assert decode_opencode_permissions_with_status(over_limit) == ([], [], "malformed")
    assert calls == 0
    assert decode_claude_settings_with_status(b'{"ok":true}') == ({}, None)
    assert calls == 1


def test_claude_and_opencode_decoders_enforce_64_container_nesting_bound() -> None:
    # The root object counts as the first container.
    arrays_at_limit = "[" * 63 + "0" + "]" * 63
    arrays_over_limit = "[" * 64 + "0" + "]" * 64
    claude_allowed = ('{"skillOverrides":{"dup":"off"},"extra":' + arrays_at_limit + "}").encode()
    claude_rejected = (
        '{"skillOverrides":{"dup":"off"},"extra":' + arrays_over_limit + "}"
    ).encode()
    assert decode_claude_settings_with_status(claude_allowed) == ({"dup": "off"}, None)
    assert decode_claude_settings_with_status(claude_rejected) == ({}, "malformed")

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


def test_claude_and_opencode_decoders_ignore_brackets_in_jsonc_comments_and_strings() -> None:
    brackets = "[" * 2_000 + "]" * 2_000
    note = 'escaped "quotes" and \\ slash ' + brackets
    valid = (
        '// line comment with a quote " and ' + brackets + "\n"
        '/* block comment with a quote " and ' + brackets + " */\n"
        "{\n"
        '  "skillOverrides": {"dup": "off"},\n'
        '  "note": ' + json.dumps(note) + ",\n"
        '  "extra": ' + "[" * 63 + "0" + "]" * 63 + ",\n"
        "}\n"
    ).encode()
    assert decode_claude_settings_with_status(valid) == ({"dup": "off"}, None)
    assert decode_opencode_permissions_with_status(valid) == ([], [], None)

    over_limit = (
        '// comment with a quote " and brackets ' + brackets + "\n"
        '{"extra":' + "[" * 64 + "0" + "]" * 64 + "}"
    ).encode()
    assert decode_claude_settings_with_status(over_limit) == ({}, "malformed")
    assert decode_opencode_permissions_with_status(over_limit) == ([], [], "malformed")


def test_codex_config_decoder_treats_integer_limit_as_malformed() -> None:
    data = b"n = " + b"9" * 5000 + b"\n"
    assert decode_codex_config_with_status(data) == ({}, [], "malformed")


def test_why_multi_agent_golden_matches_cli_json(mock_home: Path, update_goldens: bool) -> None:
    private_multi_agent_symlink_farm(mock_home)
    home = mock_home.resolve()
    envelope = resolver_module.resolve_skill_for_agents("shared", home, home)
    normalized = _normalize(envelope.to_dict(), home)
    path = GOLDEN_DIR / "why_multi_agent_symlink_farm.json"
    if update_goldens:
        GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(normalized, sort_keys=True, indent=2), encoding="utf-8")
    assert path.exists(), "run --update-goldens after reviewing the why JSON"
    text = path.read_text(encoding="utf-8")
    expected = json.loads(text)
    assert normalized == expected
    assert text == json.dumps(expected, sort_keys=True, indent=2)
    assert str(home) not in text
    agent_ids = [report["agent"] for report in expected["reports"]]
    assert agent_ids == sorted(agent_ids)
    assert len(agent_ids) >= 2

    result = _invoke(home, "shared", "--json")
    assert result.exit_code == 0, result.stdout + result.stderr
    payload = json.loads(result.stdout)
    assert _normalize(payload, home) == expected
    assert WhyEnvelope.from_dict(payload) == envelope
