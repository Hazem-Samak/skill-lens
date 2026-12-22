"""TOML loader for agent definitions.

Reads ``skill_lens/registry/agents/*.toml`` into frozen dataclasses. Every
root carries an explicit ``rank`` and ``rule_id`` so the resolver never has to
guess precedence and every emitted reason is traceable to a provenance tag.
"""

from __future__ import annotations

import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from skill_lens.core.oscompat import PROGRAM_DATA_PREFIX, root_applies_to_platform
from skill_lens.models.enums import EntryFormat, Evidence, RootBase, Scope
from skill_lens.registry import REGISTRY_DIR


@dataclass(frozen=True, slots=True)
class AgentRoot:
    """A single directory an agent searches for skills."""

    id: str
    kind: str
    path: str
    scope: Scope
    rank: int
    rule_id: str
    evidence: Evidence
    nested_rule_id: str | None = None
    file_rule_id: str | None = None
    recursive: bool = False
    base: RootBase = RootBase.HOME
    entry_format: EntryFormat = EntryFormat.DIRECTORY
    loadability: str | None = None
    shared_alias: bool = False

    @property
    def is_project(self) -> bool:
        return self.kind == "project"

    @property
    def is_absolute(self) -> bool:
        """True for a system root outside the home folder.

        ``/...`` on macOS/Linux, ``%ProgramData%/...`` on Windows.
        """
        return self.path.startswith("/") or self.path.startswith(PROGRAM_DATA_PREFIX)


@dataclass(frozen=True, slots=True)
class AgentDefinition:
    """Everything Skill Lens knows about how one agent finds and ranks skills."""

    id: str
    name: str
    identity_source: str
    collision_policy: str
    policy_evidence: Evidence
    coexist_policy: str
    walk_boundary: str
    unsearched_rule_id: str
    source: str = ""
    disabled_rule_id: str | None = None
    disabled_settings: str | None = None
    disabled_key: str | None = None
    ambiguous_rule_id: str | None = None
    roots: tuple[AgentRoot, ...] = field(default_factory=tuple)

    def root_by_id(self, root_id: str) -> AgentRoot | None:
        for root in self.roots:
            if root.id == root_id:
                return root
        return None


def _parse_root(raw: dict[str, Any]) -> AgentRoot:
    base = RootBase(raw.get("base", "home"))
    # External, legacy, or undeclared agent roots fallback to standalone_md if
    # file_rule_id is present, otherwise directory; some native roots remain
    # undeclared so no all-shipped assertion is made.
    entry_format = EntryFormat(
        raw.get(
            "entry_format",
            "standalone_md" if raw.get("file_rule_id") else "directory",
        )
    )
    return AgentRoot(
        id=raw["id"],
        kind=raw["kind"],
        path=raw["path"],
        scope=Scope(raw["scope"]),
        rank=int(raw["rank"]),
        rule_id=raw["rule_id"],
        evidence=Evidence(raw["evidence"]),
        nested_rule_id=raw.get("nested_rule_id"),
        file_rule_id=raw.get("file_rule_id"),
        recursive=bool(raw.get("recursive", False)),
        base=base,
        entry_format=entry_format,
        loadability=raw.get("loadability"),
        shared_alias=bool(raw.get("shared_alias", False)),
    )


def roots_for_platform(roots: tuple[AgentRoot, ...], platform: str) -> tuple[AgentRoot, ...]:
    """Keep only the roots that exist on ``platform``, in registry order.

    The filter runs once, at load time, so nothing downstream ever sees a
    root that cannot apply: on macOS/Linux the loaded definitions are exactly
    what they were before Windows support existed.
    """
    return tuple(root for root in roots if root_applies_to_platform(root.path, platform))


def load_agent_file(path: Path, platform: str | None = None) -> AgentDefinition:
    """Load one agent TOML file into an :class:`AgentDefinition`."""
    if platform is None:
        platform = sys.platform
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    roots = roots_for_platform(tuple(_parse_root(raw) for raw in data.get("roots", ())), platform)
    return AgentDefinition(
        id=data["id"],
        name=data["name"],
        identity_source=data.get("identity_source", "frontmatter_name"),
        collision_policy=data.get("collision_policy", "Unknown"),
        policy_evidence=Evidence(data.get("policy_evidence", "inferred")),
        coexist_policy=data.get("coexist_policy", "ambiguous"),
        walk_boundary=data.get("walk_boundary", "git_root"),
        unsearched_rule_id=data.get("unsearched_rule_id", f"{data['id']}_search_roots"),
        source=data.get("source", ""),
        disabled_rule_id=data.get("disabled_rule_id"),
        disabled_settings=data.get("disabled_settings"),
        disabled_key=data.get("disabled_key"),
        ambiguous_rule_id=data.get("ambiguous_rule_id"),
        roots=roots,
    )


#: Parsed bundled registry definitions, keyed by ``(platform, registry location)``.
#: Only the immutable package registry is cached; explicit directories are read fresh.
_BUNDLED_REGISTRY_CACHE: dict[tuple[str, Path], dict[str, AgentDefinition]] = {}


def _load_registry_directory(registry_dir: Path) -> dict[str, AgentDefinition]:
    agents: dict[str, AgentDefinition] = {}
    for path in sorted(registry_dir.glob("*.toml")):
        agent = load_agent_file(path)
        agents[agent.id] = agent
    return agents


def load_registry(directory: Path | None = None) -> dict[str, AgentDefinition]:
    """Load every agent definition, keyed by agent id.

    Bundled definitions are immutable at runtime, so their parsed result is
    cached per platform and registry location. Callers always receive a new
    dictionary, and explicit directories are re-read every time.
    """
    platform = sys.platform
    if directory is not None:
        return _load_registry_directory(directory)
    key = (platform, REGISTRY_DIR)
    cached = _BUNDLED_REGISTRY_CACHE.get(key)
    if cached is None:
        cached = _load_registry_directory(REGISTRY_DIR)
        _BUNDLED_REGISTRY_CACHE[key] = cached
    return dict(cached)


def list_agents(directory: Path | None = None) -> list[AgentDefinition]:
    """Return all agents sorted by id."""
    return sorted(load_registry(directory).values(), key=lambda agent: agent.id)


def load_agent(agent_id: str, directory: Path | None = None) -> AgentDefinition:
    """Load a single agent by id, raising ``KeyError`` when unknown."""
    registry = load_registry(directory)
    try:
        return registry[agent_id]
    except KeyError:
        known = ", ".join(sorted(registry))
        raise KeyError(f"unknown agent '{agent_id}'. Known agents: {known}") from None


__all__ = [
    "AgentDefinition",
    "AgentRoot",
    "list_agents",
    "load_agent",
    "load_agent_file",
    "load_registry",
    "roots_for_platform",
]
