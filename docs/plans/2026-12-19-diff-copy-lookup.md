# Find and label all copies matching a diff query

Status: Agreed
Authorization: The owner requested a separate branch, reviewed plan, implementation and reviewed PR for each open bug, including [#30](https://github.com/Hazem-Samak/skill-lens/issues/30). Leave the PR open for the owner's decision.
Roster: Change Reviewer coordinates and reviews. Bob the Coder implements in the user-selected OpenBot sessions.
Reference: 46487563f772998b9dede1272adc3a8080ba64fc
Risk and review: High. A broader lookup can silently select the wrong baseline. Verify membership, variant order, frozen reads and compatibility separately.
Expected child tasks: One implementation assignment followed by independent verification and PR review.

## Reproduction on `f3bcff1`

In a synthetic home I created .codex/skills/first and .agents/skills/second with the same declared name real-name and different bodies. Diff returned found=false. In core/diff.py the filter compares only the first stored name. The existing labelling helper in core/discovery.py also groups by that name, so widening the filter alone would create competing A baselines.

## Contract

- A diff query denotes all discovered copies for that exact, case-sensitive name. Match the stored name, the nonempty parsed frontmatter name or an entrypoint alias. Keep one result per canonical entry in discovery order. A match through one alias does not expand the query to other names on that entry.
- Example: folder first declares real-name, folder real-name declares extra, and folder third declares extra. Query real-name returns first and real-name only. Query extra returns real-name and third. This is inventory comparison, independent of which agent is enabled.
- Preserve the public JSON shape, stored paths, exit codes, existing folder-name examples and pinned snapshots. Keep inventory labels grouped by stored name. For a single query use one variant group across the selected entries. An agent's why report may restrict the candidate set, but the same ordered set must produce the same letters.

## Implementation and review

1. In `build_diff_report` use a side-effect-free membership predicate before checking captured files. Derive each hit's alias with `core.lookup.entrypoint_alias` using that hit's file flag. For stored paths without hit records use the entry's file metadata. A directory ending in .md keeps the suffix, a file uses its stem. Never infer a name from a link target, reparse YAML or access live paths for lookup.
2. Allow `labels_for_entries` to take an optional query group while preserving default behavior. Use it for diff and `core/resolver.py::_assign_variant_labels` for one why query. Preserve canonical keys, variant eligibility, scope order, discovery tie-breaks, equal-content grouping and the A through F limit. Keep only the first A as baseline. Preserve current behavior for invalid, incomplete and unreadable copies, truncation and missing baseline.
3. Keep `snapshot_diff`'s existing choice of query. For any query on a frozen index, demand all matched captured keys and use their bytes exclusively. A missing key must fail even if another copy has the same hash. Check CLI help or the diff section of the spec for stale folder-only language. No new switches, resolver policy or registry edits.
4. Work independently on the assigned issue branch. The other linked branch contains a separate team's plan. Do not fetch code from it into this change or update it.

## Proof

- In focused diff tests drive the CLI and builder on the reproduction. Assert both copies, one baseline, actual removed and added lines and labels matching why. Exercise a non-first link alias, multiple matching fields on one entry, the overlapping-name example, a case mismatch, a standalone stem and an .md directory.
- Check project versus personal scope, identical bodies, invalid participants and an unrelated scan row. Compare a frozen report before and after modifying disk with reads forbidden. Delete one captured map key in a test and assert a clear failure.
- Preserve existing phase 2/3 tests, resolution index behavior and pinned CLI/JSON/TUI results. Mutation controls: remove each new match source, strip all .md suffixes, label each stored name separately in diff or why, expand aliases transitively, or skip captured-key validation. Assert a focused failure for each.

## Acceptance and handoff

- Reproduce the failing cases on the base in isolated temporary homes. Use `set_test_home`, sandbox fixtures and a non-root account. Keep targets read-only during the operation. No live home or network in tests.
- Run the relevant focused tests, and exercise the named mutation controls. Reintroduce each fault separately in a disposable copy, identify which test fails, restore and rerun. Check the final diff for unrelated edits, including changes to golden files.
- On the final branch run `pytest --cov=skill_lens`, `mypy`, `ruff check .` and `ruff format --check .`. Report counts, coverage, platform skips, failures and the exact head. Do not mask failures with retries or wider tolerances.
- Recheck current main and competing branches. Keep other agents' changes intact. After independent review, open one PR against main linking the issue, inspect the published diff and platform checks, and leave the merge to the owner.
