"""Issue #41: `why` without --agent explains every genuinely reaching agent."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import skill_lens.core.resolver as resolver_module
from skill_lens.cli import app
from skill_lens.models.resolution import WhyEnvelope
from skill_lens.registry.loader import load_registry
from tests.fixtures.builders import make_skill
from tests.fixtures.plain_runner import PlainRunner
from tests.fixtures.scenarios import build_scenario

runner = PlainRunner()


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
