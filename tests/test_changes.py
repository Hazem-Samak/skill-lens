"""Tests for ``skill-lens changes --against`` (issue #13)."""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console
from typer.testing import CliRunner

import skill_lens.core.changes as changes_module
import skill_lens.core.discovery as discovery_module
from skill_lens.cli import app
from skill_lens.core.changes import (
    BaselineReportError,
    build_changes_report,
    load_baseline_report,
    run_changes,
)
from skill_lens.core.report import build_report
from skill_lens.models.changes import ChangesReport, CopyPresence
from skill_lens.models.doctor import DoctorFinding, DoctorReport
from skill_lens.models.enums import Evidence, Severity
from skill_lens.models.report import ReportModel
from skill_lens.render import render_changes
from tests.fixtures.builders import make_skill, relative_symlink, write_skill
from tests.fixtures.oshelpers import deny_read, posix_text, remove_link, restore_read
from tests.fixtures.plain_runner import PlainRunner

runner = PlainRunner()

BASELINE_AT = datetime(2026, 11, 19, 14, 20, tzinfo=UTC)
CURRENT_AT = datetime(2026, 11, 26, 9, 0, tzinfo=UTC)
PLATFORM = "TestPlatform-1.0"
GOLDEN_DIR = Path(__file__).parent / "fixtures" / "golden" / "changes"
raw_runner = CliRunner()


def _normalized_snapshot(text: str) -> str:
    lines = [line.rstrip() for line in text.splitlines()]
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines) + "\n"


def _rel(value: object, home: Path) -> object:
    if isinstance(value, str):
        for root in (str(home), str(home.resolve())):
            if value == root:
                return "."
            prefix = root + os.sep
            if value.startswith(prefix):
                return Path(value).relative_to(root).as_posix()
    return value


def _normalize(value: object, home: Path) -> object:
    if isinstance(value, dict):
        return {key: _normalize(item, home) for key, item in value.items()}
    if isinstance(value, list):
        return [_normalize(item, home) for item in value]
    if isinstance(value, str):
        return _rel(value, home)
    return value


def _build_baseline(home: Path) -> Path:
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    make_skill(home / ".claude" / "skills" / "stable", "stable", "Stable.")
    make_skill(home / ".claude" / "skills" / "removed", "removed", "Will disappear.")
    make_skill(
        home / ".claude" / "skills" / "edited",
        "edited",
        "Edited.",
        body="old body\n",
    )
    write_skill(
        home / ".claude" / "skills" / "fixed-broken",
        "---\nname: fixed-broken\n---\n# missing description\n",
    )
    make_skill(home / ".agents" / "skills" / "coverage", "coverage", "Coverage.")
    make_skill(project / ".claude" / "skills" / "dup", "dup", "Project duplicate.")
    return project


def _mutate_to_current(home: Path, project: Path) -> None:
    shutil.rmtree(home / ".claude" / "skills" / "removed")
    make_skill(
        home / ".claude" / "skills" / "edited",
        "edited",
        "Edited.",
        body="new body\n",
    )
    make_skill(
        home / ".claude" / "skills" / "fixed-broken",
        "fixed-broken",
        "Now valid.",
    )
    make_skill(home / ".claude" / "skills" / "added", "added", "New skill.")
    write_skill(
        home / ".claude" / "skills" / "new-broken",
        "---\nname: new-broken\n---\n# missing description\n",
    )
    relative_symlink(
        home / ".agents" / "skills" / "coverage",
        home / ".claude" / "skills" / "coverage",
    )
    make_skill(home / ".claude" / "skills" / "dup", "dup", "Personal duplicate.")
    assert project.exists()


def _fixed_report(
    home: Path, project: Path, when: datetime, *, compare: bool = False
) -> ReportModel:
    return build_report(
        home,
        project,
        compare_agents=("claude", "codex") if compare else None,
        generated_at=when,
        platform_text=PLATFORM,
    )


