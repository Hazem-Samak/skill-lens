"""Regression tests for the ordered resolution index (#38)."""

from __future__ import annotations

import copy
import pickle
from collections.abc import Iterator
from dataclasses import FrozenInstanceError, asdict, fields, replace
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest

import skill_lens.core.config as config_module
import skill_lens.core.lookup as lookup_module
import skill_lens.core.resolver as resolver_module
import skill_lens.core.search as search_module
from skill_lens.core.config import (
    OpenCodePermissionRule,
    ResolvedAgentControls,
    resolve_candidate_controls,
)
from skill_lens.core.discovery import (
    DiscoveredEntry,
    DiscoveryIndex,
    RootHit,
    canonical_key,
    discover,
)
from skill_lens.core.lookup import (
    CandidateLookup,
    build_candidate_lookup,
    entrypoint_alias,
    gemini_skill_name,
)
from skill_lens.core.resolver import Candidate, _candidates_for, resolve_skill
from skill_lens.core.scanner import ScanReport, ScanSummary
from skill_lens.core.search import build_search_report
from skill_lens.core.snapshot import capture_session, entry_for_path, snapshot_why
from skill_lens.core.snapshot_models import FrozenDiscoveryIndex, SessionSnapshot
from skill_lens.models import dumps
from skill_lens.models.doctor import DoctorReport
from skill_lens.models.enums import HeadlineState, ParseStatus, PermissionEffect, Scope
from skill_lens.models.parsing import CanonicalResult, CanonicalStatus, ParseResult
from skill_lens.registry.loader import AgentDefinition, load_registry
from tests.fixtures.builders import make_skill, symlink, write_skill


def _reference_candidates_for(
    agent: AgentDefinition,
    index: DiscoveryIndex | FrozenDiscoveryIndex,
    name: str,
    *,
    controls: ResolvedAgentControls,
    explicit_overrides: frozenset[str] | None = None,
    candidate_lookup: CandidateLookup | None = None,
) -> list[Candidate]:
    """Original linear scan, kept as the reference the indexed lookup must match."""
    del candidate_lookup
    fallback_root_id = resolver_module._default_root_id(agent)
    candidates: list[Candidate] = []
    for entry in index.entries:
        hits = resolver_module._searched_hits(agent, entry)
        if hits:
            best: dict[str, RootHit] = {}
            for hit in hits:
                path = hit.entrypoint_path
                current = best.get(path)
                if agent.id == "opencode":
                    hit_key = (hit.rank, hit.specificity)
                    cur_key = (current.rank, current.specificity) if current else (-1, -1)
                else:
                    hit_key = (hit.rank, 0)
                    cur_key = (current.rank, 0) if current else (-1, 0)
                if current is None or hit_key > cur_key:
                    best[path] = hit
            for hit in best.values():
                hit_names = resolver_module._hit_identity_names(agent, entry, hit)
                if name in hit_names:
                    ctrls = resolve_candidate_controls(
                        agent,
                        entry,
                        hit,
                        hit_names,
                        controls=controls,
                        captured_disabled_overrides=explicit_overrides,
                    )
                    candidates.append(
                        Candidate(
                            entry=entry,
                            hit=hit,
                            searched=True,
                            overridden=ctrls.is_disabled,
                        )
                    )
        else:
            aliases = {entrypoint_alias(h.entrypoint_path, h.is_file) for h in entry.hits}
            if entry.entrypoint_paths:
                aliases.update(entrypoint_alias(p, entry.is_file) for p in entry.entrypoint_paths)
            aliases.add(entry.name)
            fm = (
                entry.parse.frontmatter_name
                if entry.parse and entry.parse.frontmatter_name
                else None
            )
            if fm is not None and agent.id == "gemini":
                fm = gemini_skill_name(fm)
            if agent.identity_source == "directory_name":
                matches = name in aliases
                supported_identities = aliases
            elif agent.identity_source == "frontmatter_name":
                matches = (name == fm) if fm else (name in aliases)
                supported_identities = {fm} if fm else aliases
            else:
                matches = (name in aliases) or (fm is not None and name == fm)
                supported_identities = aliases | ({fm} if fm else set())
            if matches:
                rep_hit = resolver_module._representative_hit(agent, entry, fallback_root_id)
                ctrls = resolve_candidate_controls(
                    agent,
                    entry,
                    rep_hit,
                    supported_identities,
                    controls=controls,
                    captured_disabled_overrides=explicit_overrides,
                )
                candidates.append(
                    Candidate(
                        entry=entry,
                        hit=rep_hit,
                        searched=False,
                        overridden=ctrls.is_disabled,
                    )
                )
    return candidates


