"""Pure side-by-side layout for an existing diff file.

The functions here never read disk or recompute a diff: they only arrange the
hunk markers already stored in a :class:`~skill_lens.models.diff.DiffFile` into
two columns using display-cell widths. Both the Rich renderer and the optional
TUI consume these same rows, so the two surfaces cannot drift apart.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from itertools import zip_longest

from skill_lens.models.diff import DiffFile, DiffHunk
from skill_lens.presentation.text import NoticeParts, range_text

#: Below this many available content columns side-by-side falls back to unified.
SIDE_BY_SIDE_MIN_WIDTH = 100

#: One notice shown when the selected view cannot fit two columns.
SIDE_BY_SIDE_FALLBACK_NOTICE = NoticeParts(
    label="Side-by-side:",
    style="yellow",
    body=" needs at least 100 columns; showing the unified view.",
)

#: Three display cells: space, separator, space.
COLUMN_SEPARATOR = " \u2502 "


@dataclass(frozen=True, slots=True)
class SideBySideLine:
    """One rendered line of the side-by-side view and its structural kind."""

    text: str
    kind: str


@dataclass(slots=True)
class _ChangeEntry:
    line: str
    marker: str | None = None


def _char_width(char: str) -> int:
    """Approximate terminal cell width from Unicode data, with no dependency."""
    if not char:
        return 0
    if unicodedata.combining(char):
        return 0
    category = unicodedata.category(char)
    if category in ("Mn", "Me", "Cf"):
        return 0
    if unicodedata.east_asian_width(char) in ("W", "F"):
        return 2
    return 1


def display_width(value: str) -> int:
    """Display cells occupied by ``value`` (tabs are not expanded here)."""
    return sum(_char_width(char) for char in value)


def _sanitize_line(value: str) -> str:
    """Replace control characters but keep tabs for tab-stop expansion."""
    out: list[str] = []
    for char in value:
        code = ord(char)
        if char == "\t":
            out.append(char)
        elif code < 0x20 or 0x7F <= code <= 0x9F:
            out.append("?")
        else:
            out.append(char)
    return "".join(out)


def _expand_tabs(value: str, tab_size: int = 8) -> str:
    """Expand tabs to the next tab stop using display-cell columns."""
    if "\t" not in value:
        return value
    out: list[str] = []
    column = 0
    for char in value:
        if char == "\t":
            spaces = tab_size - (column % tab_size)
            out.append(" " * spaces)
            column += spaces
            continue
        out.append(char)
        column += _char_width(char)
    return "".join(out)


def _wrapped(value: str, width: int) -> list[str]:
    """Wrap literal display text to ``width`` cells without dropping content.

    Combining marks stay attached to their base character and a wide character
    moves to the next line rather than being split or overflowing when there is
    room for it there. Tabs are expanded first and other controls replaced.
    """
    if width < 1:
        width = 1
    expanded = _expand_tabs(_sanitize_line(value))
    if not expanded:
        return [""]
    lines: list[str] = []
    current: list[str] = []
    current_width = 0
    for char in expanded:
        char_width = _char_width(char)
        if current and current_width + char_width > width:
            lines.append("".join(current))
            current = []
            current_width = 0
        current.append(char)
        current_width += char_width
    lines.append("".join(current))
    return lines


def _pad(value: str, width: int) -> str:
    return value + " " * max(0, width - display_width(value))


def _headers(hunk: DiffHunk) -> str:
    old = range_text(hunk.old_start, hunk.old_count)
    new = range_text(hunk.new_start, hunk.new_count)
    return f"@@ -{old} +{new} @@"


def _column_lines(
    left: str, right: str, left_width: int, right_width: int, kind: str
) -> list[SideBySideLine]:
    left_rows = _wrapped(left, left_width)
    right_rows = _wrapped(right, right_width)
    lines: list[SideBySideLine] = []
    for left_row, right_row in zip_longest(left_rows, right_rows, fillvalue=""):
        if right_row:
            # Keep right-cell source spaces verbatim, including spaces at a
            # wrap boundary; only the separator padding for an absent right
            # cell below is trimmed.
            text = _pad(left_row, left_width) + COLUMN_SEPARATOR + right_row
        elif left_row:
            text = _pad(left_row, left_width) + COLUMN_SEPARATOR.rstrip()
        else:
            text = ""
        lines.append(SideBySideLine(text, kind))
    return lines


def _hunk_lines(hunk: DiffHunk, left_width: int, right_width: int) -> list[SideBySideLine]:
    """Render one hunk's lines as aligned left/right rows."""
    lines: list[SideBySideLine] = []
    removed: list[_ChangeEntry] = []
    added: list[_ChangeEntry] = []
    last_entry: _ChangeEntry | None = None
    last_was_context = False

    def flush_changes() -> None:
        nonlocal last_entry
        if not removed and not added:
            return
        count = max(len(removed), len(added))
        for index in range(count):
            old = removed[index] if index < len(removed) else None
            new = added[index] if index < len(added) else None
            lines.extend(
                _column_lines(
                    old.line if old is not None else "",
                    new.line if new is not None else "",
                    left_width,
                    right_width,
                    "change",
                )
            )
            old_marker = old.marker if old is not None else None
            new_marker = new.marker if new is not None else None
            if old_marker is not None or new_marker is not None:
                lines.extend(
                    _column_lines(
                        old_marker or "",
                        new_marker or "",
                        left_width,
                        right_width,
                        "marker",
                    )
                )
        removed.clear()
        added.clear()
        last_entry = None

    for raw in hunk.lines:
        line = raw
        if line.startswith("\\"):
            if last_entry is not None:
                last_entry.marker = line
            else:
                lines.extend(
                    _column_lines(
                        line if last_was_context else line,
                        line if last_was_context else "",
                        left_width,
                        right_width,
                        "marker",
                    )
                )
            continue
        if line.startswith("-"):
            last_was_context = False
            entry = _ChangeEntry(line)
            removed.append(entry)
            last_entry = entry
        elif line.startswith("+"):
            last_was_context = False
            entry = _ChangeEntry(line)
            added.append(entry)
            last_entry = entry
        elif line.startswith(" "):
            flush_changes()
            last_was_context = True
            lines.extend(_column_lines(line, line, left_width, right_width, "context"))
        else:
            # Defensive handling for a malformed hand-built model: preserve the
            # line literally on both sides rather than dropping it.
            flush_changes()
            last_was_context = True
            lines.extend(_column_lines(line, line, left_width, right_width, "context"))
    flush_changes()
    return lines


