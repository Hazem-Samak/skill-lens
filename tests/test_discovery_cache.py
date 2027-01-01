"""Focused tests for per-pass discovery caches (#36)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

import skill_lens.core.discovery as discovery_module
from skill_lens.core.cancellation import CaptureCancelled
from skill_lens.core.discovery import DiscoveryReadCache, discover
from skill_lens.core.hasher import IncompleteTreeError, hash_path
from skill_lens.models.enums import EntryFormat, Evidence, Scope
from skill_lens.models.parsing import (
    ERR_DANGLING_SYMLINK,
    ERR_PERMISSION_DENIED,
    CanonicalStatus,
)
from skill_lens.registry.loader import AgentDefinition, AgentRoot
from tests.fixtures.builders import (
    make_skill,
    relative_symlink,
    skill_markdown,
    symlink,
    write_text,
)
from tests.fixtures.oshelpers import deny_read, restore_read


def _root(
    root_id: str,
    path: str,
    *,
    recursive: bool = False,
    entry_format: EntryFormat = EntryFormat.DIRECTORY,
    kind: str = "global",
) -> AgentRoot:
    return AgentRoot(
        id=root_id,
        kind=kind,
        path=path,
        scope=Scope.PROJECT if kind == "project" else Scope.USER,
        rank=50,
        rule_id=f"{root_id}_rule",
        evidence=Evidence.DOCUMENTED,
        recursive=recursive,
        entry_format=entry_format,
    )


def _agent(agent_id: str, *roots: AgentRoot, walk_boundary: str = "git_root") -> AgentDefinition:
    return AgentDefinition(
        id=agent_id,
        name=agent_id,
        identity_source="frontmatter_name",
        collision_policy="Shadow",
        policy_evidence=Evidence.DOCUMENTED,
        coexist_policy="shadow",
        walk_boundary=walk_boundary,
        unsearched_rule_id=f"{agent_id}_unsearched",
        roots=tuple(roots),
    )


def _two_alias_farm(home: Path) -> tuple[Path, Path]:
    canonical = home / ".agents" / "skills" / "shared"
    make_skill(canonical, "shared", "Shared capability.")
    alias = home / ".claude" / "skills" / "shared"
    relative_symlink(canonical, alias)
    return canonical, alias


# --- Canonical payload cache ----------------------------------------------


def test_unbounded_discovery_reuses_canonical_payload_and_aliases(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home
    canonical = home / ".agents" / "skills" / "shared"
    make_skill(canonical, "shared", "Shared capability.")
    first_alias = home / ".claude" / "skills" / "shared"
    second_alias = home / ".codex" / "skills" / "shared"
    relative_symlink(canonical, first_alias)
    relative_symlink(canonical, second_alias)
    registry = {
        "a1": _agent("a1", _root("r1", ".agents/skills")),
        "a2": _agent("a2", _root("r2", ".claude/skills")),
        "a3": _agent("a3", _root("r3", ".codex/skills")),
    }
    parse_calls: list[Path] = []
    hash_calls: list[Path] = []
    orig_parse = discovery_module.parse_skill
    orig_hash = discovery_module.hash_path

    def tracking_parse(path: Path, *args: Any, **kwargs: Any) -> Any:
        parse_calls.append(path)
        return orig_parse(path, *args, **kwargs)

    def tracking_hash(path: Path, *args: Any, **kwargs: Any) -> str:
        hash_calls.append(path)
        return orig_hash(path, *args, **kwargs)

    monkeypatch.setattr(discovery_module, "parse_skill", tracking_parse)
    monkeypatch.setattr(discovery_module, "hash_path", tracking_hash)

    index = discover(home, home, registry)

    assert parse_calls == [canonical]
    assert hash_calls == [canonical]
    assert len(index.entries) == 1
    entry = index.entries[0]
    assert entry.name == "shared"
    assert entry.entrypoint_path == str(canonical)
    assert entry.entrypoint_paths == (str(canonical), str(first_alias), str(second_alias))
    assert {hit.agent_id for hit in entry.hits} == {"a1", "a2", "a3"}
    assert {hit.entrypoint_path for hit in entry.hits} == {
        str(canonical),
        str(first_alias),
        str(second_alias),
    }
    assert entry.is_file is False
    assert entry.is_symlink is True
    assert entry.canonical.entrypoint_path == str(canonical)
    assert entry.canonical.is_symlink is False
    assert entry.parse is not None
    assert entry.parse.source_path == str(canonical / "SKILL.md")
    assert entry.content_hash == hash_path(canonical)


def test_alias_first_keeps_alias_metadata_while_reusing_payload(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home
    canonical = home / ".agents" / "skills" / "shared"
    make_skill(canonical, "shared", "Shared capability.")
    alias = home / ".claude" / "skills" / "alias"
    relative_symlink(canonical, alias)
    registry = {
        "a1": _agent("a1", _root("r1", ".claude/skills")),
        "a2": _agent("a2", _root("r2", ".agents/skills")),
    }
    parse_calls: list[Path] = []
    orig_parse = discovery_module.parse_skill
    orig_hash = discovery_module.hash_path

    def tracking_parse(path: Path, *args: Any, **kwargs: Any) -> Any:
        parse_calls.append(path)
        return orig_parse(path, *args, **kwargs)

    def tracking_hash(path: Path, *args: Any, **kwargs: Any) -> str:
        return orig_hash(path, *args, **kwargs)

    monkeypatch.setattr(discovery_module, "parse_skill", tracking_parse)
    monkeypatch.setattr(discovery_module, "hash_path", tracking_hash)

    index = discover(home, home, registry)
    assert parse_calls == [alias]
    assert len(index.entries) == 1
    entry = index.entries[0]
    assert entry.name == "alias"
    assert entry.entrypoint_path == str(alias)
    assert entry.entrypoint_paths == (str(alias), str(canonical))
    assert entry.canonical.entrypoint_path == str(alias)
    assert entry.canonical.is_symlink is True
    assert entry.is_symlink is True
    assert entry.parse is not None
    assert entry.parse.source_path == str(alias / "SKILL.md")
    assert entry.parse.directory_name == "alias"


def test_file_skill_aliases_preserve_file_and_link_flags(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home
    canonical = home / ".agents" / "files" / "shared.md"
    write_text(canonical, skill_markdown("shared", "File capability."))
    alias = home / ".claude" / "files" / "shared.md"
    relative_symlink(canonical, alias)
    registry = {
        "a1": _agent(
            "a1",
            _root("r1", ".agents/files", entry_format=EntryFormat.STANDALONE_MD),
        ),
        "a2": _agent(
            "a2",
            _root("r2", ".claude/files", entry_format=EntryFormat.STANDALONE_MD),
        ),
    }
    parse_calls: list[Path] = []
    hash_calls: list[Path] = []
    orig_parse = discovery_module.parse_skill
    orig_hash = discovery_module.hash_path

    def tracking_parse(path: Path, *args: Any, **kwargs: Any) -> Any:
        parse_calls.append(path)
        return orig_parse(path, *args, **kwargs)

    def tracking_hash(path: Path, *args: Any, **kwargs: Any) -> str:
        hash_calls.append(path)
        return orig_hash(path, *args, **kwargs)

    monkeypatch.setattr(discovery_module, "parse_skill", tracking_parse)
    monkeypatch.setattr(discovery_module, "hash_path", tracking_hash)

    index = discover(home, home, registry)
    assert parse_calls == [canonical]
    assert hash_calls == [canonical]
    assert len(index.entries) == 1
    entry = index.entries[0]
    assert entry.name == "shared"
    assert entry.is_file is True
    assert entry.is_symlink is True
    assert entry.entrypoint_paths == (str(canonical), str(alias))
    assert {hit.agent_id for hit in entry.hits} == {"a1", "a2"}
    assert all(hit.is_file for hit in entry.hits)


def test_unresolved_symlinks_are_not_cached_or_merged(mock_home: Path) -> None:
    home = mock_home
    first = home / ".claude" / "skills" / "ghost"
    second = home / ".codex" / "skills" / "ghost"
    symlink(home / "missing-target", first)
    symlink(home / "missing-target", second)
    registry = {
        "a1": _agent("a1", _root("r1", ".claude/skills")),
        "a2": _agent("a2", _root("r2", ".codex/skills")),
    }
    index = discover(home, home, registry)
    ghosts = [entry for entry in index.entries if entry.name == "ghost"]
    assert len(ghosts) == 2
    assert {entry.entrypoint_path for entry in ghosts} == {str(first), str(second)}
    for entry in ghosts:
        assert entry.canonical.status is CanonicalStatus.BROKEN
        assert entry.error_code == ERR_DANGLING_SYMLINK
        assert len(entry.hits) == 1


def test_incomplete_tree_status_is_reused_for_aliases(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home
    canonical, _alias = _two_alias_farm(home)
    registry = {
        "a1": _agent("a1", _root("r1", ".agents/skills")),
        "a2": _agent("a2", _root("r2", ".claude/skills")),
    }
    parse_calls: list[Path] = []
    hash_calls: list[Path] = []
    orig_parse = discovery_module.parse_skill

    def tracking_parse(path: Path, *args: Any, **kwargs: Any) -> Any:
        parse_calls.append(path)
        return orig_parse(path, *args, **kwargs)

    def failing_hash(path: Path, *args: Any, **kwargs: Any) -> str:
        hash_calls.append(path)
        raise IncompleteTreeError(path, "denied")

    monkeypatch.setattr(discovery_module, "parse_skill", tracking_parse)
    monkeypatch.setattr(discovery_module, "hash_path", failing_hash)

    index = discover(home, home, registry)
    assert parse_calls == [canonical]
    assert hash_calls == [canonical]
    assert len(index.entries) == 1
    entry = index.entries[0]
    assert entry.content_hash is None
    assert entry.traversal_complete is False
    assert entry.traversal_error == "denied"
    assert len(entry.hits) == 2
    assert len(entry.entrypoint_paths) == 2


def test_parent_hash_uses_only_cached_documents_and_never_retains_support_bytes(
    tmp_path: Path,
) -> None:
    root = tmp_path / "parent"
    make_skill(root, "parent", "Parent.")
    embedded = root / "embedded"
    make_skill(embedded, "embedded", "Embedded.")
    standalone = root / "child.md"
    standalone.write_text("---\nname: child\ndescription: test\n---\n# child\n", encoding="utf-8")
    support = root / "support.txt"
    support.write_text("large-ish support bytes that must not be cached\n", encoding="utf-8")
    support_md = root / "notes.md"
    support_md.write_text(
        "---\ndescription: support doc only\n---\n# unrelated markdown notes\n",
        encoding="utf-8",
    )
    cache = DiscoveryReadCache()
    for document in (root / "SKILL.md", embedded / "SKILL.md", standalone):
        cache.read_document(document)

    assert hash_path(root, document_cache=cache) == hash_path(root)
    assert cache.peek(root / "SKILL.md") is not None
    assert cache.peek(embedded / "SKILL.md") is not None
    assert cache.peek(standalone) is not None
    assert cache.peek(support) is None
    assert cache.peek(support_md) is None


@pytest.mark.parametrize(
    "error",
    [ValueError("date is out of range"), RecursionError("deep yaml"), OverflowError("huge")],
)
@pytest.mark.parametrize("use_cache", [False, True])
def test_standalone_qualification_catches_parse_errors_and_discards_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    use_cache: bool,
) -> None:
    document = tmp_path / "README.md"
    document.write_text("---\ndescription: test\n---\n", encoding="utf-8")
    cache = DiscoveryReadCache() if use_cache else None
    if cache is not None:
        cache.store(document, b"---\ndescription: test\n---\n")

    def failing_parse(*_args: Any, **_kwargs: Any) -> Any:
        raise error

    if use_cache:
        monkeypatch.setattr(discovery_module, "parse_skill_bytes", failing_parse)
    else:
        monkeypatch.setattr(discovery_module, "parse_skill", failing_parse)
    assert (
        discovery_module._is_declared_or_qualified_standalone_md(document, read_cache=cache)
        is False
    )
    if cache is not None:
        assert cache.peek(document) is None


def test_standalone_qualification_discards_incidental_yaml_errors_from_cache(
    tmp_path: Path,
) -> None:
    document = tmp_path / "README.md"
    document.write_text("---\ndate: 2026-02-29\n---\n# Notes\n", encoding="utf-8")
    cache = DiscoveryReadCache()
    assert (
        discovery_module._is_declared_or_qualified_standalone_md(document, read_cache=cache)
        is False
    )
    assert cache.peek(document) is None


@pytest.mark.parametrize("use_cache", [False, True])
def test_standalone_qualification_does_not_hide_cancellation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, use_cache: bool
) -> None:
    document = tmp_path / "README.md"
    document.write_text("---\ndescription: test\n---\n", encoding="utf-8")
    cache = DiscoveryReadCache() if use_cache else None

    def cancelled_parse(*_args: Any, **_kwargs: Any) -> Any:
        raise CaptureCancelled()

    if use_cache:
        assert cache is not None
        cache.store(document, b"---\ndescription: test\n---\n")
        monkeypatch.setattr(discovery_module, "parse_skill_bytes", cancelled_parse)
    else:
        monkeypatch.setattr(discovery_module, "parse_skill", cancelled_parse)
    with pytest.raises(CaptureCancelled):
        discovery_module._is_declared_or_qualified_standalone_md(document, read_cache=cache)

    other = tmp_path / "other.md"
    other.write_text("---\ndescription: test\n---\n", encoding="utf-8")
    cache = DiscoveryReadCache()
    with pytest.raises(CaptureCancelled):
        discovery_module._is_declared_or_qualified_standalone_md(
            other, read_cache=cache, cancelled=lambda: True
        )


def test_ordinary_discovery_reuses_inventory_listing_for_hash_and_runnable_files(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home
    skill = home / ".agents" / "skills" / "listed"
    make_skill(skill, "listed", "Listed.")
    (skill / "scripts").mkdir()
    (skill / "scripts" / "run.sh").write_text("echo hi\n", encoding="utf-8")
    registry = {"a1": _agent("a1", _root("r1", ".agents/skills"))}
    calls: list[Path] = []
    orig_iter = discovery_module.iter_files

    def tracking_iter(path: Path, *args: Any, **kwargs: Any) -> list[Path]:
        calls.append(path)
        return orig_iter(path, *args, **kwargs)

    monkeypatch.setattr(discovery_module, "iter_files", tracking_iter)
    index = discover(home, home, registry)
    assert calls == [skill]
    (entry,) = index.entries
    assert entry.content_hash is not None
    assert entry.runnable_files == ("scripts/run.sh",)


# --- Shared roots, policies and diagnostics -------------------------------


def test_shared_direct_listing_is_reused_only_for_equivalent_policy(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home
    base = home / ".shared" / "skills"
    make_skill(base / "dirskill", "dirskill", "Directory capability.")
    write_text(base / "file.md", skill_markdown("file", "File capability."))
    registry = {
        "a1": _agent("a1", _root("r1", ".shared/skills")),
        "a2": _agent("a2", _root("r2", ".shared/skills")),
        "a3": _agent(
            "a3",
            _root("r3", ".shared/skills", entry_format=EntryFormat.STANDALONE_MD),
        ),
    }
    calls: list[tuple[str, EntryFormat]] = []
    orig_list = discovery_module._list_entries

    def tracking_list(base_path: Path, *args: Any, **kwargs: Any) -> Any:
        root = kwargs.get("root")
        calls.append((str(base_path), root.entry_format))
        return orig_list(base_path, *args, **kwargs)

    monkeypatch.setattr(discovery_module, "_list_entries", tracking_list)

    index = discover(home, home, registry)
    assert calls == [
        (str(base), EntryFormat.DIRECTORY),
        (str(base), EntryFormat.STANDALONE_MD),
    ]
    dir_entry = next(entry for entry in index.entries if entry.name == "dirskill")
    assert {hit.agent_id for hit in dir_entry.hits} == {"a1", "a2", "a3"}
    file_entry = next(entry for entry in index.entries if entry.name == "file")
    assert {hit.agent_id for hit in file_entry.hits} == {"a3"}


def test_pi_and_standard_recursive_policies_are_not_conflated(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home
    base = home / ".shared_pi" / "skills"
    make_skill(base / "direct-skill", "direct-skill", "Pi direct capability.")
    make_skill(
        base / "sub" / "skills" / "standard-skill",
        "standard-skill",
        "Standard nested capability.",
    )
    registry = {
        "pi_agent": _agent(
            "pi",
            _root(
                "pi_global",
                ".shared_pi/skills",
                recursive=True,
                entry_format=EntryFormat.QUALIFIED_STANDALONE_MD,
            ),
        ),
        "std_agent": _agent(
            "std",
            _root(
                "std_root",
                ".shared_pi/skills",
                recursive=True,
                entry_format=EntryFormat.QUALIFIED_STANDALONE_MD,
            ),
        ),
    }
    calls: list[str] = []
    orig_recursive = discovery_module._list_recursive_entries

    def tracking_recursive(base_path: Path, *args: Any, **kwargs: Any) -> Any:
        calls.append(str(kwargs.get("root").id))
        return orig_recursive(base_path, *args, **kwargs)

    monkeypatch.setattr(discovery_module, "_list_recursive_entries", tracking_recursive)

    index = discover(home, home, registry)
    assert calls == ["pi_global", "std_root"]
    direct = next(entry for entry in index.entries if entry.name == "direct-skill")
    assert {hit.root_id for hit in direct.hits} == {"pi_global"}
    standard = next(entry for entry in index.entries if entry.name == "standard-skill")
    assert {hit.root_id for hit in standard.hits} == {"pi_global", "std_root"}


def test_walk_boundaries_are_cached_per_kind(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home
    registry = {
        "a": _agent("a", walk_boundary="git_root"),
        "b": _agent("b", walk_boundary="git_root"),
        "c": _agent("c", walk_boundary="git_worktree_root"),
        "d": _agent("d", walk_boundary="git_root"),
        "e": _agent("e", walk_boundary="project_root_markers"),
    }
    calls: list[str] = []
    orig_boundary = discovery_module.find_walk_boundary

    def tracking_boundary(cwd: Path, kind: str, *, home: Path | None = None) -> Path | None:
        calls.append(kind)
        return orig_boundary(cwd, kind, home=home)

    monkeypatch.setattr(discovery_module, "find_walk_boundary", tracking_boundary)
    index = discover(home, home, registry)
    assert calls == ["git_root", "git_worktree_root", "project_root_markers"]
    assert index.entries == []


def test_shared_unreadable_root_probe_reused_and_diagnostics_replayed(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home
    base = home / ".shared" / "skills"
    base.mkdir(parents=True)
    deny_read(base)
    registry = {
        "a1": _agent("a1", _root("r1", ".shared/skills")),
        "a2": _agent("a2", _root("r2", ".shared/skills")),
    }
    unreadable_calls: list[Path] = []
    orig_listdir = discovery_module.os.listdir

    def denied_listdir(path: Path) -> list[str]:
        if path == base:
            unreadable_calls.append(path)
            raise PermissionError("injected root-list denial")
        return orig_listdir(path)

    monkeypatch.setattr(discovery_module.os, "listdir", denied_listdir)
    try:
        index = discover(home, home, registry)
    finally:
        restore_read(base, 0o755)
    assert unreadable_calls == [base]
    assert [
        (item.agent_id, item.root_id, item.path, item.detail) for item in index.unreadable_roots
    ] == [
        ("a1", "r1", str(base), ERR_PERMISSION_DENIED),
        ("a2", "r2", str(base), ERR_PERMISSION_DENIED),
    ]
    assert index.entries == []


def test_root_probe_errors_are_not_cached(mock_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = mock_home
    base = home / ".shared" / "skills"
    make_skill(base / "skill", "skill", "Capability.")
    registry = {
        "a1": _agent("a1", _root("r1", ".shared/skills")),
        "a2": _agent("a2", _root("r2", ".shared/skills")),
    }
    orig_listdir = discovery_module.os.listdir
    calls: list[Path] = []

    def flaky_listdir(path: Path) -> list[str]:
        if path == base:
            calls.append(path)
            if len(calls) == 1:
                raise OSError("transient probe failure")
        return orig_listdir(path)

    monkeypatch.setattr(discovery_module.os, "listdir", flaky_listdir)
    index = discover(home, home, registry)
    assert calls[:2] == [base, base]
    assert len(index.entries) == 1
    entry = index.entries[0]
    assert entry.name == "skill"
    assert {hit.agent_id for hit in entry.hits} == {"a2"}


def test_shared_recursive_listing_replays_truncation_for_each_root(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home
    base = home / ".deep" / "skills"
    deep = base
    for part in ("a", "b", "c", "d", "e"):
        deep = deep / part
        deep.mkdir(parents=True, exist_ok=True)
    registry = {
        "a1": _agent("a1", _root("r1", ".deep/skills", recursive=True)),
        "a2": _agent("a2", _root("r2", ".deep/skills", recursive=True)),
    }
    calls: list[Path] = []
    orig_recursive = discovery_module._list_recursive_entries

    def tracking_recursive(base_path: Path, *args: Any, **kwargs: Any) -> Any:
        calls.append(base_path)
        return orig_recursive(base_path, *args, **kwargs)

    monkeypatch.setattr(discovery_module, "_list_recursive_entries", tracking_recursive)
    index = discover(home, home, registry)
    assert calls == [base]
    truncated = [item for item in index.unreadable_roots if item.detail == "depth_limit_truncated"]
    assert {(item.agent_id, item.root_id, item.path) for item in truncated} == {
        ("a1", "r1", str(base)),
        ("a2", "r2", str(base)),
    }


# --- Per-call lifetime, refresh and cancellation --------------------------


def test_discovery_caches_are_call_local_and_see_refresh(mock_home: Path) -> None:
    home = mock_home
    canonical, _alias = _two_alias_farm(home)
    registry = {
        "a1": _agent("a1", _root("r1", ".agents/skills")),
        "a2": _agent("a2", _root("r2", ".claude/skills")),
    }
    first = discover(home, home, registry)
    first_entry = next(entry for entry in first.entries if entry.name == "shared")
    assert first_entry.content_hash is not None

    make_skill(canonical, "shared", "Updated capability.", body="# Updated\n")
    make_skill(home / ".agents" / "skills" / "new-skill", "new-skill", "New capability.")

    second = discover(home, home, registry)
    second_entry = next(entry for entry in second.entries if entry.name == "shared")
    assert second_entry.content_hash != first_entry.content_hash
    assert second_entry.parse is not None
    assert second_entry.parse.description == "Updated capability."
    assert any(entry.name == "new-skill" for entry in second.entries)


def test_cancelled_build_does_not_publish_partial_cache(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home
    _canonical, _alias = _two_alias_farm(home)
    registry = {
        "a1": _agent("a1", _root("r1", ".agents/skills")),
        "a2": _agent("a2", _root("r2", ".claude/skills")),
    }
    orig_parse = discovery_module.parse_skill
    attempts = 0

    def cancel_once(path: Path, *args: Any, **kwargs: Any) -> Any:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise CaptureCancelled()
        return orig_parse(path, *args, **kwargs)

    monkeypatch.setattr(discovery_module, "parse_skill", cancel_once)
    with pytest.raises(CaptureCancelled):
        discover(home, home, registry)
    index = discover(home, home, registry)
    assert attempts == 2
    assert len(index.entries) == 1
    entry = index.entries[0]
    assert entry.content_hash is not None
    assert len(entry.hits) == 2


def test_cancelled_listing_is_not_cached(mock_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = mock_home
    make_skill(home / ".agents" / "skills" / "shared", "shared", "Shared.")
    registry = {"a1": _agent("a1", _root("r1", ".agents/skills"))}
    orig_list = discovery_module._list_entries
    attempts = 0

    def cancel_once(base_path: Path, *args: Any, **kwargs: Any) -> Any:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise CaptureCancelled()
        return orig_list(base_path, *args, **kwargs)

    monkeypatch.setattr(discovery_module, "_list_entries", cancel_once)
    with pytest.raises(CaptureCancelled):
        discover(home, home, registry)
    index = discover(home, home, registry)
    assert attempts == 2
    assert [entry.name for entry in index.entries] == ["shared"]