def test_changes_golden_all_groups_and_frozen_round_trip(
    mock_home: Path, update_goldens: bool
) -> None:
    home = mock_home.resolve()
    project = _build_baseline(home)
    baseline = _fixed_report(home, project, BASELINE_AT)
    _mutate_to_current(home, project)
    current = _fixed_report(home, project, CURRENT_AT)
    report = build_changes_report(baseline, current)
    assert [item.name for item in report.added] == ["added", "dup", "new-broken"]
    assert [item.name for item in report.removed] == ["removed"]
    assert {item.name for item in report.changed} == {"fixed-broken", "edited"}
    assert {item.code for item in report.newly_broken} == {
        "malformed_frontmatter",
        "symlink_farm",
    }
    assert {item.code for item in report.fixed} == {"malformed_frontmatter"}
    assert [
        (item.name, item.gained_agents, item.lost_agents) for item in report.agent_coverage
    ] == [("coverage", ("claude",), ())]
    assert report.unverified == ()
    assert report.warnings == ()
    assert report.baseline.generated_at == "2026-11-19T14:20:00+00:00"
    assert report.current.generated_at == "2026-11-26T09:00:00+00:00"
    assert ChangesReport.from_dict(report.to_dict()) == report

    normalized = _normalize(report.to_dict(), home)
    path = GOLDEN_DIR / "changes_farm.json"
    if update_goldens:
        GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(normalized, sort_keys=True, indent=2), encoding="utf-8")
    assert path.exists(), "run --update-goldens after reviewing the changes JSON"
    text = path.read_text(encoding="utf-8")
    expected = json.loads(text)
    assert normalized == expected
    assert text == json.dumps(expected, sort_keys=True, indent=2)
    assert str(home) not in text
    assert "compare" not in expected


def test_changes_moves_count_as_removed_plus_added(mock_home: Path) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    source = home / ".claude" / "skills" / "moving"
    make_skill(source, "moving", "Moving skill.")
    baseline = _fixed_report(home, project, BASELINE_AT)
    target = home / ".claude" / "skills" / "renamed"
    target.parent.mkdir(parents=True, exist_ok=True)
    source.rename(target)
    current = _fixed_report(home, project, CURRENT_AT)
    report = build_changes_report(baseline, current)
    assert [item.name for item in report.removed] == ["moving"]
    assert [item.name for item in report.added] == ["renamed"]
    assert report.changed == ()
    assert report.agent_coverage == ()


