"""Filesystem discovery: find skill entrypoints and tag how agents reach them.

Discovery is deliberately **agent-agnostic**. It scans every root of every
known agent and records, per entrypoint, which ``(agent, root)`` pairs reach
it. The resolver then decides, per agent, what is searched vs unsearched.

This split is what lets ``why`` explain an ``UNSEARCHED`` copy: the copy is
found because some *other* agent looks there, then marked as outside this
agent's search rules.
"""

from __future__ import annotations

import codecs
import os
import stat
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from skill_lens.core import paths
from skill_lens.core.advisory import runnable_file_paths
from skill_lens.core.cancellation import check_cancelled
from skill_lens.core.hasher import (
    IncompleteTreeError,
    PayloadLimitExceeded,
    hash_path,
    hash_path_bounded,
    iter_files,
)
from skill_lens.core.oscompat import expand_user, is_link, system_root_folder, walk
from skill_lens.core.parser import (
    FRONTMATTER_DELIM,
    DocumentTooLarge,
    canonicalize,
    find_skill_document,
    frontmatter_has_description,
    parse_skill,
    parse_skill_bytes,
    split_frontmatter,
)
from skill_lens.models.enums import EntryFormat, ParseStatus, RootBase, Scope
from skill_lens.models.parsing import (
    ERR_DANGLING_SYMLINK,
    ERR_PERMISSION_DENIED,
    ERR_SYMLINK_CYCLE,
    CanonicalResult,
    CanonicalStatus,
    ParseResult,
)
from skill_lens.registry.loader import AgentDefinition, AgentRoot, load_registry

MAX_WALK_DEPTH = 4
MAX_OPENCODE_WALK_DEPTH = 32
MAX_PI_WALK_DEPTH = 16

#: How much of an incidental standalone Markdown file discovery may read to decide
#: whether it is a skill. The frontmatter and description sit at the top, so this
#: is far more than a qualification check needs; the point is that a multi-megabyte
#: README can never be read in full just to be skipped.
MAX_STANDALONE_QUALIFICATION_BYTES = 1024 * 1024
_QUALIFICATION_ERRORS = (OSError, UnicodeDecodeError, ValueError, RecursionError, OverflowError)

_MIB = 1024 * 1024

_LINE_BREAK_CHARS = "\n\r\v\f\x1c\x1d\x1e\x85\u2028\u2029"
_LINE_BREAK_TRANSLATION = str.maketrans(
    {ord(char): "\n" for char in "\n\v\f\x1c\x1d\x1e\x85\u2028\u2029"}
)
_WHITESPACE_RUN_LIMIT = 1024


class _QualificationRejected(Exception):
    """A bounded frontmatter probe proved the document does not qualify."""


class _FrontmatterFenceScanner:
    """Locate the closing frontmatter fence with bounded memory.

    Matches :func:`parser.split_frontmatter` line splitting and fence stripping:
    all leading BOMs are skipped, every ``str.splitlines`` boundary ends a line,
    and a closing fence counts only after its complete line (including at EOF)
    is exactly ``---`` around surrounding whitespace. It reads the rest of the
    file only to validate UTF-8, never retaining the header or body.
    """

    def __init__(self, handle: Any, cancelled: Callable[[], bool] | None = None) -> None:
        self._handle = handle
        self._cancelled = cancelled
        self._decoder = codecs.getincrementaldecoder("utf-8")()
        self._first_raw = True
        self._pending_cr = False
        self._stage = "bom"
        self._first_dashes = 0
        self._first_only_ws = True
        self._line_index = 0
        self._line_mode = "lead"
        self._fence_line_index: int | None = None

    def scan(self) -> int:
        while True:
            check_cancelled(self._cancelled)
            chunk = self._handle.read(4096 if self._first_raw else 64 * 1024)
            if not chunk:
                if self._pending_cr:
                    self._pending_cr = False
                    if self._stage != "closed":
                        self._feed("\n")
                try:
                    tail = self._decoder.decode(b"", final=True)
                except UnicodeDecodeError as err:
                    raise _QualificationRejected from err
                if tail and self._stage != "closed":
                    self._feed(self._translate(tail))
                if self._stage != "closed":
                    self._finish_eof()
                if self._fence_line_index is None:
                    raise _QualificationRejected
                return self._fence_line_index
            self._first_raw = False
            try:
                text = self._decoder.decode(chunk)
            except UnicodeDecodeError as err:
                raise _QualificationRejected from err
            if self._stage == "closed":
                continue
            if text:
                self._feed(self._translate(text))

    def _translate(self, text: str) -> str:
        prefix = ""
        if self._pending_cr:
            prefix = "\n"
            self._pending_cr = False
            if text.startswith("\n"):
                text = text[1:]
        if text.endswith("\r"):
            text = text[:-1]
            self._pending_cr = True
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        return prefix + text.translate(_LINE_BREAK_TRANSLATION)

    def _feed(self, text: str) -> None:
        index = 0
        length = len(text)
        while index < length and self._stage != "closed":
            if self._stage == "bom":
                while index < length and text[index] == "\ufeff":
                    index += 1
                if index >= length:
                    return
                self._stage = "first"
            elif self._stage == "first":
                char = text[index]
                if char == "\n":
                    if self._first_dashes != 3 or not self._first_only_ws:
                        raise _QualificationRejected
                    self._stage = "header"
                    self._line_index = 1
                    self._line_mode = "lead"
                    index += 1
                else:
                    if self._first_dashes < 3:
                        if char != "-":
                            raise _QualificationRejected
                        self._first_dashes += 1
                    elif not char.isspace():
                        raise _QualificationRejected
                    index += 1
            else:
                index = self._feed_header(text, index)

    def _feed_header(self, text: str, index: int) -> int:
        length = len(text)
        while index < length:
            mode = self._line_mode
            if mode == "content":
                newline = text.find("\n", index)
                if newline == -1:
                    return length
                self._line_index += 1
                self._line_mode = "lead"
                index = newline + 1
                continue
            char = text[index]
            if char == "\n":
                if mode in ("d3", "after3"):
                    self._fence_line_index = self._line_index
                    self._stage = "closed"
                    return index + 1
                self._line_index += 1
                self._line_mode = "lead"
                index += 1
                continue
            if char == "-" and mode == "lead":
                self._line_mode = "d1"
            elif char == "-" and mode == "d1":
                self._line_mode = "d2"
            elif char == "-" and mode == "d2":
                self._line_mode = "d3"
            elif char.isspace() and mode == "lead":
                pass
            elif char.isspace() and mode == "d3":
                self._line_mode = "after3"
            elif char.isspace() and mode == "after3":
                pass
            else:
                self._line_mode = "content"
            index += 1
        return index

    def _finish_eof(self) -> None:
        if self._stage != "header":
            raise _QualificationRejected
        if self._line_mode in ("d3", "after3"):
            self._fence_line_index = self._line_index
            self._stage = "closed"
            return
        raise _QualificationRejected


class _HeaderReplayStream:
    """Replay the exact header lines before the closing fence to YAML.

    The scanner has already validated the whole file's UTF-8 and located the
    fence line. This stream reproduces ``"\n".join(lines[1:index])`` from
    :func:`parser.split_frontmatter`, preserving all header whitespace exactly.
    """

    def __init__(
        self,
        handle: Any,
        fence_line_index: int,
        cancelled: Callable[[], bool] | None = None,
    ) -> None:
        self._handle = handle
        self._cancelled = cancelled
        self._decoder = codecs.getincrementaldecoder("utf-8")()
        self._first_raw = True
        self._pending_cr = False
        self._fence_line_index = fence_line_index
        self._stage = "bom"
        self._line_index = 1
        self._out: list[str] = []
        self._done = fence_line_index <= 1

    def read(self, size: int | None = -1) -> str:
        check_cancelled(self._cancelled)
        while not self._out and not self._done:
            self._pull_chunk()
        if not self._out:
            return ""
        data = "".join(self._out)
        self._out.clear()
        if size is None or size < 0 or len(data) <= size:
            return data
        self._out.append(data[size:])
        return data[:size]

    def _pull_chunk(self) -> None:
        check_cancelled(self._cancelled)
        chunk = self._handle.read(4096 if self._first_raw else 64 * 1024)
        if not chunk:
            if self._pending_cr:
                self._pending_cr = False
                self._feed("\n")
            try:
                tail = self._decoder.decode(b"", final=True)
            except UnicodeDecodeError as err:
                raise _QualificationRejected from err
            if tail:
                self._feed(self._translate(tail))
            self._done = True
            return
        self._first_raw = False
        try:
            text = self._decoder.decode(chunk)
        except UnicodeDecodeError as err:
            raise _QualificationRejected from err
        if text:
            self._feed(self._translate(text))

    def _translate(self, text: str) -> str:
        prefix = ""
        if self._pending_cr:
            prefix = "\n"
            self._pending_cr = False
            if text.startswith("\n"):
                text = text[1:]
        if text.endswith("\r"):
            text = text[:-1]
            self._pending_cr = True
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        return prefix + text.translate(_LINE_BREAK_TRANSLATION)

    def _feed(self, text: str) -> None:
        if self._done:
            return
        index = 0
        length = len(text)
        if self._stage == "bom":
            while index < length and text[index] == "\ufeff":
                index += 1
            if index >= length:
                return
            self._stage = "first"
        if self._stage == "first":
            newline = text.find("\n", index)
            if newline == -1:
                return
            self._stage = "lines"
            self._line_index = 1
            index = newline + 1
        while index < length and not self._done:
            newline = text.find("\n", index)
            if newline == -1:
                chunk = text[index:]
                if chunk:
                    self._out.append(chunk)
                return
            chunk = text[index:newline]
            if chunk:
                self._out.append(chunk)
            if self._line_index < self._fence_line_index - 1:
                self._out.append("\n")
            self._line_index += 1
            if self._line_index >= self._fence_line_index:
                self._done = True
                return
            index = newline + 1


