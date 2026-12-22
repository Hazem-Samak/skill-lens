"""``skill-lens search <query>``: which of my skills can help with X?

Pure function over one discovery pass, like ``compare``. Every row is exactly a
``scan`` row (one per skill copy), so names, scopes, agents and order agree with
the rest of the tool. A copy matches when the query appears, case-insensitively,
in its name (folder name or frontmatter ``name``), its description, or its
``SKILL.md`` body; the first of those fields that matches decides the rank.

Nothing here reads a file: the bodies were already parsed by discovery. Nothing
here writes anything either.
"""

from __future__ import annotations

import heapq
import re
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

from skill_lens.core.config import ResolvedAgentControls, resolve_agent_controls
from skill_lens.core.discovery import DiscoveredEntry, DiscoveryIndex, canonical_key, discover
from skill_lens.core.lookup import CandidateLookup, build_candidate_lookup
from skill_lens.core.resolver import lookup_names_for_entry, resolve_skill
from skill_lens.core.scanner import ScanEntry, build_scan_report
from skill_lens.core.system import live_discovery
from skill_lens.models.resolution import ResolutionReport
from skill_lens.models.search import MATCH_RANK, LookupState, MatchField, SearchHit, SearchReport
from skill_lens.registry.loader import AgentDefinition, load_registry

#: Longest excerpt shown for one result, in characters (cut ends marked with ``…``).
SNIPPET_WIDTH = 80
#: How many characters of context to keep before the match inside an excerpt.
_SNIPPET_LEAD = 20
_ELLIPSIS = "…"
#: Raw characters kept after the match before cleaning an excerpt.
_SNIPPET_SOURCE_LOOKAHEAD = 4096
#: Control characters (C0, DEL, C1), including tab, newline and ESC. They become
#: spaces, so text can neither break the one-line layout nor reach the terminal
#: as an escape sequence.
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_SPACES = re.compile(r"\s+")


def normalise_query(query: str) -> str:
    """Strip the query; an empty one is a usage error, raised before any walk."""
    stripped = query.strip()
    if not stripped:
        raise ValueError("search query must not be empty")
    return stripped


def _clean(text: str) -> str:
    """One display line: control characters out, whitespace runs collapsed."""
    return _SPACES.sub(" ", _CONTROL.sub(" ", text)).strip()


def _window(text: str, at: int, width: int = SNIPPET_WIDTH, lead: int = _SNIPPET_LEAD) -> str:
    """At most ``width`` characters of ``text`` showing offset ``at``."""
    if len(text) <= width:
        return text
    if at < 0:
        return text[: width - 1] + _ELLIPSIS
    start = max(0, at - lead)
    end = start + width
    if end > len(text):
        end = len(text)
        start = end - width
    segment = text[start:end]
    if start > 0:
        segment = _ELLIPSIS + segment[1:]
    if end < len(text):
        segment = segment[:-1] + _ELLIPSIS
    return segment


#: Original-text characters examined per casefold search step.
_FOLD_CHUNK = 8192


def _folded_find(text: str, needle: str) -> int:
    """Offset of ``needle`` in ``text.casefold()`` without folding all of it.

    Only chunks up to and including the match are folded, and a short overlap
    preserves matches that straddle a chunk boundary. ``casefold`` is applied
    per character, so folding chunks and joining the results is the same as
    folding the whole string.
    """
    if not needle:
        return -1
    folded_before = 0
    overlap = ""
    for start in range(0, len(text), _FOLD_CHUNK):
        folded_chunk = text[start : start + _FOLD_CHUNK].casefold()
        haystack = overlap + folded_chunk
        found = haystack.find(needle)
        if found >= 0:
            return folded_before - len(overlap) + found
        keep = min(len(needle) - 1, len(haystack))
        overlap = haystack[-keep:] if keep else ""
        folded_before += len(folded_chunk)
    return -1


def _original_offset(text: str, folded_offset: int) -> int:
    """Map a casefolded offset back to the original string.

    The scan stops at the target offset and keeps only a counter, so a body of
    one million expanding characters costs constant extra space rather than one
    Python integer per code point.
    """
    if folded_offset <= 0:
        return 0
    position = 0
    for index, character in enumerate(text):
        position += len(character.casefold())
        if position > folded_offset:
            return index
    return max(0, len(text) - 1)


