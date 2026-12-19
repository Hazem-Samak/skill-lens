# Plan: Filter scan by agent and scope (#39)

Status: Agreed
Authorization: Owner requested a reviewed plan, implementation and PR for [#39](https://github.com/Hazem-Samak/skill-lens/issues/39).
Roster: OpenAI GPT-6.3 Astra High coordinates and reviews (two fresh Astra High contexts, same family); Token Harbor DeepSeek V4.1 Flash 1214 Max implements and self-checks. Native OpenCode dispatch; settings requested, provider confirmation recorded separately if available.
Reference: aa6e8b9c2e4afc91ccdde0cc0156b799cca6f5e4
Risk and review: High (scripted output, unreadable roots and exit policy). Review filtering semantics separately from validation, compatibility and tests.
Expected child tasks: five assignments, including two plan and two final review assignments shared across issues, before corrections.

## Outcome and evidence

At `f39a8b9`, `cli.scan` builds one `ScanReport`, prints it as text or JSON,
then calls `scan_severities` on it. `core/scanner.py` currently counts every
discovered entry and unreadable root. Users need `scan --agent claude`,
`scan --scope project` and `scan --agent codex --scope user --json` to
describe only the requested inventory, including when used in CI.

## Decisions and implementation

1. Add repeatable `--agent` and `--scope` options to `skill_lens/cli.py::scan`.
   Repeats form a union within a flag, duplicate values have no extra effect,
   and both flags together intersect. No health flag in this issue. Validate
   **every** supplied ID against the loaded registry and every scope against
   `user`, `project`, `system`, `plugin` before discovery. Reject unknown,
   empty or malformed values with exit 2 and a literal stderr diagnostic;
   never emit partial JSON. Keep sandbox containment and `--fail-on` validation.
2. Implement the view in `skill_lens/core/scanner.py::build_scan_report` with
   optional keyword-only filters. Reuse the registry. Discover once with the
   complete registry to preserve canonical merging, entry names, health and
   ordering. Compute labels over the original inventory so a visible B stays
   B. Filter by the row's existing `entry_scope(entry)` (Phase 2 F-16) and by
   reachability through any selected agent hit. This filters existing rows:
   a shared project/user copy has exactly one displayed scope and appears
   only under that scope. Agent selection means reachable, independent of
   disabled settings or resolution priority.
3. For selected agents show only their agents and unique entrypoint paths
   for each retained row. Derive entrypoint counts, link flags and symlink
   totals from those paths using `oscompat.is_link`, including junctions;
   never count the same path twice because several roots reached it.
   With scope alone keep full metadata for retained rows. Recompute summary
   counts, detected agents and totals from the visible view; canonical library
   continues to count only user rows. Preserve row sort and JSON shape, with
   zero counts and empty arrays for no matches.
4. Filter unreadable roots (including depth truncation) by agent and registry
   `agent.root_by_id(root_id).scope`. Unknown scope cannot match a requested
   scope. With no scope selection retain matching warnings even if the root
   ID is missing. Keep warnings for selected blocked roots with zero rows.
   Emit and evaluate the same filtered report via the existing renderer,
   `_emit_json`, `scan_severities` and `_finish`. Never change exit policy.
5. Preserve byte-identical unfiltered text and JSON, including `--fail-on`
   usage, injected-index callers, report, search and TUI. Keep existing
   defaults and keys; no changes to discovery, models, registry, snapshots,
   `core/exitcodes.py` or TUI. Update `SKILL_LENS_SPECIFICATION.md` §6 scan,
   `README.md` (absolute links, unreleased examples) and `CHANGELOG.md`
   (Unreleased / Added) with combinations, counts, scope and exit behavior.

## Acceptance and verification

- Use `tests/test_scan_filters.py` and/or `tests/test_cli.py` and
  `tests/test_cli_json.py`, synthetic homes and portable link helpers.
  Cover text and parsed JSON, every scope, repeated filters including
  duplicates, combinations, empty and shared rows, a mixed-scope target,
  distinct path counts, variant stability, excluded and included health
  findings, blocked-root-only views and thresholds. Prove invalid values
  including a later bad repeat cannot call discovery. Exercise literal
  diagnostics for markup-looking input. Compare unfiltered bytes against the
  baseline, keeping the existing snapshot and canonical JSON tests.
- Deliberately break selection, validation and severity routing and show
  regression failures, then restore. Implementer self-reviews and fixes once.
  Coordinator verifies `pytest --cov=skill_lens` (≥90%), `mypy`,
  `ruff check .` and `ruff format --check .` before acceptance.

## Review decisions

The owner chose repeatable filters, filtered counts, the existing JSON keys
and no health filter. Both independent Astra reviews passed. Accepted the
mixed-scope test: a Claude user entrypoint to a canonical project row matches
`--agent claude --scope project` and stays out of `--scope user`. Document
that scope describes the whole inventory row. Also test a missing root ID
and a depth-truncation warning using an injected index. Coordinator confirmed
that the baseline rejects `--scope` and saved unfiltered output for comparison.
