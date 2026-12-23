"""The 3-axis resolution engine.

For one skill name, one agent and one working directory, this answers *why*
that name resolves the way it does. Every decision is derived from the agent
registry, so a reason is always traceable to a ``rule_id`` and an evidence tag
-- never invented.

The three axes:

* **Parse status** -- is the copy well-formed? (valid / malformed / ...)
* **Visibility**  -- can this agent's search rules see it? (searched / hidden)
* **Collision**   -- how does it relate to same-named copies? (winner / shadow)
"""

from __future__ import annotations

import json
import ntpath
import sys
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path, PureWindowsPath

from skill_lens.core import paths
from skill_lens.core.config import (
    ResolvedAgentControls,
    is_loadable_for_agent,
    kiro_name_invalid_reason,
    resolve_agent_controls,
    resolve_candidate_controls,
)
from skill_lens.core.discovery import (
    DiscoveredEntry,
    DiscoveryIndex,
    RootHit,
    canonical_key,
    discover,
    labels_for_entries,
)
from skill_lens.core.lookup import (
    CandidateLookup,
    SearchedCandidateSlot,
    build_candidate_lookup,
    entrypoint_alias,
    gemini_skill_name,
)
from skill_lens.core.oscompat import PROGRAM_DATA_PREFIX
from skill_lens.core.snapshot_models import FrozenDiscoveryIndex
from skill_lens.models.enums import (
    Collision,
    Evidence,
    HeadlineState,
    InvocationPolicy,
    LoadabilityStatus,
    ParseStatus,
    PermissionEffect,
    RootBase,
    Scope,
    Visibility,
)
from skill_lens.models.installation import SkillInstallation
from skill_lens.models.resolution import CandidateResolution, ResolutionReport, WhyEnvelope
from skill_lens.registry.loader import AgentDefinition, load_registry

_UNREADABLE_CANONICAL = "unreadable"
_CYCLE = "symlink_cycle"
_DANGLING = "dangling_symlink"
_DENIED = "permission_denied"

# Coexistence policies under which a lower-ranked copy is *not* suppressed.
# ``ambiguous``: ties / undocumented policy. ``merge``: every root is listed and
# no copy is documented to suppress the others (spec section 2, COEXISTS).
# ``namespace``: the higher-precedence copy keeps the bare name and differing
# lower variants stay reachable under a namespaced name.
_COEXISTING_POLICIES = frozenset({"ambiguous", "merge", "namespace"})

_FALLBACK_REASON = {
    HeadlineState.ACTIVE: "Winning copy for this agent.",
    HeadlineState.SHADOWED: "Suppressed by a higher-priority copy.",
    HeadlineState.COEXISTS: "Coexists with another copy for this name.",
    HeadlineState.DISABLED: "Explicitly turned off by agent configuration.",
    HeadlineState.UNSEARCHED: "Not searched by this agent.",
    HeadlineState.INVALID: "Rejected: invalid or unreadable skill.",
    HeadlineState.AMBIGUOUS: "Tie or undocumented collision policy.",
}

_NOT_FOUND_NOTE = "No copy of this skill name was found in any search root."


@dataclass(frozen=True, slots=True)
class Candidate:
    """One entrypoint of a discovered copy, evaluated for a single agent.

    A candidate is a *path*, not a canonical library: two entrypoints of the
    same library are two candidates, because precedence is judged on the
    entrypoint path (spec section 4). ``entrypoint_path`` therefore comes from
    ``hit`` -- the path this agent's root actually reaches the skill through.
    """

    entry: DiscoveredEntry
    hit: RootHit
    searched: bool
    overridden: bool

    @property
    def entrypoint_path(self) -> str:
        """The path this agent reaches the skill through."""
        return self.hit.entrypoint_path or self.entry.entrypoint_path

    @property
    def rank(self) -> int:
        return self.hit.rank if self.searched else -1

    @property
    def canonical_key(self) -> str:
        return self.entry.canonical_path or f"@{self.entry.entrypoint_path}"

    @property
    def reason_fragment(self) -> str:
        parse = self.entry.parse
        if parse is not None and parse.description:
            return parse.description
        if self.hit.nested:
            return "nested project copy"
        return "same-named copy"


# --- Small predicates ------------------------------------------------------


def _is_valid_for_agent(
    agent: AgentDefinition, entry: DiscoveredEntry, hit: RootHit | None = None
) -> bool:
    loadability, _ = is_loadable_for_agent(agent, entry, hit)
    return loadability is not LoadabilityStatus.INVALID


def _searched_hits(agent: AgentDefinition, entry: DiscoveredEntry) -> list[RootHit]:
    return [hit for hit in entry.hits if hit.agent_id == agent.id]


def _representative_hit(
    agent: AgentDefinition, entry: DiscoveredEntry, fallback_root_id: str
) -> RootHit:
    """The highest-ranked searched root that reaches ``entry`` for this agent."""
    hits = _searched_hits(agent, entry)
    if hits:
        return max(hits, key=lambda hit: (hit.rank, hit.specificity))
    root = agent.root_by_id(fallback_root_id)
    return RootHit(
        agent_id=agent.id,
        root_id=fallback_root_id,
        rank=0,
        rule_id=root.rule_id if root else agent.unsearched_rule_id,
        evidence=root.evidence.value if root else agent.policy_evidence.value,
        scope=root.scope if root else (entry.hits[0].scope if entry.hits else Scope.USER),
        is_file=entry.is_file,
    )