def _complete_lines_text(text: str) -> str:
    """Keep only complete lines from a bounded prefix (including EOF lines later)."""
    if not text or text[-1] in _LINE_BREAK_CHARS:
        return text
    last_break = max(text.rfind(char) for char in _LINE_BREAK_CHARS)
    return text[: last_break + 1] if last_break >= 0 else ""


class SearchRefused(Exception):
    """Base for a deliberate, reported refusal before search results are built."""

    def __init__(self, message: str) -> None:
        super().__init__(message)


class SkillPayloadTooLarge(SearchRefused):
    """A search inventory exceeds its payload budget before any skill text was read.

    Raised only by the budgeted discovery path used by ``skill-lens search``.
    ``scan``, ``why``, ``compare`` and the TUI do not pass a budget and keep their
    existing behaviour.
    """

    def __init__(self, *, total_bytes: int, limit_bytes: int) -> None:
        self.total_bytes = total_bytes
        self.limit_bytes = limit_bytes
        super().__init__(
            f"Search refused: this home holds {_format_bytes(total_bytes)} "
            f"({total_bytes} bytes) of skill payload, above the "
            f"{_format_bytes(limit_bytes)} ({limit_bytes} bytes) search limit. "
            "Raise the limit with --max-payload-bytes <bytes>, or set "
            "--max-payload-bytes 0 to disable it. Nothing was searched."
        )


class StandaloneQualificationTooLarge(SearchRefused):
    """A bounded qualification read could not tell whether a file is a skill.

    The file opens a frontmatter fence, but the closing fence is beyond the
    qualification prefix. Treating it as a skill would promote incidental
    Markdown; dropping it silently would hide a possible valid skill. Report the
    deliberate bound instead.
    """

    def __init__(self, path: Path, limit_bytes: int) -> None:
        self.path = path
        self.limit_bytes = limit_bytes
        super().__init__(
            f"Search refused: cannot qualify {str(path)!r} because its frontmatter is "
            f"larger than the {_format_bytes(limit_bytes)} ({limit_bytes} bytes) "
            "qualification limit. Nothing was searched."
        )


def _format_bytes(count: int) -> str:
    """Short human-readable size, matching the snapshot budget's wording."""
    if count >= _MIB:
        return f"{count / _MIB:.1f} MiB"
    if count >= 1024:
        return f"{count / 1024:.1f} KiB"
    return f"{count} B"


#: Most specific scope first. Used for stable ordering of scan rows and of
#: Variant A / B labels, so both commands agree on what "first" means.
SCOPE_SPECIFICITY = {
    Scope.PROJECT: 0,
    Scope.USER: 1,
    Scope.SYSTEM: 2,
    Scope.PLUGIN: 3,
}

#: Variant labels, in the order they are handed out. Copies beyond this many
#: are left unlabelled rather than given an invented letter.
VARIANT_LABELS = ("A", "B", "C", "D", "E", "F")


def entry_scope(entry: DiscoveredEntry) -> Scope:
    """The most project-specific scope any reaching root assigns to ``entry``.

    Deliberately a property of the *entry*, not of the agent asking about it:
    a library reachable both as a project root and as a user root has one
    inventory scope, and every consumer must agree on it.
    """
    scopes = {hit.scope for hit in entry.hits}
    for scope in (Scope.PROJECT, Scope.SYSTEM, Scope.PLUGIN, Scope.USER):
        if scope in scopes:
            return scope
    return Scope.USER


def variant_labels(items: Iterable[tuple[str, str, str | None, Scope, int]]) -> dict[str, str]:
    """Label same-named copies whose bytes differ as Variant A / B / ...

    **One rule, one set of inputs, used by both ``why`` and ``scan``.** Two
    earlier attempts were wrong in different ways: first the two commands
    ordered differently (scope vs an agent's rank), then they shared the
    ordering but still disagreed because they passed *different scopes* in --
    ``scan`` reported the most project-specific scope any root assigns, while
    ``why`` passed the scope of the one root the requested agent uses. The
    scope must come from :func:`entry_scope` on both sides, because it has to
    be a property of the entry rather than of whoever is asking.

    Ordering is by scope specificity (project before user), then discovery
    order. At most :data:`VARIANT_LABELS` copies are labelled; further copies
    are left unlabelled rather than given an invented letter.

    ``items`` are ``(name, key, content_hash, scope, position)`` tuples for one
    skill name, where ``key`` identifies the copy (its canonical path) and
    ``position`` is its stable index in discovery order.

    Copies with identical content hashes are the same bytes, not variants, and
    share one label. Copies that failed validation have no comparable content
    and are left unlabelled.
    """
    by_hash: dict[str | None, list[tuple[str, str, Scope, int]]] = {}
    for name, key, content_hash, scope, position in items:
        by_hash.setdefault(content_hash, []).append((name, key, scope, position))

    ordered = sorted(
        by_hash.values(),
        key=lambda group: (
            min(SCOPE_SPECIFICITY.get(scope, 9) for _n, _k, scope, _p in group),
            min(position for _n, _k, _s, position in group),
        ),
    )
    labels: dict[str, str] = {}
    for position, group in enumerate(ordered):
        if position >= len(VARIANT_LABELS):
            break
        for _name, key, _scope, _position in group:
            labels[key] = VARIANT_LABELS[position]
    return labels


def canonical_key(entry: DiscoveredEntry) -> str:
    """The key that identifies one copy: its canonical target, or its own path.

    A copy with no resolvable target (a dangling symlink, a cycle) is keyed by
    its entrypoint so it can never collapse onto a real skill.
    """
    return entry.canonical_path or entry.entrypoint_path


def labels_for_entries(
    entries: Iterable[DiscoveredEntry], *, group_name: str | None = None
) -> dict[str, str]:
    """Variant labels for a set of entries, keyed by :func:`canonical_key`.

    This is the one place the label inputs are assembled, so ``scan``, ``why``
    and ``diff`` cannot drift apart the way they did in finding F-16. The rules
    it encodes, all of them deliberate:

    * only *valid* copies that have a content hash are labelled -- a copy that
      failed validation has no comparable content and gets no letter;
    * the scope is always :func:`entry_scope`'s, because a copy's label must be
      a property of the copy and not of whichever command is asking;
    * ``position`` is the entry's index in the order given, which is what breaks
      ties between two copies of equal scope specificity.

    By default entries are grouped by their stored inventory name, which keeps
    ``scan`` and its consumers unchanged. Passing ``group_name`` puts every
    supplied entry in one group for a single query instead: ``diff`` and
    ``why`` can match copies whose stored names differ through a shared
    frontmatter name or entrypoint alias and still label them A, B, ... together.
    """
    by_name: dict[str, list[tuple[str, str, str | None, Scope, int]]] = {}
    for position, entry in enumerate(entries):
        if entry.parse_status != ParseStatus.VALID.value or entry.content_hash is None:
            continue
        grouping = group_name if group_name is not None else entry.name
        by_name.setdefault(grouping, []).append(
            (grouping, canonical_key(entry), entry.content_hash, entry_scope(entry), position)
        )
    labels: dict[str, str] = {}
    for items in by_name.values():
        labels.update(variant_labels(items))
    return labels


@dataclass(frozen=True, slots=True)
class UnreadableRoot:
    """A search root that could not be read (e.g. TCC / PermissionError)."""

    agent_id: str
    root_id: str
    path: str
    detail: str
    display_path: str = ""


@dataclass(frozen=True, slots=True)
class RootHit:
    """Evidence that a single agent root reached this entrypoint.

    Carries the root's precedence rank and rule id so the resolver never has to
    guess where a copy came from. Carries the entrypoint path *this* root saw,
    which is what lets a symlink farm report genuine entrypoint counts while
    retaining the one canonical library.

    Note on ``is_file``: a root can discover a standalone ``.md`` file or a
    directory skill. When a symlink points to a file, the file rule id
    belongs to the hit -- not to the merged entry.
    """

    agent_id: str
    root_id: str
    rank: int
    rule_id: str
    evidence: str
    scope: Scope
    nested: bool = False
    file_rule_id: str | None = None
    nested_rule_id: str | None = None
    specificity: int = 0
    entrypoint_path: str = ""
    is_file: bool = False
    loadability: str | None = None
    shared_alias: bool = False

    def rule_for(self, is_file: bool) -> str:
        if self.nested and self.nested_rule_id:
            return self.nested_rule_id
        if is_file and self.file_rule_id:
            return self.file_rule_id
        return self.rule_id