def _first_match_offset(text: str, needle: str) -> int:
    """Offset of ``needle`` in ``text``, using its folded form to find it."""
    at = _folded_find(text, needle)
    if at < 0:
        return -1
    return _original_offset(text, at)


def snippet(text: str | None, needle: str) -> str:
    """A one-line excerpt of ``text`` around the first match of ``needle``.

    The excerpt starts at the line that holds the match, so the reader sees the
    matching sentence rather than the top of the file. Casefold expansion is
    mapped back to the original offsets, so a body whose earlier characters
    expand (for example many ``ß`` before the match) still shows the match
    instead of a window computed from the folded length. After cleaning, the
    cleaned query is found again so the window can be placed on it; with no
    match at all (an empty needle) the first characters are shown.
    """
    if not text:
        return ""
    position = _folded_find(text, needle.casefold()) if needle else -1
    if position >= 0:
        original = _original_offset(text, position)
        start = text.rfind("\n", 0, original) + 1
        # Cleaning the rest of a huge file would allocate its whole suffix even
        # though only one excerpt width is shown. Keep ample raw lookahead (a
        # cleaned character never expands), so normal bodies are unchanged; a
        # query longer than the usual excerpt still keeps its own match.
        lookahead = max(_SNIPPET_SOURCE_LOOKAHEAD, len(needle) + 1)
        source = text[start : original + lookahead]
    else:
        source = text
    cleaned = _clean(source)
    if not cleaned:
        return ""
    cleaned_needle = _clean(needle).casefold()
    at = _first_match_offset(cleaned, cleaned_needle) if cleaned_needle else -1
    return _window(cleaned, at)


def refit(excerpt: str, query: str, width: int) -> str:
    """Re-cut an excerpt for a narrower column so the matched words stay in view.

    The JSON keeps the full 80-character excerpt; a terminal column is often
    narrower, and a plain right-hand cut would hide a match in the middle of
    the line. With no match in the excerpt (a name match shows the
    description) the start is kept. The offset is mapped through casefold
    expansion exactly as :func:`snippet` does.
    """
    if width < 1:
        return ""
    if len(excerpt) <= width:
        return excerpt
    needle = _clean(query).casefold()
    at = _first_match_offset(excerpt, needle) if needle else -1
    return _window(excerpt, at, width=width, lead=4)


def _window_at(
    text: str, at: int, width: int = SNIPPET_WIDTH, lead: int = _SNIPPET_LEAD
) -> tuple[str, int | None]:
    """Like :func:`_window`, also returning the match offset in the excerpt."""
    if len(text) <= width:
        return text, (at if at >= 0 else None)
    if at < 0:
        return text[: width - 1] + _ELLIPSIS, None
    start = max(0, at - lead)
    end = start + width
    if end > len(text):
        end = len(text)
        start = end - width
    segment = text[start:end]
    if start > 0:
        segment = _ELLIPSIS + segment[1:]
    if end < len(text):
        segment = segment[:-1] + _ELLIPSIS
    return segment, at - start


def refit_at(excerpt: str, offset: int, width: int) -> str:
    """Re-cut a new-mode excerpt around its retained matched-text offset."""
    if width < 1:
        return ""
    if len(excerpt) <= width:
        return excerpt
    return _window_at(excerpt, offset, width=width, lead=4)[0]


#: Raw characters scanned per chunk when cleaning the prefix before a match.
_SNIPPET_PREFIX_CHUNK = 8192


