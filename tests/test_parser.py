"""Tests for frontmatter parsing, identity extraction and canonicalization."""

from __future__ import annotations

from pathlib import Path

import pytest

from skill_lens.core.discovery import discover
from skill_lens.core.lookup import build_candidate_lookup
from skill_lens.core.parser import (
    canonicalize,
    find_skill_document,
    parse_skill,
    parse_skill_bytes,
    parse_skill_document,
    split_frontmatter,
)
from skill_lens.core.resolver import resolve_skill
from skill_lens.core.snapshot_models import FrozenDiscoveryIndex
from skill_lens.models.enums import HeadlineState, ParseStatus
from skill_lens.models.parsing import (
    ERR_DANGLING_SYMLINK,
    ERR_MALFORMED_YAML,
    ERR_MISSING_DESCRIPTION,
    ERR_MISSING_FRONTMATTER,
    ERR_SYMLINK_CYCLE,
    ERR_UNDECODABLE_TEXT,
    CanonicalStatus,
)
from skill_lens.registry.loader import load_registry
from tests.fixtures.builders import make_skill, symlink, write_skill
from tests.fixtures.oshelpers import deny_read, make_link, restore_read, running_as_root

# --- split_frontmatter -----------------------------------------------------


def test_split_frontmatter_basic() -> None:
    frontmatter, body = split_frontmatter("---\nname: x\n---\nBody\n")
    assert frontmatter == "name: x"
    assert body == "Body\n"


def test_split_frontmatter_no_fence() -> None:
    frontmatter, body = split_frontmatter("# Just a body\n")
    assert frontmatter is None
    assert body == "# Just a body\n"


def test_split_frontmatter_unterminated_fence() -> None:
    frontmatter, body = split_frontmatter("---\nname: x\nBody without closing\n")
    assert frontmatter is None
    assert "Body without closing" in body


def test_split_frontmatter_tolerates_bom() -> None:
    frontmatter, _ = split_frontmatter("\ufeff---\nname: x\n---\nBody\n")
    assert frontmatter == "name: x"


def test_split_frontmatter_preserves_body_newline() -> None:
    _, body = split_frontmatter("---\nname: x\n---\nBody text")
    assert body.endswith("\n")


# --- parse_skill_document --------------------------------------------------


def test_parse_valid_document(tmp_path: Path) -> None:
    path = make_skill(tmp_path / "deploy", "deploy", "Deploy things.")
    result = parse_skill_document(path)
    assert result.status is ParseStatus.VALID
    assert result.directory_name == "deploy"
    assert result.frontmatter_name == "deploy"
    assert result.description == "Deploy things."
    assert result.is_valid


def test_parse_missing_description(tmp_path: Path) -> None:
    path = write_skill(tmp_path / "nodesc", "---\nname: nodesc\n---\nBody\n")
    result = parse_skill_document(path)
    assert result.status is ParseStatus.MISSING_DESCRIPTION
    assert ERR_MISSING_DESCRIPTION in result.errors


def test_parse_malformed_yaml(tmp_path: Path) -> None:
    path = write_skill(tmp_path / "broken", "---\nname: [unclosed\ndescription: x\n---\n")
    result = parse_skill_document(path)
    assert result.status is ParseStatus.MALFORMED_YAML
    assert ERR_MALFORMED_YAML in result.errors


def test_parse_missing_frontmatter(tmp_path: Path) -> None:
    path = write_skill(tmp_path / "plain", "# No frontmatter here\n")
    result = parse_skill_document(path)
    assert result.status is ParseStatus.MALFORMED_YAML
    assert ERR_MISSING_FRONTMATTER in result.errors


def test_parse_frontmatter_not_a_mapping(tmp_path: Path) -> None:
    path = write_skill(tmp_path / "list", "---\n- a\n- b\n---\nbody\n")
    result = parse_skill_document(path)
    assert result.status is ParseStatus.MALFORMED_YAML


def test_parse_undecodable_text(tmp_path: Path) -> None:
    path = tmp_path / "binary" / "SKILL.md"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"\xff\xfe\x00\x01 not utf8")
    result = parse_skill_document(path)
    assert result.status is ParseStatus.UNREADABLE
    assert ERR_UNDECODABLE_TEXT in result.errors


@pytest.mark.skipif(running_as_root(), reason="root bypasses file permissions")
def test_parse_permission_denied(tmp_path: Path) -> None:
    path = make_skill(tmp_path / "blocked", "blocked", "Nope.")
    deny_read(path.parent)
    try:
        result = parse_skill_document(path)
        assert result.status is ParseStatus.UNREADABLE
    finally:
        restore_read(path.parent, 0o755)