@dataclass(frozen=True, slots=True)
class DiscoveredEntry:
    """A single canonical skill on disk plus every entrypoint that reaches it.

    One record per **canonical target** (spec section 4, *Inventory &
    Identity*): a symlink farm is one library with N entrypoints, never N
    installations.

    Each :class:`RootHit` in ``hits`` keeps its own ``entrypoint_path``, so the
    resolver can still judge precedence on the path the *requested* agent uses
    (spec section 4, *Precedence & Collision*). ``entrypoint_paths`` lists every
    path on disk, for honest counts.
    """

    entrypoint_path: str
    name: str
    is_file: bool
    is_symlink: bool
    canonical: CanonicalResult
    parse: ParseResult | None
    content_hash: str | None
    hits: tuple[RootHit, ...] = ()
    entrypoint_paths: tuple[str, ...] = ()
    variant_label: str | None = None
    traversal_complete: bool = True
    traversal_error: str | None = None
    runnable_files: tuple[str, ...] = ()
    inventory_files: tuple[str, ...] = ()
    inventory_links: tuple[str, ...] = ()

    @property
    def canonical_path(self) -> str | None:
        return self.canonical.resolved_path if self.canonical is not None else None

    @property
    def parse_status(self) -> str:
        if self.parse is not None:
            return self.parse.status.value
        return "invalid"

    @property
    def error_code(self) -> str | None:
        if self.canonical is None:
            return None
        if self.canonical.status is CanonicalStatus.CYCLE:
            return ERR_SYMLINK_CYCLE
        if self.canonical.status is CanonicalStatus.BROKEN:
            return ERR_DANGLING_SYMLINK
        if self.canonical.status is CanonicalStatus.UNREADABLE:
            return ERR_PERMISSION_DENIED
        return None


@dataclass(slots=True)
class DiscoveryIndex:
    """The aggregate output of a discovery run."""

    home: str
    cwd: str
    entries: list[DiscoveredEntry] = field(default_factory=list)
    unreadable_roots: list[UnreadableRoot] = field(default_factory=list)

    def all_agents(self) -> set[str]:
        return {hit.agent_id for entry in self.entries for hit in entry.hits}


# --- Boundary detection ----------------------------------------------------


def find_walk_boundary(cwd: Path, kind: str, *, home: Path | None = None) -> Path | None:
    """Find the directory that bounds an upward project walk, if any.

    Looks for ``.git`` (a directory for a normal checkout, a file for a linked
    worktree). Returns ``None`` when no boundary marker is found, which means
    "this working directory is not inside a project" -- so project-scoped roots
    do not apply. This prevents a machine-wide ``scan`` from mislabelling
    global roots as project roots.

    ``workspace_root`` names the current directory itself: clients such as
    Gemini CLI and Kiro IDE read workspace skills from the directory they were
    started in, with no upward walk. Returning ``cwd`` keeps that vendor rule
    without inventing parent-directory discovery or requiring a git marker.
    The user's own home is never treated as a workspace: scanning the home as
    cwd must keep its ``.agents/skills`` library user-scoped, not re-label it
    as project-scoped through a second workspace root.

    When an explicit sandbox is active, marker lookup is limited to ``cwd`` up
    to and including that sandbox. A starting directory outside the sandbox has
    no project boundary for this scan.
    """
    sandbox = paths.get_sandbox()
    if sandbox is not None:
        try:
            cwd.relative_to(sandbox)
        except ValueError:
            return None
        directories = _ancestor_dirs(cwd, sandbox)
    else:
        directories = [cwd, *cwd.parents]

    if kind == "workspace_root":
        effective_home = home if home is not None else paths.home()
        try:
            if cwd.resolve() == effective_home.resolve():
                return None
        except (OSError, RuntimeError):
            if cwd == effective_home:
                return None
        return cwd
    markers = (".git",) if kind != "project_root_markers" else (".git", "pyproject.toml")
    for directory in directories:
        for marker in markers:
            if (directory / marker).exists():
                return directory
    return None


def normalize_cwd(cwd: Path, home: Path) -> Path:
    """Resolve ``cwd`` to an absolute path, treating relative input as home-relative.

    ``--cwd .`` therefore means "the mock/real home itself", which keeps
    sandboxed scans inside the sandbox and never escapes into the process's
    real working directory.
    """
    expanded = expand_user(Path(cwd))
    if expanded.is_absolute():
        return expanded.resolve()
    return (home / expanded).resolve()


def _ancestor_dirs(cwd: Path, boundary: Path) -> list[Path]:
    """Directories from ``cwd`` up to and including ``boundary``."""
    chain: list[Path] = []
    current = cwd
    while True:
        chain.append(current)
        if current == boundary or current.parent == current:
            break
        current = current.parent
    return chain


# --- Root expansion --------------------------------------------------------


def _absolute_roots_allowed(home: Path) -> bool:
    """Absolute system roots (e.g. ``/etc/codex/skills``) are scanned live only.

    Under a sandbox (tests, ``--sandbox``) they are skipped so a scan can never
    read real system directories and contaminate deterministic results.
    """
    return paths.get_sandbox() is None and home == paths.home()


def _directories_for_root(
    home: Path,
    cwd: Path,
    root: AgentRoot,
    boundary: Path | None,
) -> list[tuple[Path, bool]]:
    """Resolve an :class:`AgentRoot` to the concrete filesystem paths to search."""
    if root.is_absolute:
        if not _absolute_roots_allowed(home):
            return []
        return [(system_root_folder(root.path, os.environ), False)]

    if not root.is_project:
        if root.base == RootBase.XDG_CONFIG_HOME:
            xdg_base = paths.xdg_config_home()
            relative_path = (
                root.path[len(".config/") :] if root.path.startswith(".config/") else root.path
            )
            return [(xdg_base / relative_path, False)]
        return [(home / root.path, False)]

    if boundary is None:
        return []

    results: list[tuple[Path, bool]] = []
    for directory in _ancestor_dirs(cwd, boundary):
        candidate = directory / root.path
        try:
            os.stat(candidate)
        except (FileNotFoundError, NotADirectoryError):
            if is_link(candidate):
                results.append((candidate, directory != boundary))
        except OSError:
            # Preserve candidates whose parent is inaccessible. The root probe
            # below can then report the configured path instead of hiding it.
            results.append((candidate, directory != boundary))
        else:
            results.append((candidate, directory != boundary))
    return results


def _error_detail(error: OSError) -> str:
    if isinstance(error, PermissionError):
        return ERR_PERMISSION_DENIED
    if isinstance(error, FileNotFoundError):
        return "disappeared"
    return "io"


def _probe_root(base: Path) -> tuple[str, str | None]:
    """Probe a configured root without relying on error-swallowing Path predicates."""
    try:
        info = os.stat(base)
    except (FileNotFoundError, NotADirectoryError):
        return ("ready", None) if is_link(base) else ("missing", None)
    except PermissionError as error:
        # A failed stat can be caused by an inaccessible parent. Keep this
        # result retryable instead of caching it as a known unreadable root.
        return "error", _error_detail(error)
    except OSError as error:
        return "error", _error_detail(error)

    if not stat.S_ISDIR(info.st_mode):
        return "missing", None
    try:
        linked = is_link(base)
    except OSError as error:
        return "error", _error_detail(error)
    if linked:
        return "ready", None

    try:
        os.listdir(base)
    except PermissionError as error:
        # Unlike a failed stat, this confirms that the root itself cannot be
        # listed. It is safe to reuse this result for another agent.
        return "unreadable", _error_detail(error)
    except OSError as error:
        return "error", _error_detail(error)
    return "ready", None


def _record_unreadable_path(
    collector: list[UnreadableRoot] | None,
    agent_id: str,
    root: AgentRoot | None,
    base: Path,
    error: OSError,
) -> None:
    if collector is None or root is None:
        return
    filename = error.filename
    affected = base
    if isinstance(filename, (str, os.PathLike)) and filename:
        candidate = Path(filename)
        affected = candidate if candidate.is_absolute() else base / candidate
    _record_unreadable_detail(collector, agent_id, root, affected, _error_detail(error))


def _record_unreadable_detail(
    collector: list[UnreadableRoot] | None,
    agent_id: str,
    root: AgentRoot | None,
    path: Path,
    detail: str,
) -> None:
    if collector is None or root is None:
        return
    if any(
        item.agent_id == agent_id
        and item.root_id == root.id
        and item.path == str(path)
        and item.detail == detail
        for item in collector
    ):
        return
    collector.append(
        UnreadableRoot(
            agent_id=agent_id,
            root_id=root.id,
            path=str(path),
            detail=detail,
            display_path=paths.display(path),
        )
    )


# --- Entrypoint listing ----------------------------------------------------


def _has_exact_skill_md(directory: Path) -> bool:
    """True when ``directory`` contains a child whose literal name is ``SKILL.md``.

    Comparing actual directory entry names via ``os.listdir`` prevents
    case-insensitive filesystems (such as APFS on macOS) from falsely
    matching lowercase ``skill.md`` or ``.skill.md``.
    """
    try:
        return "SKILL.md" in os.listdir(directory)
    except OSError:
        return False


def _is_skill_dir(path: Path) -> bool:
    return find_skill_document(path) is not None


class DiscoveryReadCache:
    """Per-discovery cache for skill-document bytes only.

    Support files are never retained or speculatively parsed: their
    fingerprints stream through the hasher one file at a time. Caching just
    actual discovered skill-document bytes lets parsing, standalone
    qualification and fingerprinting share one physical read for each canonical
    skill document, including symlink aliases and qualified standalone files.
    """

    def __init__(self) -> None:
        self._documents: dict[str, bytes] = {}

    @staticmethod
    def _key(path: Path) -> str:
        try:
            return os.path.realpath(str(path))
        except OSError:
            return str(path)

    def peek(self, path: Path) -> bytes | None:
        return self._documents.get(self._key(path))

    def store(self, path: Path, data: bytes) -> None:
        self._documents[self._key(path)] = data

    def discard(self, path: Path) -> None:
        self._documents.pop(self._key(path), None)

    def read_document(self, path: Path, *, cancelled: Callable[[], bool] | None = None) -> bytes:
        cached = self.peek(path)
        if cached is not None:
            return cached
        chunks: list[bytes] = []
        with path.open("rb") as handle:
            while True:
                check_cancelled(cancelled)
                chunk = handle.read(64 * 1024)
                if not chunk:
                    break
                chunks.append(chunk)
        data = b"".join(chunks)
        self.store(path, data)
        return data


