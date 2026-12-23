"""Phase 3 snapshot harness: pin the terminal output of ``scan``, ``why``, ``diff``.

Rich output varies with terminal width, colour support and environment, so every
snapshot is rendered into a console with all of that pinned, then compared as
plain text. The fixed width is **asserted, not assumed**: a snapshot recorded at
one width and compared at another would prove nothing.

Regenerate after an intentional change to the presentation layer:

    pytest tests/test_render_snapshots.py --update-snapshots

The goldens are plain text under ``tests/fixtures/snapshots/``, so no new dev
dependency is introduced. Each snapshot is also checked for machine-specific
content, so a snapshot can never smuggle in the path of whoever generated it.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from functools import partial
from pathlib import Path

import pytest
from rich.console import Console

import skill_lens.core.diff as diff_module
import skill_lens.render as render_module
from skill_lens.core.compare import build_compare_report
from skill_lens.core.diff import build_diff_report
from skill_lens.core.doctor import build_doctor_report
from skill_lens.core.resolver import resolve_skill, resolve_skill_for_agents
from skill_lens.core.scanner import build_scan_report
from skill_lens.core.search import build_search_report
from skill_lens.models.doctor import DoctorFinding, DoctorReport
from skill_lens.models.enums import Evidence, Severity
from skill_lens.registry.loader import AgentDefinition, load_registry
from skill_lens.render import (
    render_agents,
    render_compare,
    render_diff,
    render_doctor,
    render_scan,
    render_search,
    render_why,
    render_why_envelope,
)
from tests.fixtures.builders import make_skill
from tests.fixtures.doctor_farm import build_budget_farm, build_hygiene_farm
from tests.fixtures.farm import build_acceptance_farm
from tests.fixtures.oshelpers import make_link
from tests.fixtures.scenarios import build_scenario, private_multi_agent_symlink_farm

SNAPSHOT_DIR = Path(__file__).parent / "fixtures" / "snapshots"

#: The single width every snapshot is recorded and compared at.
SNAPSHOT_WIDTH = 100


def _render(renderer: Callable[..., None], model: object) -> str:
    """Render ``model`` with everything that varies pinned, and return the text."""
    console = Console(
        record=True,
        width=SNAPSHOT_WIDTH,
        no_color=True,
        force_terminal=False,
        highlight=False,
    )
    # Asserted, not assumed: without this Rich would silently fall back to the
    # real terminal's width and the snapshot would depend on where it ran.
    assert console.width == SNAPSHOT_WIDTH
    renderer(model, console)
    return console.export_text()


def _check(name: str, update: bool, render: Callable[[], str], home: Path) -> str:
    """Compare a rendered snapshot against its golden, or rewrite the golden."""
    return _check_at(SNAPSHOT_DIR / f"{name}.txt", name, update, render, home)


#: Independently pinned Phase 2 Doctor summary prefixes when that helper is
#: present in a merged tree. The snapshot body stays byte-exact and prefix-free.
_PHASE2_DOCTOR_SUMMARIES = {
    "doctor_hygiene_farm": "2 warnings need attention. There are 8 informational notes.",
    "doctor_budget_suggest": "2 warnings need attention. There is 1 informational note.",
}


def _check_doctor(name: str, update: bool, render: Callable[[], str], home: Path) -> str:
    """Compare a Doctor snapshot under snapshots/doctor without moving legacy files."""

    def body() -> str:
        rendered = render()
        trimmed = "\n".join(line.rstrip() for line in rendered.splitlines()) + "\n"
        if hasattr(render_module, "doctor_summary_text"):
            prefix = _PHASE2_DOCTOR_SUMMARIES[name] + "\n\n"
            assert trimmed.startswith(prefix), (
                f"snapshot {name} lost the expected Phase 2 Doctor summary prefix"
            )
            trimmed = trimmed[len(prefix) :]
        return trimmed

    return _check_at(SNAPSHOT_DIR / "doctor" / f"{name}.txt", name, update, body, home)


def _check_at(path: Path, name: str, update: bool, render: Callable[[], str], home: Path) -> str:
    rendered = render()
    if update:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(rendered, encoding="utf-8")
        return rendered
    assert path.exists(), f"missing snapshot {path.name}; run with --update-snapshots"
    assert rendered == path.read_text(encoding="utf-8"), (
        f"snapshot {path.name} changed. Review the difference, then re-run with "
        "--update-snapshots if the new output is correct."
    )
    assert str(home) not in rendered, "a snapshot must not embed a machine path"
    return rendered


# --- scan ------------------------------------------------------------------


def test_scan_snapshot(mock_home: Path, update_snapshots: bool) -> None:
    build_scenario("variant_hash_detection", mock_home)
    home = mock_home.resolve()
    _check(
        "scan_variant_hash_detection",
        update_snapshots,
        lambda: _render(render_scan, build_scan_report(home, home)),
        home,
    )


# --- why -------------------------------------------------------------------


def test_why_snapshot(mock_home: Path, update_snapshots: bool) -> None:
    build_scenario("claude_personal_beats_project", mock_home)
    home = mock_home.resolve()
    _check(
        "why_claude_personal_beats_project",
        update_snapshots,
        lambda: _render(render_why, resolve_skill("deploy", "claude", home / "project", home)),
        home,
    )


def test_why_multi_agent_snapshot(mock_home: Path, update_snapshots: bool) -> None:
    private_multi_agent_symlink_farm(mock_home)
    home = mock_home.resolve()
    rendered = _render(render_why_envelope, resolve_skill_for_agents("shared", home, home))
    trimmed = "\n".join(line.rstrip() for line in rendered.splitlines()).strip("\n") + "\n"
    _check("why_multi_agent_symlink_farm", update_snapshots, lambda: trimmed, home)


# --- diff ------------------------------------------------------------------


def test_diff_snapshot(mock_home: Path, update_snapshots: bool) -> None:
    build_scenario("variant_hash_detection", mock_home)
    home = mock_home.resolve()
    _check(
        "diff_variant_hash_detection",
        update_snapshots,
        lambda: _render(render_diff, build_diff_report("deploy", home, home)),
        home,
    )


def test_diff_no_differences_snapshot(mock_home: Path, update_snapshots: bool) -> None:
    """One canonical library reached by three symlinks: nothing to diff."""
    build_scenario("symlink_farm_multi_agent", mock_home)
    home = mock_home.resolve()
    _check(
        "diff_no_differences",
        update_snapshots,
        lambda: _render(render_diff, build_diff_report("shared", home, home)),
        home,
    )


def test_diff_not_found_snapshot(mock_home: Path, update_snapshots: bool) -> None:
    build_scenario("claude_personal_beats_project", mock_home)
    home = mock_home.resolve()
    _check(
        "diff_not_found",
        update_snapshots,
        lambda: _render(render_diff, build_diff_report("nope", home, home)),
        home,
    )


def test_diff_invalid_copy_snapshot(mock_home: Path, update_snapshots: bool) -> None:
    """A readable copy that fails validation is diffed but carries no letter."""
    home = mock_home.resolve()
    make_skill(
        home / ".claude" / "skills" / "broken",
        "broken",
        "Valid copy.",
        body="# Instructions\n\nGood body.\n",
    )
    (home / ".agents" / "skills" / "broken").mkdir(parents=True)
    (home / ".agents" / "skills" / "broken" / "SKILL.md").write_text(
        "---\nname: broken\n---\n# Body without a description.\n", encoding="utf-8"
    )
    _check(
        "diff_invalid_copy",
        update_snapshots,
        lambda: _render(render_diff, build_diff_report("broken", home, home)),
        home,
    )


def test_diff_unreadable_copy_snapshot(mock_home: Path, update_snapshots: bool) -> None:
    """An unreadable copy must still be listed, not hidden behind "no differences"."""
    build_scenario("symlink_cycle_guard", mock_home)
    home = mock_home.resolve()
    rendered = _check(
        "diff_unreadable_copy",
        update_snapshots,
        lambda: _render(render_diff, build_diff_report("cycle_a", home, home)),
        home,
    )
    assert "cannot be read: symlink cycle" in rendered
    assert "cycle_a" in rendered


def test_diff_no_baseline_snapshot(mock_home: Path, update_snapshots: bool) -> None:
    """Two broken copies must not be called identical: nothing was compared.

    Neither copy passes validation, so neither can be the baseline and no diff is
    computed. Claiming they match would be a lie about work that never happened.
    """
    home = mock_home.resolve()
    for root in (".claude/skills", ".agents/skills"):
        (home / root / "junk").mkdir(parents=True)
        (home / root / "junk" / "SKILL.md").write_text(
            f"---\nname: junk\n---\n# body from {root}\n", encoding="utf-8"
        )
    rendered = _check(
        "diff_no_baseline",
        update_snapshots,
        lambda: _render(render_diff, build_diff_report("junk", home, home)),
        home,
    )
    assert "Not compared" in rendered
    assert "identical" not in rendered, "nothing was compared, so identity cannot be claimed"


def test_diff_truncated_by_characters_snapshot(
    mock_home: Path, update_snapshots: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A character-only truncation must not report '0 changed lines omitted'.

    The per-copy notice counts changed lines; when only the report-wide character
    budget bit, that count is zero and quoting it is worse than saying nothing.
    """
    monkeypatch.setattr(diff_module, "MAX_CHARS_PER_REPORT", 300)
    home = mock_home.resolve()
    make_skill(home / ".claude" / "skills" / "ctx", "ctx", "Copy A.")
    make_skill(home / ".agents" / "skills" / "ctx", "ctx", "Copy B.")
    old = [f"ctx {index:02d} " + "x" * 60 for index in range(40)]
    new = list(old)
    new[0] = "CHANGED " + "y" * 60
    (home / ".claude" / "skills" / "ctx" / "body.txt").write_text(
        "\n".join(old) + "\n", encoding="utf-8"
    )
    (home / ".agents" / "skills" / "ctx" / "body.txt").write_text(
        "\n".join(new) + "\n", encoding="utf-8"
    )
    rendered = _check(
        "diff_truncated_by_chars",
        update_snapshots,
        lambda: _render(render_diff, build_diff_report("ctx", home, home)),
        home,
    )
    assert "0 changed lines omitted" not in rendered
    assert "Truncated" in rendered