def _default_root_id(agent: AgentDefinition) -> str:
    globals_ = [root for root in agent.roots if not root.is_project]
    if globals_:
        return max(globals_, key=lambda root: root.rank).id
    return agent.roots[0].id if agent.roots else f"{agent.id}_roots"


def _hit_identity_names(agent: AgentDefinition, entry: DiscoveredEntry, hit: RootHit) -> set[str]:
    """Every name this agent would use to look up a candidate reached through ``hit``."""
    alias = entrypoint_alias(hit.entrypoint_path, hit.is_file)
    parse = entry.parse
    if parse is None:
        return {alias}
    directory_name = alias
    frontmatter_name = parse.frontmatter_name
    if agent.identity_source == "frontmatter_name":
        if frontmatter_name:
            if agent.id == "gemini":
                return {gemini_skill_name(frontmatter_name)}
            return {frontmatter_name}
        return {directory_name}
    if agent.identity_source == "directory_name":
        return {directory_name}
    return {directory_name, frontmatter_name or directory_name}


def lookup_name_for_entry(
    entry: DiscoveredEntry, agent: AgentDefinition, hit: RootHit | None = None
) -> str:
    """Determine the lookup name for a discovered entry under an agent's policy.

    Reuses hit-specific alias and agent policy:
    - When no parse exists, returns alias.
    - For 'frontmatter_name', chooses frontmatter name with alias fallback.
    - For 'directory_name' or 'either'/'hybrid', chooses alias.
    The returned name always belongs to the agent's identity names.
    """
    if hit is not None:
        alias = entrypoint_alias(hit.entrypoint_path, hit.is_file)
    else:
        hits = _searched_hits(agent, entry)
        if hits:
            best_hit = max(hits, key=lambda h: (h.rank, h.specificity))
            alias = entrypoint_alias(best_hit.entrypoint_path, best_hit.is_file)
        else:
            alias = entrypoint_alias(entry.entrypoint_path, entry.is_file)

    parse = entry.parse
    if parse is None:
        return alias

    directory_name = alias

    if agent.identity_source == "frontmatter_name" and parse.frontmatter_name:
        chosen = (
            gemini_skill_name(parse.frontmatter_name)
            if agent.id == "gemini"
            else parse.frontmatter_name
        )
        return chosen
    return directory_name


def lookup_names_for_entry(entry: DiscoveredEntry, agent: AgentDefinition) -> tuple[str, ...]:
    """Every lookup name this agent can use for ``entry``, in discovery order.

    A copy reached through several roots can have several aliases for one agent
    (for example ``~/.claude/skills/working-alias`` and a symlink named
    ``primary`` in ``~/.agents/skills``). Resolution is per name, and those names
    can have different states, so callers that report a copy's state need all of
    them -- not only the highest-ranked representative alias.
    """
    names: list[str] = []
    for hit in _searched_hits(agent, entry):
        for name in sorted(_hit_identity_names(agent, entry, hit)):
            if name not in names:
                names.append(name)
    return tuple(names)


def disabled_overrides_from_bytes(agent: AgentDefinition, data: bytes | None) -> frozenset[str]:
    """Decode disabled skill overrides from raw configuration file bytes.

    Returns an empty frozenset for missing (None), unreadable/undecodable input,
    invalid JSON, a non-object top level, or a non-object overrides member. Only an
    override value that is False or 'off' disables a skill name."""
    if not agent.disabled_settings or not agent.disabled_key or data is None:
        return frozenset()
    try:
        text = data.decode("utf-8")
        parsed = json.loads(text)
    except ValueError:
        return frozenset()
    if not isinstance(parsed, dict):
        return frozenset()
    override = parsed.get(agent.disabled_key)
    if not isinstance(override, dict):
        return frozenset()
    return frozenset(
        str(name) for name, enabled in override.items() if enabled is False or enabled == "off"
    )


def _load_disabled_overrides(agent: AgentDefinition, home: Path) -> set[str]:
    if not agent.disabled_settings:
        return set()
    try:
        data: bytes | None = (home / agent.disabled_settings).read_bytes()
    except OSError:
        data = None
    return set(disabled_overrides_from_bytes(agent, data))