def _signature(candidates: list[Candidate]) -> list[tuple[object, ...]]:
    return [
        (
            item.entry.entrypoint_path,
            item.entry.canonical_path,
            item.hit,
            item.searched,
            item.overridden,
        )
        for item in candidates
    ]


def _rich_scenario(home: Path) -> None:
    """Aliases, frontmatter policies, duplicate names, standalone files and symlinks."""
    make_skill(home / ".claude" / "skills" / "folder-key", "declared-key", "Folder copy.")
    make_skill(home / ".claude" / "skills" / "dup", "dup", "Claude duplicate.")
    make_skill(home / ".agents" / "skills" / "dup", "dup", "Shared duplicate.")
    make_skill(home / ".agents" / "skills" / "linked-target", "linked-target", "Link target.")
    symlink(home / ".agents" / "skills" / "linked-target", home / ".claude" / "skills" / "linked")
    write_skill(
        home / ".gemini" / "config" / "skills",
        "---\nname: declared-file\ndescription: Standalone file copy.\n---\n# File\n",
        filename="file-key.md",
    )


def _minimal_snapshot(
    frozen: FrozenDiscoveryIndex, registry: tuple[AgentDefinition, ...], home: Path
) -> SessionSnapshot:
    return SessionSnapshot(
        generation=1,
        home=home,
        cwd=home,
        registry=registry,
        index=frozen,
        files={},
        config_inputs={},
        disabled_overrides={"claude": frozenset()},
        display_paths={},
        same_locations=frozenset(),
        scan=ScanReport(
            home=str(home),
            cwd=str(home),
            summary=ScanSummary((), 0, 0, 0, 0, 0, 0),
            skills=(),
            unreadable=(),
        ),
        doctor=DoctorReport(home=str(home), cwd=str(home), findings=()),
    )


def test_indexed_candidates_match_linear_reference_across_agents_and_names(
    mock_home: Path,
) -> None:
    _rich_scenario(mock_home)
    home = mock_home.resolve()
    registry = load_registry()
    index = discover(home, home, registry)
    lookup = build_candidate_lookup(index.entries)
    names = [
        "folder-key",
        "declared-key",
        "dup",
        "linked",
        "linked-target",
        "file-key",
        "declared-file",
        "missing-skill",
    ]
    controls = ResolvedAgentControls(agent_id="test")
    overrides = frozenset({"declared-key", "declared-file"})
    for agent in registry.values():
        for name in names:
            indexed = _candidates_for(
                agent,
                index,
                name,
                controls=controls,
                explicit_overrides=overrides,
                candidate_lookup=lookup,
            )
            reference = _reference_candidates_for(
                agent,
                index,
                name,
                controls=controls,
                explicit_overrides=overrides,
            )
            assert _signature(indexed) == _signature(reference), (agent.id, name)


