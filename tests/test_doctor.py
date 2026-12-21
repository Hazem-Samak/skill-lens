"""Phase 4 doctor tests: every finding the hygiene checks must produce.

The engine is pure -- a discovery index in, a :class:`DoctorReport` out -- so
each test builds exactly the filesystem state that one check is meant to catch
and asserts the finding's machine-readable fields (code, severity, rule_id,
evidence, detail), not its prose. Presentation is pinned separately by the
render snapshots.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

import skill_lens.core.doctor as doctor_module
from skill_lens.cli import app
from skill_lens.core.cancellation import CaptureCancelled
from skill_lens.core.discovery import (
    DiscoveredEntry,
    DiscoveryIndex,
    RootHit,
    _merge_entries,
)
from skill_lens.core.doctor import CODEX_CONTEXT_BUDGET_CHARS, build_doctor_report
from skill_lens.core.system import (
    ERR_NOT_JSON,
    MAX_JSON_DEPTH,
    live_discovery,
    read_json_guarded,
)
from skill_lens.models import dumps
from skill_lens.models.doctor import DoctorFinding, DoctorReport
from skill_lens.models.enums import Evidence, ParseStatus, Scope, Severity
from skill_lens.models.parsing import (
    ERR_DANGLING_SYMLINK,
    ERR_SYMLINK_CYCLE,
    CanonicalResult,
    CanonicalStatus,
    ParseResult,
)
from tests.fixtures.builders import make_skill, symlink, write_text
from tests.fixtures.oshelpers import deny_read, restore_read, toml_text
from tests.fixtures.plain_runner import PlainRunner
from tests.fixtures.scenarios import build_scenario, teardown_scenario

runner = PlainRunner()


def _codes(report: DoctorReport) -> list[str]:
    return [finding.code for finding in report.findings]


def _finding(report: DoctorReport, code: str) -> DoctorFinding:
    return next(finding for finding in report.findings if finding.code == code)


# --- Symlink health ---------------------------------------------------------


def test_a_dangling_symlink_is_an_error(mock_home: Path) -> None:
    home = mock_home.resolve()
    link = home / ".claude" / "skills" / "ghost"
    link.parent.mkdir(parents=True)
    symlink(home / "nowhere", link)
    report = build_doctor_report(home, home)
    finding = _finding(report, "dangling_symlink")
    assert finding.severity is Severity.ERROR
    assert finding.rule_id == "doctor_symlink_health"
    assert finding.evidence is Evidence.EMPIRICAL
    assert finding.detail == ERR_DANGLING_SYMLINK
    assert "claude" in finding.message
    assert not report.healthy


def test_a_symlink_cycle_is_an_error(mock_home: Path) -> None:
    build_scenario("symlink_cycle_guard", mock_home)
    home = mock_home.resolve()
    report = build_doctor_report(home, home)
    finding = _finding(report, "symlink_cycle")
    assert finding.severity is Severity.ERROR
    assert finding.detail == ERR_SYMLINK_CYCLE


def test_undecodable_skill_suggests_saving_as_utf8(mock_home: Path) -> None:
    """Decode failure proves invalid UTF-8; no filename or source encoding is inferred."""
    home = mock_home.resolve()
    bad = home / ".claude" / "skills" / "bad_utf8"
    bad.mkdir(parents=True)
    (bad / "SKILL.md").write_bytes(b"\xff\xfe\x00\x00 undecodable bytes")
    report = build_doctor_report(home, home)
    finding = _finding(report, "undecodable_skill")
    assert finding.suggestion == "Save the skill document as UTF-8."
    assert "SKILL.md" not in finding.suggestion


def test_broken_link_and_informational_findings_have_no_suggestion(mock_home: Path) -> None:
    """A dangling link has no verified target, and info notes are not defects."""
    home = mock_home.resolve()
    link = home / ".claude" / "skills" / "ghost"
    link.parent.mkdir(parents=True)
    symlink(home / "nowhere", link)
    report = build_doctor_report(home, home)
    assert _finding(report, "dangling_symlink").suggestion is None
    informational = _finding(report, "installer_lockfile")
    assert informational.severity is Severity.INFO
    assert informational.suggestion is None


def test_a_blocked_skill_directory_is_reported(mock_home: Path) -> None:
    """The TCC scenario blocks one skill *directory* under a readable root."""
    build_scenario("tcc_permission_error", mock_home)
    home = mock_home.resolve()
    try:
        report = build_doctor_report(home, home)
        assert _finding(report, "unreadable_skill").severity is Severity.ERROR
    finally:
        teardown_scenario("tcc_permission_error", home)


def test_an_unreadable_root_is_a_warning(mock_home: Path) -> None:
    home = mock_home.resolve()
    skills = home / ".claude" / "skills"
    make_skill(skills / "hidden", "hidden", "Behind the wall.")
    blocked = home / ".codex" / "skills"
    blocked.mkdir(parents=True)
    deny_read(blocked)
    try:
        report = build_doctor_report(home, home)
        finding = _finding(report, "unreadable_root")
        assert finding.severity is Severity.WARNING
        assert finding.rule_id == "doctor_tcc"
        assert finding.detail == "permission_denied"
        assert str(blocked) in finding.path
    finally:
        restore_read(blocked, 0o755)


# --- Frontmatter ------------------------------------------------------------


def test_malformed_frontmatter_is_reported_per_skill(mock_home: Path) -> None:
    build_scenario("malformed_frontmatter", mock_home)
    home = mock_home.resolve()
    report = build_doctor_report(home, home)
    findings = [f for f in report.findings if f.code == "malformed_frontmatter"]
    assert len(findings) == 2
    details = {f.detail for f in findings}
    assert details == {"malformed_yaml", "missing_description"}
    assert all(f.severity is Severity.ERROR for f in findings)
    assert all(f.rule_id == "doctor_frontmatter" for f in findings)


def test_missing_description_suggestion_stays_on_that_reason(mock_home: Path) -> None:
    """Only a missing ``description`` gets the field tip; invalid YAML does not."""
    build_scenario("malformed_frontmatter", mock_home)
    home = mock_home.resolve()
    report = build_doctor_report(home, home)
    by_detail = {
        finding.detail: finding
        for finding in report.findings
        if finding.code == "malformed_frontmatter"
    }
    assert by_detail["missing_description"].suggestion == (
        "Add or fill in the description: field in the skill document's YAML header."
    )
    assert by_detail["malformed_yaml"].suggestion is None


def test_missing_frontmatter_does_not_get_the_missing_description_tip(mock_home: Path) -> None:
    home = mock_home.resolve()
    write_text(home / ".claude" / "skills" / "nofm" / "SKILL.md", "No frontmatter here.\n")
    report = build_doctor_report(home, home)
    finding = _finding(report, "malformed_frontmatter")
    assert finding.detail == "missing_frontmatter"
    assert finding.suggestion is None


def test_a_valid_skill_raises_no_frontmatter_finding(mock_home: Path) -> None:
    home = mock_home.resolve()
    make_skill(home / ".claude" / "skills" / "good", "good", "Fine.")
    report = build_doctor_report(home, home)
    assert "malformed_frontmatter" not in _codes(report)


# --- Codex context budget ----------------------------------------------------


def _codex_skills(home: Path, count: int, description: str) -> None:
    for index in range(count):
        make_skill(home / ".agents" / "skills" / f"cap{index}", f"cap{index}", description)


def test_budget_warning_when_descriptions_overflow(mock_home: Path, monkeypatch) -> None:
    home = mock_home.resolve()
    _codex_skills(home, 3, "x" * 40)
    monkeypatch.setattr(doctor_module, "CODEX_CONTEXT_BUDGET_CHARS", 100)
    report = build_doctor_report(home, home)
    finding = _finding(report, "codex_context_budget")
    assert finding.severity is Severity.WARNING
    assert finding.rule_id == "doctor_codex_context_budget"
    # The provenance of this check is the published Codex doc, not observation.
    assert finding.evidence is Evidence.DOCUMENTED
    assert "3" in finding.message
    assert finding.detail.startswith("https://developers.openai.com/codex/skills")


def test_budget_suggestion_reuses_the_exact_threshold(mock_home: Path, monkeypatch) -> None:
    """The tip and the finding are formatted from one call-time threshold."""
    home = mock_home.resolve()
    _codex_skills(home, 3, "x" * 600)
    monkeypatch.setattr(doctor_module, "CODEX_CONTEXT_BUDGET_CHARS", 1_500)
    report = build_doctor_report(home, home)
    finding = _finding(report, "codex_context_budget")
    assert "~1,500" in finding.message
    assert finding.suggestion == (
        "Shorten Codex-reachable skill descriptions to a combined total of "
        "1,500 characters or fewer."
    )


def test_budget_silent_when_under_the_limit(mock_home: Path) -> None:
    home = mock_home.resolve()
    _codex_skills(home, 3, "Short one.")
    report = build_doctor_report(home, home)
    assert "codex_context_budget" not in _codes(report)
    assert CODEX_CONTEXT_BUDGET_CHARS == 8_000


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


def test_budget_ignores_invalid_and_non_codex_skills(mock_home: Path, monkeypatch) -> None:
    """Invalid skills are skipped by Codex itself, so they cost no budget."""
    home = mock_home.resolve()
    _codex_skills(home, 1, "x" * 40)
    write_text(
        home / ".claude" / "skills" / "nodesc" / "SKILL.md",
        "---\nname: nodesc\n---\nbody\n",
    )
    monkeypatch.setattr(doctor_module, "CODEX_CONTEXT_BUDGET_CHARS", 30)
    report = build_doctor_report(home, home)
    finding = _finding(report, "codex_context_budget")
    assert "1 Codex-reachable" in finding.message


def test_budget_counts_distinct_enabled_same_name_copies(mock_home: Path) -> None:
    home = mock_home.resolve()
    make_skill(home / ".codex" / "skills" / "big", "big", "x" * 4_001)
    make_skill(home / ".agents" / "skills" / "big", "big", "x" * 4_001)
    report = build_doctor_report(home, home)
    finding = _finding(report, "codex_context_budget")
    assert "2 Codex-reachable" in finding.message
    assert "8,002" in finding.message
    assert finding.detail.endswith("; counted=8002")


def test_budget_skips_disabled_codex_paths_and_reenables(mock_home: Path, monkeypatch) -> None:
    home = mock_home.resolve()
    first = home / ".codex" / "skills" / "big"
    second = home / ".agents" / "skills" / "big"
    make_skill(first, "big", "x" * 4_100)
    make_skill(second, "big", "x" * 4_100)
    monkeypatch.setattr(doctor_module, "CODEX_CONTEXT_BUDGET_CHARS", 4_000)
    first_doc = str((first / "SKILL.md").resolve())
    second_doc = str((second / "SKILL.md").resolve())
    controls_registry = __import__(
        "skill_lens.registry.loader", fromlist=["load_registry"]
    ).load_registry()
    from skill_lens.core.config import resolve_agent_controls

    _write_codex_config(home, {str(first): False, second_doc: False})
    controls = resolve_agent_controls(controls_registry["codex"], home, home)
    assert controls.is_codex_path_disabled(str(first), str(first.resolve()))
    assert controls.is_codex_path_disabled(str(second), str(second.resolve()))
    assert "codex_context_budget" not in _codes(build_doctor_report(home, home))

    _write_codex_config(home, {str(first): False})
    controls = resolve_agent_controls(controls_registry["codex"], home, home)
    assert controls.is_codex_path_disabled(str(first), str(first.resolve()))
    assert not controls.is_codex_path_disabled(str(second), str(second.resolve()))
    finding = _finding(build_doctor_report(home, home), "codex_context_budget")
    assert "1 Codex-reachable" in finding.message
    assert "4,100" in finding.message
    assert finding.detail.endswith("; counted=4100")

    _write_codex_config(home, {first_doc: True, second_doc: True})
    finding = _finding(build_doctor_report(home, home), "codex_context_budget")
    assert "2 Codex-reachable" in finding.message
    assert "8,200" in finding.message
    assert finding.detail.endswith("; counted=8200")


def test_budget_threshold_is_exclusive_at_eight_thousand(mock_home: Path) -> None:
    home = mock_home.resolve()
    first = home / ".agents" / "skills" / "a"
    second = home / ".agents" / "skills" / "b"
    make_skill(first, "a", "x" * 4_000)
    make_skill(second, "b", "x" * 4_000)
    assert "codex_context_budget" not in _codes(build_doctor_report(home, home))
    make_skill(second, "b", "x" * 4_001)
    finding = _finding(build_doctor_report(home, home), "codex_context_budget")
    assert "8,001" in finding.message
    assert "1 over the ~8,000" in finding.message
    assert finding.detail.endswith("; counted=8001")


def test_budget_aliases_use_matcher_and_count_canonical_copy_once(
    mock_home: Path, monkeypatch
) -> None:
    from skill_lens.core.config import resolve_agent_controls
    from skill_lens.core.discovery import canonical_key, discover
    from skill_lens.registry.loader import load_registry

    home = mock_home.resolve()
    monkeypatch.setattr(doctor_module, "CODEX_CONTEXT_BUDGET_CHARS", 4_000)
    canonical = home / ".agents" / "skills" / "shared"
    make_skill(canonical, "shared", "x" * 5_000)
    alias_one = home / ".codex" / "skills" / "shared-one"
    alias_two = home / ".codex" / "skills" / "shared-two"
    claude_alias = home / ".claude" / "skills" / "shared"
    alias_one.parent.mkdir(parents=True, exist_ok=True)
    claude_alias.parent.mkdir(parents=True, exist_ok=True)
    symlink(canonical, alias_one)
    symlink(canonical, alias_two)
    symlink(canonical, claude_alias)
    registry = load_registry()
    index = discover(home, home, registry)
    entry = next(e for e in index.entries if canonical_key(e) == str(canonical.resolve()))
    codex_hits = [hit for hit in entry.hits if hit.agent_id == "codex"]
    assert len(codex_hits) >= 2
    assert any(hit.agent_id == "claude" for hit in entry.hits)
    finding = _finding(build_doctor_report(home, home), "codex_context_budget")
    assert "1 Codex-reachable" in finding.message
    assert "5,000" in finding.message

    _write_codex_config(home, {str(alias_one / "SKILL.md"): True})
    controls = resolve_agent_controls(registry["codex"], home, home)
    assert all(
        not controls.is_codex_path_disabled(hit.entrypoint_path, entry.canonical_path)
        for hit in codex_hits
    )
    finding = _finding(build_doctor_report(home, home), "codex_context_budget")
    assert "1 Codex-reachable" in finding.message
    assert "5,000" in finding.message

    _write_codex_config(home, {str(canonical): False})
    controls = resolve_agent_controls(registry["codex"], home, home)
    assert all(
        controls.is_codex_path_disabled(hit.entrypoint_path, entry.canonical_path)
        for hit in codex_hits
    )
    assert "codex_context_budget" not in _codes(build_doctor_report(home, home))


def test_budget_ignores_unrelated_agent_and_registry_without_codex(
    mock_home: Path, monkeypatch
) -> None:
    from unittest.mock import patch

    home = mock_home.resolve()
    make_skill(home / ".codex" / "skills" / "big", "big", "x" * 8_001)
    make_skill(home / ".claude" / "skills" / "huge", "huge", "y" * 9_000)
    write_text(
        home / ".codex" / "skills" / "bad" / "SKILL.md",
        "---\nname: [unclosed\n---\n",
    )
    finding = _finding(build_doctor_report(home, home), "codex_context_budget")
    assert "1 Codex-reachable" in finding.message
    assert "8,001" in finding.message
    from skill_lens.registry.loader import load_registry

    no_codex = {k: v for k, v in load_registry().items() if k != "codex"}
    with patch.object(
        doctor_module,
        "load_registry",
        side_effect=AssertionError("supplied registry must not load the default"),
    ):
        without = build_doctor_report(home, home, registry=no_codex)
    assert "codex_context_budget" not in _codes(without)


def test_budget_supplied_empty_controls_stay_neutral_without_live_reads(
    mock_home: Path, monkeypatch
) -> None:
    from unittest.mock import patch

    from skill_lens.core.discovery import discover
    from skill_lens.core.snapshot_models import FrozenDiscoveryIndex
    from skill_lens.registry.loader import load_registry

    home = mock_home.resolve()
    target = home / ".codex" / "skills" / "big"
    make_skill(target, "big", "x" * 8_001)
    _write_codex_config(home, {str(target): False})
    registry = load_registry()
    index = discover(home, home, registry)
    with patch.object(
        doctor_module,
        "resolve_agent_controls",
        side_effect=AssertionError("pre-resolved controls must bypass live resolution"),
    ):
        supplied_empty = build_doctor_report(
            home, home, index=index, registry=registry, resolved_controls={}
        )
        frozen = FrozenDiscoveryIndex(
            home=index.home,
            cwd=index.cwd,
            entries=tuple(index.entries),
            unreadable_roots=tuple(index.unreadable_roots),
        )
        legacy = build_doctor_report(home, home, index=frozen, registry=registry)
    assert _finding(supplied_empty, "codex_context_budget").detail.endswith("; counted=8001")
    assert _finding(legacy, "codex_context_budget").detail.endswith("; counted=8001")


# --- Traversal hazard --------------------------------------------------------


def test_recursive_root_through_node_modules_is_a_warning(mock_home: Path) -> None:
    """``~/.dsh/profiles`` is a recursive plugin root; it descends into
    dependency trees and surfaces third-party skills nobody installed."""
    home = mock_home.resolve()
    buried = home / ".dsh" / "profiles" / "node_modules" / "pkg" / "skills" / "sneaky"
    make_skill(buried, "sneaky", "Found by the crawl.")
    report = build_doctor_report(home, home)
    finding = _finding(report, "traversal_hazard")
    assert finding.severity is Severity.WARNING
    assert finding.rule_id == "doctor_traversal_hazard"
    assert finding.detail == "node_modules"
    assert "dsh" in finding.message


def test_no_traversal_warning_without_node_modules(mock_home: Path) -> None:
    home = mock_home.resolve()
    make_skill(home / ".dsh" / "profiles" / "me" / "skills" / "own", "own", "Mine.")
    report = build_doctor_report(home, home)
    assert "traversal_hazard" not in _codes(report)


_CLEAN_CLAUDE = ".claude/skills/shared"
_RISKY_DSH = ".dsh/profiles/node_modules/pkg/skills/shared"
_SHARED_TARGET = ".agents/skills/shared"
_CLEAN_CLAUDE_MIXED = ".claude/skills/personal"
_RISKY_DSH_MIXED = ".dsh/profiles/node_modules/pkg/skills/bundled"


def _traversal_entry(
    home: Path,
    *,
    agent_id: str,
    root_id: str,
    relative_path: str,
    target: str = _SHARED_TARGET,
    name: str = "shared",
    is_file: bool = False,
) -> DiscoveredEntry:
    """One synthetic single-hit entry whose canonical target is shared."""
    entrypoint = home / relative_path
    hit = RootHit(
        agent_id=agent_id,
        root_id=root_id,
        rank=100,
        rule_id=f"{agent_id}_{root_id}",
        evidence="documented",
        scope=Scope.USER,
        entrypoint_path=str(entrypoint),
        is_file=is_file,
    )
    return DiscoveredEntry(
        entrypoint_path=str(entrypoint),
        name=name,
        is_file=is_file,
        is_symlink=False,
        canonical=CanonicalResult(
            status=CanonicalStatus.OK,
            entrypoint_path=str(entrypoint),
            resolved_path=str(home / target),
            is_symlink=False,
        ),
        parse=ParseResult(status=ParseStatus.VALID, directory_name=name, body="Body.\n"),
        content_hash=None,
        hits=(hit,),
        entrypoint_paths=(str(entrypoint),),
    )


def _traversal_report(home: Path, entries: list[DiscoveredEntry]) -> DoctorReport:
    index = DiscoveryIndex(home=str(home), cwd=str(home), entries=entries)
    return build_doctor_report(home, home, index=index)


def _traversal_findings(report: DoctorReport) -> list[DoctorFinding]:
    return [finding for finding in report.findings if finding.code == "traversal_hazard"]


def test_traversal_clean_first_still_warns_about_risky_root(mock_home: Path) -> None:
    """A clean first path must not hide the risky root that shares the target."""
    home = mock_home.resolve()
    clean = _traversal_entry(
        home, agent_id="claude", root_id="claude_personal", relative_path=_CLEAN_CLAUDE
    )
    risky = _traversal_entry(home, agent_id="dsh", root_id="dsh_profiles", relative_path=_RISKY_DSH)
    merged = _merge_entries([clean, risky])

    assert len(merged) == 1
    assert merged[0].entrypoint_path == str(home / _CLEAN_CLAUDE)
    assert {hit.entrypoint_path for hit in merged[0].hits} == {
        str(home / _CLEAN_CLAUDE),
        str(home / _RISKY_DSH),
    }

    findings = _traversal_findings(_traversal_report(home, merged))

    assert len(findings) == 1
    finding = findings[0]
    assert finding.severity is Severity.WARNING
    assert finding.rule_id == "doctor_traversal_hazard"
    assert finding.detail == "node_modules"
    assert "dsh's root 'dsh_profiles'" in finding.message
    assert "claude" not in finding.message
    assert finding.path == "~/.dsh/profiles/node_modules/pkg/skills/shared"


def test_traversal_risky_first_does_not_warn_about_clean_root(mock_home: Path) -> None:
    """A risky first path must not put a clean root's name on the warning."""
    home = mock_home.resolve()
    clean = _traversal_entry(
        home, agent_id="claude", root_id="claude_personal", relative_path=_CLEAN_CLAUDE
    )
    risky = _traversal_entry(home, agent_id="dsh", root_id="dsh_profiles", relative_path=_RISKY_DSH)
    merged = _merge_entries([risky, clean])

    assert len(merged) == 1
    assert merged[0].entrypoint_path == str(home / _RISKY_DSH)
    assert {hit.entrypoint_path for hit in merged[0].hits} == {
        str(home / _CLEAN_CLAUDE),
        str(home / _RISKY_DSH),
    }

    findings = _traversal_findings(_traversal_report(home, merged))

    assert len(findings) == 1
    finding = findings[0]
    assert finding.severity is Severity.WARNING
    assert finding.rule_id == "doctor_traversal_hazard"
    assert finding.detail == "node_modules"
    assert "dsh's root 'dsh_profiles'" in finding.message
    assert "claude" not in finding.message
    assert finding.path == "~/.dsh/profiles/node_modules/pkg/skills/shared"