def _candidates_for(
    agent: AgentDefinition,
    index: DiscoveryIndex | FrozenDiscoveryIndex,
    name: str,
    *,
    controls: ResolvedAgentControls,
    explicit_overrides: frozenset[str] | None = None,
    candidate_lookup: CandidateLookup | None = None,
) -> list[Candidate]:
    """Build one candidate per entrypoint this agent reaches for name.

    Uses the ordered candidate lookup when supplied (or derived from a frozen
    index); a mutable DiscoveryIndex is never cached, so direct calls stay fresh.
    """
    fallback_root_id = _default_root_id(agent)
    candidates: list[Candidate] = []
    lookup = candidate_lookup
    if lookup is None:
        if isinstance(index, FrozenDiscoveryIndex):
            lookup = index.candidate_lookup
        else:
            lookup = build_candidate_lookup(index.entries)
    for slot in lookup.slots_for(name):
        if isinstance(slot, SearchedCandidateSlot):
            if slot.agent_id != agent.id:
                continue
            hit_names = slot.identity_names(agent.identity_source)
            if name not in hit_names:
                continue
            hit = slot.hit
            ctrls = resolve_candidate_controls(
                agent,
                slot.entry,
                hit,
                hit_names,
                controls=controls,
                captured_disabled_overrides=explicit_overrides,
            )
            candidates.append(
                Candidate(
                    entry=slot.entry,
                    hit=hit,
                    searched=True,
                    overridden=ctrls.is_disabled,
                )
            )
            continue
        if agent.id in slot.hit_agent_ids:
            continue
        if not slot.matches(agent.identity_source, name, agent.id):
            continue
        supported_identities = slot.supported_identities(agent.identity_source, agent.id)
        rep_hit = _representative_hit(agent, slot.entry, fallback_root_id)
        ctrls = resolve_candidate_controls(
            agent,
            slot.entry,
            rep_hit,
            supported_identities,
            controls=controls,
            captured_disabled_overrides=explicit_overrides,
        )
        candidates.append(
            Candidate(
                entry=slot.entry,
                hit=rep_hit,
                searched=False,
                overridden=ctrls.is_disabled,
            )
        )
    return candidates


# --- Headline derivation ---------------------------------------------------


def _assign_states(
    agent: AgentDefinition, candidates: list[Candidate]
) -> tuple[list[tuple[Candidate, HeadlineState]], Candidate | None]:
    """Assign each candidate a state and return them alongside the unique causal winner."""
    searched = [c for c in candidates if c.searched]
    if not searched:
        return [(c, HeadlineState.UNSEARCHED) for c in candidates], None

    valid = [c for c in searched if _is_valid_for_agent(agent, c.entry, c.hit)]
    if not valid:
        return [
            (c, HeadlineState.INVALID if c.searched else HeadlineState.UNSEARCHED)
            for c in candidates
        ], None

    enabled = [c for c in valid if not c.overridden]
    if not enabled:
        return [(c, _fallback_state(agent, c, HeadlineState.DISABLED)) for c in candidates], None

    roles, winner = _active_roles(candidates, agent)
    return [
        (c, roles.get(index, _fallback_state(agent, c, HeadlineState.ACTIVE)))
        for index, c in enumerate(candidates)
    ], winner


# --- Per-candidate state assignment ----------------------------------------


def _active_roles(
    candidates: list[Candidate], agent: AgentDefinition
) -> tuple[dict[int, HeadlineState], Candidate | None]:
    """Map each candidate's position to its collision state and return the causal winner."""
    searched_valid = [
        c
        for c in candidates
        if c.searched and _is_valid_for_agent(agent, c.entry, c.hit) and not c.overridden
    ]
    if not searched_valid:
        return {}, None
    top_rank = max(c.rank for c in searched_valid)
    winners = [c for c in searched_valid if c.rank == top_rank]
    if len(winners) > 1 and agent.id == "opencode":
        top_specificity = max(c.hit.specificity for c in winners)
        winners = [c for c in winners if c.hit.specificity == top_specificity]
    ambiguous = len(winners) > 1
    winner = winners[0] if len(winners) == 1 else None
    multi = len(searched_valid) > 1
    top_ids = {id(candidate) for candidate in winners} if ambiguous else set()
    roles: dict[int, HeadlineState] = {}
    for index, candidate in enumerate(candidates):
        if ambiguous:
            if agent.coexist_policy == "namespace":
                # Only the equally ranked contenders tie for the bare name.
                # Lower eligible variants keep their namespaced coexistence,
                # while invalid, disabled and unsearched copies stay excluded.
                if id(candidate) in top_ids:
                    roles[index] = HeadlineState.AMBIGUOUS
                else:
                    roles[index] = _fallback_state(agent, candidate, HeadlineState.COEXISTS)
            else:
                roles[index] = _fallback_state(agent, candidate, HeadlineState.AMBIGUOUS)
            continue
        roles[index] = _role_for_active(agent, candidate, winner, multi)
    causal_winner = (
        winner
        if (winner is not None and agent.coexist_policy not in _COEXISTING_POLICIES)
        else None
    )
    return roles, causal_winner


def _role_for_active(
    agent: AgentDefinition,
    candidate: Candidate,
    winner: Candidate | None,
    multi: bool,
) -> HeadlineState:
    if not candidate.searched:
        return HeadlineState.UNSEARCHED
    if not _is_valid_for_agent(agent, candidate.entry, candidate.hit):
        return HeadlineState.INVALID
    if candidate.overridden:
        return HeadlineState.DISABLED
    if candidate == winner:
        if (
            candidate.hit.nested
            and multi
            and agent.id != "opencode"
            and agent.coexist_policy != "namespace"
        ):
            return HeadlineState.COEXISTS
        return HeadlineState.ACTIVE
    if candidate.hit.nested:
        if agent.id == "opencode":
            return HeadlineState.SHADOWED
        return HeadlineState.COEXISTS
    if agent.coexist_policy in _COEXISTING_POLICIES:
        return HeadlineState.COEXISTS
    return HeadlineState.SHADOWED


