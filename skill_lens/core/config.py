"""Version-specific configuration decoders and agent-specific loadability rules.

Pure, read-only configuration decoders for:
1. Claude Code settings (local > project > user precedence;
   off/on/name-only/user-invocable-only/false).
2. OpenAI Codex config ([[skills.config]] tables; per-SKILL.md path enabled=false).
3. OpenCode V2 config & permissions (project > user; action: "skill", effect: allow/deny/ask).

Security & privacy:
- Decoders only parse skill controls. No raw configs, tokens, secrets, or unrelated settings
  are ever returned or stored in resolution models.
- Missing, malformed, and unreadable controls are distinctly categorized.
"""

from __future__ import annotations

import functools
import json
import ntpath
import os
import re
import sys
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from types import MappingProxyType
from typing import TYPE_CHECKING

from skill_lens.core import paths
from skill_lens.core.discovery import (
    DiscoveredEntry,
    RootHit,
    find_walk_boundary,
)
from skill_lens.core.system import _json_nesting_within_limit, installer_lockfile
from skill_lens.models.enums import (
    InvocationPolicy,
    LoadabilityStatus,
    ParseStatus,
    PermissionEffect,
)
from skill_lens.models.parsing import ERR_MISSING_DESCRIPTION, ERR_MISSING_FRONTMATTER, ParseResult
from skill_lens.registry.loader import AgentDefinition

if TYPE_CHECKING:
    from skill_lens.core.snapshot_models import CapturedInput


#: Claude Code's documented fixed character-budget override (environment/settings env).
CLAUDE_LISTING_BUDGET_ENV = "SLASH_COMMAND_TOOL_CHAR_BUDGET"
#: Claude Code's documented per-entry description cap setting (default 1,536).
CLAUDE_LISTING_MAX_DESC_SETTING = "skillListingMaxDescChars"
CLAUDE_LISTING_DESC_CAP_DEFAULT = 1_536
_MAX_BUDGET_DIGITS = 18


