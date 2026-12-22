"""Session capture and browsing services (Assignment C3).

Specification reference: FULL_SCREEN_TUI.md §21.2, §21.4, and §21.6.
"""

from __future__ import annotations

import copy
import os
import stat
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from types import MappingProxyType

from skill_lens.core import paths
from skill_lens.core.cancellation import check_cancelled
from skill_lens.core.compare import run_compare, validate_compare_agents
from skill_lens.core.config import (
    ResolvedAgentControls,
    collect_all_config_paths,
    resolve_agent_controls,
)
from skill_lens.core.diff import build_diff_report
from skill_lens.core.discovery import (
    DiscoveredEntry,
    DiscoveryIndex,
    SkillPayloadTooLarge,
    _BuiltPayload,
    _PendingEntry,
    _PreparedListing,
    canonical_key,
)
from skill_lens.core.doctor import run_doctor
from skill_lens.core.hasher import (
    IncompleteTreeError,
    hash_bytes,
    hash_captured_directory,
    iter_files,
)
from skill_lens.core.parser import parse_skill_bytes
from skill_lens.core.resolver import (
    lookup_name_for_entry,
    resolve_skill,
)
from skill_lens.core.scanner import build_scan_report
from skill_lens.core.snapshot_models import (
    CapturedFile,
    CapturedInput,
    FrozenDiscoveryIndex,
    SessionSnapshot,
)
from skill_lens.core.system import installer_lockfile, live_discovery, shared_library
from skill_lens.models.compare import CompareReport
from skill_lens.models.diff import DiffReport
from skill_lens.models.parsing import CanonicalResult, CanonicalStatus
from skill_lens.models.resolution import ResolutionReport
from skill_lens.registry.loader import AgentDefinition, load_registry


class SnapshotChanged(Exception):
    """Raised when files or configurations changed while scanning."""

    def __init__(self, message: str = "Files changed while scanning. Press r to retry."):
        super().__init__(message)


#: Default ceiling on the total skill payload one capture may read, in bytes.
#: Chosen with headroom over the largest Stage H fixture (a 64 MiB payload whose
#: transient refresh peak measured ~152 MiB), so it closes R01 for real homes
#: without refusing any of the measured scenarios.
DEFAULT_MAX_SNAPSHOT_BYTES = 256 * 1024 * 1024

_MIB = 1024 * 1024


def format_bytes(count: int) -> str:
    """Format a byte count as a short human-readable size, e.g. ``256.0 MiB``."""
    if count >= _MIB:
        return f"{count / _MIB:.1f} MiB"
    if count >= 1024:
        return f"{count / 1024:.1f} KiB"
    return f"{count} B"


class SnapshotTooLarge(Exception):
    """Raised when the capture payload would exceed the configured budget.

    A deliberate refusal, not a fault: nothing is published, the previously
    valid generation is kept, and the line-oriented CLI still works for the same
    home. The message deliberately never suggests a retry, because retrying an
    unchanged oversized home cannot help.

    It is raised from two places: once from the pre-flight measurement, before
    the capture phase reads any payload, and once from the capture loop itself if
    files grew after that measurement.
    """

    def __init__(self, *, total_bytes: int, limit_bytes: int) -> None:
        self.total_bytes = total_bytes
        self.limit_bytes = limit_bytes
        super().__init__(
            f"Snapshot refused: this home holds {format_bytes(total_bytes)} of skill payload, "
            f"above the {format_bytes(limit_bytes)} limit. Nothing was published and the previous "
            "view is kept. Use the command line for this home, or raise the limit with "
            "--max-snapshot-bytes."
        )


def _read_input_guarded(
    path: Path, *, cancelled: Callable[[], bool] | None = None
) -> CapturedInput:
    """Read an entire configuration or lockfile in 64 KiB chunks with cancellation."""
    check_cancelled(cancelled)
    path_str = str(path)
    try:
        with path.open("rb") as f:
            chunks: list[bytes] = []
            while True:
                check_cancelled(cancelled)
                chunk = f.read(64 * 1024)
                if not chunk:
                    break
                chunks.append(chunk)
        data = b"".join(chunks)
        return CapturedInput(path=path_str, data=data, error=None)
    except FileNotFoundError:
        return CapturedInput(path=path_str, data=None, error="missing")
    except OSError:
        return CapturedInput(path=path_str, data=None, error="unreadable")


