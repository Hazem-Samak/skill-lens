"""Doctor golden scenarios for the Phase 3 hygiene checks and budgets."""

from __future__ import annotations

import json
from pathlib import Path

from tests.fixtures.builders import (
    make_skill,
    relative_symlink,
    write_skill,
    write_text,
)


def build_hygiene_farm(home: Path) -> None:
    """Materialize one home covering every new #18 hygiene finding."""
    library = home / ".agents" / "skills"
    for name in ("uneven", "other"):
        make_skill(library / name, name, f"Shared {name}.")
    relative_symlink(library / "uneven", home / ".claude" / "skills" / "uneven")
    relative_symlink(library / "uneven", home / ".pi" / "agent" / "skills" / "uneven")
    relative_symlink(library / "other", home / ".qoder" / "skills" / "other")

    clone_document = "---\ndescription: Clone body.\n---\n# Instructions\n\nSame bytes.\n"
    write_skill(library / "alpha", clone_document)
    write_skill(library / "beta", clone_document)

    make_skill(home / ".grok" / "skills" / "never", "never", "User wins.")
    make_skill(home / ".grok" / "bundled" / "skills" / "never", "never", "Bundled loses.")

    make_skill(home / ".claude" / "skills" / "BadSkill", "Bad_Skill", "x" * 1_025)

    refs = home / ".claude" / "skills" / "refs"
    make_skill(
        refs,
        "refs",
        "References.",
        body=(
            "Read [guide](references/GUIDE.md#one) and [again](references/GUIDE.md#two).\n"
            "Run [script](scripts/run.sh).\n"
        ),
    )
    (refs / "scripts").mkdir()
    (refs / "scripts" / "run.sh").write_text("echo hi\n", encoding="utf-8")


def build_budget_farm(home: Path) -> None:
    """Materialize one home covering both documented context-budget warnings."""
    write_text(
        home / ".claude" / "settings.json",
        json.dumps({"env": {"SLASH_COMMAND_TOOL_CHAR_BUDGET": "1000"}}),
    )
    make_skill(home / ".claude" / "skills" / "alpha", "alpha", "a" * 700)
    make_skill(home / ".claude" / "skills" / "beta", "beta", "b" * 400)
    make_skill(home / ".claude" / "skills" / "gamma", "gamma", "g" * 300)
    for index in range(9):
        make_skill(
            home / ".agents" / "skills" / f"cap{index}",
            f"cap{index}",
            "x" * 990,
        )
