# Count enabled Codex descriptions in Doctor

Status: Agreed
Authorization: The owner requested a separate branch, reviewed plan, implementation and reviewed PR for each open bug, including [#33](https://github.com/Hazem-Samak/skill-lens/issues/33). Leave the PR open for the owner's decision.
Roster: Change Reviewer coordinates and reviews. Bob the Coder implements in the user-selected OpenBot sessions.
Reference: 71679219814c217a4fac0604b4e5a1874b95ab1d
Risk and review: Medium. Check aliases, configuration failures and parity between live and frozen reports.
Expected child tasks: One implementation assignment followed by independent verification and PR review.

## Reproduction on `f3bcff1`

In a temporary home I created two distinct copies named `big` under `.codex/skills` and `.agents/skills`, each with a 5,000-character description. Both absolute SKILL.md paths were disabled in `.codex/config.toml`. The control matcher returned true for each but Doctor still counted 10,000 characters and warned.

## Scope decision

[Codex's skills documentation](https://developers.openai.com/codex/skills) allows two distinct skills with the same name to appear. The registry does not establish a single winning root. Do not invent shadowing by name or by equal content. Count a canonical copy at most once across aliases. A copy with no enabled Codex path contributes nothing. Keep the existing approximate threshold, severity, code, message shape and JSON contract.

## Implementation

1. In `core/doctor.py`, trace `run_doctor`, `build_doctor_report` and the combined report caller in `core/report.py`. Allow an optional keyword for pre-resolved controls. For live calls, resolve Codex once using the effective index home and cwd and the supplied registry or default registry. Do not silently restore Codex when a supplied registry omits it. Avoid extra discovery and per-skill config reads.
2. In `_codex_budget_findings`, keep the valid parse and nonempty description checks. Consider only hits with agent ID codex. Test each hit's actual entrypoint and the canonical path through `ResolvedAgentControls.is_codex_path_disabled`. Include the entry once if any Codex hit remains enabled. A clean non-Codex alias must never undo a disable. Reuse existing path normalization, including Windows and directory/document forms. Preserve fallback behavior for absent or malformed config. Do not interpret unknown controls as explicit disables.
3. In `core/snapshot.py`, supply the previously resolved Codex controls from the captured config for both Doctor calls. Preserve fresh validation of settings bytes, resolved controls and both reports before publication. Do not resolve from live disk when supplied an empty captured control set. Browsing an existing generation must use its stored report.
4. Verify CLI Doctor, combined report and the captured view agree. Keep neutral controls for a legacy frozen index without captured settings. Preserve stable ordering, no registry policy changes and no changes to unrelated diagnostics.

## Tests and review

- Extend `tests/test_doctor.py` for both disabled, one disabled, enabled again, exactly 8,000 and 8,001 characters. Check reported count and exact total. Include two distinct enabled copies with the same name, one canonical copy reached through aliases, an unrelated agent, an invalid description and a registry without Codex.
- Include disabled directory and document paths, aliases with a canonical disable, and an enabled alias where the existing matcher allows it. Assert the real matcher's behavior before comparing Doctor totals.
- In `tests/test_session_snapshot.py`, use a captured disable, make live fallback fail, and exercise both validation and browsing. A config change during capture must still invalidate the result. A later change must leave the published snapshot stable until refresh.
- Mutation controls: count disabled entries, drop all same-name copies after the first, charge each hit, switch the threshold to inclusive, or bypass captured controls. Each must fail a focused assertion.

## Acceptance and handoff

- Reproduce the failing cases on the base in isolated temporary homes. Use `set_test_home`, sandbox fixtures and a non-root account. Keep targets read-only during the operation. No live home or network in tests.
- Run the relevant focused tests, and exercise the named mutation controls. Reintroduce each fault separately in a disposable copy, identify which test fails, restore and rerun. Check the final diff for unrelated edits, including changes to golden files.
- On the final branch run `pytest --cov=skill_lens`, `mypy`, `ruff check .` and `ruff format --check .`. Report counts, coverage, platform skips, failures and the exact head. Do not mask failures with retries or wider tolerances.
- Recheck current main and competing branches. Keep other agents' changes intact. After independent review, open one PR against main linking the issue, inspect the published diff and platform checks, and leave the merge to the owner.
