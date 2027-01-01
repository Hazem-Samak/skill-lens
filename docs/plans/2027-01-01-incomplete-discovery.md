# Plan: Prevent False Removals After Incomplete Discovery

Status: Agreed

Authorization: The owner requested [#68](https://github.com/Hazem-Samak/skill-lens/issues/68) using the same implementation system as #69 and #70. Use a dedicated branch, sole coordinator review and a pull request against main after acceptance. No merge requested.

Roster: Raycast Agents (Auto), active ChatGPT subscription. GPT-6.3 Astra High is coordinator and sole plan and implementation reviewer. GPT-6 Luna Max implements. The owner carried forward the same GPT-family, single-reviewer exception for this mission. The catalog confirms active Astra and Luna Max availability, not coordinator effort or provider-side execution. Dispatch pending.

Reference: d6d631d187559f24d9ba4dad1b8a2a952bd2004a

Risk and review: High. Access failures affect discovery, shared results, warning exits and saved comparisons. The coordinator checks failed paths, unaffected results and compatibility across platforms in place of separate critics.

Expected child tasks: One implementation task before corrections.

## Outcome

When Skill Lens cannot check a search folder, identify the incomplete part of the search. Do not describe a hidden skill as removed or a hidden problem as fixed. Continue reporting changes that can be established.

## Current State

On main at `e922c04ebb7562cf55026c6a83cadf67918ee98d`, the coordinator saved reports in temporary homes. Denying access to the Claude parent or Pi's intermediate group left scan with no unreadable paths, warning exit 0, no Doctor root warning and a false removal of foo. Denying access directly to the Claude skills root produced warning exit 1 and an unverified removal. An unrelated addition remained visible in all three cases.

In discovery, project candidate filtering and root probes can discard errors, directory listing errors can look empty, and the listing cache remembers only a truncation flag. The shared walk helper does not pass failures to discovery. Scan and Doctor consume UnreadableRoot records. The comparison engine checks report paths without opening them. See specification sections 4 and 6, Phase 2 findings on links, Phase 4 findings on unreadable skills, and the discovery cache and matrix/changes plans.

## Scope and Boundaries

- Product edits: `skill_lens/core/discovery.py`, `skill_lens/core/oscompat.py`, and only if necessary for truthful root warning text, `skill_lens/core/doctor.py`. Reuse existing report fields, comparison rules and warning thresholds. No schema, registry, precedence, sandbox, link traversal or dependency changes. No compare/why (#77), snapshot capture policy or unrelated parsing work.
- Tests: focused `tests/test_incomplete_discovery.py` and relevant cases in `tests/test_discovery.py`, `tests/test_discovery_cache.py`, `tests/test_changes.py`, `tests/test_scan_filters.py`, `tests/test_doctor.py` or `tests/test_windows_support.py`. Preserve existing assertions. Coordinator owns the plan and receipt. Report any need for wider scope first.

## Implementation Steps

1. Add failing regressions with saved reports before editing product code. Use temporary homes via mock_home or set_test_home and permission helpers with guaranteed restoration. Include deterministic injected failures.
2. Distinguish genuine absence or a non-directory from failed probes using operations that surface errors even when Path predicates suppress them. Do not prefilter inaccessible project candidates. A blocked parent should identify the affected configured search path, not the whole home.
3. Surface failed listings and recursive walk errors, including Windows junction metadata failures, without stopping healthy branches. Record the narrowest known affected subtree using its lexical path and owning agent and root. Fall back to the searched base if needed. Distinguish permission failures, generic I/O failures and depth truncation without guessing a cause.
4. Preserve cancellation, filtering, exclusions, depth and link rules, per-call caching and separate diagnostics for each sharing agent. Keep transient probe errors retryable. Replay actual paths and details on cache hits, not a blanket truncation. Cover ordinary and budgeted discovery.

## Acceptance

- Test denied parent, denied root and denied intermediate Pi folder with a saved JSON report. Check scan's unreadable records, warning exit 1, Doctor warning, nested report evidence and unverified changes. Verify an inaccessible saved side too. No false verified removal, addition or fixed finding from hidden data. A true change in a readable sibling of the same root remains verifiable.
- Check absent optional folders, a genuine removal, a project path, shared roots, OpenCode and standard recursive walks, and a failed listing after a successful probe. Protect existing alias, coverage, depth, cache, platform, cancellation and sandbox tests. Exercise both raised access errors and false-returning path predicates across the supported Python range.
- Show new tests detect old behavior and deliberate breakage of the root and walk guards, then restore and retest. Never use live skills or regenerate snapshots without review.
- Coordinator checks the full diff and runs `pytest --cov=skill_lens`, `mypy`, `ruff check .`, `ruff format --check .` and `uv lock --check` before accepting, committing and opening the PR.

## Review Decisions

Accepted under the owner's sole-reviewer instruction. A scan-only fix or a warning for the whole recursive root would not preserve unrelated removals. Report the failed group itself when known. Keep the four-argument project root expansion interface used by test isolation. Preserve genuine missing-root behavior and per-agent error replay. Existing saved-report path matching already handles incomplete subtrees, so comparison changes are not planned.

Baseline reuse under implementation loop step 1: the verified #70 head and merged main have identical Git tree ID `efdabfce9d5289fa2df50b593e861b367810cbff`. The same session's Python 3.11.16 environment, commands, file checksums and logs were checked. Baseline: 2,434 passed, 12 skipped, 90.76% coverage, type, lint, formatting and lock checks passed. Only this plan is added before implementation.

## Execution Receipt

Raycast accepted two launches using the active subscription's exact GPT-6 Luna ID with Max effort. The first implemented the plan. The second corrected the coordinator's findings because the original session could not resume after reaching its transcript limit. Both finished. Separate worker settings and provider confirmation were unavailable. About 49 minutes elapsed from the reference commit to the correction report. Token counts were unavailable.

The implementer reported that disabling the failed-root guard broke the parent test and dropping walk errors broke the standard and OpenCode cases. Both mutations were restored. The first focused run had 299 passes and 11 skips. The correction run had 258 passes and 6 skips on a different selection.

The coordinator reproduced three issues: a temporary listing failure lost its cause, a failed path check prevented another agent from retrying, and Doctor claimed a hidden folder existed without evidence. The three new regressions failed before correction. After correction the coordinator verified that the second agent found the skill after either temporary failure, only the first agent reported the original error, and Doctor no longer asserted existence.

In separate saved-report checks, blocking the Claude parent, the Claude root or a nested Pi group gave warning exit 1 and an unverified hidden skill. A genuine removal and addition remained visible, including beside the blocked Pi group. Final suite results belong in the pull request.