def test_traversal_same_agent_root_warns_once_with_first_risky_path(mock_home: Path) -> None:
    """A clean hit must not consume the warning keyed by agent and root."""
    home = mock_home.resolve()
    clean_path = ".dsh/profiles/me/skills/shared"
    first_risky = ".dsh/profiles/node_modules/pkg/skills/shared"
    second_risky = ".dsh/profiles/node_modules/other/skills/shared"
    entries = [
        _traversal_entry(home, agent_id="dsh", root_id="dsh_profiles", relative_path=clean_path),
        _traversal_entry(home, agent_id="dsh", root_id="dsh_profiles", relative_path=first_risky),
        _traversal_entry(home, agent_id="dsh", root_id="dsh_profiles", relative_path=second_risky),
    ]
    merged = _merge_entries(entries)

    assert len(merged) == 1
    assert [hit.entrypoint_path for hit in merged[0].hits] == [
        str(home / clean_path),
        str(home / first_risky),
        str(home / second_risky),
    ]

    findings = _traversal_findings(_traversal_report(home, merged))

    assert len(findings) == 1
    finding = findings[0]
    assert finding.severity is Severity.WARNING
    assert finding.rule_id == "doctor_traversal_hazard"
    assert finding.detail == "node_modules"
    assert "dsh's root 'dsh_profiles'" in finding.message
    assert finding.path == "~/.dsh/profiles/node_modules/pkg/skills/shared"


