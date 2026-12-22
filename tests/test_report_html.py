"""Standalone HTML report tests (issue #21)."""

from __future__ import annotations

import html as html_module
import json
import re
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

import skill_lens.core.report as report_module
from skill_lens.cli import app
from skill_lens.core import paths
from skill_lens.core.report import build_report
from skill_lens.models.compare import CompareEntry, CompareReport
from skill_lens.models.doctor import DoctorFinding, DoctorReport
from skill_lens.models.enums import CompareRelation, Evidence, Severity
from skill_lens.models.report import ReportMeta, ReportModel
from skill_lens.presentation.html import escape_html, html_text
from skill_lens.presentation.report import markdown_text
from tests.fixtures.farm import build_acceptance_farm
from tests.fixtures.plain_runner import PlainRunner

runner = CliRunner()
FIXED_NOW = datetime(2026, 11, 19, 14, 20, tzinfo=UTC)
FIXED_PLATFORM = "TestPlatform-1.0"


def _fixed_model(home: Path, *, compare: bool = True) -> ReportModel:
    return build_report(
        home,
        home,
        compare_agents=("claude", "codex") if compare else None,
        generated_at=FIXED_NOW,
        platform_text=FIXED_PLATFORM,
    )


class _TableCollector(HTMLParser):
    """Extract caption, headers and rows from every HTML table in order."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[dict[str, Any]] = []
        self._stack: list[dict[str, Any]] = []
        self._row: list[str] | None = None
        self._row_is_header = False
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        del attrs
        if tag == "table":
            table: dict[str, Any] = {"caption": "", "headers": [], "rows": []}
            self._stack.append(table)
            self.tables.append(table)
            return
        if not self._stack:
            return
        if tag == "tr":
            self._row = []
            self._row_is_header = False
        elif tag in ("th", "td"):
            self._cell = []
            if tag == "th":
                self._row_is_header = True
        elif tag == "caption":
            self._cell = []

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)

    def handle_endtag(self, tag: str) -> None:
        if not self._stack:
            return
        table = self._stack[-1]
        if tag == "caption" and self._cell is not None:
            table["caption"] = "".join(self._cell)
            self._cell = None
        elif tag in ("th", "td") and self._cell is not None:
            assert self._row is not None
            self._row.append("".join(self._cell))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._row:
                if self._row_is_header:
                    table["headers"].extend(self._row)
                else:
                    table["rows"].append(self._row)
            self._row = None
        elif tag == "table":
            self._stack.pop()


def _html_tables(text: str) -> list[dict[str, Any]]:
    parser = _TableCollector()
    parser.feed(text)
    return parser.tables


def _split_md_row(line: str) -> list[str]:
    inner = line.strip()
    if inner.startswith("| "):
        inner = inner[2:]
    if inner.endswith(" |"):
        inner = inner[:-2]
    cells = re.split(r"(?<!\\)\|", inner)
    out: list[str] = []
    for cell in cells:
        value = re.sub(r"\\([\\`*_\[\]<>|])", r"\1", cell.strip())
        out.append(value)
    return out


def _markdown_tables(text: str) -> list[dict[str, Any]]:
    lines = text.splitlines()
    tables: list[dict[str, Any]] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        if (
            line.startswith("| ")
            and index + 1 < len(lines)
            and re.match(r"^\| (?:--- \| )+--- \|$", lines[index + 1])
        ):
            headers = _split_md_row(line)
            rows: list[list[str]] = []
            index += 2
            while index < len(lines) and lines[index].startswith("| "):
                rows.append(_split_md_row(lines[index]))
                index += 1
            tables.append({"headers": headers, "rows": rows})
            continue
        index += 1
    return tables


def test_html_matches_markdown_sections_and_table_values_for_one_model(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    build_acceptance_farm(home)
    model = _fixed_model(home, compare=True)
    markdown = markdown_text(model, paths.display)
    document = html_text(model, paths.display)

    markdown_headings = [line[3:] for line in markdown.splitlines() if line.startswith("## ")]
    html_headings = [html_module.unescape(item) for item in re.findall(r"<h2>(.*?)</h2>", document)]
    assert html_headings == ["Metadata", *markdown_headings]
    assert re.findall(r"<h1>(.*?)</h1>", document) == ["Skill Lens Report"]

    markdown_tables = _markdown_tables(markdown)
    html_tables = _html_tables(document)
    assert len(html_tables) == len(markdown_tables)
    for markdown_table, html_table in zip(markdown_tables, html_tables, strict=True):
        assert html_table["headers"] == markdown_table["headers"]
        assert html_table["rows"] == markdown_table["rows"]
        assert html_table["caption"]

    # Every dynamic value from Markdown survives in visible HTML text.
    visible = html_module.unescape(re.sub(r"<[^>]+>", " ", document))
    for expected in ("2026-11-19T14:20:00+00:00", FIXED_PLATFORM, "claude", "codex"):
        assert expected in visible
    assert "Compare highlights" in html_headings


def test_html_empty_report_matches_markdown_empty_cases(mock_home: Path) -> None:
    home = mock_home.resolve()
    model = _fixed_model(home, compare=False)
    markdown = markdown_text(model, paths.display)
    document = html_text(model, paths.display)
    assert "<h2>Metadata</h2>" in document
    assert document.count("<h2>") == markdown.count("\n## ") + 1
    assert "No agents detected on this machine." in document
    assert "No skills detected on this machine." in document
    assert "No findings." in document or "Doctor findings" in document
    assert "Compare highlights" not in document
    markdown_headings = [line[3:] for line in markdown.splitlines() if line.startswith("## ")]
    assert [html_module.unescape(h) for h in re.findall(r"<h2>(.*?)</h2>", document)] == [
        "Metadata",
        *markdown_headings,
    ]
    for md_table, html_table in zip(
        _markdown_tables(markdown), _html_tables(document), strict=True
    ):
        assert html_table["headers"] == md_table["headers"]
        assert html_table["rows"] == md_table["rows"]


def _malicious_model() -> ReportModel:
    evil = "<script>alert('x')</script> & \"quotes\" 'single' 日本語 🌍"
    return ReportModel(
        meta=ReportMeta(
            generated_at=f"<time>{evil}",
            skill_lens_version='v<1>&"',
            platform="plat<&>",
        ),
        agents=(
            {
                "id": "evil&id",
                "name": f"<b>{evil}</b>",
                "collision_policy": "A & B < C > D",
                "policy_evidence": "documented",
                "roots": 2,
            },
        ),
        scan={
            "home": f'/home/<user>&"{evil}',
            "cwd": f'/home/<img src="http://evil"/>{evil}',
            "summary": {
                "detected_agents": ["evil&id"],
                "user_skills": 1,
                "project_skills": 0,
                "system_skills": 0,
                "plugin_skills": 0,
                "canonical_skill_count": 1,
                "symlink_entrypoints": 0,
                "total_skills": 1,
            },
            "skills": [
                {
                    "name": f"skill-{evil}",
                    "scope": "user",
                    "parse_status": "valid",
                    "health_status": "ok",
                    "variant_label": "A",
                    "description": f"desc {evil}",
                    "canonical_path": f"/home/{evil}/SKILL.md",
                    "agents": ["evil&id"],
                    "entrypoint_count": 1,
                    "is_symlink": False,
                    "traversal_complete": True,
                }
            ],
        },
        doctor=DoctorReport(
            home="/home/x",
            cwd="/home/x",
            findings=(
                DoctorFinding(
                    code="<code&>",
                    severity=Severity.ERROR,
                    message=f"<i>{evil}</i>",
                    rule_id='rule<"1">',
                    evidence=Evidence.DOCUMENTED,
                    path=f"/home/{evil}",
                    detail=f"detail {evil}",
                    suggestion=f"suggestion {evil}",
                ),
            ),
        ),
        compare=CompareReport(
            agent_a="a<&",
            agent_b='b>"',
            agent_a_name=f"A {evil}",
            agent_b_name=f"B {evil}",
            home="/home/a",
            cwd="/home/a",
            entries=(
                CompareEntry(
                    name=f"compare-{evil}",
                    relation=CompareRelation.ONLY_A,
                    path_a=f"/home/path-a/{evil}",
                    path_b=f"/home/path-b/{evil}",
                ),
            ),
            notes=(f"note {evil}",),
        ),
    )


def test_html_escapes_every_dynamic_value_and_keeps_unicode_literal() -> None:
    model = _malicious_model()
    evil = "<script>alert('x')</script> & \"quotes\" 'single' 日本語 🌍"
    document = html_text(
        model,
        lambda raw: f"<img src=x onerror=alert(1)>{raw}",
    )
    # Raw injected markup must never appear as a tag.
    assert "<script" not in document
    assert "<img" not in document
    assert "<b>" not in document and "</b>" not in document
    assert "<i>" not in document and "</i>" not in document
    assert "<code&>" not in document
    # Escaped forms are visible text in meta, scan, doctor and compare values.
    assert "&lt;script&gt;alert(&#x27;x&#x27;)&lt;/script&gt;" in document
    assert "&amp;" in document and "&quot;" in document and "&#x27;" in document
    assert "日本語" in document
    assert "🌍" in document
    assert "suggestion " in document  # Doctor advice is rendered and escaped.
    visible = html_module.unescape(re.sub(r"<[^>]+>", " ", document))
    assert evil in visible
    assert "suggestion " + evil in visible
    assert "note " + evil in visible
    assert "compare-" + evil in visible
    # Display callback output (including malicious-looking path) is escaped too.
    assert "&lt;img src=x onerror=alert(1)&gt;" in document
    assert "onerror=alert(1)" in visible


def test_html_has_no_scripts_external_assets_or_active_links() -> None:
    model = _malicious_model()
    document = html_text(model, lambda raw: raw)
    lowered = document.lower()
    for forbidden in (
        "<script",
        "<link",
        "<img",
        "<iframe",
        "<object",
        "<embed",
        "<form",
        "<base",
        "<a ",
        "@import",
        "@font-face",
    ):
        # Dynamic user values are escaped, so these tokens must not survive as markup.
        assert forbidden not in lowered, forbidden
    tags = re.findall(r"<[^>]*>", lowered)
    assert not any("src=" in tag or "href=" in tag or "url(" in tag for tag in tags)
    assert not any("http://" in tag or "https://" in tag for tag in tags)
    # Inline styles exist and honour both light and dark browser settings.
    assert "<style>" in lowered and "</style>" in lowered
    assert ":root" in document
    assert "@media (prefers-color-scheme: dark)" in document
    assert "</script>" not in lowered
    assert "<style src" not in lowered and "@font-face" not in lowered
    # Severity is readable without colour (word plus class).
    assert 'class="severity severity-error">error<' in document
    assert "prefers-color-scheme" in document


def test_html_semantics_native_disclosure_and_path_wrapping_styles(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    build_acceptance_farm(home)
    document = html_text(_fixed_model(home), paths.display)
    assert "<details" in document and "<summary>" in document
    assert "open>" in document  # expanded by default, still natively collapsible
    assert "<h3>claude</h3>" in document and "<h3>codex</h3>" in document
    assert "<caption>" in document
    assert 'class="path"' in document
    assert "overflow-wrap: anywhere" in document
    assert "word-break: break-word" in document
    assert 'lang="en"' in document and "viewport" in document


def test_html_handles_a_large_report_without_recursion_or_loss(
    mock_home: Path,
) -> None:
    skills = [
        {
            "name": f"skill-{index:04d}-<&>",
            "scope": "user",
            "parse_status": "valid",
            "health_status": "ok",
            "variant_label": "A",
            "description": f"description {index} & more",
            "canonical_path": f"/home/u/.claude/skills/skill-{index:04d}/SKILL.md",
            "agents": ["claude"],
            "entrypoint_count": 1,
            "is_symlink": False,
            "traversal_complete": True,
        }
        for index in range(800)
    ]
    findings = tuple(
        DoctorFinding(
            code=f"code_{index}",
            severity=Severity.INFO,
            message=f"message {index} <&>",
            rule_id="rule_large",
            evidence=Evidence.EMPIRICAL,
            path=f"/home/u/path/{index}",
            detail=f"detail {index}",
        )
        for index in range(120)
    )
    model = ReportModel(
        meta=ReportMeta("2026-11-19T14:20:00+00:00", "0.3.0", "Test"),
        agents=(
            {
                "id": "claude",
                "name": "Claude Code",
                "collision_policy": "Personal > Project",
                "policy_evidence": "documented",
                "roots": 2,
            },
        ),
        scan={
            "home": "/home/u",
            "cwd": "/home/u",
            "summary": {
                "detected_agents": ["claude"],
                "user_skills": 800,
                "project_skills": 0,
                "system_skills": 0,
                "plugin_skills": 0,
                "canonical_skill_count": 800,
                "symlink_entrypoints": 0,
                "total_skills": 800,
            },
            "skills": skills,
        },
        doctor=DoctorReport(home="/home/u", cwd="/home/u", findings=findings),
        compare=None,
    )
    document = html_text(model, paths.display)
    assert document.count("skill-") >= 800
    assert "skill-0799-&lt;&amp;&gt;" in document
    assert "description 799 &amp; more" in document
    assert document.count("message ") == 120
    assert document.endswith("</html>")


def test_cli_html_stdout_and_output_bytes_match_exactly(
    mock_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    build_acceptance_farm(home)
    monkeypatch.setattr(
        report_module, "utc_timestamp", lambda value=None: "2026-11-19T14:20:00+00:00"
    )
    monkeypatch.setattr(report_module.platform, "platform", lambda: FIXED_PLATFORM)
    model = build_report(
        home,
        home,
        generated_at=FIXED_NOW,
        platform_text=FIXED_PLATFORM,
    )
    expected = html_text(model, paths.display).encode("utf-8") + b"\n"

    raw_runner = CliRunner()
    stdout_run = raw_runner.invoke(app, ["report", "--sandbox", str(home), "--format", "html"])
    assert stdout_run.exit_code == 0, stdout_run.stderr
    assert stdout_run.stdout_bytes == expected
    assert stdout_run.stdout_bytes.endswith(b"\n")
    assert not stdout_run.stdout_bytes.endswith(b"\n\n")
    assert b"\r" not in stdout_run.stdout_bytes
    assert stdout_run.stdout_bytes.startswith(b"<!DOCTYPE html>")

    target = tmp_path / "diagnostics.html"
    file_run = raw_runner.invoke(
        app,
        ["report", "--sandbox", str(home), "--format", "html", "--output", str(target)],
    )
    assert file_run.exit_code == 0, file_run.stderr
    assert file_run.stdout_bytes == b""
    assert target.read_bytes() == expected
    # Markdown and JSON defaults remain byte-identical to their prior contracts.
    md_run = raw_runner.invoke(app, ["report", "--sandbox", str(home)])
    md_file = tmp_path / "report.md"
    md_out = raw_runner.invoke(app, ["report", "--sandbox", str(home), "--output", str(md_file)])
    assert md_run.exit_code == md_out.exit_code == 0
    assert md_run.stdout_bytes == md_file.read_bytes()
    assert md_run.stdout_bytes.startswith(b"# Skill Lens Report\n")


def test_cli_json_wins_over_both_formats_and_unknown_format_is_usage_error(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    build_acceptance_farm(mock_home)
    monkeypatch.setattr(
        report_module, "utc_timestamp", lambda value=None: "2026-11-19T14:20:00+00:00"
    )
    monkeypatch.setattr(report_module.platform, "platform", lambda: FIXED_PLATFORM)
    plain = runner.invoke(app, ["report", "--sandbox", str(mock_home), "--json"])
    with_md = runner.invoke(
        app, ["report", "--sandbox", str(mock_home), "--json", "--format", "md"]
    )
    with_html = runner.invoke(
        app, ["report", "--sandbox", str(mock_home), "--json", "--format", "html"]
    )
    assert plain.exit_code == with_md.exit_code == with_html.exit_code == 0
    assert plain.stdout == with_md.stdout == with_html.stdout
    assert json.loads(plain.stdout)["compare"] is None

    bad = PlainRunner().invoke(
        app, ["report", "--sandbox", str(mock_home), "--format", "pdf", "--json"]
    )
    assert bad.exit_code == 2
    assert "\x1b" not in bad.stderr
    normalized = " ".join(re.sub(r"[│╭╮╰╯─]", " ", bad.stderr).split())
    assert "only 'md' and 'html' are supported (use --json for JSON)." in normalized


def test_cli_html_output_refuses_existing_file_race_and_bad_parent(
    mock_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = mock_home.resolve()
    build_acceptance_farm(home)
    existing = tmp_path / "exists.html"
    existing.write_text("keep me", encoding="utf-8")
    before = existing.read_bytes()
    refused = runner.invoke(
        app,
        ["report", "--sandbox", str(home), "--format", "html", "--output", str(existing)],
    )
    assert refused.exit_code == 2
    assert "already exists" in refused.stderr
    assert existing.read_bytes() == before

    directory = tmp_path / "folder.html"
    directory.mkdir()
    assert (
        runner.invoke(
            app,
            ["report", "--sandbox", str(home), "--format", "html", "--output", str(directory)],
        ).exit_code
        == 2
    )
    missing_parent = tmp_path / "missing" / "out.html"
    assert (
        runner.invoke(
            app,
            ["report", "--sandbox", str(home), "--format", "html", "--output", str(missing_parent)],
        ).exit_code
        == 2
    )
    assert not missing_parent.exists()

    # Race: a destination appears while discovery runs; the exclusive create
    # refuses it and never overwrites the intervening file.
    race = tmp_path / "race.html"
    original_live_discovery = report_module.live_discovery

    def racing_live_discovery(*args: Any, **kwargs: Any) -> Any:
        race.write_text("appeared during discovery", encoding="utf-8")
        return original_live_discovery(*args, **kwargs)

    monkeypatch.setattr(report_module, "live_discovery", racing_live_discovery)
    raced = runner.invoke(
        app,
        ["report", "--sandbox", str(home), "--format", "html", "--output", str(race)],
    )
    assert raced.exit_code == 2
    assert "could not write the report" in raced.stderr
    assert race.read_text(encoding="utf-8") == "appeared during discovery"


def test_html_keeps_windows_and_unicode_paths_literal_and_escaped() -> None:
    model = _malicious_model()
    document = html_text(model, lambda raw: raw)
    # Backslashes and Unicode are not rewritten; angle brackets stay escaped.
    visible = html_module.unescape(re.sub(r"<[^>]+>", " ", document))
    assert "/home/<user>" in visible
    assert "日本語" in visible
    windows = html_text(model, lambda raw: r"C:\Users\me\<skill>&")
    assert r"C:\Users\me\&lt;skill&gt;&amp;" in windows
    assert "<skill>" not in windows


def _relative_luminance(hex_colour: str) -> float:
    value = hex_colour.lstrip("#")
    channels = [int(value[index : index + 2], 16) / 255 for index in (0, 2, 4)]
    linear = [
        channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4
        for channel in channels
    ]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast(first: str, second: str) -> float:
    a, b = sorted(
        (_relative_luminance(first), _relative_luminance(second)),
        reverse=True,
    )
    return (a + 0.05) / (b + 0.05)


def test_html_palette_has_accessible_contrast_in_light_and_dark_modes() -> None:
    document = html_text(_malicious_model(), lambda raw: raw)
    blocks = re.findall(r":root\s*\{(.*?)\}", document, flags=re.S)
    assert len(blocks) >= 2  # light root and dark media root
    for block in blocks[:2]:
        variables = dict(re.findall(r"--([a-z]+):\s*(#[0-9a-fA-F]{6})", block))
        assert {"bg", "fg", "surface", "accent", "error", "warning", "info"} <= set(variables)
        for foreground in ("fg", "accent", "error", "warning", "info"):
            for background in ("bg", "surface"):
                ratio = _contrast(variables[foreground], variables[background])
                assert ratio >= 4.5, (foreground, background, ratio)


def test_html_escape_helper_escapes_quotes_ampersands_and_unicode() -> None:
    assert escape_html("<&>\"'日本語") == "&lt;&amp;&gt;&quot;&#x27;日本語"
    model = _malicious_model()
    text = html_text(model, lambda raw: raw)
    assert "日本語" in text
    assert "<script" not in text