def _qualified_prefix_text(
    text: str, truncated: bool, path: Path, max_bytes: int, strict: bool
) -> bool:
    """Shared standalone qualification decision for live and cached prefixes."""
    complete_text = _complete_lines_text(text) if truncated else text
    frontmatter_text, _body = split_frontmatter(complete_text)
    if frontmatter_text is not None:
        return frontmatter_has_description(frontmatter_text)
    stripped = text.lstrip("\ufeff")
    stripped_lines = stripped.splitlines()
    first_line = stripped_lines[0] if stripped_lines else ""
    if (
        truncated
        and stripped.startswith(FRONTMATTER_DELIM)
        and first_line.strip() == FRONTMATTER_DELIM
    ):
        if not strict:
            return True
        raise StandaloneQualificationTooLarge(path, max_bytes)
    return False


def _qualified_standalone_prefix_cached(
    path: Path,
    max_bytes: int,
    *,
    cache: DiscoveryReadCache,
    cancelled: Callable[[], bool] | None = None,
    strict: bool = True,
) -> bool:
    """Qualify one standalone file and keep its bytes for the build phase."""
    cached = cache.peek(path)
    if cached is not None:
        try:
            text = cached.decode("utf-8")
            qualified = _qualified_prefix_text(
                text.replace("\r\n", "\n").replace("\r", "\n"),
                False,
                path,
                max_bytes,
                strict,
            )
        except _QUALIFICATION_ERRORS:
            cache.discard(path)
            return False
        if not qualified:
            cache.discard(path)
        return qualified
    try:
        with path.open("rb") as handle:
            data = bytearray()
            remaining = max_bytes + 1
            while remaining > 0:
                check_cancelled(cancelled)
                chunk = handle.read(min(64 * 1024, remaining))
                if not chunk:
                    break
                data.extend(chunk)
                remaining -= len(chunk)
            raw = bytes(data)
            truncated = len(raw) > max_bytes
            prefix_bytes = raw[:max_bytes] if truncated else raw
            try:
                decoded = prefix_bytes.decode("utf-8")
            except UnicodeDecodeError as err:
                if not truncated or err.reason != "unexpected end of data":
                    return False
                decoded = prefix_bytes[: err.start].decode("utf-8")
            text = decoded.replace("\r\n", "\n").replace("\r", "\n")
            qualified = _qualified_prefix_text(text, truncated, path, max_bytes, strict)
            if qualified and truncated:
                chunks = [raw]
                while True:
                    check_cancelled(cancelled)
                    chunk = handle.read(64 * 1024)
                    if not chunk:
                        break
                    chunks.append(chunk)
                cache.store(path, b"".join(chunks))
            elif qualified:
                cache.store(path, raw)
            return qualified
    except _QUALIFICATION_ERRORS:
        return False


def _read_qualification_prefix(
    path: Path,
    max_bytes: int,
    cancelled: Callable[[], bool] | None = None,
) -> tuple[str, bool] | None:
    """Read a standalone document prefix and say whether the file was truncated.

    ``None`` means the file could not be read at all. A truncated prefix can
    still hold a complete frontmatter block; that is enough to qualify a skill
    whose body is larger than the prefix.
    """
    check_cancelled(cancelled)
    try:
        with path.open("rb") as handle:
            data = bytearray()
            remaining = max_bytes + 1
            while remaining > 0:
                check_cancelled(cancelled)
                chunk = handle.read(min(64 * 1024, remaining))
                if not chunk:
                    break
                data.extend(chunk)
                remaining -= len(chunk)
    except OSError:
        return None
    truncated = len(data) > max_bytes
    if truncated:
        del data[max_bytes:]
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as err:
        # A prefix can end inside a multi-byte character. Trim at most three
        # bytes only when the cutoff split a character; malformed UTF-8 in a
        # complete file must still fail qualification.
        if not truncated or err.reason != "unexpected end of data":
            return None
        text = data[: err.start].decode("utf-8")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return text, truncated


def _qualified_standalone_prefix_capture(
    path: Path,
    max_bytes: int,
    cancelled: Callable[[], bool] | None = None,
) -> bool:
    """Capture-mode standalone qualification without bulk-reading the body.

    Incidental Markdown is rejected as soon as its opening bytes cannot be a
    frontmatter fence. Otherwise a bounded pass locates the exact closing fence
    and validates the whole file's UTF-8, then a replay streams the exact header
    text to the shared YAML rules. This matches live discovery even for long,
    invalid or unclosed headers without retaining unbounded text.
    """
    del max_bytes
    check_cancelled(cancelled)
    try:
        with path.open("rb") as handle:
            scanner = _FrontmatterFenceScanner(handle, cancelled)
            fence_line_index = scanner.scan()
            handle.seek(0)
            stream = _HeaderReplayStream(handle, fence_line_index, cancelled)
            return frontmatter_has_description(stream)
    except (
        OSError,
        UnicodeDecodeError,
        ValueError,
        RecursionError,
        OverflowError,
        _QualificationRejected,
    ):
        return False


def _qualified_standalone_prefix(
    path: Path,
    max_bytes: int,
    *,
    cancelled: Callable[[], bool] | None = None,
    strict: bool = True,
) -> bool:
    """Qualify a standalone Markdown file from a bounded frontmatter prefix.

    Incidental Markdown is never promoted: without a frontmatter fence at the
    top the rest of the file cannot change the answer. A complete valid
    frontmatter block qualifies even when the body is much larger than the
    prefix, because the real payload budget is enforced afterwards. If the
    prefix ends while a frontmatter block is still open, the bound is reported
    instead of guessing in either direction; snapshot capture opts into
    ``strict=False`` so an inconclusive probe keeps the candidate for full
    payload sizing instead of leaking a search-only refusal.
    """
    if cancelled is None:
        read = _read_qualification_prefix(path, max_bytes)
    else:
        read = _read_qualification_prefix(path, max_bytes, cancelled)
    if read is None:
        return False
    text, truncated = read
    try:
        return _qualified_prefix_text(text, truncated, path, max_bytes, strict)
    except (ValueError, RecursionError, OverflowError):
        return False


def _is_declared_or_qualified_standalone_md(
    path: Path,
    *,
    max_prefix_bytes: int | None = None,
    cancelled: Callable[[], bool] | None = None,
    strict_qualification: bool = True,
    read_cache: DiscoveryReadCache | None = None,
) -> bool:
    """True when ``path`` is an explicit skill document or a qualified standalone .md.

    For Pi-style discovery: declared skill documents (``SKILL.md``) are always
    discovered so malformed declarations can be diagnosed. Other standalone
    markdown files (e.g. ``README.md``) are incidental unless they contain valid
    frontmatter with a non-empty description.

    With ``max_prefix_bytes``, only the frontmatter prefix is read. A valid
    header qualifies even when the body is oversized; the caller then enforces
    the real payload budget. Incidental Markdown without a header is skipped
    without reading its body. An inconclusive header bound is reported through
    :class:`StandaloneQualificationTooLarge` rather than guessed.
    """
    if path.name == "SKILL.md":
        return True
    if path.suffix.lower() != ".md":
        return False
    if max_prefix_bytes is not None:
        if not strict_qualification:
            return _qualified_standalone_prefix_capture(path, max_prefix_bytes, cancelled)
        if read_cache is not None:
            return _qualified_standalone_prefix_cached(
                path,
                max_prefix_bytes,
                cache=read_cache,
                cancelled=cancelled,
                strict=strict_qualification,
            )
        return _qualified_standalone_prefix(
            path,
            max_prefix_bytes,
            cancelled=cancelled,
            strict=strict_qualification,
        )
    if read_cache is not None:
        try:
            data = read_cache.read_document(path, cancelled=cancelled)
            cached_parse = parse_skill_bytes(data, source_path=str(path))
        except _QUALIFICATION_ERRORS:
            read_cache.discard(path)
            return False
        qualified = bool(cached_parse.description and cached_parse.description.strip())
        if not qualified:
            read_cache.discard(path)
        return qualified
    try:
        parse = parse_skill(path)
        return bool(parse and parse.description and parse.description.strip())
    except _QUALIFICATION_ERRORS:
        return False


def _is_standalone_md_allowed(
    fmt: EntryFormat | str,
    path: Path,
    *,
    max_prefix_bytes: int | None = None,
    cancelled: Callable[[], bool] | None = None,
    strict_qualification: bool = True,
    read_cache: DiscoveryReadCache | None = None,
) -> bool:
    if fmt in (EntryFormat.STANDALONE_MD, EntryFormat.OPENCODE_V2):
        return True
    if fmt == EntryFormat.QUALIFIED_STANDALONE_MD:
        return _is_declared_or_qualified_standalone_md(
            path,
            max_prefix_bytes=max_prefix_bytes,
            cancelled=cancelled,
            strict_qualification=strict_qualification,
            read_cache=read_cache,
        )
    return False