def _parse_positive_char_count(value: object) -> int | None:
    """Conservatively parse one positive character-count override."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str):
        text = value.strip()
        if not text or len(text) > _MAX_BUDGET_DIGITS:
            return None
        if not (text.isascii() and text.isdigit()):
            return None
        try:
            parsed = int(text)
        except ValueError:
            return None
        return parsed if parsed > 0 else None
    return None


def _decode_claude_settings_document(
    data: bytes | None,
) -> tuple[dict[str, object] | None, str | None]:
    """Parse one Claude settings document with existing malformed semantics."""
    if data is None:
        return None, None
    if len(data) == 0:
        return None, "malformed"
    try:
        text = data.decode("utf-8")
        clean_text = strip_jsonc_comments_and_trailing_commas(text)
        if not _json_nesting_within_limit(clean_text):
            return None, "malformed"
        parsed = json.loads(clean_text)
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None, "malformed"
    if not isinstance(parsed, dict):
        return None, "malformed"
    return parsed, None


@dataclass(frozen=True, slots=True)
class ClaudeListingPolicy:
    """Listing budget inputs decoded from one Claude settings document."""

    char_budget: int | None = None
    char_budget_seen: bool = False
    char_budget_invalid: bool = False
    max_desc_chars: int | None = None
    max_desc_chars_seen: bool = False
    max_desc_chars_invalid: bool = False
    error: str | None = None


def decode_claude_listing_policy(data: bytes | None) -> ClaudeListingPolicy:
    """Decode listing-budget values without leaking unrelated settings."""
    if data is None:
        return ClaudeListingPolicy()
    document, error = _decode_claude_settings_document(data)
    if error is not None or document is None:
        return ClaudeListingPolicy(error=error or "malformed")
    env = document.get("env")
    budget = None
    budget_seen = False
    budget_invalid = False
    if env is not None:
        if isinstance(env, dict):
            if CLAUDE_LISTING_BUDGET_ENV in env:
                budget_seen = True
                budget = _parse_positive_char_count(env[CLAUDE_LISTING_BUDGET_ENV])
                budget_invalid = budget is None
        else:
            budget_invalid = True
    max_desc_seen = False
    max_desc_invalid = False
    max_desc = None
    if CLAUDE_LISTING_MAX_DESC_SETTING in document:
        max_desc_seen = True
        max_desc = _parse_positive_char_count(document[CLAUDE_LISTING_MAX_DESC_SETTING])
        max_desc_invalid = max_desc is None
    return ClaudeListingPolicy(
        char_budget=budget,
        char_budget_seen=budget_seen,
        char_budget_invalid=budget_invalid,
        max_desc_chars=max_desc,
        max_desc_chars_seen=max_desc_seen,
        max_desc_chars_invalid=max_desc_invalid,
    )


def strip_jsonc_comments_and_trailing_commas(text: str) -> str:
    """Pure, string-aware preprocessor for JSONC text.

    Strips // line comments and /* ... */ block comments outside string literals.
    Strips trailing commas before } and ] outside string literals.
    Does not alter https:// or other characters within string literals.
    """
    out: list[str] = []
    i = 0
    n = len(text)
    in_string = False
    escape = False

    while i < n:
        c = text[i]
        if in_string:
            out.append(c)
            if escape:
                escape = False
            elif c == "\\":
                escape = True
            elif c == '"':
                in_string = False
            i += 1
            continue

        if c == '"':
            in_string = True
            out.append(c)
            i += 1
            continue

        if c == "/" and i + 1 < n:
            next_c = text[i + 1]
            if next_c == "/":
                i += 2
                while i < n and text[i] != "\n":
                    i += 1
                continue
            elif next_c == "*":
                i += 2
                while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                    i += 1
                i += 2
                continue

        if c == ",":
            j = i + 1
            is_trailing = False
            while j < n:
                cj = text[j]
                if cj in " \t\r\n":
                    j += 1
                elif cj == "/" and j + 1 < n and text[j + 1] == "/":
                    j += 2
                    while j < n and text[j] != "\n":
                        j += 1
                elif cj == "/" and j + 1 < n and text[j + 1] == "*":
                    j += 2
                    while j + 1 < n and not (text[j] == "*" and text[j + 1] == "/"):
                        j += 1
                    j += 2
                elif cj in ("}", "]"):
                    is_trailing = True
                    break
                else:
                    break
            if is_trailing:
                i += 1
                continue

        out.append(c)
        i += 1

    return "".join(out)


def entrypoint_alias(path: str | Path, is_file: bool = False) -> str:
    """Return the filename stem (for files) or directory name for an entrypoint path."""
    p = Path(path)
    if is_file:
        return p.stem
    return p.name


# --- 1. Claude Settings Decoders -------------------------------------------


def decode_claude_settings_with_status(
    data: bytes | None,
) -> tuple[dict[str, str | bool], str | None]:
    """Pure decoder for Claude settings JSON bytes, preserving error status."""
    if data is None:
        return {}, None
    if len(data) == 0:
        return {}, "malformed"
    try:
        text = data.decode("utf-8")
        clean_text = strip_jsonc_comments_and_trailing_commas(text)
        if not _json_nesting_within_limit(clean_text):
            return {}, "malformed"
        parsed = json.loads(clean_text)
    except (UnicodeDecodeError, ValueError, RecursionError):
        return {}, "malformed"
    if not isinstance(parsed, dict):
        return {}, "malformed"
    overrides = parsed.get("skillOverrides")
    if overrides is None:
        return {}, None
    if not isinstance(overrides, dict):
        return {}, "malformed"
    result: dict[str, str | bool] = {}
    error_status: str | None = None
    for key, val in overrides.items():
        if not isinstance(key, str) or not key:
            error_status = "malformed"
            continue
        if type(val) is bool or (
            isinstance(val, str) and val in ("on", "off", "name-only", "user-invocable-only")
        ):
            result[key] = val
        else:
            error_status = "malformed"
    return result, error_status


def decode_claude_settings(data: bytes | None) -> dict[str, str | bool]:
    """Pure decoder for Claude settings JSON bytes.

    Extracts skillOverrides mapping.
    Only recognized string values ('on', 'off', 'name-only', 'user-invocable-only')
    and boolean values (True, False) are retained. All unrelated keys are ignored.
    """
    settings, _ = decode_claude_settings_with_status(data)
    return settings


def resolve_claude_settings(
    user_data: bytes | dict[str, str | bool] | None = None,
    project_data: bytes | dict[str, str | bool] | None = None,
    local_data: bytes | dict[str, str | bool] | None = None,
) -> dict[str, str | bool]:
    """Resolve effective Claude settings across precedence stack.

    Precedence order: Local > Project > User.
    """
    merged: dict[str, str | bool] = {}
    for d in (user_data, project_data, local_data):
        if d:
            if isinstance(d, dict):
                merged.update(d)
            else:
                merged.update(decode_claude_settings(d))
    return merged


# --- 2. Codex Config Decoders ----------------------------------------------


def decode_codex_config_with_status(
    data: bytes | None,
) -> tuple[dict[str, bool], list[str], str | None]:
    """Pure decoder for Codex config.toml bytes with status preservation."""
    if data is None:
        return {}, [], None
    if len(data) == 0:
        return {}, [], "malformed"
    try:
        # "utf-8-sig": a file saved with a byte-order mark (common on Windows)
        # is the same TOML, not a malformed one.
        text = data.decode("utf-8-sig")
        parsed = tomllib.loads(text)
    except (UnicodeDecodeError, ValueError, RecursionError):
        return {}, [], "malformed"
    if not isinstance(parsed, dict):
        return {}, [], "malformed"
    skills_obj = parsed.get("skills")
    if skills_obj is None:
        return {}, [], None
    if not isinstance(skills_obj, dict):
        return {}, [], "malformed"
    configs = skills_obj.get("config")
    if configs is None:
        return {}, [], None
    if not isinstance(configs, list):
        return {}, [], "malformed"
    result: dict[str, bool] = {}
    unsupported: list[str] = []
    error_status: str | None = None
    for item in configs:
        if isinstance(item, dict):
            path_val = item.get("path")
            enabled_val = item.get("enabled")
            if isinstance(path_val, str) and type(enabled_val) is bool:
                norm_p = path_val.strip()
                if norm_p:
                    result[norm_p] = enabled_val
            else:
                error_status = "malformed"
        else:
            error_status = "malformed"
    return result, unsupported, error_status


def decode_codex_config(data: bytes | None) -> dict[str, bool]:
    """Pure decoder for Codex config.toml bytes.

    Parses [[skills.config]] tables into a path -> enabled mapping.
    """
    res, _, _ = decode_codex_config_with_status(data)
    return res


# --- 3. OpenCode V2 Config & Permission Decoders ---------------------------


@dataclass(frozen=True, slots=True)
class OpenCodePermissionRule:
    """One skill permission rule decoded from opencode.json."""

    resource: str
    effect: str  # "allow", "deny", "ask"


def decode_opencode_permissions_with_status(
    data: bytes | None,
) -> tuple[list[OpenCodePermissionRule], list[str], str | None]:
    """Pure decoder for OpenCode V2 config JSON/JSONC bytes.

    Parses permissions array for action == "skill" or wildcard "*".
    Preserves rule ordering.
    Returns (rules, unsupported_controls, error_status).
    """
    if data is None:
        return [], [], None
    if len(data) == 0:
        return [], [], "malformed"
    try:
        text = data.decode("utf-8")
        clean_text = strip_jsonc_comments_and_trailing_commas(text)
        if not _json_nesting_within_limit(clean_text):
            return [], [], "malformed"
        parsed = json.loads(clean_text)
    except (UnicodeDecodeError, ValueError, RecursionError):
        return [], [], "malformed"
    if not isinstance(parsed, dict):
        return [], [], "malformed"

    rules: list[OpenCodePermissionRule] = []
    unsupported: list[str] = []
    error_status: str | None = None

    # Detect default_agent or agent selection overrides
    default_agent = parsed.get("default_agent")
    if default_agent is not None and (
        not isinstance(default_agent, str) or default_agent != "build"
    ):
        unsupported.append(
            "Non-default OpenCode agent selection ('default_agent') is unmodelled; "
            "permission confidence is unknown"
        )

    # Detect V1 forms if present
    if "permission" in parsed:
        unsupported.append("OpenCode V1 'permission' key is unsupported in V2")

    # Detect unmodelled local skills array
    if "skills" in parsed and parsed.get("skills"):
        unsupported.append("OpenCode 'skills' array sources are unmodelled at runtime")

    # Detect agent-specific permissions if present
    if "agents" in parsed and isinstance(parsed["agents"], dict):
        has_agent_permissions = False
        for ag_cfg in parsed["agents"].values():
            if isinstance(ag_cfg, dict) and "permissions" in ag_cfg:
                has_agent_permissions = True
                break
        if has_agent_permissions:
            unsupported.append(
                "Agent-specific permissions are unsupported; permission confidence is unknown"
            )

    perms = parsed.get("permissions")
    if perms is not None:
        if not isinstance(perms, list):
            return [], unsupported, "malformed"
        for item in perms:
            if not isinstance(item, dict):
                error_status = "malformed"
                continue
            action = item.get("action")
            resource = item.get("resource")
            effect = item.get("effect")

            if "permission" in item or "pattern" in item:
                unsupported.append("Unsupported permission/pattern rule format")

            if action in ("skill", "*"):
                if not isinstance(resource, str) or not isinstance(effect, str):
                    error_status = "malformed"
                    continue
                eff_lower = effect.lower()
                if eff_lower in {"allow", "deny", "ask"}:
                    rules.append(OpenCodePermissionRule(resource=resource, effect=eff_lower))
                else:
                    unsupported.append("Invalid permission effect")
                    error_status = "malformed"
            elif isinstance(action, str):
                continue
            else:
                error_status = "malformed"

    return rules, unsupported, error_status


def decode_opencode_permissions(data: bytes | None) -> list[OpenCodePermissionRule]:
    """Pure decoder for OpenCode V2 config JSON/JSONC bytes."""
    rules, _, _ = decode_opencode_permissions_with_status(data)
    return rules


# --- 3b. Gemini CLI settings decoder ---------------------------------------


def _strip_gemini_jsonc_comments(text: str) -> str:
    """Strip // and /* */ comments outside strings, keeping commas literal.

    Gemini CLI's ``strip-json-comments`` accepts comments but not trailing
    commas, so its decoder lets :func:`json.loads` reject trailing commas.
    """
    out: list[str] = []
    i = 0
    n = len(text)
    in_string = False
    escape = False

    while i < n:
        c = text[i]
        if in_string:
            out.append(c)
            if escape:
                escape = False
            elif c == "\\":
                escape = True
            elif c == '"':
                in_string = False
            i += 1
            continue

        if c == '"':
            in_string = True
            out.append(c)
            i += 1
            continue

        if c == "/" and i + 1 < n:
            next_c = text[i + 1]
            if next_c == "/":
                i += 2
                while i < n and text[i] != "\n":
                    i += 1
                continue
            elif next_c == "*":
                i += 2
                while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                    i += 1
                i += 2
                continue

        out.append(c)
        i += 1

    return "".join(out)


def decode_gemini_settings_with_status(
    data: bytes | None,
) -> tuple[tuple[str, ...], bool | None, str | None]:
    """Pure decoder for Gemini CLI settings JSON bytes.

    Gemini CLI accepts JSON with comments (``strip-json-comments``) and reads
    only ``skills.disabled`` (array of skill names, matched case-insensitively)
    and ``skills.enabled`` (boolean). Returns ``(disabled_names, enabled,
    error_status)``; unrelated keys are ignored and never retained.
    """
    if data is None:
        return (), None, None
    if len(data) == 0:
        return (), None, "malformed"
    try:
        text = data.decode("utf-8")
        clean_text = _strip_gemini_jsonc_comments(text)
        if not _json_nesting_within_limit(clean_text):
            return (), None, "malformed"
        parsed = json.loads(clean_text)
    except (UnicodeDecodeError, ValueError, RecursionError):
        return (), None, "malformed"
    if not isinstance(parsed, dict):
        return (), None, "malformed"
    skills = parsed.get("skills")
    if skills is None:
        return (), None, None
    if not isinstance(skills, dict):
        return (), None, "malformed"
    names: list[str] = []
    error_status: str | None = None
    raw_disabled = skills.get("disabled")
    if raw_disabled is not None:
        if not isinstance(raw_disabled, list):
            error_status = "malformed"
        else:
            for item in raw_disabled:
                if isinstance(item, str):
                    names.append(item)
                else:
                    error_status = "malformed"
    enabled: bool | None = None
    raw_enabled = skills.get("enabled")
    if raw_enabled is not None:
        if type(raw_enabled) is bool:
            enabled = raw_enabled
        else:
            error_status = "malformed"
    return tuple(names), enabled, error_status


# --- 4. Agent-Specific Loadability & Portability Separation ----------------


_KIRO_NAME_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789-")


def kiro_name_invalid_reason(parse: ParseResult | None) -> str | None:
    """Return Kiro's documented identity/format failure, or ``None`` if valid."""
    if (
        parse is None
        or not parse.frontmatter_name
        or parse.frontmatter_name != parse.directory_name
    ):
        return "Kiro requires the frontmatter name to match the folder name"
    name = parse.frontmatter_name
    if (
        len(name) > 64
        or name.startswith("-")
        or name.endswith("-")
        or "--" in name
        or any(ch not in _KIRO_NAME_CHARS for ch in name)
    ):
        return (
            "Kiro requires lowercase letters, numbers and hyphens only "
            "(max 64 characters, no leading, trailing or repeated hyphens)"
        )
    return None


