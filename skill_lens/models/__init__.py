"""Frozen, machine-readable data contracts for Skill Lens.

Presentation (Rich) is always a layer on top of these models -- never the
other way around.
"""

from __future__ import annotations

import json
from typing import Any

from skill_lens.models.agents import AgentSummary, agents_payload
from skill_lens.models.changes import (
    AgentCoverageChange,
    ChangesReport,
    ChangesSnapshot,
    ContentChange,
    CopyPresence,
    FindingChange,
    UnverifiedChange,
)
from skill_lens.models.compare import CompareEntry, CompareReport
from skill_lens.models.diff import (
    DiffChange,
    DiffCopy,
    DiffFile,
    DiffHunk,
    DiffReport,
)
from skill_lens.models.doctor import DoctorFinding, DoctorReport
from skill_lens.models.enums import (
    Collision,
    CompareRelation,
    Evidence,
    HeadlineState,
    InvocationPolicy,
    LoadabilityStatus,
    ParseStatus,
    PermissionEffect,
    Scope,
    Severity,
    Visibility,
)
from skill_lens.models.installation import SkillInstallation
from skill_lens.models.matrix import MatrixCell, MatrixReport, MatrixRow, MatrixState
from skill_lens.models.parsing import (
    CanonicalResult,
    CanonicalStatus,
    ParseResult,
)
from skill_lens.models.report import ReportMeta, ReportModel
from skill_lens.models.resolution import CandidateResolution, ResolutionReport, WhyEnvelope
from skill_lens.models.search import LookupState, MatchField, SearchHit, SearchReport

__all__ = [
    "AgentCoverageChange",
    "AgentSummary",
    "CandidateResolution",
    "ChangesReport",
    "ChangesSnapshot",
    "CanonicalResult",
    "CanonicalStatus",
    "Collision",
    "CompareEntry",
    "CompareRelation",
    "CompareReport",
    "ContentChange",
    "CopyPresence",
    "DiffChange",
    "DiffCopy",
    "DiffFile",
    "DiffHunk",
    "DiffReport",
    "DoctorFinding",
    "DoctorReport",
    "Evidence",
    "FindingChange",
    "HeadlineState",
    "InvocationPolicy",
    "LoadabilityStatus",
    "LookupState",
    "MatchField",
    "MatrixCell",
    "MatrixReport",
    "MatrixRow",
    "MatrixState",
    "ParseResult",
    "ParseStatus",
    "PermissionEffect",
    "ReportMeta",
    "ReportModel",
    "ResolutionReport",
    "Scope",
    "SearchHit",
    "SearchReport",
    "Severity",
    "SkillInstallation",
    "UnverifiedChange",
    "Visibility",
    "WhyEnvelope",
    "agents_payload",
    "dumps",
]


def dumps(value: Any) -> str:
    """Serialize a model (or container of models) to canonical JSON.

    Uses ``sort_keys=True`` so output is byte-stable and directly comparable
    against golden ``expected.json`` fixtures.
    """
    return json.dumps(value, sort_keys=True, indent=2)