def test_traversal_two_affected_roots_get_one_warning_each(mock_home: Path) -> None:
    """Two affected roots for one agent keep separate warnings and paths."""
    home = mock_home.resolve()
    profiles_path = ".dsh/profiles/node_modules/pkg/skills/alpha"
    user_path = ".dsh/skills/node_modules/pkg/skills/beta"
    merged = _merge_entries(
        [
            _traversal_entry(
                home,
                agent_id="dsh",
                root_id="dsh_profiles",
                relative_path=profiles_path,
                target=".agents/skills/alpha",
                name="alpha",
            ),
            _traversal_entry(
                home,
                agent_id="dsh",
                root_id="dsh_user",
                relative_path=user_path,
                target=".agents/skills/beta",
                name="beta",
            ),
        ]
    )

    assert len(merged) == 2
    findings = _traversal_findings(_traversal_report(home, merged))

    assert len(findings) == 2
    by_path = {finding.path: finding for finding in findings}
    assert set(by_path) == {
        "~/.dsh/profiles/node_modules/pkg/skills/alpha",
        "~/.dsh/skills/node_modules/pkg/skills/beta",
    }
    profiles_finding = by_path["~/.dsh/profiles/node_modules/pkg/skills/alpha"]
    user_finding = by_path["~/.dsh/skills/node_modules/pkg/skills/beta"]
    assert "dsh's root 'dsh_profiles'" in profiles_finding.message
    assert "dsh's root 'dsh_user'" in user_finding.message
    assert all(f.severity is Severity.WARNING for f in findings)
    assert all(f.rule_id == "doctor_traversal_hazard" for f in findings)
    assert all(f.detail == "node_modules" for f in findings)


