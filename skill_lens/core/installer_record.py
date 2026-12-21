"""Version 3 installer record checks for Doctor (issue #15).

The formats and algorithms here follow the pinned writer sources at
vercel-labs/skills commit fbf1a44bbc4ba991ba6efdba08580f82dbbb8c75. No network
access is used and no path named inside the record is opened or printed.
"""

from __future__ import annotations

import hashlib
import os
import re
import stat
import unicodedata
from collections import Counter
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from skill_lens.core import oscompat, paths
from skill_lens.core.cancellation import check_cancelled
from skill_lens.core.discovery import DiscoveredEntry, DiscoveryIndex
from skill_lens.core.snapshot_models import FrozenDiscoveryIndex
from skill_lens.core.system import installer_lockfile, read_json_guarded, shared_library
from skill_lens.models.doctor import DoctorFinding
from skill_lens.models.enums import Evidence, Scope, Severity
from skill_lens.models.parsing import CanonicalStatus

#: Exact filenames/directories excluded by the installer folder hash algorithm.
_EXCLUDED_FILES = frozenset({"metadata.json"})
_EXCLUDED_DIRS = frozenset({".git", "__pycache__", "__pypackages__"})
_HEX_40_OR_64 = re.compile(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}\Z")
_MARK_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_HASH_CHUNK_SIZE = 64 * 1024


def _safe_label(value: str) -> str:
    return _MARK_RE.sub("?", value)


def _trim_dots_hyphens(value: str) -> str:
    start = 0
    end = len(value)
    while start < end and value[start] in ".-":
        start += 1
    while end > start and value[end - 1] in ".-":
        end -= 1
    return value[start:end]


def _is_lmn(char: str) -> bool:
    return unicodedata.category(char)[0] in "LMN"


def _sanitize_non_ascii(normalized: str) -> str:
    cleaned_chars: list[str] = []
    in_dash = False
    for char in normalized:
        if _is_lmn(char):
            cleaned_chars.append(char)
            in_dash = False
        elif not in_dash:
            cleaned_chars.append("-")
            in_dash = True
    cleaned = "".join(cleaned_chars)
    # Drop orphan combining marks and trim hyphens at the boundaries, matching
    # the upstream sanitizer for ordinary non-ASCII names.
    result_chars: list[str] = []
    at_start = True
    for char in cleaned:
        if char == "-":
            result_chars.append(char)
            at_start = True
            continue
        is_mark = unicodedata.category(char).startswith("M")
        if at_start and is_mark:
            continue
        result_chars.append(char)
        at_start = False
    cleaned = "".join(result_chars).strip("-")
    out = ""
    byte_len = 0
    for char in cleaned:
        size = len(char.encode("utf-8"))
        if byte_len + size > 255:
            break
        out += char
        byte_len += size
    return out.rstrip("-")


def sanitize_name(name: str) -> str:
    """Python rendering of the pinned installer ``sanitizeName`` function."""
    normalized = unicodedata.normalize("NFC", name.lower())
    ascii_replaced = re.sub(r"[^a-z0-9._]+", "-", normalized)
    sanitized = _trim_dots_hyphens(ascii_replaced)
    if any(char in "abcdefghijklmnopqrstuvwxyz0123456789" for char in sanitized):
        return sanitized[:255]
    non_ascii = _sanitize_non_ascii(normalized)
    return non_ascii or sanitized[:255] or "unnamed-skill"


def _excluded(name: str, is_dir: bool) -> bool:
    return name in _EXCLUDED_FILES or (is_dir and name in _EXCLUDED_DIRS)


def _link_target_allowed(root: str, target: str) -> bool:
    root_n = os.path.normpath(root)
    target_n = os.path.normpath(target)
    if target_n != root_n and not target_n.startswith(root_n + os.sep):
        return False
    relative = os.path.relpath(target_n, root_n)
    return not any(part.lower() == ".git" for part in re.split(r"[\\/]", relative))