def test_parse_directory_name_differs_from_frontmatter(tmp_path: Path) -> None:
    """Claude uses the directory name; Codex uses frontmatter. Both are kept."""
    path = make_skill(tmp_path / "dir-name", "frontmatter-name", "Desc.")
    result = parse_skill_document(path)
    assert result.directory_name == "dir-name"
    assert result.frontmatter_name == "frontmatter-name"
    assert result.identity == "frontmatter-name"


def test_parse_standalone_file_name(tmp_path: Path) -> None:
    path = tmp_path / "skills" / "deploy.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("---\nname: deploy\ndescription: Standalone.\n---\nBody\n", encoding="utf-8")
    result = parse_skill_document(path)
    assert result.directory_name == "deploy"
    assert result.status is ParseStatus.VALID


def test_parse_preserves_extra_frontmatter(tmp_path: Path) -> None:
    path = make_skill(tmp_path / "extra", "extra", "Has extras.", extra={"allowed-tools": "Bash"})
    result = parse_skill_document(path)
    assert result.frontmatter["allowed-tools"] == "Bash"


# --- find_skill_document / parse_skill -------------------------------------


def test_find_skill_document_in_directory(tmp_path: Path) -> None:
    entry = tmp_path / "deploy"
    make_skill(entry, "deploy", "Desc.")
    assert find_skill_document(entry) == entry / "SKILL.md"


def test_find_skill_document_standalone_file(tmp_path: Path) -> None:
    entry = tmp_path / "deploy.md"
    entry.write_text("---\nname: deploy\ndescription: x\n---\n", encoding="utf-8")
    assert find_skill_document(entry) == entry