def is_loadable_for_agent(
    agent: AgentDefinition,
    entry: DiscoveredEntry,
    hit: RootHit | None = None,
) -> tuple[LoadabilityStatus, str | None]:
    """Separate generic parser portability status from agent-specific loadability.

    Returns (status, qualification_reason):
    - LOADABLE: The specific agent's runtime loader will successfully load this skill.
    - INVALID: The specific agent's runtime loader will reject or fail to load this skill.
    - UNKNOWN: The loadability on this search root is unverified.
    """
    parse = entry.parse
    if parse is None:
        if entry.parse_status == ParseStatus.UNREADABLE.value:
            return LoadabilityStatus.INVALID, "Unreadable skill document or directory"
        return LoadabilityStatus.INVALID, "Skill could not be parsed"

    # 1. Fatal errors ALWAYS invalidate first: unreadable, syntax errors in YAML
    if entry.parse_status == ParseStatus.UNREADABLE.value:
        return LoadabilityStatus.INVALID, "Unreadable skill content"
    if entry.parse_status == ParseStatus.MALFORMED_YAML.value and (
        parse.errors and any("malformed_yaml" in str(e) for e in parse.errors)
    ):
        return LoadabilityStatus.INVALID, "Malformed frontmatter YAML"

    # 2. Check root loadability and verification boundaries
    if hit is not None:
        root = agent.root_by_id(hit.root_id)
        if (
            (root is not None and getattr(root, "loadability", None) in ("unknown", "unverified"))
            or hit.evidence == "inferred"
            or hit.root_id == "omp_agent"
        ):
            return LoadabilityStatus.UNKNOWN, "Search root vendor loadability is unverified"

    # 3. Check for missing frontmatter
    if "missing_frontmatter" in (parse.errors or ()) or (
        parse.errors and ERR_MISSING_FRONTMATTER in parse.errors
    ):
        if agent.id == "opencode":
            return (
                LoadabilityStatus.LOADABLE,
                "OpenCode V2 supports skills without frontmatter",
            )
        return LoadabilityStatus.INVALID, "Missing frontmatter fence"

    # 4. Check for missing description
    if entry.parse_status == ParseStatus.MISSING_DESCRIPTION.value or (
        parse.errors and ERR_MISSING_DESCRIPTION in parse.errors
    ):
        if agent.id == "claude":
            return (
                LoadabilityStatus.LOADABLE,
                "Claude supports optional description with body-line fallback",
            )
        if agent.id == "opencode":
            return (
                LoadabilityStatus.LOADABLE,
                "OpenCode V2 supports optional description (manual invocation only)",
            )
        if agent.id == "omp":
            root_id = hit.root_id if hit else ""
            if root_id == "omp_project" or "managed" in root_id or root_id == "omp_agent":
                return LoadabilityStatus.INVALID, "OMP native provider requires description"
            return (
                LoadabilityStatus.LOADABLE,
                "OMP foreign provider roots support optional description",
            )
        return LoadabilityStatus.INVALID, f"{agent.name} requires description"

    # 5. Agent-specific identity rules documented by the vendor loader.
    if agent.id == "gemini" and not parse.frontmatter_name:
        return LoadabilityStatus.INVALID, "Gemini CLI requires a frontmatter name"
    if agent.id == "kiro":
        reason = kiro_name_invalid_reason(parse)
        if reason is not None:
            return LoadabilityStatus.INVALID, reason

    return LoadabilityStatus.LOADABLE, None


