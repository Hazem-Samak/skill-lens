"""Data contracts for parsing and symlink canonicalization (Phase 1)."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from skill_lens.models.enums import ParseStatus


class CanonicalStatus(StrEnum):
    """Outcome of resolving a possibly-symlinked entrypoint to a real path."""

    OK = "ok"
    BROKEN = "broken"
    CYCLE = "cycle"
    UNREADABLE = "unreadable"


# --- Error codes -----------------------------------------------------------
# Stable, machine-checkable identifiers. Never embed free-text messages here;
# the golden fixtures compare against these exact strings.
ERR_MISSING_FRONTMATTER = "missing_frontmatter"
ERR_MALFORMED_YAML = "malformed_yaml"
ERR_MISSING_DESCRIPTION = "missing_description"
ERR_UNDECODABLE_TEXT = "undecodable_text"
ERR_SYMLINK_CYCLE = "symlink_cycle"
ERR_DANGLING_SYMLINK = "dangling_symlink"
ERR_PERMISSION_DENIED = "permission_denied"


def _jsonable(
    value: Any,
    *,
    _active: set[int] | None = None,
    _budget: list[int] | None = None,
    _depth: int = 0,
) -> Any:
    """Coerce YAML values into bounded JSON-serializable primitives.

    Recursive aliases and pathologically deep or repeated structures become a
    stable marker instead of recursing forever or expanding without bound.
    """
    active = _active if _active is not None else set()
    budget = _budget if _budget is not None else [0]
    if budget[0] >= 1000 or _depth > 20:
        return "<declaration truncated>"
    budget[0] += 1
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("utf-8", "replace")
    if isinstance(value, (list, tuple, dict, set, frozenset)):
        oid = id(value)
        if oid in active:
            return "<recursive YAML alias>"
        active.add(oid)
        try:
            if isinstance(value, (list, tuple)):
                return [
                    _jsonable(item, _active=active, _budget=budget, _depth=_depth + 1)
                    for item in value
                ]
            if isinstance(value, dict):
                return {
                    str(key): _jsonable(item, _active=active, _budget=budget, _depth=_depth + 1)
                    for key, item in value.items()
                }
            converted = [
                _jsonable(item, _active=active, _budget=budget, _depth=_depth + 1) for item in value
            ]
            return sorted(converted, key=str)
        finally:
            active.discard(oid)
    return str(value)


@dataclass(frozen=True, slots=True)
class CanonicalResult:
    """The result of following a symlink chain to its canonical target."""

    status: CanonicalStatus
    entrypoint_path: str
    resolved_path: str | None
    is_symlink: bool
    error: str | None = None

    @property
    def is_ok(self) -> bool:
        return self.status is CanonicalStatus.OK

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "entrypoint_path": self.entrypoint_path,
            "resolved_path": self.resolved_path,
            "is_symlink": self.is_symlink,
            "error": self.error,
        }


@dataclass(frozen=True, slots=True)
class ParseResult:
    """Everything the parser learned from one skill document.

    ``directory_name`` and ``frontmatter_name`` are kept separate because
    agents disagree on identity: Claude uses the directory name while Codex
    uses the frontmatter ``name``. The resolver picks between them.
    """

    status: ParseStatus
    directory_name: str
    body: str
    frontmatter_name: str | None = None
    description: str | None = None
    source_path: str | None = None
    errors: tuple[str, ...] = ()
    frontmatter: dict[str, Any] = field(default_factory=dict, compare=False, hash=False)

    @property
    def is_valid(self) -> bool:
        return self.status is ParseStatus.VALID

    @property
    def identity(self) -> str:
        """Best-effort display identity (frontmatter name wins when present)."""
        return self.frontmatter_name or self.directory_name

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "directory_name": self.directory_name,
            "frontmatter_name": self.frontmatter_name,
            "description": self.description,
            "source_path": self.source_path,
            "identity": self.identity,
            "errors": list(self.errors),
            "frontmatter": {key: _jsonable(value) for key, value in self.frontmatter.items()},
        }
