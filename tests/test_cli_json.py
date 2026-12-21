"""Raw-byte JSON tests for issue #22.

Every JSON command bypasses Rich's console printer and writes canonical UTF-8
bytes, so shortcodes, brackets, tabs and non-ASCII text reach scripts exactly
as serialized. Each expected payload is captured immediately before the
serializer runs; expected bytes come from the standard library's ``json.dumps``,
never from re-serializing actual stdout. Every fixture lives under ``tmp_path``
with a synthetic ``HOME``; no real home is read.
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

import skill_lens.cli as cli
from skill_lens.cli import app
from skill_lens.core.compare import run_compare as core_run_compare
from skill_lens.core.doctor import run_doctor as core_run_doctor
from skill_lens.core.report import build_report as core_build_report
from skill_lens.models import dumps as canonical_dumps
from skill_lens.models.agents import agents_payload as model_agents_payload
from tests.fixtures.builders import write_skill
from tests.fixtures.oshelpers import IS_WINDOWS

raw_runner = CliRunner()

SHORTCODE = ":100:"
ROCKET = ":rocket:"
BRACKETS = "[brackets]"
ACCENTED = "café"
CHINESE = "中文"
TAB = "\t"
LONG_TAIL = "x" * 96
ADVERSARIAL_TEXT = (
    f"score {SHORTCODE} then {ROCKET} {BRACKETS} {ACCENTED} {CHINESE}{TAB}with tab {LONG_TAIL}"
)
SHORTCODE_SUFFIX = (
    f" score {SHORTCODE} then {ROCKET} {BRACKETS} {ACCENTED} {CHINESE}{TAB}with tab {LONG_TAIL}"
)
EMOJI_100 = "💯".encode()
EMOJI_ROCKET = "🚀".encode()

_TERMINAL_OVERRIDES = (
    "PYTHONIOENCODING",
    "PYTHONUTF8",
    "PYTHONLEGACYWINDOWSSTDIO",
    "GITHUB_ACTIONS",
    "FORCE_COLOR",
    "PY_COLORS",
    "CLICOLOR_FORCE",
    "TTY_COMPATIBLE",
    "TTY_INTERACTIVE",
)


def _document(name: str, description: str, body: str) -> str:
    return f'---\nname: {name}\ndescription: "{description}"\n---\n{body}'


def _build_farm(home: Path) -> None:
    """Build a portable adversarial home without symlinks or colon filenames."""
    baseline_body = (
        f"# Instructions\n\nBaseline line {SHORTCODE} then {ROCKET} {BRACKETS} "
        f"{ACCENTED} {CHINESE}{TAB}tab {LONG_TAIL}\n"
    )
    changed_body = (
        f"# Instructions\n\nChanged line {SHORTCODE} then {ROCKET} {BRACKETS} "
        f"{ACCENTED} {CHINESE}{TAB}tab {LONG_TAIL}\n"
    )
    write_skill(
        home / ".claude" / "skills" / "shortcodes",
        _document("shortcodes", ADVERSARIAL_TEXT, baseline_body),
    )
    write_skill(
        home / ".agents" / "skills" / "shortcodes",
        _document("shortcodes", ADVERSARIAL_TEXT, changed_body),
    )
    write_skill(
        home / ".claude" / "skills" / "broken",
        "---\nname: broken\ndescription: [\n---\nbody\n",
    )


def _tree(root: Path) -> list[tuple[str, bool, bytes]]:
    entries: list[tuple[str, bool, bytes]] = []
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        if path.is_dir():
            entries.append((relative, True, b""))
        else:
            entries.append((relative, False, path.read_bytes()))
    return entries


def _invoke_capturing(
    monkeypatch: pytest.MonkeyPatch,
    args: list[str],
    *,
    expect_exit: int = 0,
) -> tuple[Any, bytes, Any]:
    """Invoke raw CliRunner and capture the one payload passed to dumps."""
    captured: list[Any] = []

    def capture(payload: Any) -> str:
        captured.append(payload)
        return canonical_dumps(payload)

    with monkeypatch.context() as mp:
        mp.setattr(cli, "dumps", capture)
        result = raw_runner.invoke(app, args)
    assert result.exit_code == expect_exit, (
        f"unexpected exit {result.exit_code}: "
        f"stdout={result.stdout_bytes!r} stderr={result.stderr_bytes!r}"
    )
    assert len(captured) == 1, f"expected one captured payload, got {len(captured)}"
    payload = captured[0]
    expected = (json.dumps(payload, sort_keys=True, indent=2) + "\n").encode("utf-8")
    return result, expected, payload


def _assert_exact_json(result: Any, expected: bytes) -> None:
    assert b":100:" in expected, "expected payload must contain a literal shortcode"
    data = result.stdout_bytes
    assert b"\x1b" not in data, "raw stdout must not contain ANSI escapes"
    assert data == expected
    assert result.stderr_bytes == b""
    assert b"\r" not in data
    assert data.endswith(b"\n") and not data.endswith(b"\n\n")
    assert max(len(line) for line in data.splitlines()) > 100


def _assert_scan_shortcode(payload: dict[str, Any]) -> None:
    matches = [skill for skill in payload["skills"] if skill["name"] == "shortcodes"]
    assert matches, "shortcodes skill missing from scan"
    for skill in matches:
        description = skill.get("description")
        assert isinstance(description, str)
        assert SHORTCODE in description and ROCKET in description
    assert any(skill["name"] == "broken" for skill in payload["skills"])


def _assert_why_shortcode(payload: dict[str, Any]) -> None:
    assert payload["found"] is True
    assert payload["skill_name"] == "shortcodes"
    candidates = [
        candidate
        for candidate in payload["candidates"]
        if candidate["installation"]["name"] == "shortcodes"
    ]
    assert candidates
    assert any(
        SHORTCODE in (candidate["installation"].get("description") or "")
        for candidate in candidates
    )


def _assert_search_shortcode(payload: dict[str, Any]) -> None:
    assert payload["query"] == "score"
    results = payload["results"]
    assert results
    for hit in results:
        assert hit["match"] == "description"
        assert SHORTCODE in hit["snippet"] and ROCKET in hit["snippet"]


def _assert_diff_shortcode(payload: dict[str, Any]) -> None:
    assert payload["found"] is True
    assert len(payload["copies"]) >= 2
    lines = [
        line
        for copy in payload["copies"]
        for file in copy["files"]
        for hunk in file["hunks"]
        for line in hunk["lines"]
    ]
    changed = [
        line for line in lines if line[:1] in ("+", "-") and SHORTCODE in line and ROCKET in line
    ]
    assert changed, "changed diff body lines must carry the shortcode"
    assert any(TAB in line for line in changed)


def _inject_agents_name(monkeypatch: pytest.MonkeyPatch) -> None:
    original = model_agents_payload

    def inject(definitions: Any) -> Any:
        payload = original(definitions)
        assert payload
        first = payload[0]
        first["name"] = f"{first['name']}{SHORTCODE_SUFFIX}"
        return payload

    monkeypatch.setattr(cli, "agents_payload", inject)


def _inject_doctor_message(monkeypatch: pytest.MonkeyPatch) -> None:
    original = core_run_doctor

    def inject(*args: Any, **kwargs: Any) -> Any:
        report = original(*args, **kwargs)
        assert report.findings
        first = report.findings[0]
        replacement = replace(first, message=f"{first.message}{SHORTCODE_SUFFIX}")
        return replace(report, findings=(replacement, *report.findings[1:]))

    monkeypatch.setattr(cli, "run_doctor", inject)


def _inject_compare_entry_name(monkeypatch: pytest.MonkeyPatch) -> None:
    original = core_run_compare

    def inject(*args: Any, **kwargs: Any) -> Any:
        report = original(*args, **kwargs)
        assert report.entries
        first = report.entries[0]
        replacement = replace(first, name=f"{first.name}{SHORTCODE_SUFFIX}")
        return replace(report, entries=(replacement, *report.entries[1:]))

    monkeypatch.setattr(cli, "run_compare", inject)


# ---------------------------------------------------------------------------
# Raw bytes for all eight JSON commands
# ---------------------------------------------------------------------------


def test_scan_json_bytes_are_canonical(mock_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = mock_home.resolve()
    _build_farm(home)
    before = _tree(home)
    result, expected, payload = _invoke_capturing(
        monkeypatch,
        ["scan", "--sandbox", str(home), "--cwd", str(home), "--json"],
    )
    _assert_scan_shortcode(payload)
    _assert_exact_json(result, expected)
    assert _tree(home) == before


def test_why_json_bytes_are_canonical(mock_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = mock_home.resolve()
    _build_farm(home)
    before = _tree(home)
    result, expected, payload = _invoke_capturing(
        monkeypatch,
        [
            "why",
            "shortcodes",
            "--agent",
            "claude",
            "--sandbox",
            str(home),
            "--cwd",
            str(home),
            "--json",
        ],
    )
    _assert_why_shortcode(payload)
    _assert_exact_json(result, expected)
    assert _tree(home) == before


def test_agents_json_bytes_are_canonical(monkeypatch: pytest.MonkeyPatch) -> None:
    _inject_agents_name(monkeypatch)
    result, expected, payload = _invoke_capturing(monkeypatch, ["agents", "--json"])
    assert isinstance(payload, list)
    assert any(SHORTCODE in entry["name"] and ROCKET in entry["name"] for entry in payload)
    _assert_exact_json(result, expected)


def test_diff_json_bytes_are_canonical(mock_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = mock_home.resolve()
    _build_farm(home)
    before = _tree(home)
    result, expected, payload = _invoke_capturing(
        monkeypatch,
        ["diff", "shortcodes", "--sandbox", str(home), "--cwd", str(home), "--json"],
    )
    _assert_diff_shortcode(payload)
    _assert_exact_json(result, expected)
    assert _tree(home) == before


def test_doctor_json_bytes_are_canonical(mock_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = mock_home.resolve()
    _build_farm(home)
    _inject_doctor_message(monkeypatch)
    before = _tree(home)
    result, expected, payload = _invoke_capturing(
        monkeypatch,
        ["doctor", "--sandbox", str(home), "--cwd", str(home), "--json"],
    )
    findings = payload["findings"]
    assert findings
    assert any(
        SHORTCODE in finding["message"] and ROCKET in finding["message"] for finding in findings
    )
    _assert_exact_json(result, expected)
    assert _tree(home) == before


def test_compare_json_bytes_are_canonical(mock_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = mock_home.resolve()
    _build_farm(home)
    _inject_compare_entry_name(monkeypatch)
    before = _tree(home)
    result, expected, payload = _invoke_capturing(
        monkeypatch,
        [
            "compare",
            "--agent",
            "claude",
            "--agent",
            "codex",
            "--sandbox",
            str(home),
            "--cwd",
            str(home),
            "--json",
        ],
    )
    entries = payload["entries"]
    assert entries
    assert any(SHORTCODE in entry["name"] and ROCKET in entry["name"] for entry in entries)
    _assert_exact_json(result, expected)
    assert _tree(home) == before


def test_search_json_bytes_are_canonical(mock_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = mock_home.resolve()
    _build_farm(home)
    before = _tree(home)
    result, expected, payload = _invoke_capturing(
        monkeypatch,
        ["search", "score", "--sandbox", str(home), "--cwd", str(home), "--json"],
    )
    _assert_search_shortcode(payload)
    _assert_exact_json(result, expected)
    assert _tree(home) == before


def test_report_json_bytes_are_canonical(mock_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = mock_home.resolve()
    _build_farm(home)
    before = _tree(home)
    result, expected, payload = _invoke_capturing(
        monkeypatch,
        ["report", "--sandbox", str(home), "--cwd", str(home), "--json"],
    )
    _assert_scan_shortcode(payload["scan"])
    _assert_exact_json(result, expected)
    assert _tree(home) == before


def test_changes_json_bytes_are_canonical(mock_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = mock_home.resolve()
    _build_farm(home)
    baseline = core_build_report(home, home)
    saved = home / "saved.json"
    saved.write_text(canonical_dumps(baseline.to_dict()), encoding="utf-8")
    write_skill(
        home / ".claude" / "skills" / "shortcodes",
        _document("shortcodes", ADVERSARIAL_TEXT, "changed body\n"),
    )
    before = _tree(home)
    result, expected, payload = _invoke_capturing(
        monkeypatch,
        [
            "changes",
            "--against",
            str(saved),
            "--sandbox",
            str(home),
            "--cwd",
            str(home),
            "--json",
        ],
    )
    assert payload["changed"]
    assert result.stdout_bytes == expected
    assert result.stderr_bytes == b""
    assert b"\r" not in result.stdout_bytes
    assert result.stdout_bytes.endswith(b"\n") and not result.stdout_bytes.endswith(b"\n\n")
    assert _tree(home) == before


def test_matrix_json_bytes_are_canonical(mock_home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = mock_home.resolve()
    _build_farm(home)
    before = _tree(home)
    result, expected, payload = _invoke_capturing(
        monkeypatch,
        ["matrix", "--sandbox", str(home), "--cwd", str(home), "--json"],
    )
    assert payload["rows"]
    assert any(row["name"] == "shortcodes" for row in payload["rows"])
    assert result.stdout_bytes == expected
    assert result.stderr_bytes == b""
    assert b"\r" not in result.stdout_bytes
    assert result.stdout_bytes.endswith(b"\n") and not result.stdout_bytes.endswith(b"\n\n")
    assert _tree(home) == before


# ---------------------------------------------------------------------------
# Serializer pinning and stdout fallback
# ---------------------------------------------------------------------------


def test_literal_serializer_bytes_with_unsorted_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = {
        "z": f"score {SHORTCODE} then {ROCKET} {BRACKETS} {ACCENTED} {CHINESE}{TAB}end",
        "a": "first",
    }

    def controlled(_definitions: Any) -> list[dict[str, str]]:
        return [payload]

    monkeypatch.setattr(cli, "agents_payload", controlled)
    result = raw_runner.invoke(app, ["agents", "--json"])
    assert result.exit_code == 0
    expected = (
        b"[\n"
        b"  {\n"
        b'    "a": "first",\n'
        b'    "z": "score :100: then :rocket: [brackets] caf\\u00e9 '
        b'\\u4e2d\\u6587\\tend"\n'
        b"  }\n"
        b"]\n"
    )
    assert b":100:" in expected
    assert b"\x1b" not in result.stdout_bytes
    assert result.stdout_bytes == expected
    assert result.stderr_bytes == b""
    assert b"\r" not in result.stdout_bytes
    assert result.stdout_bytes.endswith(b"\n")
    assert not result.stdout_bytes.endswith(b"\n\n")


class _RecordingBuffer:
    def __init__(self) -> None:
        self.writes: list[bytes] = []
        self.flushes = 0

    def write(self, data: bytes) -> int:
        self.writes.append(data)
        return len(data)

    def flush(self) -> None:
        self.flushes += 1


class _BinaryStream:
    def __init__(self) -> None:
        self.buffer = _RecordingBuffer()


class _TextStream:
    def __init__(self) -> None:
        self.writes: list[str] = []
        self.flushes = 0

    def write(self, text: str) -> int:
        self.writes.append(text)
        return len(text)

    def flush(self) -> None:
        self.flushes += 1


def test_emit_json_writes_exact_bytes_once_and_flushes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stream = _BinaryStream()
    monkeypatch.setattr(sys, "stdout", stream)
    payload = {
        "z": f"score {SHORTCODE} then {ROCKET} {BRACKETS} {ACCENTED} {CHINESE}{TAB}end",
        "a": "first",
    }
    cli._emit_json(payload)
    expected = (json.dumps(payload, sort_keys=True, indent=2) + "\n").encode("utf-8")
    assert b":100:" in expected
    assert stream.buffer.writes == [expected]
    assert stream.buffer.flushes == 1


def test_emit_json_text_only_stdout_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    stream = _TextStream()
    monkeypatch.setattr(sys, "stdout", stream)
    payload = {
        "z": f"score {SHORTCODE} then {ROCKET} {BRACKETS} {ACCENTED} {CHINESE}{TAB}end",
        "a": "first",
    }
    cli._emit_json(payload)
    expected = json.dumps(payload, sort_keys=True, indent=2) + "\n"
    assert expected.count(SHORTCODE) == 1
    assert stream.writes == [expected]
    assert stream.flushes == 1


# ---------------------------------------------------------------------------
# --fail-on keeps exact output before the non-zero exit
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("command", ["scan", "doctor"])
def test_fail_on_emits_exact_json_before_exit_1(
    mock_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    command: str,
) -> None:
    home = mock_home.resolve()
    _build_farm(home)
    if command == "doctor":
        _inject_doctor_message(monkeypatch)
    args = [command, "--sandbox", str(home), "--cwd", str(home), "--json"]
    default_result, default_expected, default_payload = _invoke_capturing(
        monkeypatch, args, expect_exit=0
    )
    if command == "scan":
        _assert_scan_shortcode(default_payload)
    else:
        assert any(SHORTCODE in finding["message"] for finding in default_payload["findings"])
    _assert_exact_json(default_result, default_expected)

    failing_result, failing_expected, _ = _invoke_capturing(
        monkeypatch, [*args, "--fail-on", "error"], expect_exit=1
    )
    _assert_exact_json(failing_result, failing_expected)
    assert failing_result.stdout_bytes == default_result.stdout_bytes
    assert failing_expected == default_expected


# ---------------------------------------------------------------------------
# Stderr preserves literal shortcodes and brackets
# ---------------------------------------------------------------------------


def test_why_unknown_agent_stderr_preserves_shortcodes_and_brackets(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    _build_farm(home)
    agent = f"score {SHORTCODE} then {ROCKET} {BRACKETS} {ACCENTED}{CHINESE}"
    result = raw_runner.invoke(
        app,
        [
            "why",
            "shortcodes",
            "--agent",
            agent,
            "--sandbox",
            str(home),
            "--cwd",
            str(home),
            "--json",
        ],
    )
    assert result.exit_code == 2
    assert result.stdout_bytes == b""
    stderr = result.stderr_bytes
    assert f"unknown agent '{agent}'".encode() in stderr
    for token in (SHORTCODE, ROCKET, BRACKETS, ACCENTED, CHINESE):
        assert token.encode("utf-8") in stderr
    assert EMOJI_100 not in stderr and EMOJI_ROCKET not in stderr
    # CliRunner bypasses _SkillLensTyper.__call__ (skill_lens/cli.py:48), so
    # Windows in-process captured stderr keeps CRLF. Piped stderr LF is
    # asserted in tests/test_output_bytes.py.


def test_report_output_refusal_stderr_preserves_shortcodes_and_brackets(
    mock_home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    existing = tmp_path / "existing-report.md"
    existing.write_text("keep me", encoding="utf-8")
    original = cli._report_output_problem

    def augment(output: Path) -> str | None:
        problem = original(output)
        if problem is None:
            return None
        return f"{problem} score {SHORTCODE} then {ROCKET} {BRACKETS} {ACCENTED}{CHINESE}"

    monkeypatch.setattr(cli, "_report_output_problem", augment)
    result = raw_runner.invoke(
        app,
        ["report", "--sandbox", str(mock_home), "--output", str(existing)],
    )
    assert result.exit_code == 2
    assert result.stdout_bytes == b""
    stderr = result.stderr_bytes
    assert b"already exists" in stderr
    for token in (SHORTCODE, ROCKET, BRACKETS, ACCENTED, CHINESE):
        assert token.encode("utf-8") in stderr
    assert EMOJI_100 not in stderr and EMOJI_ROCKET not in stderr
    assert existing.read_text(encoding="utf-8") == "keep me"


# ---------------------------------------------------------------------------
# Static guard for all CLI error_console.print sites
# ---------------------------------------------------------------------------


def test_all_cli_error_console_prints_disable_emoji_markup_and_highlight() -> None:
    source = Path(cli.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "print"
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "error_console"
    ]
    assert len(calls) == 18, f"expected 18 CLI error_console.print calls, visited {len(calls)}"
    failures: list[str] = []
    for call in calls:
        keywords = {kw.arg: kw.value for kw in call.keywords if kw.arg is not None}
        for name, expected in (
            ("soft_wrap", True),
            ("emoji", False),
            ("markup", False),
            ("highlight", False),
        ):
            node = keywords.get(name)
            if not (isinstance(node, ast.Constant) and node.value is expected):
                failures.append(f"line {call.lineno}: {name} is not {expected!r}")
    assert failures == []


# ---------------------------------------------------------------------------
# Real subprocess pipe (portable automated check)
# ---------------------------------------------------------------------------


def test_subprocess_pipe_scan_json_matches_canonical_bytes(
    mock_home: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = mock_home.resolve()
    _build_farm(home)
    result, expected, payload = _invoke_capturing(
        monkeypatch,
        ["scan", "--sandbox", str(home), "--cwd", str(home), "--json"],
    )
    _assert_scan_shortcode(payload)
    _assert_exact_json(result, expected)

    env = {key: value for key, value in os.environ.items() if key not in _TERMINAL_OVERRIDES}
    env["HOME"] = str(home)
    env.pop("XDG_CONFIG_HOME", None)
    if IS_WINDOWS:
        env["USERPROFILE"] = str(home)
        drive, rest = os.path.splitdrive(str(home))
        env["HOMEDRIVE"] = drive
        env["HOMEPATH"] = rest or "\\"
    repo = Path(__file__).resolve().parents[1]
    env["PYTHONPATH"] = str(repo) + (
        os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
    )
    env["COLUMNS"] = "100"
    child = subprocess.run(
        [
            sys.executable,
            "-m",
            "skill_lens.cli",
            "scan",
            "--sandbox",
            str(home),
            "--cwd",
            str(home),
            "--json",
        ],
        cwd=str(home),
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=120,
        check=False,
    )
    assert child.returncode == 0, child.stderr
    assert child.stderr == b""
    assert child.stdout == expected
    assert b":100:" in child.stdout
    assert EMOJI_100 not in child.stdout and EMOJI_ROCKET not in child.stdout
    assert b"\r" not in child.stdout
    assert child.stdout.endswith(b"\n") and not child.stdout.endswith(b"\n\n")