# --- 5. Unified Resolved Agent Controls -----------------------------------


#: Upper bound on compiled OpenCode glob patterns kept for reuse.
_OPENCODE_PATTERN_CACHE_SIZE = 256


@functools.lru_cache(maxsize=_OPENCODE_PATTERN_CACHE_SIZE)
def _compiled_opencode_pattern(pattern: str) -> re.Pattern[str]:
    """Compile one OpenCode resource glob, caching at most a bounded number."""
    regex_parts = ["^"]
    for ch in pattern:
        if ch == "*":
            regex_parts.append(".*")
        elif ch == "?":
            regex_parts.append(".")
        else:
            regex_parts.append(re.escape(ch))
    regex_parts.append("$")
    return re.compile("".join(regex_parts))


def _opencode_pattern_matches(pattern: str, text: str) -> bool:
    """Match OpenCode resource pattern against skill ID.

    Only '*' and '?' are wildcards ('*' matches 0+ chars, '?' matches 1 char).
    All other characters (including '[', ']', '(', ')', '.', etc.) are literal.
    """
    return _compiled_opencode_pattern(pattern).match(text) is not None


OPENCODE_BOUNDED_DISCLOSURE_NOTE = (
    "OpenCode evaluation assumes base 'build' agent in a new session; "
    "system/managed configuration locations, system skills, existing-session selections, "
    "and agent-specific policies are omitted from runtime modeling, which may affect "
    "permission and discovery confidence. Project configuration search is bounded to the "
    "effective home or explicit sandbox ceiling; configuration above that ceiling is not read."
)