def _snippet_at_folded(text: str, folded_offset: int) -> tuple[str, int | None]:
    """Excerpt around an event's folded offset without re-finding its token.

    The line before the match can be megabytes long, so it is collapsed in
    bounded chunks from the line boundary rather than copied and regex-cleaned
    as one string. Only the last ``SNIPPET_WIDTH`` cleaned characters before
    the match are kept for the window; the bounded lookahead after the match is
    cleaned separately. Whitespace and control runs that cross chunk, prefix or
    lookahead boundaries are still collapsed to one space, exactly like
    ``_clean`` on the old whole-line slice, so excerpts, ellipses and offsets
    stay unchanged.
    """
    if not text:
        return "", None
    original = _original_offset(text, folded_offset)
    start = text.rfind("\n", 0, original) + 1
    keep = SNIPPET_WIDTH + 1
    total_len = 0
    suffix = ""
    starts_space = False
    pending_space = False
    seen_output = False
    position = start
    while position < original:
        raw_chunk = text[position : min(original, position + _SNIPPET_PREFIX_CHUNK)]
        position += len(raw_chunk)
        chunk = _SPACES.sub(" ", _CONTROL.sub(" ", raw_chunk))
        if pending_space and chunk.startswith(" "):
            chunk = chunk[1:]
        if not chunk:
            continue
        if not seen_output:
            starts_space = chunk.startswith(" ")
            seen_output = True
        total_len += len(chunk)
        suffix = chunk[-keep:] if len(chunk) >= keep else (suffix + chunk)[-keep:]
        pending_space = chunk.endswith(" ")
    ends_space = pending_space and total_len > 0
    prefix_lstrip_len = total_len - (1 if starts_space else 0)
    if starts_space and total_len <= keep and suffix:
        suffix = suffix[1:]

    tail_raw = text[original : original + _SNIPPET_SOURCE_LOOKAHEAD]
    tail_collapsed = _SPACES.sub(" ", _CONTROL.sub(" ", tail_raw))
    merge = total_len > 0 and ends_space and tail_collapsed.startswith(" ")
    tail_after_merge = tail_collapsed[1:] if merge else tail_collapsed
    combined_len = prefix_lstrip_len + len(tail_after_merge)
    lead_strip = 1 if prefix_lstrip_len == 0 and tail_after_merge.startswith(" ") else 0
    if tail_after_merge:
        combined_ends_space = tail_after_merge.endswith(" ")
    else:
        combined_ends_space = prefix_lstrip_len > 0 and ends_space
    trail_strip = 1 if combined_ends_space else 0
    cleaned_len = max(0, combined_len - lead_strip - trail_strip)
    if cleaned_len == 0:
        return "", None
    at = min(prefix_lstrip_len, cleaned_len)
    prefix_trailing_strip = (
        trail_strip and not tail_after_merge and prefix_lstrip_len > 0 and ends_space
    )
    if prefix_trailing_strip and suffix:
        suffix = suffix[:-1]
    suffix = suffix[-SNIPPET_WIDTH:]
    cleaned_prefix_len = prefix_lstrip_len - (1 if prefix_trailing_strip else 0)
    context_start = cleaned_prefix_len - len(suffix)
    bounded = suffix + tail_after_merge
    if lead_strip and bounded:
        bounded = bounded[1:]
    if trail_strip and tail_after_merge and bounded:
        bounded = bounded[:-1]
    if cleaned_len <= SNIPPET_WIDTH:
        return bounded, at
    window_start = max(0, at - _SNIPPET_LEAD)
    window_end = window_start + SNIPPET_WIDTH
    if window_end > cleaned_len:
        window_end = cleaned_len
        window_start = window_end - SNIPPET_WIDTH
    local_start = window_start - context_start
    local_end = window_end - context_start
    segment = bounded[local_start:local_end]
    if window_start > 0:
        segment = _ELLIPSIS + segment[1:]
    if window_end < cleaned_len:
        segment = segment[:-1] + _ELLIPSIS
    return segment, at - window_start


def _require_agent(agent_id: str, agents: dict[str, AgentDefinition]) -> AgentDefinition:
    """Fetch one definition or raise the same ``KeyError`` sentence as ``compare``."""
    definition = agents.get(agent_id)
    if definition is None:
        known = ", ".join(sorted(agents))
        raise KeyError(f"unknown agent '{agent_id}'. Known agents: {known}")
    return definition


def _frontmatter_name(entry: DiscoveredEntry | None, folder_name: str) -> str | None:
    """The frontmatter ``name`` when it exists and differs from the folder name."""
    if entry is None or entry.parse is None:
        return None
    name = entry.parse.frontmatter_name
    if not name or name == folder_name:
        return None
    return name


