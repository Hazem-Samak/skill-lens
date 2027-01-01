"""Regression tests for special files inside a skill's hashed support files."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.fixtures.oshelpers import D10_C, set_test_home

_PROCESS_TIMEOUT_SECONDS = 3


def _write_skill(path: Path, name: str) -> None:
    path.mkdir(parents=True)
    (path / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: searchable needle\n---\n# {name}\nneedle\n",
        encoding="utf-8",
        newline="",
    )


def _make_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    home = tmp_path / "home"
    home.mkdir()
    config_home = home / "config"
    config_home.mkdir()
    set_test_home(monkeypatch, home)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config_home))

    skills = home / ".agents" / "skills"
    broken = skills / "broken"
    healthy = skills / "healthy"
    _write_skill(broken, "broken")
    _write_skill(healthy, "healthy")
    return home, broken


def _add_pipe(tmp_path: Path, broken: Path, kind: str) -> None:
    if kind == "physical":
        os.mkfifo(broken / "blocked.pipe")
        return

    outside = tmp_path / "outside"
    outside.mkdir()
    pipe = outside / "blocked.pipe"
    os.mkfifo(pipe)
    (broken / "blocked-link").symlink_to(pipe)


def _run_cli(home: Path, command: str, *, timeout: int) -> subprocess.CompletedProcess[str]:
    args = [sys.executable, "-m", "skill_lens.cli", command]
    if command == "search":
        args.append("needle")
    args.extend(["--sandbox", str(home), "--cwd", str(home), "--json"])
    env = os.environ.copy()
    env["HOME"] = str(home)
    env["XDG_CONFIG_HOME"] = str(home / "config")
    try:
        return subprocess.run(
            args,
            capture_output=True,
            text=True,
            cwd=Path(__file__).resolve().parents[1],
            env=env,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        pytest.fail(f"{command} blocked on a special file for {timeout} seconds")


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason=D10_C)
@pytest.mark.parametrize("kind", ("physical", "link-only"))
@pytest.mark.parametrize("command", ("scan", "doctor", "search"))
def test_cli_does_not_block_on_pipe_support_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    command: str,
) -> None:
    """Scan, Doctor and bounded search must report/skip the pipe without waiting."""
    home, broken = _make_home(tmp_path, monkeypatch)
    _add_pipe(tmp_path, broken, kind)

    result = _run_cli(home, command, timeout=_PROCESS_TIMEOUT_SECONDS)

    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    if command == "scan":
        rows = {row["name"]: row for row in payload["skills"]}
        assert rows["broken"]["content_hash"] is None
        assert rows["broken"]["traversal_complete"] is False
        assert rows["broken"]["error_reason"] == "io"
        assert rows["healthy"]["content_hash"].startswith("sha256:")
        assert rows["healthy"]["traversal_complete"] is True
    elif command == "doctor":
        unreadable = [
            finding for finding in payload["findings"] if finding["code"] == "unreadable_skill"
        ]
        assert len(unreadable) == 1
        assert unreadable[0]["rule_id"] == "doctor_symlink_health"
        assert unreadable[0]["detail"] == "io"
        assert "broken" in (unreadable[0]["path"] or "")
        assert "healthy" not in (unreadable[0]["path"] or "")
    else:
        assert "healthy" in {hit["name"] for hit in payload["results"]}


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason=D10_C)
def test_both_hash_modes_reject_a_pipe_after_a_stale_regular_file_precheck(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stale pre-open stat cannot make either fingerprint reader block or hash EOF."""
    home, _ = _make_home(tmp_path, monkeypatch)
    pipe = tmp_path / "stale.pipe"
    os.mkfifo(pipe)
    regular = tmp_path / "regular.txt"
    regular.write_text("regular file", encoding="utf-8")

    script = f"""
from pathlib import Path
from skill_lens.core.hasher import IncompleteTreeError, hash_file, hash_path_bounded

pipe = Path({str(pipe)!r})
regular = Path({str(regular)!r})
real_stat = Path.stat
checks = 0

def stale_stat(path, *args, **kwargs):
    global checks
    if path == pipe:
        checks += 1
        return real_stat(regular, *args, **kwargs)
    return real_stat(path, *args, **kwargs)

Path.stat = stale_stat
for fingerprint in (lambda: hash_file(pipe), lambda: hash_path_bounded(pipe, max_bytes=128)):
    try:
        fingerprint()
    except IncompleteTreeError as error:
        assert error.reason == "io"
        assert error.payload_bytes == 0
    else:
        raise AssertionError("a non-regular file was accepted as a fingerprint")
assert checks >= 2
"""
    env = os.environ.copy()
    env["HOME"] = str(home)
    env["XDG_CONFIG_HOME"] = str(home / "config")
    try:
        result = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            cwd=Path(__file__).resolve().parents[1],
            env=env,
            timeout=_PROCESS_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        pytest.fail("a stale special-file precheck blocked the hashing process")
    assert result.returncode == 0, result.stderr