def test_traversal_lookalike_directory_is_not_a_hazard(mock_home: Path) -> None:
    """Only an exact ``node_modules`` path component counts."""
    home = mock_home.resolve()
    lookalike = _traversal_entry(
        home,
        agent_id="dsh",
        root_id="dsh_profiles",
        relative_path=".dsh/profiles/node_modules_backup/pkg/skills/shared",
    )
    merged = _merge_entries([lookalike])

    assert len(merged) == 1
    assert _traversal_findings(_traversal_report(home, merged)) == []


def _assert_mixed_alias_warning(
    findings: list[DoctorFinding],
    *,
    expected_alias: str,
    expected_path: str,
    forbidden_aliases: tuple[str, ...],
) -> None:
    assert len(findings) == 1
    finding = findings[0]
    assert finding.severity is Severity.WARNING
    assert finding.rule_id == "doctor_traversal_hazard"
    assert finding.detail == "node_modules"
    assert "dsh's root 'dsh_profiles'" in finding.message
    assert f"found '{expected_alias}'" in finding.message
    assert "claude" not in finding.message
    for alias in forbidden_aliases:
        assert f"'{alias}'" not in finding.message
    assert finding.path == expected_path


def test_traversal_mixed_alias_clean_first_uses_risky_hit_alias(mock_home: Path) -> None:
    """A merged entry named for Claude's clean folder must warn with DSH's alias."""
    home = mock_home.resolve()
    clean = _traversal_entry(
        home,
        agent_id="claude",
        root_id="claude_personal",
        relative_path=_CLEAN_CLAUDE_MIXED,
        name="personal",
    )
    risky = _traversal_entry(
        home,
        agent_id="dsh",
        root_id="dsh_profiles",
        relative_path=_RISKY_DSH_MIXED,
        name="bundled",
    )
    merged = _merge_entries([clean, risky])

    assert len(merged) == 1
    assert merged[0].name == "personal"
    _assert_mixed_alias_warning(
        _traversal_findings(_traversal_report(home, merged)),
        expected_alias="bundled",
        expected_path="~/.dsh/profiles/node_modules/pkg/skills/bundled",
        forbidden_aliases=("personal",),
    )