def _alias_names(
    row: ScanEntry,
    entry: DiscoveredEntry | None,
    agent_ids: tuple[str, ...],
    agents: dict[str, AgentDefinition],
) -> tuple[str, ...]:
    """Every name this result can be found by for the agents in play.

    The row name and frontmatter name are kept because they are what search has
    always recognised. Alongside them, each selected agent contributes every
    alias it can actually use for the copy -- a symlink farm can expose the same
    physical skill under different folder names, and ``why`` resolves each name
    separately.
    """
    names: list[str] = []

    def add(name: str | None) -> None:
        if name and name not in names:
            names.append(name)

    add(row.name)
    add(_frontmatter_name(entry, row.name))
    if entry is not None:
        for agent_id in agent_ids:
            agent = agents.get(agent_id)
            if agent is None:
                continue
            for name in lookup_names_for_entry(entry, agent):
                add(name)
    return tuple(names)


def _match(
    row: ScanEntry,
    entry: DiscoveredEntry | None,
    needle: str,
    aliases: tuple[str, ...],
) -> tuple[MatchField, int, tuple[str, ...]] | None:
    """The field that matched, its closeness, and the names that matched.

    Closeness is 0 for an exact name, 1 for a prefix, 2 for any other name
    substring. For a name match, every alias at the best closeness is returned
    so the selected state can follow the alias the query actually named rather
    than a representative one.
    """
    folded_names = [(name, name.casefold()) for name in aliases]
    name_matches = [
        (0 if folded == needle else 1 if folded.startswith(needle) else 2, name)
        for name, folded in folded_names
        if needle in folded
    ]
    if name_matches:
        closeness = min(rank for rank, _name in name_matches)
        matched = tuple(name for rank, name in name_matches if rank == closeness)
        return MatchField.NAME, closeness, matched
    if row.description and needle in row.description.casefold():
        return MatchField.DESCRIPTION, 0, ()
    body = entry.parse.body if entry is not None and entry.parse is not None else ""
    if _folded_find(body, needle) >= 0:
        return MatchField.BODY, 0, ()
    return None


# --- issue #17: all-word and one-edit fuzzy matching -----------------------

_Event = tuple[int, int, bool, str]


def _query_terms(normalised: str) -> tuple[str, ...]:
    """Whitespace-separated folded terms for the default all-word mode."""
    return tuple(normalised.casefold().split())


def _iter_substring_occurrences(text: str, term: str) -> Iterator[_Event]:
    """Stream exact folded substring occurrences without storing all positions."""
    if not term:
        return
    overlap = ""
    folded_before = 0
    chunk_size = max(_FOLD_CHUNK, len(term) * 2)
    for raw_start in range(0, len(text), chunk_size):
        folded_chunk = text[raw_start : raw_start + chunk_size].casefold()
        haystack = overlap + folded_chunk
        base = folded_before - len(overlap)
        scan_from = 0
        while True:
            pos = haystack.find(term, scan_from)
            if pos < 0:
                break
            end = pos + len(term)
            if end > len(overlap):
                yield (base + pos, base + end, False, term)
            scan_from = pos + 1
        keep = min(len(term) - 1, len(haystack))
        overlap = haystack[-keep:] if keep else ""
        folded_before += len(folded_chunk)


def _one_insertion_match(shorter: str, longer: str) -> bool:
    """True when ``longer`` is ``shorter`` plus exactly one inserted character."""
    short_index = 0
    long_index = 0
    skipped = False
    while short_index < len(shorter) and long_index < len(longer):
        if shorter[short_index] == longer[long_index]:
            short_index += 1
            long_index += 1
        elif skipped:
            return False
        else:
            skipped = True
            long_index += 1
    return True


def _one_edit_match(query: str, token: str) -> bool:
    """One insertion, deletion, substitution or adjacent swap; exact is excluded."""
    if query == token:
        return False
    query_len = len(query)
    token_len = len(token)
    if query_len == token_len:
        index = 0
        while index < query_len and query[index] == token[index]:
            index += 1
        if index == query_len:
            return False
        if query[index + 1 :] == token[index + 1 :]:
            return True
        return (
            index + 1 < query_len
            and query[index] == token[index + 1]
            and query[index + 1] == token[index]
            and query[index + 2 :] == token[index + 2 :]
        )
    if query_len + 1 == token_len:
        return _one_insertion_match(query, token)
    if token_len + 1 == query_len:
        return _one_insertion_match(token, query)
    return False