def test_find_skill_document_absent(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    assert find_skill_document(empty) is None


def test_parse_skill_returns_none_without_document(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    assert parse_skill(empty) is None


# --- canonicalize ----------------------------------------------------------


def test_canonicalize_plain_directory(tmp_path: Path) -> None:
    entry = tmp_path / "deploy"
    entry.mkdir()
    result = canonicalize(entry)
    assert result.status is CanonicalStatus.OK
    assert result.is_symlink is False
    assert Path(result.resolved_path or "") == entry


def test_canonicalize_symlink_to_directory(tmp_path: Path) -> None:
    target = tmp_path / ".agents" / "skills" / "shared"
    target.mkdir(parents=True)
    link = tmp_path / ".claude" / "skills" / "shared"
    symlink(target, link)
    result = canonicalize(link)
    assert result.status is CanonicalStatus.OK
    assert result.is_symlink is True
    assert Path(result.resolved_path or "").resolve() == target.resolve()


def test_canonicalize_relative_symlink_chain(tmp_path: Path) -> None:
    target = tmp_path / "real"
    target.mkdir()
    make_link("real", tmp_path / "one")
    second = tmp_path / "two"
    make_link("one", second)
    result = canonicalize(second)
    assert result.status is CanonicalStatus.OK
    assert Path(result.resolved_path or "") == target


def test_canonicalize_dangling_symlink(tmp_path: Path) -> None:
    link = tmp_path / "dangling"
    make_link(tmp_path / "does-not-exist", link)
    result = canonicalize(link)
    assert result.status is CanonicalStatus.BROKEN
    assert result.error == ERR_DANGLING_SYMLINK


def test_canonicalize_cycle_is_guarded(tmp_path: Path) -> None:
    a = tmp_path / "cycle_a"
    b = tmp_path / "cycle_b"
    make_link(b, a)
    make_link(a, b)
    result = canonicalize(a)
    assert result.status is CanonicalStatus.CYCLE
    assert result.error == ERR_SYMLINK_CYCLE


def test_canonicalize_self_cycle(tmp_path: Path) -> None:
    link = tmp_path / "self"
    make_link(link, link)
    result = canonicalize(link)
    assert result.status is CanonicalStatus.CYCLE


# --- frontmatter name conversion -------------------------------------------


def _toggle_source(
    name_line: str, description_line: str = "description: Toggle the switch.\n"
) -> str:
    return f"---\n{name_line}\n{description_line}---\n# Toggle\n\nKeep this body.\n"


@pytest.mark.parametrize(
    ("raw_name", "expected_header"),
    [
        ("true", True),
        ("false", False),
        ("on", True),
        ("off", False),
        ("yes", True),
        ("no", False),
    ],
)
def test_unquoted_boolean_name_is_unset_in_document_and_captured_bytes(
    mock_home: Path, raw_name: str, expected_header: bool
) -> None:
    source = _toggle_source(f"name: {raw_name}")
    document_path = write_skill(mock_home / "toggle", source)
    results = (
        parse_skill_document(document_path),
        parse_skill_bytes(source.encode("utf-8"), source_path=str(document_path)),
    )
    for result in results:
        assert result.frontmatter_name is None
        assert isinstance(result.frontmatter["name"], bool)
        assert result.frontmatter["name"] is expected_header
        assert result.directory_name == "toggle"
        assert result.description == "Toggle the switch."
        assert result.body == "# Toggle\n\nKeep this body.\n"
        assert result.status is ParseStatus.VALID
        assert result.errors == ()


@pytest.mark.parametrize(
    "description_line",
    ["", "description: true\n", "description: false\n"],
)
def test_boolean_name_with_missing_or_boolean_description_keeps_error(
    mock_home: Path, description_line: str
) -> None:
    source = _toggle_source("name: on", description_line)
    document_path = write_skill(mock_home / "toggle", source)
    results = (
        parse_skill_document(document_path),
        parse_skill_bytes(source.encode("utf-8"), source_path=str(document_path)),
    )
    for result in results:
        assert result.frontmatter_name is None
        assert result.frontmatter["name"] is True
        assert result.directory_name == "toggle"
        assert result.description is None
        assert result.body == "# Toggle\n\nKeep this body.\n"
        assert result.status is ParseStatus.MISSING_DESCRIPTION
        assert ERR_MISSING_DESCRIPTION in result.errors


def test_string_name_with_missing_description_keeps_name_and_error(mock_home: Path) -> None:
    source = _toggle_source("name: toggle", "")
    document_path = write_skill(mock_home / "toggle", source)
    results = (
        parse_skill_document(document_path),
        parse_skill_bytes(source.encode("utf-8"), source_path=str(document_path)),
    )
    for result in results:
        assert result.frontmatter_name == "toggle"
        assert result.directory_name == "toggle"
        assert result.description is None
        assert result.body == "# Toggle\n\nKeep this body.\n"
        assert result.status is ParseStatus.MISSING_DESCRIPTION
        assert ERR_MISSING_DESCRIPTION in result.errors


@pytest.mark.parametrize(
    ("name_line", "expected_name"),
    [
        ('name: "on"', "on"),
        ('name: "true"', "true"),
        ('name: "False"', "False"),
        ('name: "  deploy  "', "deploy"),
        ('name: "   "', None),
        ("name:", None),
        ("name: 0", "0"),
        ("name: -7", "-7"),
        ("name: 3.5", "3.5"),
        ("name: null", None),
        ("name: ~", None),
        ("name: [on, off]", None),
        ("name: {on: true}", None),
    ],
)
def test_name_conversion_controls(
    mock_home: Path, name_line: str, expected_name: str | None
) -> None:
    source = _toggle_source(name_line, "description: Control description.\n")
    document_path = write_skill(mock_home / "toggle", source)
    results = (
        parse_skill_document(document_path),
        parse_skill_bytes(source.encode("utf-8"), source_path=str(document_path)),
    )
    for result in results:
        assert result.frontmatter_name == expected_name
        assert result.directory_name == "toggle"
        assert result.description == "Control description."
        assert result.status is ParseStatus.VALID
        assert result.errors == ()


def test_codex_boolean_name_falls_back_to_alias_in_live_and_indexed_resolution(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    make_skill(home / ".codex" / "skills" / "toggle", "on", "Toggle the switch.")
    registry = {"codex": load_registry()["codex"]}
    index = discover(home, home, registry)

    assert len(index.entries) == 1
    entry = index.entries[0]
    assert entry.name == "toggle"
    assert entry.parse is not None
    assert entry.parse.frontmatter_name is None
    assert entry.parse.directory_name == "toggle"

    frozen = FrozenDiscoveryIndex(
        home=str(home),
        cwd=str(home),
        entries=tuple(index.entries),
        unreadable_roots=tuple(index.unreadable_roots),
    )
    lookup = build_candidate_lookup(index.entries)
    found_reports = {
        "live": resolve_skill("toggle", "codex", home, home, index=index, registry=registry),
        "shared_lookup": resolve_skill(
            "toggle",
            "codex",
            home,
            home,
            index=index,
            registry=registry,
            candidate_lookup=lookup,
        ),
        "frozen": resolve_skill(
            "toggle",
            "codex",
            home,
            home,
            index=frozen,
            registry=registry,
            disabled_overrides=frozenset(),
        ),
    }
    for mode, report in found_reports.items():
        assert report.found is True, mode
        assert report.headline is HeadlineState.ACTIVE, mode
        assert len(report.candidates) == 1, mode
        installation = report.candidates[0].installation
        assert installation.name == "toggle", mode
        assert installation.frontmatter_name is None, mode

    accidental_reports = {
        "live": resolve_skill("True", "codex", home, home, index=index, registry=registry),
        "shared_lookup": resolve_skill(
            "True",
            "codex",
            home,
            home,
            index=index,
            registry=registry,
            candidate_lookup=lookup,
        ),
        "frozen": resolve_skill(
            "True",
            "codex",
            home,
            home,
            index=frozen,
            registry=registry,
            disabled_overrides=frozenset(),
        ),
    }
    for mode, report in accidental_reports.items():
        assert report.found is False, mode
        assert report.candidates == (), mode