@dataclass(frozen=True, slots=True)
class ResolvedAgentControls:
    """Immutable resolved controls for an agent across its configuration stack."""

    agent_id: str
    disabled_names: frozenset[str] = frozenset()
    claude_settings: MappingProxyType[str, str | bool] | None = None
    codex_disabled_paths: MappingProxyType[str, bool] | None = None
    opencode_rules: tuple[OpenCodePermissionRule, ...] = ()
    gemini_skills_disabled_all: bool = False
    unsupported_controls: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    claude_listing_char_budget: int | None = None
    claude_listing_max_desc_chars: int | None = None
    claude_listing_uncertain: bool = False
    _codex_disabled_keys: frozenset[str] = field(
        default=frozenset(), init=False, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        if self.agent_id == "opencode" and OPENCODE_BOUNDED_DISCLOSURE_NOTE not in self.notes:
            object.__setattr__(self, "notes", (OPENCODE_BOUNDED_DISCLOSURE_NOTE, *self.notes))
        if sys.platform == "win32" and self.codex_disabled_paths:
            object.__setattr__(
                self,
                "_codex_disabled_keys",
                _windows_codex_disabled_keys(self.codex_disabled_paths),
            )

    def evaluate_opencode_permission(self, skill_name: str) -> PermissionEffect:
        """Evaluate OpenCode V2 permissions using 'last matching rule wins'."""
        if not self.opencode_rules:
            return PermissionEffect.ALLOW
        last_match: str | None = None
        for rule in self.opencode_rules:
            if _opencode_pattern_matches(rule.resource, skill_name):
                last_match = rule.effect
        if last_match == "deny":
            return PermissionEffect.DENY
        if last_match == "ask":
            return PermissionEffect.ASK
        return PermissionEffect.ALLOW

    def is_codex_path_disabled(
        self,
        entrypoint_path: str,
        canonical_path: str | None = None,
        home: Path | None = None,
    ) -> bool:
        """Evaluate Codex disabled paths using pure string lexical matching.

        NO filesystem I/O, stat, resolve, or is_dir calls are made at evaluation time.
        """
        if not self.codex_disabled_paths:
            return False
        if sys.platform == "win32":
            return _windows_codex_matches(
                self._codex_disabled_keys, entrypoint_path, canonical_path
            )
        return codex_path_disabled(
            self.codex_disabled_paths, entrypoint_path, canonical_path, sys.platform
        )


def _windows_codex_key(path: str) -> str:
    """One Windows spelling of a Codex skill path: case and separators folded.

    A trailing ``SKILL.md`` is dropped, so the folder and its document match
    each other in either direction, as the POSIX rule below does.
    """
    key = ntpath.normcase(path).rstrip("\\")
    suffix = "\\skill.md"
    if key.endswith(suffix):
        key = key[: -len(suffix)]
    return key


def _windows_codex_disabled_keys(disabled_paths: Mapping[str, bool]) -> frozenset[str]:
    """Fold the disabled Windows entries once for repeated comparisons."""
    return frozenset(_windows_codex_key(k) for k, v in disabled_paths.items() if v is False)


def _windows_codex_matches(
    disabled_keys: frozenset[str],
    entrypoint_path: str,
    canonical_path: str | None,
) -> bool:
    """Match entrypoint and canonical spellings against pre-folded keys."""
    return any(
        _windows_codex_key(c) in disabled_keys for c in (entrypoint_path, canonical_path) if c
    )


def codex_path_disabled(
    disabled_paths: Mapping[str, bool],
    entrypoint_path: str,
    canonical_path: str | None,
    platform: str,
) -> bool:
    """Pure lexical Codex disabled-path match (no filesystem access).

    On Windows the comparison ignores ``\\`` versus ``/`` and letter case,
    because Windows paths do. macOS/Linux compare the exact strings, byte for
    byte, as before (a backslash there is part of a file name).
    """
    if platform == "win32":
        return _windows_codex_matches(
            _windows_codex_disabled_keys(disabled_paths), entrypoint_path, canonical_path
        )

    cands = [entrypoint_path]
    if not entrypoint_path.endswith("/SKILL.md"):
        cands.append(f"{entrypoint_path}/SKILL.md")
    else:
        cands.append(entrypoint_path.rsplit("/SKILL.md", 1)[0])

    if canonical_path:
        cands.append(canonical_path)
        if not canonical_path.endswith("/SKILL.md"):
            cands.append(f"{canonical_path}/SKILL.md")
        else:
            cands.append(canonical_path.rsplit("/SKILL.md", 1)[0])

    return any(disabled_paths.get(c) is False for c in cands)


def _normalize_config_path(path: Path) -> Path:
    """Normalize caller paths consistently before building config keys."""
    expanded = Path(path).expanduser()
    try:
        return expanded.resolve()
    except (OSError, RuntimeError):
        return expanded


def _is_within(path: Path, ceiling: Path) -> bool:
    return path == ceiling or ceiling in path.parents


def _ancestor_chain(cwd: Path, boundary: Path) -> list[Path]:
    chain: list[Path] = []
    current = cwd
    while True:
        chain.append(current)
        if current == boundary or current.parent == current:
            break
        current = current.parent
    return list(reversed(chain))


def _safe_config_ceiling(
    home: Path,
    cwd: Path,
    sandbox: Path | None,
    walk_boundary: str,
) -> Path | None:
    """Closest inclusive home/sandbox ceiling containing cwd, else real project root."""
    containing: list[Path] = []
    if _is_within(cwd, home):
        containing.append(home)
    if sandbox is not None and _is_within(cwd, sandbox):
        containing.append(sandbox)
    if containing:
        return max(containing, key=lambda path: len(path.parts))
    if sandbox is not None:
        return None
    return find_walk_boundary(cwd, walk_boundary, home=home)


def _nearest_boundary_within(cwd: Path, ceiling: Path, walk_boundary: str) -> Path | None:
    markers = (".git",) if walk_boundary != "project_root_markers" else (".git", "pyproject.toml")
    current = cwd
    while True:
        for marker in markers:
            try:
                if (current / marker).exists():
                    return current
            except OSError:
                pass
        if current == ceiling or current.parent == current:
            return None
        current = current.parent


def _agent_ancestors(
    agent: AgentDefinition,
    home: Path,
    cwd: Path,
    sandbox: Path | None,
) -> list[Path]:
    if sandbox is not None and not _is_within(cwd, sandbox):
        return []
    ceiling = _safe_config_ceiling(home, cwd, sandbox, agent.walk_boundary)
    if agent.id == "opencode":
        lower = ceiling if ceiling is not None and _is_within(cwd, ceiling) else cwd
        return _ancestor_chain(cwd, lower)
    if agent.id == "claude":
        if ceiling is not None and _is_within(cwd, ceiling):
            marker = _nearest_boundary_within(cwd, ceiling, agent.walk_boundary)
            lower = marker if marker is not None else ceiling
        else:
            lower = cwd
        return _ancestor_chain(cwd, lower)
    return []


@dataclass(frozen=True, slots=True)
class _ConfigSource:
    path: Path
    kind: str


def _dedupe_first(sources: list[_ConfigSource]) -> list[_ConfigSource]:
    seen: set[Path] = set()
    ordered: list[_ConfigSource] = []
    for source in sources:
        if source.path in seen:
            continue
        seen.add(source.path)
        ordered.append(source)
    return ordered


def _dedupe_last(sources: list[_ConfigSource]) -> list[_ConfigSource]:
    last = {source.path: index for index, source in enumerate(sources)}
    return [source for index, source in enumerate(sources) if last[source.path] == index]


def _agent_config_plan(
    agent: AgentDefinition,
    home: Path,
    cwd: Path,
) -> list[_ConfigSource]:
    """Shared deterministic config path order for collection and resolution."""
    home = _normalize_config_path(home)
    cwd = _normalize_config_path(cwd)
    sandbox = paths.get_sandbox()
    if sandbox is not None:
        sandbox = _normalize_config_path(sandbox)
    sources: list[_ConfigSource] = []

    if agent.id == "claude":
        ancestors = _agent_ancestors(agent, home, cwd, sandbox)
        user_settings = home / ".claude" / "settings.json"
        sources.append(_ConfigSource(user_settings, "claude_user"))
        for directory in ancestors:
            path = directory / ".claude" / "settings.json"
            if path != user_settings:
                sources.append(_ConfigSource(path, "claude_project"))
        for directory in ancestors:
            path = directory / ".claude" / "settings.local.json"
            if path != user_settings:
                sources.append(_ConfigSource(path, "claude_local"))
        return _dedupe_first(sources)

    if agent.id == "codex":
        return [_ConfigSource(home / ".codex" / "config.toml", "codex")]

    if agent.id == "opencode":
        xdg_base = _normalize_config_path(paths.xdg_config_home())
        for path in (
            xdg_base / "opencode" / "opencode.json",
            xdg_base / "opencode" / "opencode.jsonc",
            home / ".opencode" / "opencode.json",
            home / ".opencode" / "opencode.jsonc",
        ):
            sources.append(_ConfigSource(path, "opencode_global"))
        ancestors = _agent_ancestors(agent, home, cwd, sandbox)
        for directory in ancestors:
            sources.append(_ConfigSource(directory / "opencode.json", "opencode_project"))
            sources.append(_ConfigSource(directory / "opencode.jsonc", "opencode_project"))
        for directory in ancestors:
            sources.append(
                _ConfigSource(directory / ".opencode" / "opencode.json", "opencode_hidden")
            )
            sources.append(
                _ConfigSource(directory / ".opencode" / "opencode.jsonc", "opencode_hidden")
            )
        return _dedupe_last(sources)

    if agent.id == "gemini":
        sources.append(_ConfigSource(home / ".gemini" / "settings.json", "gemini_user"))
        if sandbox is None or _is_within(cwd, sandbox):
            workspace_settings = cwd / ".gemini" / "settings.json"
            if workspace_settings != home / ".gemini" / "settings.json":
                sources.append(_ConfigSource(workspace_settings, "gemini_workspace"))
        return sources

    if agent.disabled_settings:
        return [_ConfigSource(home / agent.disabled_settings, "settings")]
    return []


def collect_agent_config_paths(
    agent: AgentDefinition,
    home: Path,
    cwd: Path,
) -> list[Path]:
    """Collect all config file paths relevant to an agent in deterministic evaluation order."""
    return [source.path for source in _agent_config_plan(agent, home, cwd)]


def collect_all_config_paths(
    registry: Mapping[str, AgentDefinition],
    home: Path,
    cwd: Path,
) -> list[Path]:
    """Collect all config file paths for all registered agents plus installer lockfile."""
    all_paths: list[Path] = [installer_lockfile(home)]
    for agent in registry.values():
        all_paths.extend(collect_agent_config_paths(agent, home, cwd))
    seen: set[Path] = set()
    deduped: list[Path] = []
    for p in all_paths:
        if p not in seen:
            seen.add(p)
            deduped.append(p)
    return deduped


def _resolve_config_path(path: Path) -> str:
    """Resolve a config path while still treating symlink loops as errors.

    ``Path.resolve(strict=False)`` stopped reporting loops on Python 3.13: it
    returns the unresolved symlink instead of raising. Resolving strictly first
    keeps a loop an error on every supported version, then falls back to the
    non-strict form for paths that do not exist yet.
    """
    try:
        return str(path.resolve(strict=True))
    except FileNotFoundError:
        return str(path.resolve(strict=False))


def resolve_agent_controls(
    agent: AgentDefinition,
    home: Path,
    cwd: Path,
    config_inputs: Mapping[str, CapturedInput] | None = None,
) -> ResolvedAgentControls:
    """Resolve unified configuration controls for an agent from captured or live inputs."""
    disabled: set[str] = set()
    errors: list[str] = []
    notes: list[str] = []
    unsupported: list[str] = []
    claude_settings_map: dict[str, str | bool] | None = None
    claude_listing_budget: int | None = None
    claude_listing_max_desc: int | None = None
    claude_listing_uncertain = False
    codex_paths_map: dict[str, bool] | None = None
    opencode_rules_list: list[OpenCodePermissionRule] = []
    gemini_skills_disabled_all = False

    def get_input(path: Path) -> tuple[bytes | None, str | None]:
        path_str = str(path)
        if config_inputs is not None:
            ci = config_inputs.get(path_str)
            if ci is None:
                return None, "missing"
            return ci.data, ci.error
        try:
            if not path.is_file():
                return None, "missing"
            return path.read_bytes(), None
        except OSError:
            return None, "unreadable"

    plan = _agent_config_plan(agent, home, cwd)

    # 1. Claude
    if agent.id == "claude":
        claude_settings_map = {}
        raw_env_budget = os.environ.get(CLAUDE_LISTING_BUDGET_ENV)
        if raw_env_budget is not None and raw_env_budget.strip() != "":
            parsed_budget = _parse_positive_char_count(raw_env_budget)
            if parsed_budget is None:
                claude_listing_uncertain = True
            else:
                claude_listing_budget = parsed_budget
        for source in plan:
            config_path = source.path
            label = {
                "claude_user": "user",
                "claude_project": "project",
                "claude_local": "local",
            }[source.kind]
            raw_bytes, read_err = get_input(config_path)
            if read_err == "unreadable":
                errors.append(f"Unreadable {label} settings: {config_path}")
                notes.append(f"Settings file '{config_path}' could not be read.")
                claude_listing_uncertain = True
            elif raw_bytes is not None:
                parsed_map, dec_err = decode_claude_settings_with_status(raw_bytes)
                if dec_err:
                    errors.append(f"Malformed {label} settings: {config_path}")
                    notes.append(
                        f"Settings file '{config_path}' is malformed; "
                        f"configuration confidence is unknown."
                    )
                    claude_listing_uncertain = True
                claude_settings_map.update(parsed_map)
                policy = decode_claude_listing_policy(raw_bytes)
                if policy.error is not None or policy.char_budget_invalid:
                    claude_listing_uncertain = True
                elif policy.char_budget_seen and policy.char_budget is not None:
                    claude_listing_budget = policy.char_budget
                if policy.max_desc_chars_invalid:
                    claude_listing_uncertain = True
                elif policy.max_desc_chars_seen and policy.max_desc_chars is not None:
                    claude_listing_max_desc = policy.max_desc_chars

        for name, val in claude_settings_map.items():
            if val is False or val == "off":
                disabled.add(name)

    # 2. Codex
    elif agent.id == "codex":
        codex_paths_map = {}
        platform = sys.platform

        def add_codex_path(path: str) -> None:
            codex_paths_map[path] = False
            if platform != "win32":
                if path.endswith("/SKILL.md"):
                    codex_paths_map[os.path.dirname(path)] = False
                else:
                    codex_paths_map[os.path.join(path, "SKILL.md")] = False

        codex_p = plan[0].path
        c_bytes, c_err = get_input(codex_p)
        if c_err == "unreadable":
            errors.append(f"Unreadable codex config: {codex_p}")
            notes.append(f"Codex config at '{codex_p}' could not be read.")
        elif c_bytes is not None:
            raw_map, unsup, dec_err = decode_codex_config_with_status(c_bytes)
            unsupported.extend(unsup)
            if dec_err:
                errors.append(f"Malformed codex config: {codex_p}")
                notes.append(
                    f"Config file '{codex_p}' is malformed; configuration confidence is unknown."
                )
            for p_str, en in raw_map.items():
                if en is False:
                    qualified = (
                        PureWindowsPath(p_str).is_absolute()
                        if platform == "win32"
                        else os.path.isabs(p_str)
                    )
                    if not qualified:
                        unsupported.append("Relative path in Codex config is unsupported")
                        notes.append(
                            f"Relative path in Codex config is unsupported ('{codex_p}'); "
                            f"configuration confidence is unknown."
                        )
                        continue
                    norm = os.path.normpath(p_str)
                    add_codex_path(norm)
                    try:
                        add_codex_path(_resolve_config_path(Path(norm)))
                    except (OSError, RuntimeError, ValueError):
                        unsupported_msg = "Unresolvable path in Codex config is unsupported"
                        if unsupported_msg not in unsupported:
                            unsupported.append(unsupported_msg)
                        note_msg = (
                            f"Path in Codex config could not be resolved ('{codex_p}'); "
                            f"configuration confidence is unknown."
                        )
                        if note_msg not in notes:
                            notes.append(note_msg)
                    disabled.add(norm)

    # 3. OpenCode V2
    elif agent.id == "opencode":
        notes.append(OPENCODE_BOUNDED_DISCLOSURE_NOTE)
        for source in plan:
            config_path = source.path
            label = {
                "opencode_global": "global",
                "opencode_project": "project",
                "opencode_hidden": "directory",
            }[source.kind]
            raw_bytes, read_err = get_input(config_path)
            if read_err == "unreadable":
                errors.append(f"Unreadable OpenCode {label} config: {config_path}")
                notes.append(f"Config file '{config_path}' could not be read.")
            elif raw_bytes is not None:
                rules, unsup, dec_err = decode_opencode_permissions_with_status(raw_bytes)
                unsupported.extend(unsup)
                if dec_err:
                    errors.append(f"Malformed OpenCode {label} config: {config_path}")
                    notes.append(
                        f"Config file '{config_path}' is malformed; "
                        f"configuration confidence is unknown."
                    )
                opencode_rules_list.extend(rules)

        if unsupported:
            for u in unsupported:
                notes.append(f"Unsupported OpenCode configuration detected: {u}")

    # 4. Gemini CLI settings (user + workspace; union of skills.disabled,
    # workspace wins for skills.enabled; requires workspace trust in the CLI,
    # while static discovery assumes the workspace is trusted).
    elif agent.id == "gemini":
        gemini_enabled: bool | None = None
        for source in plan:
            config_path = source.path
            label = "user" if source.kind == "gemini_user" else "workspace"
            raw_bytes, read_err = get_input(config_path)
            if read_err == "unreadable":
                errors.append(f"Unreadable Gemini {label} settings: {config_path}")
                notes.append(f"Settings file '{config_path}' could not be read.")
            elif read_err == "missing":
                continue
            elif raw_bytes is not None:
                names, enabled, dec_err = decode_gemini_settings_with_status(raw_bytes)
                disabled.update(names)
                if enabled is not None:
                    gemini_enabled = enabled
                if dec_err:
                    errors.append(f"Malformed Gemini {label} settings: {config_path}")
                    notes.append(
                        f"Settings file '{config_path}' is malformed; "
                        f"configuration confidence is unknown."
                    )
        gemini_skills_disabled_all = gemini_enabled is False

    # 5. Standard agent.disabled_settings
    elif agent.disabled_settings:
        sett_p = plan[0].path
        d_bytes, d_err = get_input(sett_p)
        if d_err == "unreadable":
            errors.append(f"Unreadable settings: {sett_p}")
            notes.append(f"Settings file '{sett_p}' could not be read.")
        elif d_bytes is not None and agent.disabled_key:
            try:
                parsed = json.loads(d_bytes.decode("utf-8"))
                if isinstance(parsed, dict) and isinstance(parsed.get(agent.disabled_key), dict):
                    for k, v in parsed[agent.disabled_key].items():
                        if v is False or v == "off":
                            disabled.add(str(k))
            except (UnicodeDecodeError, ValueError):
                errors.append(f"Malformed settings: {sett_p}")
                notes.append(
                    f"Settings file '{sett_p}' is malformed; configuration confidence is unknown."
                )

    return ResolvedAgentControls(
        agent_id=agent.id,
        disabled_names=frozenset(disabled),
        claude_settings=MappingProxyType(claude_settings_map)
        if claude_settings_map is not None
        else None,
        codex_disabled_paths=MappingProxyType(codex_paths_map)
        if codex_paths_map is not None
        else None,
        opencode_rules=tuple(opencode_rules_list),
        gemini_skills_disabled_all=gemini_skills_disabled_all,
        unsupported_controls=tuple(unsupported),
        errors=tuple(errors),
        notes=tuple(notes),
        claude_listing_char_budget=claude_listing_budget,
        claude_listing_max_desc_chars=claude_listing_max_desc,
        claude_listing_uncertain=claude_listing_uncertain,
    )


# --- 6. Effective Invocation & Permission Controls -------------------------


@dataclass(frozen=True, slots=True)
class ResolvedCandidateControls:
    """Resolved invocation policy, permission effect, and override state for a candidate."""

    is_disabled: bool
    invocation: InvocationPolicy
    permission: PermissionEffect
    qualification: str | None = None


def resolve_candidate_controls(
    agent: AgentDefinition,
    entry: DiscoveredEntry,
    hit: RootHit | None,
    hit_names: set[str],
    *,
    controls: ResolvedAgentControls | None = None,
    claude_settings: dict[str, str | bool] | None = None,
    codex_disabled_paths: dict[str, bool] | None = None,
    opencode_permissions: dict[str, str] | None = None,
    captured_disabled_overrides: frozenset[str] | None = None,
) -> ResolvedCandidateControls:
    """Determine effective invocation, permission, and disabled state for a candidate hit."""
    entrypoint_path = hit.entrypoint_path if hit else entry.entrypoint_path
    canonical_path = entry.canonical_path if entry.canonical is not None else entrypoint_path

    # Construct unified controls if not provided
    if controls is None:
        disabled_names_set = set(captured_disabled_overrides or ())
        controls = ResolvedAgentControls(
            agent_id=agent.id,
            disabled_names=frozenset(disabled_names_set),
            claude_settings=MappingProxyType(claude_settings)
            if claude_settings is not None
            else None,
            codex_disabled_paths=MappingProxyType(codex_disabled_paths)
            if codex_disabled_paths is not None
            else None,
            opencode_rules=tuple(
                OpenCodePermissionRule(resource=k, effect=v)
                for k, v in (opencode_permissions or {}).items()
            ),
        )

    # Check explicit custom API disabled_overrides first
    overrides = captured_disabled_overrides
    if (
        overrides is None
        and controls is not None
        and controls.claude_settings is None
        and controls.disabled_names
    ):
        overrides = controls.disabled_names

    if overrides is not None and overrides:
        if bool(hit_names & overrides):
            return ResolvedCandidateControls(
                is_disabled=True,
                invocation=InvocationPolicy.NONE,
                permission=PermissionEffect.DENY,
                qualification="Disabled by agent configuration",
            )
        if entrypoint_path in overrides or (canonical_path and canonical_path in overrides):
            return ResolvedCandidateControls(
                is_disabled=True,
                invocation=InvocationPolicy.NONE,
                permission=PermissionEffect.DENY,
                qualification="Disabled by agent configuration path",
            )

    has_config_error = bool(controls.errors) or bool(controls.unsupported_controls)

    # 1. Claude
    if agent.id == "claude":
        alias = entrypoint_alias(entrypoint_path, hit.is_file if hit else entry.is_file)
        command_name = (
            entry.parse.frontmatter_name if entry.parse and entry.parse.frontmatter_name else alias
        )
        val = (
            controls.claude_settings.get(command_name)
            if controls.claude_settings is not None
            else None
        )

        if (
            val is False
            or val == "off"
            or (controls.claude_settings is None and command_name in controls.disabled_names)
        ):
            return ResolvedCandidateControls(
                is_disabled=True,
                invocation=InvocationPolicy.NONE,
                permission=PermissionEffect.DENY,
                qualification="Disabled by Claude settings",
            )

        inv = InvocationPolicy.ALL
        if val == "user-invocable-only":
            inv = InvocationPolicy.USER_ONLY
        elif val == "name-only":
            inv = InvocationPolicy.NAME_ONLY
        elif val is True or val == "on":
            inv = InvocationPolicy.ALL
        else:
            fm = (
                entry.parse.frontmatter
                if entry.parse and isinstance(entry.parse.frontmatter, dict)
                else {}
            )
            if fm.get("user-invocable") is False or fm.get("userInvocable") is False:
                inv = InvocationPolicy.MODEL_ONLY
            elif (
                fm.get("disable-model-invocation") is True
                or fm.get("disableModelInvocation") is True
            ):
                inv = InvocationPolicy.USER_ONLY

        perm = PermissionEffect.UNKNOWN if has_config_error else PermissionEffect.ALLOW
        return ResolvedCandidateControls(
            is_disabled=False,
            invocation=inv,
            permission=perm,
        )

    # 2. Codex
    if agent.id == "codex":
        if controls.is_codex_path_disabled(entrypoint_path, canonical_path):
            return ResolvedCandidateControls(
                is_disabled=True,
                invocation=InvocationPolicy.NONE,
                permission=PermissionEffect.DENY,
                qualification="Disabled via Codex [[skills.config]]",
            )
        fm = (
            entry.parse.frontmatter
            if entry.parse and isinstance(entry.parse.frontmatter, dict)
            else {}
        )
        inv = (
            InvocationPolicy.USER_ONLY
            if (
                fm.get("disable-model-invocation") is True
                or fm.get("disableModelInvocation") is True
            )
            else InvocationPolicy.ALL
        )
        perm = PermissionEffect.UNKNOWN if has_config_error else PermissionEffect.ALLOW
        return ResolvedCandidateControls(
            is_disabled=False,
            invocation=inv,
            permission=perm,
        )

    # 3. OpenCode V2
    if agent.id == "opencode":
        hit_id = entrypoint_alias(entrypoint_path, hit.is_file if hit else entry.is_file)
        eff = controls.evaluate_opencode_permission(hit_id)
        if eff is PermissionEffect.DENY:
            return ResolvedCandidateControls(
                is_disabled=True,
                invocation=InvocationPolicy.NONE,
                permission=PermissionEffect.DENY,
                qualification="Denied by OpenCode skill permission",
            )

        fm = (
            entry.parse.frontmatter
            if (entry.parse is not None and isinstance(entry.parse.frontmatter, dict))
            else {}
        )
        raw_meta = fm.get("metadata") if isinstance(fm, dict) else None
        meta = raw_meta if isinstance(raw_meta, dict) else {}
        autoinvoke = meta.get("opencode/autoinvoke")
        if autoinvoke is None:
            autoinvoke = meta.get("autoinvoke")
        if autoinvoke is None:
            autoinvoke = fm.get("autoinvoke")

        has_desc = bool(entry.parse and entry.parse.description)
        if not has_desc:
            # Missing description precludes model advertisement even if autoinvoke is true
            inv = InvocationPolicy.USER_ONLY
        elif autoinvoke is True:
            # Metadata autoinvoke boolean true outranks disable-model-invocation
            # only when description exists
            inv = InvocationPolicy.ALL
        elif autoinvoke is False:
            inv = InvocationPolicy.USER_ONLY
        elif autoinvoke is not None and not isinstance(autoinvoke, bool):
            inv = InvocationPolicy.UNKNOWN
        elif fm.get("disable-model-invocation") is True or fm.get("disableModelInvocation") is True:
            inv = InvocationPolicy.USER_ONLY
        else:
            inv = InvocationPolicy.ALL

        perm = PermissionEffect.UNKNOWN if has_config_error else eff
        return ResolvedCandidateControls(
            is_disabled=False,
            invocation=inv,
            permission=perm,
        )

    # 4. Gemini CLI
    if agent.id == "gemini":
        lowered_disabled = {name.lower() for name in controls.disabled_names}
        if controls.gemini_skills_disabled_all or any(
            name.lower() in lowered_disabled for name in hit_names
        ):
            return ResolvedCandidateControls(
                is_disabled=True,
                invocation=InvocationPolicy.NONE,
                permission=PermissionEffect.DENY,
                qualification="Disabled by Gemini settings",
            )
        perm = PermissionEffect.UNKNOWN if has_config_error else PermissionEffect.ALLOW
        return ResolvedCandidateControls(
            is_disabled=False,
            invocation=InvocationPolicy.ALL,
            permission=perm,
        )

    # 5. OMP
    if agent.id == "omp":
        fm = (
            entry.parse.frontmatter
            if entry.parse and isinstance(entry.parse.frontmatter, dict)
            else {}
        )
        if fm.get("enabled") is False or bool(hit_names & controls.disabled_names):
            return ResolvedCandidateControls(
                is_disabled=True,
                invocation=InvocationPolicy.NONE,
                permission=PermissionEffect.DENY,
                qualification="Disabled via frontmatter enabled: false",
            )
        inv = InvocationPolicy.ALL
        if (
            fm.get("hide") is True
            or fm.get("disable-model-invocation") is True
            or fm.get("disableModelInvocation") is True
        ):
            inv = InvocationPolicy.USER_ONLY
        perm = PermissionEffect.UNKNOWN if has_config_error else PermissionEffect.ALLOW
        return ResolvedCandidateControls(
            is_disabled=False,
            invocation=inv,
            permission=perm,
        )

    # Other agents
    if bool(hit_names & controls.disabled_names):
        return ResolvedCandidateControls(
            is_disabled=True,
            invocation=InvocationPolicy.NONE,
            permission=PermissionEffect.DENY,
        )
    fm = (
        entry.parse.frontmatter if entry.parse and isinstance(entry.parse.frontmatter, dict) else {}
    )
    inv = (
        InvocationPolicy.USER_ONLY
        if (fm.get("disable-model-invocation") is True or fm.get("disableModelInvocation") is True)
        else InvocationPolicy.ALL
    )
    perm = PermissionEffect.UNKNOWN if has_config_error else PermissionEffect.ALLOW
    return ResolvedCandidateControls(
        is_disabled=False,
        invocation=inv,
        permission=perm,
    )
