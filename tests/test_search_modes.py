"""Issue #17: all-word default search, --phrase compatibility and --fuzzy tokens."""

from __future__ import annotations

import json
import tracemalloc
from pathlib import Path

import pytest
from rich.console import Console

import skill_lens.core.search as search_module
from skill_lens.cli import app
from skill_lens.core import paths
from skill_lens.core.discovery import discover
from skill_lens.core.search import SNIPPET_WIDTH, build_search_report, run_search
from skill_lens.registry.loader import load_registry
from skill_lens.render import render_search
from tests.fixtures.builders import make_skill, symlink
from tests.fixtures.oshelpers import set_test_home
from tests.fixtures.plain_runner import PlainRunner

runner = PlainRunner()


def _search(home: Path, *args: str):
    return runner.invoke(app, ["search", *args, "--sandbox", str(home)])


def _json(home: Path, *args: str) -> dict:
    result = _search(home, *args, "--json")
    assert result.exit_code == 0, result.stdout + result.stderr
    return json.loads(result.stdout)


def test_default_words_any_order_and_missing_or_mixed_fields(mock_home: Path) -> None:
    home = mock_home.resolve()
    claude = home / ".claude" / "skills"
    make_skill(claude / "alpha", "alpha", "First word only.")
    make_skill(claude / "beta", "beta", "Second word only.")
    make_skill(claude / "mixed", "alpha-beta", "Has alpha in name.")
    make_skill(
        claude / "body",
        "body",
        "Other.",
        body="Remote notes describe the release process.\n",
    )

    names = [hit.name for hit in build_search_report("release notes", home, home).results]
    assert names == ["body"]
    assert build_search_report("remote release", home, home).results[0].name == "body"
    assert build_search_report("remote missing", home, home).results == ()
    # One term in the name and one only in the description is not one field.
    assert build_search_report("alpha only", home, home).results == ()
    # Missing one word never matches.
    assert build_search_report("release silence", home, home).results == ()


def test_phrase_and_single_word_keep_legacy_keys_and_ordering(mock_home: Path) -> None:
    home = mock_home.resolve()
    claude = home / ".claude" / "skills"
    make_skill(claude / "db", "db", "Plan DATABASE moves.")
    make_skill(claude / "db-notes", "db-notes", "Notes.", body="Run plan database checks.\n")

    legacy_keys = {
        "agent",
        "counts",
        "cwd",
        "home",
        "query",
        "results",
        "total",
        "unreadable",
    }
    hit_keys = {
        "agents",
        "canonical_path",
        "frontmatter_name",
        "match",
        "name",
        "parse_status",
        "scope",
        "snippet",
        "state",
        "states",
        "variant_label",
    }
    single = _json(home, "database")
    assert set(single) == legacy_keys
    assert set(single["results"][0]) == hit_keys

    phrase = _json(home, "plan database", "--phrase")
    assert set(phrase) == legacy_keys
    assert [hit["name"] for hit in phrase["results"]] == ["db", "db-notes"]
    assert all(set(hit) == hit_keys for hit in phrase["results"])
    reversed_phrase = _json(home, "database plan", "--phrase")
    assert reversed_phrase["results"] == []

    default = _json(home, "database plan")
    assert [hit["name"] for hit in default["results"]] == ["db", "db-notes"]
    for hit in default["results"]:
        assert hit["matched_words"] == ["database", "plan"]
        assert hit["fuzzy"] is False


def test_ranking_exact_before_fuzzy_shortest_span_and_stable_ties(mock_home: Path) -> None:
    home = mock_home.resolve()
    claude = home / ".claude" / "skills"
    make_skill(claude / "close", "close", "alpha beta close.")
    make_skill(claude / "far", "far", "alpha one two three beta far.")
    make_skill(claude / "tie-b", "tie-b", "alpha beta tie.")
    make_skill(claude / "tie-a", "tie-a", "alpha beta tie.")
    make_skill(claude / "exact-desc", "exact-desc", "relese exact.")
    make_skill(claude / "fuzzy-desc", "fuzzy-desc", "release fuzzy.")
    make_skill(claude / "exact-name", "relese", "A name exact.")
    make_skill(claude / "fuzzy-name", "release", "A name fuzzy.")

    ordered = [hit.name for hit in build_search_report("beta alpha", home, home).results]
    assert ordered == ["close", "tie-a", "tie-b", "far"]

    fuzzy_names = [
        hit.name for hit in build_search_report("relese", home, home, fuzzy=True).results
    ]
    # Name tier beats description tier; exact beats approximate inside a field.
    assert fuzzy_names[:2] == ["exact-name", "fuzzy-name"]
    assert fuzzy_names[2:] == ["exact-desc", "fuzzy-desc"]


