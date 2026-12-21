"""Cross-platform test helpers: links, unreadable folders and the test home.

Every helper does exactly what the tests did before on macOS and Linux. The
Windows branches exist so the same tests run honestly on Windows (plan
2026-12-02-windows-support, D8, D9 and D10):

* :func:`make_link` creates a real symlink. On Windows without the symlink
  privilege a *directory* link falls back to a junction (absolute target); a
  *file* link cannot, and the test is skipped with D10 reason (a).
* :func:`deny_read` / :func:`restore_read` make a folder or file unreadable:
  ``chmod`` on POSIX, an inheritable deny entry for the current process's own
  security identifier on Windows, verified before the test continues and
  always removed again (see :func:`restore_all_denied`).
* :func:`set_test_home` points every home variable at a test folder.
"""

from __future__ import annotations

import csv
import io
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from skill_lens.core import oscompat

IS_WINDOWS = sys.platform == "win32"

# D10 reasons, quoted in every Windows skip.
D10_A = "D10 (a): needs a file symlink and this Windows account lacks the symlink privilege"
D10_B = "D10 (b): needs a file name Windows cannot store"
D10_C = "D10 (c): asserts a POSIX-only fact"
D10_D = "D10 (d): this Windows account cannot be denied access to its own folder"

_ERROR_PRIVILEGE_NOT_HELD = 1314


# --- Links ---------------------------------------------------------------------


def _symlink_privilege_error(err: OSError) -> bool:
    return IS_WINDOWS and getattr(err, "winerror", None) == _ERROR_PRIVILEGE_NOT_HELD


