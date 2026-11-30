# Plan for Doctor suggestions (issue #5)

Status: Agreed

Authorization: The owner authorized planning, two independent approvals, a feature-branch freeze and push, implementation, two independent implementation reviews, and a PR to main for a later merge decision.

Reference: b054cefde24e3a41f33cda45db301201d83ab391

Risk and review: High because Doctor findings are a public JSON format reused by the TUI and diagnostic report. Both named critics review the plan and the implementation.

Expected child tasks: Five before corrections.

## Roster

- Coordinator: T3 Codex, GPT-6.2 Sol, high. T3 readback matches.
- Implementer: T3 OpenCode, Token Router DeepSeek V4.1 Flash 1017 Free, max.
  The owner explicitly selected this route after OpenCode showed that Token
  Harbour's 1017 entry is metered and has reasoning disabled. The T3 catalog
  exposes variant max on the Token Router route. Actual execution is pending.
- Owner-authorized implementer fallback for Token Router rate limits or
  unavailability: T3 OpenCode, River DeepSeek V4.1 Flash 1017, max. Both the T3
  catalog and local OpenCode configuration expose the River max variant.
- Both planning and implementation critics, selected by the owner:
  - T3 Grok CLI, Grok 4.7, high.
  - T3 MiniMax Code (mcode ACP), MiniMax M3.1 Flash thinking, xhigh.
- The model families indicated by the named routes are GPT, DeepSeek, Grok,
  and MiniMax. The owner selected this set. T3 catalog entries verify
  availability of the requested reviewer settings. Read back actual child
  configuration and distinguish it from provider confirmation.

## Outcome