def test_changes_missing_hashes_and_incomplete_traversal_are_unverified(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    make_skill(home / ".claude" / "skills" / "stable", "stable", "Stable.")
    baseline = _fixed_report(home, project, BASELINE_AT)
    current = _fixed_report(home, project, CURRENT_AT)
    payload = baseline.to_dict()
    payload["scan"]["skills"][0]["content_hash"] = None
    missing_hash = ReportModel.from_dict(payload)
    report = build_changes_report(missing_hash, current)
    assert report.changed == ()
    assert len(report.unverified) == 1
    assert "missing from the saved report" in report.unverified[0].reason

    payload = baseline.to_dict()
    payload["scan"]["skills"][0]["traversal_complete"] = False
    incomplete = ReportModel.from_dict(payload)
    report = build_changes_report(incomplete, current)
    assert report.changed == ()
    assert len(report.unverified) == 1
    assert "Traversal was incomplete in the saved report" in report.unverified[0].reason

    # Both sides missing a hash is unverified, not a proven edit.
    payload_both = current.to_dict()
    payload_both["scan"]["skills"][0]["content_hash"] = None
    baseline_both = ReportModel.from_dict(payload_both)
    current_both = ReportModel.from_dict(payload_both)
    both = build_changes_report(baseline_both, current_both)
    assert both.changed == ()
    assert "both reports" in both.unverified[0].reason


def test_changes_detects_real_agent_gain_and_loss_for_common_copy(mock_home: Path) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    make_skill(home / ".agents" / "skills" / "shared", "shared", "Shared.")
    make_skill(home / ".claude" / "skills" / "shared", "shared", "Claude copy.")
    baseline = _fixed_report(home, project, BASELINE_AT)
    claude_copy = home / ".claude" / "skills" / "shared"
    shutil.rmtree(claude_copy)
    relative_symlink(home / ".agents" / "skills" / "shared", claude_copy)
    current = _fixed_report(home, project, CURRENT_AT)
    report = build_changes_report(baseline, current)
    # The Claude path now resolves to the shared copy: one copy gained Claude.
    coverage = {item.canonical_path: item for item in report.agent_coverage}
    shared = coverage[str((home / ".agents" / "skills" / "shared").resolve())]
    assert shared.gained_agents == ("claude",)
    assert shared.lost_agents == ()


def test_changes_doctor_identity_ignores_prose_order_and_hints_but_counts_duplicates(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    make_skill(home / ".claude" / "skills" / "base", "base", "Base.")
    base_report = _fixed_report(home, project, BASELINE_AT)
    finding = DoctorFinding(
        code="demo_finding",
        severity=Severity.WARNING,
        message="old prose",
        rule_id="demo_rule",
        evidence=Evidence.EMPIRICAL,
        path="~/x",
        detail="old detail",
        suggestion="old hint",
    )
    baseline = replace(
        base_report,
        doctor=DoctorReport(
            home=base_report.doctor.home,
            cwd=base_report.doctor.cwd,
            findings=(finding, finding),
        ),
    )
    changed_prose = replace(
        finding,
        message="new prose ignored",
        detail="new detail ignored",
        suggestion=None,
    )
    current = replace(
        base_report,
        doctor=DoctorReport(
            home=base_report.doctor.home,
            cwd=base_report.doctor.cwd,
            findings=(changed_prose,),
        ),
    )
    report = build_changes_report(baseline, current)
    assert [item.code for item in report.fixed] == ["demo_finding"]
    assert report.newly_broken == ()
    assert report.fixed[0].message == "old prose"

    severity_changed = replace(changed_prose, severity=Severity.ERROR)
    current_sev = replace(
        base_report,
        doctor=DoctorReport(
            home=base_report.doctor.home,
            cwd=base_report.doctor.cwd,
            findings=(severity_changed, changed_prose),
        ),
    )
    report = build_changes_report(baseline, current_sev)
    # Same severity key existed before; changing prose is ignored. The extra
    # warning count is still one fixed, and no new warning appears.
    assert [item.code for item in report.fixed] == ["demo_finding"]
    assert [item.code for item in report.newly_broken] == ["demo_finding"]
    assert report.newly_broken[0].severity == "error"


def test_changes_warnings_cover_version_home_and_platform(mock_home: Path) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    make_skill(home / ".claude" / "skills" / "stable", "stable", "Stable.")
    baseline = _fixed_report(home, project, BASELINE_AT)
    changed_meta = replace(
        baseline,
        meta=replace(
            baseline.meta,
            skill_lens_version="0.0.1",
            platform="OtherPlatform",
        ),
    )
    payload = changed_meta.to_dict()
    payload["scan"]["home"] = "/different/home"
    other_home = ReportModel.from_dict(payload)
    current = _fixed_report(home, project, CURRENT_AT)
    report = build_changes_report(other_home, current)
    assert len(report.warnings) == 3
    assert "0.0.1" in report.warnings[0]
    assert "OtherPlatform" in report.warnings[1]
    assert "/different/home" in report.warnings[2]


def test_changes_accepts_earlier_reports_without_new_scan_fields_and_with_or_without_compare(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    make_skill(home / ".claude" / "skills" / "stable", "stable", "Stable.")
    model = _fixed_report(home, project, BASELINE_AT, compare=True)
    payload = model.to_dict()
    # Earlier reports predate optional runnable_files/declarations and may omit compare.
    for row in payload["scan"]["skills"]:
        row.pop("runnable_files", None)
        row.pop("declarations", None)
    payload.pop("compare", None)
    baseline = ReportModel.from_dict(payload)
    assert baseline.compare is None
    report = build_changes_report(baseline, _fixed_report(home, project, CURRENT_AT))
    assert report.has_differences is False

    payload_with_compare = model.to_dict()
    for row in payload_with_compare["scan"]["skills"]:
        row.pop("runnable_files", None)
        row.pop("declarations", None)
    with_compare = ReportModel.from_dict(payload_with_compare)
    assert with_compare.compare is not None
    assert build_changes_report(with_compare, model).has_differences is False


def test_changes_load_baseline_errors_are_clean_before_discovery(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    make_skill(home / ".claude" / "skills" / "stable", "stable", "Stable.")
    ensure = _fixed_report(home, project, BASELINE_AT)
    valid_payload = ensure.to_dict()
    cases: list[tuple[Path, str]] = []

    missing = home / "missing.json"
    cases.append((missing, "does not exist"))

    directory = home / "directory"
    directory.mkdir()
    cases.append((directory, "not a regular file"))

    non_utf8 = home / "bad-utf8.json"
    non_utf8.write_bytes(b"\xff\xfe\x00")
    cases.append((non_utf8, "not valid UTF-8"))

    malformed = home / "malformed.json"
    malformed.write_text("{not json", encoding="utf-8")
    cases.append((malformed, "not valid JSON"))

    nested_value: Any = "leaf"
    for _ in range(80):
        nested_value = {"x": nested_value}
    nested = home / "nested.json"
    nested.write_text(json.dumps(nested_value), encoding="utf-8")
    cases.append((nested, "nested too deeply"))

    deeply_nested = home / "deeply-nested.json"
    deeply_nested.write_text("[" * 12000 + "0" + "]" * 12000, encoding="utf-8")
    cases.append((deeply_nested, "nested too deeply"))

    for label, constant in (("nan", "NaN"), ("infinity", "Infinity"), ("negative", "-Infinity")):
        nonstandard = home / f"{label}.json"
        nonstandard.write_text(f'{{"extra": {constant}}}', encoding="utf-8")
        cases.append((nonstandard, "not valid JSON"))

    huge_int = home / "huge-int.json"
    huge_int.write_text('{"extra": ' + "9" * 5000 + "}", encoding="utf-8")
    cases.append((huge_int, "not valid JSON"))

    unrelated = home / "unrelated.json"
    unrelated.write_text('{"hello": "world"}', encoding="utf-8")
    cases.append((unrelated, "not a valid Skill Lens report"))

    for path, expected in cases:
        with pytest.raises(BaselineReportError, match=expected):
            load_baseline_report(path)

    # Nested type and identity failures are refused, not passed through.
    bad_payloads: list[dict[str, Any]] = []
    p = json.loads(json.dumps(valid_payload))
    p["scan"]["skills"] = "not a list"
    bad_payloads.append(p)
    p = json.loads(json.dumps(valid_payload))
    p["scan"]["skills"][0]["scope"] = "bogus"
    bad_payloads.append(p)
    p = json.loads(json.dumps(valid_payload))
    p["doctor"]["findings"] = [{"code": 1}]
    bad_payloads.append(p)
    p = json.loads(json.dumps(valid_payload))
    p["agents"][0]["roots"] = "many"
    bad_payloads.append(p)
    p = json.loads(json.dumps(valid_payload))
    p["scan"]["skills"].append(p["scan"]["skills"][0])
    bad_payloads.append(p)
    p = json.loads(json.dumps(valid_payload))
    p["compare"] = {"bad": True}
    bad_payloads.append(p)
    for index, bad in enumerate(bad_payloads):
        path = home / f"bad-{index}.json"
        path.write_text(json.dumps(bad), encoding="utf-8")
        with pytest.raises(BaselineReportError):
            load_baseline_report(path)

    # Unknown extra fields are accepted and do not cause paths to be opened.
    extra = json.loads(json.dumps(valid_payload))
    extra["extra"] = {"future": True}
    extra["scan"]["skills"][0]["canonical_path"] = "/never/open/this/path"
    extra["scan"]["skills"][0]["future_field"] = "ignored"
    extra_path = home / "extra.json"
    extra_path.write_text(json.dumps(extra), encoding="utf-8")
    loaded = load_baseline_report(extra_path)
    assert loaded.scan["skills"][0]["future_field"] == "ignored"

    def forbidden(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("discovery must not run when the baseline is invalid")

    monkeypatch.setattr(changes_module, "run_report", forbidden)
    with pytest.raises(BaselineReportError):
        run_changes(malformed, cwd=project)


def test_changes_baseline_depth_limit_counts_containers_only_on_valid_report(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    make_skill(home / ".claude" / "skills" / "stable", "stable", "Stable.")
    payload = _fixed_report(home, project, BASELINE_AT).to_dict()

    def nested_payload(levels: int, leaf: Any) -> dict[str, Any]:
        nested: Any = leaf
        for _ in range(levels):
            nested = [nested]
        data = json.loads(json.dumps(payload))
        data["future_nested"] = nested
        return data

    allowed = home / "depth-64.json"
    allowed.write_text(json.dumps(nested_payload(63, 1)), encoding="utf-8")
    loaded = load_baseline_report(allowed)
    assert loaded.scan == payload["scan"]
    result = runner.invoke(
        app,
        [
            "changes",
            "--against",
            str(allowed),
            "--sandbox",
            str(home),
            "--cwd",
            str(project),
            "--json",
        ],
    )
    assert result.exit_code == 0, result.stderr

    allowed_empty = home / "depth-64-empty.json"
    allowed_empty.write_text(json.dumps(nested_payload(62, [])), encoding="utf-8")
    assert load_baseline_report(allowed_empty).scan == payload["scan"]

    rejected = home / "depth-65.json"
    rejected.write_text(json.dumps(nested_payload(64, 1)), encoding="utf-8")
    result = runner.invoke(
        app,
        [
            "changes",
            "--against",
            str(rejected),
            "--sandbox",
            str(home),
            "--cwd",
            str(project),
            "--json",
        ],
    )
    assert result.exit_code == 2
    assert result.stdout == ""
    assert "nested too deeply" in result.stderr

    rejected_empty = home / "depth-65-empty.json"
    rejected_empty.write_text(json.dumps(nested_payload(63, [])), encoding="utf-8")
    with pytest.raises(BaselineReportError, match="nested too deeply"):
        load_baseline_report(rejected_empty)


def test_changes_unreadable_baseline_reports_permission_error(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    model = _fixed_report(home, project, BASELINE_AT)
    path = home / "report.json"
    path.write_text(json.dumps(model.to_dict()), encoding="utf-8")
    deny_read(path)
    try:
        with pytest.raises(BaselineReportError, match="cannot be read|permission"):
            load_baseline_report(path)
    finally:
        restore_read(path, 0o644)


def test_changes_text_snapshot_separates_informational_findings_from_damage(
    mock_home: Path, update_snapshots: bool
) -> None:
    home = mock_home.resolve()
    project = _build_baseline(home)
    baseline = _fixed_report(home, project, BASELINE_AT)
    _mutate_to_current(home, project)
    current = _fixed_report(home, project, CURRENT_AT)
    report = build_changes_report(baseline, current)
    console = Console(
        record=True,
        width=100,
        no_color=True,
        force_terminal=False,
        highlight=False,
    )
    render_changes(report, console)
    rendered = _normalized_snapshot(console.export_text())
    path = Path(__file__).parent / "fixtures" / "snapshots" / "changes_farm.txt"
    if update_snapshots:
        path.write_text(rendered, encoding="utf-8")
    assert path.exists(), "run --update-snapshots after reviewing the changes text"
    assert rendered == path.read_text(encoding="utf-8")
    assert str(home) not in rendered
    assert "Newly broken (1)" in rendered
    assert "New informational findings (1)" in rendered
    assert "Newly broken (2)" not in rendered


def test_changes_renderer_is_safe_text_and_warnings_precede_results() -> None:
    baseline = changes_module.ChangesSnapshot(
        "2026-11-19T14:20:00+00:00",
        "0.3.0",
        "Linux",
        "/tmp/home",
    )
    current = replace(baseline, generated_at="2026-11-26T09:00:00+00:00", skill_lens_version="9.9")
    report = ChangesReport(
        baseline=baseline,
        current=current,
        warnings=("Saved report was written by Skill Lens 0.3.0; :100: [bold]",),
        added=(
            CopyPresence(
                name="unsafe",
                scope="user",
                canonical_path="/tmp/home/.claude/skills/:100: [bold]\x1b[31m",
                agents=("claude",),
                content_hash="sha256:x",
                parse_status="valid",
            ),
        ),
    )
    console = Console(
        record=True,
        width=100,
        no_color=True,
        force_terminal=False,
        highlight=False,
    )
    render_changes(report, console)
    text = console.export_text()
    assert "\x1b" not in text
    assert ":100:" in text
    assert text.index("Warning:") < text.index("Added (1)")
    assert "contents differ" not in text


def test_changes_renderer_never_resolves_paths_named_in_the_report(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    report_path = str(home / ".agents" / "skills" / "inside")
    outside = "/outside/report-target"
    baseline = changes_module.ChangesSnapshot(
        "2026-11-19T14:20:00+00:00", "0.3.0", "Linux", str(home)
    )
    current = replace(baseline, generated_at="2026-11-26T09:00:00+00:00")
    report = ChangesReport(
        baseline=baseline,
        current=current,
        added=(
            CopyPresence(
                name="outside",
                scope="user",
                canonical_path=outside,
                agents=("claude",),
                content_hash="sha256:x",
                parse_status="valid",
            ),
            CopyPresence(
                name="inside",
                scope="user",
                canonical_path=report_path,
                agents=("claude",),
                content_hash="sha256:y",
                parse_status="valid",
            ),
        ),
    )
    original_resolve = Path.resolve

    def guard(self: Path, *args: Any, **kwargs: Any) -> Any:
        if str(self).startswith("/outside"):
            raise AssertionError("renderer resolved a path named inside the report")
        return original_resolve(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", guard)
    console = Console(
        record=True,
        width=100,
        no_color=True,
        force_terminal=False,
        highlight=False,
    )
    render_changes(report, console)
    text = console.export_text()
    assert outside in text
    assert "~/.agents/skills/inside" in text


def test_changes_cli_unchanged_fresh_baseline_is_quiet_and_exits_zero(mock_home: Path) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    make_skill(home / ".claude" / "skills" / "stable", "stable", "Stable.")
    baseline = build_report(home, project)
    saved = home / "saved.json"
    saved.write_text(json.dumps(baseline.to_dict()), encoding="utf-8")

    json_result = runner.invoke(
        app,
        [
            "changes",
            "--against",
            str(saved),
            "--sandbox",
            str(home),
            "--cwd",
            str(project),
            "--json",
        ],
    )
    assert json_result.exit_code == 0, json_result.stderr
    payload = json.loads(json_result.stdout)
    assert payload["added"] == []
    assert payload["removed"] == []
    assert payload["changed"] == []
    assert payload["newly_broken"] == []
    assert payload["fixed"] == []
    assert payload["agent_coverage"] == []
    assert payload["unverified"] == []
    assert payload["warnings"] == []

    text_result = runner.invoke(
        app,
        ["changes", "--against", str(saved), "--sandbox", str(home), "--cwd", str(project)],
    )
    assert text_result.exit_code == 0, text_result.stderr
    assert "No differences compared with the saved report." in text_result.stdout
    assert text_result.stderr == ""


def test_changes_cli_reports_all_groups_and_always_exits_zero(mock_home: Path) -> None:
    home = mock_home.resolve()
    project = _build_baseline(home)
    saved = home / "saved.json"
    saved.write_text(json.dumps(build_report(home, project).to_dict()), encoding="utf-8")
    _mutate_to_current(home, project)
    result = runner.invoke(
        app,
        [
            "changes",
            "--against",
            str(saved),
            "--sandbox",
            str(home),
            "--cwd",
            str(project),
            "--json",
        ],
    )
    assert result.exit_code == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["added"] and payload["removed"] and payload["changed"]
    assert payload["newly_broken"] and payload["fixed"] and payload["agent_coverage"]
    assert payload["warnings"] == []
    # No fail-on option belongs to this informational command.
    refused = runner.invoke(
        app,
        [
            "changes",
            "--against",
            str(saved),
            "--sandbox",
            str(home),
            "--fail-on",
            "error",
        ],
    )
    assert refused.exit_code == 2
    assert refused.stdout == ""


def test_changes_cli_invalid_baseline_exits_two_without_discovery(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    malformed = home / "bad.json"
    malformed.write_text("{bad", encoding="utf-8")

    def forbidden(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("discovery must not run for an invalid baseline")

    monkeypatch.setattr(changes_module, "run_report", forbidden)
    result = runner.invoke(
        app,
        [
            "changes",
            "--against",
            str(malformed),
            "--sandbox",
            str(home),
            "--cwd",
            str(home),
            "--json",
        ],
    )
    assert result.exit_code == 2
    assert result.stdout == ""
    assert "not valid JSON" in result.stderr


def test_changes_incomplete_current_root_suppresses_removed_coverage_and_fixed(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    claude_root = home / ".claude" / "skills"
    make_skill(claude_root / "deploy", "deploy", "Deploy.")
    write_skill(
        claude_root / "hidden-bad",
        "---\nname: hidden-bad\n---\n# missing description\n",
    )
    shared = home / ".agents" / "skills" / "shared"
    make_skill(shared, "shared", "Shared.")
    relative_symlink(shared, claude_root / "shared")
    grok_shared = home / ".agents" / "skills" / "grok-shared"
    make_skill(grok_shared, "grok-shared", "Grok shared.")
    grok_alias = home / ".grok" / "skills" / "grok-shared"
    relative_symlink(grok_shared, grok_alias)
    make_skill(home / ".codex" / "skills" / "gone", "gone", "Gone.")
    write_skill(
        home / ".codex" / "skills" / "bad-fixed",
        "---\nname: bad-fixed\n---\n# missing description\n",
    )
    baseline = build_report(home, project, generated_at=BASELINE_AT, platform_text=PLATFORM)
    saved = home / "saved.json"
    saved.write_text(json.dumps(baseline.to_dict()), encoding="utf-8")

    shutil.rmtree(home / ".codex" / "skills" / "gone")
    remove_link(grok_alias)
    make_skill(home / ".codex" / "skills" / "bad-fixed", "bad-fixed", "Fixed.")
    make_skill(home / ".codex" / "skills" / "added", "added", "Added.")
    original_listdir = discovery_module.os.listdir

    def denied_listdir(path: Path) -> list[str]:
        if path == claude_root:
            raise PermissionError("injected root-list denial")
        return original_listdir(path)

    monkeypatch.setattr(discovery_module.os, "listdir", denied_listdir)
    report = run_changes(
        saved,
        cwd=project,
        generated_at=CURRENT_AT,
        platform_text=PLATFORM,
    )
    assert [item.name for item in report.removed] == ["gone"]
    assert [item.name for item in report.added] == ["added"]
    assert all("claude" not in item.lost_agents for item in report.agent_coverage)
    assert any(
        item.canonical_path == str(grok_shared.resolve()) and item.lost_agents == ("grok",)
        for item in report.agent_coverage
    )
    fixed = [(item.code, item.path or "") for item in report.fixed]
    assert not any("hidden-bad" in path for _code, path in fixed)
    assert any(code == "malformed_frontmatter" and "bad-fixed" in path for code, path in fixed)
    assert any(
        posix_text(item.canonical_path).endswith(".claude/skills/deploy")
        and "as removed" in item.reason
        for item in report.unverified
    )
    assert any(
        posix_text(item.canonical_path).endswith(".claude/skills/hidden-bad")
        and "as removed" in item.reason
        for item in report.unverified
    )
    assert any(
        posix_text(item.canonical_path).endswith(".claude/skills/hidden-bad")
        and "as fixed" in item.reason
        for item in report.unverified
    )
    assert any(
        item.canonical_path == str(shared.resolve())
        and "Lost coverage for agent 'claude'" in item.reason
        for item in report.unverified
    )


def test_changes_incomplete_root_hides_symlink_alias_and_its_findings_both_directions(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    claude_root = home / ".claude" / "skills"
    source = home / "source" / "deploy"
    write_skill(
        source,
        "---\nname: deploy\n---\n# missing description\n",
    )
    relative_symlink(source, claude_root / "deploy")
    make_skill(home / ".codex" / "skills" / "gone", "gone", "Gone.")
    baseline = build_report(home, project, generated_at=BASELINE_AT, platform_text=PLATFORM)
    baseline_row = next(
        row for row in baseline.scan["skills"] if row["canonical_path"] == str(source.resolve())
    )
    assert baseline_row["is_symlink"] is True
    canonical_source = str(source.resolve())
    baseline = replace(
        baseline,
        doctor=replace(
            baseline.doctor,
            findings=tuple(
                replace(finding, path=canonical_source)
                if finding.path is not None and "deploy" in finding.path
                else finding
                for finding in baseline.doctor.findings
            ),
        ),
    )
    assert any(
        finding.path == canonical_source
        for finding in baseline.doctor.findings
        if finding.code == "malformed_frontmatter"
    )
    saved = home / "saved.json"
    saved.write_text(json.dumps(baseline.to_dict()), encoding="utf-8")
    shutil.rmtree(home / ".codex" / "skills" / "gone")
    original_listdir = discovery_module.os.listdir

    def denied_listdir(path: Path) -> list[str]:
        if path == claude_root:
            raise PermissionError("injected root-list denial")
        return original_listdir(path)

    with monkeypatch.context() as patch:
        patch.setattr(discovery_module.os, "listdir", denied_listdir)
        report = run_changes(
            saved,
            cwd=project,
            generated_at=CURRENT_AT,
            platform_text=PLATFORM,
        )
    assert [item.name for item in report.removed] == ["gone"]
    assert any(
        item.canonical_path == str(source.resolve()) and "as removed" in item.reason
        for item in report.unverified
    )
    assert not any(item.path and "deploy" in item.path for item in report.fixed)
    assert any(
        item.canonical_path.endswith("deploy") and "as fixed" in item.reason
        for item in report.unverified
    )

    with monkeypatch.context() as patch:
        patch.setattr(discovery_module.os, "listdir", denied_listdir)
        denied_baseline = build_report(
            home, project, generated_at=BASELINE_AT, platform_text=PLATFORM
        )
    assert any(item["detail"] == "permission_denied" for item in denied_baseline.scan["unreadable"])
    denied_saved = home / "denied-saved.json"
    denied_saved.write_text(json.dumps(denied_baseline.to_dict()), encoding="utf-8")
    reversed_report = run_changes(
        denied_saved,
        cwd=project,
        generated_at=CURRENT_AT,
        platform_text=PLATFORM,
    )
    assert reversed_report.added == ()
    assert any(
        item.canonical_path == str(source.resolve()) and "as added" in item.reason
        for item in reversed_report.unverified
    )
    assert not any(item.path and "deploy" in item.path for item in reversed_report.newly_broken)
    assert any(
        item.canonical_path.endswith("deploy") and "as new" in item.reason
        for item in reversed_report.unverified
    )


def test_changes_incomplete_saved_root_suppresses_added_and_new_findings(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    claude_root = home / ".claude" / "skills"
    make_skill(claude_root / "deploy", "deploy", "Deploy.")
    write_skill(
        claude_root / "hidden-bad",
        "---\nname: hidden-bad\n---\n# missing description\n",
    )
    make_skill(home / ".codex" / "skills" / "gone", "gone", "Gone.")
    original_listdir = discovery_module.os.listdir

    def denied_listdir(path: Path) -> list[str]:
        if path == claude_root:
            raise PermissionError("injected root-list denial")
        return original_listdir(path)

    with monkeypatch.context() as patch:
        patch.setattr(discovery_module.os, "listdir", denied_listdir)
        baseline = build_report(home, project, generated_at=BASELINE_AT, platform_text=PLATFORM)
    assert any(item["detail"] == "permission_denied" for item in baseline.scan["unreadable"])
    saved = home / "saved.json"
    saved.write_text(json.dumps(baseline.to_dict()), encoding="utf-8")

    shutil.rmtree(home / ".codex" / "skills" / "gone")
    make_skill(home / ".codex" / "skills" / "added", "added", "Added.")
    write_skill(
        home / ".codex" / "skills" / "new-bad",
        "---\nname: new-bad\n---\n# missing description\n",
    )
    report = run_changes(
        saved,
        cwd=project,
        generated_at=CURRENT_AT,
        platform_text=PLATFORM,
    )
    assert [item.name for item in report.added] == ["added", "new-bad"]
    assert [item.name for item in report.removed] == ["gone"]
    assert any(
        posix_text(item.canonical_path).endswith(".claude/skills/deploy")
        and "as added" in item.reason
        for item in report.unverified
    )
    assert any(
        posix_text(item.canonical_path).endswith(".claude/skills/hidden-bad")
        and "as added" in item.reason
        for item in report.unverified
    )
    assert not any(item.path and "hidden-bad" in item.path for item in report.newly_broken)
    assert any(
        item.code == "malformed_frontmatter" and item.path and "new-bad" in item.path
        for item in report.newly_broken
    )
    assert any(
        posix_text(item.canonical_path).endswith(".claude/skills/hidden-bad")
        and "as new" in item.reason
        for item in report.unverified
    )


def test_changes_cli_text_sanitizes_saved_metadata_and_coverage_agents(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    make_skill(home / ".claude" / "skills" / "deploy", "deploy", "Deploy.")
    baseline = build_report(home, project, generated_at=BASELINE_AT, platform_text=PLATFORM)
    payload = baseline.to_dict()
    payload["meta"]["generated_at"] = "2026-11-19\nFORGED-DATE"
    payload["meta"]["skill_lens_version"] = "0.3.0\x1b[31mFORGED-VERSION"
    for row in payload["scan"]["skills"]:
        row["agents"] = ["evil\n  forged-agent"]
    saved = home / "saved.json"
    saved.write_text(json.dumps(payload), encoding="utf-8")

    result = raw_runner.invoke(
        app,
        [
            "changes",
            "--against",
            str(saved),
            "--sandbox",
            str(home),
            "--cwd",
            str(project),
        ],
    )
    assert result.exit_code == 0, result.stderr
    assert b"\x1b" not in result.stdout_bytes
    stdout = result.stdout_bytes.decode("utf-8")
    assert "2026-11-19?FORGED-DATE" in stdout
    assert "0.3.0?[31mFORGED-VERSION" in stdout
    assert "evil?  forged-agent" in stdout
    assert "\n  forged-agent" not in stdout


def test_changes_cli_rejects_nonstandard_json_and_decoder_limits_cleanly(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    cases = (
        ("nan", '{"extra": NaN}', "not valid JSON"),
        ("infinity", '{"extra": Infinity}', "not valid JSON"),
        ("negative", '{"extra": -Infinity}', "not valid JSON"),
        ("huge", '{"extra": ' + "9" * 5000 + "}", "not valid JSON"),
        ("deep", "[" * 12000 + "0" + "]" * 12000, "nested too deeply"),
    )
    for label, body, expected in cases:
        path = home / f"{label}.json"
        path.write_text(body, encoding="utf-8")
        result = runner.invoke(
            app,
            [
                "changes",
                "--against",
                str(path),
                "--sandbox",
                str(home),
                "--cwd",
                str(home),
                "--json",
            ],
        )
        assert result.exit_code == 2, (label, result.stderr)
        assert result.stdout == ""
        assert "Traceback" not in result.stderr
        assert expected in result.stderr


def test_changes_engine_imports_no_rich_and_uses_no_typer() -> None:
    source = Path(changes_module.__file__).read_text(encoding="utf-8")
    assert "import rich" not in source
    assert "from rich" not in source
    assert "typer" not in source