def _list_entries(
    base: Path,
    *,
    cancelled: Callable[[], bool] | None = None,
    root: AgentRoot | None = None,
    agent_id: str = "",
    unreadable_collector: list[UnreadableRoot] | None = None,
    max_prefix_bytes: int | None = None,
    strict_qualification: bool = True,
    read_cache: DiscoveryReadCache | None = None,
) -> list[tuple[Path, bool]]:
    """List skill entrypoints directly under ``base`` as ``(path, is_file)``.

    A ``.system`` container is **not** descended here: bundled system skills are
    owned by a dedicated root whose path ends in ``.system`` (see codex.toml),
    so attributing them here too would give them the wrong scope and rank.
    """
    check_cancelled(cancelled)
    try:
        children = sorted(base.iterdir(), key=lambda p: p.name)
    except OSError as error:
        _record_unreadable_path(unreadable_collector, agent_id, root, base, error)
        return []

    fmt = root.entry_format if root is not None else EntryFormat.DIRECTORY

    results: list[tuple[Path, bool]] = []
    for child in children:
        check_cancelled(cancelled)
        if is_link(child):
            try:
                target = child.resolve()
            except (OSError, RuntimeError):
                results.append((child, False))
                continue

            if not target.exists():
                results.append((child, False))
                continue

            if target.is_dir():
                if fmt in (EntryFormat.QUALIFIED_STANDALONE_MD, EntryFormat.OPENCODE_V2):
                    if _has_exact_skill_md(target) or _unreadable(target):
                        results.append((child, False))
                else:
                    results.append((child, False))
            elif target.is_file():
                if fmt == EntryFormat.DIRECTORY:
                    # Directory-only roots must ignore file targets, regardless of metadata or name.
                    continue
                if fmt in (EntryFormat.STANDALONE_MD, EntryFormat.OPENCODE_V2):
                    if child.name == "SKILL.md" or child.suffix.lower() == ".md":
                        results.append((child, True))
                elif fmt == EntryFormat.QUALIFIED_STANDALONE_MD:
                    is_exact_or_qual = child.name == "SKILL.md" or (
                        child.suffix.lower() == ".md"
                        and _is_declared_or_qualified_standalone_md(
                            target,
                            max_prefix_bytes=max_prefix_bytes,
                            cancelled=cancelled,
                            strict_qualification=strict_qualification,
                            read_cache=read_cache,
                        )
                    )
                    if is_exact_or_qual:
                        results.append((child, True))
        elif child.is_dir():
            if fmt in (EntryFormat.QUALIFIED_STANDALONE_MD, EntryFormat.OPENCODE_V2):
                if _has_exact_skill_md(child) or _unreadable(child):
                    results.append((child, False))
            else:
                if _is_skill_dir(child) or _unreadable(child):
                    results.append((child, False))
        elif child.suffix.lower() == ".md" and _is_standalone_md_allowed(
            fmt,
            child,
            max_prefix_bytes=max_prefix_bytes,
            cancelled=cancelled,
            strict_qualification=strict_qualification,
            read_cache=read_cache,
        ):
            results.append((child, True))
    return results


def _record_truncation(
    truncated_collector: list[UnreadableRoot] | None,
    agent_id: str,
    root: AgentRoot | None,
    base: Path,
) -> None:
    if (
        truncated_collector is not None
        and root is not None
        and not any(
            ur.agent_id == agent_id
            and ur.root_id == root.id
            and ur.path == str(base)
            and ur.detail == "depth_limit_truncated"
            for ur in truncated_collector
        )
    ):
        truncated_collector.append(
            UnreadableRoot(
                agent_id=agent_id,
                root_id=root.id,
                path=str(base),
                detail="depth_limit_truncated",
                display_path=paths.display(base),
            )
        )


def _replay_listing_issues(
    collector: list[UnreadableRoot],
    agent_id: str,
    root: AgentRoot,
    issues: Sequence[tuple[str, str]],
) -> None:
    for path_text, detail in issues:
        path = Path(path_text)
        if detail == "depth_limit_truncated":
            _record_truncation(collector, agent_id, root, path)
        else:
            _record_unreadable_detail(collector, agent_id, root, path, detail)


def _is_pi_root(root: AgentRoot | None) -> bool:
    """Whether a root uses Pi's stop-at-SKILL.md recursive discovery semantics."""
    return root is not None and (
        root.id in ("pi_global_agent", "pi_global", "pi_project", "pi_project_agents")
        or (root.id.startswith("pi_") and root.rule_id.startswith("pi_"))
    )


def _resolve_pi_link(
    child: Path,
    found: list[tuple[Path, bool]],
) -> Path | None:
    """Resolve one Pi link, recording safe diagnostics for broken or looping links."""
    try:
        target = child.resolve()
    except (OSError, RuntimeError):
        found.append((child, False))
        return None
    try:
        if not target.exists():
            found.append((child, False))
            return None
    except OSError:
        found.append((child, False))
        return None
    return target


def _pi_link_is_skill_directory(target: Path) -> bool:
    try:
        return target.is_dir() and (_has_exact_skill_md(target) or _unreadable(target))
    except OSError:
        return True


def _list_recursive_entries(
    base: Path,
    *,
    cancelled: Callable[[], bool] | None = None,
    root: AgentRoot | None = None,
    truncated_collector: list[UnreadableRoot] | None = None,
    agent_id: str = "",
    max_prefix_bytes: int | None = None,
    strict_qualification: bool = True,
    read_cache: DiscoveryReadCache | None = None,
) -> list[tuple[Path, bool]]:
    """Find skill directories under ``base``."""
    check_cancelled(cancelled)
    fmt = root.entry_format if root is not None else EntryFormat.DIRECTORY

    found: list[tuple[Path, bool]] = []
    base_depth = len(base.parts)

    def walk_error(error: OSError) -> None:
        _record_unreadable_path(truncated_collector, agent_id, root, base, error)

    # 1. OpenCode V2 discovery
    if fmt == EntryFormat.OPENCODE_V2:
        try:
            root_children = sorted(base.iterdir(), key=lambda p: p.name)
        except OSError as error:
            _record_unreadable_path(truncated_collector, agent_id, root, base, error)
            return []
        for child in root_children:
            check_cancelled(cancelled)
            if is_link(child):
                try:
                    target = child.resolve()
                except (OSError, RuntimeError):
                    found.append((child, False))
                    continue
                if not target.exists():
                    found.append((child, False))
                    continue
                if target.is_file() and (child.suffix.lower() == ".md" or child.name == "SKILL.md"):
                    found.append((child, True))
                elif target.is_dir() and (_has_exact_skill_md(target) or _unreadable(target)):
                    found.append((child, False))
            elif child.is_file() and child.suffix.lower() == ".md":
                found.append((child, True))

        visited_real: set[Path] = set()
        for dirpath, dirnames, filenames in walk(base, onerror=walk_error):
            check_cancelled(cancelled)
            current = Path(dirpath)
            try:
                real_p = current.resolve()
                if real_p in visited_real:
                    dirnames[:] = []
                    continue
                visited_real.add(real_p)
            except (OSError, RuntimeError):
                pass

            if current == base:
                dirnames[:] = [d for d in dirnames if d != ".git"]
                continue

            dirnames[:] = [d for d in dirnames if d != ".git"]
            depth = len(current.parts) - base_depth

            if depth > MAX_OPENCODE_WALK_DEPTH:
                if dirnames and truncated_collector is not None and root is not None:
                    _record_truncation(truncated_collector, agent_id, root, base)
                dirnames[:] = []
                continue

            if _has_exact_skill_md(current) or _unreadable(current):
                found.append((current, False))
                # OpenCode V2: DO NOT clear dirnames; continue descending to find nested skills!

            if depth >= MAX_OPENCODE_WALK_DEPTH:
                if dirnames and truncated_collector is not None and root is not None:
                    _record_truncation(truncated_collector, agent_id, root, base)
                dirnames[:] = []
                continue

            for name in list(dirnames) + list(filenames):
                check_cancelled(cancelled)
                child = current / name
                if is_link(child):
                    try:
                        target = child.resolve()
                    except (OSError, RuntimeError):
                        found.append((child, False))
                        continue
                    if not target.exists():
                        found.append((child, False))
                        continue
                    if target.is_dir() and (_has_exact_skill_md(target) or _unreadable(target)):
                        found.append((child, False))
        return found

    # 2. Pi Coding Agent discovery (stop-at-SKILL.md, recursion with ignore rules)
    if _is_pi_root(root):
        try:
            root_children = sorted(base.iterdir(), key=lambda p: p.name)
        except OSError as error:
            _record_unreadable_path(truncated_collector, agent_id, root, base, error)
            return []
        for child in root_children:
            check_cancelled(cancelled)
            if is_link(child):
                link_target = _resolve_pi_link(child, found)
                if link_target is None:
                    continue
                try:
                    if link_target.is_file() and (
                        child.suffix.lower() == ".md" or child.name == "SKILL.md"
                    ):
                        if _is_declared_or_qualified_standalone_md(
                            link_target,
                            max_prefix_bytes=max_prefix_bytes,
                            cancelled=cancelled,
                            strict_qualification=strict_qualification,
                            read_cache=read_cache,
                        ):
                            found.append((child, True))
                    elif _pi_link_is_skill_directory(link_target):
                        found.append((child, False))
                except OSError:
                    found.append((child, False))
            elif (
                child.is_file()
                and child.suffix.lower() == ".md"
                and (
                    child.name in ("SKILL.md", "skill.md")
                    or _is_declared_or_qualified_standalone_md(
                        child,
                        max_prefix_bytes=max_prefix_bytes,
                        cancelled=cancelled,
                        strict_qualification=strict_qualification,
                        read_cache=read_cache,
                    )
                )
            ):
                found.append((child, True))

        visited_real_pi: set[Path] = set()
        for dirpath, dirnames, filenames in walk(base, onerror=walk_error):
            check_cancelled(cancelled)
            current = Path(dirpath)
            try:
                real_p = current.resolve()
                if real_p in visited_real_pi:
                    dirnames[:] = []
                    continue
                visited_real_pi.add(real_p)
            except (OSError, RuntimeError):
                pass

            if current == base:
                dirnames[:] = [d for d in dirnames if not d.startswith(".") and d != "node_modules"]
                continue

            dirnames[:] = [d for d in dirnames if not d.startswith(".") and d != "node_modules"]
            depth = len(current.parts) - base_depth

            if depth > MAX_PI_WALK_DEPTH:
                if dirnames and truncated_collector is not None and root is not None:
                    _record_truncation(truncated_collector, agent_id, root, base)
                dirnames[:] = []
                continue

            if _has_exact_skill_md(current) or _unreadable(current):
                found.append((current, False))
                # Pi STOP-AT-SKILL: do not recurse into subdirectories of a skill
                dirnames[:] = []
                continue

            if depth >= MAX_PI_WALK_DEPTH:
                if dirnames and truncated_collector is not None and root is not None:
                    _record_truncation(truncated_collector, agent_id, root, base)
                dirnames[:] = []
                continue

            candidate_names = sorted(
                set(dirnames)
                | {
                    name
                    for name in filenames
                    if not name.startswith(".") and name != "node_modules"
                }
            )
            for name in candidate_names:
                check_cancelled(cancelled)
                child = current / name
                if not is_link(child):
                    continue
                if name in dirnames:
                    # Never follow linked containers; inspect the link itself only.
                    dirnames.remove(name)
                link_target = _resolve_pi_link(child, found)
                if link_target is None:
                    continue
                if _pi_link_is_skill_directory(link_target):
                    found.append((child, False))
        return found

    # 3. Standard recursive roots
    for dirpath, dirnames, _filenames in walk(base, onerror=walk_error):
        check_cancelled(cancelled)
        current = Path(dirpath)
        if current == base:
            dirnames[:] = [d for d in dirnames if d != ".git"]
            continue

        dirnames[:] = [d for d in dirnames if d != ".git"]
        depth = len(current.parts) - base_depth

        if depth > MAX_WALK_DEPTH:
            if dirnames and truncated_collector is not None and root is not None:
                _record_truncation(truncated_collector, agent_id, root, base)
            dirnames[:] = []
            continue

        if current.name == "skills":
            found.extend(
                _list_entries(
                    current,
                    cancelled=cancelled,
                    root=root,
                    agent_id=agent_id,
                    unreadable_collector=truncated_collector,
                    max_prefix_bytes=max_prefix_bytes,
                    strict_qualification=strict_qualification,
                    read_cache=read_cache,
                )
            )
            dirnames[:] = []
        elif depth >= MAX_WALK_DEPTH:
            if dirnames and truncated_collector is not None and root is not None:
                _record_truncation(truncated_collector, agent_id, root, base)
            dirnames[:] = []
    return found