Add advisory fix hints for [issue #5](https://github.com/Hazem-Samak/skill-lens/issues/5).
`skill-lens doctor --suggest` shows tips under findings in the terminal.
`skill-lens doctor --json` includes a nullable `suggestion` for every finding,
with or without `--suggest`. Doctor in the full-screen app shows the same
captured tip in the selected finding's details.

## Current state

- `cli.doctor` reaches the guarded live adapter through
  `core.doctor.run_doctor`. `build_doctor_report` constructs findings; the
  Rich renderer controls the terminal layout.
- `DoctorFinding` has seven serialized fields. Its report is also the nested
  `doctor` payload in diagnostic report JSON. The existing report and TUI
  contracts require the nested JSON and the Doctor screen's `J` document to
  match standalone Doctor JSON for identical inputs.
- The snapshot service already captures Doctor data before publication. The
  Doctor detail pane, the existing copy action, and raw JSON use this captured
  report. See [the U7 plan](2026-11-04-tui-u7-doctor.md) and
  [Phase 4 findings](../archive/PHASE4_FINDINGS.md).
- The existing budget check counts the aggregate length of valid Codex-reachable
  descriptions. A dangling link diagnosis identifies a broken entrypoint but
  provides no verified replacement target.

## Scope and steps

1. Add a nullable string `suggestion` to `DoctorFinding`. Serialize it on
   every finding through the existing model (including the nested diagnostic
   report JSON to preserve parity). Deserialize older data without the field
   as `None`. Preserve existing fields, finding order, and exit behavior.
2. Populate the field at the point where Doctor already has the evidence:
   - `malformed_frontmatter` with detail `missing_description` — add or fill
     the existing header. Text: `Add or fill in the description: field in the
     skill document's YAML header.`
   - `undecodable_skill` — `Save the skill document as UTF-8.` The diagnostic
     establishes invalid UTF-8. No filename or source encoding is inferred.
   - `codex_context_budget` — `Shorten Codex-reachable skill descriptions to a
     combined total of {budget} characters or fewer.` Format `{budget}` from
     `CODEX_CONTEXT_BUDGET_CHARS` with the same thousands separator as the
     finding. This is the threshold used by the diagnostic.
   - Other findings carry null. In particular, a broken link or cycle without
     a verified replacement target does not get a repair command. Permission
     problems do not get an access change. Malformed YAML and missing header
     reasons do not get the missing-description tip.
3. Add the opt-in human-output flag in `cli.py`. Keep default text snapshots
   intact. Add a defaulted keyword-only switch to `render_doctor`. Print a
   literal `Suggestion: <text>` immediately under each finding with a tip.
   In `--suggest` output show `Suggestion: Manual inspection needed.` for
   a null error or warning. A null informational finding needs no extra line.
   The JSON branch always emits canonical structured output and the existing
   `--fail-on` still runs after the output.
4. Display a literal `Suggestion: <text>` in the selected finding's details in
   `tui/doctor.py`. Use `Suggestion: (none)` for null, as for other nullable
   fields. The existing `y` action copies the same details, and `J` uses the
   same model serializer as the CLI. The screen reads the published snapshot.
   Reuse the existing selection, focus, scrolling, refresh and copy behavior.
5. Document the flag, nullable JSON field, and advisory behavior in `README.md`
   and `SKILL_LENS_SPECIFICATION.md`. Amend the report section of the spec to
   name the existing Markdown Doctor columns (Severity, Evidence, Rule, Code,
   Message, Path, Detail) in place of “every field,” and say that `report --json`
   includes suggestions through the nested `doctor` payload. Leave the Markdown
   renderer and layout intact.
6. In tests, reuse the existing read-only syntax-tree checks for
   `core/doctor.py` and exercise the CLI and TUI against synthetic data that
   actually reaches the suggestion paths.

Product files allowed are `skill_lens/models/doctor.py`,
`skill_lens/core/doctor.py`, `skill_lens/cli.py`, `skill_lens/render.py`,
`skill_lens/tui/doctor.py` and the two docs above. Test and fixture edits are
limited to Doctor, report and TUI-related cases affected by the contract.
There is no new dependency, registry rule, discovery pass, snapshot capture
logic, automated repair, runnable command, or Markdown report layout change.

## Acceptance

- Assert all three distinct finding codes and their exact suggestions with
  synthetic data. Patch the budget threshold and check that the finding and
  the tip use the same value. Assert null for a broken link, an informational
  finding, malformed YAML and a missing YAML header.
- Test model round-trip, including old finding payloads with an absent field.
  Check that plain JSON and JSON with `--suggest` are byte-identical and have
  the exact nullable field on every finding. The TUI `J` document matches
  canonical Doctor JSON for the same captured inputs, accounting for the CLI
  newline, and the nested diagnostic `doctor` payload has the same values.
- Verify default human output and exit statuses stay stable. Check ordering,
  literal output, JSON-only stdout and the interaction with `--fail-on`.
- Exercise the Doctor screen with a captured tip and a null finding. Assert
  the detail and copy text both show the hint or `(none)` as appropriate.
  Check raw JSON and use the existing captured-data tests to guard against
  live reads triggered by browsing.
- Exercise the real CLI with `--suggest` in text and JSON against a synthetic
  home that produces at least one concrete suggestion. Compare the target
  tree's bytes, symlink targets, and permissions before and after each mode.
  Exercise advice on the TUI target-preservation path and cover `core/doctor.py`
  with the existing read-only syntax-tree visitor. Mutation-check new or
  strengthened behavior guards, including that visitor's engine coverage,
  outside the reviewed worktree or with temporary test monkeypatches. Use
  synthetic home directories for all tests.
- Read exact snapshot and golden diffs before updating. Add only the Doctor
  JSON field to `tests/fixtures/golden/phase4/doctor_farm.json`,
  `tests/fixtures/golden/report/report_farm.json` and
  `tests/fixtures/golden/report/report_compare_claude_vs_codex.json`. Preserve
  default Doctor terminal and report Markdown snapshots.
- Required gates on baseline and acceptance: `pytest --cov=skill_lens`,
  `mypy`, `ruff check .`, and `ruff format --check .`. Both critics must pass
  each wave with zero unresolved blockers.

## Review decisions

Round 1 returned changes required from both critics. T3 configuration matched
both named routes and efforts. Provider-served identity was unverified. Both
review tasks completed and the worktree fingerprint matched the pre-review
fingerprint.

- Accepted Grok's and MiniMax's shared finding about the Markdown report. The
  spec will name the existing seven columns explicitly. Nested report JSON
  carries the same suggestion field as standalone Doctor JSON.
- Accepted Grok's filename and encoding findings, and MiniMax's filename
  suggestion. Advice refers to the skill document, which can be a lowercase
  directory document or a standalone Markdown file. A UTF-8 decode error
  proves that the input is not valid UTF-8.
- Accepted MiniMax's budget and null-details findings. The current diagnostic
  constant controls the advice, and a null TUI tip uses the existing placeholder.
- Accepted MiniMax's read-only finding. Test a home that produces a tip, and
  reuse the syntax-tree guard for the modified Doctor engine.
- Accepted the reviewers' matching notes on JSON parity, and their suggestions
  to pin manual-inspection output, the defaulted renderer option, concrete
  finding count, and the exact golden files.
- The issue's broken-link example cannot be filled from a known replacement
  path because the broken link has no verified target. The issue's budget
  example refers to a skill body, while the existing check sums descriptions.
  Both critics agreed with basing the output on the captured evidence.

Round 2 passed with zero blockers from Grok 4.7 High and MiniMax M3.1
Flash XHigh. Both completed in T3 Full access and Plan mode. The configured
routes and efforts matched the roster. Provider-served identity was
unverified. Both approved draft SHA-256
`5fdcd1b3035960d38d1d22ea84b2ab5527b28d1ea8815cad875c1cae6371362d`,
and the worktree fingerprint matched the pre-review fingerprint.

The second-round suggestions clarify the approved contract. When implementing,
append the optional model field, read it with a missing-key default, read the
existing budget at call time, and keep the renderer literal. The detail
formatter can place the new line after Detail. The Markdown column list
already decides where suggestions appear. The two rounds used four planning
review tasks.

## Implementation and review record

- OpenCode implemented the frozen plan on the feature branch using the
  requested Token Router DeepSeek V4.1 Flash 1017 Free route at max. T3
  confirmed the configured model, variant, Full access, and default
  interaction mode. The upstream identity and effort were unverified.
  The River fallback was unused.
- Grok passed the standards review and MiniMax passed the behavior and tests
  review with zero blockers. Both confirmed the diff SHA-256
  `d81dbcaaa7bb83e4259821d1b8549c49fbe3600fe6d710f384fbc591c0d24496`.
  Both were configured as named. T3 had no upstream identity readback.
  The coordinator verified matching worktree fingerprints before and after
  review and updated the CLI help text to mention manual inspection notices.
- The coordinator independently verified 1,599 tests passed, one test
  skipped on a case-insensitive filesystem, and 90.55% coverage on the
  reviewed worktree. Mypy checked 54 source files, and both Ruff gates passed.
  Doctor worked with Textual imports blocked on a synthetic home.
- The implementer reported nine detected mutations. MiniMax independently
  detected 12 mutations in temporary copies, including missing or hardcoded
  advice, JSON serialization and legacy parsing regressions, a disconnected
  CLI flag, changed null text, missing TUI detail, and a write in the engine.
  The changelog suggestion was outside the frozen scope. The renderer's
  loop suggestion addressed a possible future edit, so the reviewed code
  was retained.
- Seven tasks launched against the initial estimate of five. Two additional
  planning reviews confirmed the first-round corrections. All seven tasks
  completed with no pending child runs. The span from first planning dispatch
  to final independent report was about 2 hours 22 minutes. Provider token
  counts were unavailable.