def _headline_from_states(states: list[HeadlineState]) -> HeadlineState:
    """Collapse per-candidate states into the single headline state."""
    if not states:
        return HeadlineState.UNSEARCHED
    if HeadlineState.AMBIGUOUS in states:
        return HeadlineState.AMBIGUOUS
    if HeadlineState.COEXISTS in states:
        return HeadlineState.COEXISTS
    if HeadlineState.ACTIVE in states:
        return HeadlineState.ACTIVE
    if HeadlineState.DISABLED in states:
        return HeadlineState.DISABLED
    if HeadlineState.INVALID in states:
        return HeadlineState.INVALID
    return HeadlineState.UNSEARCHED


def _fallback_state(
    agent: AgentDefinition, candidate: Candidate, headline: HeadlineState
) -> HeadlineState:
    """Assign a candidate's state for a non-ACTIVE headline."""
    if not candidate.searched:
        return HeadlineState.UNSEARCHED
    if headline is HeadlineState.UNSEARCHED:
        return HeadlineState.UNSEARCHED
    if headline is HeadlineState.INVALID:
        return HeadlineState.INVALID
    if headline is HeadlineState.AMBIGUOUS:
        if candidate.overridden:
            return HeadlineState.DISABLED
        if not _is_valid_for_agent(agent, candidate.entry, candidate.hit):
            return HeadlineState.INVALID
        return HeadlineState.AMBIGUOUS
    if headline is HeadlineState.DISABLED:
        return HeadlineState.DISABLED if candidate.overridden else HeadlineState.UNSEARCHED
    if not _is_valid_for_agent(agent, candidate.entry, candidate.hit):
        return HeadlineState.INVALID
    if candidate.overridden:
        return HeadlineState.DISABLED
    return headline


# --- Building the output ---------------------------------------------------


def _installation(candidate: Candidate) -> SkillInstallation:
    entry = candidate.entry
    parse = entry.parse
    alias = entrypoint_alias(candidate.entrypoint_path, candidate.hit.is_file or entry.is_file)
    return SkillInstallation(
        name=alias,
        entrypoint_path=candidate.entrypoint_path,
        canonical_path=entry.canonical_path or candidate.entrypoint_path,
        scope=candidate.hit.scope,
        parse_status=parse.status if parse else ParseStatus.UNREADABLE,
        content_hash=entry.content_hash,
        description=parse.description if parse else None,
        frontmatter_name=parse.frontmatter_name if parse else None,
        is_symlink=entry.is_symlink,
        agent_entrypoints=entry.entrypoint_paths or (candidate.entrypoint_path,),
        variant_label=entry.variant_label,
    )


def _winner_label(agent: AgentDefinition, winner: Candidate) -> str:
    """A short, human label for the root that won.

    The Windows admin root is named from the winning entrypoint itself, never by
    expanding ``%ProgramData%`` again: that nonrecursive root is exactly the
    entrypoint's parent, so a changed or missing variable after discovery cannot
    move the label. POSIX root text is returned from the registry unchanged.
    """
    root = agent.root_by_id(winner.hit.root_id)
    if root is None:
        return f"the {winner.hit.root_id} root"
    if root.is_absolute:
        if root.path.startswith(PROGRAM_DATA_PREFIX):
            return f"the absolute root {ntpath.dirname(winner.entrypoint_path)}"
        return f"the absolute root {root.path}"
    if root.is_project:
        return f"the project root {root.path}"
    if root.base == RootBase.XDG_CONFIG_HOME:
        return f"the global root ~/.config/{root.path}"
    return f"the global root ~/{root.path}"


