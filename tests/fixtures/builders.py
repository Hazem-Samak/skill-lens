"""Fixture builders for golden scenarios.

These helpers materialize *mock homes* under ``tmp_path``. They must never
touch a real ``$HOME`` -- see AGENTS.md rule 2.
"""

from __future__ import annotations

import os
from pathlib import Path

from tests.fixtures.oshelpers import make_link

FRONTMATTER_DELIM = "---"


def skill_markdown(
    name: str,
    description: str,
    body: str = "# Instructions\n\nDo the thing.\n",
    extra: dict[str, str] | None = None,
) -> str:
    """Render a well-formed ``SKILL.md`` document with YAML frontmatter."""
    lines = [FRONTMATTER_DELIM, f"name: {name}", f"description: {description}"]
    for key, value in (extra or {}).items():
        lines.append(f"{key}: {value}")
    lines.append(FRONTMATTER_DELIM)
    return "\n".join(lines) + "\n" + body


def write_skill(
    directory: Path,
    markdown: str,
    filename: str = "SKILL.md",
) -> Path:
    """Write a skill document into ``directory`` (created if needed)."""
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / filename
    target.write_text(markdown, encoding="utf-8", newline="")
    return target


def make_skill(
    directory: Path,
    name: str,
    description: str,
    body: str = "# Instructions\n\nDo the thing.\n",
    extra: dict[str, str] | None = None,
) -> Path:
    """Convenience: build and write a full ``SKILL.md`` in one call."""
    return write_skill(directory, skill_markdown(name, description, body, extra))


def symlink(target: Path, link: Path) -> Path:
    """Create a directory symlink at ``link`` pointing at ``target``.

    ``target`` is written verbatim, so callers choose whether the link holds an
    absolute or a relative path.
    """
    link.parent.mkdir(parents=True, exist_ok=True)
    make_link(target, link)
    return link


def relative_symlink(target: Path, link: Path) -> Path:
    """Create a directory symlink whose target is relative to ``link``'s folder.

    This is how the real farms are built on a developer machine
    (``~/.pi/agent/skills/x -> ../../../.agents/skills/x``). Absolute links hide
    a class of bug: an unnormalized canonical path makes every agent's link look
    like a separate library.
    """
    link.parent.mkdir(parents=True, exist_ok=True)
    make_link(os.path.relpath(target, link.parent), link)
    return link


def write_text(path: Path, content: str) -> Path:
    """Write UTF-8 text, creating parent directories as required."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="")
    return path
