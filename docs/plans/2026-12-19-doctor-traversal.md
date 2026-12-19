# Doctor should warn only about the path a root actually used

Status: Agreed
Authorization: The user requested a reviewed plan on a linked branch for [#29](https://github.com/Hazem-Samak/skill-lens/issues/29). Implementation is separate.
Roster: Change Reviewer, current OpenBot session settings. The user chose sole review for this plan. Select implementation and final review roles separately.
Reference: 90e127744b3d3ed0c226c4852ae69a42d1e5570b
Risk and review: Normal. This corrects warning attribution, without changing how paths resolve or which directories are searched.
Expected child tasks: Zero for planning. One implementer and one final reviewer expected later.

## Outcome

When two agents reach the same skill, Doctor should warn only about the root whose own path crosses a directory named `node_modules`. Either discovery order must give the same attribution and show the risky path.

## Current state

Reviewed against main at 42e7942def6e61a64da43f0727b18184cb7d85b6.

- In `skill_lens/core/discovery.py`, `_merge_entries` groups paths pointing to the same target. It keeps the first path on the entry. `_union_hits` preserves each root's own path on its hit.
- In `skill_lens/core/doctor.py`, `build_doctor_report` passes the index to `_traversal_findings`. The latter tests and displays the first path for every hit. A clean first path hides the warning. A risky first path implicates clean roots too.
- The traversal tests in `tests/test_doctor.py` cover isolated roots. Neither mixes clean and risky paths to one target.

## Implementation steps

1. In `tests/test_doctor.py`, add the cases below first with `traversal` in each test name. Run `pytest -q tests/test_doctor.py -k 'traversal or node_modules'` and confirm both mixed cases fail for the stated reasons.
2. In `_traversal_findings`, remove the entry-level filter. For each hit, skip it unless `_TRAVERSAL_MARKER in Path(hit.entrypoint_path).parts`. Only then check and record the existing `(hit.agent_id, hit.root_id)` key. Keep the set across entries. Pass `hit.entrypoint_path` to `paths.display` for the warning. Align the docstring with one warning per affected agent/root pair.
3. Keep the current message template, skill name, warning fields and report sorting. Limit product changes to that function. Leave discovery, registry, cache, shared path formatting and output schema alone. No new filesystem walk or symlink resolution for classification.

## Acceptance and regression cases

Use a temporary mock home. Build two single-hit entries with the same canonical target, merge them in each specified order with `_merge_entries`, and assert one entry retains both paths in its hits. Wrap the returned list in `DiscoveryIndex(home=str(home), cwd=str(home), entries=merged)` and pass that index into `build_doctor_report`. This controls order without relying on registry order or system symlink permissions.

Use clean path `~/.claude/skills/shared` and risky path `~/.dsh/profiles/node_modules/pkg/skills/shared` as examples. Construct absolute paths under the mock home. Filter the report to **all** `traversal_hazard` findings.

| Input order | Required result |
| --- | --- |
| Clean Claude, risky DSH | Exactly one DSH warning showing the risky path, even though the entry retains Claude's path |
| Risky DSH, clean Claude | Exactly one DSH warning with no warning for Claude |
| Same agent and root, clean then risky then another risky entry | Exactly one warning showing the first risky path |
| Two affected roots for the same agent | One warning per root, each with its own path |
| Only a lookalike directory such as `node_modules_backup` | No traversal warning |

Assert the exact agent and root in each message and the expected home-relative path independently of the production formatter. Keep existing checks for warning severity, rule ID and detail. Ignore unrelated diagnostics.

## Verification before implementation sign-off

- Rerun the focused tests. Mutation-test in an isolated copy by introducing one deliberate defect at a time. Restore the original code between runs. Record the failing assertion for each change and confirm the restored tests pass.
- Checking the merged path must fail both mixed orders. Displaying the merged path alone must fail clean-first. Removing the filter must fail risky-first. Recording clean roots before filtering must fail the same-root case. Dropping the root from the key must fail the two-root case. Substring matching must fail the lookalike case.
- Run the four project gates on the restored implementation and record results. All must pass.

```sh
pytest --cov=skill_lens
mypy
ruff check .
ruff format --check .
```

## Review decisions

An isolated check of the existing traversal loop with synthetic hits reproduced both failures. Clean-first returned zero warnings. Risky-first returned two, including the clean root. This check bypassed filesystem discovery.

- **Keep the original path for classification.** Resolving a clean shortcut into a dependency tree would recreate false blame. Use the existing display helper only after deciding to warn.
- **Check the displayed path separately.** Counting warnings alone would allow a correct warning to point to the wrong agent's folder.
- **Preserve root-level grouping.** The current key distinguishes roots belonging to one agent. A clean hit must never consume the warning for that pair.
- **Keep discovery bounded.** The specification's traversal warning and [Phase 4 scope decision](../archive/PHASE4_FINDINGS.md#5-reviewer-suggestions-deliberately-not-adopted-with-reasons) concern discovered skills. Scanning arbitrary dependency folders would expand scope.
