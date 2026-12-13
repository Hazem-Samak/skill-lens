"""Focused tests for the Windows-support decisions (plan 2026-12-02, D1-D9).

Platform-dependent logic is written as small functions that take the
platform as a parameter, so both branches run on every operating system.
Tests that need a real folder link use :func:`make_link`: a real symlink
where the account may create one, a junction on Windows otherwise.
"""

from __future__ import annotations

import io
import os
import stat
import sys
from dataclasses import replace
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from typing import Any

import pytest

from skill_lens import cli
from skill_lens.core import oscompat, paths
from skill_lens.core.config import codex_path_disabled
from skill_lens.core.discovery import DiscoveredEntry, RootHit
from skill_lens.core.hasher import (
    IncompleteTreeError,
    hash_file,
    hash_path,
    hash_path_bounded,
    iter_files,
)
from skill_lens.core.parser import canonicalize
from skill_lens.core.resolver import (
    Candidate,
    _lexical_display,
    _winner_label,
)
from skill_lens.models.enums import Scope
from skill_lens.models.parsing import CanonicalResult, CanonicalStatus
from skill_lens.registry import REGISTRY_DIR
from skill_lens.registry.loader import load_agent_file, roots_for_platform
from skill_lens.render import make_console
from tests.conftest import _is_protected_text, check_not_real_profile
from tests.fixtures.builders import make_skill
from tests.fixtures.oshelpers import (
    IS_WINDOWS,
    deny_read,
    is_link,
    make_folder_link,
    make_link,
    restore_read,
    running_as_root,
    set_test_home,
)

# --- D4: link detection ------------------------------------------------------------


def _fake_stat(mode: int, tag: int | None = None, ino: int = 7, dev: int = 3) -> SimpleNamespace:
    fields: dict[str, int] = {"st_mode": mode, "st_ino": ino, "st_dev": dev}
    if tag is not None:
        fields["st_reparse_tag"] = tag
    return SimpleNamespace(**fields)


def test_is_link_stat_symlink_on_every_platform() -> None:
    link = _fake_stat(stat.S_IFLNK | 0o777)
    assert oscompat.is_link_stat(link, "linux")
    assert oscompat.is_link_stat(link, "darwin")
    assert oscompat.is_link_stat(link, "win32")


def test_is_link_stat_junction_only_on_windows() -> None:
    junction = _fake_stat(stat.S_IFDIR | 0o777, tag=oscompat.IO_REPARSE_TAG_MOUNT_POINT)
    assert oscompat.is_link_stat(junction, "win32")
    assert not oscompat.is_link_stat(junction, "linux")
    plain = _fake_stat(stat.S_IFDIR | 0o777, tag=0)
    assert not oscompat.is_link_stat(plain, "win32")
    other_reparse = _fake_stat(stat.S_IFDIR | 0o777, tag=0x8000001B)  # app-exec link
    assert not oscompat.is_link_stat(other_reparse, "win32")
    no_tag = _fake_stat(stat.S_IFDIR | 0o777)
    assert not oscompat.is_link_stat(no_tag, "win32")


def test_is_junction_is_false_off_windows(tmp_path: Path) -> None:
    folder = tmp_path / "plain"
    folder.mkdir()
    assert not oscompat.is_junction(folder, "linux")
    assert not oscompat.is_junction(folder, "win32")
    assert not oscompat.is_junction(tmp_path / "missing", "win32")


