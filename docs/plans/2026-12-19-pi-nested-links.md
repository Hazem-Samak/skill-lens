# Discover nested Pi skill links without following cycles

Status: Agreed
Authorization: The owner requested a separate branch, reviewed plan, implementation and reviewed PR for each open bug, including [#35](https://github.com/Hazem-Samak/skill-lens/issues/35). Leave the PR open for the owner's decision.
Roster: Change Reviewer coordinates and reviews. Bob the Coder implements in the user-selected OpenBot sessions.
Reference: e96f0e82beec3c015903ba8c7a34849a9413fba5
Risk and review: High. A link can point outside the skill tree or back to an ancestor. Review termination, depth and read boundaries separately from identity and diagnostics.
Expected child tasks: One implementation assignment followed by independent verification and PR review.

## Reproduction on `f3bcff1`

In a temporary home I created a valid real/SKILL.md and a directory link at .pi/agent/skills/group/link. Pi had zero matching entries. The Pi root pass only considers immediate children. The shared oscompat walker intentionally does not descend into directory links or Windows junctions.

## Decision and limits

[Pi's upstream loader](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/src/core/skills.ts) checks link targets, recursively handles directories, stops at an exact SKILL.md, and considers standalone Markdown only at the root. Preserve Skill Lens's existing stricter limits. The requested fix covers links directly naming a skill folder at any allowed depth. Do not start crawling arbitrary linked directory trees or change global walk behavior. Document that linked containers without a skill marker are outside this fix. Leave the optional registry redesign out of this bug.

## Implementation

1. Limit the change to Pi in `core/discovery.py::_list_recursive_entries`. Preserve the direct-root handling, root-only Markdown qualification including the byte limit and cancellation, and Pi's distinct listing cache policy. Do not enable followlinks in the shared walker. Reuse the directory-link checks for direct children where practical without processing them twice.
2. On eligible nested steps inspect both dirnames and filenames for links, since broken or cyclic links can land in filenames. Use the existing platform helper for junctions. Never process hidden children, node_modules, or children below a directory already accepted as a skill or unreadable. Check cancellation while iterating and use stable ordering. Prune linked directories before walking further. Keep the existing visited-real guard for actual directories.
3. At a permitted depth, accept links to a directory containing exact SKILL.md or an unreadable target under the existing policy. Keep the original link path and directory flag. Let the existing canonical merge retain multiple aliases while parsing and accounting once per target. Retain safe diagnostic entries for dangling or unresolvable links as for root links, catch resolution loops and races, and skip ordinary non-skill ancestor links. Never treat a nested loose Markdown link as a skill. A linked SKILL.md in a real directory still names that containing skill.
4. Calculate child depth relative to the Pi root. Accept a leaf at depth 16, never inspect targets at 17, and preserve the existing truncation disclosure for a pruned level. Keep project, global and shared Pi roots consistent. Do not alter OpenCode, generic recursion or global link handling.

## Proof and review

- Add portable temporary-home tests using existing link helpers. Assert the exact Pi hit, original path, canonical target, alias retention and successful resolution. Cover a direct link plus a nested alias in one scan, a nested-only target, shared and project roots, and one captured session with the expected byte total.
- Exercise dangling, self-cycle, mutual cycle, ancestor link, unreadable directory, hidden path, node_modules, case mismatch on case-sensitive systems, nested standalone Markdown and a link below a skill. Verify an unrelated valid sibling remains visible. Include a platform-specific junction check where available.
- Extend depth controls around 15, 16 and 17 and verify truncation and cancellation. Recheck `tests/test_stage_c_repairs.py`, Pi cases in `tests/test_stage_d_repairs.py`, discovery cache and snapshot budget regressions.
- Mutation controls: omit nested link inspection, skip filename-side broken links, dereference the displayed alias, accept nested loose Markdown, inspect children before stopping at a skill, or reject an exact-cap link. Never run a deliberately unbounded traversal.

## Acceptance and handoff

- Reproduce the failing cases on the base in isolated temporary homes. Use `set_test_home`, sandbox fixtures and a non-root account. Keep targets read-only during the operation. No live home or network in tests.
- Run the relevant focused tests, and exercise the named mutation controls. Reintroduce each fault separately in a disposable copy, identify which test fails, restore and rerun. Check the final diff for unrelated edits, including changes to golden files.
- On the final branch run `pytest --cov=skill_lens`, `mypy`, `ruff check .` and `ruff format --check .`. Report counts, coverage, platform skips, failures and the exact head. Do not mask failures with retries or wider tolerances.
- Recheck current main and competing branches. Keep other agents' changes intact. After independent review, open one PR against main linking the issue, inspect the published diff and platform checks, and leave the merge to the owner.
