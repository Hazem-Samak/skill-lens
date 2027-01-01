"""Small platform helpers that keep Windows in step with macOS and Linux.

Every decision that differs by operating system lives here as a small
function that takes the platform as a parameter, so both branches can be
tested on every operating system. On macOS and Linux each helper does exactly
what the code did before Windows support existed.

* **Links.** Windows has a second kind of folder link, the *junction* (made
  with ``mklink /J`` and used by the ``skills`` installer). Python does not
  call a junction a symlink, so :func:`is_link` treats both as a link.
* **Walks.** :func:`walk` is :func:`os.walk`; on Windows it additionally
  refuses to descend a junction, exactly as ``os.walk`` already refuses to
  descend a directory symlink.
* **Consoles.** :func:`is_real_console` tells a real Windows console from a
  pipe, a file or ``NUL`` by the stream's raw object, not by ``isatty()``.
* **System roots.** :func:`system_root_folder` turns a registry system root
  (``/etc/...`` or ``%ProgramData%/...``) into a real folder.
"""

from __future__ import annotations

import ntpath
import os
import stat
import sys
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

# ``IO_REPARSE_TAG_MOUNT_POINT``: the reparse tag of a junction (and of a
# mounted volume folder). Python 3.11+ reports it in ``lstat().st_reparse_tag``.
IO_REPARSE_TAG_MOUNT_POINT = 0xA0000003

# The registry text that names Windows' shared program-data folder.
PROGRAM_DATA_PREFIX = "%ProgramData%"
_DEFAULT_PROGRAM_DATA = "C:\\ProgramData"


# --- Links -------------------------------------------------------------------


def is_link_stat(st: Any, platform: str = sys.platform) -> bool:
    """True when an ``lstat()`` result describes a symlink or, on Windows, a junction."""
    if stat.S_ISLNK(st.st_mode):
        return True
    if platform == "win32":
        return getattr(st, "st_reparse_tag", 0) == IO_REPARSE_TAG_MOUNT_POINT
    return False


def _is_junction(path: str | os.PathLike[str], platform: str = sys.platform) -> bool:
    """Whether ``lstat`` reports a Windows junction; may raise if it cannot be read."""
    if platform != "win32":
        return False
    st = os.lstat(path)
    return not stat.S_ISLNK(st.st_mode) and is_link_stat(st, platform)


def is_junction(path: str | os.PathLike[str], platform: str = sys.platform) -> bool:
    """True only for a Windows junction (never on macOS/Linux).

    A path whose metadata cannot be read is not reported as a junction;
    :func:`prune_junctions` prunes such an unknown child instead of walking it.
    """
    try:
        return _is_junction(path, platform)
    except (OSError, ValueError):
        return False


def is_link(path: Path, platform: str = sys.platform) -> bool:
    """The one "is this a link?" test: a symlink anywhere, or a Windows junction.

    On macOS/Linux this is exactly ``path.is_symlink()``.
    """
    if path.is_symlink():
        return True
    return is_junction(path, platform)


def strip_extended_prefix(target: str, platform: str = sys.platform) -> str:
    """Remove the ``\\\\?\\`` prefix ``os.readlink`` puts on a junction target.

    Only the drive form (``\\\\?\\C:\\...`` -> ``C:\\...``) and the UNC form
    (``\\\\?\\UNC\\server\\share`` -> ``\\\\server\\share``) are rewritten; a
    ``\\\\?\\Volume{...}`` target is left as it is. Unchanged off Windows.
    """
    if platform != "win32" or not target.startswith("\\\\?\\"):
        return target
    rest = target[4:]
    if rest[:4].upper() == "UNC\\":
        return "\\\\" + rest[4:]
    if len(rest) >= 2 and rest[1] == ":" and rest[0].isalpha():
        return rest
    return target


def link_cycle_key(
    st: Any, path: str | os.PathLike[str], platform: str = sys.platform
) -> tuple[int, int] | tuple[int, int, str]:
    """The key the canonicalize cycle guard records for one link.

    ``(device, inode)`` everywhere. Windows reports a file ID of 0 on some
    file systems (FAT, some network shares); there the normalised path joins
    the key so two different links are never mistaken for a loop.
    """
    if platform == "win32" and st.st_ino == 0:
        return (st.st_dev, st.st_ino, ntpath.normcase(ntpath.abspath(os.fspath(path))))
    return (st.st_dev, st.st_ino)