def _iter_fuzzy_tokens(text: str, term: str) -> Iterator[_Event]:
    """Stream complete folded alphanumeric tokens one edit from ``term``.

    Only a bounded carry (at most ``len(term) + 1`` characters) is kept while
    scanning chunks, so a long body or a huge unbroken token costs constant
    memory. Tokens that are too long to be one edit away are discarded early.
    """
    max_len = len(term) + 1
    token_chars: list[str] = []
    token_start = 0
    token_len = 0
    too_long = False
    position = 0

    def finish(end: int) -> _Event | None:
        nonlocal token_len, too_long, token_chars
        if token_len and not too_long and token_len <= max_len:
            token = "".join(token_chars)
            result: _Event | None = (
                (token_start, end, True, token) if _one_edit_match(term, token) else None
            )
        else:
            result = None
        token_len = 0
        too_long = False
        token_chars = []
        return result

    for raw_start in range(0, len(text), _FOLD_CHUNK):
        folded_chunk = text[raw_start : raw_start + _FOLD_CHUNK].casefold()
        for character in folded_chunk:
            if character.isalnum():
                if token_len == 0:
                    token_start = position
                token_len += 1
                if token_len <= max_len:
                    token_chars.append(character)
                else:
                    too_long = True
                    token_chars.clear()
            elif token_len:
                event = finish(position)
                if event is not None:
                    yield event
            position += 1
    if token_len:
        event = finish(position)
        if event is not None:
            yield event


def _iter_term_occurrences(text: str, term: str, *, fuzzy: bool) -> Iterator[_Event]:
    """Merge exact and fuzzy occurrences in increasing end order."""
    exact = _iter_substring_occurrences(text, term)
    if not fuzzy:
        yield from exact
        return
    fuzzy_iterator = _iter_fuzzy_tokens(text, term)
    exact_event = next(exact, None)
    fuzzy_event = next(fuzzy_iterator, None)
    while exact_event is not None or fuzzy_event is not None:
        if fuzzy_event is None or (
            exact_event is not None
            and (exact_event[1], exact_event[0], exact_event[2])
            <= (fuzzy_event[1], fuzzy_event[0], fuzzy_event[2])
        ):
            assert exact_event is not None
            yield exact_event
            exact_event = next(exact, None)
        else:
            yield fuzzy_event
            fuzzy_event = next(fuzzy_iterator, None)


def _scan_events(
    generators: list[Iterator[_Event]],
) -> tuple[int | None, str, int, list[bool]]:
    """Minimal covering span, earliest text/offset and which terms produced events.

    Generators stream events in increasing end order. For a candidate right end,
    each term keeps the greatest start seen so far; the tightest covering window
    ending there starts at the minimum of those starts. Earliest snippet text is
    tracked independently by start so end-order streaming cannot bias it.
    """
    count = len(generators)
    heap: list[tuple[int, int, int, bool, str]] = []
    for index, generator in enumerate(generators):
        item = next(generator, None)
        if item is not None:
            heapq.heappush(heap, (item[1], item[0], index, item[2], item[3]))
    greatest_start: list[int | None] = [None] * count
    seen = 0
    best_span: int | None = None
    earliest_key: tuple[int, int, int, bool] | None = None
    earliest_needle = ""
    earliest_start = 0
    while heap:
        end, start, term_index, approximate, needle = heapq.heappop(heap)
        event_key = (start, end, term_index, approximate)
        if earliest_key is None or event_key < earliest_key:
            earliest_key = event_key
            earliest_needle = needle
            earliest_start = start
        previous_start = greatest_start[term_index]
        if previous_start is None:
            seen += 1
            greatest_start[term_index] = start
        elif start > previous_start:
            greatest_start[term_index] = start
        if seen == count:
            left = min(position for position in greatest_start if position is not None)
            span = end - left
            if best_span is None or span < best_span:
                best_span = span
        next_item = next(generators[term_index], None)
        if next_item is not None:
            heapq.heappush(
                heap,
                (next_item[1], next_item[0], term_index, next_item[2], next_item[3]),
            )
    return (
        best_span,
        earliest_needle,
        earliest_start,
        [position is not None for position in greatest_start],
    )