def test_diff_truncation_notice_snapshot(
    mock_home: Path, update_snapshots: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The truncation notices, at budgets small enough to keep the golden short.

    The real budgets (400 changed lines, 20,000 characters) are exercised by the
    Phase 3 gate; here only the wording of the notice is pinned.
    """
    monkeypatch.setattr(diff_module, "MAX_CHANGED_LINES_PER_COPY", 6)
    monkeypatch.setattr(diff_module, "MAX_CHARS_PER_REPORT", 400)
    home = mock_home.resolve()
    make_skill(home / ".claude" / "skills" / "long", "long", "Copy A.")
    make_skill(home / ".agents" / "skills" / "long", "long", "Copy B.")
    for root, prefix in ((".claude/skills", "old"), (".agents/skills", "new")):
        (home / root / "long" / "body.txt").write_text(
            "".join(f"{prefix} {index}\n" for index in range(20)), encoding="utf-8"
        )
    _check(
        "diff_truncated",
        update_snapshots,
        lambda: _render(render_diff, build_diff_report("long", home, home)),
        home,
    )


def test_diff_snapshot_keeps_markup_in_content_literal(
    mock_home: Path, update_snapshots: bool
) -> None:
    """File content can never inject Rich markup (spec section 6, command 5).

    If Rich had interpreted the tags they would be *consumed*, so their literal
    presence in the rendered text is the proof that they were not.
    """
    home = mock_home.resolve()
    make_skill(home / ".claude" / "skills" / "evil", "evil", "[bold red]PWNED[/]")
    make_skill(
        home / ".agents" / "skills" / "evil",
        "evil",
        "harmless",
        body="# Instructions\n\n[link=http://example.test]click[/link]\n",
    )
    rendered = _check(
        "diff_markup_is_literal",
        update_snapshots,
        lambda: _render(render_diff, build_diff_report("evil", home, home)),
        home,
    )
    assert "[bold red]PWNED[/]" in rendered
    assert "[link=http://example.test]click[/link]" in rendered


SIDE_BY_SIDE_SNAPSHOT_DIR = SNAPSHOT_DIR / "side_by_side"


def _render_width(renderer: Callable[..., None], model: object, width: int) -> str:
    """Render at an explicit width (for fallback/wide diff snapshots)."""
    console = Console(
        record=True,
        width=width,
        no_color=True,
        force_terminal=False,
        highlight=False,
    )
    assert console.width == width
    renderer(model, console)
    return console.export_text()


def _check_side_by_side(name: str, update: bool, render: Callable[[], str], home: Path) -> str:
    """Compare a dedicated side-by-side snapshot; trim blank edge spaces only."""
    path = SIDE_BY_SIDE_SNAPSHOT_DIR / f"{name}.txt"
    rendered = "\n".join(line.rstrip() for line in render().splitlines()).strip("\n") + "\n"
    if update:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(rendered, encoding="utf-8")
        return rendered
    assert path.exists(), f"missing snapshot {path.name}; run with --update-snapshots"
    assert rendered == path.read_text(encoding="utf-8"), (
        f"snapshot {path.name} changed. Review the difference, then re-run with "
        "--update-snapshots if the new output is correct."
    )
    assert str(home) not in rendered, "a snapshot must not embed a machine path"
    return rendered


def test_diff_side_by_side_snapshot(mock_home: Path, update_snapshots: bool) -> None:
    """Issue #24: the same DiffReport laid out in two columns at 100 columns."""
    build_scenario("variant_hash_detection", mock_home)
    home = mock_home.resolve()
    _check_side_by_side(
        "diff_side_by_side_variant_hash_detection",
        update_snapshots,
        lambda: _render_width(
            partial(render_diff, side_by_side=True),
            build_diff_report("deploy", home, home),
            SNAPSHOT_WIDTH,
        ),
        home,
    )


def test_diff_side_by_side_edge_snapshot(mock_home: Path, update_snapshots: bool) -> None:
    """Issue #24: asymmetric edits, missing newlines and header-like content."""
    home = mock_home.resolve()
    make_skill(
        home / ".claude" / "skills" / "edges",
        "edges",
        "Baseline edge copy.",
        body="# Instructions\n\nBaseline body.\n",
    )
    make_skill(
        home / ".agents" / "skills" / "edges",
        "edges",
        "Other edge copy.",
        body="# Instructions\n\nOther body.\n",
    )
    baseline = home / ".claude" / "skills" / "edges"
    other = home / ".agents" / "skills" / "edges"
    (baseline / "notes.txt").write_text(
        "--- literal header\nplain\nold one\nold two\nlast without newline",
        encoding="utf-8",
    )
    (other / "notes.txt").write_text(
        "+++ literal header\nplain\nnew one\nlast\n+++ added line\n",
        encoding="utf-8",
    )
    _check_side_by_side(
        "diff_side_by_side_edge_cases",
        update_snapshots,
        lambda: _render_width(
            partial(render_diff, side_by_side=True),
            build_diff_report("edges", home, home),
            SNAPSHOT_WIDTH,
        ),
        home,
    )


# --- Phase 4: doctor ---------------------------------------------------------


def test_doctor_snapshot_healthy(mock_home: Path, update_snapshots: bool) -> None:
    home = mock_home.resolve()
    make_skill(home / ".claude" / "skills" / "good", "good", "Fine.")
    _check(
        "doctor_healthy",
        update_snapshots,
        lambda: _render(render_doctor, build_doctor_report(home, home)),
        home,
    )


def test_doctor_snapshot_findings(mock_home: Path, update_snapshots: bool) -> None:
    """One of each severity, in the order the model sorts them."""
    home = mock_home.resolve()
    # error: a dangling symlink
    link = home / ".claude" / "skills" / "ghost"
    link.parent.mkdir(parents=True)
    make_link(home / "gone", link, directory=True)
    # error: malformed frontmatter
    broken = home / ".claude" / "skills" / "broken"
    broken.mkdir(parents=True)
    (broken / "SKILL.md").write_text("---\nname: broken\ndescription: [\n---\n", encoding="utf-8")
    # info: the missing lockfile is always there
    _check(
        "doctor_findings",
        update_snapshots,
        lambda: _render(render_doctor, build_doctor_report(home, home)),
        home,
    )


def test_doctor_suggestions_are_literal_ordered_and_opt_in(mock_home: Path) -> None:
    """``--suggest`` adds only the model's tip, in place and never as markup."""
    home = mock_home.resolve()
    findings = (
        DoctorFinding(
            code="aaa_tip",
            severity=Severity.ERROR,
            message="First finding",
            rule_id="doctor_test",
            evidence=Evidence.EMPIRICAL,
            suggestion="Use [bold]literal[/bold] text.",
        ),
        DoctorFinding(
            code="bbb_manual",
            severity=Severity.WARNING,
            message="Second finding",
            rule_id="doctor_test",
            evidence=Evidence.EMPIRICAL,
        ),
        DoctorFinding(
            code="ccc_info",
            severity=Severity.INFO,
            message="Third finding",
            rule_id="doctor_test",
            evidence=Evidence.EMPIRICAL,
        ),
    )
    report = DoctorReport(home="~", cwd="~", findings=findings)
    default = _render(render_doctor, report)
    assert "Suggestion:" not in default

    suggested = _render(partial(render_doctor, suggest=True), report)
    assert suggested.count("Suggestion:") == 2
    lines = suggested.splitlines()
    tip_line = next(index for index, line in enumerate(lines) if "First finding" in line)
    assert lines[tip_line + 1] == "Suggestion: Use [bold]literal[/bold] text."
    warning_line = next(index for index, line in enumerate(lines) if "Second finding" in line)
    assert lines[warning_line + 1] == "Suggestion: Manual inspection needed."
    info_line = next(index for index, line in enumerate(lines) if "Third finding" in line)
    assert info_line == len(lines) - 1
    assert str(home) not in suggested


def test_doctor_hygiene_snapshot(mock_home: Path, update_snapshots: bool) -> None:
    build_hygiene_farm(mock_home)
    home = mock_home.resolve()
    _check_doctor(
        "doctor_hygiene_farm",
        update_snapshots,
        lambda: _render(render_doctor, build_doctor_report(home, home)),
        home,
    )


def test_doctor_budget_suggest_snapshot(mock_home: Path, update_snapshots: bool) -> None:
    build_budget_farm(mock_home)
    home = mock_home.resolve()
    rendered = _check_doctor(
        "doctor_budget_suggest",
        update_snapshots,
        lambda: _render(partial(render_doctor, suggest=True), build_doctor_report(home, home)),
        home,
    )
    assert "Longest counted descriptions:" in rendered
    assert "'alpha' (700)" in rendered
    assert "'cap0' (990)" in rendered


@pytest.mark.parametrize(
    ("name", "prefix"),
    [
        ("doctor_hygiene_farm", "2 warnings need attention. There are 8 informational notes."),
        ("doctor_budget_suggest", "2 warnings need attention. There is 1 informational note."),
    ],
)
def test_check_doctor_enforces_exact_phase2_prefix_when_helper_present(
    monkeypatch: pytest.MonkeyPatch, name: str, prefix: str
) -> None:
    monkeypatch.setattr(render_module, "doctor_summary_text", object(), raising=False)
    body = (SNAPSHOT_DIR / "doctor" / f"{name}.txt").read_text(encoding="utf-8")
    home = Path("/__phase2_prefix_home__")
    assert _check_doctor(name, False, lambda: prefix + "\n\n" + body, home) == body
    with pytest.raises(AssertionError, match="lost the expected Phase 2 Doctor summary prefix"):
        _check_doctor(name, False, lambda: "1 warning needs attention.\n\n" + body, home)
    with pytest.raises(AssertionError, match="lost the expected Phase 2 Doctor summary prefix"):
        _check_doctor(name, False, lambda: body, home)


def test_check_doctor_regeneration_writes_prefix_free_body_in_both_trees(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys.modules[__name__], "SNAPSHOT_DIR", tmp_path / "snapshots")
    name = "doctor_hygiene_farm"
    prefix = "2 warnings need attention. There are 8 informational notes."
    body = (Path(__file__).parent / "fixtures" / "snapshots" / "doctor" / f"{name}.txt").read_text(
        encoding="utf-8"
    )
    home = Path("/__phase2_prefix_home__")
    monkeypatch.setattr(render_module, "doctor_summary_text", object(), raising=False)
    assert _check_doctor(name, True, lambda: prefix + "\n\n" + body, home) == body
    snapshot = tmp_path / "snapshots" / "doctor" / f"{name}.txt"
    assert snapshot.read_text(encoding="utf-8") == body
    monkeypatch.delattr(render_module, "doctor_summary_text")
    assert _check_doctor(name, True, lambda: body, home) == body
    assert snapshot.read_text(encoding="utf-8") == body


def test_doctor_snapshot_escapes_skill_text(mock_home: Path, update_snapshots: bool) -> None:
    """A skill name can never inject Rich markup into the report.

    The name contains Rich markup (``[bold evil]`` -- no slash, so it stays one
    directory name). If Rich had interpreted the tags they would be *consumed*,
    so their literal presence in the rendered text is the proof they were not.
    """
    home = mock_home.resolve()
    skills = home / ".claude" / "skills"
    skills.mkdir(parents=True)
    make_link(home / "gone", skills / "[bold evil]", directory=True)
    rendered = _check(
        "doctor_markup_is_literal",
        update_snapshots,
        lambda: _render(render_doctor, build_doctor_report(home, home)),
        home,
    )
    assert "[bold evil]" in rendered


# --- Phase 4: compare --------------------------------------------------------


def test_compare_snapshot_farm(mock_home: Path, update_snapshots: bool) -> None:
    """The acceptance farm: five shared copies plus codex-only extras."""
    home = mock_home.resolve()
    build_acceptance_farm(mock_home)
    _check(
        "compare_claude_vs_codex_farm",
        update_snapshots,
        lambda: _render(render_compare, build_compare_report("claude", "codex", home, home)),
        home,
    )


def test_compare_snapshot_diverged_note(mock_home: Path, update_snapshots: bool) -> None:
    """Two same-named files must show as diverged with the follow-up note."""
    home = mock_home.resolve()
    make_skill(home / ".claude" / "skills" / "deploy", "deploy", "Claude copy.")
    make_skill(home / ".codex" / "skills" / "deploy", "deploy", "Codex copy.")
    rendered = _check(
        "compare_diverged",
        update_snapshots,
        lambda: _render(render_compare, build_compare_report("claude", "codex", home, home)),
        home,
    )
    assert "skill-lens diff" in rendered


def test_compare_snapshot_empty(mock_home: Path, update_snapshots: bool) -> None:
    home = mock_home.resolve()
    _check(
        "compare_empty",
        update_snapshots,
        lambda: _render(render_compare, build_compare_report("claude", "codex", home, home)),
        home,
    )


# --- Phase 4: agents rendering -----------------------------------------------

EXPECTED_AGENTS_TABLE = (
    "┏━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━"
    "━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━┳━━━━━━━┓\n"
    "┃ Agent           ┃ ID          ┃ Collision Policy     "
    "                       ┃ Evidence   ┃ Roots ┃\n"
    "┡━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━"
    "━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━╇━━━━━━━┩\n"
    "│ Antigravity CLI │ antigravity │ Shadow (Project > Use"
    "r > Builtin)           │ empirical  │     5 │\n"
    "│ Claude Code     │ claude      │ Personal > Project   "
    "                       │ documented │     2 │\n"
    "│ OpenAI Codex    │ codex       │ Unverified / Merged  "
    "                       │ empirical  │     6 │\n"
    "│ DSH             │ dsh         │ Shadow (Project > Use"
    "r)                     │ documented │     5 │\n"
    "│ Gemini CLI      │ gemini      │ Shadow (Workspace > U"
    "ser; .agents/skills    │ documented │     4 │\n"
    "│                 │             │ before .gemini/skills"
    ")                      │            │       │\n"
    "│ Grok CLI        │ grok        │ Shadow (Project > Glo"
    "bal)                   │ empirical  │     3 │\n"
    "│ Kiro IDE        │ kiro        │ Shadow (Workspace > G"
    "lobal)                 │ documented │     2 │\n"
    "│ Oh My Pi        │ omp         │ Namespace (higher pre"
    "cedence keeps the bare │ documented │     5 │\n"
    "│                 │             │ name)                "
    "                       │            │       │\n"
    "│ OpenCode V2     │ opencode    │ Shadow (Later-registe"
    "red source wins)       │ documented │     6 │\n"
    "│ Pi Agent        │ pi          │ Shadow (User > Projec"
    "t)                     │ documented │     4 │\n"
    "│ Qoder CLI       │ qoder       │ Shadow (User > Projec"
    "t)                     │ documented │     3 │\n"
    "│ Windsurf        │ windsurf    │ Shadow (Project > Glo"
    "bal)                   │ empirical  │     3 │\n"
    "└─────────────────┴─────────────┴──────────────────────"
    "───────────────────────┴────────────┴───────┘\n"
)

EXPECTED_MARKUP_AGENT_TABLE = (
    "┏━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━┳━━━━━━━┓\n"
    "┃ Agent                   ┃ ID        ┃ Collision Policy        ┃ Evidence   ┃ Roots ┃\n"
    "┡━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━╇━━━━━━━┩\n"
    "│ [bold red]Evil Agent[/] │ [evil_id] │ [green]Custom Policy[/] │ documented │     0 │\n"
    "└─────────────────────────┴───────────┴─────────────────────────┴────────────┴───────┘\n"
)


def test_render_agents_snapshot_pinned(mock_home: Path) -> None:
    """Pin the real render_agents output for all normal registry rows at fixed width."""
    agents = list(load_registry().values())
    rendered = _render(render_agents, agents)
    assert rendered == EXPECTED_AGENTS_TABLE


def test_render_agents_escapes_markup(mock_home: Path) -> None:
    """Unusual names, IDs, and policy strings containing Rich markup must stay literal."""
    markup_agent = AgentDefinition(
        id="[evil_id]",
        name="[bold red]Evil Agent[/]",
        identity_source="test",
        collision_policy="[green]Custom Policy[/]",
        policy_evidence=Evidence.DOCUMENTED,
        coexist_policy="shadow",
        walk_boundary="project_root",
        unsearched_rule_id="unsearched",
    )
    rendered = _render(render_agents, [markup_agent])
    assert rendered == EXPECTED_MARKUP_AGENT_TABLE


# --- search (issue #7) -----------------------------------------------------------


def _search_library(home: Path) -> None:
    claude = home / ".claude" / "skills"
    make_skill(claude / "database", "database", "Talk to the [bold]store[/bold].")
    make_skill(claude / "database-tools", "database-tools", "Helpers.")
    make_skill(home / ".agents" / "skills" / "db-migrate", "db-migrate", "Plan DATABASE moves.")
    make_skill(
        claude / "deploy",
        "deploy",
        "Ship it.",
        body="# Deploy\n\nFirst run every database check in the release checklist, then "
        "publish the build to the production servers and watch the dashboards closely.\n",
    )
    make_skill(home / ".codex" / "skills" / "alias-one", "shared-database", "Codex alias.")
    plugin = home / ".codex" / ".tmp" / "plugins" / "plug" / "skills" / "plugskill"
    make_skill(plugin, "plugskill", "Plugin helper.", body="Uses the database driver.\n")


def test_search_results_snapshot(mock_home: Path, update_snapshots: bool) -> None:
    _search_library(mock_home)
    home = mock_home.resolve()
    _check(
        "search_results",
        update_snapshots,
        lambda: _render(render_search, build_search_report("database", home, home)),
        home,
    )


def test_search_agent_snapshot(mock_home: Path, update_snapshots: bool) -> None:
    build_scenario("claude_personal_beats_project", mock_home)
    home = mock_home.resolve()
    _check(
        "search_agent",
        update_snapshots,
        lambda: _render(
            render_search,
            build_search_report("deploy", home, home / "project", agent_id="claude"),
        ),
        home,
    )


def test_search_no_results_snapshot(mock_home: Path, update_snapshots: bool) -> None:
    _search_library(mock_home)
    home = mock_home.resolve()
    _check(
        "search_no_results",
        update_snapshots,
        lambda: _render(render_search, build_search_report("zzz-nothing", home, home)),
        home,
    )