def unresolvable_link_reason(path: str | os.PathLike[str]) -> str | None:
    """``None`` for a live folder link, else the incomplete-tree reason.

    The reasons are the ones the matching directory symlink gives on
    macOS/Linux: ``disappeared`` (broken), ``denied`` (unreadable) and ``io``
    (anything else, such as a link that points at itself).
    """
    try:
        os.stat(path)
    except PermissionError:
        return "denied"
    except FileNotFoundError:
        return "disappeared"
    except OSError:
        return "io"
    return None


def read_error_reason(
    err: OSError, path: str | os.PathLike[str], platform: str = sys.platform
) -> str:
    """The incomplete-tree reason for an error raised while reading ``path`` as a file.

    ``denied`` for :class:`PermissionError`, ``disappeared`` for
    :class:`FileNotFoundError`, ``io`` for anything else -- exactly the
    mapping macOS/Linux have always used.

    Windows adds one case. A *directory symlink* that cannot be resolved
    (broken, or pointing at itself) is not a folder to :func:`os.walk`, so it
    is listed as a file. Opening it as a file then fails with "access denied"
    whatever is wrong with it, where macOS/Linux report "not found" or "too
    many levels of links". For such a link the reason comes from
    :func:`unresolvable_link_reason` instead, so the tree is reported
    incomplete for the same reason on every platform.
    """
    if isinstance(err, PermissionError):
        if platform == "win32":
            try:
                link = is_link_stat(os.lstat(path), platform)
            except (OSError, ValueError):
                link = False
            if link:
                return unresolvable_link_reason(path) or "denied"
        return "denied"
    if isinstance(err, FileNotFoundError):
        return "disappeared"
    return "io"


def prune_junctions(
    dirpath: str | os.PathLike[str],
    dirnames: list[str],
    platform: str = sys.platform,
    *,
    onerror: Callable[[OSError], None] | None = None,
) -> list[str]:
    """Remove Windows junctions from an ``os.walk`` ``dirnames`` list.

    Returns the junction names removed. ``os.walk`` never descends a directory
    symlink; this gives a junction the same treatment. A child whose metadata
    cannot be read is pruned too -- descending it would guess at an unknown
    target -- and is reported to ``onerror`` with its path when a callback is
    given. A no-op off Windows.
    """
    if platform != "win32":
        return []
    junctions: list[str] = []
    kept_count = 0
    for name in dirnames:
        child = os.path.join(dirpath, name)
        try:
            junction = _is_junction(child, platform)
        except OSError as err:
            if err.filename is None:
                err.filename = os.fspath(child)
            if onerror is not None:
                onerror(err)
            continue
        if junction:
            junctions.append(name)
            continue
        dirnames[kept_count] = name
        kept_count += 1
    del dirnames[kept_count:]
    return junctions


def walk(
    top: str | os.PathLike[str],
    platform: str = sys.platform,
    *,
    onerror: Callable[[OSError], None] | None = None,
) -> Iterator[tuple[str, list[str], list[str]]]:
    """:func:`os.walk` that, on Windows, does not descend junctions either.

    The caller still sees each junction in ``dirnames`` (as it sees a
    directory symlink on macOS/Linux); it is pruned only after the caller has
    looked at the step, just before ``os.walk`` would descend it. A child whose
    metadata cannot be read is pruned the same way, so no walk guesses at an
    unknown target.
    """
    for dirpath, dirnames, filenames in os.walk(top, onerror=onerror):
        yield dirpath, dirnames, filenames
        prune_junctions(dirpath, dirnames, platform, onerror=onerror)


# --- Home folder ---------------------------------------------------------------


def env_home(environ: Mapping[str, str], platform: str = sys.platform) -> Path:
    """The user's home folder from the environment alone (never the sandbox).

    Windows agents (Node's ``os.homedir()``, Rust's home lookup) use the user
    profile, so ``USERPROFILE`` wins there, then ``HOME``. macOS/Linux keep
    ``HOME``, else ``~``.
    """
    if platform == "win32":
        for key in ("USERPROFILE", "HOME"):
            value = environ.get(key)
            if value:
                return Path(value)
        return Path("~").expanduser()
    return Path(environ.get("HOME", "~")).expanduser()


def expand_user(
    path: Path,
    environ: Mapping[str, str] | None = None,
    platform: str = sys.platform,
) -> Path:
    """Expand a leading ``~`` the way :func:`env_home` names the home folder.

    On macOS/Linux this is ``path.expanduser()`` unchanged (including
    ``~user`` forms and its refusals). On Windows a bare ``~`` or ``~/...``
    goes through :func:`env_home`, so ``~`` and the un-sandboxed home can
    never name different folders.
    """
    if platform != "win32":
        return path.expanduser()
    parts = path.parts
    if parts and parts[0] == "~":
        home = env_home(os.environ if environ is None else environ, platform)
        return home.joinpath(*parts[1:])
    return path.expanduser()