def _junction(target: Path, link: Path) -> None:
    """Create a Windows junction ``link`` -> absolute ``target``.

    ``_winapi.CreateJunction`` needs an existing target; a dangling or
    self-pointing junction is made with ``mklink /J``, which does not.
    """
    if target.is_dir():
        import _winapi  # type: ignore[import-not-found,unused-ignore]

        _winapi.CreateJunction(str(target), str(link))
        return
    result = subprocess.run(
        [
            os.environ.get("COMSPEC", _system_tool("cmd.exe")),
            "/c",
            "mklink",
            "/J",
            str(link),
            str(target),
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise OSError(f"mklink /J {link} {target} failed: {result.stdout} {result.stderr}")


def make_link(
    target: str | os.PathLike[str],
    link: str | os.PathLike[str],
    *,
    directory: bool | None = None,
) -> Path:
    """Create a link at ``link`` pointing at ``target`` (written verbatim).

    ``directory`` says what kind of link the test means; when ``None`` it is a
    directory link if ``target`` is an existing folder *or does not exist*
    (dangling and looping links are folder-style unless asked otherwise), and
    a file link if ``target`` is an existing file. On POSIX the flag changes
    nothing (``os.symlink`` ignores it), so the link is exactly the one the
    tests made before.
    """
    link_path = Path(link)
    target_text = os.fspath(target)
    resolved_target = Path(target_text)
    if not resolved_target.is_absolute():
        resolved_target = Path(os.path.normpath(link_path.parent / resolved_target))
    if directory is None:
        directory = not resolved_target.is_file()
    try:
        os.symlink(target_text, link_path, target_is_directory=directory)
    except OSError as err:
        if not _symlink_privilege_error(err):
            raise
        if not directory:
            pytest.skip(D10_A)
        _junction(resolved_target, link_path)
    return link_path


def make_folder_link(target: str | os.PathLike[str], link: str | os.PathLike[str]) -> Path:
    """A folder link that is always a **junction** on Windows.

    ``make_link`` prefers a real symlink, so on a machine with the symlink
    privilege (CI) it never makes a junction. Tests about junctions use this
    helper so the junction path runs everywhere Windows runs. On macOS/Linux it
    makes the matching directory symlink, so the same test pins that side too.
    """
    link_path = Path(link)
    link_path.parent.mkdir(parents=True, exist_ok=True)
    if not IS_WINDOWS:
        os.symlink(os.fspath(target), link_path, target_is_directory=True)
        return link_path
    target_path = Path(target)
    if not target_path.is_absolute():
        target_path = Path(os.path.normpath(link_path.parent / target_path))
    _junction(target_path, link_path)
    return link_path


def is_link(path: str | os.PathLike[str]) -> bool:
    """A symlink, or a Windows junction (exactly ``is_symlink()`` on POSIX)."""
    return oscompat.is_link(Path(path))


def read_link(path: str | os.PathLike[str]) -> str:
    """``os.readlink`` without the ``\\\\?\\`` prefix Windows puts on junction targets."""
    return oscompat.strip_extended_prefix(os.readlink(path))


def remove_link(path: Path) -> None:
    """Remove a link entry without following its target on every platform."""
    try:
        path.unlink()
    except OSError:
        if not is_link(path):
            raise
        path.rmdir()


def tree_entries(root: Path) -> list[Path]:
    """Every entry under ``root``, like ``root.rglob("*")``, never inside a folder link.

    ``rglob`` does not descend a directory symlink, but on Python 3.11 it does
    descend a Windows junction, the folder link the tests fall back to without
    the symlink privilege, so a junction loop or a broken junction makes it
    fail. This walk lists each link once and does not enter it, on every
    platform and Python version.
    """
    entries: list[Path] = []
    for dirpath, dirnames, filenames in oscompat.walk(root):
        entries.extend(Path(dirpath) / name for name in (*dirnames, *filenames))
    return entries


_CAN_SYMLINK: list[bool] = []


def can_create_symlinks() -> bool:
    """Whether this account may create real symlinks (always true on POSIX)."""
    if not IS_WINDOWS:
        return True
    if not _CAN_SYMLINK:
        import tempfile

        with tempfile.TemporaryDirectory() as scratch:
            probe = Path(scratch) / "probe"
            try:
                os.symlink(Path(scratch) / "target", probe)
            except OSError:
                _CAN_SYMLINK.append(False)
            else:
                _CAN_SYMLINK.append(True)
    return _CAN_SYMLINK[0]


def require_file_symlinks() -> None:
    """Skip under D10 (a) up front when a file symlink cannot be made."""
    if not can_create_symlinks():
        pytest.skip(D10_A)


def make_file_link(target: str | os.PathLike[str], link: str | os.PathLike[str]) -> Path:
    """A link that must be a *file* symlink (skips under D10 (a) when impossible)."""
    return make_link(target, link, directory=False)


# --- Unreadable folders and files ------------------------------------------------

_DENIED: dict[str, bool] = {}
_SID: list[str] = []


def _system_tool(name: str) -> str:
    return os.path.join(os.environ.get("SYSTEMROOT", "C:\\Windows"), "System32", name)


def current_sid() -> str:
    """The security identifier of the user this process runs as."""
    if not _SID:
        out = subprocess.run(
            [_system_tool("whoami.exe"), "/user", "/fo", "csv", "/nh"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        _SID.append(next(csv.reader(io.StringIO(out.strip())))[1])
    return _SID[0]


def _icacls(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([_system_tool("icacls.exe"), *args], capture_output=True, text=True)


def _deniable_children(path: Path) -> list[Path]:
    """Files a folder's deny entry must cover, never one reached through a link.

    ``Path.rglob`` enters a Windows junction on Python 3.11, so a link in the
    tree could walk out of the test's folder. :func:`tree_entries` lists each
    link once and never enters it, and the deny entry does not govern a link's
    target: opening a linked child says nothing about the folder's own access.
    """
    return [child for child in tree_entries(path) if not is_link(child) and child.is_file()]


def deny_read(path: Path) -> None:
    """Make ``path`` unreadable, exactly like ``chmod 000`` on POSIX.

    On Windows the current process's own SID gets an inheritable
    "list folder / read data" deny entry (``(OI)(CI)(RD)``; a file gets
    ``(RD)``). The full ``(R)`` right is not used: it also denies
    ``SYNCHRONIZE`` and ``READ_CONTROL``, after which the account can no
    longer remove the entry (measured). The denial is verified -- listing
    the folder and opening a child by its full path must both fail -- or the
    test is skipped under D10 (d) after the entry is removed again. A link is
    refused up front: its deny entry would sit on the link, not its target.
    """
    if not IS_WINDOWS:
        os.chmod(path, 0o000)
        return
    path = Path(path)
    if is_link(path):
        raise ValueError(f"refusing to deny access through a link: {path}")
    is_dir = path.is_dir()
    children = _deniable_children(path) if is_dir else []
    rights = "(OI)(CI)(RD)" if is_dir else "(RD)"
    result = _icacls(str(path), "/deny", f"*{current_sid()}:{rights}")
    if result.returncode != 0:
        pytest.skip(f"{D10_D} (icacls: {result.stdout.strip()} {result.stderr.strip()})")
    _DENIED[str(path)] = is_dir
    blocked = _check_blocked(path, children)
    if not blocked:
        restore_read(path)
        pytest.skip(D10_D)


def _check_blocked(path: Path, children: list[Path]) -> bool:
    """Listing fails and every child file (by full path) fails to open."""
    if path.is_dir():
        try:
            os.listdir(path)
        except PermissionError:
            pass
        else:
            return False
        for child in children:
            try:
                with open(child, "rb"):
                    return False
            except PermissionError:
                continue
        return True
    try:
        with open(path, "rb"):
            return False
    except PermissionError:
        return True


def restore_read(path: Path, mode: int = 0o755) -> None:
    """Undo :func:`deny_read`: ``chmod mode`` on POSIX, remove the deny entry on Windows.

    On Windows a path stays tracked until its entry is gone and the folder is
    readable again, so a failure can be retried by :func:`restore_all_denied`.
    """
    if not IS_WINDOWS:
        os.chmod(path, mode)
        return
    key = str(Path(path))
    is_dir = _DENIED.get(key)
    if is_dir is None:
        return
    # Not recursive (no ``/t``): removing the entry from this folder also
    # removes the copies its children inherited (measured), and a recursive
    # walk could follow a junction inside the folder out of the test's tree.
    result = _icacls(key, "/remove:d", f"*{current_sid()}")
    if result.returncode != 0:
        raise AssertionError(
            f"could not restore access to {key}: {result.stdout.strip()} {result.stderr.strip()}"
        )
    if is_dir:
        try:
            os.listdir(key)
        except OSError as err:
            raise AssertionError(f"restored the deny entry but {key} is still unreadable") from err
    # Only a path whose entry is gone and readable leaves the bookkeeping, so
    # a failed restore stays tracked for the finalizer to retry.
    _DENIED.pop(key, None)


def is_denied(path: Path) -> bool:
    """True while :func:`deny_read` is in force on ``path`` (Windows bookkeeping)."""
    return str(Path(path)) in _DENIED


def restore_all_denied() -> None:
    """Remove every deny entry still in force (the per-test finalizer).

    Every tracked path is attempted even when an earlier restore fails; a
    path that could not be restored stays tracked, and the failures are
    raised together once all paths have been tried.
    """
    failures: list[tuple[str, AssertionError | OSError]] = []
    for key in list(_DENIED):
        try:
            restore_read(Path(key))
        except (AssertionError, OSError) as err:
            failures.append((key, err))
    if failures:
        detail = "; ".join(f"{key}: {err}" for key, err in failures)
        raise AssertionError(f"could not restore {len(failures)} denied path(s): {detail}")


def is_unreadable_mode(path: Path) -> bool:
    """POSIX: the mode bits are 000. Windows: the deny entry is in force."""
    if IS_WINDOWS:
        return is_denied(path)
    return stat.S_IMODE(path.stat().st_mode) == 0


def running_as_root() -> bool:
    """POSIX root (which ignores ``chmod``); never true on Windows (no ``geteuid``)."""
    return hasattr(os, "geteuid") and os.geteuid() == 0


# --- Test home -------------------------------------------------------------------

_HOME_VARS_WINDOWS = ("USERPROFILE", "HOMEDRIVE", "HOMEPATH")


def set_test_home(monkeypatch: pytest.MonkeyPatch, path: str | os.PathLike[str]) -> None:
    """Point the home folder at ``path`` for this test.

    Sets ``HOME`` on every platform (exactly ``monkeypatch.setenv("HOME", ...)``
    on macOS/Linux) and, on Windows, ``USERPROFILE``, ``HOMEDRIVE`` and
    ``HOMEPATH`` too, so nothing can fall back to the real profile.
    """
    text = os.fspath(path)
    monkeypatch.setenv("HOME", text)
    if IS_WINDOWS:
        drive, rest = os.path.splitdrive(text)
        monkeypatch.setenv("USERPROFILE", text)
        monkeypatch.setenv("HOMEDRIVE", drive)
        monkeypatch.setenv("HOMEPATH", rest or "\\")


def toml_text(value: object) -> str:
    """Escape a path for a TOML basic string (``"..."``).

    A Windows path holds backslashes, which TOML reads as escapes; a POSIX
    test path has none, so there the text is unchanged.
    """
    return str(value).replace("\\", "\\\\").replace('"', '\\"')


def posix_text(path: object) -> str:
    """A path's text with ``/`` separators, for substring checks in tests.

    Unchanged on POSIX (where a backslash may be part of a name); on Windows
    the native backslash separators become ``/``.
    """
    text = str(path)
    return text.replace("\\", "/") if IS_WINDOWS else text