def _entry_is_link(entry: Any, full_path: Path) -> bool:
    """Classify a DirEntry as a symlink or Windows junction, including Python 3.11.

    Reparse metadata that cannot be read is propagated, so callers report the
    fingerprint as unverified instead of guessing whether to descend.
    """
    if entry.is_symlink():
        return True
    junction_method = getattr(entry, "is_junction", None)
    if callable(junction_method) and junction_method():
        return True
    if getattr(entry, "st_reparse_tag", 0) == oscompat.IO_REPARSE_TAG_MOUNT_POINT:
        return True
    stat_method = getattr(entry, "stat", None)
    if callable(stat_method):
        entry_stat = stat_method(follow_symlinks=False)
        if oscompat.is_link_stat(entry_stat):
            return True
        if getattr(entry_stat, "st_reparse_tag", 0) == oscompat.IO_REPARSE_TAG_MOUNT_POINT:
            return True
    if oscompat.is_junction(full_path):
        return True
    if os.name == "nt":
        return oscompat.is_link_stat(os.lstat(full_path))
    return False


def _open_regular_file(path: Path, *, boundary_root: str | None, follow_final: bool) -> Any:
    raw = str(path)
    if follow_final:
        target = os.path.realpath(raw)
    else:
        target = raw
        if os.path.islink(target):
            raise OSError(f"unexpected symbolic link: {raw}")
    if boundary_root is not None:
        real = os.path.realpath(raw)
        if not _link_target_allowed(boundary_root, real):
            raise OSError(f"file resolves outside the skill folder: {raw}")
    try:
        precheck = os.stat(target) if follow_final else os.lstat(target)
    except OSError:
        raise
    if not stat.S_ISREG(precheck.st_mode):
        raise OSError(f"not a regular file: {raw}")
    descriptor = os.open(
        target,
        os.O_RDONLY
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0),
    )
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            raise OSError(f"not a regular file: {raw}")
        return os.fdopen(descriptor, "rb")
    except BaseException:
        os.close(descriptor)
        raise


def _collect_installer_files(
    directory: Path,
    real_dir: str,
    prefix: str,
    root: str,
    ancestors: frozenset[str],
    out: list[str],
    *,
    cancelled: Callable[[], bool] | None = None,
) -> None:
    check_cancelled(cancelled)
    if real_dir in ancestors:
        return
    branch = ancestors | {real_dir}
    try:
        iterator = os.scandir(directory)
    except OSError:
        raise
    with iterator:
        for entry in iterator:
            check_cancelled(cancelled)
            name = entry.name
            full = directory / name
            relative = prefix + name
            is_dir_nofollow = entry.is_dir(follow_symlinks=False)
            if _excluded(name, is_dir_nofollow):
                continue
            is_link = _entry_is_link(entry, full)
            if is_link:
                target = os.path.realpath(str(full))
                if not _link_target_allowed(root, target):
                    continue
                try:
                    target_stat = os.stat(target)
                except FileNotFoundError:
                    continue
                is_dir = stat.S_ISDIR(target_stat.st_mode)
                if not is_dir and not stat.S_ISREG(target_stat.st_mode):
                    continue
                if is_dir and _excluded(name, True):
                    continue
                child_real = target
            elif is_dir_nofollow:
                is_dir = True
                child_real = os.path.join(real_dir, name)
            elif entry.is_file(follow_symlinks=False):
                is_dir = False
                child_real = ""
            else:
                continue
            if is_dir:
                _collect_installer_files(
                    full,
                    child_real,
                    f"{relative}/",
                    root,
                    branch,
                    out,
                    cancelled=cancelled,
                )
            else:
                out.append(relative)