def test_traversal_mixed_alias_risky_first_uses_risky_hit_alias(mock_home: Path) -> None:
    """Reversing merged order keeps DSH's own alias on the warning."""
    home = mock_home.resolve()
    clean = _traversal_entry(
        home,
        agent_id="claude",
        root_id="claude_personal",
        relative_path=_CLEAN_CLAUDE_MIXED,
        name="personal",
    )
    risky = _traversal_entry(
        home,
        agent_id="dsh",
        root_id="dsh_profiles",
        relative_path=_RISKY_DSH_MIXED,
        name="bundled",
    )
    merged = _merge_entries([risky, clean])

    assert len(merged) == 1
    assert merged[0].name == "bundled"
    _assert_mixed_alias_warning(
        _traversal_findings(_traversal_report(home, merged)),
        expected_alias="bundled",
        expected_path="~/.dsh/profiles/node_modules/pkg/skills/bundled",
        forbidden_aliases=("personal",),
    )


def test_traversal_mixed_file_alias_clean_first_uses_risky_stem(mock_home: Path) -> None:
    """A standalone file hit is named by its stem, not by Claude's merged name."""
    home = mock_home.resolve()
    clean = _traversal_entry(
        home,
        agent_id="claude",
        root_id="claude_personal",
        relative_path=".claude/skills/personal.md",
        name="personal",
        is_file=True,
    )
    risky = _traversal_entry(
        home,
        agent_id="dsh",
        root_id="dsh_profiles",
        relative_path=".dsh/profiles/node_modules/pkg/skills/bundled.md",
        name="bundled",
        is_file=True,
    )
    merged = _merge_entries([clean, risky])

    assert len(merged) == 1
    assert merged[0].name == "personal"
    _assert_mixed_alias_warning(
        _traversal_findings(_traversal_report(home, merged)),
        expected_alias="bundled",
        expected_path="~/.dsh/profiles/node_modules/pkg/skills/bundled.md",
        forbidden_aliases=("personal", "bundled.md"),
    )


