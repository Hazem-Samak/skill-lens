# Plan: Find every copy named by a diff query (#30)

Status: Agreed
Authorization: Owner requested a reviewed plan, implementation and PR for [#30](https://github.com/Hazem-Samak/skill-lens/issues/30).
Roster: OpenAI GPT-6.3 Astra High coordinates and reviews (two fresh Astra High contexts, same family); Token Harbor DeepSeek V4.1 Flash 1214 Max implements and self-checks. Native OpenCode dispatch; settings requested, provider confirmation recorded separately if available.
Reference: 7e2b6cd18cfff2bd7bace21cc88f4dbcc7bf3065
Risk and review: High (public reports, identity and variant ordering). Review alias coverage and baseline correctness separately from compatibility and snapshot safety.
Expected child tasks: five assignments, including two plan and two final review assignments shared across issues, before corrections.

## Outcome and evidence

On `f39a8b9`, two different folders declaring `real-name` give Codex two
candidates, both labelled A, and `diff real-name` finds zero copies.
`core/discovery.py::_merge_entries` preserves all hits but keeps the first
name. `core/diff.py::build_diff_report` filters solely on that name.
`labels_for_entries` subsequently partitions by that same field. Merely
widening the filter leaves two baselines labelled A.

## Implementation contract

1. In `skill_lens/core/diff.py`, select in discovery order by exact,
   case-sensitive match on any of: stored name, nonempty parsed frontmatter
   name, or entrypoint alias. Use `core.lookup.entrypoint_alias` on each
   hit with its own `is_file`; cover paths without hits using entry metadata.
   Directories ending in `.md` retain the suffix. Never infer aliases from
   resolved targets or compare substrings. Match once per merged entry even
   when several paths and fields agree. Do not follow a second name from a
   matching copy to unrelated copies. Keep the actual stored paths.
2. Extend `core/discovery.py::labels_for_entries` with an optional keyword
   grouping name for a single query. Pass it from diff and from
   `core/resolver.py::_assign_variant_labels` for the candidates of one
   `resolve_skill` query. Reuse existing canonical keys, valid-with-hash
   eligibility, entry-wide scope, discovery order, equal-hash grouping and
   A–F limit. Keep the resolver's first-labelled-path convention per canonical
   copy. Preserve the existing default for `scan` and its consumers.
3. Keep lookup independent of agent controls. `why` may have a narrower
   candidate set by agent policy; `scan` groups by stored inventory name.
   Identical groups must yield identical letters. Different groups can have
   different letters: one inventory row cannot represent every alias group.
   Do not relabel unrelated rows, change resolution states, or merge groups
   transitively. Use the existing first A baseline, including invalid-copy,
   unreadable, missing-baseline and truncation rules.
4. Apply the same selection before captured-file validation. Frozen calls
   use only captured bytes and validate **all** matched keys. No extra reads,
   walks, changes to `snapshot_diff` query selection, or changes to public
   fields, exit codes, existing goldens or snapshots. Update only the diff
   command description in specification §6 to explain lookup and grouping.

## Acceptance and verification

- Add focused tests in `tests/test_diff_identities.py` and/or
  `tests/test_phase3_gate.py`. Use synthetic homes and cross-platform link
  helpers. Drive the real CLI including JSON. Assert actual changed lines,
  order, paths and labels against `why` for differently named folders.
- Prove a non-first alias works, multiple matches yield one copy, a standalone
  file uses its stem, and a `.md` directory cannot be found by stripping its
  suffix. Check a negative name, scope priority, equal hashes, and an invalid
  or unhashed participant. Exercise frozen parity after disk changes and the
  missing captured key guard. Retain all original folder-name fixtures.
- Check Phase 2 F-02/F-16 and Phase 3 D-03 regressions, resolution index,
  live single-read, session parity, JSON and rendering. Demonstrate the new
  tests fail under deliberate matching and grouping regressions, then restore.
  Implementer reviews once, fixes defects and reports checks. Coordinator
  runs `pytest --cov=skill_lens` (≥90%), `mypy`, `ruff check .` and
  `ruff format --check .` before acceptance. No snapshot regeneration.

## Review decisions

Both independent Astra reviews passed. Accepted their overlapping-name
case: a folder matching another copy's declared name must include both
without pulling in unrelated aliases, changing scan labels or changing the
folder-key selection in `snapshot_diff`. Coordinator confirmed a later DSH
alias resolves in `why` while the baseline diff returns `found=false`.
Keep the specification edit within the diff inputs section so adjacent
compare and scan work can merge independently.