def _hash_installer_folder_file(
    hasher: Any,
    relative: str,
    full_path: Path,
    root: str,
    *,
    cancelled: Callable[[], bool] | None = None,
) -> None:
    check_cancelled(cancelled)
    with _open_regular_file(full_path, boundary_root=root, follow_final=True) as handle:
        raw_len = 0
        crlf_count = 0
        has_nul = False
        previous_cr = False
        while True:
            check_cancelled(cancelled)
            chunk = handle.read(_HASH_CHUNK_SIZE)
            if not chunk:
                break
            raw_len += len(chunk)
            if b"\x00" in chunk:
                has_nul = True
            crlf_count += chunk.count(b"\r\n")
            if previous_cr and chunk.startswith(b"\n"):
                crlf_count += 1
            previous_cr = chunk.endswith(b"\r")
        normalize = not has_nul and crlf_count > 0
        normalized_len = raw_len - crlf_count if normalize else raw_len
        hasher.update("/".join(relative.split("\\")).encode("utf-8"))
        hasher.update(b"\0")
        hasher.update(str(normalized_len).encode("ascii"))
        hasher.update(b"\0")
        handle.seek(0)
        written = 0
        if normalize:
            pending_cr = b""
            while True:
                check_cancelled(cancelled)
                chunk = handle.read(_HASH_CHUNK_SIZE)
                if not chunk:
                    break
                data = pending_cr + chunk
                pending_cr = b""
                if data.endswith(b"\r"):
                    pending_cr = b"\r"
                    data = data[:-1]
                normalized = b"\n".join(data.split(b"\r\n"))
                hasher.update(normalized)
                written += len(normalized)
            if pending_cr:
                hasher.update(pending_cr)
                written += 1
        else:
            while True:
                check_cancelled(cancelled)
                chunk = handle.read(_HASH_CHUNK_SIZE)
                if not chunk:
                    break
                hasher.update(chunk)
                written += len(chunk)
        if written != normalized_len:
            raise OSError("skill file changed while hashing")


def installer_skill_folder_hash(
    skill_dir: Path, *, cancelled: Callable[[], bool] | None = None
) -> str:
    """Compute the installer's folder hash (``hashSkillFiles``) for one folder."""
    check_cancelled(cancelled)
    root = os.path.realpath(str(skill_dir))
    files: list[str] = []
    _collect_installer_files(
        skill_dir,
        root,
        "",
        root,
        frozenset(),
        files,
        cancelled=cancelled,
    )
    files.sort(key=lambda item: item.encode("utf-8"))
    hasher = hashlib.sha256()
    for relative in files:
        check_cancelled(cancelled)
        _hash_installer_folder_file(
            hasher,
            relative,
            skill_dir / relative,
            root,
            cancelled=cancelled,
        )
    return hasher.hexdigest()


def _git_object_hash(kind: str, payload: bytes, algorithm: str) -> bytes:
    header = f"{kind} {len(payload)}\0".encode("ascii")
    hasher = hashlib.new(algorithm)
    hasher.update(header)
    hasher.update(payload)
    return hasher.digest()


def _git_blob_hash_file(
    path: Path,
    algorithm: str,
    *,
    root: str,
    cancelled: Callable[[], bool] | None = None,
) -> bytes:
    check_cancelled(cancelled)
    with _open_regular_file(path, boundary_root=root, follow_final=False) as handle:
        size = os.fstat(handle.fileno()).st_size
        hasher = hashlib.new(algorithm)
        hasher.update(f"blob {size}\0".encode("ascii"))
        read = 0
        while True:
            check_cancelled(cancelled)
            chunk = handle.read(_HASH_CHUNK_SIZE)
            if not chunk:
                break
            read += len(chunk)
            hasher.update(chunk)
        if read != size:
            raise OSError("skill file changed while hashing")
        return hasher.digest()


