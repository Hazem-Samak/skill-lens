"""Tests for advisory scan facts and Doctor findings (issue #15)."""

from __future__ import annotations

import ast
import json
import os
from pathlib import Path

from rich.console import Console

from skill_lens.core.advisory import (
    RECURSIVE_MARKER,
    SCRIPT_EXTENSIONS,
    extract_declarations,
    runnable_file_paths,
)
from skill_lens.core.doctor import build_doctor_report
from skill_lens.core.parser import parse_skill
from skill_lens.core.report import build_report
from skill_lens.core.scanner import build_scan_report
from skill_lens.models.enums import Evidence, Severity
from skill_lens.render import render_doctor
from tests.fixtures.builders import make_skill, write_skill
from tests.fixtures.oshelpers import deny_read, restore_read, running_as_root

ADVANCED_SKILL = """---
name: advanced
description: Has scripts and declarations.
license: MIT
compatibility: ">=1.0 <2.0"
metadata:
  owner: Team A
  nested:
    - one
    - 2
    - true
allowed-tools: "Bash(git:*) Read"
---
# Body
"""


def test_runnable_files_use_inventory_exclusions_extensions_and_execute_bits(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    skill = home / ".claude" / "skills" / "toolbox"
    write_skill(skill, ADVANCED_SKILL)
    for relative in (
        "scripts/deploy.sh",
        "scripts/rollback.py",
        "scripts/run.txt",
        "scripts/note.txt",
        "scripts/helper.rb",
        "scripts/client.js",
        "scripts/types.ts",
        "scripts/script.go",
        "scripts/exec.dat",
    ):
        path = skill / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("echo hi\n", encoding="utf-8")
    (skill / ".git" / "hooks").mkdir(parents=True)
    (skill / ".git" / "hooks" / "evil.sh").write_text("bad\n", encoding="utf-8")
    (skill / ".DS_Store").write_text("ignored\n", encoding="utf-8")
    (skill / "._apple.py").write_text("ignored\n", encoding="utf-8")
    (skill / "__pycache__").mkdir()
    (skill / "__pycache__" / "cached.py").write_text("not inventory\n", encoding="utf-8")
    if os.name != "nt" and not running_as_root():
        os.chmod(skill / "scripts" / "run.txt", 0o755)
        os.chmod(skill / "scripts" / "note.txt", 0o644)
        os.chmod(skill / "scripts" / "exec.dat", 0o755)
        expected_extra = {"scripts/run.txt", "scripts/exec.dat"}
    else:
        expected_extra = set()

    row = next(r for r in build_scan_report(home, home).skills if r.name == "toolbox")
    expected = {
        "__pycache__/cached.py",
        "scripts/client.js",
        "scripts/deploy.sh",
        "scripts/helper.rb",
        "scripts/rollback.py",
        "scripts/types.ts",
        *expected_extra,
    }
    assert set(row.runnable_files) == expected
    assert list(row.runnable_files) == sorted(row.runnable_files)
    assert row.to_dict()["runnable_files"] == list(row.runnable_files)
    assert row.declarations["license"] == "MIT"
    assert row.declarations["allowed-tools"] == "Bash(git:*) Read"
    assert row.declarations["metadata"] == {
        "owner": "Team A",
        "nested": ["one", 2, True],
    }
    assert row.declarations["compatibility"] == ">=1.0 <2.0"
    assert (skill / "scripts" / "script.go").name not in row.runnable_files
    assert all(
        path.endswith(".sh")
        or path.endswith(".py")
        or path.endswith(".rb")
        or path.endswith(".js")
        or path.endswith(".ts")
        or path in expected_extra
        for path in row.runnable_files
    )


def test_runnable_files_sorted_and_standalone_has_none(mock_home: Path) -> None:
    home = mock_home.resolve()
    skill = home / ".claude" / "skills" / "z-sort"
    make_skill(skill, "z-sort", "Sorting.")
    for relative in ("z.py", "a.sh", "nested/m.js", "b.rb", "c.ts"):
        path = skill / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x\n", encoding="utf-8")
    assert runnable_file_paths(skill) == (
        "a.sh",
        "b.rb",
        "c.ts",
        "nested/m.js",
        "z.py",
    )
    standalone = home / ".gemini" / "config" / "skills" / "one.md"
    write_skill(
        standalone.parent,
        "---\nname: one\ndescription: One.\n---\n",
        filename="one.md",
    )
    rows = {row.name: row for row in build_scan_report(home, home).skills}
    assert rows["one"].runnable_files == ()
    assert rows["one"].declarations == {
        "license": None,
        "compatibility": None,
        "metadata": None,
        "allowed-tools": None,
    }
    assert {".sh", ".py", ".js", ".ts", ".rb"}.issubset(SCRIPT_EXTENSIONS)


def test_incomplete_tree_keeps_signal_and_has_no_invented_runnable_files(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    if running_as_root():
        return
    skill = home / ".claude" / "skills" / "incomplete"
    make_skill(skill, "incomplete", "Incomplete.")
    blocked = skill / "nested"
    blocked.mkdir(parents=True)
    (blocked / "hidden.sh").write_text("x\n", encoding="utf-8")
    deny_read(blocked)
    try:
        row = next(r for r in build_scan_report(home, home).skills if r.name == "incomplete")
    finally:
        restore_read(blocked, 0o755)
    assert row.traversal_complete is False
    assert row.content_hash is None
    assert row.runnable_files == ()
    assert row.error_reason in {"denied", "io", "disappeared"}


def test_declarations_preserve_values_and_absent_fields(mock_home: Path) -> None:
    home = mock_home.resolve()
    make_skill(home / ".claude" / "skills" / "plain", "plain", "Plain.")
    assert extract_declarations({}) == {
        "license": None,
        "compatibility": None,
        "metadata": None,
        "allowed-tools": None,
    }
    declarations = extract_declarations(
        {
            "license": "MIT",
            "compatibility": ">=1.0",
            "metadata": {"k": [1, False, None]},
            "allowed-tools": "Bash(git:*) Read",
        }
    )
    assert declarations == {
        "license": "MIT",
        "compatibility": ">=1.0",
        "metadata": {"k": [1, False, None]},
        "allowed-tools": "Bash(git:*) Read",
    }


def test_declarations_recursive_alias_unusual_types_and_control_characters(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    recursive_skill = home / ".claude" / "skills" / "recursive"
    recursive_skill.mkdir(parents=True)
    (recursive_skill / "SKILL.md").write_text(
        "---\n"
        "name: recursive\n"
        "description: Recursive metadata.\n"
        "license: 2026-01-01\n"
        "compatibility: true\n"
        "metadata: &meta\n"
        "  self: *meta\n"
        "  value: 12\n"
        "allowed-tools:\n"
        "  - Bash\n"
        "  - Read\n"
        "---\n# Body\n",
        encoding="utf-8",
    )
    parsed = parse_skill(recursive_skill)
    assert parsed is not None
    # Both the full parse payload and the bounded declarations remain JSON-safe.
    json.dumps(parsed.to_dict())
    row = next(r for r in build_scan_report(home, home).skills if r.name == "recursive")
    assert row.declarations["license"] == "2026-01-01"
    assert row.declarations["compatibility"] is True
    assert row.declarations["allowed-tools"] == ["Bash", "Read"]
    metadata = row.declarations["metadata"]
    assert isinstance(metadata, dict)
    assert metadata["self"] == RECURSIVE_MARKER
    assert metadata["value"] == 12
    json.dumps(row.to_dict())

    control = home / ".claude" / "skills" / "control"
    control.mkdir(parents=True)
    (control / "SKILL.md").write_text(
        "---\n"
        "name: control\n"
        "description: Control text.\n"
        'allowed-tools: "Read\\x1b[31m Bash"\n'
        "---\n# Body\n",
        encoding="utf-8",
    )
    report = build_doctor_report(home, home)
    finding = next(
        f for f in report.findings if f.code == "declarations" and "control" in (f.path or "")
    )
    assert "\x1b" not in finding.message
    console = Console(record=True, width=120, no_color=True, force_terminal=False, highlight=False)
    render_doctor(report, console)
    assert "\x1b" not in console.export_text()
    # JSON keeps declared values; serialization escapes control characters.
    payload = json.dumps(report.to_dict())
    json.loads(payload)


def test_doctor_advisory_findings_are_stable_and_advisory(mock_home: Path) -> None:
    home = mock_home.resolve()
    write_skill(home / ".claude" / "skills" / "advanced", ADVANCED_SKILL)
    scripts = home / ".claude" / "skills" / "advanced" / "scripts"
    scripts.mkdir()
    (scripts / "deploy.sh").write_text("echo deploy\n", encoding="utf-8")
    (scripts / "rollback.py").write_text("print('rollback')\n", encoding="utf-8")
    make_skill(home / ".claude" / "skills" / "plain", "plain", "Plain.")

    report = build_doctor_report(home, home)
    runnable = next(f for f in report.findings if f.code == "runnable_files")
    assert runnable.severity is Severity.INFO
    assert runnable.rule_id == "doctor_runnable_files"
    assert runnable.evidence is Evidence.EMPIRICAL
    assert runnable.suggestion is None
    assert "2 runnable file(s)" in runnable.message
    assert "scripts/deploy.sh" in runnable.message
    assert "scripts/rollback.py" in runnable.message
    assert "never runs them" in runnable.message
    declarations = next(f for f in report.findings if f.code == "declarations")
    assert declarations.severity is Severity.INFO
    assert declarations.rule_id == "doctor_declarations"
    assert declarations.evidence is Evidence.EMPIRICAL
    assert declarations.suggestion is None
    assert "allowed-tools: Bash(git:*) Read" in declarations.message
    assert "license: MIT" in declarations.message
    assert "not enforced or verified" in declarations.message
    assert all(f.severity is not Severity.ERROR for f in report.findings)
    # A plain skill gets neither advisory finding.
    assert [f.code for f in report.findings].count("runnable_files") == 1
    assert [f.code for f in report.findings].count("declarations") == 1


def test_nested_report_json_carries_scan_facts(mock_home: Path) -> None:
    home = mock_home.resolve()
    write_skill(home / ".claude" / "skills" / "advanced", ADVANCED_SKILL)
    (home / ".claude" / "skills" / "advanced" / "run.py").write_text("x\n", encoding="utf-8")
    model = build_report(home, home)
    payload = model.to_dict()
    row = next(r for r in payload["scan"]["skills"] if r["name"] == "advanced")
    assert row["runnable_files"] == ["run.py"]
    assert row["declarations"]["license"] == "MIT"
    assert row["declarations"]["allowed-tools"] == "Bash(git:*) Read"
    round_trip = type(model).from_dict(payload)
    assert round_trip.to_dict() == payload


def test_advisory_new_modules_pass_read_only_ast_guard() -> None:
    from tests.test_tui_read_only import ReadOnlyASTVisitor

    for module_name in ("advisory.py", "installer_record.py", "installer_sources.py"):
        path = Path(__file__).parents[1] / "skill_lens" / "core" / module_name
        visitor = ReadOnlyASTVisitor(path)
        visitor.visit(ast.parse(path.read_text(encoding="utf-8"), filename=str(path)))
        assert visitor.violations == []
