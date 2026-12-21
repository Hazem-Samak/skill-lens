"""Live-filesystem adapter: the guarded bridge between the engine and real disk.

Everything above this module is pure -- it takes a ``home``/``cwd`` and returns
models. This module is the only place that asks *where the user actually is*
(:func:`skill_lens.core.paths` resolves ``$HOME`` at call time, never at
import), and the only place that touches the filesystem defensively: a real
home contains directories macOS TCC refuses to list and files that are
symlinks to nothing, and an ``OSError`` from one directory must never abort a
diagnostic run.

Read-only is absolute here: every call is ``iterdir`` / ``read_text`` /
``stat``. Skill Lens never creates, moves, or deletes anything it probes.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from skill_lens.core import paths
from skill_lens.core.discovery import DiscoveryIndex, DiscoveryReadCache, discover
from skill_lens.models.parsing import ERR_PERMISSION_DENIED
from skill_lens.registry.loader import AgentDefinition


def shared_library(home: Path | None = None) -> Path:
    """Return ``$HOME/.agents/skills``: the library symlink farms point into.

    Resolved per call from the effective home (sandbox or real), never at
    import time (AGENTS.md rule 3).
    """
    root = home if home is not None else paths.home()
    return root / ".agents" / "skills"


def installer_lockfile(home: Path | None = None) -> Path:
    """Return the installer lockfile path (``$HOME/.agents/.skill-lock.json``)."""
    root = home if home is not None else paths.home()
    return root / ".agents" / ".skill-lock.json"


#: Outcome codes returned by :func:`read_json_guarded` alongside the
#: ERR_* constants it can reuse from :mod:`skill_lens.models.parsing`.
ERR_MISSING_FILE = "missing"
ERR_NOT_JSON = "not_json"


#: ``errno`` values that mean "the OS refused us", not "the file is absent".
_PERMISSION_ERRNOS = frozenset({1, 13})  # EPERM, EACCES

#: Maximum number of nested JSON arrays/objects accepted by
#: :func:`read_json_guarded`. Enforced iteratively on the raw text so deep
#: input is rejected consistently even on Python versions whose decoder does
#: not raise :class:`RecursionError`.
MAX_JSON_DEPTH = 64


def _reject_json_constant(value: str) -> Any:
    raise ValueError(f"nonstandard JSON constant '{value}'")


def _json_nesting_within_limit(text: str, limit: int = MAX_JSON_DEPTH) -> bool:
    """Return whether the raw JSON text nests at most ``limit`` containers.

    This is a lexical scan rather than a parser: brackets inside strings
    (including escaped quotes and backslashes) do not count. Malformed JSON is
    left for :func:`json.loads` to reject.
    """
    depth = 0
    in_string = False
    escaped = False
    for char in text:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char in "[{":
            depth += 1
            if depth > limit:
                return False
        elif char in "]}" and depth:
            depth -= 1
    return True


def read_json_guarded(path: Path) -> tuple[Any | None, str | None]:
    """Read a JSON file without letting a refusal raise.

    Returns ``(value, None)`` on success, ``(None, error)`` where ``error`` is
    :data:`~skill_lens.models.parsing.ERR_PERMISSION_DENIED` for an OS
    refusal, :data:`ERR_NOT_JSON` for a file that is not valid JSON or nests
    more than :data:`MAX_JSON_DEPTH` containers, or :data:`ERR_MISSING_FILE`
    when the path is absent. A missing lockfile is not a defect -- the user
    may never have run an installer -- so callers report it, they do not
    invent it.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return None, ERR_NOT_JSON
    except FileNotFoundError:
        return None, ERR_MISSING_FILE
    except PermissionError:
        return None, ERR_PERMISSION_DENIED
    except OSError as exc:
        # A symlink to a target we cannot open surfaces as ENOENT/EACCES here;
        # both mean "there is content we cannot read", not "there is no file".
        if exc.errno in _PERMISSION_ERRNOS:
            return None, ERR_PERMISSION_DENIED
        return None, ERR_NOT_JSON
    if not _json_nesting_within_limit(text):
        return None, ERR_NOT_JSON
    try:
        return json.loads(text, parse_constant=_reject_json_constant), None
    except (ValueError, RecursionError):
        return None, ERR_NOT_JSON


def live_discovery(
    cwd: Path | None = None,
    registry: dict[str, AgentDefinition] | None = None,
    *,
    cancelled: Callable[[], bool] | None = None,
    max_payload_bytes: int | None = None,
    capture_prepare: Callable[..., Any] | None = None,
    capture_validate: Callable[..., Any] | None = None,
    capture_limit: int | None = None,
    read_cache: DiscoveryReadCache | None = None,
) -> DiscoveryIndex:
    """Run a full discovery pass against the live (or sandboxed) environment.

    ``cwd`` defaults to the terminal folder; the sandbox switch in
    :mod:`skill_lens.core.paths` decides whether "live" means the real
    ``$HOME`` or a mock one, so this is the single entry point both ``doctor``
    and ``compare`` use. All OSError guarding lives in the walk it delegates
    to -- one unreadable directory produces a tagged
    :class:`~skill_lens.core.discovery.UnreadableRoot`, not a traceback.
    """
    home = paths.home()
    working_dir = cwd if cwd is not None else paths.terminal_cwd()
    return discover(
        home,
        working_dir,
        registry,
        cancelled=cancelled,
        max_payload_bytes=max_payload_bytes,
        capture_prepare=capture_prepare,
        capture_validate=capture_validate,
        capture_limit=capture_limit,
        read_cache=read_cache,
    )
