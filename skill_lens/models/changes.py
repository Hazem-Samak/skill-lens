"""Frozen data contract for ``skill-lens changes --against`` (issue #13)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class ChangesSnapshot:
    """Identity of one side of the comparison."""

    generated_at: str
    skill_lens_version: str
    platform: str
    home: str

    def to_dict(self) -> dict[str, str]:
        return {
            "generated_at": self.generated_at,
            "skill_lens_version": self.skill_lens_version,
            "platform": self.platform,
            "home": self.home,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ChangesSnapshot:
        return cls(
            generated_at=str(data["generated_at"]),
            skill_lens_version=str(data["skill_lens_version"]),
            platform=str(data["platform"]),
            home=str(data["home"]),
        )


@dataclass(frozen=True, slots=True)
class CopyPresence:
    """One copy added or removed between the saved and current reports."""

    name: str
    scope: str
    canonical_path: str
    agents: tuple[str, ...]
    content_hash: str | None
    parse_status: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "scope": self.scope,
            "canonical_path": self.canonical_path,
            "agents": list(self.agents),
            "content_hash": self.content_hash,
            "parse_status": self.parse_status,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CopyPresence:
        return cls(
            name=str(data["name"]),
            scope=str(data["scope"]),
            canonical_path=str(data["canonical_path"]),
            agents=tuple(str(agent) for agent in data.get("agents", ())),
            content_hash=data.get("content_hash"),
            parse_status=str(data["parse_status"]),
        )


@dataclass(frozen=True, slots=True)
class ContentChange:
    """A common copy whose two available content hashes prove a change."""

    name: str
    scope: str
    canonical_path: str
    before_hash: str
    after_hash: str

    def to_dict(self) -> dict[str, str]:
        return {
            "name": self.name,
            "scope": self.scope,
            "canonical_path": self.canonical_path,
            "before_hash": self.before_hash,
            "after_hash": self.after_hash,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ContentChange:
        return cls(
            name=str(data["name"]),
            scope=str(data["scope"]),
            canonical_path=str(data["canonical_path"]),
            before_hash=str(data["before_hash"]),
            after_hash=str(data["after_hash"]),
        )


@dataclass(frozen=True, slots=True)
class AgentCoverageChange:
    """Reachability gained or lost for one common physical copy."""

    name: str
    canonical_path: str
    lost_agents: tuple[str, ...]
    gained_agents: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "canonical_path": self.canonical_path,
            "lost_agents": list(self.lost_agents),
            "gained_agents": list(self.gained_agents),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AgentCoverageChange:
        return cls(
            name=str(data["name"]),
            canonical_path=str(data["canonical_path"]),
            lost_agents=tuple(str(agent) for agent in data.get("lost_agents", ())),
            gained_agents=tuple(str(agent) for agent in data.get("gained_agents", ())),
        )


@dataclass(frozen=True, slots=True)
class FindingChange:
    """A Doctor finding added or fixed, matched by stable identity."""

    code: str
    severity: str
    rule_id: str
    evidence: str
    path: str | None
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "rule_id": self.rule_id,
            "evidence": self.evidence,
            "path": self.path,
            "message": self.message,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> FindingChange:
        return cls(
            code=str(data["code"]),
            severity=str(data["severity"]),
            rule_id=str(data["rule_id"]),
            evidence=str(data["evidence"]),
            path=data.get("path"),
            message=str(data["message"]),
        )


@dataclass(frozen=True, slots=True)
class UnverifiedChange:
    """A common copy that could not be compared confidently."""

    name: str
    canonical_path: str
    reason: str

    def to_dict(self) -> dict[str, str]:
        return {
            "name": self.name,
            "canonical_path": self.canonical_path,
            "reason": self.reason,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> UnverifiedChange:
        return cls(
            name=str(data["name"]),
            canonical_path=str(data["canonical_path"]),
            reason=str(data["reason"]),
        )


@dataclass(frozen=True, slots=True)
class ChangesReport:
    """The complete comparison between a saved report and the current machine."""

    baseline: ChangesSnapshot
    current: ChangesSnapshot
    warnings: tuple[str, ...] = ()
    added: tuple[CopyPresence, ...] = ()
    removed: tuple[CopyPresence, ...] = ()
    changed: tuple[ContentChange, ...] = ()
    newly_broken: tuple[FindingChange, ...] = ()
    fixed: tuple[FindingChange, ...] = ()
    agent_coverage: tuple[AgentCoverageChange, ...] = ()
    unverified: tuple[UnverifiedChange, ...] = ()

    @property
    def has_differences(self) -> bool:
        """True when any of the six answer groups has an entry."""
        return bool(
            self.added
            or self.removed
            or self.changed
            or self.newly_broken
            or self.fixed
            or self.agent_coverage
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "baseline": self.baseline.to_dict(),
            "current": self.current.to_dict(),
            "warnings": list(self.warnings),
            "added": [item.to_dict() for item in self.added],
            "removed": [item.to_dict() for item in self.removed],
            "changed": [item.to_dict() for item in self.changed],
            "newly_broken": [item.to_dict() for item in self.newly_broken],
            "fixed": [item.to_dict() for item in self.fixed],
            "agent_coverage": [item.to_dict() for item in self.agent_coverage],
            "unverified": [item.to_dict() for item in self.unverified],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ChangesReport:
        return cls(
            baseline=ChangesSnapshot.from_dict(data["baseline"]),
            current=ChangesSnapshot.from_dict(data["current"]),
            warnings=tuple(str(item) for item in data.get("warnings", ())),
            added=tuple(CopyPresence.from_dict(item) for item in data.get("added", ())),
            removed=tuple(CopyPresence.from_dict(item) for item in data.get("removed", ())),
            changed=tuple(ContentChange.from_dict(item) for item in data.get("changed", ())),
            newly_broken=tuple(
                FindingChange.from_dict(item) for item in data.get("newly_broken", ())
            ),
            fixed=tuple(FindingChange.from_dict(item) for item in data.get("fixed", ())),
            agent_coverage=tuple(
                AgentCoverageChange.from_dict(item) for item in data.get("agent_coverage", ())
            ),
            unverified=tuple(
                UnverifiedChange.from_dict(item) for item in data.get("unverified", ())
            ),
        )


__all__ = [
    "AgentCoverageChange",
    "ChangesReport",
    "ChangesSnapshot",
    "ContentChange",
    "CopyPresence",
    "FindingChange",
    "UnverifiedChange",
]