def test_full_reports_match_reference_for_live_frozen_and_shared_lookup(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _rich_scenario(mock_home)
    home = mock_home.resolve()
    registry = load_registry()
    index = discover(home, home, registry)
    frozen = FrozenDiscoveryIndex(
        home=str(home),
        cwd=str(home),
        entries=tuple(index.entries),
        unreadable_roots=tuple(index.unreadable_roots),
    )
    lookup = build_candidate_lookup(index.entries)
    names = ["folder-key", "declared-key", "dup", "linked", "file-key", "declared-file", "nope"]
    for agent_id in registry:
        controls = ResolvedAgentControls(agent_id=agent_id)
        for name in names:
            with monkeypatch.context() as patch:
                patch.setattr(resolver_module, "_candidates_for", _reference_candidates_for)
                reference = resolve_skill(
                    name,
                    agent_id,
                    home,
                    home,
                    index=index,
                    registry=registry,
                    controls=controls,
                    disabled_overrides=frozenset({"declared-key"}),
                )
            shared = resolve_skill(
                name,
                agent_id,
                home,
                home,
                index=index,
                registry=registry,
                controls=controls,
                disabled_overrides=frozenset({"declared-key"}),
                candidate_lookup=lookup,
            )
            frozen_report = resolve_skill(
                name,
                agent_id,
                home,
                home,
                index=frozen,
                registry=registry,
                controls=controls,
                disabled_overrides=frozenset({"declared-key"}),
            )
            assert dumps(shared.to_dict()) == dumps(reference.to_dict()), (agent_id, name)
            assert dumps(frozen_report.to_dict()) == dumps(reference.to_dict()), (agent_id, name)


def test_file_directory_aliases_and_frontmatter_policies(mock_home: Path) -> None:
    _rich_scenario(mock_home)
    home = mock_home.resolve()
    registry = load_registry()
    index = discover(home, home, registry)

    # Claude is hybrid: both folder and declared names resolve the directory copy.
    assert resolve_skill("folder-key", "claude", home, home, index=index).headline is (
        HeadlineState.ACTIVE
    )
    assert resolve_skill("declared-key", "claude", home, home, index=index).headline is (
        HeadlineState.ACTIVE
    )
    # Codex is frontmatter-only and does not reach the claude directory root.
    codex_alias = resolve_skill("folder-key", "codex", home, home, index=index)
    assert codex_alias.found is False
    codex_fm = resolve_skill("declared-key", "codex", home, home, index=index)
    assert codex_fm.found is True
    assert codex_fm.headline is HeadlineState.UNSEARCHED

    # OpenCode is directory-name-only and reaches ~/.claude/skills as a searched root.
    assert resolve_skill("folder-key", "opencode", home, home, index=index).headline is (
        HeadlineState.ACTIVE
    )
    assert resolve_skill("declared-key", "opencode", home, home, index=index).found is False

    # Antigravity reads standalone .md files: the stem is the searched alias.
    assert resolve_skill("file-key", "antigravity", home, home, index=index).headline is (
        HeadlineState.ACTIVE
    )
    assert resolve_skill("declared-file", "antigravity", home, home, index=index).headline is (
        HeadlineState.ACTIVE
    )
    unsearched = resolve_skill("declared-file", "claude", home, home, index=index)
    assert unsearched.headline is HeadlineState.UNSEARCHED


def test_duplicate_names_ties_and_control_overrides(mock_home: Path) -> None:
    _rich_scenario(mock_home)
    home = mock_home.resolve()
    registry = load_registry()
    index = discover(home, home, registry)

    # Duplicate names across two roots keep discovery order and ranking.
    open_report = resolve_skill("dup", "opencode", home, home, index=index)
    assert [c.state for c in open_report.candidates] == [
        HeadlineState.ACTIVE,
        HeadlineState.SHADOWED,
    ]
    assert all("dup" in c.installation.entrypoint_path for c in open_report.candidates)

    # Explicit name disabled override applies without changing candidate order.
    disabled = resolve_skill(
        "declared-key",
        "claude",
        home,
        home,
        index=index,
        registry=registry,
        disabled_overrides=frozenset({"declared-key"}),
    )
    assert disabled.headline is HeadlineState.DISABLED
    assert disabled.candidates[0].permission is PermissionEffect.DENY

    # OpenCode permission rules deny by directory alias.
    controls = ResolvedAgentControls(
        agent_id="opencode",
        opencode_rules=(OpenCodePermissionRule(resource="folder-*", effect="deny"),),
    )
    denied = resolve_skill(
        "folder-key",
        "opencode",
        home,
        home,
        index=index,
        registry=registry,
        controls=controls,
        disabled_overrides=frozenset(),
    )
    assert denied.headline is HeadlineState.DISABLED

    # Equal-rank copies produce AMBIGUOUS with deterministic candidate ordering.
    parse = ParseResult(
        status=ParseStatus.VALID,
        directory_name="tie",
        body="body",
        frontmatter_name="tie",
        description="Tie copy.",
        source_path="/tie/SKILL.md",
        errors=(),
        frontmatter={},
    )
    entries = []
    for root_path in ("/root-a/tie", "/root-b/tie"):
        hit = RootHit(
            agent_id="claude",
            root_id="claude_personal",
            rank=100,
            rule_id="claude_personal_beats_project",
            evidence="documented",
            scope=Scope.USER,
            entrypoint_path=root_path,
            is_file=False,
        )
        entries.append(
            DiscoveredEntry(
                entrypoint_path=root_path,
                name="tie",
                is_file=False,
                is_symlink=False,
                canonical=CanonicalResult(
                    status=CanonicalStatus.OK,
                    entrypoint_path=root_path,
                    resolved_path=root_path,
                    is_symlink=False,
                ),
                parse=parse,
                content_hash="sha256:tie",
                hits=(hit,),
            )
        )
    tie_index = DiscoveryIndex(home=str(home), cwd=str(home), entries=entries)
    tie_lookup = build_candidate_lookup(entries)
    tie_report = resolve_skill(
        "tie",
        "claude",
        home,
        home,
        index=tie_index,
        registry=registry,
        disabled_overrides=frozenset(),
        candidate_lookup=tie_lookup,
    )
    assert tie_report.headline is HeadlineState.AMBIGUOUS
    assert [c.installation.entrypoint_path for c in tie_report.candidates] == [
        "/root-a/tie",
        "/root-b/tie",
    ]
    reference = _reference_candidates_for(
        registry["claude"],
        tie_index,
        "tie",
        controls=ResolvedAgentControls(agent_id="claude"),
    )
    indexed = _candidates_for(
        registry["claude"],
        tie_index,
        "tie",
        controls=ResolvedAgentControls(agent_id="claude"),
        candidate_lookup=tie_lookup,
    )
    assert _signature(indexed) == _signature(reference)


def test_missing_keys_and_rebuilt_snapshot_lookups(mock_home: Path) -> None:
    _rich_scenario(mock_home)
    home = mock_home.resolve()
    registry = load_registry()
    missing = resolve_skill("never-existed", "claude", home, home)
    assert missing.found is False
    assert missing.headline is HeadlineState.UNSEARCHED

    snapshot = capture_session(generation=1, home=home, cwd=home, registry=registry)
    with pytest.raises(KeyError) as missing_key:
        entry_for_path(snapshot, "missing")
    assert missing_key.value.args[0] == "unknown canonical key 'missing'"
    first_key = canonical_key(snapshot.index.entries[0])
    with pytest.raises(KeyError) as missing_agent:
        snapshot_why(snapshot, first_key, "nope")
    assert missing_agent.value.args[0].startswith("unknown agent 'nope'. Known agents: ")

    key = next(
        canonical_key(entry) for entry in snapshot.index.entries if entry.name == "folder-key"
    )
    before = snapshot_why(snapshot, key, "claude")
    assert before.headline is HeadlineState.ACTIVE

    # A rebuilt snapshot gets rebuilt read-only maps, while the old snapshot stays intact.
    make_skill(home / ".claude" / "skills" / "extra-key", "extra-key", "Extra.")
    refreshed = capture_session(generation=2, home=home, cwd=home, registry=registry)
    assert "extra-key" in {entry.name for entry in refreshed.index.entries}
    assert key in refreshed.index.entries_by_key
    assert "extra-key" not in {entry.name for entry in snapshot.index.entries}
    assert snapshot_why(refreshed, key, "claude").to_dict() == before.to_dict()


class _CountingEntries:
    def __init__(self, entries: tuple[DiscoveredEntry, ...]) -> None:
        self._entries = entries
        self.iterations = 0

    def __iter__(self) -> Iterator[DiscoveredEntry]:
        self.iterations += 1
        return iter(self._entries)


def test_frozen_lookups_are_immutable_and_avoid_entry_scans(mock_home: Path) -> None:
    _rich_scenario(mock_home)
    home = mock_home.resolve()
    registry = load_registry()
    live = discover(home, home, registry)
    counting = _CountingEntries(tuple(live.entries))
    frozen = FrozenDiscoveryIndex(
        home=str(home),
        cwd=str(home),
        entries=counting,  # type: ignore[arg-type]
        unreadable_roots=tuple(live.unreadable_roots),
    )
    assert counting.iterations <= 2
    counting.iterations = 0

    snapshot = _minimal_snapshot(frozen, tuple(registry.values()), home)
    first_key = canonical_key(live.entries[0])
    assert entry_for_path(snapshot, first_key).entrypoint_path == live.entries[0].entrypoint_path
    for _ in range(10):
        snapshot_why(snapshot, first_key, "claude")
        resolve_skill(
            "folder-key",
            "claude",
            home,
            home,
            index=frozen,
            registry=registry,
            disabled_overrides=frozenset(),
        )
    assert counting.iterations == 0

    # Strict read-only maps and slots.
    assert isinstance(frozen.candidate_lookup.buckets, MappingProxyType)
    assert isinstance(frozen.entries_by_key, MappingProxyType)
    assert isinstance(snapshot.registry_by_id, MappingProxyType)
    with pytest.raises(TypeError):
        frozen.entries_by_key["x"] = live.entries[0]  # type: ignore[index]
    with pytest.raises(TypeError):
        frozen.candidate_lookup.buckets["x"] = ()  # type: ignore[index]
    with pytest.raises(TypeError):
        snapshot.registry_by_id["claude"] = registry["claude"]  # type: ignore[index]
    slots = frozen.candidate_lookup.slots_for("folder-key")
    assert isinstance(slots, tuple)
    with pytest.raises(FrozenInstanceError):
        frozen._entries_by_key = MappingProxyType({})  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        snapshot._registry_by_id = MappingProxyType({})  # type: ignore[misc]

    # First canonical-key match and replace rebuilds maps.
    first_entry = live.entries[0]
    resolved = first_entry.canonical_path or first_entry.entrypoint_path
    duplicate = replace(
        first_entry,
        entrypoint_path="/duplicate/folder-key",
        canonical=CanonicalResult(
            status=CanonicalStatus.OK,
            entrypoint_path="/duplicate/folder-key",
            resolved_path=resolved,
            is_symlink=False,
        ),
    )
    dup_frozen = FrozenDiscoveryIndex(
        home=str(home),
        cwd=str(home),
        entries=(first_entry, duplicate),
        unreadable_roots=(),
    )
    assert dup_frozen.entries_by_key[canonical_key(first_entry)] is first_entry
    rebuilt = replace(dup_frozen, entries=(duplicate,))
    assert rebuilt.entries_by_key[canonical_key(duplicate)] is duplicate
    rebuilt_snapshot = replace(snapshot, registry=(registry["codex"],))
    assert set(rebuilt_snapshot.registry_by_id) == {"codex"}


def test_mutable_index_direct_calls_do_not_keep_stale_lookup(mock_home: Path) -> None:
    _rich_scenario(mock_home)
    home = mock_home.resolve()
    registry = load_registry()
    index = discover(home, home, registry)
    assert resolve_skill("folder-key", "claude", home, home, index=index).found is True
    index.entries[:] = [entry for entry in index.entries if entry.name != "folder-key"]
    assert resolve_skill("folder-key", "claude", home, home, index=index).found is False


def test_search_builds_one_shared_lookup_for_all_resolutions(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _rich_scenario(mock_home)
    home = mock_home.resolve()
    registry = load_registry()
    index = discover(home, home, registry)
    builds: list[object] = []
    original_build = lookup_module.build_candidate_lookup

    def counting_build(entries: Any) -> CandidateLookup:
        builds.append(entries)
        return original_build(entries)

    monkeypatch.setattr(search_module, "build_candidate_lookup", counting_build)

    def forbidden_build(entries: Any) -> CandidateLookup:
        raise AssertionError("resolve_skill rebuilt the candidate lookup instead of sharing it")

    monkeypatch.setattr(resolver_module, "build_candidate_lookup", forbidden_build)
    report = build_search_report("copy", home, home, index=index, registry=registry)
    assert report.results
    assert len(builds) == 1


def test_opencode_pattern_cache_is_bounded_and_preserves_semantics() -> None:
    config_module._compiled_opencode_pattern.cache_clear()
    controls = ResolvedAgentControls(
        agent_id="opencode",
        opencode_rules=(
            OpenCodePermissionRule(resource="test[1]", effect="deny"),
            OpenCodePermissionRule(resource="wild*", effect="ask"),
        ),
    )
    assert controls.evaluate_opencode_permission("test[1]") is PermissionEffect.DENY
    assert controls.evaluate_opencode_permission("test1") is PermissionEffect.ALLOW
    assert controls.evaluate_opencode_permission("wildcard") is PermissionEffect.ASK
    info = config_module._compiled_opencode_pattern.cache_info()
    assert info.maxsize == config_module._OPENCODE_PATTERN_CACHE_SIZE
    assert info.hits >= 3
    for i in range(config_module._OPENCODE_PATTERN_CACHE_SIZE + 20):
        config_module._opencode_pattern_matches(f"pattern-{i}-*", "pattern-body")
    bounded = config_module._compiled_opencode_pattern.cache_info()
    assert bounded.currsize == bounded.maxsize
    config_module._compiled_opencode_pattern.cache_clear()


def test_frozen_models_serialize_only_original_fields(mock_home: Path) -> None:
    _rich_scenario(mock_home)
    home = mock_home.resolve()
    registry = load_registry()
    live = discover(home, home, registry)

    frozen = FrozenDiscoveryIndex(
        home=str(home),
        cwd=str(home),
        entries=tuple(live.entries),
        unreadable_roots=tuple(live.unreadable_roots),
    )
    assert [f.name for f in fields(FrozenDiscoveryIndex)] == [
        "home",
        "cwd",
        "entries",
        "unreadable_roots",
    ]
    frozen_dict = asdict(frozen)
    assert set(frozen_dict) == {"home", "cwd", "entries", "unreadable_roots"}
    assert frozen_dict["entries"]
    assert frozen_dict["unreadable_roots"] == frozen.unreadable_roots

    same = FrozenDiscoveryIndex(
        home=str(home),
        cwd=str(home),
        entries=tuple(live.entries),
        unreadable_roots=tuple(live.unreadable_roots),
    )
    assert frozen == same
    assert asdict(frozen) == asdict(same)
    assert frozen.entries_by_key is frozen.entries_by_key
    rebuilt = replace(frozen, entries=())
    assert rebuilt.entries_by_key == {}
    assert frozen.entries_by_key
    with pytest.raises(FrozenInstanceError):
        frozen._entries_by_key = MappingProxyType({})  # type: ignore[misc]

    empty = FrozenDiscoveryIndex(home="/tmp", cwd="/tmp")
    assert asdict(empty) == {
        "home": "/tmp",
        "cwd": "/tmp",
        "entries": (),
        "unreadable_roots": (),
    }

    snapshot = _minimal_snapshot(empty, tuple(registry.values()), home)
    snapshot = replace(snapshot, resolved_controls={})
    snapshot_fields = [
        "generation",
        "home",
        "cwd",
        "registry",
        "index",
        "files",
        "config_inputs",
        "disabled_overrides",
        "display_paths",
        "same_locations",
        "scan",
        "doctor",
        "resolved_controls",
    ]
    assert [f.name for f in fields(SessionSnapshot)] == snapshot_fields
    snapshot_dict = asdict(snapshot)
    assert set(snapshot_dict) == set(snapshot_fields)
    assert "_registry_by_id" not in snapshot_dict
    assert "_candidate_lookup" not in snapshot_dict["index"]
    assert "_entries_by_key" not in snapshot_dict["index"]
    assert snapshot.registry_by_id is snapshot.registry_by_id
    rebuilt_snapshot = replace(snapshot, registry=(registry["codex"],))
    assert set(rebuilt_snapshot.registry_by_id) == {"codex"}
    with pytest.raises(FrozenInstanceError):
        snapshot._registry_by_id = MappingProxyType({})  # type: ignore[misc]


def test_frozen_models_rebuild_derived_caches_after_copy_and_unpickle(
    mock_home: Path,
) -> None:
    _rich_scenario(mock_home)
    home = mock_home.resolve()
    registry = load_registry()
    live = discover(home, home, registry)
    frozen = FrozenDiscoveryIndex(
        home=str(home),
        cwd=str(home),
        entries=tuple(live.entries),
        unreadable_roots=tuple(live.unreadable_roots),
    )
    first_key = canonical_key(frozen.entries[0])
    expected_slots = frozen.candidate_lookup.slots_for("folder-key")
    assert expected_slots
    assert frozen.entries_by_key[first_key] is frozen.entries[0]

    restored_indexes = (
        copy.copy(frozen),
        copy.deepcopy(frozen),
        pickle.loads(pickle.dumps(frozen)),
    )
    for restored in restored_indexes:
        assert restored == frozen
        assert asdict(restored) == asdict(frozen)
        assert restored.entries_by_key == frozen.entries_by_key
        assert restored.entries_by_key is restored.entries_by_key
        assert restored.candidate_lookup.buckets == frozen.candidate_lookup.buckets
        assert restored.candidate_lookup.slots_for("folder-key") == expected_slots
        assert (
            resolve_skill(
                "folder-key",
                "claude",
                home,
                home,
                index=restored,
                registry=registry,
                disabled_overrides=frozenset(),
            ).found
            is True
        )
        with pytest.raises(FrozenInstanceError):
            restored._entries_by_key = MappingProxyType({})  # type: ignore[misc]

    snapshot = replace(
        _minimal_snapshot(frozen, tuple(registry.values()), home),
        resolved_controls={},
    )
    restored_snapshots = (
        copy.copy(snapshot),
        copy.deepcopy(snapshot),
        pickle.loads(pickle.dumps(snapshot)),
    )
    assert restored_snapshots[0].index is snapshot.index
    for restored_snapshot in restored_snapshots:
        assert restored_snapshot == snapshot
        assert restored_snapshot.registry_by_id == snapshot.registry_by_id
        assert restored_snapshot.registry_by_id is restored_snapshot.registry_by_id
        assert set(restored_snapshot.registry_by_id) == set(registry)
        assert restored_snapshot.index == frozen
        assert restored_snapshot.index.entries_by_key == frozen.entries_by_key
        assert restored_snapshot.index.candidate_lookup.slots_for("folder-key") == expected_slots
        with pytest.raises(FrozenInstanceError):
            restored_snapshot._registry_by_id = MappingProxyType({})  # type: ignore[misc]


def test_frozen_index_construction_has_no_filesystem_reads(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _rich_scenario(mock_home)
    home = mock_home.resolve()
    registry = load_registry()
    live = discover(home, home, registry)

    def forbidden(*args: object, **kwargs: object) -> object:
        raise AssertionError("resolution lookup must not read the filesystem")

    monkeypatch.setattr(Path, "read_bytes", forbidden)
    monkeypatch.setattr(Path, "read_text", forbidden)
    monkeypatch.setattr(Path, "exists", forbidden)
    frozen = FrozenDiscoveryIndex(home=str(home), cwd=str(home), entries=tuple(live.entries))
    entry = next(entry for entry in live.entries if entry.name == "folder-key")
    assert frozen.candidate_lookup.slots_for(entrypoint_alias(entry.entrypoint_path))