def _reason(
    agent: AgentDefinition,
    candidate: Candidate,
    state: HeadlineState,
    winner: Candidate | None = None,
    qualification: str | None = None,
) -> str:
    entry = candidate.entry
    if entry.error_code == _CYCLE:
        return "Symlink cycle detected; traversal stopped safely."
    if entry.error_code == _DANGLING:
        return "Dangling symlink; no real target to resolve."
    if entry.error_code == _DENIED or candidate.canonical_key == _UNREADABLE_CANONICAL:
        return "Directory unreadable (permission denied)."
    if state is HeadlineState.DISABLED:
        if qualification and "Denied" in qualification:
            return qualification
        return "Disabled by agent configuration override."
    if state is HeadlineState.INVALID:
        if agent.id == "kiro" and entry.parse is not None:
            kiro_reason = kiro_name_invalid_reason(entry.parse)
            if kiro_reason is not None:
                return f"{kiro_reason}."
        if agent.id == "gemini" and entry.parse is not None and not entry.parse.frontmatter_name:
            return "Gemini CLI requires a frontmatter name."
    if state is HeadlineState.UNSEARCHED:
        return f"Not searched by {agent.name} (found via another agent's root)."
    if state is HeadlineState.AMBIGUOUS:
        if agent.coexist_policy == "namespace":
            return (
                f"Ties at equal priority with another copy; {agent.name}'s admission order "
                "cannot be inferred, so no bare-name winner is chosen."
            )
        return f"Ties with another copy; {agent.name}'s collision policy is undocumented."
    if state is HeadlineState.ACTIVE:
        if agent.coexist_policy == "namespace":
            if candidate.hit.nested:
                return (
                    f"Qualified nested copy ({candidate.reason_fragment}) wins for this "
                    "directory and keeps the bare name."
                )
            if entry.is_symlink:
                return "Canonical symlink entrypoint keeps the bare name."
            return f"Highest-priority copy ({candidate.reason_fragment}); keeps the bare name."
        if candidate.hit.nested:
            return f"Qualified nested copy ({candidate.reason_fragment}) wins for this directory."
        if entry.is_symlink:
            return "Canonical symlink entrypoint is the winning copy."
        return f"Highest-priority copy ({candidate.reason_fragment})."
    if state is HeadlineState.COEXISTS:
        if agent.coexist_policy == "namespace":
            return (
                "Listed alongside the higher-priority copy that keeps the bare name; a differing "
                "lower variant stays reachable under a namespaced name, while identical documents "
                "and repeated paths are deduplicated upstream."
            )
        if candidate.hit.nested:
            return "Qualified namespaced copy, accessible alongside the winning copy."
        if agent.coexist_policy == "merge":
            return (
                f"Listed alongside a higher-priority copy; {agent.name} merges all roots "
                "with no documented winner."
            )
        if agent.coexist_policy == "ambiguous":
            return "Listed alongside another copy; collision policy is undocumented."
        return "Coexists with another copy; both remain available."
    if state is HeadlineState.SHADOWED:
        if winner is not None:
            return f"Suppressed by the higher-priority copy in {_winner_label(agent, winner)}."
        return _FALLBACK_REASON[state]
    return _FALLBACK_REASON[state]


_COLLISION_FOR_STATE = {
    HeadlineState.ACTIVE: Collision.WINNING_ENTRY,
    HeadlineState.SHADOWED: Collision.SUPPRESSED_SHADOW,
    HeadlineState.COEXISTS: Collision.COEXISTING_MERGED,
    HeadlineState.DISABLED: Collision.UNVERIFIED_POLICY,
    HeadlineState.UNSEARCHED: Collision.UNVERIFIED_POLICY,
    HeadlineState.INVALID: Collision.UNVERIFIED_POLICY,
    HeadlineState.AMBIGUOUS: Collision.AMBIGUOUS_TIE,
}

_VISIBILITY_FOR_STATE = {
    HeadlineState.ACTIVE: Visibility.ACTIVE_ROOT,
    HeadlineState.SHADOWED: Visibility.ACTIVE_ROOT,
    HeadlineState.COEXISTS: Visibility.ACTIVE_ROOT,
    HeadlineState.DISABLED: Visibility.DISABLED,
    HeadlineState.UNSEARCHED: Visibility.UNSEARCHED_ROOT,
    HeadlineState.INVALID: Visibility.ACTIVE_ROOT,
    HeadlineState.AMBIGUOUS: Visibility.ACTIVE_ROOT,
}


def _rule_and_evidence(
    agent: AgentDefinition,
    candidate: Candidate,
    state: HeadlineState,
    winner: Candidate | None = None,
) -> tuple[str, Evidence]:
    entry = candidate.entry
    if entry.error_code == _CYCLE:
        return "symlink_cycle_guard", Evidence.EMPIRICAL
    if not _is_valid_for_agent(agent, entry, candidate.hit):
        if candidate.hit.nested and candidate.hit.nested_rule_id:
            return candidate.hit.nested_rule_id, Evidence(candidate.hit.evidence)
        if agent.id == "kiro" and entry.parse is not None:
            kiro_reason = kiro_name_invalid_reason(entry.parse)
            if kiro_reason is not None:
                rule_id = (
                    "kiro_name_directory_mismatch"
                    if "match the folder name" in kiro_reason
                    else "kiro_name_format_invalid"
                )
                return rule_id, Evidence.DOCUMENTED
        return "parser_requires_valid_frontmatter", Evidence.DOCUMENTED
    if state is HeadlineState.AMBIGUOUS and agent.ambiguous_rule_id:
        return agent.ambiguous_rule_id, Evidence(agent.policy_evidence)
    if state is HeadlineState.DISABLED:
        if agent.disabled_rule_id:
            return agent.disabled_rule_id, Evidence.DOCUMENTED
        if agent.id == "codex":
            return "codex_skills_config_disabled", Evidence.DOCUMENTED
        if agent.id == "opencode":
            return "opencode_permission_denied", Evidence.DOCUMENTED
        if agent.id == "omp":
            return "omp_frontmatter_disabled", Evidence.DOCUMENTED
        return f"{agent.id}_disabled", Evidence.DOCUMENTED
    if state is HeadlineState.UNSEARCHED:
        return agent.unsearched_rule_id, Evidence(agent.policy_evidence)
    if state is HeadlineState.SHADOWED and winner is not None:
        return winner.hit.rule_for(winner.hit.is_file), Evidence(winner.hit.evidence)
    return candidate.hit.rule_for(candidate.hit.is_file), Evidence(candidate.hit.evidence)


