"""Advisory scan facts: runnable files and declared skill metadata (issue #15).

Everything here is read-only and non-executing. Runnable files are classified
only by relative path and permission bit; no script is opened, interpreted or
judged for safety. Declared values are converted to bounded JSON-safe values so
recursive YAML aliases or unusual types cannot expand without limit.
"""

from __future__ import annotations

import json
import math
import os
import stat
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from skill_lens.core.hasher import IncompleteTreeError, iter_files

#: Extensions treated as runnable even without an execute bit. Documented in
#: the specification; the five required families are at the start.
SCRIPT_EXTENSIONS = frozenset(
    {
        ".sh",
        ".py",
        ".js",
        ".ts",
        ".rb",
        ".bash",
        ".zsh",
        ".fish",
        ".jsx",
        ".mjs",
        ".cjs",
        ".tsx",
        ".pl",
        ".php",
        ".lua",
        ".ps1",
        ".bat",
        ".cmd",
    }
)

DECLARATION_FIELDS = ("license", "compatibility", "metadata", "allowed-tools")
RECURSIVE_MARKER = "<recursive YAML alias>"
TRUNCATED_MARKER = "<declaration truncated>"
_MAX_DEPTH = 20
_MAX_NODES = 1000


def runnable_file_paths(
    root: Path,
    *,
    cancelled: Callable[[], bool] | None = None,
    relative_paths: Sequence[Path] | None = None,
) -> tuple[str, ...]:
    """Sorted relative paths of inventory files that look runnable.

    Uses the existing inventory listing (``iter_files`` exclusions and no
    additional link traversal). A script extension counts directly; on POSIX a
    regular non-script file with any execute bit also counts. Symbolic links
    are classified by extension only, never by following their target mode.
    """
    try:
        if not root.is_dir():
            return ()
    except OSError:
        return ()
    try:
        relatives = (
            list(relative_paths)
            if relative_paths is not None
            else iter_files(root, cancelled=cancelled)
        )
    except (IncompleteTreeError, OSError):
        return ()
    permission_bits = os.name != "nt"
    found: list[str] = []
    for relative in relatives:
        if relative.suffix.lower() in SCRIPT_EXTENSIONS:
            found.append(relative.as_posix())
            continue
        if not permission_bits:
            continue
        try:
            mode = os.lstat(root / relative).st_mode
        except OSError:
            continue
        if stat.S_ISREG(mode) and mode & 0o111:
            found.append(relative.as_posix())
    found.sort()
    return tuple(found)


class _NodeBudget:
    __slots__ = ("used",)

    def __init__(self) -> None:
        self.used = 0


def _json_safe_declaration(
    value: Any,
    *,
    active: set[int],
    budget: _NodeBudget,
    depth: int,
) -> Any:
    if budget.used >= _MAX_NODES or depth > _MAX_DEPTH:
        return TRUNCATED_MARKER
    budget.used += 1
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("utf-8", "replace")
    if isinstance(value, (list, tuple, dict, set, frozenset)):
        oid = id(value)
        if oid in active:
            return RECURSIVE_MARKER
        active.add(oid)
        try:
            if isinstance(value, dict):
                return {
                    str(key): _json_safe_declaration(
                        item, active=active, budget=budget, depth=depth + 1
                    )
                    for key, item in value.items()
                }
            if isinstance(value, (set, frozenset)):
                converted = [
                    _json_safe_declaration(item, active=active, budget=budget, depth=depth + 1)
                    for item in value
                ]
                return sorted(converted, key=lambda item: json.dumps(item, sort_keys=True))
            return [
                _json_safe_declaration(item, active=active, budget=budget, depth=depth + 1)
                for item in value
            ]
        finally:
            active.discard(oid)
    return str(value)


def extract_declarations(frontmatter: Mapping[str, Any]) -> dict[str, Any]:
    """Return the four standard declaration fields, null when not declared."""
    result: dict[str, Any] = {}
    for key in DECLARATION_FIELDS:
        if key in frontmatter:
            result[key] = _json_safe_declaration(
                frontmatter[key], active=set(), budget=_NodeBudget(), depth=0
            )
        else:
            result[key] = None
    return result


def present_declaration_fields(frontmatter: Mapping[str, Any]) -> dict[str, Any]:
    """Only declared fields with a non-null value, safely converted."""
    declarations = extract_declarations(frontmatter)
    return {key: value for key, value in declarations.items() if value is not None}


def format_declaration_value(value: Any) -> str:
    """One deterministic plain-text spelling of a declared value."""
    if isinstance(value, str):
        return value
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


__all__ = [
    "DECLARATION_FIELDS",
    "RECURSIVE_MARKER",
    "SCRIPT_EXTENSIONS",
    "TRUNCATED_MARKER",
    "extract_declarations",
    "format_declaration_value",
    "present_declaration_fields",
    "runnable_file_paths",
]