def _git_tree_hash(
    directory: Path,
    algorithm: str,
    *,
    root: str,
    cancelled: Callable[[], bool] | None = None,
) -> bytes:
    check_cancelled(cancelled)
    entries: list[tuple[bytes, str, bytes]] = []
    with os.scandir(directory) as iterator:
        for entry in iterator:
            check_cancelled(cancelled)
            name = entry.name
            if name == ".git":
                continue
            full = directory / name
            name_bytes = name.encode("utf-8")
            if _entry_is_link(entry, full):
                target = os.fsencode(oscompat.strip_extended_prefix(os.readlink(full)))
                blob = _git_object_hash("blob", target, algorithm)
                entries.append((name_bytes, "120000", name_bytes + b"\0" + blob))
                continue
            if entry.is_dir(follow_symlinks=False):
                sub = _git_tree_hash(full, algorithm, root=root, cancelled=cancelled)
                entries.append((name_bytes + b"/", "40000", name_bytes + b"\0" + sub))
                continue
            if entry.is_file(follow_symlinks=False):
                try:
                    mode = "100755" if os.lstat(full).st_mode & 0o111 else "100644"
                except OSError:
                    mode = "100644"
                blob = _git_blob_hash_file(full, algorithm, root=root, cancelled=cancelled)
                entries.append((name_bytes, mode, name_bytes + b"\0" + blob))
    entries.sort(key=lambda item: item[0])
    body = b"".join(mode.encode("ascii") + b" " + raw for _sort, mode, raw in entries)
    return _git_object_hash("tree", body, algorithm)


def git_tree_hash(
    skill_dir: Path, algorithm: str, *, cancelled: Callable[[], bool] | None = None
) -> str:
    """Compute a Git tree object id from observed files (exact equivalence check)."""
    root = os.path.realpath(str(skill_dir))
    return _git_tree_hash(skill_dir, algorithm, root=root, cancelled=cancelled).hex()


def _library_unreadable(index: DiscoveryIndex | FrozenDiscoveryIndex, shared_real: str) -> bool:
    shared_n = os.path.normcase(os.path.normpath(shared_real))
    for root in index.unreadable_roots:
        if root.detail == "depth_limit_truncated":
            continue
        try:
            path_n = os.path.normcase(os.path.normpath(os.path.realpath(root.path)))
        except OSError:
            continue
        if shared_n == path_n or shared_n.startswith(path_n.rstrip(os.sep) + os.sep):
            return True
    return False


def _direct_child_name(path: str | None, shared_real: str) -> str | None:
    if not path:
        return None
    candidate = os.path.normpath(path)
    shared_n = os.path.normpath(shared_real)
    parent = os.path.dirname(candidate)
    try:
        parent_real = os.path.realpath(parent)
    except OSError:
        parent_real = parent
    if os.path.normcase(os.path.normpath(parent_real)) != os.path.normcase(shared_n):
        return None
    return os.path.basename(candidate)


def _entry_shared_folders(entry: DiscoveredEntry, shared_real: str) -> set[str]:
    folders: set[str] = set()
    paths: list[str | None] = [
        entry.canonical_path,
        entry.entrypoint_path,
        *entry.entrypoint_paths,
        *(hit.entrypoint_path for hit in entry.hits),
    ]
    for path in paths:
        folder = _direct_child_name(path, shared_real)
        if folder:
            folders.add(folder)
    return folders


def _user_placement_names(entry: DiscoveredEntry) -> set[str]:
    """Names of this entry's actual global placement paths, never frontmatter."""
    names: set[str] = set()
    for hit in entry.hits:
        if hit.scope is not Scope.USER:
            continue
        path = hit.entrypoint_path or entry.entrypoint_path
        if not path:
            continue
        candidate = Path(path)
        if candidate.name:
            names.add(candidate.name)
        if entry.is_file and candidate.suffix.lower() == ".md" and candidate.stem:
            names.add(candidate.stem)
    return names


