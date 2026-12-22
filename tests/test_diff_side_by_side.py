"""Side-by-side diff tests (issue #24): pure layout, CLI flag, fallbacks."""

from __future__ import annotations

import io
from dataclasses import replace
from pathlib import Path

import pytest
from rich.console import Console

import skill_lens.cli as cli
from skill_lens.cli import app
from skill_lens.core.diff import build_diff_report
from skill_lens.models.diff import DiffChange, DiffCopy, DiffFile, DiffHunk, DiffReport
from skill_lens.models.enums import Scope
from skill_lens.presentation.side_by_side import (
    SIDE_BY_SIDE_FALLBACK_NOTICE,
    SIDE_BY_SIDE_MIN_WIDTH,
    display_width,
    side_by_side_file_lines,
)
from skill_lens.render import render_diff
from tests.fixtures.plain_runner import PlainRunner
from tests.fixtures.scenarios import build_scenario

runner = PlainRunner()


def _file(*lines: str, path: str = "SKILL.md") -> DiffFile:
    return DiffFile(
        path=path,
        change=DiffChange.MODIFIED,
        hunks=(DiffHunk(old_start=1, old_count=3, new_start=1, new_count=3, lines=lines),),
    )


def _report(file: DiffFile | None = None) -> DiffReport:
    files = (file or _file(" same", "-old", "+new", " same"),)
    return DiffReport(
        skill_name="demo",
        home="/home/u",
        cwd="/home/u/project",
        found=True,
        baseline_path="/home/u/.claude/skills/demo",
        copies=(
            DiffCopy(
                path="/home/u/.claude/skills/demo",
                scope=Scope.USER,
                parse_status="valid",
                is_valid=True,
                is_readable=True,
                is_baseline=True,
                variant_label="A",
            ),
            DiffCopy(
                path="/home/u/.agents/skills/demo",
                scope=Scope.USER,
                parse_status="valid",
                is_valid=True,
                is_readable=True,
                variant_label="B",
                files=files,
            ),
        ),
    )


def _text_lines(file: DiffFile, width: int = 100) -> list[str]:
    return [row.text for row in side_by_side_file_lines(file, width)]


def _render_text(report: DiffReport, *, width: int, side_by_side: bool = True) -> str:
    buffer = io.StringIO()
    console = Console(
        file=buffer,
        width=width,
        no_color=True,
        force_terminal=False,
        highlight=False,
    )
    render_diff(report, console, side_by_side=side_by_side)
    return buffer.getvalue()


def test_minimum_width_pins_one_hundred_columns() -> None:
    assert SIDE_BY_SIDE_MIN_WIDTH == 100
    assert SIDE_BY_SIDE_FALLBACK_NOTICE.label == "Side-by-side:"
    assert "at least 100 columns" in SIDE_BY_SIDE_FALLBACK_NOTICE.body


def test_layout_pairs_deletion_and_insertion_runs_asymmetrically() -> None:
    file = _file(
        " context",
        "-a",
        "-b",
        "-c",
        "+A",
        "+B",
        "+C",
        "+D",
        " mid",
        "-extra",
        " tail",
    )
    lines = _text_lines(file)
    # Header, hunk header, context, three paired changed lines, extra added
    # paired with a blank left cell, extra removed paired with a blank right.
    body = "\n".join(lines)
    assert "--- SKILL.md" in lines[0] and "+++ SKILL.md" in lines[0]
    assert "@@ -1,3 +1,3 @@" in lines[1]
    assert any("-a" in line and "+A" in line for line in lines)
    assert any("-b" in line and "+B" in line for line in lines)
    assert any("-c" in line and "+C" in line for line in lines)
    assert any("+D" in line and "-D" not in line and "│" in line for line in lines)
    assert any("-extra" in line and "+extra" not in line for line in lines)
    assert " tail" in body

    # Each changed line keeps its own source marker on its own side.
    added_extra = next(line for line in lines if "+D" in line)
    left_cell, right_cell = added_extra.split("│", 1)
    assert "-D" not in left_cell
    removed_extra = next(line for line in lines if "-extra" in line)
    left_cell, right_cell = removed_extra.split("│", 1)
    assert right_cell.strip() == ""


def test_layout_preserves_blank_lines_context_and_missing_newline_markers() -> None:
    file = _file(
        " same",
        "-old no newline",
        "\\ No newline at end of file",
        "+new no newline",
        "\\ No newline at end of file",
        " mid",
        "-old2",
        "\\ No newline at end of file",
        "+new2",
        " last",
        "\\ No newline at end of file",
    )
    lines = _text_lines(file)
    # Both sides missing a newline on the paired line: one marker row, each side.
    marker_rows = [line for line in lines if "No newline at end of file" in line]
    assert len(marker_rows) == 3
    paired_marker = marker_rows[0]
    left_cell, right_cell = paired_marker.split("│", 1)
    assert "No newline" in left_cell and "No newline" in right_cell
    # A marker attached only to the removed side leaves the right cell empty.
    removed_only = marker_rows[1]
    left_cell, right_cell = removed_only.split("│", 1)
    assert "No newline" in left_cell and right_cell.strip() == ""
    # The marker after context appears on both sides; changed lines stay paired.
    context_marker = marker_rows[-1]
    assert context_marker.count("No newline at end of file") == 2
    assert any("-old no newline" in line and "+new no newline" in line for line in lines)
    assert any("-old2" in line and "+new2" in line for line in lines)


