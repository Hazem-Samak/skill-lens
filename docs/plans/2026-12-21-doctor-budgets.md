# Make Doctor findings actionable and document skill listing limits

Status: Agreed
Authorization: The owner requested phase 3 on its own branch and an independently reviewed pull request. Leave the PR open for the owner.
Roster: Change Reviewer plans, coordinates and reviews. Bob the Coder implements and tests.
Reference: 127f00d4330a7274b9615142fee1e09fc8896de1
Base: 509ccdc82316800749028e8dc7406868e337a317
Issues: [#18](https://github.com/Hazem-Samak/skill-lens/issues/18), [#19](https://github.com/Hazem-Samak/skill-lens/issues/19)

## Review decisions

Main checks Codex descriptions and installer records. The additional hygiene checks and other agents' budgets are absent. Review risk is high for false warnings, incomplete reads, exit thresholds and saved-report comparison. Add changelog entries immediately before #14. Keep one discovery pass. Reuse entry inventories, captured controls, candidate lookup, hashes and resolution. Respect cancellation, missing data and bounded memory. Never follow a reference to look outside a skill.

### #18 · Seven additional checks and one improvement

Use stable codes below, unique doctor-prefixed rule IDs, nullable suggestions and plain explanations. Preserve error, warning, info order with deterministic ties. Distinguish the [Agent Skills standard](https://agentskills.io/specification) from vendor enforcement. The first three rules use documented evidence, the next four use observed evidence.

1. name_folder_mismatch, info. Compare declared name with the actual directory for directory skills. Explain relevant agents' identity rules using the registry. Exclude standalone files and misleading alias names.
2. name_format_invalid, info. Check a declared name for length 1–64, lowercase letters and digits with single internal hyphens. Follow the standard's Unicode treatment. Avoid duplicate guesses on unreadable or malformed headers.
3. description_too_long, warning. Count characters, not bytes, above 1,024. Test both sides of each length boundary.
4. never_wins, info. Require positive evidence that every reachable lookup is shadowed. One winning, coexisting, disabled, ambiguous, invalid or unknown alternative prevents that conclusion. Test multiple aliases and agent controls.
5. uneven_farm, info. Compare actual participating link farms into the same shared library. Require a target linked by multiple agents and missing from another participating farm. Skip nonparticipants, aliases of one folder and incomplete observations. Avoid counting direct shared discovery as a link.
6. broken_reference, warning. Match only clear local Markdown file targets or quoted relative paths with extensions in the body. Compare normalized paths against a complete captured inventory. Reject unclear examples, schemes, absolute paths, traversal, escapes, ignored subtrees, symlinks, junctions and incomplete reads. Handle fragments, duplicates and platform case explicitly. No live probes of arbitrary document paths.
7. identical_clones, info. Group distinct canonical installations with different names and equal complete, nonempty content hashes. Exclude aliases of one target, missing hashes and same-name copies.
8. Preserve the entire existing Codex finding including suggestion and JSON per #19. In Doctor's suggested-action display add a separate line with up to three longest counted descriptions by name and character length, stable ties, safely escaped. Compute from exactly the same eligible copies, with no reread. Keep this presentation data outside the serialized finding.

Test positive and negative fixtures per rule, incidental collisions, report round trips, changes against fresh baselines, repeated runs, the captured Doctor view and --fail-on warning/error. Add golden scenarios. Keep existing finding payloads intact, explain any unavoidable new rows on old fixtures and verify unchanged legacy rows separately. Update specification §6.6.

### #19 · Evidence and limits

Source review on 2026-12-21. Keep a dated, sourced table and test its coverage of the registry. Recheck sources during implementation and record verified units, overflow behavior and exclusions. No runtime documentation lookup.

- [Codex](https://developers.openai.com/codex/skills) documents a model-dependent listing limit and an 8,000-character fallback when context is unknown. Shortening precedes possible omission. Keep the existing approximate warning byte-identical including threshold overrides, disabled paths and alias handling. Describe the approximation in documentation.
- [Claude Code](https://code.claude.com/docs/en/skills) can drop descriptions while keeping names. Its default scales with context. A positive fixed character override SLASH_COMMAND_TOOL_CHAR_BUDGET permits a check without guessing model size. Capture it once at the input boundary. Emit one documented claude_context_budget warning only for a demonstrable overage. Use eligible listed descriptions with actual controls and applicable caps. Exclude manual-only, disabled, name-only and duplicate entries. Bound parsing, skip uncertain settings and handle unset, invalid, equal and one over. Label the calculation conservatively. Include longest contributors in the suggestion. Never assert which skills disappeared.
- [Antigravity](https://antigravity.google/docs/skills/) shares a 20,000-token pool with other customizations and can strip descriptions. Tokenization and other consumers are unknown. [Qoder](https://docs.qoder.com/cli/Skills) refers to a prompt budget without a usable fixed character threshold. Exclude these from numeric warnings.
- No actionable aggregate character threshold identified in the checked [DSH](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/subsystems/skills.md), [Grok](https://raw.githubusercontent.com/xai-org/grok-build/main/crates/codegen/xai-grok-pager/docs/user-guide/08-skills.md), [Oh My Pi](https://raw.githubusercontent.com/can1357/oh-my-pi/main/docs/skills.md), [OpenCode](https://opencode.ai/docs/skills), [Pi](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/src/core/skills.ts) or [Windsurf](https://docs.windsurf.com/windsurf/cascade/skills) material. Skip unsupported agents, including additions from independent work. Never substitute a guessed token conversion.

Test the shared builder, CLI, report and snapshot paths, ordering, hints, evidence and unknown budgets. Keep all existing Codex boundary tests and cross-platform guards. Document how to interpret warnings and where observations stop.

## Acceptance

- Verify this plan against its reference before editing. Work from this branch in isolation. Keep changes separate by issue. Preserve unrelated output and exit behavior. Use frozen data models, plain text safety helpers and the existing presentation boundary. No new dependencies, runtime network, telemetry, writes to skills or new disk output.
- Add positive and negative tests in temporary homes with set_test_home. Check failure paths, Windows and Unix behavior and installed-package parity. Read and explain snapshot and golden changes before updating them. Prove each new guard fails when the protected behavior is broken in isolation and passes after restoration. Update relevant specifications, help, README and the unreleased changelog.
- Run pytest --cov=skill_lens (at least 90%), mypy, ruff check ., ruff format --check . and git diff --check. Report the exact revision, results and limitations. Use normal fast-forward pushes to this branch only.
- Review the implementation and its callers independently, reproduce defects and return them for correction. Open one PR against main only after acceptance. Recheck the published diff, discussion, cross-platform CI, packaging and compatibility with the other phases. No merge, release or issue closure.
