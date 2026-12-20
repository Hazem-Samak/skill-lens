# Plan: Compare the skills each agent resolves (#31)

Status: Agreed
Authorization: Owner requested a reviewed plan, implementation and PR for [#31](https://github.com/Hazem-Samak/skill-lens/issues/31).
Roster: OpenAI GPT-6.3 Astra High coordinates and reviews (two fresh Astra High contexts, same family); Token Harbor DeepSeek V4.1 Flash 1214 Max implements and self-checks. Native OpenCode dispatch; settings requested, provider confirmation recorded separately if available.
Reference: 3d59135b2e4ba48cd6e78d49d777014c47439925
Risk and review: High (resolution, config, public output and captured state). Review identity and outcome semantics separately from compatibility, consumer safety and tests.
Expected child tasks: five assignments, including two plan and two final review assignments shared across issues, before corrections.

## Outcome and evidence

`core/compare.py` at `f39a8b9` groups by first folder name, prefers any
shared canonical path and otherwise compares the first discovered copies.
A synthetic project reproduced two false `shared` results: Claude's personal
winner differs from the project copy linked into Codex, and Claude disables
`deploy` while Codex still loads it. `why` already reports the right states.

## Implementation contract

1. Keep validation before discovery, current argument order, index reuse
   and `run_compare`'s index home/cwd. In `skill_lens/core/compare.py` use
   `resolver.lookup_names_for_entry` for each selected agent's hits. Compare
   the sorted union of actual lookup names, including all hybrid names, file
   aliases and frontmatter-only identities. Do not add a folder-only row for
   a frontmatter-only agent. Resolve each relevant agent/name once through
   `resolve_skill` using the same index and registry. Build one candidate
   lookup per live comparison; reuse the frozen index lookup. Resolve controls
   once per live agent. Avoid per-name index scans; map candidates to source
   entries by their actual paths for traversal metadata. Never rank anew.
2. Use a single ACTIVE winner's actual entrypoint and canonical path. Ignore
   SHADOWED and UNSEARCHED candidates. Exclude DISABLED and INVALID candidates
   from availability; if they leave no effective copy for that agent, explain
   the exclusion in `notes`. With only one available side use `only_a` or
   `only_b` and null opposite paths. With neither, omit the row. Preserve
   resolver eligibility for unknown vendor loadability; equality describes
   verified content, never a new vendor policy.
3. For AMBIGUOUS or COEXISTS headlines (including ACTIVE alongside COEXISTS),
   do not select a representative winner or infer one-sided absence. Omit
   that name from relation counts and give an explicit note identifying the
   name, affected agent(s), state and `why` follow-up. Make exclusions visible
   even in a notes-only report: adjust `render.py::render_compare` and
   `tui/compare.py` where necessary so they show notes and avoid claiming
   nothing is installed. Preserve the genuinely empty display.
4. Compare complete, verified winners only. Same canonical copy or identical
   non-null hashes remain `shared` (Phase 4 C-01); different verified content
   is `diverged` and merits the existing diff hint. Preserve legacy `diverged`
   and exact unverifiable notes for incomplete/unhashed winners, including
   shared canonicals. Use the selected copies for diagnostics. Keep ordering
   deterministic, mirrored on reversal, and render untrusted names literally.
5. Add keyword-only resolved control input through builder and wrapper.
   `core/snapshot.py::snapshot_compare` must pass captured controls, with
   captured disabled-name fallback for legacy snapshots like `snapshot_why`.
   Keep existing bare frozen-index plus registry calls working with neutral
   controls where no configuration was supplied. Never consult live settings,
   registry, paths or skills for frozen requests. Retain the missing-registry
   guard. Keep `core/report.py` on one discovery pass and the same builder.
6. This issue supersedes the older disabled-availability instruction in
   `FULL_SCREEN_TUI.md` §21. Update that narrow contract and specification
   §6 compare text. Keep the existing four relations and all JSON keys,
   types, exit codes and pinned goldens/snapshots. Approved value changes:
   effective names, rows, relations, paths, counts and explanatory notes for
   the above cases, including embedded reports. Update the stale empty-entry
   docstring in `models/compare.py`. No registry, policy, capture
   algorithm or public model changes. No blind fixture updates.
7. Limit `core/config.py` edits to enforcing the explicit sandbox ceiling
   on configuration ancestors for both live resolution and captured path
   collection. For a cwd inside a sandbox, stop at the nearer of the existing
   project boundary and sandbox (inclusive), even without a marker or with
   one above the sandbox. Preserve OpenCode's existing sandbox rule. Do not
   change unsandboxed policy, discovery or unrelated #34 behavior. Surface
   relevant control warnings for malformed/unreadable config once per agent
   in notes without leaking file contents. Keep clean farm fixtures intact.

## Acceptance and verification

- In `tests/test_compare.py` or `tests/test_effective_compare.py`, reproduce
  both failures and compare against `why`, reversing sides and varying order.
  Check selected paths as well as relations, alias/hybrid identity, an ignored
  disabled contender with an enabled fallback, both disabled, invalid-only,
  ambiguous and coexisting cases, and real CLI JSON and notes-only rendering.
  Check controls and lookup reuse. Preserve incomplete-tree and equal-content
  tests. Check one-pass `report` parity and the captured result after config
  mutation, forbidding live reads. Use synthetic homes and portable link helpers.
- Allow targeted additions in `tests/test_session_snapshot.py`,
  `tests/test_tui_compare.py` and `tests/test_report.py`. In
  `tests/test_stage_c_repairs.py` replace the obsolete Pi compare assertion
  for `standalone` with the actual declared `standalone_skill` identity,
  proving the stem remains available to inventory/diff and `.md` directory
  names remain intact. Inspect any other old assumption before changing it.
- Demonstrate deliberate regressions to winner selection, controls and frozen
  behavior fail tests; restore and rerun. Implementer self-reviews and fixes
  once. Coordinator verifies `pytest --cov=skill_lens` (≥90%), `mypy`,
  `ruff check .` and `ruff format --check .` before acceptance.
- Prove a synthetic parent Claude override is never read for a sandboxed
  comparison without a project marker. Check live, embedded report, captured
  paths and frozen parity, including a nearer in-sandbox override. Test legacy
  disabled-name fallback and empty controls without live reads.

## Review decisions

- Resolved the first critic's concern about distinct paths: the owner
  explicitly chose verified content equality, preserving Phase 4 C-01.
  Adopted the control-confidence warning suggestion.
- Reproduced the second critic's sandbox concern: an override one folder
  above an isolated home disabled `deploy` with no `.git` marker. Accepted
  the narrow ancestor limit and tests above. The broader unsandboxed
  behavior and duplicate user settings are tracked separately in #34.
- Both fresh targeted reviews passed. Include their test suggestions:
  exercise markers above and inside the sandbox, and check malformed and
  unreadable settings produce one warning per affected agent without contents.

## Review correction: comparison output and sandbox boundaries

This amendment retains the contract frozen at
`da1152a58914b4f31d4847b3d78d6b0778c25f91`. The owner requested fixes for
review blockers. Both implementation reviewers identified the following
gaps; coordinator reproductions confirmed them. These corrections apply
only to the comparison data and the explicit sandbox ceiling above.

- Use the discovery location for live controls, including direct and
  embedded builders called with a relative working directory. When an
  outside alias points into a sandbox subfolder, walk the actual in-sandbox
  ancestors for collection and evaluation. Test conflicting outside settings
  and forbid reads of them. Preserve frozen isolation and unsandboxed policy.
- Keep absolute home paths out of comparison warnings. Use a concise
  path-free warning or home-relative path without filesystem reads.
- The literal rendering requirement in step 4 includes the comparison rows
  and notes in `skill_lens/presentation/report.py` and `skill_lens/tui/compare.py`.
  Allow narrow display sanitation there for control characters in declared
  names and diagnostics. Preserve exact JSON names, Markdown escaping,
  normal formatting, and other report sections. Test actual escaped YAML
  control characters through the report and TUI display boundaries.
