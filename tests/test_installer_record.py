"""Tests for pinned installer v3 folder comparisons in Doctor (issue #15)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from skill_lens.core.changes import build_changes_report
from skill_lens.core.doctor import build_doctor_report
from skill_lens.core.installer_record import (
    git_tree_hash,
    installer_skill_folder_hash,
    sanitize_name,
)
from skill_lens.core.report import build_report
from skill_lens.models.enums import Evidence, Severity
from tests.fixtures.builders import make_skill, symlink, write_skill
from tests.fixtures.oshelpers import deny_read, restore_read, running_as_root


def _write_record(home: Path, payload: Any) -> Path:
    lock = home / ".agents" / ".skill-lock.json"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(json.dumps(payload), encoding="utf-8")
    return lock


def _entry(hash_value: str, *, source_type: str = "local", **extra: Any) -> dict[str, Any]:
    return {
        "source": "secret-source",
        "sourceType": source_type,
        "sourceUrl": "https://secret.example/source",
        "skillPath": "/secret/path/SKILL.md",
        "skillFolderHash": hash_value,
        "installedAt": "2026-12-01T00:00:00.000Z",
        "updatedAt": "2026-12-01T00:00:00.000Z",
        **extra,
    }


def _record_findings(home: Path, report: Any) -> list[Any]:
    doctor = report.doctor if hasattr(report, "doctor") else report
    return [f for f in doctor.findings if f.rule_id == "doctor_installer_record"]


def test_installer_folder_hash_matches_independent_known_values(tmp_path: Path) -> None:
    root = tmp_path / "skill"
    root.mkdir()
    (root / "SKILL.md").write_bytes(b"---\nname: test\ndescription: d\n---\nbody\n")
    (root / "nested").mkdir()
    (root / "nested" / "tool.py").write_bytes(b"print(1)\n")
    (root / "crlf.txt").write_bytes(b"line1\r\nline2\r\n")
    (root / "binary.bin").write_bytes(bytes([0, 13, 10, 255, 0, 1]))
    (root / "metadata.json").write_bytes(b'{"x":1}')
    (root / ".git").mkdir()
    (root / ".git" / "config").write_bytes(b"x")
    (root / "__pycache__").mkdir()
    (root / "__pycache__" / "c.pyc").write_bytes(b"y")
    (root / "__pypackages__").mkdir()
    (root / "__pypackages__" / "p.py").write_bytes(b"z")
    expected = "86919af5e2d8d57482b6880c76026e5a045d02bdd354c5faaefc57f4285aff61"
    assert installer_skill_folder_hash(root) == expected
    # Exclusions do not affect the installer hash.
    (root / "metadata.json").write_bytes(b"changed")
    (root / ".git" / "config").write_bytes(b"changed")
    (root / "__pycache__" / "c.pyc").write_bytes(b"changed")
    (root / "__pypackages__" / "p.py").write_bytes(b"changed")
    assert installer_skill_folder_hash(root) == expected
    # Text CRLF normalizes to LF; binary files containing NUL stay raw.
    (root / "crlf.txt").write_bytes(b"line1\nline2\n")
    assert installer_skill_folder_hash(root) == expected
    simple = tmp_path / "simple"
    simple.mkdir()
    (simple / "a.txt").write_bytes(b"hello\n")
    (simple / "nested").mkdir()
    (simple / "nested" / "b.bin").write_bytes(bytes([0, 1, 2]))
    assert (
        installer_skill_folder_hash(simple)
        == "67262a3810285c61b86b8a963eee63db17c5e1c9b8601d493f774ca70896356a"
    )
    (simple / "a.txt").write_bytes(b"hello\r\n")
    assert installer_skill_folder_hash(simple) == (
        "67262a3810285c61b86b8a963eee63db17c5e1c9b8601d493f774ca70896356a"
    )


def test_git_tree_hash_matches_known_git_tree(tmp_path: Path) -> None:
    root = tmp_path / "repo-skill"
    root.mkdir()
    (root / "SKILL.md").write_bytes(b"---\nname: test\ndescription: d\n---\nbody\n")
    (root / "nested").mkdir()
    (root / "nested" / "tool.py").write_bytes(b"print(1)\n")
    assert git_tree_hash(root, "sha1") == "d32d3798ad4867d240361215b513570c59ac3687"


def test_sanitize_name_matches_installer_naming() -> None:
    assert sanitize_name("My Skill v1.2") == "my-skill-v1.2"
    assert sanitize_name("--Hello--") == "hello"
    assert sanitize_name("...") == "unnamed-skill"
    assert sanitize_name("代码 审查") == "代码-审查"
    assert sanitize_name("Foo -- Bar") == "foo-bar"
    assert sanitize_name("Foo / Bar") == "foo-bar"


def test_installer_record_matching_local_folder_is_quiet(mock_home: Path) -> None:
    home = mock_home.resolve()
    skill = home / ".agents" / "skills" / "my-skill"
    make_skill(skill, "My Skill", "Installed.")
    hash_value = installer_skill_folder_hash(skill)
    _write_record(
        home,
        {"version": 3, "skills": {"My Skill": _entry(hash_value, skillName="Original")}},
    )
    report = build_doctor_report(home, home)
    assert _record_findings(home, report) == []
    assert any(f.code == "installer_lockfile" for f in report.findings)


def test_installer_record_detects_edited_local_copy_as_warning(mock_home: Path) -> None:
    home = mock_home.resolve()
    skill = home / ".agents" / "skills" / "edited"
    make_skill(skill, "edited", "Installed.")
    hash_value = installer_skill_folder_hash(skill)
    _write_record(home, {"version": 3, "skills": {"edited": _entry(hash_value)}})
    make_skill(skill, "edited", "Installed.", body="changed body\n")
    report = build_doctor_report(home, home)
    (finding,) = _record_findings(home, report)
    assert finding.code == "installer_content_mismatch"
    assert finding.severity is Severity.WARNING
    assert finding.rule_id == "doctor_installer_record"
    assert finding.evidence is Evidence.DOCUMENTED
    assert finding.suggestion
    assert "differ" in finding.message
    assert not report.healthy


def test_installer_record_missing_and_unrecorded_cases(mock_home: Path) -> None:
    home = mock_home.resolve()
    make_skill(home / ".agents" / "skills" / "present", "present", "Present.")
    _write_record(
        home,
        {
            "version": 3,
            "skills": {
                "present": _entry("0" * 64),
                "ghost": _entry("1" * 64),
            },
        },
    )
    report = build_doctor_report(home, home)
    findings = _record_findings(home, report)
    codes = {finding.code for finding in findings}
    assert codes == {"installer_content_mismatch", "installer_missing_skill"}
    missing = next(f for f in findings if f.code == "installer_missing_skill")
    assert missing.severity is Severity.WARNING
    assert "ghost" in missing.message
    assert missing.suggestion

    _write_record(home, {"version": 3, "skills": {}})
    report = build_doctor_report(home, home)
    (unrecorded,) = _record_findings(home, report)
    assert unrecorded.code == "installer_unrecorded_skill"
    assert unrecorded.severity is Severity.INFO
    assert unrecorded.suggestion is None
    assert "present" in unrecorded.message
    assert report.healthy is True


def test_installer_record_unexpected_format_and_malformed_entries(mock_home: Path) -> None:
    home = mock_home.resolve()
    make_skill(home / ".agents" / "skills" / "empty", "empty", "Existing.")
    _write_record(home, {"version": 3, "skills": ["not", "a", "map"]})
    report = build_doctor_report(home, home)
    findings = _record_findings(home, report)
    assert len(findings) == 1
    assert findings[0].code == "installer_record_unverified"
    assert findings[0].severity is Severity.WARNING
    assert findings[0].detail == "unexpected_format"
    assert findings[0].suggestion is None
    assert all(
        f.code not in {"installer_missing_skill", "installer_unrecorded_skill"} for f in findings
    )

    _write_record(
        home,
        {
            "version": 3,
            "skills": {
                "": {},
                "empty": {},
                "bad": "not an object",
            },
        },
    )
    report = build_doctor_report(home, home)
    findings = _record_findings(home, report)
    assert len(findings) == 3
    assert all(f.code == "installer_skill_unverified" for f in findings)
    assert all(f.detail == "malformed_entry" for f in findings)

    for bad_record in (
        {"version": 2, "skills": {}},
        {"version": 3, "skills": None},
        [],
    ):
        _write_record(home, bad_record)
        report = build_doctor_report(home, home)
        findings = _record_findings(home, report)
        assert findings and all(f.code == "installer_record_unverified" for f in findings)


def test_installer_record_missing_and_unsupported_fingerprints_are_unverified(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    skill = home / ".agents" / "skills" / "unverified"
    make_skill(skill, "unverified", "Unverified.")
    for hash_value, detail in (
        ("", "missing_fingerprint"),
        ("not-a-hash", "unsupported_fingerprint"),
    ):
        _write_record(
            home,
            {"version": 3, "skills": {"unverified": _entry(hash_value)}},
        )
        report = build_doctor_report(home, home)
        (finding,) = _record_findings(home, report)
        assert finding.code == "installer_skill_unverified"
        assert finding.severity is Severity.WARNING
        assert finding.detail == detail
        text = json.dumps(report.to_dict()) + "\n" + finding.message
        assert "secret.example" not in text
        assert "secret-source" not in text
        assert "/secret/path" not in text


def test_installer_record_git_tree_id_verifies_only_exact_equivalence(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    skill = home / ".agents" / "skills" / "git-skill"
    make_skill(skill, "git-skill", "Git skill.")
    tree_id = git_tree_hash(skill, "sha1")
    _write_record(
        home,
        {"version": 3, "skills": {"git-skill": _entry(tree_id, source_type="github")}},
    )
    report = build_doctor_report(home, home)
    assert _record_findings(home, report) == []

    make_skill(skill, "git-skill", "Git skill.", body="edited body\n")
    report = build_doctor_report(home, home)
    (finding,) = _record_findings(home, report)
    assert finding.code == "installer_skill_unverified"
    assert finding.detail == "git_tree_unverified"
    assert finding.severity is Severity.WARNING
    assert "Git tree ID" in finding.message


def test_installer_record_copy_only_and_collision_and_alias_cases(mock_home: Path) -> None:
    home = mock_home.resolve()
    copy_skill = home / ".claude" / "skills" / "copy-only"
    make_skill(copy_skill, "copy-only", "Copy only.")
    copy_hash = installer_skill_folder_hash(copy_skill)
    _write_record(
        home,
        {
            "version": 3,
            "skills": {
                "copy-only": _entry(copy_hash, installMode="copy"),
            },
        },
    )
    report = build_doctor_report(home, home)
    assert _record_findings(home, report) == []

    _write_record(
        home,
        {
            "version": 3,
            "skills": {
                "copy-only": _entry(copy_hash, installMode="copy"),
                "copy-other": _entry("0" * 64, installMode="copy"),
            },
        },
    )
    report = build_doctor_report(home, home)
    findings = _record_findings(home, report)
    assert len(findings) == 1
    assert findings[0].detail == "copy_only_unverified"
    assert findings[0].code == "installer_skill_unverified"
    assert "absence cannot be proven" in findings[0].message

    # Collisions after sanitizing are unverified, not guessed.
    make_skill(home / ".agents" / "skills" / "my-skill", "my-skill", "Collision.")
    _write_record(
        home,
        {
            "version": 3,
            "skills": {
                "My Skill": _entry("0" * 64),
                "my skill": _entry("0" * 64),
            },
        },
    )
    report = build_doctor_report(home, home)
    findings = _record_findings(home, report)
    assert {f.detail for f in findings} == {"name_collision"}
    assert len(findings) == 2
    shutil.rmtree(home / ".agents" / "skills" / "my-skill")

    # A renamed shared folder matches by the installed record key; aliases do not hide it.
    target = home / ".agents" / "skills" / "new-name"
    make_skill(target, "new-name", "Renamed.")
    alias = home / ".claude" / "skills" / "old-alias"
    try:
        symlink(target, alias)
    except OSError:
        from pytest import skip

        skip("this system cannot create symlinks")
    _write_record(
        home,
        {
            "version": 3,
            "skills": {
                "new-name": _entry(
                    installer_skill_folder_hash(target),
                    skillName="Old Name",
                )
            },
        },
    )
    report = build_doctor_report(home, home)
    assert _record_findings(home, report) == []


def test_installer_record_copy_only_checks_only_global_placements(mock_home: Path) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    global_skill = home / ".claude" / "skills" / "deploy"
    make_skill(global_skill, "deploy", "Global deploy.")
    global_hash = installer_skill_folder_hash(global_skill)
    project_skill = project / ".claude" / "skills" / "deploy"
    make_skill(project_skill, "deploy", "Project deploy.", body="local project body\n")
    (project_skill / ".git").mkdir()
    (project_skill / ".git" / "config").write_text("project metadata\n", encoding="utf-8")
    _write_record(
        home,
        {"version": 3, "skills": {"deploy": _entry(global_hash, installMode="copy")}},
    )
    report = build_doctor_report(home, project)
    assert _record_findings(home, report) == []

    shutil.rmtree(global_skill)
    report = build_doctor_report(home, project)
    (finding,) = _record_findings(home, report)
    assert finding.code == "installer_skill_unverified"
    assert finding.detail == "copy_only_unverified"
    assert "absence cannot be proven" in finding.message


def test_installer_record_matches_shared_direct_alias_and_inconclusive_alias(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    source = home / "source"
    make_skill(source, "deploy", "Source deploy.")
    shared_alias = home / ".agents" / "skills" / "deploy"
    symlink(source, shared_alias)
    source_hash = installer_skill_folder_hash(source)
    _write_record(home, {"version": 3, "skills": {"deploy": _entry(source_hash)}})
    report = build_doctor_report(home, home)
    assert _record_findings(home, report) == []

    shared_alias.unlink()
    symlink(home / "missing-source", shared_alias)
    report = build_doctor_report(home, home)
    (finding,) = _record_findings(home, report)
    assert finding.code == "installer_skill_unverified"
    assert finding.detail == "inconclusive_read"
    assert finding.suggestion is None


def test_installer_record_sanitize_collision_uses_collapsed_names(mock_home: Path) -> None:
    home = mock_home.resolve()
    make_skill(home / ".agents" / "skills" / "foo-bar", "foo-bar", "Collision.")
    _write_record(
        home,
        {
            "version": 3,
            "skills": {
                "Foo -- Bar": _entry("0" * 64),
                "Foo / Bar": _entry("0" * 64),
            },
        },
    )
    report = build_doctor_report(home, home)
    findings = _record_findings(home, report)
    assert len(findings) == 2
    assert {finding.detail for finding in findings} == {"name_collision"}


def test_installer_record_unreadable_and_inaccessible_never_claim_unrecorded(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    skill = home / ".agents" / "skills" / "kept"
    make_skill(skill, "kept", "Kept.")
    lock = _write_record(
        home,
        {"version": 3, "skills": {"kept": _entry(installer_skill_folder_hash(skill))}},
    )
    if running_as_root():
        return
    deny_read(lock)
    try:
        report = build_doctor_report(home, home)
        lock_findings = [f for f in report.findings if f.code == "installer_lockfile"]
        assert lock_findings
        assert lock_findings[0].severity is Severity.WARNING
        assert _record_findings(home, report) == []
    finally:
        restore_read(lock, 0o644)

    library = home / ".agents" / "skills"
    deny_read(library)
    try:
        report = build_doctor_report(home, home)
        findings = _record_findings(home, report)
        assert len(findings) == 1
        assert findings[0].code == "installer_record_unverified"
        assert findings[0].detail == "shared_library_unreadable"
        assert all(
            f.code not in {"installer_missing_skill", "installer_unrecorded_skill"}
            for f in findings
        )
    finally:
        restore_read(library, 0o755)


def test_changes_against_newly_saved_report_stays_quiet_with_new_findings(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    project = home / "project"
    (project / ".git").mkdir(parents=True)
    skill = home / ".agents" / "skills" / "trusted"
    write_skill(
        skill,
        "---\nname: trusted\ndescription: Trusted.\n"
        "license: MIT\nallowed-tools: Read\n---\n# body\n",
    )
    (skill / "scripts").mkdir()
    (skill / "scripts" / "run.sh").write_text("echo hi\n", encoding="utf-8")
    _write_record(
        home,
        {"version": 3, "skills": {"trusted": _entry(installer_skill_folder_hash(skill))}},
    )
    baseline = build_report(home, project)
    assert any(f.code == "runnable_files" for f in baseline.doctor.findings)
    assert any(f.code == "declarations" for f in baseline.doctor.findings)
    assert _record_findings(home, baseline) == []
    current = build_report(home, project)
    changes = build_changes_report(baseline, current)
    assert changes.has_differences is False
    assert changes.unverified == ()
    assert changes.warnings == ()