# --- Main discovery --------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _PendingEntry:
    """One discovered entrypoint whose payload has not been read yet."""

    entrypoint: Path
    is_file: bool
    hit: RootHit
    canonical: CanonicalResult


@dataclass(frozen=True, slots=True)
class _PreparedListing:
    """Directory listing and link metadata from the capture sizing walk."""

    paths: tuple[Path, ...]
    links: tuple[Path, ...] = ()


@dataclass(frozen=True, slots=True)
class _BuiltPayload:
    """Reusable payload from one canonical copy, without alias metadata."""

    parse: ParseResult | None
    content_hash: str | None
    traversal_complete: bool
    traversal_error: str | None
    payload_bytes: int = 0
    runnable_files: tuple[str, ...] = ()
    inventory_files: tuple[str, ...] = ()
    inventory_links: tuple[str, ...] = ()


def _measure_pending_payload(
    pending: list[_PendingEntry],
    *,
    limit_bytes: int,
    cancelled: Callable[[], bool] | None = None,
) -> None:
    """Refuse a known-oversized payload before any skill text is read.

    Only ``stat``/directory listing is used, so an oversized file is sized
    without reading it. The running total is checked after every measurable
    file: a known lower bound above the budget is refused even when some other
    file in the inventory cannot be measured. An unreadable file that does not
    itself prove overage is left to the existing incomplete-tree reporting, so
    an under-budget home keeps its health information.
    """
    seen: set[str] = set()
    total = 0
    for item in pending:
        check_cancelled(cancelled)
        if item.canonical.status is not CanonicalStatus.OK:
            continue
        root = Path(item.canonical.resolved_path or item.entrypoint)
        key = str(root)
        if key in seen:
            continue
        seen.add(key)
        try:
            is_directory = root.is_dir()
        except OSError:
            continue
        if is_directory:
            try:
                relatives = iter_files(root, cancelled=cancelled)
            except OSError:
                continue
            for relative in relatives:
                check_cancelled(cancelled)
                try:
                    size = (root / relative).stat().st_size
                except OSError:
                    continue
                total += size
                if total > limit_bytes:
                    raise SkillPayloadTooLarge(total_bytes=total, limit_bytes=limit_bytes)
        else:
            try:
                total += root.stat().st_size
            except OSError:
                continue
            if total > limit_bytes:
                raise SkillPayloadTooLarge(total_bytes=total, limit_bytes=limit_bytes)


class _PayloadBudget:
    """Actual payload consumed while building budgeted discovery entries."""

    def __init__(self, limit_bytes: int) -> None:
        self.limit_bytes = limit_bytes
        self.consumed = 0

    @property
    def remaining(self) -> int:
        return max(0, self.limit_bytes - self.consumed)

    def add(self, count: int) -> None:
        self.consumed += count
        if self.consumed > self.limit_bytes:
            raise SkillPayloadTooLarge(total_bytes=self.consumed, limit_bytes=self.limit_bytes)


def _prefetch_pending_documents(
    pending: list[_PendingEntry],
    read_cache: DiscoveryReadCache,
    *,
    cancelled: Callable[[], bool] | None = None,
) -> None:
    """Cache bytes for actual discovered skill documents before building entries."""
    for item in pending:
        check_cancelled(cancelled)
        if item.canonical.status is not CanonicalStatus.OK:
            continue
        document = find_skill_document(item.entrypoint)
        if document is None:
            continue
        try:
            read_cache.read_document(document, cancelled=cancelled)
        except OSError:
            continue