def test_is_link_sees_a_folder_link(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    link = make_link(target, tmp_path / "link", directory=True)
    assert oscompat.is_link(link)
    assert not oscompat.is_link(target)


@pytest.mark.skipif(not IS_WINDOWS, reason="junctions exist only on Windows")
def test_a_junction_is_a_link_but_not_a_symlink(tmp_path: Path) -> None:
    import _winapi  # type: ignore[import-not-found,unused-ignore]

    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "junction"
    _winapi.CreateJunction(str(target), str(link))
    assert not link.is_symlink()
    assert oscompat.is_junction(link)
    assert oscompat.is_link(link)
    assert not oscompat.is_link(link, "linux")


def test_strip_extended_prefix() -> None:
    strip = oscompat.strip_extended_prefix
    assert strip("\\\\?\\C:\\Users\\me\\x", "win32") == "C:\\Users\\me\\x"
    assert strip("\\\\?\\UNC\\server\\share\\x", "win32") == "\\\\server\\share\\x"
    volume = "\\\\?\\Volume{0b7e6f5a-1111-2222-3333-444455556666}\\x"
    assert strip(volume, "win32") == volume
    assert strip("C:\\plain", "win32") == "C:\\plain"
    assert strip("\\\\?\\C:\\Users\\me\\x", "linux") == "\\\\?\\C:\\Users\\me\\x"
    assert strip("../relative", "darwin") == "../relative"


def test_link_cycle_key_adds_the_path_only_for_a_zero_windows_file_id() -> None:
    st = _fake_stat(stat.S_IFLNK, ino=0, dev=5)
    assert oscompat.link_cycle_key(st, "C:\\A\\Link", "linux") == (5, 0)
    key_a = oscompat.link_cycle_key(st, "C:\\A\\Link", "win32")
    key_b = oscompat.link_cycle_key(st, "C:\\B\\Link", "win32")
    assert len(key_a) == 3 and key_a != key_b
    assert key_a == oscompat.link_cycle_key(st, "c:/a/link", "win32")
    real_id = _fake_stat(stat.S_IFLNK, ino=42, dev=5)
    assert oscompat.link_cycle_key(real_id, "C:\\A\\Link", "win32") == (5, 42)


def test_prune_junctions_is_a_no_op_off_windows(tmp_path: Path) -> None:
    names = ["a", "b"]
    assert oscompat.prune_junctions(tmp_path, names, "linux") == []
    assert names == ["a", "b"]


def test_unresolvable_link_reason(tmp_path: Path) -> None:
    live = tmp_path / "live"
    live.mkdir()
    assert oscompat.unresolvable_link_reason(live) is None
    assert oscompat.unresolvable_link_reason(tmp_path / "missing") == "disappeared"


# --- D4: canonicalize over folder links -----------------------------------------------


def test_canonicalize_follows_a_folder_link(tmp_path: Path) -> None:
    target = tmp_path / "library" / "deploy"
    make_skill(target, "deploy", "Deploy.")
    (tmp_path / "agent").mkdir()
    link = make_link(target, tmp_path / "agent" / "deploy", directory=True)
    result = canonicalize(link)
    assert result.status is CanonicalStatus.OK
    assert result.is_symlink is True
    assert Path(result.resolved_path or "") == target.resolve()


def test_canonicalize_broken_folder_link(tmp_path: Path) -> None:
    link = make_link(tmp_path / "gone", tmp_path / "link", directory=True)
    assert canonicalize(link).status is CanonicalStatus.BROKEN


def test_canonicalize_folder_link_cycle(tmp_path: Path) -> None:
    a = tmp_path / "a"
    b = tmp_path / "b"
    make_link(b, a, directory=True)
    make_link(a, b, directory=True)
    assert canonicalize(a).status is CanonicalStatus.CYCLE
    selfish = tmp_path / "self"
    make_link(selfish, selfish, directory=True)
    assert canonicalize(selfish).status is CanonicalStatus.CYCLE


# --- D4: tree walks treat a folder link inside a skill like a directory symlink ---------


def _skill_with_asset(root: Path) -> Path:
    skill = root / "deploy"
    make_skill(skill, "deploy", "Deploy.")
    (skill / "assets").mkdir()
    (skill / "assets" / "a.txt").write_text("asset\n", encoding="utf-8")
    return skill


def test_live_folder_link_inside_a_skill_is_not_descended(tmp_path: Path) -> None:
    """Twin of the macOS/Linux rule: a live directory link adds no entry or hash."""
    plain = _skill_with_asset(tmp_path / "plain")
    linked = _skill_with_asset(tmp_path / "linked")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("not part of the skill\n", encoding="utf-8")
    make_link(outside, linked / "outside_link", directory=True)
    make_link(linked, linked / "loop_back", directory=True)

    assert iter_files(linked) == iter_files(plain)
    assert hash_path(linked) == hash_path(plain)


def test_broken_folder_link_inside_a_skill_makes_the_tree_incomplete(tmp_path: Path) -> None:
    skill = _skill_with_asset(tmp_path)
    make_link(tmp_path / "gone", skill / "dangling", directory=True)
    with pytest.raises(IncompleteTreeError) as info:
        hash_path(skill)
    assert info.value.reason == "disappeared"
    assert info.value.path == skill / "dangling"


def test_self_pointing_folder_link_inside_a_skill_makes_the_tree_incomplete(
    tmp_path: Path,
) -> None:
    skill = _skill_with_asset(tmp_path)
    selfish = skill / "selfish"
    make_link(selfish, selfish, directory=True)
    with pytest.raises(IncompleteTreeError) as info:
        hash_path(skill)
    assert info.value.reason == "io"


@pytest.mark.parametrize("maker", [make_link, make_folder_link], ids=["link", "folder_link"])
def test_an_unresolvable_folder_link_read_as_a_file_gives_the_link_reason(
    tmp_path: Path, maker: Any
) -> None:
    """``os.walk`` lists a broken or self-pointing directory symlink as a file.

    Reading it as a file then fails. macOS/Linux say "not found" (broken) or
    "too many levels of links" (self-pointing); Windows says "access denied"
    for both (measured with junctions; CI showed the same for real directory
    symlinks). Every platform must report the link's own reason.
    """
    broken = maker(tmp_path / "gone", tmp_path / "broken")
    selfish = maker(tmp_path / "selfish", tmp_path / "selfish")
    for link, reason in ((broken, "disappeared"), (selfish, "io")):
        with pytest.raises(IncompleteTreeError) as info:
            hash_file(link)
        assert (info.value.reason, info.value.path) == (reason, link)
        with pytest.raises(IncompleteTreeError) as info:
            hash_path_bounded(link, max_bytes=1024)
        assert (info.value.reason, info.value.path) == (reason, link)


def test_the_walk_start_may_itself_be_a_folder_link(tmp_path: Path) -> None:
    skill = _skill_with_asset(tmp_path / "real")
    link = make_link(skill, tmp_path / "link", directory=True)
    assert iter_files(link) == iter_files(skill)


def test_walk_lets_the_caller_see_a_link_before_skipping_it(tmp_path: Path) -> None:
    target = tmp_path / "target"
    (target / "deep").mkdir(parents=True)
    base = tmp_path / "base"
    base.mkdir()
    make_link(target, base / "link", directory=True)
    steps = [(dirpath, list(dirnames)) for dirpath, dirnames, _files in oscompat.walk(base)]
    assert steps[0][1] == ["link"]
    assert [Path(dirpath).name for dirpath, _names in steps] == ["base"]


# --- D1: home folder and ``~`` ------------------------------------------------------------


def test_env_home_windows_prefers_userprofile() -> None:
    env = {"USERPROFILE": "C:\\Users\\me", "HOME": "/c/msys/home/me"}
    assert oscompat.env_home(env, "win32") == Path("C:\\Users\\me")
    assert oscompat.env_home({"HOME": "D:\\home"}, "win32") == Path("D:\\home")
    assert oscompat.env_home({"USERPROFILE": "", "HOME": "D:\\h"}, "win32") == Path("D:\\h")
    assert oscompat.env_home({}, "win32") == Path("~").expanduser()


def test_env_home_posix_keeps_home() -> None:
    env = {"USERPROFILE": "C:\\Users\\me", "HOME": "/home/me"}
    assert oscompat.env_home(env, "linux") == Path("/home/me")
    assert oscompat.env_home({}, "darwin") == Path("~").expanduser()


def test_expand_user_windows_uses_the_environment_home() -> None:
    env = {"USERPROFILE": "C:\\Users\\me", "HOME": "X:\\other"}
    assert oscompat.expand_user(Path("~"), env, "win32") == Path("C:\\Users\\me")
    assert oscompat.expand_user(Path("~/a/b"), env, "win32") == Path("C:\\Users\\me", "a", "b")
    assert oscompat.expand_user(Path("rel/x"), env, "win32") == Path("rel/x")


def test_expand_user_posix_is_expanduser_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    for text in ("~", "~/a", "plain/x", "/abs"):
        assert oscompat.expand_user(Path(text), {}, "linux") == Path(text).expanduser()


def test_home_follows_userprofile_on_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths.set_sandbox(None)
    profile = tmp_path / "profile"
    profile.mkdir()
    set_test_home(monkeypatch, profile)
    if IS_WINDOWS:
        monkeypatch.setenv("HOME", str(tmp_path / "msys-home"))
    assert paths.home() == profile


def test_sandbox_tilde_expands_to_the_environment_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "h"
    (home / "box").mkdir(parents=True)
    set_test_home(monkeypatch, home)
    try:
        paths.set_sandbox("~/box")
        assert paths.get_sandbox() == (home / "box").resolve()
    finally:
        paths.set_sandbox(None)


# --- D2 / D6: display form and path text matching --------------------------------------


def test_display_uses_forward_slashes_under_home(sandbox: Path) -> None:
    assert paths.display(sandbox / ".claude" / "skills" / "deploy") == "~/.claude/skills/deploy"
    assert paths.display(sandbox) == "~"


def test_lexical_display_windows_ignores_case_and_separators() -> None:
    home = "C:\\Users\\Me"
    assert _lexical_display("C:\\Users\\Me\\.claude\\skills\\x", home, "win32") == (
        "~/.claude/skills/x"
    )
    assert _lexical_display("c:/users/me/.claude/skills/x", home, "win32") == "~/.claude/skills/x"
    assert _lexical_display("C:\\Users\\me", home, "win32") == "~"
    assert _lexical_display("C:\\Users\\Me\\", home + "\\", "win32") == "~"
    assert _lexical_display("C:\\Users\\Meadow\\x", home, "win32") == "C:\\Users\\Meadow\\x"
    assert _lexical_display("D:\\other", home, "win32") == "D:\\other"


def test_lexical_display_posix_keeps_a_backslash_in_a_folder_name() -> None:
    """macOS/Linux stay byte-identical: ``\\`` is part of a POSIX file name."""
    home = "/home/me"
    assert _lexical_display("/home/me/a\\b/c", home, "linux") == "~/a\\b/c"
    assert _lexical_display("/home/ME/a", home, "linux") == "/home/ME/a"
    assert _lexical_display("/private/home/me/x", home, "darwin") == "~/x"


def test_codex_disabled_windows_matching_ignores_case_and_separators() -> None:
    disabled = {"C:\\Users\\Me\\.codex\\skills\\calc\\SKILL.md": False}
    for entry in (
        "C:\\Users\\Me\\.codex\\skills\\calc",
        "c:/users/me/.codex/skills/calc",
        "C:\\USERS\\ME\\.codex\\skills\\calc\\skill.md",
    ):
        assert codex_path_disabled(disabled, entry, None, "win32"), entry
    assert not codex_path_disabled(disabled, "C:\\Users\\Me\\.codex\\skills\\other", None, "win32")
    folder_form = {"c:/users/me/.codex/skills/calc": False}
    assert codex_path_disabled(folder_form, "x", "C:\\Users\\Me\\.codex\\skills\\calc", "win32")
    enabled = {"C:\\Users\\Me\\.codex\\skills\\calc": True}
    assert not codex_path_disabled(enabled, "C:\\Users\\Me\\.codex\\skills\\calc", None, "win32")


def test_codex_disabled_posix_matching_is_exact_bytes() -> None:
    """A backslash inside a POSIX folder name is never treated as a separator."""
    disabled = {"/home/me/.codex/skills/a\\b/SKILL.md": False}
    assert codex_path_disabled(disabled, "/home/me/.codex/skills/a\\b", None, "linux")
    assert not codex_path_disabled(disabled, "/home/me/.codex/skills/a/b", None, "linux")
    assert not codex_path_disabled(disabled, "/home/me/.codex/skills/A\\b", None, "linux")
    folder = {"/home/me/x": False}
    assert codex_path_disabled(folder, "/home/me/x/SKILL.md", None, "linux")
    assert codex_path_disabled(folder, "/other", "/home/me/x", "linux")


# --- D5: the Codex system root -------------------------------------------------------------


def test_root_platform_filter() -> None:
    applies = oscompat.root_applies_to_platform
    assert applies("/etc/codex/skills", "linux")
    assert applies("/etc/codex/skills", "darwin")
    assert not applies("/etc/codex/skills", "win32")
    assert applies("%ProgramData%/OpenAI/Codex/skills", "win32")
    assert not applies("%ProgramData%/OpenAI/Codex/skills", "linux")
    assert applies(".codex/skills", "win32") and applies(".codex/skills", "linux")


@pytest.mark.parametrize(
    ("platform", "system_root"),
    [("linux", "codex_etc"), ("darwin", "codex_etc"), ("win32", "codex_programdata")],
)
def test_codex_has_six_roots_on_every_platform(platform: str, system_root: str) -> None:
    codex = load_agent_file(REGISTRY_DIR / "codex.toml", platform)
    assert [root.id for root in codex.roots] == [
        "codex_global",
        "codex_shared_global",
        "codex_project",
        "codex_system",
        system_root,
        "codex_plugin",
    ]
    system = codex.roots[4]
    assert system.is_absolute
    assert (system.rank, system.scope.value, system.rule_id, system.evidence.value) == (
        75,
        "system",
        "codex_global_skills",
        "documented",
    )
    assert [r.id for r in roots_for_platform(codex.roots, platform)] == [r.id for r in codex.roots]


def test_windows_system_root_sorts_like_codex_etc() -> None:
    """The specificity tie-breaker (``len(Path(root.path).parts)``) is the same."""
    unix = load_agent_file(REGISTRY_DIR / "codex.toml", "linux").roots[4]
    windows = load_agent_file(REGISTRY_DIR / "codex.toml", "win32").roots[4]
    assert len(Path(unix.path).parts) == len(Path(windows.path).parts) == 4
    assert len(PurePosixPath(windows.path).parts) == 4


def test_system_root_folder_unpatched() -> None:
    folder = oscompat.system_root_folder
    assert folder("/etc/codex/skills", {}) == Path("/etc/codex/skills")
    built = folder("%ProgramData%/OpenAI/Codex/skills", {"ProgramData": "E:\\Data"})
    assert built == Path("E:\\Data", "OpenAI", "Codex", "skills")
    default = folder("%ProgramData%/OpenAI/Codex/skills", {})
    assert default == Path("C:\\ProgramData", "OpenAI", "Codex", "skills")


# --- D2/D5: the system root as shown in a reason -----------------------------------------

# A ``ProgramData`` value no POSIX folder spells this way, so a wrong split shows up.
_WIN_PROGRAM_DATA = "D:\\Data"


def _built_program_data_root() -> str:
    """The folder ``%ProgramData%/OpenAI/Codex/skills`` names, as native text."""
    return str(Path(_WIN_PROGRAM_DATA, "OpenAI", "Codex", "skills"))


@pytest.mark.parametrize(
    ("platform", "root_id", "entrypoint", "expected"),
    [
        (
            "win32",
            "codex_programdata",
            r"D:\Captured\OpenAI\Codex\skills\demo",
            r"the absolute root D:\Captured\OpenAI\Codex\skills",
        ),
        (
            "win32",
            "codex_programdata",
            r"\\fileserver\programs\OpenAI\Codex\skills\demo",
            r"the absolute root \\fileserver\programs\OpenAI\Codex\skills",
        ),
        (
            "win32",
            "codex_programdata",
            r"D:\PROGRA~1\OpenAI\Codex\skills\demo",
            r"the absolute root D:\PROGRA~1\OpenAI\Codex\skills",
        ),
        ("linux", "codex_etc", "/etc/codex/skills/demo", "the absolute root /etc/codex/skills"),
        ("linux", "codex_global", ".codex/skills/demo", "the global root ~/.codex/skills"),
    ],
)
def test_winner_label_names_the_captured_root(
    platform: str, root_id: str, entrypoint: str, expected: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The label is the hit's parent even while ProgramData is mismatched or gone."""
    codex = load_agent_file(REGISTRY_DIR / "codex.toml", platform)
    candidate = _system_root_candidate(root_id, entrypoint)
    monkeypatch.setenv("ProgramData", _WIN_PROGRAM_DATA)
    assert _winner_label(codex, candidate) == expected
    monkeypatch.delenv("ProgramData")
    assert _winner_label(codex, candidate) == expected


def _system_root_candidate(root_id: str, entrypoint: str) -> Candidate:
    """The smallest candidate :func:`_winner_label` reads: its winning root id."""
    entry = DiscoveredEntry(
        entrypoint_path=entrypoint,
        name="demo",
        is_file=False,
        is_symlink=False,
        canonical=None,
        parse=None,
        content_hash=None,
        hits=(),
    )
    hit = RootHit(
        agent_id="codex",
        root_id=root_id,
        rank=75,
        rule_id="codex_global_skills",
        evidence="documented",
        scope=Scope.SYSTEM,
        entrypoint_path=entrypoint,
        is_file=False,
    )
    return Candidate(entry=entry, hit=hit, searched=True, overridden=False)


def test_winner_label_uses_the_hit_entrypoint_for_a_merged_entry() -> None:
    """A merged entry's other paths cannot move the label away from the hit."""
    codex = load_agent_file(REGISTRY_DIR / "codex.toml", "win32")
    system = next(root for root in codex.roots if root.is_absolute)
    reached = r"\\fileserver\programs\OpenAI\Codex\skills\demo"
    candidate = _system_root_candidate(system.id, reached)
    merged = replace(
        candidate,
        entry=replace(
            candidate.entry,
            entrypoint_path=r"C:\Merged\skills\demo",
            is_symlink=True,
            canonical=CanonicalResult(
                status=CanonicalStatus.OK,
                entrypoint_path=r"C:\Merged\skills\demo",
                resolved_path=r"D:\Libraries\shared\demo",
                is_symlink=True,
            ),
            entrypoint_paths=(reached, r"D:\Elsewhere\skills\demo"),
        ),
    )
    assert _winner_label(codex, merged) == (
        r"the absolute root \\fileserver\programs\OpenAI\Codex\skills"
    )


@pytest.mark.parametrize("platform", ["linux", "win32"])
def test_winner_label_never_shows_the_windows_template(
    platform: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The "Suppressed by the higher-priority copy in ..." reason names a real folder.

    The agent is loaded per platform, so both system roots are exercised on every
    operating system. On the POSIX side this asserts the old text byte for byte.
    """
    monkeypatch.setenv("ProgramData", _WIN_PROGRAM_DATA)
    codex = load_agent_file(REGISTRY_DIR / "codex.toml", platform)
    system = next(root for root in codex.roots if root.is_absolute)
    if platform == "win32":
        entrypoint = str(Path(_built_program_data_root(), "demo"))
        expected = f"the absolute root {_built_program_data_root()}"
    else:
        entrypoint = "/etc/codex/skills/demo"
        expected = "the absolute root /etc/codex/skills"
    label = _winner_label(codex, _system_root_candidate(system.id, entrypoint))
    assert label == expected
    assert "%ProgramData%" not in label


# --- D7: consoles and streams ----------------------------------------------------------------


class _WindowsConsoleIO:  # same name as the raw object of a real Windows console
    pass


def _stream_over(raw: object, *, tty: bool = True) -> SimpleNamespace:
    return SimpleNamespace(buffer=SimpleNamespace(raw=raw), isatty=lambda: tty)


def test_real_console_is_decided_by_the_raw_object_not_isatty() -> None:
    assert oscompat.is_real_console(_stream_over(_WindowsConsoleIO()))
    nul_like = _stream_over(io.FileIO(os.devnull, "w"), tty=True)
    try:
        assert not oscompat.is_real_console(nul_like)
    finally:
        nul_like.buffer.raw.close()
    assert not oscompat.is_real_console(io.StringIO())
    assert not oscompat.is_real_console(None)


def test_unbuffered_console_is_the_buffer_itself() -> None:
    """``-u`` puts ``_WindowsConsoleIO`` directly on ``buffer``; NUL stays a non-console."""
    console = SimpleNamespace(buffer=_WindowsConsoleIO(), isatty=lambda: False)
    assert oscompat.is_real_console(console)
    assert cli._stream_isatty(console, "win32")
    assert not oscompat.needs_modern_windows_console(console, "win32")
    nul = SimpleNamespace(buffer=io.FileIO(os.devnull, "w"), isatty=lambda: True)
    try:
        assert not oscompat.is_real_console(nul)
        assert not cli._stream_isatty(nul, "win32")
        assert oscompat.needs_modern_windows_console(nul, "win32")
    finally:
        nul.buffer.close()


def test_modern_console_needed_only_for_windows_non_consoles() -> None:
    pipe = io.StringIO()
    assert oscompat.needs_modern_windows_console(pipe, "win32")
    assert not oscompat.needs_modern_windows_console(_stream_over(_WindowsConsoleIO()), "win32")
    assert not oscompat.needs_modern_windows_console(pipe, "linux")


class _Recorder:
    def __init__(self, raw: object | None = None) -> None:
        self.calls: list[dict[str, str]] = []
        self.buffer = SimpleNamespace(raw=raw)

    def reconfigure(self, **kwargs: str) -> None:
        self.calls.append(kwargs)


def test_prepare_streams_reconfigures_only_windows_non_consoles() -> None:
    piped = _Recorder()
    console = _Recorder(_WindowsConsoleIO())
    oscompat.prepare_streams([piped, console, None, object()], "win32")
    assert piped.calls == [{"encoding": "utf-8", "newline": "\n"}]
    assert console.calls == []
    posix = _Recorder()
    oscompat.prepare_streams([posix], "linux")
    assert posix.calls == []


def test_prepare_streams_reconfigures_unbuffered_non_consoles_only() -> None:
    console = _Recorder()
    console.buffer = _WindowsConsoleIO()
    null = io.FileIO(os.devnull, "w")
    piped = _Recorder()
    piped.buffer = null
    try:
        oscompat.prepare_streams([console, piped], "win32")
    finally:
        null.close()
    assert console.calls == []
    assert piped.calls == [{"encoding": "utf-8", "newline": "\n"}]


def test_prepare_streams_survives_a_failing_reconfigure() -> None:
    class Broken(_Recorder):
        def reconfigure(self, **kwargs: str) -> None:
            raise ValueError("closed")

    oscompat.prepare_streams([Broken()], "win32")


def test_prepare_streams_really_switches_a_text_stream_to_utf8_lf() -> None:
    raw = io.BytesIO()
    stream = io.TextIOWrapper(raw, encoding="cp1252", newline="\r\n")
    oscompat.prepare_streams([stream], "win32")
    stream.write("\u0645\u0631\u062d\u0628\u0627\nx\n")
    stream.flush()
    assert raw.getvalue() == "\u0645\u0631\u062d\u0628\u0627\nx\n".encode()


def test_interactive_gate_uses_the_console_test_on_windows() -> None:
    tty_but_not_console = _stream_over(object(), tty=True)
    assert not cli._stream_isatty(tty_but_not_console, "win32")
    assert cli._stream_isatty(_stream_over(_WindowsConsoleIO()), "win32")
    assert cli._stream_isatty(tty_but_not_console, "linux")


def test_make_console_for_a_pipe_uses_modern_boxes(monkeypatch: pytest.MonkeyPatch) -> None:
    import rich.console

    monkeypatch.setattr(rich.console, "detect_legacy_windows", lambda: True)
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    monkeypatch.setattr(sys, "stderr", io.StringIO())
    if IS_WINDOWS:
        assert make_console().legacy_windows is False
        assert make_console(stderr=True).legacy_windows is False
    else:
        assert make_console().legacy_windows is True
    assert make_console(stderr=True).stderr is True


def test_app_call_prepares_streams_before_running(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[object, ...]] = []
    monkeypatch.setattr(cli, "prepare_streams", lambda streams: seen.append(tuple(streams)))
    monkeypatch.setattr(sys, "argv", ["skill-lens", "--version"])
    out = io.StringIO()
    # Patch the private slot, not the ``file`` property: undoing a property
    # patch would pin the shared console to whatever ``sys.stdout`` was at the
    # time, and later tests would lose its output.
    monkeypatch.setattr(cli.console, "_file", out)
    with pytest.raises(SystemExit) as info:
        cli.app()
    assert info.value.code == 0
    assert seen == [(sys.stdout, sys.stderr)]


# --- D9: test isolation guards ----------------------------------------------------------------


def test_protected_root_guard_posix_rule() -> None:
    assert _is_protected_text("/etc/codex/skills", "linux", {})
    assert _is_protected_text("/private/etc/codex", "darwin", {})
    assert not _is_protected_text("/etc/codexx", "linux", {})
    assert not _is_protected_text("\\etc\\codex", "linux", {})


def test_protected_root_guard_windows_rule() -> None:
    env = {"ProgramData": "C:\\ProgramData"}
    assert _is_protected_text("\\etc\\codex\\skills", "win32", env)
    assert _is_protected_text("C:\\ETC\\Codex", "win32", env)
    assert _is_protected_text("/etc/codex/skills", "win32", env)
    assert _is_protected_text("c:/programdata/openai/codex/skills", "win32", env)
    assert not _is_protected_text("C:\\ProgramData\\Other", "win32", env)
    assert not _is_protected_text("C:\\Users\\me\\etc\\codex", "win32", env)


@pytest.mark.skipif(not IS_WINDOWS, reason="the real-profile guard runs where the decoy runs")
def test_real_profile_guard_fails_on_the_real_profile() -> None:
    from tests.conftest import _REAL_PROFILE

    assert _REAL_PROFILE, "pytest_configure must capture the real profile"
    with pytest.raises(AssertionError, match="real user profile"):
        check_not_real_profile(_REAL_PROFILE[0])
    check_not_real_profile(paths.home())


@pytest.mark.skipif(not IS_WINDOWS, reason="the decoy home exists only on Windows")
def test_a_test_that_sets_nothing_sees_the_decoy_home() -> None:
    paths.set_sandbox(None)
    assert "decoy_home" in str(paths.home())
    assert "decoy_home" in os.environ["USERPROFILE"]


def test_set_test_home_sets_every_home_variable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    set_test_home(monkeypatch, tmp_path)
    assert os.environ["HOME"] == str(tmp_path)
    if IS_WINDOWS:
        assert os.environ["USERPROFILE"] == str(tmp_path)
        drive, rest = os.path.splitdrive(str(tmp_path))
        assert os.environ["HOMEDRIVE"] == drive
        assert os.environ["HOMEPATH"] == rest


def test_link_helper_makes_a_link_the_product_recognises(tmp_path: Path) -> None:
    target = tmp_path / "t"
    target.mkdir()
    link = make_link(target, tmp_path / "l")
    assert is_link(link)
    assert link.resolve() == target.resolve()


def test_display_form_passes_through_only_on_windows() -> None:
    assert oscompat.is_display_form("~/.agents/x", "win32")
    assert oscompat.is_display_form("~", "win32")
    assert not oscompat.is_display_form("~/.agents/x", "linux")
    assert not oscompat.is_display_form("C:\\x", "win32")
    assert not oscompat.is_display_form(Path("~"), "win32")


def test_display_is_idempotent_on_its_own_output(sandbox: Path) -> None:
    shown = paths.display(sandbox / ".agents" / ".skill-lock.json")
    assert shown == "~/.agents/.skill-lock.json"
    assert paths.display(shown) == shown


# --- D8: the unreadable-folder helper ---------------------------------------------------------


@pytest.mark.skipif(running_as_root(), reason="root bypasses file permissions")
def test_deny_read_blocks_listing_and_children_then_restores(tmp_path: Path) -> None:
    folder = tmp_path / "blocked"
    (folder / "sub").mkdir(parents=True)
    (folder / "SKILL.md").write_text("x", encoding="utf-8")
    (folder / "sub" / "f.txt").write_text("y", encoding="utf-8")
    deny_read(folder)
    try:
        with pytest.raises(PermissionError):
            os.listdir(folder)
        if IS_WINDOWS:
            for child in (folder / "SKILL.md", folder / "sub" / "f.txt"):
                with pytest.raises(PermissionError), open(child, "rb"):
                    pass
    finally:
        restore_read(folder, 0o755)
    assert sorted(os.listdir(folder)) == ["SKILL.md", "sub"]
    assert (folder / "sub" / "f.txt").read_text(encoding="utf-8") == "y"


@pytest.mark.skipif(running_as_root(), reason="root bypasses file permissions")
def test_deny_read_on_a_file(tmp_path: Path) -> None:
    target = tmp_path / "SKILL.md"
    target.write_text("x", encoding="utf-8")
    deny_read(target)
    try:
        with pytest.raises(PermissionError), open(target, "rb"):
            pass
    finally:
        restore_read(target, 0o644)
    assert target.read_text(encoding="utf-8") == "x"


# --- D10: the Windows-only lines, run on every operating system -----------------------------
#
# Coverage must hold on each operating system separately, so the branches only
# Windows reaches in real use are driven here through their platform parameter
# or a patched helper.


def test_unresolvable_link_reason_maps_every_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def raising(error: OSError) -> object:
        def fake_stat(path: object) -> object:
            raise error

        return fake_stat

    for error, reason in (
        (PermissionError(13, "denied"), "denied"),
        (FileNotFoundError(2, "gone"), "disappeared"),
        (OSError(1921, "cannot be resolved"), "io"),
    ):
        monkeypatch.setattr(oscompat.os, "stat", raising(error))
        assert oscompat.unresolvable_link_reason("x") == reason


_READ_ERRORS = (
    (PermissionError(13, "denied"), "denied"),
    (FileNotFoundError(2, "gone"), "disappeared"),
    (OSError(5, "input/output error"), "io"),
)


def _fake_os(monkeypatch: pytest.MonkeyPatch, lstat: Any, stat_: Any) -> None:
    """Give ``oscompat`` its own ``lstat`` and ``stat`` (the real ``os`` stays intact)."""
    monkeypatch.setattr(oscompat, "os", SimpleNamespace(lstat=lstat, stat=stat_))


def _answer(result: object) -> Any:
    """A fake ``stat``/``lstat`` that raises ``result`` if it is an error, else returns it."""

    def fake(path: object) -> object:
        if isinstance(result, BaseException):
            raise result
        return result

    return fake


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_read_error_reason_off_windows_is_the_old_mapping(
    monkeypatch: pytest.MonkeyPatch, platform: str
) -> None:
    never = _answer(AssertionError("the path must not be looked at off Windows"))
    _fake_os(monkeypatch, never, never)
    for error, reason in _READ_ERRORS:
        assert oscompat.read_error_reason(error, "x", platform) == reason


def test_read_error_reason_on_windows_asks_an_unresolvable_link(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    denied = PermissionError(13, "access denied")
    for link_stat in (
        _fake_stat(stat.S_IFLNK | 0o777),
        _fake_stat(stat.S_IFDIR | 0o777, tag=oscompat.IO_REPARSE_TAG_MOUNT_POINT),
    ):
        for stat_result, reason in (
            (FileNotFoundError(2, "gone"), "disappeared"),
            (OSError(22, "cannot resolve the name"), "io"),
            (PermissionError(13, "denied"), "denied"),
            (_fake_stat(stat.S_IFDIR | 0o777), "denied"),
        ):
            _fake_os(monkeypatch, _answer(link_stat), _answer(stat_result))
            assert oscompat.read_error_reason(denied, "x", "win32") == reason

    # A plain file, or one whose link state cannot be read, stays "denied".
    gone = _answer(FileNotFoundError(2, "gone"))
    _fake_os(monkeypatch, _answer(_fake_stat(stat.S_IFREG | 0o644)), gone)
    assert oscompat.read_error_reason(denied, "x", "win32") == "denied"
    _fake_os(monkeypatch, gone, gone)
    assert oscompat.read_error_reason(denied, "x", "win32") == "denied"
    # The other errors keep their mapping on Windows too.
    for error, reason in _READ_ERRORS[1:]:
        assert oscompat.read_error_reason(error, "x", "win32") == reason


def test_prune_junctions_windows_branch_on_plain_folders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "plain").mkdir()
    (tmp_path / "junction").mkdir()
    names = ["plain", "junction"]
    assert oscompat.prune_junctions(tmp_path, names, "win32") == []
    assert names == ["plain", "junction"]
    monkeypatch.setattr(
        oscompat, "_is_junction", lambda path, platform: Path(path).name == "junction"
    )
    assert oscompat.prune_junctions(tmp_path, names, "win32") == ["junction"]
    assert names == ["plain"]


def test_iter_files_records_a_pruned_link_it_cannot_resolve(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from skill_lens.core import hasher

    skill = _skill_with_asset(tmp_path)
    (skill / "live").mkdir()
    (skill / "live" / "inside.txt").write_text("hidden\n", encoding="utf-8")
    (skill / "broken").mkdir()

    def fake_prune(dirpath: object, dirnames: list[str], *, onerror: Any = None) -> list[str]:
        removed = [name for name in dirnames if name in ("live", "broken")]
        dirnames[:] = [name for name in dirnames if name not in removed]
        return removed

    monkeypatch.setattr(hasher, "prune_junctions", fake_prune)
    monkeypatch.setattr(
        hasher,
        "unresolvable_link_reason",
        lambda path: "disappeared" if Path(path).name == "broken" else None,
    )
    with pytest.raises(IncompleteTreeError) as info:
        iter_files(skill)
    assert info.value.reason == "disappeared"
    assert info.value.path == skill / "broken"

    monkeypatch.setattr(hasher, "unresolvable_link_reason", lambda path: None)
    files = iter_files(skill)
    assert Path("live/inside.txt") not in files  # a live link is not descended
    assert Path("assets/a.txt") in files


def test_display_passes_its_own_output_through_on_windows(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        paths, "is_display_form", lambda path: oscompat.is_display_form(path, "win32")
    )
    assert paths.display("~/a/b") == "~/a/b"
    assert paths.display("~") == "~"


def test_make_console_windows_branch_on_every_platform(monkeypatch: pytest.MonkeyPatch) -> None:
    import skill_lens.render as render

    monkeypatch.setattr(render, "needs_modern_windows_console", lambda stream: True)
    assert render.make_console().legacy_windows is False
    stderr_console = render.make_console(stderr=True)
    assert stderr_console.legacy_windows is False
    assert stderr_console.stderr is True


def test_unreadable_cause_wording_per_platform() -> None:
    """macOS/Linux keep Doctor's old words; Windows names an access denial."""
    mac_text = "macOS privacy protection or file permissions"
    assert oscompat.unreadable_cause("darwin") == mac_text
    assert oscompat.unreadable_cause("linux") == mac_text
    assert oscompat.unreadable_cause("win32") == "access is denied (permissions)"


def test_unreadable_root_finding_uses_the_platform_wording(mock_home: Path) -> None:
    from skill_lens.core.doctor import build_doctor_report

    blocked = mock_home / ".claude" / "skills"
    make_skill(blocked / "x", "x", "X.")
    deny_read(blocked)
    try:
        report = build_doctor_report(mock_home, mock_home)
    finally:
        restore_read(blocked)
    findings = [f for f in report.findings if f.code == "unreadable_root"]
    assert findings  # one per agent that reads the folder
    expected = f"cannot be read ({oscompat.unreadable_cause()}) -- skills there"
    assert all(expected in finding.message for finding in findings)
