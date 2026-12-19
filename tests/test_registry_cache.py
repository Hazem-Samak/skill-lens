"""Focused tests for bundled registry caching and explicit-directory freshness (#36)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

import skill_lens.registry.loader as loader


def _write_agent(directory: Path, agent_id: str, name: str = "Test Agent") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{agent_id}.toml"
    path.write_text(
        f"""
id = "{agent_id}"
name = "{name}"
identity_source = "frontmatter_name"
collision_policy = "Shadow"
policy_evidence = "documented"
coexist_policy = "shadow"
walk_boundary = "git_root"
unsearched_rule_id = "{agent_id}_roots"
source = "https://example.test/{agent_id}"

[[roots]]
id = "{agent_id}_global"
kind = "global"
path = ".{agent_id}/skills"
scope = "user"
rank = 50
rule_id = "{agent_id}_global_rule"
evidence = "documented"
""",
        encoding="utf-8",
    )
    return path


def test_bundled_registry_is_cached_and_returns_independent_dicts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(loader, "_BUNDLED_REGISTRY_CACHE", {})
    calls: list[Path] = []
    orig_load_agent_file = loader.load_agent_file

    def tracking_load_agent_file(path: Path, platform: str | None = None) -> Any:
        calls.append(path)
        return orig_load_agent_file(path, platform)

    monkeypatch.setattr(loader, "load_agent_file", tracking_load_agent_file)
    toml_count = len(list(loader.REGISTRY_DIR.glob("*.toml")))

    first = loader.load_registry()
    assert len(calls) == toml_count
    second = loader.load_registry()
    assert len(calls) == toml_count
    assert first is not second
    assert set(first) == set(second)

    first.clear()
    third = loader.load_registry()
    assert "claude" in third
    assert len(calls) == toml_count
    assert third is not second


def test_bundled_registry_cache_is_keyed_by_platform(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(loader, "_BUNDLED_REGISTRY_CACHE", {})
    calls: list[str | None] = []
    orig_load_agent_file = loader.load_agent_file

    def tracking_load_agent_file(path: Path, platform: str | None = None) -> Any:
        calls.append(platform if platform is not None else loader.sys.platform)
        return orig_load_agent_file(path, platform)

    monkeypatch.setattr(loader, "load_agent_file", tracking_load_agent_file)
    toml_count = len(list(loader.REGISTRY_DIR.glob("*.toml")))

    monkeypatch.setattr(loader.sys, "platform", "linux")
    linux_registry = loader.load_registry()
    assert len(calls) == toml_count
    assert calls == ["linux"] * toml_count

    monkeypatch.setattr(loader.sys, "platform", "win32")
    windows_registry = loader.load_registry()
    assert len(calls) == toml_count * 2
    assert calls[toml_count:] == ["win32"] * toml_count
    assert set(loader._BUNDLED_REGISTRY_CACHE) == {
        ("linux", loader.REGISTRY_DIR),
        ("win32", loader.REGISTRY_DIR),
    }

    linux_paths = {root.path for root in linux_registry["codex"].roots}
    windows_paths = {root.path for root in windows_registry["codex"].roots}
    assert "%ProgramData%/OpenAI/Codex/skills" in windows_paths
    assert not any(path.startswith("%ProgramData%") for path in linux_paths)

    monkeypatch.setattr(loader.sys, "platform", "linux")
    again = loader.load_registry()
    assert len(calls) == toml_count * 2
    assert again is not linux_registry
    assert set(again) == set(linux_registry)


def test_bundled_registry_cache_is_keyed_by_registry_location(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(loader, "_BUNDLED_REGISTRY_CACHE", {})
    first_location = tmp_path / "first"
    second_location = tmp_path / "second"
    _write_agent(first_location, "first")
    _write_agent(second_location, "second")

    monkeypatch.setattr(loader, "REGISTRY_DIR", first_location)
    first = loader.load_registry()
    second = loader.load_registry()
    assert set(first) == {"first"}
    assert set(second) == {"first"}
    assert first is not second

    monkeypatch.setattr(loader, "REGISTRY_DIR", second_location)
    third = loader.load_registry()
    assert set(third) == {"second"}
    assert set(loader._BUNDLED_REGISTRY_CACHE) == {
        (loader.sys.platform, first_location),
        (loader.sys.platform, second_location),
    }


def test_explicit_registry_directory_stays_fresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(loader, "_BUNDLED_REGISTRY_CACHE", {})
    directory = tmp_path / "custom"
    monkeypatch.setattr(loader, "REGISTRY_DIR", directory)
    _write_agent(directory, "custom", name="First Agent")
    calls: list[Path] = []
    orig_load_agent_file = loader.load_agent_file

    def tracking_load_agent_file(path: Path, platform: str | None = None) -> Any:
        calls.append(path)
        return orig_load_agent_file(path, platform)

    monkeypatch.setattr(loader, "load_agent_file", tracking_load_agent_file)

    first = loader.load_registry(directory)
    assert first["custom"].name == "First Agent"
    assert len(calls) == 1
    _write_agent(directory, "custom", name="Second Agent")
    second = loader.load_registry(directory)
    assert second["custom"].name == "Second Agent"
    assert len(calls) == 2
    assert loader._BUNDLED_REGISTRY_CACHE == {}