def installer_record_findings(
    index: DiscoveryIndex | FrozenDiscoveryIndex,
    home: Path,
    *,
    cancelled: Callable[[], bool] | None = None,
) -> list[DoctorFinding]:
    """Advisory checks for a valid version 3 global installer record."""
    check_cancelled(cancelled)
    lockfile = installer_lockfile(home)
    value, error = read_json_guarded(lockfile)
    if error is not None:
        return []
    shown_lock = paths.display(lockfile)
    if (
        not isinstance(value, dict)
        or value.get("version") != 3
        or isinstance(value.get("version"), bool)
        or not isinstance(value.get("skills"), dict)
    ):
        return [
            DoctorFinding(
                code="installer_record_unverified",
                severity=Severity.WARNING,
                message=(
                    f"'{shown_lock}' is not a recognized version 3 installer record; "
                    "installed copies were not compared."
                ),
                rule_id="doctor_installer_record",
                evidence=Evidence.DOCUMENTED,
                path=shown_lock,
                detail="unexpected_format",
            )
        ]

    shared = shared_library(home)
    shared_real = os.path.realpath(str(shared))
    shared_label = paths.display(str(shared))
    findings: list[DoctorFinding] = []
    if _library_unreadable(index, shared_real):
        findings.append(
            DoctorFinding(
                code="installer_record_unverified",
                severity=Severity.WARNING,
                message=(
                    f"Shared library '{_safe_label(shared_label)}' cannot be read; "
                    "recorded installations and unrecorded copies could not be verified."
                ),
                rule_id="doctor_installer_record",
                evidence=Evidence.DOCUMENTED,
                path=shared_label,
                detail="shared_library_unreadable",
            )
        )
        return findings

    observed_shared: dict[str, list[DiscoveredEntry]] = {}
    observed_shared_keys: dict[str, set[str]] = {}
    for entry in index.entries:
        entry_key = entry.canonical_path or entry.entrypoint_path
        for folder in _entry_shared_folders(entry, shared_real):
            seen = observed_shared_keys.setdefault(folder, set())
            if entry_key in seen:
                continue
            seen.add(entry_key)
            observed_shared.setdefault(folder, []).append(entry)

    skills = value["skills"]
    keys = sorted(str(key) for key in skills)
    folder_by_key: dict[str, str] = {}
    for key in keys:
        folder_by_key[key] = sanitize_name(key) if key.strip() else ""
    folder_counts = Counter(folder for folder in folder_by_key.values() if folder)
    recorded_folders: set[str] = set()

    def verify_entry(
        record_key: str,
        record_entry: Mapping[str, Any],
        observed: DiscoveredEntry,
        shown_default: str,
    ) -> list[DoctorFinding]:
        check_cancelled(cancelled)
        shown = paths.display(observed.canonical_path or observed.entrypoint_path)
        shown_safe = _safe_label(shown or shown_default)

        def unreadable_fingerprint() -> list[DoctorFinding]:
            return [
                DoctorFinding(
                    code="installer_skill_unverified",
                    severity=Severity.WARNING,
                    message=(
                        f"'{shown_safe}' could not be read; its installer fingerprint "
                        "was not verified."
                    ),
                    rule_id="doctor_installer_record",
                    evidence=Evidence.DOCUMENTED,
                    path=shown,
                    detail="inconclusive_read",
                )
            ]

        if observed.canonical.status is not CanonicalStatus.OK or not observed.traversal_complete:
            return [
                DoctorFinding(
                    code="installer_skill_unverified",
                    severity=Severity.WARNING,
                    message=(
                        f"'{shown_safe}' could not be read completely; its installer "
                        "fingerprint was not verified."
                    ),
                    rule_id="doctor_installer_record",
                    evidence=Evidence.DOCUMENTED,
                    path=shown,
                    detail="inconclusive_read",
                )
            ]
        recorded = record_entry["skillFolderHash"]
        source_type = record_entry["sourceType"]
        if not recorded:
            return [
                DoctorFinding(
                    code="installer_skill_unverified",
                    severity=Severity.WARNING,
                    message=(
                        f"'{shown_safe}' has no recorded folder fingerprint and "
                        "could not be verified."
                    ),
                    rule_id="doctor_installer_record",
                    evidence=Evidence.DOCUMENTED,
                    path=shown,
                    detail="missing_fingerprint",
                )
            ]
        if not isinstance(recorded, str) or not _HEX_40_OR_64.fullmatch(recorded):
            return [
                DoctorFinding(
                    code="installer_skill_unverified",
                    severity=Severity.WARNING,
                    message=(
                        f"'{shown_safe}' has an unsupported installer fingerprint format "
                        "and could not be verified."
                    ),
                    rule_id="doctor_installer_record",
                    evidence=Evidence.DOCUMENTED,
                    path=shown,
                    detail="unsupported_fingerprint",
                )
            ]
        recorded_lower = recorded.lower()
        root = Path(observed.canonical_path or observed.entrypoint_path)
        if len(recorded_lower) == 40:
            try:
                git_sha1 = git_tree_hash(root, "sha1", cancelled=cancelled)
            except OSError:
                return unreadable_fingerprint()
            if git_sha1 == recorded_lower:
                return []
            return [
                DoctorFinding(
                    code="installer_skill_unverified",
                    severity=Severity.WARNING,
                    message=(
                        f"'{shown_safe}' is recorded with a Git tree ID; exact equivalence "
                        "with the installed files could not be established."
                    ),
                    rule_id="doctor_installer_record",
                    evidence=Evidence.DOCUMENTED,
                    path=shown,
                    detail="git_tree_unverified",
                )
            ]
        # 64 lowercase/uppercase hex digits.
        if source_type == "github":
            try:
                git_sha256 = git_tree_hash(root, "sha256", cancelled=cancelled)
            except OSError:
                git_sha256 = ""
            if git_sha256 == recorded_lower:
                return []
            try:
                folder_hash = installer_skill_folder_hash(root, cancelled=cancelled)
            except OSError:
                return unreadable_fingerprint()
            if folder_hash == recorded_lower:
                return []
            return [
                DoctorFinding(
                    code="installer_skill_unverified",
                    severity=Severity.WARNING,
                    message=(
                        f"'{shown_safe}' has a Git tree ID or unsupported fingerprint that "
                        "could not be matched to the installed files."
                    ),
                    rule_id="doctor_installer_record",
                    evidence=Evidence.DOCUMENTED,
                    path=shown,
                    detail="git_tree_unverified",
                )
            ]
        try:
            folder_hash = installer_skill_folder_hash(root, cancelled=cancelled)
        except OSError:
            return unreadable_fingerprint()
        if source_type in ("local", "download", "git", "gitlab"):
            if folder_hash == recorded_lower:
                return []
            return [
                DoctorFinding(
                    code="installer_content_mismatch",
                    severity=Severity.WARNING,
                    message=(
                        f"'{shown_safe}' contents differ from the installer's recorded folder hash."
                    ),
                    rule_id="doctor_installer_record",
                    evidence=Evidence.DOCUMENTED,
                    path=shown,
                    detail="content_mismatch",
                    suggestion=(
                        "If you did not edit this skill yourself, reinstall it with your installer."
                    ),
                )
            ]
        if folder_hash == recorded_lower:
            return []
        return [
            DoctorFinding(
                code="installer_skill_unverified",
                severity=Severity.WARNING,
                message=(
                    f"'{shown_safe}' uses an unsupported installer source type or fingerprint "
                    "and could not be verified."
                ),
                rule_id="doctor_installer_record",
                evidence=Evidence.DOCUMENTED,
                path=shown,
                detail="unsupported_source",
            )
        ]

    for key in keys:
        check_cancelled(cancelled)
        raw_entry = skills.get(key)
        folder = folder_by_key[key]
        expected_path = shared / folder if folder else shared
        shown_expected = paths.display(str(expected_path))
        if folder:
            recorded_folders.add(folder)
        if not key.strip() or not isinstance(raw_entry, dict):
            findings.append(
                DoctorFinding(
                    code="installer_skill_unverified",
                    severity=Severity.WARNING,
                    message=(
                        f"'{_safe_label(shown_expected)}' has a malformed or empty installer "
                        "record entry and could not be verified."
                    ),
                    rule_id="doctor_installer_record",
                    evidence=Evidence.DOCUMENTED,
                    path=shown_expected,
                    detail="malformed_entry",
                )
            )
            continue
        source_type = raw_entry.get("sourceType")
        recorded_hash = raw_entry.get("skillFolderHash")
        install_mode = raw_entry.get("installMode")
        valid_shape = (
            isinstance(source_type, str)
            and bool(source_type)
            and isinstance(recorded_hash, str)
            and (install_mode is None or install_mode == "copy")
        )
        if not valid_shape:
            findings.append(
                DoctorFinding(
                    code="installer_skill_unverified",
                    severity=Severity.WARNING,
                    message=(
                        f"'{_safe_label(shown_expected)}' has an unsupported installer record "
                        "entry shape and could not be verified."
                    ),
                    rule_id="doctor_installer_record",
                    evidence=Evidence.DOCUMENTED,
                    path=shown_expected,
                    detail="malformed_entry",
                )
            )
            continue
        if folder_counts[folder] > 1:
            findings.append(
                DoctorFinding(
                    code="installer_skill_unverified",
                    severity=Severity.WARNING,
                    message=(
                        f"'{_safe_label(shown_expected)}' collides with another installer "
                        "record name after sanitizing; it could not be verified."
                    ),
                    rule_id="doctor_installer_record",
                    evidence=Evidence.DOCUMENTED,
                    path=shown_expected,
                    detail="name_collision",
                )
            )
            continue
        if install_mode == "copy":
            matches = [entry for entry in index.entries if folder in _user_placement_names(entry)]
            # De-duplicate copies reached through aliases by canonical key.
            unique: dict[str, DiscoveredEntry] = {}
            for entry in matches:
                unique.setdefault(entry.canonical_path or entry.entrypoint_path, entry)
            if not unique:
                findings.append(
                    DoctorFinding(
                        code="installer_skill_unverified",
                        severity=Severity.WARNING,
                        message=(
                            f"'{_safe_label(shown_expected)}' is recorded as a copy-only install; "
                            "no matching global placement could be verified, so its agent "
                            "placement is not recorded and absence cannot be proven."
                        ),
                        rule_id="doctor_installer_record",
                        evidence=Evidence.DOCUMENTED,
                        path=shown_expected,
                        detail="copy_only_unverified",
                    )
                )
            else:
                for entry in unique.values():
                    findings.extend(verify_entry(key, raw_entry, entry, shown_expected))
            continue
        observed = observed_shared.get(folder, [])
        if not observed:
            findings.append(
                DoctorFinding(
                    code="installer_missing_skill",
                    severity=Severity.WARNING,
                    message=(
                        f"'{_safe_label(shown_expected)}' is listed in the installer record "
                        "but is missing from the shared library."
                    ),
                    rule_id="doctor_installer_record",
                    evidence=Evidence.DOCUMENTED,
                    path=shown_expected,
                    detail="missing_installation",
                    suggestion=(
                        "Reinstall the missing skill with your installer, or update its record."
                    ),
                )
            )
            continue
        for entry in observed:
            findings.extend(verify_entry(key, raw_entry, entry, shown_expected))

    for folder in sorted(observed_shared):
        check_cancelled(cancelled)
        if folder in recorded_folders:
            continue
        for entry in observed_shared[folder]:
            check_cancelled(cancelled)
            shown = paths.display(entry.canonical_path or entry.entrypoint_path)
            findings.append(
                DoctorFinding(
                    code="installer_unrecorded_skill",
                    severity=Severity.INFO,
                    message=(
                        f"'{_safe_label(shown)}' is in the shared library but is not listed "
                        "in the installer record."
                    ),
                    rule_id="doctor_installer_record",
                    evidence=Evidence.DOCUMENTED,
                    path=shown,
                    detail="unrecorded",
                )
            )
    return findings


__all__ = [
    "git_tree_hash",
    "installer_record_findings",
    "installer_skill_folder_hash",
    "sanitize_name",
]
