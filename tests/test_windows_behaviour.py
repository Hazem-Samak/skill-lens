"""Windows behaviour tests (plan 2026-12-02, implementation step 6).

Most tests here run on every operating system. Folder links are made with
:func:`make_folder_link`, which is always a **junction** on Windows (even
where real symlinks are allowed) and a directory symlink on macOS/Linux, so
each test pins the junction rule on Windows and its symlink twin elsewhere.
Tests about a fact only Windows has (drive letters, 8.3 short names,
``USERPROFILE``) are marked Windows-only.

Covered already by Phase 1 and therefore not repeated here:
``USERPROFILE`` beating ``HOME`` and ``~`` in ``--sandbox``
(``test_windows_support.py``), the Codex disabled-path matcher as a pure
function, the six-roots platform filter, the un-patched system-root folder
function, the display form, and ACL-denied folders in ``doctor``
(``test_doctor.py``), ``report`` (``test_report.py``), tree walks
(``test_incomplete_tree.py``) and parsing (``test_parser.py``).
"""

from __future__ import annotations

import json
import os
import string
from pathlib import Path
from types import MappingProxyType, SimpleNamespace
from typing import Any

import pytest

from skill_lens.cli import app
from skill_lens.core import config as config_module
from skill_lens.core import discovery as discovery_module
from skill_lens.core import paths
from skill_lens.core.config import ResolvedAgentControls, resolve_agent_controls
from skill_lens.core.discovery import discover
from skill_lens.core.resolver import resolve_skill
from skill_lens.models.enums import HeadlineState
from skill_lens.registry import REGISTRY_DIR
from skill_lens.registry.loader import load_agent_file, load_registry
from tests.fixtures.builders import make_skill, write_skill
from tests.fixtures.oshelpers import (
    IS_WINDOWS,
    deny_read,
    is_link,
    make_folder_link,
    restore_read,
    set_test_home,
    toml_text,
)
from tests.fixtures.plain_runner import PlainRunner

runner = PlainRunner()
windows_only = pytest.mark.skipif(not IS_WINDOWS, reason="a Windows-only fact")


def _invoke(args: list[str]) -> Any:
    result = runner.invoke(app, args)
    assert result.exception is None or isinstance(result.exception, SystemExit), result.output
    return result


def _scan(home: Path, *extra: str) -> dict[str, Any]:
    result = _invoke(["scan", "--json", "--sandbox", str(home), *extra])
    assert result.exit_code == 0, result.output
    payload: dict[str, Any] = json.loads(result.stdout)
    return payload