def side_by_side_file_lines(file: DiffFile, width: int) -> tuple[SideBySideLine, ...]:
    """Lay out one file's ``---``/``+++`` headers and hunks into two columns.

    ``width`` is the available content width; callers check the 100-column
    threshold before choosing this view. Long headers, paths and lines wrap
    within their own cell without losing characters.
    """
    if width < SIDE_BY_SIDE_MIN_WIDTH:
        raise ValueError(f"side-by-side width must be at least {SIDE_BY_SIDE_MIN_WIDTH}")
    separator_width = display_width(COLUMN_SEPARATOR)
    left_width = (width - separator_width) // 2
    right_width = width - separator_width - left_width
    lines: list[SideBySideLine] = []
    lines.extend(
        _column_lines(
            f"--- {file.path}",
            f"+++ {file.path}",
            left_width,
            right_width,
            "header",
        )
    )
    for hunk in file.hunks:
        header = _headers(hunk)
        for wrapped in _wrapped(header, width):
            lines.append(SideBySideLine(wrapped, "hunk"))
        lines.extend(_hunk_lines(hunk, left_width, right_width))
    return tuple(lines)


__all__ = [
    "COLUMN_SEPARATOR",
    "SIDE_BY_SIDE_FALLBACK_NOTICE",
    "SIDE_BY_SIDE_MIN_WIDTH",
    "SideBySideLine",
    "display_width",
    "side_by_side_file_lines",
]