def is_display_form(path: object, platform: str = sys.platform) -> bool:
    """True for text that is already a ``~`` display form, on Windows only.

    ``paths.display`` may be handed its own output (``~/a/b``). macOS/Linux
    already return it unchanged; on Windows ``Path`` would rewrite the ``/``
    as ``\\``, so the text is recognised and passed through instead.
    """
    if platform != "win32" or not isinstance(path, str):
        return False
    return path == "~" or path.startswith("~/")


def unreadable_cause(platform: str = sys.platform) -> str:
    """Why the operating system may refuse to list a folder, in plain words.

    macOS/Linux keep the text Doctor has always printed. Windows has no
    privacy protection of that kind: a refusal there is an access-control
    (permissions) denial.
    """
    if platform == "win32":
        return "access is denied (permissions)"
    return "macOS privacy protection or file permissions"


# --- System roots ----------------------------------------------------------------


def root_applies_to_platform(path_text: str, platform: str = sys.platform) -> bool:
    """Whether a registry root path is meaningful on ``platform``.

    Decided from the path text alone: ``/...`` is a Unix system folder and is
    dropped on Windows; ``%ProgramData%...`` is a Windows system folder and is
    dropped everywhere else. Home-relative roots apply everywhere.
    """
    if path_text.startswith("/"):
        return platform != "win32"
    if path_text.startswith(PROGRAM_DATA_PREFIX):
        return platform == "win32"
    return True


def system_root_folder(path_text: str, environ: Mapping[str, str]) -> Path:
    """Turn a registry system root into the real folder to search.

    ``/...`` is returned as written. ``%ProgramData%/rest`` becomes the
    ``ProgramData`` environment variable (else ``C:\\ProgramData``) joined
    natively with ``rest``; the variable stands in for the known-folder call
    Codex makes.
    """
    if not path_text.startswith(PROGRAM_DATA_PREFIX):
        return Path(path_text)
    base = environ.get("ProgramData") or environ.get("PROGRAMDATA") or _DEFAULT_PROGRAM_DATA
    rest = [part for part in path_text[len(PROGRAM_DATA_PREFIX) :].split("/") if part]
    return Path(base).joinpath(*rest)


# --- Consoles and streams ----------------------------------------------------------


def is_real_console(stream: object) -> bool:
    """True when ``stream`` writes to (or reads from) a real Windows console.

    Decided from the console object under the text stream
    (``_WindowsConsoleIO``), not from ``isatty()``: ``NUL`` answers
    ``isatty()`` yet is no console. A buffered text stream hides the console
    under ``buffer.raw``; an unbuffered one (``-u``, ``PYTHONUNBUFFERED``)
    exposes it as ``buffer`` itself.
    """
    buffer = getattr(stream, "buffer", None)
    candidate = getattr(buffer, "raw", buffer)
    return type(candidate).__name__ == "_WindowsConsoleIO"


def needs_modern_windows_console(stream: object, platform: str = sys.platform) -> bool:
    """Whether a Rich console writing to ``stream`` needs ``legacy_windows=False``.

    Always false off Windows, so the console is built exactly as before. On
    Windows a stream that is not a real console needs it, so piped tables use
    the same box characters as macOS/Linux.
    """
    return platform == "win32" and not is_real_console(stream)


def prepare_streams(streams: Sequence[object], platform: str = sys.platform) -> None:
    """Make piped or redirected output UTF-8 with LF line ends on Windows.

    Each stream that is not a real console is reconfigured in place, so
    consoles created earlier see the change. A missing stream, or one without
    ``reconfigure``, is skipped quietly. Nothing happens off Windows.
    """
    if platform != "win32":
        return
    for stream in streams:
        if stream is None or is_real_console(stream):
            continue
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", newline="\n")
        except (OSError, ValueError, TypeError):
            continue


__all__ = [
    "IO_REPARSE_TAG_MOUNT_POINT",
    "PROGRAM_DATA_PREFIX",
    "needs_modern_windows_console",
    "env_home",
    "expand_user",
    "is_display_form",
    "is_junction",
    "is_link",
    "is_link_stat",
    "is_real_console",
    "link_cycle_key",
    "prepare_streams",
    "prune_junctions",
    "read_error_reason",
    "root_applies_to_platform",
    "strip_extended_prefix",
    "system_root_folder",
    "unreadable_cause",
    "unresolvable_link_reason",
    "walk",
]