def _resolution(
    agent: AgentDefinition,
    candidate: Candidate,
    state: HeadlineState,
    winner: Candidate | None = None,
    *,
    controls: ResolvedAgentControls,
    explicit_overrides: frozenset[str] | None = None,
) -> CandidateResolution:
    rule_id, evidence = _rule_and_evidence(agent, candidate, state, winner)
    collision = _COLLISION_FOR_STATE[state]
    if state is HeadlineState.COEXISTS:
        if agent.coexist_policy == "namespace":
            collision = Collision.QUALIFIED_NAMESPACE
        elif candidate.hit.nested:
            if agent.id in ("claude", "omp"):
                collision = Collision.QUALIFIED_NAMESPACE
            else:
                collision = Collision.COEXISTING_MERGED
    loadability, _ = is_loadable_for_agent(agent, candidate.entry, candidate.hit)
    hit_names = _hit_identity_names(agent, candidate.entry, candidate.hit)
    ctrls = resolve_candidate_controls(
        agent,
        candidate.entry,
        candidate.hit,
        hit_names,
        controls=controls,
        captured_disabled_overrides=explicit_overrides,
    )
    invocation = ctrls.invocation
    permission = ctrls.permission
    if candidate.overridden or state is HeadlineState.DISABLED:
        invocation = InvocationPolicy.NONE
        permission = PermissionEffect.DENY
    elif state is HeadlineState.INVALID:
        invocation = InvocationPolicy.NONE
        loadability = LoadabilityStatus.INVALID

    return CandidateResolution(
        state=state,
        visibility=_VISIBILITY_FOR_STATE[state],
        collision=collision,
        rule_id=rule_id,
        evidence=evidence,
        reason=_reason(agent, candidate, state, winner, qualification=ctrls.qualification),
        rank=max(candidate.rank, 0),
        installation=_installation(candidate),
        loadability=loadability,
        invocation=invocation,
        permission=permission,
    )


_STATE_ORDER = {
    HeadlineState.ACTIVE: 0,
    HeadlineState.COEXISTS: 1,
    HeadlineState.DISABLED: 2,
    HeadlineState.SHADOWED: 3,
    HeadlineState.AMBIGUOUS: 4,
    HeadlineState.INVALID: 5,
    HeadlineState.UNSEARCHED: 6,
}

# Only an OMP mixed tie puts its tied top contenders before lower coexist copies.
_NAMESPACE_MIXED_TIE_STATE_ORDER = {
    HeadlineState.ACTIVE: 0,
    HeadlineState.AMBIGUOUS: 1,
    HeadlineState.COEXISTS: 2,
    HeadlineState.DISABLED: 3,
    HeadlineState.SHADOWED: 4,
    HeadlineState.INVALID: 5,
    HeadlineState.UNSEARCHED: 6,
}


def _assign_variant_labels(
    candidates: list[Candidate], group_name: str | None = None
) -> dict[int, str]:
    """Label differing copies of one name as Variant A / B / C.

    Delegates to the shared rule in
    :func:`skill_lens.core.discovery.labels_for_entries`. Copies in the same
    group are labelled consistently, but groups can differ: ``scan`` groups by
    stored inventory name, while ``why`` and ``diff`` group by the query name,
    and ``why`` may have a narrower candidate set because of agent policy.
    Ordering is by scope specificity (project before user), then discovery
    order -- *not* by this agent's rank, because scan has no agent to rank
    with. Which copy actually wins is reported by the candidate's state, not
    by its letter.
    """
    labels_by_key = labels_for_entries(
        (candidate.entry for candidate in candidates), group_name=group_name
    )
    position_by_key: dict[str, int] = {}
    for position, candidate in enumerate(candidates):
        position_by_key.setdefault(canonical_key(candidate.entry), position)
    return {
        position_by_key[key]: label
        for key, label in labels_by_key.items()
        if key in position_by_key
    }


def _sort_resolutions(
    resolutions: list[CandidateResolution],
    state_order: Mapping[HeadlineState, int] = _STATE_ORDER,
) -> list[CandidateResolution]:
    deduped: list[CandidateResolution] = []
    seen: set[tuple[str, str]] = set()
    for resolution in resolutions:
        key = (resolution.installation.entrypoint_path, resolution.state.value)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(resolution)
    deduped.sort(
        key=lambda r: (state_order.get(r.state, 99), -r.rank, r.installation.entrypoint_path)
    )
    return deduped


def _label_resolution(
    resolution: CandidateResolution, labels: dict[str, str]
) -> CandidateResolution:
    label = labels.get(resolution.installation.entrypoint_path)
    if label == resolution.installation.variant_label:
        return resolution
    return replace(
        resolution,
        installation=replace(resolution.installation, variant_label=label),
    )