def _match_terms_field(
    text: str,
    terms: tuple[str, ...],
    *,
    fuzzy: bool,
) -> tuple[bool, int, str, int] | None:
    """Match every term within one field.

    Returns ``(approximate, minimal_span, earliest_needle, earliest_folded_offset)``;
    exact substring matches always win inside the field and fuzzy token matches
    are considered only when an exact all-term match does not exist.
    """
    if not text:
        return None
    exact_span, exact_needle, exact_start, exact_seen = _scan_events(
        [_iter_substring_occurrences(text, term) for term in terms]
    )
    if exact_span is not None:
        return False, exact_span, exact_needle, exact_start
    if not fuzzy:
        return None
    generators = [
        _iter_term_occurrences(text, term, fuzzy=True) if seen else _iter_fuzzy_tokens(text, term)
        for term, seen in zip(terms, exact_seen, strict=True)
    ]
    approximate_span, approximate_needle, approximate_start, _ = _scan_events(generators)
    if approximate_span is not None:
        return True, approximate_span, approximate_needle, approximate_start
    return None


def _match_aliases_new(
    aliases: tuple[str, ...],
    terms: tuple[str, ...],
    *,
    fuzzy: bool,
) -> tuple[bool, int, int, tuple[str, ...], str] | None:
    """Match all terms inside one alias; prefer exact, then shortest span."""
    single = len(terms) == 1
    term = terms[0]
    exact: list[tuple[int, int, str, str]] = []
    approximate: list[tuple[int, int, str, str]] = []
    for order, alias in enumerate(aliases):
        folded_alias = alias.casefold()
        if single and term in folded_alias:
            closeness = 0 if folded_alias == term else 1 if folded_alias.startswith(term) else 2
            exact.append((closeness, order, alias, term))
            continue
        found = _match_terms_field(alias, terms, fuzzy=fuzzy)
        if found is None:
            continue
        is_approximate, span, needle, _start = found
        if not is_approximate:
            if single:
                closeness = 0 if folded_alias == term else 1 if folded_alias.startswith(term) else 2
                exact.append((closeness, order, alias, needle))
            else:
                exact.append((span, order, alias, needle))
        elif fuzzy:
            approximate.append((span, order, alias, needle))
    if exact:
        if single:
            best_closeness = min(item[0] for item in exact)
            matched = tuple(item[2] for item in exact if item[0] == best_closeness)
            return (False, best_closeness, 0, matched, term)
        best_span = min(item[0] for item in exact)
        matched = tuple(item[2] for item in exact if item[0] == best_span)
        return (False, 0, best_span, matched, exact[0][3])
    if approximate:
        best_span = min(item[0] for item in approximate)
        matched = tuple(item[2] for item in approximate if item[0] == best_span)
        return (True, 0, best_span, matched, approximate[0][3])
    return None


def _match_new(
    row: ScanEntry,
    entry: DiscoveredEntry | None,
    terms: tuple[str, ...],
    aliases: tuple[str, ...],
    *,
    fuzzy: bool,
) -> tuple[MatchField, bool, int, int, tuple[str, ...], str, int | None] | None:
    """New-mode match: field tier, exact-before-fuzzy, shortest span."""
    name_result = _match_aliases_new(aliases, terms, fuzzy=fuzzy)
    if name_result is not None:
        approximate, closeness, span, matched_names, _ = name_result
        return MatchField.NAME, approximate, closeness, span, matched_names, "", None
    description = row.description or ""
    description_result = _match_terms_field(description, terms, fuzzy=fuzzy)
    if description_result is not None:
        approximate, span, needle, start = description_result
        return MatchField.DESCRIPTION, approximate, 0, span, (), needle, start
    body = entry.parse.body if entry is not None and entry.parse is not None else ""
    body_result = _match_terms_field(body, terms, fuzzy=fuzzy)
    if body_result is not None:
        approximate, span, needle, start = body_result
        return MatchField.BODY, approximate, 0, span, (), needle, start
    return None


def _copy_state(report: ResolutionReport, key: str) -> str:
    """This copy's state in one resolution report (the TUI's Home rule).

    Candidates are matched by canonical path; an unresolved copy (dangling link,
    cycle) is keyed by its entrypoint, so that is the fallback. Several
    entrypoints of one copy can have different states; all distinct ones are
    shown rather than inventing a winner.
    """
    matches = [c for c in report.candidates if c.installation.canonical_path == key]
    if not matches:
        matches = [c for c in report.candidates if c.installation.entrypoint_path == key]
    if not matches:
        return "unknown"
    states: list[str] = []
    for candidate in matches:
        if candidate.state.value not in states:
            states.append(candidate.state.value)
    return ", ".join(states)