def _collect_display_paths_and_locations(
    home: Path,
    cwd: Path,
    index: DiscoveryIndex,
    registry: dict[str, AgentDefinition],
    *,
    cancelled: Callable[[], bool] | None = None,
) -> tuple[dict[str, str], set[tuple[str, str]]]:
    """Derive display paths map and symmetric same-location pairs."""
    check_cancelled(cancelled)
    path_candidates: set[str] = {
        str(home),
        str(cwd),
        str(shared_library(home)),
        str(installer_lockfile(home)),
    }
    for agent in registry.values():
        if agent.disabled_settings:
            path_candidates.add(str(home / agent.disabled_settings))
    for ur in index.unreadable_roots:
        path_candidates.add(str(ur.path))

    same_locations: set[tuple[str, str]] = set()

    resolved_cache: dict[str, Path | None] = {}

    def resolved(path_str: str) -> Path | None:
        if path_str not in resolved_cache:
            try:
                resolved_cache[path_str] = Path(path_str).resolve()
            except (OSError, RuntimeError):
                resolved_cache[path_str] = None
        return resolved_cache[path_str]

    for entry in index.entries:
        check_cancelled(cancelled)
        path_candidates.add(str(entry.entrypoint_path))
        if entry.canonical_path:
            path_candidates.add(str(entry.canonical_path))
        for ep in entry.entrypoint_paths:
            path_candidates.add(str(ep))
        for hit in entry.hits:
            path_candidates.add(str(hit.entrypoint_path))

        entry_paths = (
            {entry.entrypoint_path}
            | set(entry.entrypoint_paths)
            | {hit.entrypoint_path for hit in entry.hits}
        )
        canonical = entry.canonical_path or entry.entrypoint_path
        entry_canonicals = {canonical}
        if entry.canonical_path:
            entry_canonicals.add(entry.canonical_path)

        for ep in entry_paths:
            for c in entry_canonicals:
                check_cancelled(cancelled)
                left = resolved(ep)
                right = resolved(c)
                if left is not None and right is not None and left == right:
                    same_locations.add((ep, c))
                    same_locations.add((c, ep))

    display_paths = {p: paths.display(p) for p in path_candidates}
    return display_paths, same_locations


def _stat_size(path: Path) -> int:
    """Size of one file, mapping filesystem errors the way capture does."""
    try:
        return path.stat().st_size
    except OSError as err:
        reason = (
            "denied"
            if isinstance(err, PermissionError)
            else ("disappeared" if isinstance(err, FileNotFoundError) else "io")
        )
        raise IncompleteTreeError(path=path, reason=reason) from err


def _incomplete_for_os_error(path: Path, err: OSError) -> IncompleteTreeError:
    reason = (
        "denied"
        if isinstance(err, PermissionError)
        else ("disappeared" if isinstance(err, FileNotFoundError) else "io")
    )
    return IncompleteTreeError(path=path, reason=reason)


def _probe_openable(path: Path) -> None:
    """Check read permission for an ordinary file without consuming its bytes.

    A successful stat does not prove the file can be opened. Non-regular files
    (pipes, sockets, devices) are skipped so a sizing probe can never block.
    """
    try:
        st = path.stat()
    except OSError as err:
        raise _incomplete_for_os_error(path, err) from err
    if not stat.S_ISREG(st.st_mode):
        return
    try:
        with path.open("rb"):
            pass
    except OSError as err:
        raise _incomplete_for_os_error(path, err) from err


