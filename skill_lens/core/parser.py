"""Frontmatter parsing, identity extraction and symlink canonicalization.

This module is intentionally free of any agent-specific precedence logic --
that is the resolver's job (Phase 2). Here we only answer two questions:

1. *What does this skill document say about itself?*  (parsing + identity)
2. *What real thing does this entrypoint point at?*     (canonicalization)
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

import yaml

from skill_lens.core.oscompat import is_link, is_link_stat, link_cycle_key, strip_extended_prefix
from skill_lens.models.enums import ParseStatus
from skill_lens.models.parsing import (
    ERR_DANGLING_SYMLINK,
    ERR_MALFORMED_YAML,
    ERR_MISSING_DESCRIPTION,
    ERR_MISSING_FRONTMATTER,
    ERR_PERMISSION_DENIED,
    ERR_SYMLINK_CYCLE,
    ERR_UNDECODABLE_TEXT,
    CanonicalResult,
    CanonicalStatus,
    ParseResult,
)

FRONTMATTER_DELIM = "---"
_SKILL_FILENAMES = ("SKILL.md", "skill.md")
_YAML_PARSE_ERRORS = (yaml.YAMLError, ValueError, RecursionError, OverflowError)


class _TextReader(Protocol):
    """Minimal readable text stream accepted by :func:`yaml.safe_load`."""

    def read(self, size: int | None = -1) -> str: ...


class DocumentTooLarge(Exception):
    """A bounded read found more bytes than the caller allowed.

    Deliberately not an ``OSError``: callers that map filesystem refusals to an
    ``UNREADABLE`` parse result must not turn a deliberate size bound into a
    silent, successful-looking read. The search budget treats it as a refusal.
    """

    def __init__(self, path: Path, limit_bytes: int) -> None:
        self.path = path
        self.limit_bytes = limit_bytes
        super().__init__(f"'{path}' is larger than the {limit_bytes}-byte read limit")


# --- Discovery -------------------------------------------------------------


def find_skill_document(entrypoint: Path) -> Path | None:
    """Locate the markdown document for an entrypoint.

    Supports both directory skills (``name/SKILL.md``) and Antigravity's
    standalone file skills (``name.md``). Returns ``None`` when neither exists.

    The filesystem probes are guarded: on Python < 3.14 ``is_file()`` on a path
    inside a directory the OS refuses to open raises ``PermissionError``
    (newer versions return ``False``). Swallowing it here makes the answer
    version-independent; the caller still classifies such an entrypoint as
    ``UNREADABLE`` through :func:`is_unreadable_directory`, so a blocked skill
    is reported rather than dropped or allowed to crash the walk.
    """
    try:
        if entrypoint.is_dir():
            for filename in _SKILL_FILENAMES:
                candidate = entrypoint / filename
                if candidate.is_file():
                    return candidate
            return None
        if entrypoint.is_file() and entrypoint.suffix.lower() == ".md":
            return entrypoint
    except OSError:
        return None
    return None


def split_frontmatter(text: str) -> tuple[str | None, str]:
    """Split a document into ``(frontmatter_text, body)``.

    ``frontmatter_text`` is ``None`` when the document does not open with a
    ``---`` fence, or when the closing fence is missing. A leading UTF-8 BOM
    is tolerated.
    """
    stripped = text.lstrip("\ufeff")
    if not stripped.startswith(FRONTMATTER_DELIM):
        return None, stripped

    lines = stripped.splitlines()
    # The first line must be exactly the delimiter (allow trailing whitespace).
    if lines[0].strip() != FRONTMATTER_DELIM:
        return None, stripped

    for index in range(1, len(lines)):
        if lines[index].strip() == FRONTMATTER_DELIM:
            frontmatter = "\n".join(lines[1:index])
            body = "\n".join(lines[index + 1 :])
            if body and not body.endswith("\n"):
                body += "\n"
            return frontmatter, body
    return None, stripped


def _coerce_description(value: object) -> str | None:
    """Normalise a description value into a non-empty string, or ``None``."""
    if isinstance(value, str):
        cleaned = value.strip()
        return cleaned or None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return None


def _document_identity(path: Path | str) -> str:
    """Extract skill directory name or standalone stem according to filename rules."""
    p = Path(path) if isinstance(path, str) else path
    return p.parent.name if p.name.lower() in _SKILL_FILENAMES else p.stem


def _parse_skill_text(raw: str, *, source_path: str) -> ParseResult:
    """Shared decoded-text parser so both byte and live paths use the same validation."""
    directory_name = _document_identity(source_path)

    # Universal-newline normalization: convert CRLF and lone CR to LF
    text = raw.replace("\r\n", "\n").replace("\r", "\n")

    frontmatter_text, body = split_frontmatter(text)
    if frontmatter_text is None:
        return ParseResult(
            status=ParseStatus.MALFORMED_YAML,
            directory_name=directory_name,
            body=body,
            source_path=source_path,
            errors=(ERR_MISSING_FRONTMATTER,),
        )

    try:
        loaded = yaml.safe_load(frontmatter_text)
    except _YAML_PARSE_ERRORS:
        return ParseResult(
            status=ParseStatus.MALFORMED_YAML,
            directory_name=directory_name,
            body=body,
            source_path=source_path,
            errors=(ERR_MALFORMED_YAML,),
        )

    if not isinstance(loaded, dict):
        return ParseResult(
            status=ParseStatus.MALFORMED_YAML,
            directory_name=directory_name,
            body=body,
            source_path=source_path,
            errors=(ERR_MALFORMED_YAML,),
        )

    frontmatter = {str(key): value for key, value in loaded.items()}
    # Parsed name is optional: unquoted YAML booleans are not names. Leaving
    # it unset lets each agent's identity rule fall back to the alias of the
    # shortcut, directory or file that reached this skill; quoted text stays.
    name_value = loaded.get("name")
    frontmatter_name = (
        str(name_value).strip()
        if isinstance(name_value, (str, int, float)) and not isinstance(name_value, bool)
        else None
    )
    if not frontmatter_name:
        frontmatter_name = None

    description = _coerce_description(loaded.get("description"))
    if description is None:
        return ParseResult(
            status=ParseStatus.MISSING_DESCRIPTION,
            directory_name=directory_name,
            body=body,
            frontmatter_name=frontmatter_name,
            source_path=source_path,
            errors=(ERR_MISSING_DESCRIPTION,),
            frontmatter=frontmatter,
        )

    return ParseResult(
        status=ParseStatus.VALID,
        directory_name=directory_name,
        body=body,
        frontmatter_name=frontmatter_name,
        description=description,
        source_path=source_path,
        frontmatter=frontmatter,
    )


def _read_document_text(
    path: Path, max_bytes: int | None, count_bytes: Callable[[int], None] | None
) -> str:
    """Read a skill document, optionally refusing to read more than ``max_bytes``.

    The bounded path first checks the open file's size and then reads in chunks,
    so a short document does not allocate a buffer as large as its limit. It
    still reads at most ``max_bytes + 1`` bytes, so a file that grew after the
    size check cannot turn into an unbounded read. Binary mode plus the shared
    parser's own newline normalisation keeps CRLF/LF results identical to
    ``Path.read_text``.
    """
    if max_bytes is None:
        return path.read_text(encoding="utf-8")
    with path.open("rb") as handle:
        try:
            size = os.fstat(handle.fileno()).st_size
        except OSError:
            size = None
        if size is not None and size > max_bytes:
            raise DocumentTooLarge(path, max_bytes)
        data = bytearray()
        remaining = max_bytes + 1
        while remaining > 0:
            chunk = handle.read(min(64 * 1024, remaining))
            if not chunk:
                break
            data.extend(chunk)
            remaining -= len(chunk)
    if len(data) > max_bytes:
        raise DocumentTooLarge(path, max_bytes)
    if count_bytes is not None:
        count_bytes(len(data))
    return data.decode("utf-8")


def frontmatter_has_description(frontmatter_text: str | _TextReader) -> bool:
    """True when frontmatter is a mapping with a usable ``description``.

    Used by bounded standalone qualification to decide from a document prefix,
    without needing to parse a potentially huge body. It accepts text or a
    readable text stream so capture can feed a header without retaining it in
    full. The rules use ``yaml.safe_load`` and match :func:`_parse_skill_text`
    exactly, including empty/whitespace descriptions, aliases, merge keys and
    constructor failures such as unknown tags.
    """
    try:
        loaded = yaml.safe_load(frontmatter_text)
    except _YAML_PARSE_ERRORS:
        return False
    if not isinstance(loaded, dict):
        return False
    return _coerce_description(loaded.get("description")) is not None


def parse_skill_document(
    path: Path,
    *,
    max_document_bytes: int | None = None,
    count_bytes: Callable[[int], None] | None = None,
) -> ParseResult:
    """Parse one skill document into a :class:`ParseResult`.

    Never raises for filesystem or decoding failures: those become
    ``UNREADABLE`` results so a single bad file can never abort a scan. A
    bounded read that exceeds ``max_document_bytes`` raises
    :class:`DocumentTooLarge`, because the caller asked for a hard size bound.
    After a successful bounded read, ``count_bytes`` receives the raw size.
    """
    directory_name = _document_identity(path)

    try:
        raw = _read_document_text(path, max_document_bytes, count_bytes)
    except UnicodeDecodeError:
        return ParseResult(
            status=ParseStatus.UNREADABLE,
            directory_name=directory_name,
            body="",
            source_path=str(path),
            errors=(ERR_UNDECODABLE_TEXT,),
        )
    except OSError:
        return ParseResult(
            status=ParseStatus.UNREADABLE,
            directory_name=directory_name,
            body="",
            source_path=str(path),
            errors=(ERR_PERMISSION_DENIED,),
        )

    return _parse_skill_text(raw, source_path=str(path))


def parse_skill_bytes(data: bytes, *, source_path: str) -> ParseResult:
    """Parse captured document bytes into a :class:`ParseResult`.

    Matches parse_skill_document behavior: universal newlines (CRLF and lone CR
    become LF), BOM handling, YAML validation and metadata coercion. Undecodable
    bytes produce an UNREADABLE result with ERR_UNDECODABLE_TEXT.
    """
    directory_name = _document_identity(source_path)

    try:
        raw = data.decode("utf-8")
    except UnicodeDecodeError:
        return ParseResult(
            status=ParseStatus.UNREADABLE,
            directory_name=directory_name,
            body="",
            source_path=source_path,
            errors=(ERR_UNDECODABLE_TEXT,),
        )

    return _parse_skill_text(raw, source_path=source_path)


def parse_skill(
    entrypoint: Path,
    *,
    max_document_bytes: int | None = None,
    count_bytes: Callable[[int], None] | None = None,
) -> ParseResult | None:
    """Discover and parse the document behind ``entrypoint``.

    Returns ``None`` when the entrypoint holds no skill document at all. A
    directory that exists but cannot be listed (e.g. blocked by macOS TCC) is
    reported as ``UNREADABLE`` rather than silently dropped. When
    ``max_document_bytes`` is set, the document read is hard-bounded; a larger
    file raises :class:`DocumentTooLarge` instead of being read in full.
    """
    document = find_skill_document(entrypoint)
    if document is None:
        if is_unreadable_directory(entrypoint):
            return ParseResult(
                status=ParseStatus.UNREADABLE,
                directory_name=entrypoint.name,
                body="",
                source_path=str(entrypoint),
                errors=(ERR_PERMISSION_DENIED,),
            )
        return None
    return parse_skill_document(
        document, max_document_bytes=max_document_bytes, count_bytes=count_bytes
    )


def is_unreadable_directory(path: Path) -> bool:
    """True when ``path`` is a directory that cannot be listed.

    Used to record permission-blocked roots (macOS TCC) as ``unreadable``
    instead of failing the whole walk.
    """
    if not path.is_dir():
        return False
    try:
        os.listdir(path)
    except OSError:
        return True
    return False


# --- Symlink canonicalization ---------------------------------------------


def _physical(path: Path) -> str:
    """The fully resolved physical path, normalized.

    A symlink farm commonly uses *relative* targets
    (``~/.pi/agent/skills/../.agents/skills/x``), so the walked path still
    contains ``..`` segments. Without normalization every agent's link into the
    same shared library yields a different string, and the library stops being
    reported as one canonical skill with N entrypoints. ``realpath`` also
    resolves any remaining symlinked parent directories.
    """
    return os.path.realpath(str(path))


def canonicalize(entrypoint: Path) -> CanonicalResult:
    """Follow ``entrypoint`` to its real target, guarding against cycles.

    Only **symlink** nodes are tracked (via ``lstat``), so a legitimate chain
    that ends at a real directory reports ``OK`` while a circular chain of
    links is caught and reported as ``CYCLE`` instead of hanging. Broken links
    report ``BROKEN``; permission failures report ``UNREADABLE``.
    """
    path = Path(entrypoint)
    is_symlink = is_link(path)
    visited: set[tuple[int, int] | tuple[int, int, str]] = set()

    for _ in range(64):  # hard stop; real chains are far shorter
        try:
            link_stat = path.lstat()
        except FileNotFoundError:
            return CanonicalResult(
                status=CanonicalStatus.BROKEN,
                entrypoint_path=str(entrypoint),
                resolved_path=None,
                is_symlink=is_symlink,
                error=ERR_DANGLING_SYMLINK,
            )
        except OSError:
            return CanonicalResult(
                status=CanonicalStatus.UNREADABLE,
                entrypoint_path=str(entrypoint),
                resolved_path=None,
                is_symlink=is_symlink,
                error=ERR_PERMISSION_DENIED,
            )

        if not is_link_stat(link_stat):
            return CanonicalResult(
                status=CanonicalStatus.OK,
                entrypoint_path=str(entrypoint),
                resolved_path=_physical(path),
                is_symlink=is_symlink,
            )

        key = link_cycle_key(link_stat, path)
        if key in visited:
            return CanonicalResult(
                status=CanonicalStatus.CYCLE,
                entrypoint_path=str(entrypoint),
                resolved_path=None,
                is_symlink=is_symlink,
                error=ERR_SYMLINK_CYCLE,
            )
        visited.add(key)

        try:
            target = strip_extended_prefix(os.readlink(path))
        except OSError:
            return CanonicalResult(
                status=CanonicalStatus.UNREADABLE,
                entrypoint_path=str(entrypoint),
                resolved_path=None,
                is_symlink=True,
                error=ERR_PERMISSION_DENIED,
            )
        path = Path(target) if os.path.isabs(target) else path.parent / target

    return CanonicalResult(
        status=CanonicalStatus.CYCLE,
        entrypoint_path=str(entrypoint),
        resolved_path=None,
        is_symlink=is_symlink,
        error=ERR_SYMLINK_CYCLE,
    )