def _lookup_states(
    hit: SearchHit,
    entry: DiscoveredEntry | None,
    agent_ids: tuple[str, ...],
    *,
    agents: dict[str, AgentDefinition],
    discovery: DiscoveryIndex,
    home: Path,
    cwd: Path,
    controls_cache: dict[str, ResolvedAgentControls],
    report_cache: dict[tuple[str, str], ResolutionReport],
    candidate_lookup: CandidateLookup,
) -> tuple[LookupState, ...]:
    """State of this copy under every lookup name each agent can use for it.

    Resolution is per agent *and* per name: the same physical copy can be
    ACTIVE under one alias and SHADOWED under another (a real symlink farm
    case). Resolving only the highest-ranked representative alias -- what search
    used to do -- made a match on a different alias disagree with ``why``.
    """
    states: list[LookupState] = []
    for agent_id in agent_ids:
        agent = agents.get(agent_id)
        if agent is None:
            continue
        controls = controls_cache.get(agent_id)
        if controls is None:
            controls = resolve_agent_controls(agent, home, cwd)
            controls_cache[agent_id] = controls
        names = lookup_names_for_entry(entry, agent) if entry is not None else ()
        if not names:
            names = (hit.name,)
        for name in names:
            key = (agent_id, name)
            report = report_cache.get(key)
            if report is None:
                report = resolve_skill(
                    name,
                    agent_id,
                    cwd,
                    home,
                    index=discovery,
                    registry=agents,
                    controls=controls,
                    candidate_lookup=candidate_lookup,
                )
                report_cache[key] = report
            states.append(LookupState(agent_id, name, _copy_state(report, hit.canonical_path)))
    states.sort(key=lambda item: (item.agent, item.name))
    return tuple(states)


def _selected_state(states: tuple[LookupState, ...], matched_names: tuple[str, ...]) -> str:
    """Selected-agent state, preferring the alias the query actually matched.

    A name hit on a usable alias shows that alias's own state, so
    ``search working-alias --agent opencode`` agrees with
    ``why working-alias --agent opencode``. Only aliases at the best closeness
    tier are used, so an exact name wins over a longer prefix or substring. A
    description/body hit has no matched alias, so every distinct state is shown
    -- mixed states are explicit rather than silently reduced to a
    representative alias's answer.
    """
    chosen: list[str] = []
    by_name = {item.name: item.state for item in states}
    for name in matched_names:
        state = by_name.get(name)
        if state is not None and state not in chosen:
            chosen.append(state)
    if chosen:
        return ", ".join(chosen)
    for item in states:
        if item.state not in chosen:
            chosen.append(item.state)
    return ", ".join(chosen) or "unknown"