def _measure_capture_payload(
    index: DiscoveryIndex | list[_PendingEntry],
    *,
    cancelled: Callable[[], bool] | None = None,
    listings: dict[str, tuple[Path, ...]] | None = None,
    links: dict[str, tuple[Path, ...]] | None = None,
    incomplete: list[IncompleteTreeError] | None = None,
    limit: int | None = None,
) -> tuple[int, bool]:
    """Total payload bytes a capture would read, and whether every entry was measurable.

    Walks the same canonical roots with the same
    :func:`~skill_lens.core.hasher.iter_files` rules the capture loop uses, so
    the figure matches what would actually be retained. An entry the capture
    loop would reject for an incomplete tree is skipped and reported through
    ``sized_all=False``: the budget must never pre-empt the existing
    ``IncompleteTreeError`` for a tree that cannot be read, so a false result
    suppresses the refusal entirely rather than guessing a partial total.

    Snapshot capture calls this before the first payload build with the ordered
    pending entrypoints. Each canonical copy is counted once, ordinary files are
    probed for readability without being read, and measured directory listings
    can be returned through ``listings`` for the initial fingerprint.
    """
    if isinstance(index, list):
        total = 0
        sized_all = True
        seen: set[str] = set()
        probe_paths: list[Path] = []
        for item in index:
            check_cancelled(cancelled)
            if item.canonical.status is not CanonicalStatus.OK:
                continue
            root = Path(item.canonical.resolved_path or item.entrypoint)
            key = str(root)
            if key in seen:
                continue
            seen.add(key)
            try:
                if root.is_dir():
                    link_set: set[Path] = set()
                    try:
                        rel_paths = iter_files(root, cancelled=cancelled, links=link_set)
                    except IncompleteTreeError as err:
                        sized_all = False
                        if incomplete is not None:
                            incomplete.append(IncompleteTreeError(path=root, reason=err.reason))
                        break
                    except OSError as err:
                        sized_all = False
                        if incomplete is not None:
                            incomplete.append(_incomplete_for_os_error(root, err))
                        break
                    check_cancelled(cancelled)
                    if listings is not None:
                        listings[key] = tuple(rel_paths)
                    if links is not None:
                        links[key] = tuple(sorted(link_set, key=lambda path: path.as_posix()))
                    for rel in rel_paths:
                        check_cancelled(cancelled)
                        file_path = root / rel
                        try:
                            size = _stat_size(file_path)
                        except IncompleteTreeError as err:
                            sized_all = False
                            if incomplete is not None:
                                incomplete.append(err)
                            break
                        total += size
                        probe_paths.append(file_path)
                    continue
                else:
                    try:
                        size = _stat_size(root)
                    except IncompleteTreeError as err:
                        sized_all = False
                        if incomplete is not None:
                            incomplete.append(err)
                        break
                    total += size
                    probe_paths.append(root)
            except OSError as err:
                sized_all = False
                if incomplete is not None:
                    incomplete.append(_incomplete_for_os_error(root, err))
                break
        if sized_all and limit is not None and total > limit:
            # Only an otherwise complete oversized tree needs permission probes
            # before refusal; under-budget captures read and report normally.
            for probe_path in probe_paths:
                check_cancelled(cancelled)
                try:
                    _probe_openable(probe_path)
                except IncompleteTreeError as err:
                    sized_all = False
                    if incomplete is not None:
                        incomplete.append(err)
                        break
                    raise
        return total, sized_all

    total = 0
    sized_all = True
    for entry in index.entries:
        check_cancelled(cancelled)
        if entry.canonical.status is not CanonicalStatus.OK:
            continue
        if not entry.traversal_complete or entry.content_hash is None:
            sized_all = False
            continue
        root = Path(entry.canonical_path or entry.entrypoint_path)
        if root.is_dir():
            try:
                rel_paths = iter_files(root, cancelled=cancelled)
            except IncompleteTreeError:
                raise
            except OSError as err:
                raise _incomplete_for_os_error(root, err) from err
            for rel in rel_paths:
                check_cancelled(cancelled)
                total += _stat_size(root / rel)
        else:
            total += _stat_size(root)
    return total, sized_all


def _read_capture_chunks(
    path: Path,
    *,
    limit: int | None,
    already: int,
    cancelled: Callable[[], bool] | None,
) -> bytes:
    """Read one captured file in bounded chunks, enforcing the raw byte ceiling.

    The ceiling is checked before any chunk is retained, so a file that grew
    after sizing cannot pull an unbounded payload into memory.
    """
    chunks: list[bytes] = []
    total = already
    with path.open("rb") as handle:
        while True:
            check_cancelled(cancelled)
            to_read = 64 * 1024
            if limit is not None:
                to_read = min(to_read, max(1, limit - total + 1))
            chunk = handle.read(to_read)
            if not chunk:
                break
            if limit is not None and total + len(chunk) > limit:
                raise SnapshotTooLarge(
                    total_bytes=total + len(chunk),
                    limit_bytes=limit,
                )
            chunks.append(chunk)
            total += len(chunk)
    return b"".join(chunks)


def _fresh_bytes_equal(
    path: Path,
    expected: bytes,
    *,
    cancelled: Callable[[], bool] | None,
) -> bool:
    """Compare fresh file bytes to captured bytes in cancellable chunks.

    Stops at the first differing chunk or extra byte, so a file that grew
    cannot be buffered without bound during validation.
    """
    check_cancelled(cancelled)
    offset = 0
    try:
        with path.open("rb") as handle:
            while True:
                check_cancelled(cancelled)
                chunk = handle.read(64 * 1024)
                if not chunk:
                    return offset == len(expected)
                if offset + len(chunk) > len(expected):
                    return False
                if memoryview(expected)[offset : offset + len(chunk)] != chunk:
                    return False
                offset += len(chunk)
    except OSError:
        return False


