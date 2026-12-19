# Compare effective skills using each agent's resolution rules

Status: Agreed
Authorization: The owner requested a separate branch, reviewed plan, implementation and reviewed PR for each open bug, including [#31](https://github.com/Hazem-Samak/skill-lens/issues/31). Leave the PR open for the owner's decision.
Roster: Change Reviewer coordinates and reviews. Bob the Coder implements in the user-selected OpenBot sessions.
Reference: 23478e97121e075e2e21ae13dacc25d92f48d7f7
Risk and review: High. A misleading shared result conceals different active instructions. Review identity, controls, selected paths, output compatibility and isolation separately.
Expected child tasks: One implementation assignment followed by independent verification and PR review.

## Reproduction on `f3bcff1`

In a temporary Git project Claude selected the personal shared-loser copy and shadowed the project copy. Codex selected the project copy through a link. Compare displayed shared and gave Claude the losing path. Changing Claude's skillOverrides to off produced DISABLED in why and still shared in compare. The raw name map and any-common-path check in core/compare.py bypass resolution.

## Output contract

Keep the four existing relations and every public field, type, exit code and pinned golden. Correct the values of names, selected paths, rows, counts and notes in compare and its embedded report. Do not introduce a disabled relation or a new JSON field. If a pinned output would have to change, stop for review before changing it.

| Effective result for a name | Report |
| --- | --- |
| Both agents have one active winner with verified equal content | shared, even at separate paths, preserving the identical-copy test |
| Two winners with different verified content | diverged, with the existing diff suggestion |
| Incomplete or unverifiable selected content on both-sided comparison | Keep the conservative diverged classification and current reason, never claim equality or verified text differences |
| One active side and no available copy on the other | only_a or only_b with null fields on the missing side |
| Neither available | Omit the row, explain disabled or invalid exclusions in notes |
| Either side has an ambiguous or coexisting result | Omit from counts and give a note naming the agent, skill, state and why command. Never select a convenient representative |

## Implementation

1. Validate agents before I/O. Use a single discovery index and registry in `build_compare_report` and the combined report. Enumerate names for each agent through `lookup_names_for_entry` using real hits. Include every valid hybrid alias but no synthetic folder row for frontmatter-only identity. Deduplicate names per side. Use one live candidate lookup or the supplied frozen lookup, one control resolution per live agent and at most one `resolve_skill` per relevant name and agent.
2. Select by headline and candidate state, including COEXISTS even when another candidate says ACTIVE. Ignore shadowed and unsearched paths. A disabled contender must not mask another actual active winner. Use the resolving installation's path and canonical path and match to the selected source entry for completeness and hash, with no first-entry fallback. Compute all notes and counts from those same decisions. Keep deterministic sorting and mirror reversal.
3. Accept optional captured controls through builder and wrapper. Have `snapshot_compare` supply snapshot controls, display data where needed, and legacy disabled-name fallback as in `snapshot_why`. For a bare frozen index with registry and no config use explicit neutral overrides. Preserve the missing-registry error. No live fallback, file probes or config reads in frozen comparisons.
4. Prevent new live control reads outside the explicit sandbox even before #34 lands. If necessary add only a minimal sandbox clamp in the existing shared ancestor helper for capture and resolution. Keep broader home policy and duplicate config fixes on #34. Verify integration with that branch separately and flag overlap. Surface actionable control errors once per agent without config contents. Avoid unrelated empty notes on clean comparisons.
5. Check `render.py` and `tui/compare.py` for early empty-result returns. Show notes-only results without saying nothing is installed. Preserve true empty output, literal rendering and JSON parity. Update stale compare documentation, including the TUI contract for disabled rows. Keep model fields unchanged. Work independently of the other team's linked branch.

## Verification

- Add fixtures for both reproductions, including different discovery order and reversed agents. Assert why winners, displayed and canonical paths, counts, notes and CLI JSON. Exercise alias and declared names, disabled-with-alternative, both disabled, invalid, ambiguous, coexisting, distinct equal copies and unverifiable content at the same path.
- In the existing Pi standalone case use the declared standalone_skill name for compare, while scan and diff still find the stem. Keep .md directory checks. Verify the notes-only CLI and TUI render untrusted names literally. Test malformed controls without leaking contents.
- Check candidate lookup and control call counts, one-pass combined report, parent settings above the sandbox, no-marker and in-project cases, legacy captured controls and frozen parity after deleting or changing live files. Confirm the frozen route fails if it attempts disk access.
- Mutation controls: pick the first candidate, accept a common loser, ignore disables, drop a later alias, choose one coexisting skill, trust an incomplete winner, ignore frozen controls, or hide notes on an empty result. Each must fail the intended test. Check the patch against #34 before recommending merge order.

## Acceptance and handoff

- Reproduce the failing cases on the base in isolated temporary homes. Use `set_test_home`, sandbox fixtures and a non-root account. Keep targets read-only during the operation. No live home or network in tests.
- Run the relevant focused tests, and exercise the named mutation controls. Reintroduce each fault separately in a disposable copy, identify which test fails, restore and rerun. Check the final diff for unrelated edits, including changes to golden files.
- On the final branch run `pytest --cov=skill_lens`, `mypy`, `ruff check .` and `ruff format --check .`. Report counts, coverage, platform skips, failures and the exact head. Do not mask failures with retries or wider tolerances.
- Recheck current main and competing branches. Keep other agents' changes intact. After independent review, open one PR against main linking the issue, inspect the published diff and platform checks, and leave the merge to the owner.
