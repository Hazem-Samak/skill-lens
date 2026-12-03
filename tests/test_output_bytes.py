"""Raw-byte tests for piped and redirected output (plan 2026-12-02, D7).

Each test starts Skill Lens as a real child process, the way a user's shell
does, and checks the exact bytes it writes. In-process runners cannot catch
these defects: they never go through ``app.__call__`` and never see the
Windows legacy code page.

The rules hold on every operating system, so these tests run everywhere.
On macOS and Linux they pin today's behaviour; on Windows they prove D7:

- piped output is UTF-8 with LF line ends (no ``\\r``);
- a stream sent to the null device (``NUL`` on Windows, which answers
  ``isatty() == True``) still gets UTF-8 and the right exit code;
- with stdin and stdout on the null device the bare command prints help
  (exit 0) and ``tui`` refuses (exit 2) instead of opening the full-screen app.

The child gets a clean environment without ``PYTHONIOENCODING`` or
``PYTHONUTF8``, so a passing test cannot come from the developer's settings.
Child output is always read as bytes and decoded as UTF-8 by the test.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

import pytest

from skill_lens import __version__
from tests.fixtures.builders import make_skill, write_skill
from tests.fixtures.oshelpers import IS_WINDOWS

ARABIC = "مرحبا"
DESCRIPTION = f"Deploy helper {ARABIC} — ship it"
TIMEOUT = 120

# Variables that would make a broken program look correct.
_ENCODING_OVERRIDES = ("PYTHONIOENCODING", "PYTHONUTF8", "PYTHONLEGACYWINDOWSSTDIO")

# Variables that make Rich or Typer treat a pipe as a colour terminal. CI sets
# some of them (Typer forces a terminal under GITHUB_ACTIONS), and colour codes
# would then split words such as "--cwd". These tests are about encoding and
# line ends of a pipe, so the child sees a plain pipe as a user's shell does.
_TERMINAL_OVERRIDES = (
    "GITHUB_ACTIONS",
    "FORCE_COLOR",
    "PY_COLORS",
    "CLICOLOR_FORCE",
    "TTY_COMPATIBLE",
    "TTY_INTERACTIVE",
)


def _console_script() -> Path:
    scripts = Path(sys.executable).parent
    return scripts / ("skill-lens.exe" if IS_WINDOWS else "skill-lens")


# The installed console script is the route users take; ``python -m`` is the
# other real start-up route. Both go through ``app.__call__``.
ROUTES = ["module"] + (["script"] if _console_script().exists() else [])


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """A sandbox home with one skill whose text cp1252 cannot encode."""
    root = tmp_path / "home"
    make_skill(root / ".agents" / "skills" / "deploy", "deploy", DESCRIPTION)
    return root


def _child_env(home: Path) -> dict[str, str]:
    dropped = _ENCODING_OVERRIDES + _TERMINAL_OVERRIDES
    env = {k: v for k, v in os.environ.items() if k not in dropped}
    env["HOME"] = str(home)
    if IS_WINDOWS:
        env["USERPROFILE"] = str(home)
        drive, rest = os.path.splitdrive(str(home))
        env["HOMEDRIVE"] = drive
        env["HOMEPATH"] = rest
    env.pop("XDG_CONFIG_HOME", None)
    env["COLUMNS"] = "100"
    return env


def _command(args: list[str], route: str = "module") -> list[str]:
    if route == "script":
        return [str(_console_script()), *args]
    return [sys.executable, "-m", "skill_lens.cli", *args]


def _run(
    args: list[str],
    home: Path,
    *,
    route: str = "module",
    stdin: int | None = subprocess.DEVNULL,
    stdout: int | None = subprocess.PIPE,
    stderr: int | None = subprocess.PIPE,
    env: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        _command(args, route),
        stdin=stdin,
        stdout=stdout,
        stderr=stderr,
        cwd=home,
        env=dict(env) if env is not None else _child_env(home),
        timeout=TIMEOUT,
        check=False,
    )


def _sandboxed(args: list[str], home: Path) -> list[str]:
    """Add ``--sandbox`` to every command that reads a home (``agents`` does not)."""
    return args if args[0] == "agents" else [*args, "--sandbox", str(home)]


def _utf8_lf(data: bytes) -> str:
    """Decode strictly as UTF-8 and insist on LF line ends."""
    assert b"\r" not in data, data[:200]
    return data.decode("utf-8")


# --- piped stdout ---------------------------------------------------------------


@pytest.mark.parametrize("route", ROUTES)
def test_piped_search_writes_utf8_with_lf(home: Path, route: str) -> None:
    result = _run(["search", "deploy", "--sandbox", str(home)], home, route=route)
    assert result.returncode == 0, result.stderr
    text = _utf8_lf(result.stdout)
    assert ARABIC in text
    assert "—" in text
    assert result.stderr == b""


def test_piped_scan_table_uses_rounded_boxes_and_utf8(home: Path) -> None:
    result = _run(["scan", "--sandbox", str(home)], home)
    assert result.returncode == 0, result.stderr
    text = _utf8_lf(result.stdout)
    assert "╭" in text  # the same rounded boxes as macOS/Linux, not ASCII "+--"
    assert "deploy" in text


def test_piped_scan_json_is_lf_and_round_trips_the_text(home: Path) -> None:
    result = _run(["scan", "--json", "--sandbox", str(home)], home)
    assert result.returncode == 0, result.stderr
    payload = json.loads(_utf8_lf(result.stdout))
    [skill] = payload["skills"]
    assert skill["description"] == DESCRIPTION
    assert result.stdout.endswith(b"}\n")


@pytest.mark.parametrize(
    "args",
    [
        ["doctor"],
        ["doctor", "--json"],
        ["agents"],
        ["agents", "--json"],
        ["why", "deploy", "--agent", "claude"],
        ["report"],
    ],
    ids=lambda a: " ".join(a),
)
def test_other_piped_commands_are_utf8_with_lf(home: Path, args: list[str]) -> None:
    result = _run(_sandboxed(args, home), home)
    assert result.returncode == 0, result.stderr
    _utf8_lf(result.stdout)
    assert result.stdout


def test_piped_report_keeps_the_non_ascii_text(home: Path) -> None:
    result = _run(["report", "--sandbox", str(home)], home)
    assert result.returncode == 0, result.stderr
    assert ARABIC in _utf8_lf(result.stdout)


@pytest.mark.parametrize("route", ROUTES)
def test_piped_version_is_exact(home: Path, route: str) -> None:
    result = _run(["--version"], home, route=route)
    assert result.returncode == 0
    assert result.stdout == f"skill-lens {__version__}\n".encode()
    assert result.stderr == b""


@pytest.mark.parametrize("route", ROUTES)
def test_piped_help_is_utf8_with_lf(home: Path, route: str) -> None:
    result = _run(["--help"], home, route=route)
    assert result.returncode == 0
    text = _utf8_lf(result.stdout)
    assert "scan" in text
    assert "search" in text


# --- stderr on its own ------------------------------------------------------------


def test_stderr_redirected_alone_is_utf8_with_lf(tmp_path: Path) -> None:
    """A usage error naming a non-ASCII folder reaches a piped stderr intact."""
    home = tmp_path / f"home-{ARABIC}"
    make_skill(home / ".agents" / "skills" / "deploy", "deploy", DESCRIPTION)
    outside = tmp_path / f"outside-{ARABIC}"
    outside.mkdir()
    result = _run(
        ["scan", "--sandbox", str(home), "--cwd", str(outside)],
        home,
        stdout=subprocess.DEVNULL,
    )
    assert result.returncode == 2
    text = _utf8_lf(result.stderr)
    assert "--cwd" in text
    # Typer draws the error in a panel and may wrap long paths; compare the
    # text without the frame and line breaks.
    flat = "".join(ch for ch in text if not ch.isspace() and ch not in "│╭╮╰╯─")
    assert f"outside-{ARABIC}" in flat


def test_product_error_on_piped_stderr_is_utf8_with_lf(home: Path) -> None:
    result = _run(["tui", "--max-snapshot-bytes", "-1"], home)
    assert result.returncode == 2
    text = _utf8_lf(result.stderr)
    assert text == "Error: --max-snapshot-bytes must be 0 (no limit) or a positive byte count.\n"
    assert result.stdout == b""


# --- the null device --------------------------------------------------------------


@pytest.mark.parametrize(
    "args",
    [
        ["scan"],
        ["scan", "--json"],
        ["search", "deploy"],
        ["doctor"],
        ["agents"],
        ["why", "deploy", "--agent", "claude"],
        ["report"],
    ],
    ids=lambda a: " ".join(a),
)
def test_stdout_on_the_null_device_exits_zero(home: Path, args: list[str]) -> None:
    """``NUL`` answers isatty() on Windows yet encodes with the legacy code page."""
    result = _run(_sandboxed(args, home), home, stdout=subprocess.DEVNULL)
    assert result.returncode == 0, result.stderr
    assert result.stderr == b""


def test_stdout_and_stderr_on_the_null_device_keep_the_exit_code(home: Path) -> None:
    ok = _run(
        ["search", "deploy", "--sandbox", str(home)],
        home,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    assert ok.returncode == 0
    usage = _run(
        ["tui", "--max-snapshot-bytes", "-1"],
        home,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    assert usage.returncode == 2


def test_doctor_fail_on_with_output_on_the_null_device(home: Path) -> None:
    broken = home / ".claude" / "skills" / "broken"
    write_skill(broken, f"---\nname: broken\ndescription: [{ARABIC}\n---\n")
    args = ["doctor", "--sandbox", str(home)]
    never = _run(args, home, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    assert never.returncode == 0
    failing = _run(
        [*args, "--fail-on", "error"], home, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    assert failing.returncode == 1
    piped = _run([*args, "--fail-on", "error"], home)
    assert piped.returncode == 1
    assert "broken" in _utf8_lf(piped.stdout)


def test_bare_command_with_stdin_and_stdout_on_the_null_device_prints_help(home: Path) -> None:
    """It must not open the full-screen app (which would hang without a terminal)."""
    result = _run([], home, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
    assert result.returncode == 0
    assert result.stderr == b""


def test_tui_with_stdin_and_stdout_on_the_null_device_refuses(home: Path) -> None:
    result = _run(
        ["tui", "--sandbox", str(home)],
        home,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
    )
    assert result.returncode == 2
    assert _utf8_lf(result.stderr).startswith("Error: The terminal UI requires")


def test_bare_command_piped_prints_help_text(home: Path) -> None:
    result = _run([], home)
    assert result.returncode == 0
    text = _utf8_lf(result.stdout)
    assert "Usage" in text
    assert "scan" in text