def _by_name(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {skill["name"]: skill for skill in payload["skills"]}


def _doctor(home: Path) -> list[dict[str, Any]]:
    result = _invoke(["doctor", "--json", "--sandbox", str(home)])
    assert result.exit_code == 0, result.output
    findings: list[dict[str, Any]] = json.loads(result.stdout)["findings"]
    return findings


@pytest.fixture
def home(mock_home: Path) -> Path:
    return mock_home


# --- links between agents (junction farms) ------------------------------------------


def _farm(home: Path) -> Path:
    library = home / ".agents" / "skills" / "deploy"
    make_skill(library, "deploy", "Deploy helper.")
    for agent_dir in (".claude/skills", ".config/opencode/skills"):
        parent = home / agent_dir
        parent.mkdir(parents=True)
        make_folder_link(library, parent / "deploy")
    return library


def test_junction_farm_is_one_canonical_skill_with_n_entrypoints(home: Path) -> None:
    library = _farm(home)
    assert is_link(home / ".claude" / "skills" / "deploy")
    skills = _by_name(_scan(home))
    assert list(skills) == ["deploy"]
    deploy = skills["deploy"]
    assert deploy["is_symlink"] is True
    # The library folder is an entrypoint too (Codex and OpenCode read
    # ~/.agents/skills), plus one per junction.
    assert deploy["entrypoint_count"] == 3
    assert Path(deploy["canonical_path"]) == library.resolve()
    assert deploy["health_status"] == "ok"


def test_doctor_reports_a_junction_farm_and_a_broken_junction(home: Path) -> None:
    _farm(home)
    make_folder_link(home / "gone", home / ".claude" / "skills" / "ghost")
    findings = _doctor(home)
    codes = {finding["code"]: finding for finding in findings}
    assert "symlink_farm" in codes
    dangling = [f for f in findings if f["severity"] == "error"]
    assert len(dangling) == 1
    assert (
        "'~/.claude/skills/ghost' links to a target that does not exist" in (dangling[0]["message"])
    )


def test_broken_junction_is_reported_dangling(home: Path) -> None:
    make_folder_link(home / "gone", home / ".claude" / "skills" / "ghost")
    ghost = _by_name(_scan(home))["ghost"]
    assert ghost["health_status"] == "dangling_symlink"
    assert ghost["is_symlink"] is True


def test_junction_cycle_ends_and_is_reported(home: Path) -> None:
    skills = home / ".claude" / "skills"
    skills.mkdir(parents=True)
    make_folder_link(skills / "b", skills / "a")
    make_folder_link(skills / "a", skills / "b")
    payload = _scan(home)
    statuses = {skill["name"]: skill["health_status"] for skill in payload["skills"]}
    assert set(statuses) == {"a", "b"}
    assert all(status != "ok" for status in statuses.values())


# --- links inside one skill folder ------------------------------------------------


def _twin_skills(home: Path) -> tuple[Path, Path]:
    plain = home / ".claude" / "skills" / "plain"
    linked = home / ".claude" / "skills" / "linked"
    for skill in (plain, linked):
        make_skill(skill, skill.name, "Same body.", body="# Same\n")
        (skill / "assets").mkdir()
        (skill / "assets" / "a.txt").write_text("asset\n", encoding="utf-8")
    return plain, linked


def test_junctions_inside_a_skill_are_not_descended(home: Path) -> None:
    """The fingerprint with an outside and a looping junction equals the one without."""
    _plain, linked = _twin_skills(home)
    before = _by_name(_scan(home))["linked"]["content_hash"]
    assert before is not None
    outside = home / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("not part of the skill\n", encoding="utf-8")
    make_folder_link(outside, linked / "outside_link")
    make_folder_link(linked, linked / "loop_back")

    after = _by_name(_scan(home))["linked"]
    assert after["traversal_complete"] is True
    assert after["content_hash"] == before


def test_broken_junction_inside_a_skill_makes_it_incomplete(home: Path) -> None:
    plain, linked = _twin_skills(home)
    make_folder_link(home / "gone", linked / "dangling")
    skills = _by_name(_scan(home))
    assert skills["plain"]["traversal_complete"] is True
    assert skills["linked"]["traversal_complete"] is False
    assert skills["linked"]["content_hash"] is None


def test_junction_inside_an_opencode_root_is_still_listed(home: Path) -> None:
    library = home / "library" / "nested-skill"
    make_skill(library, "nested-skill", "Nested.")
    group = home / ".config" / "opencode" / "skills" / "group"
    group.mkdir(parents=True)
    link = make_folder_link(library, group / "nested-skill")
    registry = load_registry()
    index = discover(home=home, cwd=home, registry=registry)
    entrypoints = {Path(entry.entrypoint_path) for entry in index.entries}
    assert link in entrypoints


# --- an access-denied folder --------------------------------------------------------


def test_access_denied_skill_folder_in_scan(home: Path) -> None:
    blocked = home / ".claude" / "skills" / "blocked"
    make_skill(blocked, "blocked", "Blocked.")
    make_skill(home / ".claude" / "skills" / "open", "open", "Open.")
    deny_read(blocked)
    try:
        payload = _scan(home)
    finally:
        restore_read(blocked)
    skills = _by_name(payload)
    assert skills["open"]["health_status"] == "ok"
    assert skills["blocked"]["health_status"] == "unreadable_skill"


# --- line ends and byte-order mark --------------------------------------------------


@pytest.mark.parametrize("bom", [b"", b"\xef\xbb\xbf"], ids=["crlf", "bom+crlf"])
def test_crlf_skill_parses_and_hashes_like_its_lf_twin(tmp_path: Path, bom: bytes) -> None:
    text = "---\nname: twin\ndescription: Same text.\n---\n# Body\n\nLine two.\n"
    results = []
    for name, body in (("lf", text), ("crlf", text.replace("\n", "\r\n"))):
        home = tmp_path / name
        skill = home / ".claude" / "skills" / "twin"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_bytes(bom + body.encode())
        twin = _by_name(_scan(home))["twin"]
        results.append((twin["parse_status"], twin["description"], twin["content_hash"]))
    assert results[0] == results[1]
    assert results[0][0] == "valid"
    assert results[0][1] == "Same text."


def test_bom_skill_parses_like_the_plain_one(home: Path) -> None:
    write_skill(
        home / ".claude" / "skills" / "bom",
        "﻿---\r\nname: bom\r\ndescription: With a BOM.\r\n---\r\nBody\r\n",
    )
    bom = _by_name(_scan(home))["bom"]
    assert bom["parse_status"] == "valid"
    assert bom["description"] == "With a BOM."


# --- one folder, several spellings ----------------------------------------------------


def _project(home: Path) -> Path:
    project = home / "Work" / "Project"
    (project / ".git").mkdir(parents=True)
    make_skill(project / ".claude" / "skills" / "local", "local", "Local.")
    return project


def _skill_summary(payload: dict[str, Any]) -> list[tuple[str, str, int]]:
    return sorted(
        (skill["name"], skill["scope"], skill["entrypoint_count"]) for skill in payload["skills"]
    )


@windows_only
def test_mixed_case_and_drive_letter_spellings_find_the_same_skills(home: Path) -> None:
    project = _project(home)
    expected = _skill_summary(_scan(home, "--cwd", str(project)))
    assert ("local", "project", 1) in expected
    text = str(project)
    drive, rest = os.path.splitdrive(text)
    spellings = [
        text.upper(),
        text.lower(),
        drive.lower() + rest,
        drive.upper() + rest.replace("\\", "/"),
    ]
    for spelling in spellings:
        assert _skill_summary(_scan(home, "--cwd", spelling)) == expected, spelling


@pytest.mark.parametrize("style", ["backslash", "forward", "other-case", "folder"])
def test_codex_disabled_path_spellings(home: Path, style: str) -> None:
    (home / ".git").mkdir()
    skill_dir = home / ".codex" / "skills" / "calculator"
    make_skill(skill_dir, "calculator", "Math helper")
    written = str((skill_dir / "SKILL.md").resolve())
    if style == "forward" and IS_WINDOWS:
        written = written.replace("\\", "/")
    elif style == "other-case":
        written = written.swapcase()
    elif style == "folder":
        written = str(skill_dir.resolve())
    config = home / ".codex" / "config.toml"
    config.write_text(
        f'[[skills.config]]\npath = "{toml_text(written)}"\nenabled = false\n',
        encoding="utf-8",
    )
    registry = load_registry()
    index = discover(home=home, cwd=home, registry=registry)
    result = resolve_skill(
        "calculator", "codex", cwd=home, home=home, index=index, registry=registry
    )
    if style == "other-case" and not IS_WINDOWS:
        # macOS/Linux compare bytes exactly: another case names another file.
        assert result.headline is not HeadlineState.DISABLED
    else:
        assert result.headline is HeadlineState.DISABLED


def _use_windows_platform(monkeypatch: pytest.MonkeyPatch) -> None:
    """Swap the module's platform source so Windows rules run on any host."""
    monkeypatch.setattr(config_module, "sys", SimpleNamespace(platform="win32"))


def _write_codex_config(home: Path, entries: dict[str, bool]) -> None:
    config = home / ".codex" / "config.toml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(
        "".join(
            f'[[skills.config]]\npath = "{toml_text(path)}"\nenabled = {str(enabled).lower()}\n'
            for path, enabled in entries.items()
        ),
        encoding="utf-8",
    )


