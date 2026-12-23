"""The runtime side of the model: how a skill resolves for one agent + cwd."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from skill_lens.models.enums import (
    Collision,
    Evidence,
    HeadlineState,
    InvocationPolicy,
    LoadabilityStatus,
    PermissionEffect,
    Visibility,
)
from skill_lens.models.installation import SkillInstallation


@dataclass(frozen=True, slots=True)
class CandidateResolution:
    """One installation evaluated along the 3 axes for a specific agent.

    ``rule_id`` and ``evidence`` make every reason machine-checkable and
    provenance-tagged (no hallucinated precedence claims).
    """

    state: HeadlineState
    visibility: Visibility
    collision: Collision
    rule_id: str
    evidence: Evidence
    reason: str
    rank: int
    installation: SkillInstallation
    loadability: LoadabilityStatus = LoadabilityStatus.LOADABLE
    invocation: InvocationPolicy = InvocationPolicy.ALL
    permission: PermissionEffect = PermissionEffect.ALLOW

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state.value,
            "visibility": self.visibility.value,
            "collision": self.collision.value,
            "rule_id": self.rule_id,
            "evidence": self.evidence.value,
            "reason": self.reason,
            "rank": self.rank,
            "installation": self.installation.to_dict(),
            "loadability": self.loadability.value,
            "invocation": self.invocation.value,
            "permission": self.permission.value,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CandidateResolution:
        return cls(
            state=HeadlineState(data["state"]),
            visibility=Visibility(data["visibility"]),
            collision=Collision(data["collision"]),
            rule_id=data["rule_id"],
            evidence=Evidence(data["evidence"]),
            reason=data["reason"],
            rank=int(data["rank"]),
            installation=SkillInstallation.from_dict(data["installation"]),
            loadability=LoadabilityStatus(
                data.get("loadability", LoadabilityStatus.LOADABLE.value)
            ),
            invocation=InvocationPolicy(data.get("invocation", InvocationPolicy.ALL.value)),
            permission=PermissionEffect(data.get("permission", PermissionEffect.ALLOW.value)),
        )


@dataclass(frozen=True, slots=True)
class ResolutionReport:
    """Full resolution answer for one skill name, one agent, one working dir.

    ``found`` separates the two very different situations that both produce an
    ``UNSEARCHED`` headline: ``found=False`` means *no copy of this name exists
    anywhere on disk*, while ``found=True`` with ``UNSEARCHED`` means the copy
    exists but this agent's search rules never look there.
    """

    skill_name: str
    agent: str
    agent_name: str
    cwd: str
    collision_policy: str
    policy_evidence: Evidence
    headline: HeadlineState
    candidates: tuple[CandidateResolution, ...] = field(default_factory=tuple)
    notes: tuple[str, ...] = field(default_factory=tuple)
    found: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "skill_name": self.skill_name,
            "agent": self.agent,
            "agent_name": self.agent_name,
            "cwd": self.cwd,
            "collision_policy": self.collision_policy,
            "policy_evidence": self.policy_evidence.value,
            "headline": self.headline.value,
            "found": self.found,
            "candidates": [c.to_dict() for c in self.candidates],
            "notes": list(self.notes),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ResolutionReport:
        return cls(
            skill_name=data["skill_name"],
            agent=data["agent"],
            agent_name=data["agent_name"],
            cwd=data["cwd"],
            collision_policy=data["collision_policy"],
            policy_evidence=Evidence(data["policy_evidence"]),
            headline=HeadlineState(data["headline"]),
            candidates=tuple(CandidateResolution.from_dict(c) for c in data.get("candidates", ())),
            notes=tuple(data.get("notes", ())),
            found=bool(data.get("found", True)),
        )


@dataclass(frozen=True, slots=True)
class WhyEnvelope:
    """Cross-agent ``why`` answer: one report per genuinely reaching agent.

    Reports are ordered by agent ID and each one is identical to the explicit
    ``why <skill> --agent <id>`` report for that agent. A missing or wholly
    unsearched skill yields an empty reports tuple rather than unrelated rows.
    """

    skill_name: str
    cwd: str
    reports: tuple[ResolutionReport, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "skill_name": self.skill_name,
            "cwd": self.cwd,
            "reports": [report.to_dict() for report in self.reports],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> WhyEnvelope:
        return cls(
            skill_name=data["skill_name"],
            cwd=data["cwd"],
            reports=tuple(ResolutionReport.from_dict(item) for item in data.get("reports", ())),
        )
