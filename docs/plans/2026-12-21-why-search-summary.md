# Explain a skill across agents, find words and summarize results

Status: Agreed
Authorization: The owner requested phase 2 on its own branch and an independently reviewed pull request. Leave the PR open for the owner.
Roster: Change Reviewer plans, coordinates and reviews. Bob the Coder implements and tests.
Reference: c397168a0b6cd6745b3401b645980c2936de65e9
Base: 509ccdc82316800749028e8dc7406868e337a317
Issues: [#41](https://github.com/Hazem-Samak/skill-lens/issues/41), [#17](https://github.com/Hazem-Samak/skill-lens/issues/17), [#25](https://github.com/Hazem-Samak/skill-lens/issues/25)

## Review decisions

Main currently requires an agent for why, searches a single folded phrase and renders scan and Doctor without a shared overview. Review risk is high for resolution equivalence, search memory and stable output. Keep this PR independent of the Home filter work. Use separate summary presentation helpers and add changelog items immediately before the #13 entry.

### #41 · Why across agents

Make --agent optional. Preserve the explicit-agent path including text, JSON, unknown-agent errors and sandbox behavior. For an omitted agent, share one discovery index, candidate lookup and registry. Resolve through the existing resolver, honoring controls, lookup names, aliases, disabled, malformed and ambiguous candidates. Keep only agents with a genuine matching hit in their roots, never an unrelated unsearched candidate. Order by agent ID. Render detailed blocks using the existing renderer. Pin a frozen envelope with skill_name, cwd and reports, each report equal to the corresponding explicit invocation. A missing skill gives a clear message or an empty reports array and exits zero.

Count walks. Compare each block and JSON object against explicit calls on shared and private copies, nested names, aliases and unsearched roots. Exercise zero and multiple agents. Add golden and terminal cases.

### #17 · Search in any order

Default multiword queries require every whitespace-separated term within one field of a copy, including within a single alias for names. Keep case-folded substring matching, including existing phrase hits. Preserve single-word behavior and exact --phrase output, including old JSON keys, snippets and ordering. Reject --phrase with --fuzzy before discovery. Leave the Home slash filter alone.

Rank by name, description, body. Within each field prefer exact over approximate, then the shortest covering span with stable scan ties. Preserve legacy single-word name ranking. Show the earliest matched text in a safe excerpt of at most 80 characters. Follow the actual matching alias for agent state. With --fuzzy allow one insertion, deletion, substitution or adjacent swap per word against complete word tokens. Mark actual approximate hits clearly in text and optional JSON metadata. Keep legacy output unchanged outside the new modes.

Keep search chunked and deterministic without large token arrays, quadratic edit matrices or per-character offsets. Exercise folded Unicode expansions, chunk boundaries, punctuation, duplicates, distant words, reordered words, missing terms, mixed fields, alias splits, all four edits and two-edit misses. Retain the 256 MiB refusal and #40 overrides. Repeat results and measure time and memory for hit and miss paths before acceptance.

Baseline on Linux, Python 3.12, three runs per query, fresh discovery each time. Synthetic home with 83 shared and 600 Codex plugin folders, each with a helper description and 1,024 repetitions of "x " followed by "release notes". Median "release notes" took 1.17 s for 683 matches. "notes release" and "relese" each returned zero in 0.56 s and 0.55 s. Peak process memory was 27,300 KiB. Append comparable implementation measurements to this plan.

### #25 · Plain-language summary

Use pure presentation functions over the existing ScanSummary and DoctorReport. Begin ordinary scan and doctor text with at most two short sentences. Proposed wording is "Found 3 skill copies across 2 agents." and "1 error and 2 warnings need attention. There are 3 informational notes." Handle singular, zero, info-only, unreadable and filtered cases accurately without implying complete access. Use "No problems found." for a clean Doctor run. Use the same scan summary in the Home header for the captured inventory, distinct from filter counts. No extra engine work. This wording is a coordinator choice for owner review in the PR.

Prove the rest of each rendered output is unchanged after removing the prefix, including suggestions, wrapping and exit thresholds. No summary in JSON or other commands. Check Home refresh and narrow layouts. Explain snapshot changes separately from #41 and #17. Update the CLI specification including §6.7 and the full-screen documentation.

## Acceptance

- Verify this plan against its reference before editing. Work from this branch in isolation. Keep changes separate by issue. Preserve unrelated output and exit behavior. Use frozen data models, plain text safety helpers and the existing presentation boundary. No new dependencies, runtime network, telemetry, writes to skills or new disk output.
- Add positive and negative tests in temporary homes with set_test_home. Check failure paths, Windows and Unix behavior and installed-package parity. Read and explain snapshot and golden changes before updating them. Prove each new guard fails when the protected behavior is broken in isolation and passes after restoration. Update relevant specifications, help, README and the unreleased changelog.
- Run pytest --cov=skill_lens (at least 90%), mypy, ruff check ., ruff format --check . and git diff --check. Report the exact revision, results and limitations. Use normal fast-forward pushes to this branch only.
- Review the implementation and its callers independently, reproduce defects and return them for correction. Open one PR against main only after acceptance. Recheck the published diff, discussion, cross-platform CI, packaging and compatibility with the other phases. No merge, release or issue closure.

## Implementation measurements

Measured on the same synthetic inventory shape (83 shared folders and 600 Codex plugin folders; each helper description plus 1,024 repetitions of `x ` followed by `release notes`) on Linux, Python 3.12, three fresh-discovery runs per query, median shown. Each run is a fresh CLI process (`python -m skill_lens.cli search ... --sandbox <home> --json`) using this checkout's local virtual environment; peak RSS is the child process maximum. Absolute memory is higher than the baseline environment's 27,300 KiB because of this environment's Python/dependency layout, so compare the shape and repeatability rather than the absolute RSS.

| Query | Mode | Results | Median time | Median peak RSS |
| --- | --- | ---: | ---: | ---: |
| `release notes` | default all-word | 683 | 1.598 s | 42,792 KiB |
| `notes release` | default all-word | 683 | 1.582 s | 42,792 KiB |
| `release plan` | default all-word miss | 0 | 1.042 s | 41,440 KiB |
| `relese` | default exact miss | 0 | 1.024 s | 41,492 KiB |
| `relese --fuzzy` | fuzzy hit | 683 | 1.983 s | 42,796 KiB |
| `relaaze --fuzzy` | fuzzy two-edit miss | 0 | 1.387 s | 41,500 KiB |

Reordered default words cost the same as the legacy phrase for hits (1.58 s vs 1.60 s), fuzzy hit adds about 0.4 s over exact hit on this fixture, and peak RSS stays flat between 41.4 and 42.8 MiB across hit and miss paths. The full per-run measurements are in `/tmp/opencode/bench_search_p2_results.json` (disposable harness not committed).
