"""Data contract for the combined ``skill-lens report`` document.

The report is composition, not a fourth engine: every nested payload is the
canonical output of the command that already produces it. ``scan`` is stored
verbatim as the ``ScanReport.to_dict()`` dict because ``ScanReport`` has no
``from_dict`` and its health condition is not fully serialized; rebuilding a
``ScanReport`` from the payload would fabricate unserialized fields.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, cast

from skill_lens.models.agents import AgentSummary
from skill_lens.models.compare import CompareReport
from skill_lens.models.doctor import DoctorReport
from skill_lens.models.enums import CompareRelation, Evidence, Scope, Severity


@dataclass(frozen=True, slots=True)
class ReportMeta:
    """Reproducible identity of one report run."""

    generated_at: str
    skill_lens_version: str
    platform: str

    def to_dict(self) -> dict[str, str]:
        return {
            "generated_at": self.generated_at,
            "skill_lens_version": self.skill_lens_version,
            "platform": self.platform,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ReportMeta:
        if not isinstance(data, dict):
            raise ValueError("meta must be an object")
        return cls(
            generated_at=_required_str(data, "generated_at", "meta"),
            skill_lens_version=_required_str(data, "skill_lens_version", "meta"),
            platform=_required_str(data, "platform", "meta"),
        )


def _required_str(data: dict[str, Any], key: str, label: str, *, nonempty: bool = False) -> str:
    value = data.get(key)
    if not isinstance(value, str):
        raise ValueError(f"{label}.{key} must be a string")
    if nonempty and not value:
        raise ValueError(f"{label}.{key} must not be empty")
    return value


def _optional_str(data: dict[str, Any], key: str, label: str) -> str | None:
    value = data.get(key)
    if value is not None and not isinstance(value, str):
        raise ValueError(f"{label}.{key} must be a string or null")
    return value


def _required_bool(data: dict[str, Any], key: str, label: str) -> bool:
    value = data.get(key)
    if not isinstance(value, bool):
        raise ValueError(f"{label}.{key} must be a boolean")
    return value


def _required_int(data: dict[str, Any], key: str, label: str, *, minimum: int = 0) -> int:
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{label}.{key} must be an integer")
    if value < minimum:
        raise ValueError(f"{label}.{key} must be at least {minimum}")
    return value


def _required_list(data: dict[str, Any], key: str, label: str) -> list[Any]:
    value = data.get(key)
    if not isinstance(value, list):
        raise ValueError(f"{label}.{key} must be an array")
    return value


def _required_object(data: dict[str, Any], key: str, label: str) -> dict[str, Any]:
    value = data.get(key)
    if not isinstance(value, dict):
        raise ValueError(f"{label}.{key} must be an object")
    return value


def _string_list(value: Any, label: str) -> None:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ValueError(f"{label} must be an array of strings")


def validate_report_payload(data: Any) -> None:
    """Validate a saved report document, including nested types and identities.

    Unknown extra fields are accepted so older and newer reports can be read.
    New scan fields added later are optional; every existing field used by
    ``changes`` is type checked. Nothing named inside the report is opened.
    """
    if not isinstance(data, dict):
        raise ValueError("report must be a JSON object")

    meta = _required_object(data, "meta", "report")
    ReportMeta.from_dict(meta)

    agents_raw = _required_list(data, "agents", "report")
    seen_agents: set[str] = set()
    for index, raw_agent in enumerate(agents_raw):
        label = f"agents[{index}]"
        if not isinstance(raw_agent, dict):
            raise ValueError(f"{label} must be an object")
        agent_id = _required_str(raw_agent, "id", label, nonempty=True)
        if agent_id in seen_agents:
            raise ValueError(f"duplicate agent identity '{agent_id}'")
        seen_agents.add(agent_id)
        _required_str(raw_agent, "name", label)
        _required_str(raw_agent, "collision_policy", label)
        _required_str(raw_agent, "policy_evidence", label)
        _required_int(raw_agent, "roots", label)

    scan = _required_object(data, "scan", "report")
    _required_str(scan, "home", "scan")
    _required_str(scan, "cwd", "scan")
    summary = _required_object(scan, "summary", "scan")
    _string_list(summary.get("detected_agents"), "scan.summary.detected_agents")
    for key in (
        "user_skills",
        "project_skills",
        "system_skills",
        "plugin_skills",
        "canonical_skill_count",
        "symlink_entrypoints",
        "total_skills",
    ):
        _required_int(summary, key, "scan.summary")

    skills_raw = _required_list(scan, "skills", "scan")
    seen_copies: set[str] = set()
    for index, raw_skill in enumerate(skills_raw):
        label = f"scan.skills[{index}]"
        if not isinstance(raw_skill, dict):
            raise ValueError(f"{label} must be an object")
        _required_str(raw_skill, "name", label)
        scope_value = _required_str(raw_skill, "scope", label)
        try:
            Scope(scope_value)
        except ValueError:
            raise ValueError(f"{label}.scope has an unknown scope '{scope_value}'") from None
        canonical = _required_str(raw_skill, "canonical_path", label, nonempty=True)
        if canonical in seen_copies:
            raise ValueError(f"duplicate copy identity '{canonical}'")
        seen_copies.add(canonical)
        _required_str(raw_skill, "parse_status", label)
        _string_list(raw_skill.get("agents"), f"{label}.agents")
        _required_int(raw_skill, "entrypoint_count", label)
        _required_bool(raw_skill, "is_symlink", label)
        _optional_str(raw_skill, "content_hash", label)
        _optional_str(raw_skill, "description", label)
        _optional_str(raw_skill, "variant_label", label)
        _required_bool(raw_skill, "traversal_complete", label)
        _optional_str(raw_skill, "error_reason", label)
        _required_str(raw_skill, "health_status", label)
        if "runnable_files" in raw_skill:
            _string_list(raw_skill["runnable_files"], f"{label}.runnable_files")
        if "declarations" in raw_skill:
            declarations = raw_skill["declarations"]
            if not isinstance(declarations, dict):
                raise ValueError(f"{label}.declarations must be an object")

    unreadable_raw = scan.get("unreadable", [])
    if not isinstance(unreadable_raw, list):
        raise ValueError("scan.unreadable must be an array")
    for index, raw_root in enumerate(unreadable_raw):
        label = f"scan.unreadable[{index}]"
        if not isinstance(raw_root, dict):
            raise ValueError(f"{label} must be an object")
        for key in ("agent", "root", "path", "detail"):
            _required_str(raw_root, key, label)

    doctor = _required_object(data, "doctor", "report")
    _required_str(doctor, "home", "doctor")
    _required_str(doctor, "cwd", "doctor")
    findings_raw = _required_list(doctor, "findings", "doctor")
    for index, raw_finding in enumerate(findings_raw):
        label = f"doctor.findings[{index}]"
        if not isinstance(raw_finding, dict):
            raise ValueError(f"{label} must be an object")
        _required_str(raw_finding, "code", label, nonempty=True)
        severity_value = _required_str(raw_finding, "severity", label)
        try:
            Severity(severity_value)
        except ValueError:
            raise ValueError(f"{label}.severity is invalid") from None
        _required_str(raw_finding, "message", label)
        _required_str(raw_finding, "rule_id", label, nonempty=True)
        evidence_value = _required_str(raw_finding, "evidence", label)
        try:
            Evidence(evidence_value)
        except ValueError:
            raise ValueError(f"{label}.evidence is invalid") from None
        _optional_str(raw_finding, "path", label)
        _optional_str(raw_finding, "detail", label)
        _optional_str(raw_finding, "suggestion", label)

    compare_raw = data.get("compare")
    if compare_raw is not None:
        if not isinstance(compare_raw, dict):
            raise ValueError("compare must be an object or null")
        label = "compare"
        for key in ("agent_a", "agent_b", "agent_a_name", "agent_b_name", "home", "cwd"):
            _required_str(compare_raw, key, label)
        entries_raw = compare_raw.get("entries", [])
        if not isinstance(entries_raw, list):
            raise ValueError("compare.entries must be an array")
        for index, raw_entry in enumerate(entries_raw):
            entry_label = f"compare.entries[{index}]"
            if not isinstance(raw_entry, dict):
                raise ValueError(f"{entry_label} must be an object")
            _required_str(raw_entry, "name", entry_label)
            relation_value = _required_str(raw_entry, "relation", entry_label)
            try:
                CompareRelation(relation_value)
            except ValueError:
                raise ValueError(f"{entry_label}.relation is invalid") from None
            for key in ("path_a", "path_b", "canonical_a", "canonical_b"):
                _optional_str(raw_entry, key, entry_label)
        notes_raw = compare_raw.get("notes", [])
        if not isinstance(notes_raw, list) or any(not isinstance(n, str) for n in notes_raw):
            raise ValueError("compare.notes must be an array of strings")


@dataclass(frozen=True, slots=True)
class ReportModel:
    """The complete exportable diagnostic document.

    ``compare`` is ``None`` when no pair was requested; ``to_dict`` always
    emits the key so a scripted consumer can distinguish "no pair" from a
    missing field. No report-level derived counts are serialized: a consumer
    recomputes ``counts_by_relation``/``counts_by_severity`` from the nested
    payloads exactly as the individual commands already require.
    """

    meta: ReportMeta
    agents: tuple[AgentSummary, ...]
    scan: dict[str, Any]
    doctor: DoctorReport
    compare: CompareReport | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "meta": self.meta.to_dict(),
            "agents": list(self.agents),
            "scan": self.scan,
            "doctor": self.doctor.to_dict(),
            "compare": self.compare.to_dict() if self.compare is not None else None,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ReportModel:
        validate_report_payload(data)
        compare = data.get("compare")
        return cls(
            meta=ReportMeta.from_dict(data["meta"]),
            agents=tuple(cast(AgentSummary, agent) for agent in data["agents"]),
            scan=data["scan"],
            doctor=DoctorReport.from_dict(data["doctor"]),
            compare=CompareReport.from_dict(compare) if compare is not None else None,
        )


__all__ = ["ReportMeta", "ReportModel"]