def _lexical_display_windows(path: str, home_path: str) -> str:
    """Windows form of :func:`_lexical_display` (pure, no filesystem access).

    The home prefix is matched ignoring letter case and ``\\`` versus ``/``;
    the part under home is shown with ``/`` like on every platform (D2).
    """
    home_str = home_path.rstrip("\\/")
    if ntpath.normcase(path).rstrip("\\") == ntpath.normcase(home_str):
        return "~"
    head = path[: len(home_str) + 1]
    if len(path) > len(home_str) + 1 and ntpath.normcase(head) == ntpath.normcase(home_str + "\\"):
        return "~/" + PureWindowsPath(path[len(home_str) + 1 :]).as_posix()
    return path


def _lexical_display(path: str, home_path: str | Path, platform: str = sys.platform) -> str:
    """Format path collapsing home prefix purely in-memory without filesystem access."""
    if platform == "win32":
        return _lexical_display_windows(str(path), str(home_path))
    home_str = str(home_path).rstrip("/")
    p_str = str(path)
    if p_str == home_str:
        return "~"
    prefix = home_str + "/"
    if p_str.startswith(prefix):
        return "~/" + p_str[len(prefix) :]
    if home_str.startswith("/private/"):
        alt_home = home_str[len("/private") :]
        if p_str == alt_home:
            return "~"
        if p_str.startswith(alt_home + "/"):
            return "~/" + p_str[len(alt_home) + 1 :]
    elif not home_str.startswith("/private/") and p_str.startswith("/private/"):
        alt_path = p_str[len("/private") :]
        if alt_path == home_str:
            return "~"
        if alt_path.startswith(prefix):
            return "~/" + alt_path[len(prefix) :]
    return p_str


# --- Public entry point ----------------------------------------------------


def resolve_skill(
    name: str,
    agent_id: str,
    cwd: Path,
    home: Path,
    index: DiscoveryIndex | FrozenDiscoveryIndex | None = None,
    registry: Mapping[str, AgentDefinition] | None = None,
    *,
    disabled_overrides: frozenset[str] | None = None,
    controls: ResolvedAgentControls | None = None,
    display_paths: Mapping[str, str] | None = None,
    candidate_lookup: CandidateLookup | None = None,
) -> ResolutionReport:
    """Resolve ``name`` for ``agent_id`` from ``cwd`` and explain the result."""
    if disabled_overrides is not None:
        if index is None:
            raise ValueError("index must be supplied when disabled_overrides is provided")
        if registry is None:
            raise ValueError("registry must be supplied when disabled_overrides is provided")
    if isinstance(index, FrozenDiscoveryIndex):
        if registry is None:
            raise ValueError("registry must be supplied when index is a FrozenDiscoveryIndex")
        if disabled_overrides is None and controls is None:
            raise ValueError(
                "disabled_overrides must be supplied when index is a FrozenDiscoveryIndex"
            )

    agents: Mapping[str, AgentDefinition] = registry if registry is not None else load_registry()
    if agent_id not in agents:
        known = ", ".join(sorted(agents))
        raise KeyError(f"unknown agent '{agent_id}'. Known agents: {known}")
    agent = agents[agent_id]
    if index is None:
        registry_arg = agents if isinstance(agents, dict) else dict(agents)
        discovery: DiscoveryIndex | FrozenDiscoveryIndex = discover(home, cwd, registry_arg)
    else:
        discovery = index

    # Determine unified effective controls
    if controls is not None:
        effective_controls = controls
    elif disabled_overrides is not None:
        effective_controls = ResolvedAgentControls(
            agent_id=agent_id,
            disabled_names=disabled_overrides,
        )
    else:
        effective_controls = resolve_agent_controls(agent, home, cwd)

    candidates = _candidates_for(
        agent,
        discovery,
        name,
        controls=effective_controls,
        explicit_overrides=disabled_overrides,
        candidate_lookup=candidate_lookup,
    )
    outcomes, winner = _assign_states(agent, candidates)
    outcome_states = [state for _candidate, state in outcomes]
    headline = _headline_from_states(outcome_states)
    state_order = _STATE_ORDER
    if (
        agent.coexist_policy == "namespace"
        and headline is HeadlineState.AMBIGUOUS
        and HeadlineState.COEXISTS in outcome_states
    ):
        state_order = _NAMESPACE_MIXED_TIE_STATE_ORDER

    # The winning copy explains every shadow, so it is resolved first and passed
    # to the rest: their reason and rule then name the real cause.

    ordered = _sort_resolutions(
        [
            _resolution(
                agent,
                candidate,
                state,
                winner,
                controls=effective_controls,
                explicit_overrides=disabled_overrides,
            )
            for candidate, state in outcomes
        ],
        state_order=state_order,
    )

    labels = {
        candidates[index].entrypoint_path: label
        for index, label in _assign_variant_labels(candidates, group_name=name).items()
    }
    ordered = [_label_resolution(resolution, labels) for resolution in ordered]

    report_notes: list[str] = []
    if not candidates:
        report_notes.append(_NOT_FOUND_NOTE)
    elif headline is HeadlineState.AMBIGUOUS:
        if agent.coexist_policy == "namespace":
            report_notes.append(
                f"{agent.name}'s admission order for equally ranked copies cannot be inferred, "
                "so no bare-name winner is chosen for duplicate names."
            )
        else:
            report_notes.append(f"{agent.name} has no documented winner for duplicate names.")
    if agent.coexist_policy == "namespace" and headline in (
        HeadlineState.COEXISTS,
        HeadlineState.AMBIGUOUS,
    ):
        report_notes.append(
            f"{agent.name} keeps the higher-precedence differing variant under the bare name and "
            "exposes lower differing variants under names of the form `<namespace>/<name>`. "
            "Upstream deduplicates identical skill documents and repeated paths, so Skill Lens "
            "preserves its inventory rows without promising those copies separate namespaced "
            "aliases."
        )

    seen_notes = set(report_notes)
    for n in effective_controls.notes:
        if n not in seen_notes:
            report_notes.append(n)
            seen_notes.add(n)

    if hasattr(discovery, "unreadable_roots"):
        for ur in discovery.unreadable_roots:
            if ur.agent_id == agent.id and ur.detail == "depth_limit_truncated":
                disp = ""
                if getattr(ur, "display_path", ""):
                    disp = ur.display_path
                elif display_paths and ur.path in display_paths:
                    disp = display_paths[ur.path]
                elif isinstance(discovery, FrozenDiscoveryIndex):
                    disp = _lexical_display(ur.path, discovery.home)
                else:
                    disp = paths.display(Path(ur.path))
                note = (
                    f"Discovery traversal in '{disp}' "
                    "was truncated by depth limit; inventory may be incomplete."
                )
                if note not in seen_notes:
                    report_notes.append(note)
                    seen_notes.add(note)

    for c in candidates:
        if not c.entry.traversal_complete:
            reason = c.entry.traversal_error or "denied"
            note = f"Skill content at '{c.entrypoint_path}' is incomplete ({reason})."
            if note not in seen_notes:
                report_notes.append(note)
                seen_notes.add(note)
        cand_load, _ = is_loadable_for_agent(agent, c.entry, c.hit)
        if cand_load is LoadabilityStatus.UNKNOWN:
            note = f"Search root '{c.hit.entrypoint_path}' vendor loadability is unverified."
            if note not in seen_notes:
                report_notes.append(note)
                seen_notes.add(note)

    if winner is not None:
        winner_root = agent.root_by_id(winner.hit.root_id)
        if (
            (winner_root and winner_root.evidence == Evidence.INFERRED)
            or winner.hit.loadability == "unknown"
            or winner.hit.root_id == "omp_agent"
        ):
            note = (
                f"Winning copy at '{winner.entrypoint_path}' is from an "
                "unverified compatibility root; vendor loadability is unverified."
            )
            if note not in seen_notes:
                report_notes.append(note)
                seen_notes.add(note)

    return ResolutionReport(
        skill_name=name,
        agent=agent.id,
        agent_name=agent.name,
        cwd=str(cwd),
        collision_policy=agent.collision_policy,
        policy_evidence=agent.policy_evidence,
        headline=headline,
        candidates=tuple(ordered),
        notes=tuple(report_notes),
        found=bool(candidates),
    )