def test_codex_windows_controls_accept_drive_and_unc_paths(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_windows_platform(monkeypatch)
    monkeypatch.setattr(config_module, "_resolve_config_path", lambda path: str(path))
    _write_codex_config(
        home,
        {
            r"C:\Skills\Calc\SKILL.md": False,
            r"\\server\share\skills\calc": False,
            r"D:\Skills\Enabled\SKILL.md": True,
        },
    )
    controls = resolve_agent_controls(
        load_agent_file(REGISTRY_DIR / "codex.toml", "win32"), home, home
    )
    assert controls.is_codex_path_disabled(r"c:/skills/calc")
    assert controls.is_codex_path_disabled(r"C:\SKILLS\CALC\skill.md")
    assert controls.is_codex_path_disabled(r"\\SERVER\SHARE\SKILLS\CALC")
    assert not controls.is_codex_path_disabled(r"D:\Skills\Enabled")


def test_codex_injected_windows_controls_respect_enabled_and_spellings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _use_windows_platform(monkeypatch)
    disabled = {
        r"C:\Users\Me\.codex\skills\calc\SKILL.md": False,
        r"C:\Users\Me\.codex\skills\enabled\SKILL.md": True,
    }
    controls = ResolvedAgentControls(
        agent_id="codex",
        codex_disabled_paths=MappingProxyType(disabled),
    )
    assert controls.is_codex_path_disabled(r"c:/users/me/.codex/skills/calc")
    assert controls.is_codex_path_disabled(r"C:\USERS\ME\.codex\skills\calc\skill.md")
    assert not controls.is_codex_path_disabled(r"C:\Users\Me\.codex\skills\enabled")


def test_codex_windows_unqualified_controls_are_refused_without_resolution(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_windows_platform(monkeypatch)
    unqualified = [
        r"\Users\Me\.codex\skills\calc\SKILL.md",
        "/Users/Me/.codex/skills/calc/SKILL.md",
        r"C:Users\Me\.codex\skills\calc\SKILL.md",
    ]
    _write_codex_config(home, dict.fromkeys(unqualified, False))

    def _must_not_resolve(path: Path) -> str:
        raise AssertionError(f"unqualified Codex path was resolved: {path}")

    monkeypatch.setattr(config_module, "_resolve_config_path", _must_not_resolve)
    controls = resolve_agent_controls(
        load_agent_file(REGISTRY_DIR / "codex.toml", "win32"), home, home
    )
    assert not controls.codex_disabled_paths
    relative_unsupported = controls.unsupported_controls.count(
        "Relative path in Codex config is unsupported"
    )
    assert relative_unsupported == len(unqualified)
    assert not controls.is_codex_path_disabled(r"C:\Users\Me\.codex\skills\calc")


@windows_only
def test_codex_windows_slash_rooted_and_drive_relative_controls_are_refused(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (home / ".git").mkdir()
    skill_dir = home / ".codex" / "skills" / "calculator"
    make_skill(skill_dir, "calculator", "Math helper")
    real = str((skill_dir / "SKILL.md").resolve())
    drive, tail = os.path.splitdrive(real)
    assert drive and tail.startswith("\\")
    rooted = tail
    drive_relative = drive + tail.lstrip("\\")
    config = home / ".codex" / "config.toml"
    config.write_text(
        f'[[skills.config]]\npath = "{toml_text(rooted)}"\nenabled = false\n'
        f'[[skills.config]]\npath = "{toml_text(drive_relative)}"\nenabled = false\n',
        encoding="utf-8",
    )

    def _must_not_resolve(path: Path) -> str:
        raise AssertionError(f"unqualified Codex path was resolved: {path}")

    monkeypatch.setattr(config_module, "_resolve_config_path", _must_not_resolve)
    registry = load_registry()
    controls = resolve_agent_controls(registry["codex"], home, home)
    assert not controls.codex_disabled_paths
    result = resolve_skill(
        "calculator",
        "codex",
        cwd=home,
        home=home,
        index=discover(home=home, cwd=home, registry=registry),
        registry=registry,
        controls=controls,
    )
    assert result.headline is not HeadlineState.DISABLED


# --- --cwd and the sandbox ----------------------------------------------------------


def _other_drive(than: Path) -> str:
    own = os.path.splitdrive(str(than.resolve()))[0].upper()
    for letter in string.ascii_uppercase:
        drive = f"{letter}:"
        if drive != own and os.path.isdir(drive + "\\"):
            return drive
    # No second drive: a letter that does not exist must be refused just as cleanly.
    for letter in reversed(string.ascii_uppercase):
        drive = f"{letter}:"
        if drive != own and not os.path.exists(drive + "\\"):
            return drive
    raise AssertionError("no spare drive letter")


@windows_only
def test_cwd_on_another_drive_under_sandbox_is_a_clean_refusal(home: Path) -> None:
    other = _other_drive(home) + "\\"
    result = runner.invoke(app, ["scan", "--sandbox", str(home), "--cwd", other])
    assert result.exit_code == 2
    assert result.exception is None or isinstance(result.exception, SystemExit)
    assert "Traceback" not in result.output
    flat = " ".join(result.output.replace("│", " ").split())
    assert "--cwd must stay inside --sandbox" in flat
    assert f"got {other}" in flat


@windows_only
def test_junction_to_a_folder_on_another_drive(home: Path) -> None:
    """A junction can cross drives (a symlink is not needed for that)."""
    repo_skill_parent = Path(__file__).resolve().parent / "fixtures"
    if (
        os.path.splitdrive(str(repo_skill_parent))[0].upper()
        == os.path.splitdrive(str(home.resolve()))[0].upper()
    ):
        # Only one drive in reach: the same rule is exercised on one drive.
        repo_skill_parent = home / "same-drive"
        repo_skill_parent.mkdir()
    target = repo_skill_parent
    parent = home / ".claude" / "skills"
    parent.mkdir(parents=True)
    link = make_folder_link(target, parent / "far")
    assert is_link(link)
    registry = load_registry()
    index = discover(home=home, cwd=home, registry=registry)
    entries = [e for e in index.entries if Path(e.entrypoint_path) == link]
    assert entries, "the cross-drive junction is not discovered"


# --- the home folder ----------------------------------------------------------------


def _short_name(path: Path) -> str | None:
    import ctypes

    buffer = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetShortPathNameW(str(path), buffer, len(buffer))  # type: ignore[attr-defined,unused-ignore]
    if not length:
        return None
    short = buffer.value
    return short if short.lower() != str(path).lower() else None


@windows_only
def test_home_given_by_its_short_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    long_home = tmp_path / "Long Home Folder Name"
    make_skill(long_home / ".claude" / "skills" / "deploy", "deploy", "Deploy.")
    short = _short_name(long_home)
    if short is None:
        # The volume keeps no 8.3 names; the long spelling is all there is.
        short = str(long_home)
    paths.set_sandbox(None)
    set_test_home(monkeypatch, short)
    for args in (["--sandbox", short], ["--sandbox", str(long_home)], []):
        # The last run has no sandbox: the home comes from USERPROFILE, spelled short.
        result = _invoke(["scan", *args])
        assert result.exit_code == 0, result.output
        assert "~/.claude/skills/deploy" in result.stdout, (args, result.stdout)


def test_tilde_cwd_agrees_with_the_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    profile = tmp_path / "profile"
    project = profile / "proj"
    (project / ".git").mkdir(parents=True)
    make_skill(project / ".claude" / "skills" / "local", "local", "Local.")
    paths.set_sandbox(None)
    set_test_home(monkeypatch, profile)
    if IS_WINDOWS:
        monkeypatch.setenv("HOME", str(tmp_path / "msys-home"))
    result = _invoke(["scan", "--json", "--sandbox", str(profile), "--cwd", "~/proj"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert Path(payload["cwd"]) == project.resolve()
    assert "local" in {skill["name"] for skill in payload["skills"]}


# --- report --output --------------------------------------------------------------------


def test_report_output_file_is_utf8_with_lf(home: Path) -> None:
    make_skill(home / ".claude" / "skills" / "deploy", "deploy", "Deploy مرحبا.")
    target = home.parent / "report.md"
    result = _invoke(["report", "--sandbox", str(home), "--output", str(target)])
    assert result.exit_code == 0, result.output
    data = target.read_bytes()
    assert b"\r" not in data
    text = data.decode("utf-8")
    assert "مرحبا" in text
    piped = _invoke(["report", "--sandbox", str(home)])

    def without_clock(raw: bytes) -> list[bytes]:
        return [line for line in raw.split(b"\n") if b"Generated (UTC)" not in line]

    # The same bytes as the piped report, apart from the time it was made.
    assert without_clock(piped.stdout_bytes) == without_clock(data)


# --- the Windows system root --------------------------------------------------------------


def _unpatched_directories_for_root() -> Any:
    """The real ``_directories_for_root`` behind the autouse isolation wrapper."""
    patched = discovery_module._directories_for_root
    for cell in patched.__closure__ or ():
        value = cell.cell_contents
        if callable(value) and getattr(value, "__name__", "") == "_directories_for_root":
            return value
    return patched  # the isolation fixture is not active


@pytest.mark.parametrize("platform", ["win32", "linux"])
def test_system_root_is_scanned_live_only_and_built_unpatched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, platform: str
) -> None:
    """``/etc/codex`` is never asked for on Windows; the ProgramData root only live."""
    codex = load_agent_file(REGISTRY_DIR / "codex.toml", platform)
    [system] = [root for root in codex.roots if root.is_absolute]
    assert ("/etc/codex" in system.path) is (platform != "win32")
    asked: list[str] = []
    fake = tmp_path / "system-skills"

    def recording_folder(path_text: str, environ: Any) -> Path:
        asked.append(path_text)
        return fake

    monkeypatch.setattr(discovery_module, "system_root_folder", recording_folder)
    directories_for_root = _unpatched_directories_for_root()
    home = tmp_path / "home"
    home.mkdir()

    paths.set_sandbox(home)
    try:
        assert directories_for_root(home, home, system, None) == []
    finally:
        paths.set_sandbox(None)
    assert asked == []

    set_test_home(monkeypatch, home)
    assert directories_for_root(home, home, system, None) == [(fake, False)]
    assert asked == [system.path]


# --- Codex config.toml saved with a byte-order mark ---------------------------------------


def test_codex_config_with_a_bom_is_read_like_one_without() -> None:
    from skill_lens.core.config import decode_codex_config_with_status

    toml = b'[[skills.config]]\npath = "/x/SKILL.md"\nenabled = false\n'
    plain = decode_codex_config_with_status(toml)
    assert plain[2] is None
    assert decode_codex_config_with_status(b"\xef\xbb\xbf" + toml) == plain
    assert decode_codex_config_with_status(b"\xef\xbb\xbf" + toml.replace(b"\n", b"\r\n")) == (
        plain
    )
    assert decode_codex_config_with_status(b"\xff\xfe")[2] == "malformed"