def capture_session(
    *,
    generation: int,
    home: Path,
    cwd: Path,
    registry: dict[str, AgentDefinition] | None = None,
    max_snapshot_bytes: int | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> SessionSnapshot:
    """Capture a consistent photograph of the skill inventory, files, and health.

    When ``max_snapshot_bytes`` is a positive number, the total skill payload is
    measured before any payload byte is read and an oversized home is refused
    with :class:`SnapshotTooLarge`. A value of ``None`` or ``0`` means unbounded.
    """
    check_cancelled(cancelled)
    if home != paths.home():
        raise ValueError(f"supplied home '{home}' does not match effective home '{paths.home()}'")

    check_cancelled(cancelled)
    registry_dict = registry if registry is not None else load_registry()

    limit = max_snapshot_bytes if (max_snapshot_bytes or 0) > 0 else None

    def prepare_capture(
        pending: list[_PendingEntry],
        prep_cancelled: Callable[[], bool] | None,
    ) -> dict[str, _PreparedListing]:
        """Measure every canonical copy before the first payload is built.

        Refusal is decided only after every eligible target has been checked:
        an unreadable tree later in the order wins over an earlier overage,
        and an oversized complete inventory reports its exact total.
        """
        listings: dict[str, tuple[Path, ...]] = {}
        links: dict[str, tuple[Path, ...]] = {}
        incomplete: list[IncompleteTreeError] = []
        total_bytes, sized_all = _measure_capture_payload(
            pending,
            cancelled=prep_cancelled,
            listings=listings,
            links=links,
            incomplete=incomplete,
            limit=limit,
        )
        if incomplete:
            raise incomplete[0]
        if sized_all and limit is not None and total_bytes > limit:
            raise SnapshotTooLarge(total_bytes=total_bytes, limit_bytes=limit)
        return {
            key: _PreparedListing(paths=paths, links=links.get(key, ()))
            for key, paths in listings.items()
        }

    check_cancelled(cancelled)
    try:
        index_1 = live_discovery(
            cwd=cwd,
            registry=registry_dict,
            cancelled=cancelled,
            capture_prepare=prepare_capture,
            capture_limit=limit,
        )
    except SkillPayloadTooLarge as err:
        if limit is None:
            raise
        raise SnapshotTooLarge(total_bytes=err.total_bytes, limit_bytes=limit) from err
    norm_home = Path(index_1.home)
    norm_cwd = Path(index_1.cwd)

    # 2. Capture settings and lock bytes/status through guarded reader
    # Unconditionally register candidate paths so absent -> created mid-capture
    # triggers recheck failure
    check_cancelled(cancelled)
    config_paths = collect_all_config_paths(registry_dict, norm_home, norm_cwd)

    config_inputs: dict[str, CapturedInput] = {}
    for p in config_paths:
        p_str = str(p)
        if p_str not in config_inputs:
            config_inputs[p_str] = _read_input_guarded(p, cancelled=cancelled)

    # Resolve full immutable configuration controls for all agents from captured inputs
    disabled_overrides: dict[str, frozenset[str]] = {}
    resolved_controls_map: dict[str, ResolvedAgentControls] = {}
    for agent in registry_dict.values():
        check_cancelled(cancelled)
        ctrl = resolve_agent_controls(
            agent,
            norm_home,
            norm_cwd,
            config_inputs=config_inputs,
        )
        resolved_controls_map[agent.id] = ctrl
        disabled_overrides[agent.id] = ctrl.disabled_names

    # 3. Capture file bytes for each discovered canonical copy. The budget is
    # re-checked against the bytes actually read, so a file that grows after the
    # pre-flight measurement cannot carry the capture past the limit. Normalised
    # fingerprints cannot catch that alone: replacing LF with CRLF doubles the
    # raw bytes while leaving the normalised hash unchanged.
    captured_total = 0
    captured_files: dict[str, tuple[CapturedFile, ...]] = {}
    for entry in index_1.entries:
        check_cancelled(cancelled)
        key = canonical_key(entry)
        if entry.canonical.status is not CanonicalStatus.OK:
            captured_files[key] = ()
            continue

        if not entry.traversal_complete or entry.content_hash is None:
            root = Path(entry.canonical_path or entry.entrypoint_path)
            reason = entry.traversal_error or "denied"
            raise IncompleteTreeError(path=root, reason=reason)

        root = Path(entry.canonical_path or entry.entrypoint_path)
        if root.is_dir():
            try:
                rel_paths = iter_files(root, cancelled=cancelled)
            except IncompleteTreeError:
                raise
            except OSError as err:
                reason = (
                    "denied"
                    if isinstance(err, PermissionError)
                    else ("disappeared" if isinstance(err, FileNotFoundError) else "io")
                )
                raise IncompleteTreeError(path=root, reason=reason) from err
            items: list[CapturedFile] = []
            for rel in rel_paths:
                check_cancelled(cancelled)
                file_path = root / rel
                try:
                    data = _read_capture_chunks(
                        file_path,
                        limit=limit,
                        already=captured_total,
                        cancelled=cancelled,
                    )
                except PermissionError as err:
                    raise IncompleteTreeError(path=file_path, reason="denied") from err
                except FileNotFoundError:
                    raise SnapshotChanged(
                        "Files changed while scanning. Press r to retry."
                    ) from None
                except OSError as err:
                    raise IncompleteTreeError(path=file_path, reason="io") from err
                captured_total += len(data)
                fingerprint = hash_bytes(data)
                items.append(
                    CapturedFile(
                        relative_path=rel.as_posix(),
                        data=data,
                        fingerprint=fingerprint,
                    )
                )
            agg_hash = hash_captured_directory([(cf.relative_path, cf.fingerprint) for cf in items])
            if agg_hash != entry.content_hash:
                raise SnapshotChanged("Files changed while scanning. Press r to retry.")
            captured_files[key] = tuple(items)
        else:
            try:
                data = _read_capture_chunks(
                    root,
                    limit=limit,
                    already=captured_total,
                    cancelled=cancelled,
                )
            except PermissionError as err:
                raise IncompleteTreeError(path=root, reason="denied") from err
            except FileNotFoundError:
                raise SnapshotChanged("Files changed while scanning. Press r to retry.") from None
            except OSError as err:
                raise IncompleteTreeError(path=root, reason="io") from err
            captured_total += len(data)
            fingerprint = hash_bytes(data)
            if fingerprint != entry.content_hash:
                raise SnapshotChanged("Files changed while scanning. Press r to retry.")
            captured_files[key] = (
                CapturedFile(
                    relative_path=root.name,
                    data=data,
                    fingerprint=fingerprint,
                ),
            )

        # 4. Source reparse check
        if entry.parse is not None and entry.parse.source_path is not None:
            cf_tuple = captured_files[key]
            source_bytes: bytes | None = None
            if root.is_dir():
                rel_key: str | None = None
                try:
                    rel_key = (
                        Path(entry.parse.source_path).relative_to(entry.entrypoint_path).as_posix()
                    )
                except ValueError:
                    rel_key = None

                files_by_rel = {cf.relative_path: cf for cf in cf_tuple}
                if rel_key is not None and rel_key in files_by_rel:
                    source_bytes = files_by_rel[rel_key].data
                else:
                    source_p = Path(entry.parse.source_path)
                    for cf in cf_tuple:
                        check_cancelled(cancelled)
                        target_p = root / cf.relative_path
                        try:
                            if os.path.samefile(source_p, target_p):
                                source_bytes = cf.data
                                break
                        except OSError:
                            raise SnapshotChanged(
                                "Files changed while scanning. Press r to retry."
                            ) from None
                if source_bytes is None:
                    raise SnapshotChanged("Files changed while scanning. Press r to retry.")
            else:
                if not cf_tuple:
                    raise SnapshotChanged("Files changed while scanning. Press r to retry.")
                source_bytes = cf_tuple[0].data

            reparsed = parse_skill_bytes(source_bytes, source_path=entry.parse.source_path)
            if (
                reparsed.to_dict() != entry.parse.to_dict()
                or reparsed.body != entry.parse.body
                or reparsed.frontmatter != entry.parse.frontmatter
            ):
                raise SnapshotChanged("Files changed while scanning. Press r to retry.")

    # 5. Build scan and doctor, collect display paths & same locations
    check_cancelled(cancelled)
    scan_report = build_scan_report(norm_home, norm_cwd, index_1, registry_dict)
    check_cancelled(cancelled)
    doctor_report = run_doctor(
        norm_cwd,
        index=index_1,
        registry=registry_dict,
        resolved_controls=resolved_controls_map,
        cancelled=cancelled,
    )
    check_cancelled(cancelled)
    display_paths, same_locations = _collect_display_paths_and_locations(
        norm_home, norm_cwd, index_1, registry_dict, cancelled=cancelled
    )

    # 6. Validate before publication (second discovery pass)
    expected_by_canonical: dict[str, DiscoveredEntry] = {}
    for entry in index_1.entries:
        if entry.canonical.status is CanonicalStatus.OK and entry.canonical_path:
            expected_by_canonical[entry.canonical_path] = entry

    def validate_capture(
        entrypoint: Path,
        is_file: bool,
        canonical: CanonicalResult,
    ) -> _BuiltPayload | None:
        """Reuse a payload only after fresh bytes match the captured copy.

        Roots, links and file membership are enumerated freshly here. Any
        mismatch, uncertainty or unreadable probe returns ``None`` so discovery
        falls back to independent parsing and hashing.
        """
        check_cancelled(cancelled)
        if canonical.status is not CanonicalStatus.OK or canonical.resolved_path is None:
            return None
        expected = expected_by_canonical.get(canonical.resolved_path)
        if expected is None:
            raise SnapshotChanged("Files changed while scanning. Press r to retry.")
        if (
            expected.entrypoint_path != str(entrypoint)
            or expected.is_file != is_file
            or expected.canonical != canonical
            or not expected.traversal_complete
            or expected.content_hash is None
        ):
            raise SnapshotChanged("Files changed while scanning. Press r to retry.")
        captured = captured_files.get(canonical_key(expected))
        if captured is None:
            raise SnapshotChanged("Files changed while scanning. Press r to retry.")
        root = Path(canonical.resolved_path)

        def guard_growth(path: Path, expected_len: int) -> None:
            if limit is None:
                return
            try:
                fresh_size = path.stat().st_size
            except OSError:
                return
            if fresh_size > expected_len and captured_total + (fresh_size - expected_len) > limit:
                raise SnapshotChanged("Files changed while scanning. Press r to retry.")

        if root.is_dir():
            fresh_links: set[Path] = set()
            try:
                rel_paths = iter_files(root, cancelled=cancelled, links=fresh_links)
            except (IncompleteTreeError, OSError):
                return None
            check_cancelled(cancelled)
            fresh_inventory_links = tuple(sorted(link.as_posix() for link in fresh_links))
            if fresh_inventory_links != expected.inventory_links:
                raise SnapshotChanged("Files changed while scanning. Press r to retry.")
            if tuple(path.as_posix() for path in rel_paths) != tuple(
                cf.relative_path for cf in captured
            ):
                raise SnapshotChanged("Files changed while scanning. Press r to retry.")
            for rel, cf in zip(rel_paths, captured, strict=True):
                check_cancelled(cancelled)
                fresh_path = root / rel
                guard_growth(fresh_path, len(cf.data))
                if not _fresh_bytes_equal(fresh_path, cf.data, cancelled=cancelled):
                    return None
        else:
            if len(captured) != 1 or captured[0].relative_path != root.name:
                raise SnapshotChanged("Files changed while scanning. Press r to retry.")
            guard_growth(root, len(captured[0].data))
            if not _fresh_bytes_equal(root, captured[0].data, cancelled=cancelled):
                return None
        if expected.parse is None:
            if is_file:
                return None
            if any(cf.relative_path in ("SKILL.md", "skill.md") for cf in captured):
                return None
            validated_parse = None
        else:
            validated_parse = replace(
                expected.parse,
                frontmatter=copy.deepcopy(expected.parse.frontmatter),
            )
        return _BuiltPayload(
            parse=validated_parse,
            content_hash=expected.content_hash,
            traversal_complete=True,
            traversal_error=None,
            payload_bytes=sum(len(cf.data) for cf in captured),
            runnable_files=expected.runnable_files,
            inventory_files=expected.inventory_files,
            inventory_links=expected.inventory_links,
        )

    check_cancelled(cancelled)
    try:
        index_2 = live_discovery(
            cwd=cwd,
            registry=registry_dict,
            cancelled=cancelled,
            capture_validate=validate_capture,
            capture_limit=limit,
        )
    except SkillPayloadTooLarge as err:
        raise SnapshotChanged("Files changed while scanning. Press r to retry.") from err
    check_cancelled(cancelled)

    if index_1.home != index_2.home or index_1.cwd != index_2.cwd:
        raise SnapshotChanged("Files changed while scanning. Press r to retry.")

    if len(index_1.unreadable_roots) != len(index_2.unreadable_roots):
        raise SnapshotChanged("Files changed while scanning. Press r to retry.")

    for ur1, ur2 in zip(index_1.unreadable_roots, index_2.unreadable_roots, strict=True):
        if ur1 != ur2:
            raise SnapshotChanged("Files changed while scanning. Press r to retry.")

    if len(index_1.entries) != len(index_2.entries):
        raise SnapshotChanged("Files changed while scanning. Press r to retry.")

    for e1, e2 in zip(index_1.entries, index_2.entries, strict=True):
        if (
            e1.entrypoint_path != e2.entrypoint_path
            or e1.name != e2.name
            or e1.is_file != e2.is_file
            or e1.is_symlink != e2.is_symlink
            or e1.canonical != e2.canonical
            or e1.content_hash != e2.content_hash
            or e1.hits != e2.hits
            or e1.entrypoint_paths != e2.entrypoint_paths
            or e1.variant_label != e2.variant_label
            or e1.runnable_files != e2.runnable_files
            or e1.inventory_files != e2.inventory_files
            or e1.inventory_links != e2.inventory_links
        ):
            raise SnapshotChanged("Files changed while scanning. Press r to retry.")

        if (e1.parse is None) != (e2.parse is None):
            raise SnapshotChanged("Files changed while scanning. Press r to retry.")

        if (
            e1.parse is not None
            and e2.parse is not None
            and (
                e1.parse.to_dict() != e2.parse.to_dict()
                or e1.parse.body != e2.parse.body
                or e1.parse.frontmatter != e2.parse.frontmatter
                or e1.parse.source_path != e2.parse.source_path
            )
        ):
            raise SnapshotChanged("Files changed while scanning. Press r to retry.")

    # Rebuild scan and compare
    check_cancelled(cancelled)
    scan_2 = build_scan_report(norm_home, norm_cwd, index_2, registry_dict)
    if (
        scan_report.to_dict() != scan_2.to_dict()
        or scan_report.skills != scan_2.skills
        or scan_report.summary != scan_2.summary
        or scan_report.unreadable != scan_2.unreadable
    ):
        raise SnapshotChanged("Files changed while scanning. Press r to retry.")

    # Rebuild doctor and compare
    check_cancelled(cancelled)
    doctor_2 = run_doctor(
        norm_cwd,
        index=index_2,
        registry=registry_dict,
        resolved_controls=resolved_controls_map,
        cancelled=cancelled,
    )
    if doctor_report.to_dict() != doctor_2.to_dict() or doctor_report.findings != doctor_2.findings:
        raise SnapshotChanged("Files changed while scanning. Press r to retry.")

    # Rebuild display paths and locations and compare
    check_cancelled(cancelled)
    dp2, sl2 = _collect_display_paths_and_locations(
        norm_home, norm_cwd, index_2, registry_dict, cancelled=cancelled
    )
    if display_paths != dp2 or same_locations != sl2:
        raise SnapshotChanged("Files changed while scanning. Press r to retry.")

    # Reread configs and compare
    check_cancelled(cancelled)
    for path_str, ci in config_inputs.items():
        new_ci = _read_input_guarded(Path(path_str), cancelled=cancelled)
        if ci != new_ci:
            raise SnapshotChanged("Files changed while scanning. Press r to retry.")

    # Recheck mapping stability for resolved controls
    # (ensures canonical identities/targets are unchanged)
    for agent in registry_dict.values():
        check_cancelled(cancelled)
        new_ctrl = resolve_agent_controls(
            agent,
            norm_home,
            norm_cwd,
            config_inputs=config_inputs,
        )
        old_ctrl = resolved_controls_map.get(agent.id)
        if old_ctrl != new_ctrl:
            raise SnapshotChanged("Files changed while scanning. Press r to retry.")

    # 7. Check cancellation and effective-home agreement immediately before publication
    check_cancelled(cancelled)
    if paths.home() != norm_home:
        raise SnapshotChanged("Files changed while scanning. Press r to retry.")

    # Build owned containers
    frozen_entries: list[DiscoveredEntry] = []
    for entry in index_1.entries:
        frozen_parse = None
        if entry.parse is not None:
            frozen_parse = replace(
                entry.parse,
                frontmatter=copy.deepcopy(entry.parse.frontmatter),
            )
        frozen_entries.append(
            replace(
                entry,
                parse=frozen_parse,
                hits=tuple(entry.hits),
                entrypoint_paths=tuple(entry.entrypoint_paths),
            )
        )

    frozen_index = FrozenDiscoveryIndex(
        home=index_1.home,
        cwd=index_1.cwd,
        entries=tuple(frozen_entries),
        unreadable_roots=tuple(index_1.unreadable_roots),
    )

    owned_scan = replace(
        scan_report,
        skills=tuple(scan_report.skills),
        unreadable=tuple(copy.deepcopy(d) for d in scan_report.unreadable),
    )

    return SessionSnapshot(
        generation=generation,
        home=norm_home,
        cwd=norm_cwd,
        registry=tuple(registry_dict.values()),
        index=frozen_index,
        files=MappingProxyType(dict(captured_files)),
        config_inputs=MappingProxyType(dict(config_inputs)),
        disabled_overrides=MappingProxyType(dict(disabled_overrides)),
        display_paths=MappingProxyType(dict(display_paths)),
        same_locations=frozenset(same_locations),
        scan=owned_scan,
        doctor=doctor_report,
        resolved_controls=MappingProxyType(dict(resolved_controls_map)),
    )


def entry_for_path(snapshot: SessionSnapshot, key: str) -> DiscoveredEntry:
    """Find a discovered entry by canonical key in the frozen index."""
    entry = snapshot.index.entries_by_key.get(key)
    if entry is None:
        raise KeyError(f"unknown canonical key '{key}'")
    return entry


def snapshot_why(snapshot: SessionSnapshot, key: str, agent_id: str) -> ResolutionReport:
    """Resolve a skill entry for a specific agent using captured session state."""
    entry = entry_for_path(snapshot, key)
    registry_by_id = snapshot.registry_by_id
    if agent_id not in registry_by_id:
        known = ", ".join(sorted(registry_by_id))
        raise KeyError(f"unknown agent '{agent_id}'. Known agents: {known}")
    agent = registry_by_id[agent_id]
    lookup_name = lookup_name_for_entry(entry, agent)
    ctrl = (
        snapshot.resolved_controls.get(agent_id)
        if hasattr(snapshot, "resolved_controls") and snapshot.resolved_controls
        else None
    )
    overrides = (
        snapshot.disabled_overrides.get(agent_id)
        if hasattr(snapshot, "disabled_overrides") and snapshot.disabled_overrides
        else None
    )
    disp_paths = snapshot.display_paths if hasattr(snapshot, "display_paths") else None
    return resolve_skill(
        lookup_name,
        agent_id,
        snapshot.cwd,
        snapshot.home,
        index=snapshot.index,
        registry=registry_by_id,
        controls=ctrl,
        disabled_overrides=overrides if ctrl is None else None,
        display_paths=disp_paths,
    )


def snapshot_diff(snapshot: SessionSnapshot, key: str) -> DiffReport:
    """Build a unified diff report using the entry directory name and captured files."""
    entry = entry_for_path(snapshot, key)
    return build_diff_report(
        entry.name,
        snapshot.cwd,
        snapshot.home,
        index=snapshot.index,
        registry=dict(snapshot.registry_by_id),
        captured_files=snapshot.files,
    )


def snapshot_compare(snapshot: SessionSnapshot, agent_a: str, agent_b: str) -> CompareReport:
    """Compare two agents using captured index, registry, controls and display data."""
    registry_dict = dict(snapshot.registry_by_id)
    validate_compare_agents(agent_a, agent_b, registry_dict)
    return run_compare(
        agent_a,
        agent_b,
        cwd=snapshot.cwd,
        index=snapshot.index,
        registry=registry_dict,
        controls=getattr(snapshot, "resolved_controls", None),
        disabled_overrides=getattr(snapshot, "disabled_overrides", None),
        display_paths=getattr(snapshot, "display_paths", None),
    )


def snapshot_path(snapshot: SessionSnapshot, path: str) -> str:
    """Return stored display path or the literal string unchanged."""
    return snapshot.display_paths.get(path, path)


def snapshot_same_location(snapshot: SessionSnapshot, a: str, b: str) -> bool:
    """Return whether two paths refer to the same location without disk probes."""
    return a == b or (a, b) in snapshot.same_locations


__all__ = [
    "DEFAULT_MAX_SNAPSHOT_BYTES",
    "SnapshotChanged",
    "SnapshotTooLarge",
    "capture_session",
    "entry_for_path",
    "format_bytes",
    "snapshot_compare",
    "snapshot_diff",
    "snapshot_path",
    "snapshot_same_location",
    "snapshot_why",
]