def test_traversal_mixed_file_alias_risky_first_uses_risky_stem(mock_home: Path) -> None:
    """Reversing merged order keeps the risky file hit's stem on the warning."""
    home = mock_home.resolve()
    clean = _traversal_entry(
        home,
        agent_id="claude",
        root_id="claude_personal",
        relative_path=".claude/skills/personal.md",
        name="personal",
        is_file=True,
    )
    risky = _traversal_entry(
        home,
        agent_id="dsh",
        root_id="dsh_profiles",
        relative_path=".dsh/profiles/node_modules/pkg/skills/bundled.md",
        name="bundled",
        is_file=True,
    )
    merged = _merge_entries([risky, clean])

    assert len(merged) == 1
    assert merged[0].name == "bundled"
    _assert_mixed_alias_warning(
        _traversal_findings(_traversal_report(home, merged)),
        expected_alias="bundled",
        expected_path="~/.dsh/profiles/node_modules/pkg/skills/bundled.md",
        forbidden_aliases=("personal", "bundled.md"),
    )


def test_traversal_md_named_directory_alias_keeps_directory_name(mock_home: Path) -> None:
    """A directory named ``.md`` keeps its full directory name, not a file stem."""
    home = mock_home.resolve()
    clean = _traversal_entry(
        home,
        agent_id="claude",
        root_id="claude_personal",
        relative_path=".claude/skills/personal.md",
        name="personal.md",
        is_file=False,
    )
    risky = _traversal_entry(
        home,
        agent_id="dsh",
        root_id="dsh_profiles",
        relative_path=".dsh/profiles/node_modules/pkg/skills/bundled.md",
        name="bundled.md",
        is_file=False,
    )
    merged = _merge_entries([clean, risky])

    assert len(merged) == 1
    _assert_mixed_alias_warning(
        _traversal_findings(_traversal_report(home, merged)),
        expected_alias="bundled.md",
        expected_path="~/.dsh/profiles/node_modules/pkg/skills/bundled.md",
        forbidden_aliases=("personal.md", "bundled"),
    )


# --- Symlink farm and lockfile ----------------------------------------------


def test_farm_health_is_informational(mock_home: Path) -> None:
    build_scenario("symlink_farm_multi_agent", mock_home)
    home = mock_home.resolve()
    report = build_doctor_report(home, home)
    finding = _finding(report, "symlink_farm")
    assert finding.severity is Severity.INFO
    assert finding.rule_id == "doctor_symlink_farm"
    assert "shared through symlink farms" in finding.message
    # A farm is not a problem: the report is still healthy.
    assert report.healthy


def test_missing_lockfile_is_informational(mock_home: Path) -> None:
    home = mock_home.resolve()
    report = build_doctor_report(home, home)
    finding = _finding(report, "installer_lockfile")
    assert finding.severity is Severity.INFO
    assert finding.detail == "missing"
    assert finding.rule_id == "doctor_installer_lockfile"


def test_valid_lockfile_reports_its_size(mock_home: Path) -> None:
    home = mock_home.resolve()
    lock = home / ".agents" / ".skill-lock.json"
    lock.parent.mkdir(parents=True)
    lock.write_text('{"alpha": "1.0", "beta": "2.0"}\n', encoding="utf-8")
    report = build_doctor_report(home, home)
    finding = _finding(report, "installer_lockfile")
    assert finding.severity is Severity.INFO
    assert finding.detail == "ok"
    assert "2" in finding.message


def test_invalid_lockfile_is_a_warning(mock_home: Path) -> None:
    home = mock_home.resolve()
    lock = home / ".agents" / ".skill-lock.json"
    lock.parent.mkdir(parents=True)
    lock.write_text("{not json\n", encoding="utf-8")
    report = build_doctor_report(home, home)
    finding = _finding(report, "installer_lockfile")
    assert finding.severity is Severity.WARNING
    assert finding.detail == "not_json"
    assert not report.healthy


def test_non_utf8_lock_reports_invalid_json(mock_home: Path) -> None:
    home = mock_home.resolve()
    lock = home / ".agents" / ".skill-lock.json"
    lock.parent.mkdir(parents=True)
    lock.write_bytes(b"\xff\xfe\x00\x00not utf-8")
    data, error = read_json_guarded(lock)
    assert data is None
    assert error == ERR_NOT_JSON

    report = build_doctor_report(home, home)
    finding = _finding(report, "installer_lockfile")
    assert finding.severity is Severity.WARNING
    assert finding.detail == ERR_NOT_JSON
    assert not report.healthy