def test_layout_handles_asymmetric_missing_newline_both_sides() -> None:
    file = _file(
        "-removed one",
        "-removed two",
        "\\ No newline at end of file",
        "+added one",
    )
    lines = _text_lines(file)
    marker_rows = [line for line in lines if "No newline" in line]
    assert len(marker_rows) == 1
    left_cell, right_cell = marker_rows[0].split("│", 1)
    assert "No newline" in left_cell and right_cell.strip() == ""
    paired = next(line for line in lines if "-removed one" in line)
    assert "+added one" in paired
    # The unmatched extra removed line keeps its marker on the left only.
    extra = next(line for line in lines if "-removed two" in line)
    left_cell, right_cell = extra.split("│", 1)
    assert "-removed two" in left_cell and right_cell.strip() == ""


def test_layout_does_not_treat_header_like_content_as_headers() -> None:
    file = _file(
        "--- not a header",
        "+++ not a header",
        "@@ -9,1 +9,1 @@ not a hunk",
        "- --- removed header-like",
        "+ +++ added header-like",
    )
    lines = _text_lines(file)
    assert lines[0].startswith("--- SKILL.md")
    assert "+++ SKILL.md" in lines[0]
    assert lines[1] == "@@ -1,3 +1,3 @@"
    body = "\n".join(lines[2:])
    assert "--- not a header" in body
    assert "+++ not a header" in body
    assert "@@ -9,1 +9,1 @@ not a hunk" in body
    assert "- --- removed header-like" in body
    assert "+ +++ added header-like" in body


def test_layout_tabs_wide_combining_and_wrapping_never_drop_text() -> None:
    long_line = "a" * 70 + "\t" + "界" * 10 + "e\u0301" * 5 + "\x1b[31mred\x1b[0m"
    file = _file(f"-{long_line}", f"+{long_line[::-1]}")
    lines = _text_lines(file, 100)
    body = "\n".join(lines)
    assert "\x1b" not in body
    assert "?" in body  # controls replaced, never emitted raw
    # Wrapping stays inside the 100-cell budget.
    assert all(display_width(line) <= 100 for line in lines)
    # Combining marks remain attached to their base ('e' followed by U+0301).
    assert "e\u0301" in body
    assert "界" in body
    # Tabs become spaces rather than a literal tab or a dropped run.
    assert "\t" not in body
    # Reassemble each side's wrapped cells and check no word text vanished.
    assert body.count("界") == 20
    assert "red" in body and "der" in body


def test_layout_wraps_long_path_and_asymmetric_content() -> None:
    path = "deep/" + "p" * 90 + "/SKILL.md"
    file = _file("-x" * 60, "+y" * 60, path=path)
    lines = _text_lines(file, 100)
    assert all(display_width(line) <= 100 for line in lines)
    joined = "".join(line.split("│", 1)[0] for line in lines)
    assert joined.count("x") == 60 and "-x" in joined
    right = "".join(line.split("│", 1)[1] if "│" in line else "" for line in lines)
    assert right.count("y") == 60 and "+y" in right


def test_layout_preserves_right_source_spaces_at_a_wrap_boundary() -> None:
    base = "+" + "x" * 47
    without_space = _file("-old", base + "界")
    with_space = _file("-old", base + " 界")

    def right_reassembly(file: DiffFile) -> str:
        cells: list[str] = []
        for row in side_by_side_file_lines(file, 100):
            if row.kind != "change":
                continue
            left, separator, right = row.text.partition("│")
            assert separator
            del left
            cells.append(right[1:] if right.startswith(" ") else right)
        return "".join(cells)

    assert right_reassembly(without_space) == base + "界"
    assert right_reassembly(with_space) == base + " 界"
    assert [row.text for row in side_by_side_file_lines(without_space, 100)] != [
        row.text for row in side_by_side_file_lines(with_space, 100)
    ]


def test_layout_keeps_windows_separators_and_unicode_paths_literal() -> None:
    file = _file("-old", "+new", path="skills\\windows\\SKILL.md")
    lines = _text_lines(file)
    assert lines[0].startswith("--- skills\\windows\\SKILL.md")
    assert "│ +++ skills\\windows\\SKILL.md" in lines[0]
    assert all(display_width(line) <= 100 for line in lines)


def test_layout_rejects_width_below_threshold() -> None:
    with pytest.raises(ValueError, match="at least 100"):
        side_by_side_file_lines(_file(" same"), 99)


@pytest.mark.parametrize("width", [60, 80, 99])
def test_render_falls_back_below_100_with_one_notice(width: int) -> None:
    rendered = _render_text(_report(), width=width)
    assert rendered.count("Side-by-side: needs at least 100 columns") == 1
    # Unified markers present; side-by-side column header absent.
    assert "--- SKILL.md\n+++ SKILL.md" in rendered
    assert "--- SKILL.md" in rendered and "+++ SKILL.md" in rendered
    assert "│ +++ SKILL.md" not in rendered