def resolve_skill_for_agents(
    name: str,
    cwd: Path,
    home: Path,
    *,
    index: DiscoveryIndex | None = None,
    registry: Mapping[str, AgentDefinition] | None = None,
) -> WhyEnvelope:
    """Resolve ``name`` for every agent that genuinely reaches it, in agent ID order.

    One discovery walk, candidate lookup and registry are shared across all
    agents; each report is identical to calling :func:`resolve_skill`
    explicitly for that agent. Only agents with a searched candidate matching
    ``name`` have their configuration controls read. Agents whose only
    candidates sit in unsearched roots are omitted, so an unrelated unsearched
    row never appears. A missing skill returns an envelope with an empty
    ``reports`` tuple.
    """
    agents: dict[str, AgentDefinition] = dict(registry if registry is not None else load_registry())
    discovery = index if index is not None else discover(home, cwd, agents)
    candidate_lookup = build_candidate_lookup(discovery.entries)
    eligible_agents: set[str] = set()
    for slot in candidate_lookup.slots_for(name):
        if not isinstance(slot, SearchedCandidateSlot):
            continue
        agent = agents.get(slot.agent_id)
        if agent is None:
            continue
        if name not in slot.identity_names(agent.identity_source):
            continue
        eligible_agents.add(slot.agent_id)
    reports: list[ResolutionReport] = []
    for agent_id in sorted(eligible_agents):
        agent = agents[agent_id]
        report = resolve_skill(
            name,
            agent_id,
            cwd,
            home,
            index=discovery,
            registry=agents,
            controls=resolve_agent_controls(agent, home, cwd),
            candidate_lookup=candidate_lookup,
        )
        if any(
            candidate.visibility is not Visibility.UNSEARCHED_ROOT
            for candidate in report.candidates
        ):
            reports.append(report)
    return WhyEnvelope(skill_name=name, cwd=str(cwd), reports=tuple(reports))


__all__ = [
    "Candidate",
    "entrypoint_alias",
    "lookup_name_for_entry",
    "lookup_names_for_entry",
    "resolve_skill",
    "resolve_skill_for_agents",
]