def discover(
    home: Path,
    cwd: Path,
    registry: dict[str, AgentDefinition] | None = None,
    *,
    cancelled: Callable[[], bool] | None = None,
    max_payload_bytes: int | None = None,
    capture_prepare: Callable[
        [list[_PendingEntry], Callable[[], bool] | None],
        Mapping[str, _PreparedListing | tuple[Path, ...]] | None,
    ]
    | None = None,
    capture_validate: Callable[
        [Path, bool, CanonicalResult],
        _BuiltPayload | None,
    ]
    | None = None,
    capture_limit: int | None = None,
    read_cache: DiscoveryReadCache | None = None,
) -> DiscoveryIndex:
    """Scan every agent's roots and return a tagged :class:`DiscoveryIndex`.

    When ``max_payload_bytes`` is a positive number, the walk first lists and
    canonicalises every entrypoint, measures each canonical copy's payload, and
    refuses an oversized inventory with :class:`SkillPayloadTooLarge` before any
    skill document or support file is read. Reads made while deciding whether a
    standalone Markdown file qualifies are bounded too. A value of ``None`` or
    ``0`` keeps the existing unbounded discovery behaviour.

    Snapshot capture supplies ``capture_prepare`` to receive the ordered pending
    entries before any payload is built, and optionally returns the measured
    relative-file listings for that pass. The validation pass supplies
    ``capture_validate`` to reuse a verified payload only when fresh bytes match
    its captured copy; returning ``None`` falls back to ordinary parsing and
    hashing.
    """
    check_cancelled(cancelled)
    agents = registry if registry is not None else load_registry()
    cwd = normalize_cwd(cwd, home)
    index = DiscoveryIndex(home=str(home), cwd=str(cwd))
    budgeted = max_payload_bytes is not None and max_payload_bytes > 0
    capture_mode = capture_prepare is not None or capture_validate is not None
    capture_budget = (
        _PayloadBudget(capture_limit)
        if capture_mode and capture_limit is not None and capture_limit > 0
        else None
    )
    deferred_build = (
        read_cache is not None
        and not budgeted
        and capture_prepare is None
        and capture_validate is None
    )
    strict_qualification = not capture_mode
    qualification_bytes: int | None = None
    if budgeted and max_payload_bytes is not None:
        qualification_bytes = min(max_payload_bytes, MAX_STANDALONE_QUALIFICATION_BYTES)
    elif capture_mode and capture_limit is not None:
        qualification_bytes = MAX_STANDALONE_QUALIFICATION_BYTES
    pending: list[_PendingEntry] = []
    built_payloads: dict[str, _BuiltPayload] = {}
    boundaries: dict[str, Path | None] = {}
    probe_cache: dict[str, tuple[str, str | None]] = {}
    listing_cache: dict[
        tuple[str, bool, EntryFormat, bool, int | None, bool],
        tuple[list[tuple[Path, bool]], tuple[tuple[str, str], ...]],
    ] = {}

    seen: set[tuple[str, str, str]] = set()
    for agent in agents.values():
        check_cancelled(cancelled)
        if agent.walk_boundary not in boundaries:
            boundaries[agent.walk_boundary] = find_walk_boundary(
                cwd, agent.walk_boundary, home=home
            )
        boundary = boundaries[agent.walk_boundary]
        for root in agent.roots:
            check_cancelled(cancelled)
            for base, nested in _directories_for_root(home, cwd, root, boundary):
                check_cancelled(cancelled)
                base_key = str(base)
                probe_result: tuple[str, str | None] | None = (
                    None if budgeted else probe_cache.get(base_key)
                )
                if probe_result is None:
                    probe_status, probe_detail = _probe_root(base)
                    if not budgeted and probe_status != "error":
                        probe_cache[base_key] = (probe_status, probe_detail)
                else:
                    probe_status, probe_detail = probe_result
                if probe_status == "missing":
                    continue
                if probe_status in ("unreadable", "error"):
                    index.unreadable_roots.append(
                        UnreadableRoot(
                            agent_id=agent.id,
                            root_id=root.id,
                            path=str(base),
                            detail=probe_detail or "io",
                            display_path=paths.display(base),
                        )
                    )
                    continue
                recursive = root.recursive or root.entry_format == EntryFormat.OPENCODE_V2
                if budgeted:
                    listing = (
                        _list_recursive_entries(
                            base,
                            cancelled=cancelled,
                            root=root,
                            truncated_collector=index.unreadable_roots,
                            agent_id=agent.id,
                            max_prefix_bytes=qualification_bytes,
                            read_cache=read_cache,
                        )
                        if recursive
                        else _list_entries(
                            base,
                            cancelled=cancelled,
                            root=root,
                            agent_id=agent.id,
                            unreadable_collector=index.unreadable_roots,
                            max_prefix_bytes=qualification_bytes,
                            read_cache=read_cache,
                        )
                    )
                else:
                    listing_key = (
                        base_key,
                        recursive,
                        root.entry_format,
                        _is_pi_root(root),
                        qualification_bytes,
                        strict_qualification,
                    )
                    cached_listing = listing_cache.get(listing_key)
                    if cached_listing is not None:
                        listing, issues = cached_listing
                        _replay_listing_issues(index.unreadable_roots, agent.id, root, issues)
                    else:
                        local_issues: list[UnreadableRoot] = []
                        if recursive:
                            listing = _list_recursive_entries(
                                base,
                                cancelled=cancelled,
                                root=root,
                                truncated_collector=local_issues,
                                agent_id=agent.id,
                                max_prefix_bytes=qualification_bytes,
                                strict_qualification=strict_qualification,
                                read_cache=read_cache,
                            )
                        else:
                            listing = _list_entries(
                                base,
                                cancelled=cancelled,
                                root=root,
                                agent_id=agent.id,
                                unreadable_collector=local_issues,
                                max_prefix_bytes=qualification_bytes,
                                strict_qualification=strict_qualification,
                                read_cache=read_cache,
                            )
                        issues = tuple((item.path, item.detail) for item in local_issues)
                        _replay_listing_issues(index.unreadable_roots, agent.id, root, issues)
                        listing_cache[listing_key] = (listing, issues)
                for entrypoint, is_file in listing:
                    check_cancelled(cancelled)
                    key = (agent.id, root.id, str(entrypoint))
                    if key in seen:
                        continue
                    seen.add(key)
                    hit = RootHit(
                        agent_id=agent.id,
                        root_id=root.id,
                        rank=root.rank,
                        rule_id=root.rule_id,
                        evidence=root.evidence.value,
                        scope=root.scope,
                        nested=nested,
                        file_rule_id=root.file_rule_id,
                        nested_rule_id=root.nested_rule_id,
                        specificity=(
                            len(base.parts) if root.is_project else len(Path(root.path).parts)
                        ),
                        entrypoint_path=str(entrypoint),
                        is_file=is_file,
                        loadability=root.loadability,
                        shared_alias=root.shared_alias,
                    )
                    if budgeted or capture_prepare is not None or deferred_build:
                        pending.append(
                            _PendingEntry(
                                entrypoint=entrypoint,
                                is_file=is_file,
                                hit=hit,
                                canonical=canonicalize(entrypoint),
                            )
                        )
                    else:
                        canonical = canonicalize(entrypoint)
                        resolved = (
                            canonical.resolved_path
                            if canonical.status is CanonicalStatus.OK
                            else None
                        )
                        payload = built_payloads.get(resolved) if resolved is not None else None
                        if payload is not None:
                            check_cancelled(cancelled)
                            index.entries.append(
                                _entry_from_payload(entrypoint, is_file, hit, canonical, payload)
                            )
                            continue
                        if capture_validate is not None and resolved is not None:
                            validated = capture_validate(entrypoint, is_file, canonical)
                            if validated is not None:
                                check_cancelled(cancelled)
                                if capture_budget is not None:
                                    capture_budget.add(validated.payload_bytes)
                                built_payloads[resolved] = validated
                                index.entries.append(
                                    _entry_from_payload(
                                        entrypoint, is_file, hit, canonical, validated
                                    )
                                )
                                continue
                        entry = _build_entry(
                            entrypoint,
                            is_file,
                            hit,
                            canonical=canonical,
                            budget=capture_budget,
                            cancelled=cancelled,
                            read_cache=read_cache,
                        )
                        if resolved is not None:
                            built_payloads[resolved] = _BuiltPayload(
                                parse=entry.parse,
                                content_hash=entry.content_hash,
                                traversal_complete=entry.traversal_complete,
                                traversal_error=entry.traversal_error,
                                runnable_files=entry.runnable_files,
                                inventory_files=entry.inventory_files,
                                inventory_links=entry.inventory_links,
                            )
                        index.entries.append(entry)

    if deferred_build:
        assert read_cache is not None
        _prefetch_pending_documents(pending, read_cache, cancelled=cancelled)
        for item in pending:
            check_cancelled(cancelled)
            resolved = (
                item.canonical.resolved_path
                if item.canonical.status is CanonicalStatus.OK
                else None
            )
            payload = built_payloads.get(resolved) if resolved is not None else None
            if payload is not None:
                check_cancelled(cancelled)
                index.entries.append(
                    _entry_from_payload(
                        item.entrypoint,
                        item.is_file,
                        item.hit,
                        item.canonical,
                        payload,
                    )
                )
                continue
            entry = _build_entry(
                item.entrypoint,
                item.is_file,
                item.hit,
                canonical=item.canonical,
                cancelled=cancelled,
                read_cache=read_cache,
            )
            if resolved is not None:
                built_payloads[resolved] = _BuiltPayload(
                    parse=entry.parse,
                    content_hash=entry.content_hash,
                    traversal_complete=entry.traversal_complete,
                    traversal_error=entry.traversal_error,
                    runnable_files=entry.runnable_files,
                    inventory_files=entry.inventory_files,
                    inventory_links=entry.inventory_links,
                )
            index.entries.append(entry)
    elif budgeted:
        assert max_payload_bytes is not None
        _measure_pending_payload(pending, limit_bytes=max_payload_bytes, cancelled=cancelled)
        budget = _PayloadBudget(max_payload_bytes)
        built: dict[str, DiscoveredEntry] = {}
        for item in pending:
            check_cancelled(cancelled)
            copy_key = item.canonical.resolved_path or f"@{item.entrypoint}"
            cached = built.get(copy_key)
            if cached is not None:
                # Another entrypoint reaches the same physical copy. Reuse its
                # parsed text and fingerprint instead of reading the payload a
                # second time; the merge below still records every alias.
                index.entries.append(
                    replace(
                        cached,
                        entrypoint_path=str(item.entrypoint),
                        is_file=item.is_file,
                        is_symlink=is_link(item.entrypoint),
                        hits=(item.hit,),
                        entrypoint_paths=(str(item.entrypoint),),
                        variant_label=None,
                    )
                )
                continue
            entry = _build_entry(
                item.entrypoint,
                item.is_file,
                item.hit,
                canonical=item.canonical,
                budget=budget,
                cancelled=cancelled,
            )
            built[copy_key] = entry
            index.entries.append(entry)
    elif capture_prepare is not None:
        listings = capture_prepare(pending, cancelled)
        prepared_listings = listings or {}
        for item in pending:
            check_cancelled(cancelled)
            copy_key = item.canonical.resolved_path or f"@{item.entrypoint}"
            cached_payload = built_payloads.get(copy_key)
            if cached_payload is not None:
                check_cancelled(cancelled)
                index.entries.append(
                    _entry_from_payload(
                        item.entrypoint,
                        item.is_file,
                        item.hit,
                        item.canonical,
                        cached_payload,
                    )
                )
                continue
            prepared = prepared_listings.get(copy_key)
            relative_paths: Sequence[Path] | None
            prelisted_links: Sequence[Path] | None
            if isinstance(prepared, _PreparedListing):
                relative_paths = prepared.paths
                prelisted_links = prepared.links
            else:
                relative_paths = prepared
                prelisted_links = None
            entry = _build_entry(
                item.entrypoint,
                item.is_file,
                item.hit,
                canonical=item.canonical,
                budget=capture_budget,
                cancelled=cancelled,
                prelisted_paths=relative_paths,
                prelisted_links=prelisted_links,
            )
            built_payloads[copy_key] = _BuiltPayload(
                parse=entry.parse,
                content_hash=entry.content_hash,
                traversal_complete=entry.traversal_complete,
                traversal_error=entry.traversal_error,
                runnable_files=entry.runnable_files,
                inventory_files=entry.inventory_files,
                inventory_links=entry.inventory_links,
            )
            index.entries.append(entry)

    index.entries = _merge_entries(index.entries)
    return index


def _unreadable(path: Path) -> bool:
    try:
        os.listdir(path)
    except OSError:
        return True
    return False