def test_doctor_json_reports_invalid_lockfile_when_decoder_hits_limits(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    lock = home / ".agents" / ".skill-lock.json"
    lock.parent.mkdir(parents=True)
    cases = (
        "[" * 12000 + "0" + "]" * 12000,
        # Below Python's default recursion limit: the explicit depth guard
        # must reject it on every Python version.
        "[" * 200 + "0" + "]" * 200,
        "[" * (MAX_JSON_DEPTH + 1) + "0" + "]" * (MAX_JSON_DEPTH + 1),
        '{"skills": ' + "9" * 5000 + "}",
        '{"skills": NaN}',
    )
    for body in cases:
        lock.write_text(body, encoding="utf-8")
        result = runner.invoke(
            app,
            ["doctor", "--json", "--sandbox", str(home), "--cwd", str(home)],
        )
        assert result.exit_code == 0, result.stderr
        payload = json.loads(result.stdout)
        lock_findings = [
            finding for finding in payload["findings"] if finding["code"] == "installer_lockfile"
        ]
        assert len(lock_findings) == 1
        assert lock_findings[0]["detail"] == "not_json"
        assert lock_findings[0]["severity"] == "warning"


# --- Report shape ------------------------------------------------------------


def test_findings_are_sorted_by_severity(mock_home: Path) -> None:
    build_scenario("malformed_frontmatter", mock_home)
    home = mock_home.resolve()
    lock = home / ".agents" / ".skill-lock.json"
    lock.parent.mkdir(parents=True)
    lock.write_text("{broken\n", encoding="utf-8")
    report = build_doctor_report(home, home)
    # The engine's own sort key, not a re-typed copy of its rank map.
    ranks = [doctor_module._severity_order(finding)[0] for finding in report.findings]
    assert ranks == sorted(ranks)
    # two malformed skills (error) + one broken lockfile (warning), nothing else
    assert report.counts_by_severity() == {"error": 2, "warning": 1, "info": 0}


def test_report_round_trips_and_is_deterministic(mock_home: Path) -> None:
    build_scenario("malformed_frontmatter", mock_home)
    home = mock_home.resolve()
    first = build_doctor_report(home, home)
    second = build_doctor_report(home, home)
    assert dumps(first.to_dict()) == dumps(second.to_dict())
    assert DoctorReport.from_dict(first.to_dict()) == first


def test_doctor_json_is_canonical(mock_home: Path) -> None:
    home = mock_home.resolve()
    text = dumps(build_doctor_report(home, home).to_dict())
    assert text == json.dumps(json.loads(text), sort_keys=True, indent=2)


def test_an_empty_home_still_reports(mock_home: Path) -> None:
    """An empty home is a clean bill of health, not an error."""
    home = mock_home.resolve()
    report = build_doctor_report(home, home)
    assert report.healthy
    assert all(finding.severity is Severity.INFO for finding in report.findings)


# --- Presentation boundary ---------------------------------------------------


def test_the_doctor_engine_imports_no_rich() -> None:
    """Computation stays pure; Rich is presentation only (AGENTS.md rule 4)."""
    source = Path(doctor_module.__file__).read_text(encoding="utf-8")
    imported: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
    assert [name for name in imported if name.split(".")[0] == "rich"] == []


def test_the_doctor_engine_passes_the_read_only_syntax_tree_guard() -> None:
    """The existing TUI read-only visitor also covers the modified Doctor engine."""
    from tests.test_tui_read_only import ReadOnlyASTVisitor

    source_path = Path(doctor_module.__file__)
    visitor = ReadOnlyASTVisitor(source_path)
    visitor.visit(ast.parse(source_path.read_text(encoding="utf-8"), filename=str(source_path)))
    assert visitor.violations == []


def test_doctor_reports_home_relative_paths(mock_home: Path) -> None:
    """Findings collapse the effective home to ``~`` for display."""
    home = mock_home.resolve()
    link = home / ".claude" / "skills" / "ghost"
    link.parent.mkdir(parents=True)
    symlink(home / "nowhere", link)
    report = build_doctor_report(home, home)
    finding = _finding(report, "dangling_symlink")
    assert finding.path.startswith("~/")
    assert str(home) not in finding.path


# ---------------------------------------------------------------------------
# C2 Doctor Tests: wrapper inputs and registry evidence definitions (§21.3)
# ---------------------------------------------------------------------------


def test_doctor_wrapper_inputs_matrix_and_index_reuse(mock_home: Path, tmp_path: Path) -> None:
    """Exercise three distinct paths, index-only, registry-only, both, and complete dumps."""
    from unittest.mock import patch

    from skill_lens.core.discovery import discover
    from skill_lens.core.doctor import build_doctor_report, run_doctor
    from skill_lens.models import dumps
    from skill_lens.registry.loader import load_registry

    index_home = (mock_home / "doctor_index_home").resolve()
    index_home.mkdir()
    build_scenario("malformed_frontmatter", index_home)

    index_cwd = (tmp_path / "doctor_index_cwd").resolve()
    index_cwd.mkdir()

    wrapper_cwd = (tmp_path / "doctor_wrapper_cwd").resolve()
    wrapper_cwd.mkdir()

    registry = load_registry()
    index = discover(index_home, index_cwd, registry)

    # Prove the three paths are genuinely distinct
    assert str(index_home) != str(index_cwd)
    assert str(index_cwd) != str(wrapper_cwd)
    assert str(index_home) != str(wrapper_cwd)

    expected_rep = build_doctor_report(index_home, index_cwd, index=index, registry=registry)
    expected_dict = expected_rep.to_dict()
    expected_dumps = dumps(expected_dict)

    # 1. Both supplied with differing wrapper cwd: no live discovery, reuses index home/cwd
    with patch(
        "skill_lens.core.doctor.live_discovery",
        side_effect=AssertionError("live_discovery must not be called when index is provided"),
    ):
        rep_both = run_doctor(cwd=wrapper_cwd, index=index, registry=registry)
        assert rep_both.home == str(index_home)
        assert rep_both.cwd == str(index_cwd)
        assert rep_both.to_dict() == expected_dict
        assert dumps(rep_both.to_dict()) == expected_dumps

    # 2. Index only with differing wrapper cwd: reuses index home and cwd without discovery
    with patch(
        "skill_lens.core.doctor.live_discovery",
        side_effect=AssertionError("live_discovery must not be called when index is provided"),
    ):
        rep_idx = run_doctor(cwd=wrapper_cwd, index=index)
        assert rep_idx.home == str(index_home)
        assert rep_idx.cwd == str(index_cwd)
        assert rep_idx.to_dict() == expected_dict
        assert dumps(rep_idx.to_dict()) == expected_dumps

    # 3. Neither (live default) and registry only parity
    live_expected = run_doctor(cwd=index_home).to_dict()
    live_dumps = dumps(live_expected)
    assert run_doctor(cwd=index_home).to_dict() == live_expected
    assert dumps(run_doctor(cwd=index_home).to_dict()) == live_dumps
    assert run_doctor(cwd=index_home, registry=registry).to_dict() == live_expected
    assert dumps(run_doctor(cwd=index_home, registry=registry).to_dict()) == live_dumps


def test_doctor_wrapper_evidence_wiring_with_inferred_agent(mock_home: Path) -> None:
    """run_doctor forwards supplied registry to build_doctor_report and evidence findings."""
    from unittest.mock import patch

    from skill_lens.core.doctor import run_doctor
    from skill_lens.models.enums import Evidence, Severity
    from skill_lens.registry.loader import AgentDefinition

    guessed = AgentDefinition(
        id="inferred_agent",
        name="Inferred Agent",
        identity_source="directory_name",
        collision_policy="Inferred",
        policy_evidence=Evidence.INFERRED,
        coexist_policy="shadow",
        walk_boundary="git_worktree_root",
        unsearched_rule_id="r1",
    )

    with patch(
        "skill_lens.registry.loader.list_agents",
        side_effect=AssertionError("list_agents must not be called when registry is supplied"),
    ):
        rep = run_doctor(cwd=mock_home, registry={"inferred_agent": guessed})
        assert rep.home == str(mock_home)
        assert rep.cwd == str(mock_home)
        uncited = [f for f in rep.findings if f.code == "registry_uncited_agent"]
        assert len(uncited) == 1
        finding = uncited[0]
        assert finding.code == "registry_uncited_agent"
        assert finding.severity is Severity.INFO
        assert finding.rule_id == "doctor_registry_evidence"
        assert finding.evidence is Evidence.INFERRED
        assert (
            finding.message
            == "Skill Lens cannot cite primary documentation for 1 agent(s): inferred_agent. "
            "Their precedence is inferred, so treat resolution for them as an informed guess."
        )


def test_doctor_empty_registry_produces_no_skill_findings(mock_home: Path, tmp_path: Path) -> None:
    """Empty registry {} yields no skill findings; ban discovery.load_registry."""
    from unittest.mock import patch

    from skill_lens.core.doctor import run_doctor

    # Put a malformed skill and large budget skill on disk
    malformed_dir = mock_home / ".claude" / "skills" / "malformed"
    write_text(malformed_dir / "SKILL.md", "---\nname: [unclosed\n---\n")
    big_dir = mock_home / ".codex" / "skills" / "big"
    # Codex context budget checks description length (> 8000 chars), not markdown body
    write_text(big_dir / "SKILL.md", "---\nname: big\ndescription: " + "x" * 8500 + "\n---\n")

    home = mock_home.resolve()

    # Prove normal registry yields both the budget finding and malformed finding
    normal_rep = run_doctor(cwd=home)
    finding_codes = {f.code for f in normal_rep.findings}
    assert "malformed_frontmatter" in finding_codes
    assert "codex_context_budget" in finding_codes

    with patch(
        "skill_lens.core.discovery.load_registry",
        side_effect=AssertionError(
            "discovery.load_registry must not be called when registry is supplied"
        ),
    ):
        rep = run_doctor(cwd=home, registry={})
        # Empty registry means discovery found zero skills, so no skill findings
        skill_codes = {
            "dangling_symlink",
            "symlink_cycle",
            "malformed_frontmatter",
            "missing_description",
            "codex_context_budget",
            "traversal_outside_root",
            "unreadable_skill",
        }
        assert not any(f.code in skill_codes for f in rep.findings)


def test_doctor_evidence_definitions_bypass_list_agents() -> None:
    """Supplied dict/iterable bypasses list_agents(); inferred agent reports info."""
    from unittest.mock import patch

    from skill_lens.core.doctor import _registry_evidence_findings
    from skill_lens.models.enums import Evidence, Severity
    from skill_lens.registry.loader import AgentDefinition

    guessed = AgentDefinition(
        id="inferred_agent",
        name="Inferred Agent",
        identity_source="directory_name",
        collision_policy="Inferred",
        policy_evidence=Evidence.INFERRED,
        coexist_policy="shadow",
        walk_boundary="git_worktree_root",
        unsearched_rule_id="r1",
    )

    with patch(
        "skill_lens.registry.loader.list_agents",
        side_effect=AssertionError("list_agents must not be called when registry is supplied"),
    ):
        # Empty dict -> no findings, list_agents not called
        assert _registry_evidence_findings({}) == []
        # Empty list/iterable -> no findings, list_agents not called
        assert _registry_evidence_findings([]) == []
        assert _registry_evidence_findings(()) == []
        # Supplied dict with inferred agent -> finding produced
        findings_dict = _registry_evidence_findings({"inferred_agent": guessed})
        assert len(findings_dict) == 1
        assert findings_dict[0].code == "registry_uncited_agent"
        assert findings_dict[0].severity is Severity.INFO
        # Supplied iterable with inferred agent -> finding produced
        findings_list = _registry_evidence_findings([guessed])
        assert len(findings_list) == 1
        assert findings_list[0].code == "registry_uncited_agent"


def test_live_discovery_cancelled(mock_home: Path) -> None:
    """live_discovery forwards cancelled predicate and raises CaptureCancelled."""
    import pytest

    with pytest.raises(CaptureCancelled):
        live_discovery(cwd=mock_home, cancelled=lambda: True)