def build_search_report(
    query: str,
    home: Path,
    cwd: Path,
    *,
    agent_id: str | None = None,
    index: DiscoveryIndex | None = None,
    registry: dict[str, AgentDefinition] | None = None,
    phrase: bool = False,
    fuzzy: bool = False,
) -> SearchReport:
    """Search one discovery pass and rank the matching copies."""
    if phrase and fuzzy:
        raise ValueError("--phrase cannot be combined with --fuzzy")
    normalised = normalise_query(query)
    needle = normalised.casefold()
    terms = _query_terms(normalised)
    legacy_mode = phrase or (len(terms) == 1 and not fuzzy)
    agents = registry if registry is not None else load_registry()
    agent = _require_agent(agent_id, agents) if agent_id is not None else None
    discovery = index if index is not None else discover(home, cwd, agents)
    candidate_lookup = build_candidate_lookup(discovery.entries)
    scan = build_scan_report(home, cwd, index=discovery, registry=agents)
    entries = {canonical_key(entry): entry for entry in discovery.entries}

    ranked: list[tuple[int, int, int, int, int, SearchHit, tuple[str, ...]]] = []
    for position, row in enumerate(scan.skills):
        if agent_id is not None and agent_id not in row.agents:
            continue
        entry = entries.get(row.canonical_path)
        selected = (agent_id,) if agent_id is not None else row.agents
        aliases = _alias_names(row, entry, selected, agents)
        if legacy_mode:
            found = _match(row, entry, needle, aliases)
            if found is None:
                continue
            matched, closeness, matched_names = found
            approximate = False
            span = 0
            snippet_needle = needle
            snippet_start: int | None = None
            order_key = (MATCH_RANK[matched], 0, closeness, 0, position)
            hit_matched_words: tuple[str, ...] = ()
        else:
            new_found = _match_new(row, entry, terms, aliases, fuzzy=fuzzy)
            if new_found is None:
                continue
            (
                matched,
                approximate,
                closeness,
                span,
                matched_names,
                snippet_needle,
                snippet_start,
            ) = new_found
            order_key = (
                MATCH_RANK[matched],
                1 if approximate else 0,
                closeness,
                span,
                position,
            )
            hit_matched_words = terms
        excerpt_offset: int | None = None
        if matched is MatchField.NAME:
            excerpt = snippet(row.description, "")
        elif matched is MatchField.DESCRIPTION:
            if legacy_mode:
                excerpt = snippet(row.description, snippet_needle)
            else:
                assert snippet_start is not None
                excerpt, excerpt_offset = _snippet_at_folded(row.description or "", snippet_start)
        else:
            body = entry.parse.body if entry is not None and entry.parse is not None else ""
            if legacy_mode:
                excerpt = snippet(body, snippet_needle)
            else:
                assert snippet_start is not None
                excerpt, excerpt_offset = _snippet_at_folded(body, snippet_start)
        hit = SearchHit(
            name=row.name,
            match=matched,
            snippet=excerpt,
            scope=row.scope,
            canonical_path=row.canonical_path,
            agents=row.agents,
            parse_status=row.parse_status,
            frontmatter_name=_frontmatter_name(entry, row.name),
            variant_label=row.variant_label,
            matched_words=hit_matched_words,
            fuzzy=approximate if not legacy_mode else False,
            snippet_match_offset=excerpt_offset,
        )
        ranked.append((*order_key, hit, matched_names))
    ranked.sort(key=lambda item: item[:5])
    hits = [(hit, matched_names) for *_order, hit, matched_names in ranked]

    controls_cache: dict[str, ResolvedAgentControls] = {}
    report_cache: dict[tuple[str, str], ResolutionReport] = {}
    stated: list[SearchHit] = []
    for hit, matched_names in hits:
        entry = entries.get(hit.canonical_path)
        selected = (agent_id,) if agent_id is not None else hit.agents
        states = _lookup_states(
            hit,
            entry,
            selected,
            agents=agents,
            discovery=discovery,
            home=home,
            cwd=cwd,
            controls_cache=controls_cache,
            report_cache=report_cache,
            candidate_lookup=candidate_lookup,
        )
        state = _selected_state(states, matched_names) if agent_id is not None else None
        stated.append(replace(hit, state=state, states=states))

    return SearchReport(
        query=normalise_query(query),
        home=str(home),
        cwd=str(cwd),
        results=tuple(stated),
        agent=agent_id,
        agent_name=agent.name if agent is not None else None,
        unreadable=scan.unreadable,
    )


def run_search(
    query: str,
    cwd: Path | None = None,
    *,
    agent_id: str | None = None,
    index: DiscoveryIndex | None = None,
    registry: dict[str, AgentDefinition] | None = None,
    max_payload_bytes: int | None = None,
    phrase: bool = False,
    fuzzy: bool = False,
) -> SearchReport:
    """Search the live machine (used by the CLI).

    The query and the agent id are checked *before* the filesystem walk, so a
    typo costs an error message, not a crawl. ``max_payload_bytes`` is the same
    payload budget the TUI capture uses; the CLI passes its production default,
    while an injected ``index`` is already-discovered data and is not rewalked.
    """
    if phrase and fuzzy:
        raise ValueError("--phrase cannot be combined with --fuzzy")
    normalised = normalise_query(query)
    agents = registry if registry is not None else load_registry()
    if agent_id is not None:
        _require_agent(agent_id, agents)
    chosen = (
        index
        if index is not None
        else live_discovery(cwd, agents, max_payload_bytes=max_payload_bytes)
    )
    return build_search_report(
        normalised,
        Path(chosen.home),
        Path(chosen.cwd),
        agent_id=agent_id,
        index=chosen,
        registry=agents,
        phrase=phrase,
        fuzzy=fuzzy,
    )


__all__ = [
    "SNIPPET_WIDTH",
    "build_search_report",
    "normalise_query",
    "refit",
    "run_search",
    "snippet",
]