def _build_entry(
    entrypoint: Path,
    is_file: bool,
    hit: RootHit,
    *,
    canonical: CanonicalResult | None = None,
    budget: _PayloadBudget | None = None,
    cancelled: Callable[[], bool] | None = None,
    prelisted_paths: Sequence[Path] | None = None,
    prelisted_links: Sequence[Path] | None = None,
    read_cache: DiscoveryReadCache | None = None,
) -> DiscoveredEntry:
    check_cancelled(cancelled)
    canonical = canonical if canonical is not None else canonicalize(entrypoint)
    parse: ParseResult | None = None
    content_hash: str | None = None
    traversal_complete = True
    traversal_error: str | None = None
    document_bytes = 0
    fingerprint_bytes = 0
    document_path: Path | None = None
    document_data: bytes | None = None
    runnable_files: tuple[str, ...] = ()
    inventory_files: tuple[str, ...] = ()
    inventory_links: tuple[str, ...] = ()

    def record_document_size(count: int) -> None:
        nonlocal document_bytes
        document_bytes = count

    if canonical.status is CanonicalStatus.OK:
        check_cancelled(cancelled)
        if budget is None:
            if read_cache is not None:
                document = find_skill_document(entrypoint)
                if document is not None:
                    try:
                        document_data = read_cache.read_document(document, cancelled=cancelled)
                    except OSError:
                        parse = parse_skill(entrypoint)
                    else:
                        document_path = document
                        parse = parse_skill_bytes(document_data, source_path=str(document))
                else:
                    parse = parse_skill(entrypoint)
            else:
                parse = parse_skill(entrypoint)
        else:
            try:
                parse = parse_skill(
                    entrypoint,
                    max_document_bytes=budget.remaining,
                    count_bytes=record_document_size,
                )
            except DocumentTooLarge as err:
                # The document grew after pre-flight (or the previous copies
                # used the remaining allowance). Refuse instead of reading an
                # unbounded file or exceeding the aggregate budget.
                raise SkillPayloadTooLarge(
                    total_bytes=budget.consumed + err.limit_bytes + 1,
                    limit_bytes=budget.limit_bytes,
                ) from err
        check_cancelled(cancelled)
        relative_paths: Sequence[Path] | None = prelisted_paths
        listing_error: OSError | None = None
        link_set: set[Path] = set()
        if not is_file and relative_paths is None:
            try:
                relative_paths = iter_files(entrypoint, cancelled=cancelled, links=link_set)
            except OSError as err:
                listing_error = err
        elif not is_file and prelisted_links is not None:
            link_set.update(prelisted_links)
        elif not is_file and relative_paths is not None:
            try:
                iter_files(entrypoint, cancelled=cancelled, links=link_set)
            except OSError as err:
                listing_error = err
        try:
            if listing_error is not None:
                raise listing_error
            if budget is None:
                preloaded = (
                    {str(document_path): document_data}
                    if document_path is not None and document_data is not None
                    else None
                )
                if preloaded is None:
                    content_hash = hash_path(
                        entrypoint,
                        cancelled=cancelled,
                        relative_paths=relative_paths,
                        document_cache=read_cache,
                    )
                elif relative_paths is None:
                    content_hash = hash_path(
                        entrypoint,
                        cancelled=cancelled,
                        preloaded_files=preloaded,
                        document_cache=read_cache,
                    )
                else:
                    content_hash = hash_path(
                        entrypoint,
                        cancelled=cancelled,
                        relative_paths=relative_paths,
                        preloaded_files=preloaded,
                        document_cache=read_cache,
                    )
            else:
                content_hash, fingerprint_bytes = hash_path_bounded(
                    entrypoint,
                    max_bytes=budget.remaining,
                    cancelled=cancelled,
                    relative_paths=relative_paths,
                )
        except PayloadLimitExceeded as err:
            consumed = budget.consumed if budget is not None else 0
            raise SkillPayloadTooLarge(
                total_bytes=consumed + err.total_bytes,
                limit_bytes=budget.limit_bytes if budget is not None else err.limit_bytes,
            ) from err
        except IncompleteTreeError as err:
            content_hash = None
            traversal_complete = False
            traversal_error = err.reason
            fingerprint_bytes = err.payload_bytes
        except OSError as err:
            content_hash = None
            traversal_complete = False
            traversal_error = (
                "denied"
                if isinstance(err, PermissionError)
                else ("disappeared" if isinstance(err, FileNotFoundError) else "io")
            )
        if budget is not None:
            # Keep charging the parsed document if the fingerprint was partial
            # or the document shrank. Both phases normally read the same bytes.
            budget.add(max(document_bytes, fingerprint_bytes))
        if not is_file:
            runnable_files = runnable_file_paths(
                entrypoint,
                cancelled=cancelled,
                relative_paths=() if listing_error is not None else relative_paths,
            )
            if listing_error is None and relative_paths is not None:
                inventory_files = tuple(rel.as_posix() for rel in relative_paths)
                inventory_links = tuple(
                    sorted(
                        link.relative_to(entrypoint).as_posix()
                        if link.is_absolute()
                        else link.as_posix()
                        for link in link_set
                    )
                )

    name = _entry_name(entrypoint, is_file, parse)
    return DiscoveredEntry(
        entrypoint_path=str(entrypoint),
        name=name,
        is_file=is_file,
        is_symlink=is_link(entrypoint),
        canonical=canonical,
        parse=parse,
        content_hash=content_hash,
        hits=(hit,),
        entrypoint_paths=(str(entrypoint),),
        traversal_complete=traversal_complete,
        traversal_error=traversal_error,
        runnable_files=runnable_files,
        inventory_files=inventory_files,
        inventory_links=inventory_links,
    )


def _entry_from_payload(
    entrypoint: Path,
    is_file: bool,
    hit: RootHit,
    canonical: CanonicalResult,
    payload: _BuiltPayload,
) -> DiscoveredEntry:
    """Build an alias entry around payload cached for its canonical target.

    The parsed text, fingerprint and incomplete-tree status are shared; every
    alias-specific field (name, canonical result, link/file flags and paths)
    is reconstructed for this hit.
    """
    return DiscoveredEntry(
        entrypoint_path=str(entrypoint),
        name=_entry_name(entrypoint, is_file, None),
        is_file=is_file,
        is_symlink=is_link(entrypoint),
        canonical=canonical,
        parse=payload.parse,
        content_hash=payload.content_hash,
        hits=(hit,),
        entrypoint_paths=(str(entrypoint),),
        traversal_complete=payload.traversal_complete,
        traversal_error=payload.traversal_error,
        runnable_files=payload.runnable_files,
        inventory_files=payload.inventory_files,
        inventory_links=payload.inventory_links,
    )


def _entry_name(entrypoint: Path, is_file: bool, parse: ParseResult | None) -> str:
    if is_file:
        return entrypoint.stem
    if parse is not None:
        return parse.directory_name
    return entrypoint.name


def _merge_entries(entries: list[DiscoveredEntry]) -> list[DiscoveredEntry]:
    """Group entrypoints that share a canonical target into one record.

    A symlink farm (many entrypoints, one real target) becomes a single entry
    whose ``hits`` union every reaching root, each hit keeping the entrypoint
    path *it* was reached through. Entries with no resolvable canonical (cycles,
    dangling links) are keyed by their own path so they never collapse with a
    real skill.
    """
    merged: dict[str, DiscoveredEntry] = {}
    order: list[str] = []
    for entry in entries:
        key = entry.canonical_path or f"@{entry.entrypoint_path}"
        if key not in merged:
            merged[key] = entry
            order.append(key)
            continue
        existing = merged[key]
        hits = _union_hits(existing.hits, entry.hits)
        merged[key] = DiscoveredEntry(
            entrypoint_path=existing.entrypoint_path,
            name=existing.name or entry.name,
            # A symlinked ``.md`` is a file skill even when the sibling entry
            # that reached the same target was a directory, so OR the flags.
            is_file=existing.is_file or entry.is_file,
            is_symlink=existing.is_symlink or entry.is_symlink,
            canonical=existing.canonical,
            parse=existing.parse or entry.parse,
            content_hash=(
                None
                if not (existing.traversal_complete and entry.traversal_complete)
                else (existing.content_hash or entry.content_hash)
            ),
            hits=hits,
            entrypoint_paths=_union_paths(existing.entrypoint_paths, entry.entrypoint_paths),
            traversal_complete=existing.traversal_complete and entry.traversal_complete,
            traversal_error=existing.traversal_error or entry.traversal_error,
            runnable_files=existing.runnable_files or entry.runnable_files,
            inventory_files=existing.inventory_files or entry.inventory_files,
            inventory_links=tuple(
                sorted(set(existing.inventory_links) | set(entry.inventory_links))
            ),
        )
    return [merged[key] for key in order]


def _union_paths(current: tuple[str, ...], incoming: tuple[str, ...]) -> tuple[str, ...]:
    """Concatenate entrypoint paths, keeping order and dropping duplicates.

    Several agent roots can reach the same physical path, so the same path may
    arrive more than once; counting it twice would inflate the metrics.
    """
    seen: set[str] = set()
    merged: list[str] = []
    for path in (*current, *incoming):
        if path not in seen:
            seen.add(path)
            merged.append(path)
    return tuple(merged)


def _union_hits(current: tuple[RootHit, ...], incoming: tuple[RootHit, ...]) -> tuple[RootHit, ...]:
    combined = list(current)
    existing = {(h.entrypoint_path, h.agent_id, h.root_id, h.nested) for h in combined}
    for hit in incoming:
        marker = (hit.entrypoint_path, hit.agent_id, hit.root_id, hit.nested)
        if marker not in existing:
            combined.append(hit)
            existing.add(marker)
    return tuple(combined)