def test_scan_events_advances_generator_after_ignored_equal_start_event() -> None:
    def events(items: list[tuple[int, int, bool, str]]):
        yield from items

    span, _needle, _start, seen = search_module._scan_events(
        [
            events([(0, 6, True, "python"), (10, 12, True, "later")]),
            events([(0, 5, True, "short"), (0, 8, True, "longer"), (12, 14, True, "end")]),
        ]
    )
    assert span == 4
    assert seen == [True, True]


def test_cli_fuzzy_tie_keeps_scan_order_when_longer_match_shares_start(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    claude = home / ".claude" / "skills"
    make_skill(claude / "alpha", "alpha", "python html5")
    make_skill(claude / "beta", "beta", "python html")
    payload = _json(home, "pythn html ml", "--fuzzy")
    assert [hit["name"] for hit in payload["results"]] == ["alpha", "beta"]
    assert all(hit["fuzzy"] is True for hit in payload["results"])


def test_cli_fuzzy_genuine_shorter_span_still_ranks_first(mock_home: Path) -> None:
    home = mock_home.resolve()
    claude = home / ".claude" / "skills"
    make_skill(claude / "far", "far", "release one two notes")
    make_skill(claude / "close", "close", "release notes")
    payload = _json(home, "relese notes", "--fuzzy")
    assert [hit["name"] for hit in payload["results"]] == ["close", "far"]


def test_cli_fuzzy_crossing_ends_tie_keeps_scan_order(mock_home: Path) -> None:
    home = mock_home.resolve()
    claude = home / ".claude" / "skills"
    make_skill(claude / "alpha", "alpha", "python cat cart")
    make_skill(claude / "beta", "beta", "python cat card")
    for query in ("python cast ar", "ar cast python"):
        payload = _json(home, query, "--fuzzy")
        assert [hit["name"] for hit in payload["results"]] == ["alpha", "beta"], query
        assert all(hit["fuzzy"] is True for hit in payload["results"]), query


def test_cli_fuzzy_mixed_exact_fuzzy_crossing_ends_prefers_shorter_span(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    claude = home / ".claude" / "skills"
    make_skill(claude / "first-long", "first-long", "python cat cart")
    make_skill(claude / "later-short", "later-short", "python cat art")
    assert search_module._match_terms_field(
        "python cat cart", ("python", "cast", "ar"), fuzzy=True
    ) == (True, 14, "python", 0)
    assert search_module._match_terms_field(
        "python cat art", ("python", "cast", "ar"), fuzzy=True
    ) == (True, 13, "python", 0)
    payload = _json(home, "python cast ar", "--fuzzy")
    assert [hit["name"] for hit in payload["results"]] == ["later-short", "first-long"]


def test_cli_fuzzy_uses_latest_start_for_repeated_term_span(mock_home: Path) -> None:
    home = mock_home.resolve()
    make_skill(
        home / ".claude" / "skills" / "repeat",
        "repeat",
        "release one two three release notes",
    )
    assert search_module._match_terms_field(
        "release one two three release notes", ("relese", "notes"), fuzzy=True
    ) == (True, 13, "release", 0)
    payload = _json(home, "relese notes", "--fuzzy")
    assert [hit["name"] for hit in payload["results"]] == ["repeat"]


def test_fuzzy_earliest_snippet_stays_by_start_when_ends_cross() -> None:
    assert search_module._match_terms_field("cart", ("cast", "ar"), fuzzy=True) == (
        True,
        4,
        "cart",
        0,
    )


def test_fuzzy_all_four_edits_and_two_edit_misses(mock_home: Path) -> None:
    home = mock_home.resolve()
    claude = home / ".claude" / "skills"
    make_skill(claude / "one-target", "one-target", "Read release notes.")
    hits = {
        edit: _json(home, query, "--fuzzy")
        for edit, query in {
            "insertion": "relese",
            "deletion": "releasse",
            "substitution": "releasa",
            "swap": "reelase",
        }.items()
    }
    for edit, payload in hits.items():
        assert [hit["name"] for hit in payload["results"]] == ["one-target"], edit
        assert payload["results"][0]["fuzzy"] is True
        assert payload["results"][0]["matched_words"] == [payload["query"].casefold()]
    for miss in ("relaaze", "relesing", "prerelease", "zzzz"):
        assert _json(home, miss, "--fuzzy")["results"] == [], miss

    # Complete word tokens only: a prefix of a longer token does not count.
    make_skill(claude / "long-token", "long-token", "Only prerelease here.")
    assert [hit["name"] for hit in _json(home, "relese", "--fuzzy")["results"]] == ["one-target"]


def test_fuzzy_text_marks_approximate_hit_and_excerpt_shows_earliest_word(
    mock_home: Path,
) -> None:
    home = mock_home.resolve()
    make_skill(
        home / ".claude" / "skills" / "notes",
        "notes",
        "First release candidate for the release notes.",
    )
    result = _search(home, "relese", "--fuzzy")
    assert result.exit_code == 0
    assert "(fuzzy)" in result.stdout
    assert "release" in result.stdout.lower()
    hit = _json(home, "relese", "--fuzzy")["results"][0]
    assert hit["fuzzy"] is True
    assert hit["matched_words"] == ["relese"]
    assert "release" in hit["snippet"].lower()
    assert len(hit["snippet"]) <= SNIPPET_WIDTH

    # Multi-word earliest matched text, not the whole query phrase.
    make_skill(
        home / ".claude" / "skills" / "multi",
        "multi",
        "beta comes early, then some filler that makes this description long"
        " enough to exceed the excerpt width, then alpha appears later.",
    )
    multi = _json(home, "alpha beta")["results"]
    multi_hit = next(hit for hit in multi if hit["name"] == "multi")
    assert "beta" in multi_hit["snippet"]
    assert len(multi_hit["snippet"]) <= SNIPPET_WIDTH


@pytest.mark.parametrize("n", [32768, 524288, 2097152])
def test_new_mode_excerpt_memory_stays_bounded_on_a_long_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, n: int
) -> None:
    """A multi-megabyte line before a new-mode match must not be copied/cleaned."""
    home = (tmp_path / f"home-{n}").resolve()
    home.mkdir()
    set_test_home(monkeypatch, home)
    paths.set_sandbox(home)
    try:
        make_skill(
            home / ".claude" / "skills" / "ship",
            "ship",
            "Deploy",
            body="a " * n + "release notes",
        )
        registry = load_registry()
        index = discover(home, home, registry)
        tracemalloc.start()
        try:
            report = build_search_report(
                "notes release", home, home, index=index, registry=registry
            )
            _current, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
    finally:
        paths.set_sandbox(None)

    assert len(report.results) == 1
    hit = report.results[0]
    assert hit.name == "ship"
    assert hit.snippet.startswith("…")
    assert hit.snippet.endswith("release notes")
    assert len(hit.snippet) == SNIPPET_WIDTH
    assert hit.snippet_match_offset == 67
    assert peak < 1_000_000, f"new-mode excerpt allocated {peak} bytes for {n} raw chars"


def test_alias_split_and_actual_matching_alias_state(mock_home: Path) -> None:
    home = mock_home.resolve()
    claude = home / ".claude" / "skills"
    make_skill(claude / "alpha-one", "alpha-one", "Alpha only.")
    split_canonical = home / ".agents" / "skills" / "shared-copy"
    make_skill(split_canonical, "shared-copy", "Shared copy.")
    symlink(split_canonical, claude / "alpha-alias")
    symlink(split_canonical, claude / "beta-alias")
    both_canonical = home / ".agents" / "skills" / "both-copy"
    make_skill(both_canonical, "both-copy", "Shared both.")
    symlink(both_canonical, claude / "alpha-beta-both")
    # Terms split across two different aliases are not a single-alias name hit.
    split = _json(home, "alpha beta")
    assert "shared-copy" not in {hit["name"] for hit in split["results"]}
    # Both terms inside one alias match that copy, with the selected state.
    matched = _json(home, "alpha beta", "--agent", "claude")
    assert [hit["name"] for hit in matched["results"]] == ["alpha-beta-both"]
    assert matched["results"][0]["state"] not in (None, "unknown")


def test_unicode_casefold_and_chunk_boundaries_and_repeatability(mock_home: Path) -> None:
    home = mock_home.resolve()
    claude = home / ".claude" / "skills"
    make_skill(claude / "german", "german", "Read Straße notes.")
    # Token and phrase straddle the 8192-character folding chunk boundary.
    boundary = "x" * 8189 + " release notes tail"
    make_skill(claude / "boundary", "boundary", "Boundary.", body=boundary)
    make_skill(claude / "expanding", "expanding", "Prefix " + "ß" * 3000 + " release notes.")

    assert [h.name for h in build_search_report("strasse", home, home).results] == ["german"]
    fuzzy_german = build_search_report("strase", home, home, fuzzy=True).results
    assert [h.name for h in fuzzy_german] == ["german"]
    assert "Straße" in fuzzy_german[0].snippet

    chunked = build_search_report("notes release", home, home).results
    assert "boundary" in {hit.name for hit in chunked}
    chunked_fuzzy = build_search_report("relese", home, home, fuzzy=True).results
    assert "boundary" in {hit.name for hit in chunked_fuzzy}
    assert [
        h.name
        for h in build_search_report("release notes", home, home).results
        if h.name == "expanding"
    ] == ["expanding"]

    first = _json(home, "release notes")
    second = _json(home, "release notes")
    assert first == second


def test_phrase_with_fuzzy_is_rejected_before_discovery(
    mock_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbid(*args, **kwargs):
        raise AssertionError("discovery must not run for conflicting flags")

    monkeypatch.setattr(search_module, "discover", forbid)
    monkeypatch.setattr(search_module, "live_discovery", forbid)
    result = _search(mock_home, "release notes", "--phrase", "--fuzzy")
    assert result.exit_code == 2
    assert "--phrase cannot be combined with --fuzzy" in result.stderr
    with pytest.raises(ValueError, match="--phrase cannot be combined"):
        run_search("release notes", mock_home, phrase=True, fuzzy=True)
    with pytest.raises(ValueError, match="--phrase cannot be combined"):
        build_search_report("release notes", mock_home, mock_home, phrase=True, fuzzy=True)


def test_default_multiword_and_fuzzy_still_refuse_oversized_inventory(
    mock_home: Path,
) -> None:
    make_skill(
        mock_home / ".claude" / "skills" / "huge",
        "huge",
        "Huge.",
        body="release notes " * 100,
    )
    result = _search(mock_home, "notes release", "--max-payload-bytes", "10", "--json")
    assert result.exit_code == 2
    assert "max-payload-bytes" in result.stderr
    fuzzy = _search(mock_home, "relese", "--fuzzy", "--max-payload-bytes", "10")
    assert fuzzy.exit_code == 2


def test_fuzzy_excerpt_uses_actual_event_offset_not_substring(mock_home: Path) -> None:
    home = mock_home.resolve()
    make_skill(
        home / ".claude" / "skills" / "long-one",
        "long-one",
        "prerelease only. " + "padding " * 18 + " Actual release here.",
    )
    hit = _json(home, "relese", "--fuzzy")["results"][0]
    assert hit["fuzzy"] is True
    assert "release" in hit["snippet"].lower()
    assert "prerelease" not in hit["snippet"].lower()
    assert "snippet_match_offset" not in hit


def test_fuzzy_excerpt_maps_casefold_expansion_to_actual_event(mock_home: Path) -> None:
    home = mock_home.resolve()
    make_skill(
        home / ".claude" / "skills" / "expanded",
        "expanded",
        "Straße " + "padding " * 18 + " release later.",
    )
    hit = _json(home, "relese", "--fuzzy")["results"][0]
    assert "release" in hit["snippet"].lower()
    assert "padding" in hit["snippet"].lower()


def _render_search_at_width(home: Path, query: str, *, fuzzy: bool = False) -> str:
    report = build_search_report(query, home, home, fuzzy=fuzzy)
    console = Console(
        record=True,
        width=80,
        no_color=True,
        force_terminal=False,
        highlight=False,
    )
    render_search(report, console)
    return console.export_text()


def test_render_refits_new_modes_around_retained_match(mock_home: Path) -> None:
    home = mock_home.resolve()
    make_skill(
        home / ".claude" / "skills" / "long-second",
        "long-second",
        "padding " * 15 + " notes follow. " + "more " * 16 + "release later.",
    )
    rendered = _render_search_at_width(home, "release notes")
    excerpt_line = next(line for line in rendered.splitlines() if "long-second" in line)
    assert "notes" in excerpt_line.lower()

    fuzzy_line = next(
        line
        for line in _render_search_at_width(home, "relese", fuzzy=True).splitlines()
        if "long-second" in line
    )
    assert "release" in fuzzy_line.lower()
