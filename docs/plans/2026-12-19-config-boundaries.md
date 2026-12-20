# Bound configuration walks and read Claude user settings once

Status: Agreed
Authorization: The owner requested a separate branch, reviewed plan, implementation and reviewed PR for each open bug, including [#34](https://github.com/Hazem-Samak/skill-lens/issues/34). Leave the PR open for the owner's decision.
Roster: Change Reviewer coordinates and reviews. Bob the Coder implements in the user-selected OpenBot sessions.
Reference: 9128cafda2b649b4140ae80aed05fe66d072ede7
Risk and review: High. A setting from the wrong directory can change which skills appear enabled. Review discovery limits separately from precedence and captured inputs.
Expected child tasks: One implementation assignment followed by independent verification and PR review.

## Reproduction on `f3bcff1`

In a synthetic sandbox, with cwd at home/scratch and no Git marker, malformed home/.claude/settings.json produced both a user error and a project error. Path collection included settings above the sandbox all the way to the filesystem root. The same ancestor construction is duplicated in collection and resolution.

## Boundary and precedence decisions

[Claude settings](https://code.claude.com/docs/en/settings) distinguish user, shared project and local project settings. Keep the existing order and nested overrides. Read the user settings path once even when home itself is the working directory or a Git root. Do not remove distinct settings.local.json just because a settings.json exists.

[OpenCode V2 configuration](https://opencode.ai/v2/docs/config/) searches above Git roots, applying direct files from farthest to nearest and then hidden files in that order. The issue specifically asks for a home or sandbox limit. Model that narrower search explicitly in the existing bounded-scope documentation. Preserve above-Git config inside the permitted tree, including a home .opencode file that must outrank a nearer direct file. Do not change global XDG selection or permission syntax.

## Implementation

1. In `core/config.py` share one ordered path calculation between `collect_agent_config_paths` and `resolve_agent_controls`. Normalize caller inputs consistently. Limit project ancestor probes before any reads. Use the closest applicable inclusive home or sandbox ceiling containing cwd. With an explicit sandbox, never treat an outside cwd or unrelated boundary as permission to walk to root. For a cwd outside home without a sandbox, retain legitimate bounded project settings through a real project root. With no safe ancestor boundary limit that fallback to cwd. Do not discard explicitly selected global settings.
2. Within the allowed tree Claude uses the nearest Git directory or worktree file inclusive. A marker above the ceiling cannot expand the search. With no marker keep existing nested settings within the ceiling. Apply the user file once, then distinct project paths far to near, then local paths far to near. Skip the user path before probing and decoding, including error paths. Keep input keys and diagnostics stable.
3. For OpenCode apply the ceiling independently of Git. Keep global, direct and hidden precedence and JSON/JSONC order. If a global hidden path also appears in the final hidden layer, preserve its final precedence without decoding it twice. Keep unrelated agents unchanged. Preserve captured-only resolution with no live config fallback. Review snapshot capture and revalidation using the same ordered candidates.
4. Remove only the later unreachable `ERR_MISSING_FRONTMATTER` branch in `is_loadable_for_agent`. Retain the earlier check and missing-description behavior. No public model, registry or general discovery changes.

## Proof and review

- Exercise cwd equal to home, a nested non-repo, Git directory and Git worktree file, including markers above the ceiling. Use a malformed file and a simulated unreadable file. Assert a single read, user error and note apiece. Check real overrides still resolve user < project < local.
- With sandbox enabled and separately with only a synthetic home, place a malicious override in the parent and fail on any attempt to read it. Compare collected keys, live controls and captured controls. Test a nearer sandbox within home, an external repo and unrelated cwd. Include the OpenCode above-Git regression and hidden-over-direct regression in `tests/test_stage_d_repairs.py`.
- Check missing frontmatter for OpenCode and a rejecting agent. Recheck session snapshot parity and settings changes during capture. Keep existing fixtures and wording unless a bounded search needs disclosure.
- Mutation controls: remove the ceiling for each agent separately, restore the duplicate user decode, change only collection, ignore a nearer marker, or let direct OpenCode settings win over hidden. Observe each fault before restoring.

## Acceptance and handoff

- Reproduce the failing cases on the base in isolated temporary homes. Use `set_test_home`, sandbox fixtures and a non-root account. Keep targets read-only during the operation. No live home or network in tests.
- Run the relevant focused tests, and exercise the named mutation controls. Reintroduce each fault separately in a disposable copy, identify which test fails, restore and rerun. Check the final diff for unrelated edits, including changes to golden files.
- On the final branch run `pytest --cov=skill_lens`, `mypy`, `ruff check .` and `ruff format --check .`. Report counts, coverage, platform skips, failures and the exact head. Do not mask failures with retries or wider tolerances.
- Recheck current main and competing branches. Keep other agents' changes intact. After independent review, open one PR against main linking the issue, inspect the published diff and platform checks, and leave the merge to the owner.
