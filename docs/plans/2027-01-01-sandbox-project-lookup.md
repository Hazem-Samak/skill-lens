# Plan: Keep Project Lookup Inside the Sandbox

Status: Agreed

Authorization: The owner requested a fix for [#69](https://github.com/Hazem-Samak/skill-lens/issues/69), review and a pull request if accepted. For this mission the owner explicitly selected the coordinator as the only reviewer for both stages, instead of the usual two independent critics.

Roster: Raycast Agents, ChatGPT subscription. Coordinator and sole reviewer: GPT-6.3 Astra High (requested, active model confirmed by Raycast, effort not independently exposed). Implementer: GPT-6 Luna Max (requested, catalog supports Max, dispatch evidence pending). Both are GPT models, as selected by the owner. Provider-side execution not independently verified.

Reference: 5e00df8b5046ea09c646323a8c82b0338a98e9aa

Risk and review: High, because project path selection governs reads. Coordinator checks scope, compatibility, and whether tests detect forbidden probes as well as leaked results. No separate critic tasks under the owner's exception.

Expected child tasks: One implementation task before corrections.

## Outcome

Sandboxed project discovery can find a project at or below the explicit sandbox root, never by checking a parent above it. Normal lookup without a sandbox still works.

## Current State

On main at `6f419f1a16fe89effa046c2f81171e40f33876ba`, two synthetic runs of `scan --sandbox <empty-child> --json` exited 0 and included a parent-only description: a Git parent with a Claude skill and a Python project parent with an agents-library skill. No links were involved.

The CLI checks the starting directory (`cli.py:_effective_cwd`). Discovery normalizes it, then `core/discovery.py:find_walk_boundary` probes every parent. A marker above the sandbox enables `_directories_for_root` to inspect outside skills. Settings already have an inclusive ceiling in `core/config.py:_agent_ancestors`. See specification §§ on agent rules and sandbox reads, Phase 2 findings F-09 and F-19, and the #34 settings tests.

## Scope and Boundaries

Only change `skill_lens/core/discovery.py` and relevant tests in `tests/test_discovery.py`, `tests/test_cli.py` or a focused `tests/test_sandbox_project_lookup.py`. Coordinator owns this plan and receipt. Keep existing configuration, workspace-only rules, relative working directory handling, agent precedence, link policy, output schemas and exit codes. No broader filesystem confinement, invalid-directory validation (#73), unrelated fixes, or edits to existing user files.

## Implementation Steps

1. Write failing regression coverage in isolated temporary homes using the project fixtures or `set_test_home`, restoring sandbox state. Establish that a forbidden marker probe fails the test even if results are filtered later.
2. Bound project selection in `find_walk_boundary` using the active `paths.get_sandbox()` at call time. Check containment before outside probes, including when the starting location is outside the sandbox. Include the ceiling itself. No allowed marker means no marker-based project, not an implicit project at the ceiling. Keep ordinary lookup and nearest-marker ordering.
3. Check that discovery consumers and the existing independent settings bounds work together. Do not expand scope without reporting a concrete need.

## Acceptance

- Cover both Git and Python markers above a sandbox, including the reported CLI case. Ensure no outside marker, skill or project settings lookup, not just an empty rendered result.
- Prove valid projects nested inside and at the sandbox root are found, a markerless sandbox remains markerless, and ordinary lookup still reaches parents without a sandbox. Preserve Git worktree files and workspace behavior. Exercise existing configuration boundary tests.
- Demonstrate the regression on old behavior and the passing fix. Check meaningful controls against deliberate breakage. No snapshot regeneration or real user data.
- Coordinator runs baseline and final `pytest --cov=skill_lens`, `mypy`, `ruff check .`, `ruff format --check .` and checks the lockfile. Review all changed files before accepting, committing, and opening the PR against main.

## Review Decisions

Accepted by the coordinator under the owner's single-reviewer instruction. Both marker types reproduced the issue on the PR base. Guard before probing rather than discarding results afterward: filtering would still inspect the parent. Do not substitute the home directory for an explicit sandbox: that would change ordinary project lookup. Keep settings code unchanged because its separate path plan already bounds project ancestors. Require a direct boundary assertion at the ceiling so a global skill cannot mask a broken project lookup.

## Execution Receipt

Raycast Agents (Auto): one implementation task as planned, no additional launches. The coordinator requested GPT-6 Luna Max via the active ChatGPT subscription's exact model ID with Max effort. Raycast accepted the dispatch. Separate worker configuration and provider-side confirmation were unavailable. The task took about ten minutes. Token counts were unavailable.

Baseline: 2,418 passed, 12 skipped. The implementer reported 84 focused passes and confirmed that removing the guard broke six of nine new cases. The coordinator reviewed the discovery change, the tests and the settings and discovery callers. Discovery normalizes the working directory before selecting an inclusive ancestor list, and project settings have their own ceiling. The change does not alter link policy. Final verification results belong in the pull request.