@pytest.mark.parametrize("width", [100, 120])
def test_render_uses_side_by_side_at_100_and_wider(width: int) -> None:
    rendered = _render_text(_report(), width=width)
    assert "Side-by-side: needs at least 100 columns" not in rendered
    assert "│ +++ SKILL.md" in rendered
    assert "@@ -1,3 +1,3 @@" in rendered
    lines = rendered.splitlines()
    # The panel and headings may be shorter than the content width; the diff
    # row itself must stay inside the available width.
    assert any("│" in line and display_width(line) <= width for line in lines)


def test_render_side_by_side_leaves_zero_one_identical_and_not_found_alone() -> None:
    base = _report()
    identical = DiffReport(
        skill_name="same",
        home="/home/u",
        cwd="/home/u",
        found=True,
        baseline_path=base.copies[0].path,
        copies=(
            base.copies[0],
            DiffCopy(
                path="/home/u/.agents/skills/same",
                scope=Scope.USER,
                parse_status="valid",
                is_valid=True,
                is_readable=True,
                variant_label="B",
            ),
        ),
    )
    for report in (
        identical,
        DiffReport(skill_name="none", home="/home/u", cwd="/home/u", found=False),
    ):
        for width in (80, 100):
            unified = _render_text(report, width=width, side_by_side=False)
            side = _render_text(report, width=width, side_by_side=True)
            assert side == unified


def test_render_side_by_side_preserves_binary_truncation_and_notes() -> None:
    file = DiffFile(
        path="blob.bin",
        change=DiffChange.MODIFIED,
        is_binary=True,
        hunks=(),
    )
    report = _report(file)
    rendered = _render_text(report, width=100)
    assert "blob.bin modified binary" in rendered
    assert "Binary content differs and is never printed." in rendered
    assert "GLOBAL-BINARY" not in rendered


def test_render_side_by_side_preserves_truncation_notices_and_notes() -> None:
    base = _report()
    truncated_copy = replace(base.copies[1], truncated=True, omitted_lines=2)
    report = replace(
        base,
        copies=(base.copies[0], truncated_copy),
        truncated=True,
        omitted_chars=123,
        notes=("report note stays visible",),
    )
    rendered = _render_text(report, width=100)
    assert "│ +++ SKILL.md" in rendered
    assert "Truncated: 2 changed lines omitted." in rendered
    assert "Truncated: 123 characters of diff body were omitted" in rendered
    assert "Note: report note stays visible" in rendered


def test_render_side_by_side_zero_copies_is_unchanged() -> None:
    zero = DiffReport(skill_name="none", home="/home/u", cwd="/home/u", found=True, copies=())
    for width in (80, 100):
        assert _render_text(zero, width=width, side_by_side=True) == _render_text(
            zero, width=width, side_by_side=False
        )


def test_cli_side_by_side_flag_json_override_and_narrow_fallback(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    build_scenario("variant_hash_detection", mock_home)
    common = ["diff", "deploy", "--sandbox", str(mock_home), "--cwd", str(mock_home)]
    plain_json = runner.invoke(app, [*common, "--json"])
    side_json = runner.invoke(app, [*common, "--json", "--side-by-side"])
    assert plain_json.exit_code == side_json.exit_code == 0
    assert plain_json.stdout == side_json.stdout

    narrow = runner.invoke(app, [*common, "--side-by-side"])
    assert narrow.exit_code == 0
    assert narrow.stdout.count("Side-by-side: needs at least 100 columns") == 1
    assert "+description: Shared-library deploy." in narrow.stdout

    wide_console = Console(
        file=io.StringIO(), width=100, no_color=True, force_terminal=False, highlight=False
    )
    monkeypatch.setattr(cli, "console", wide_console)
    wide = runner.invoke(app, [*common, "--side-by-side"])
    assert wide.exit_code == 0
    wide_console.file.seek(0)
    text = wide_console.file.read()
    assert "Side-by-side: needs at least 100 columns" not in text
    assert "│ +++ SKILL.md" in text


def test_cli_side_by_side_does_not_change_single_copy_output(mock_home: Path) -> None:
    build_scenario("symlink_farm_multi_agent", mock_home)
    common = ["diff", "shared", "--sandbox", str(mock_home), "--cwd", str(mock_home)]
    plain = runner.invoke(app, common)
    side = runner.invoke(app, [*common, "--side-by-side"])
    assert plain.exit_code == side.exit_code == 0
    assert plain.stdout == side.stdout


def test_two_copies_same_name_content_equals_unified_diff_model(mock_home: Path) -> None:
    build_scenario("variant_hash_detection", mock_home)
    report = build_diff_report("deploy", mock_home, mock_home)
    assert report.found and report.has_differences
    file = next(copy for copy in report.copies if copy.files).files[0]
    rows = side_by_side_file_lines(file, 100)
    assert rows[0].kind == "header"
    assert rows[0].text.startswith("--- SKILL.md")
    assert "│ +++ SKILL.md" in rows[0].text
