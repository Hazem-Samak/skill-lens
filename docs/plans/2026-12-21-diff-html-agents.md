# Compare copies side by side, export HTML and recognize two more agents

Status: Agreed
Authorization: The owner requested phase 4 on its own branch and an independently reviewed pull request. Leave the PR open for the owner.
Roster: Change Reviewer plans, coordinates and reviews. Bob the Coder implements and tests.
Reference: 0d6fc7591bc8aaca8f7378ea217132c03ebcb1fd
Base: 509ccdc82316800749028e8dc7406868e337a317
Issues: [#24](https://github.com/Hazem-Samak/skill-lens/issues/24), [#21](https://github.com/Hazem-Samak/skill-lens/issues/21), [#20](https://github.com/Hazem-Samak/skill-lens/issues/20)

## Review decisions

Main renders unified diffs, accepts Markdown and JSON reports and ships ten registry entries. The diff model already has marked hunk lines and the report model has the facts required for HTML. No new discovery for either view. Highest risk lies in the registry, escaping and output-file handling. Keep each issue independently reviewable. Add changelog entries immediately before #42. Coordinate changes to the README command table so the separate why/search edits compose cleanly.

### #24 · Side-by-side diff

Add --side-by-side and a Diff-screen s toggle. Render the same DiffReport, with baseline left and other copy right. Pair runs of deletions and insertions within hunks. Preserve context, blank lines, source markers, missing-newline markers on their respective sides, file lists, binary and truncation notices, headers and notes. Make changes clear without relying on color. Escape terminal controls and markup, handle tabs, wide and combining characters and wrap long lines without losing text. Below 100 available columns show one notice and unified output. Reevaluate on resize using available content width.

Leave zero copies, one copy, identical copies, default unified output, JSON, copy action, baseline selection and truncation limits alone. Test 60, 80, 99, 100 and wider, asymmetric blocks and content that resembles diff headers. Add new snapshots and test toggle, refresh, Help, key bar, read-only operation and resize without recomputation. Update §6.5 and FULL_SCREEN_TUI.md.

### #21 · Standalone HTML report

Add --format html to report alongside md. JSON wins over either supported format. Unrecognized formats remain usage errors. Build from the same frozen ReportModel with the same home display. Match Markdown section order, values, empty cases and optional compare. Include metadata, detected and known agents, precedence, shared library, per-agent inventory and Doctor. Reuse the exclusive output path and refusal behavior. Produce identical UTF-8 bytes with one trailing newline on standard output and in a new file for a fixed capture.

Use semantic headings, captioned tables, wrapping paths, native expandable sections, accessible contrast, severity words and inline CSS that respects light and dark settings. No script, external assets, automatic navigation or active user-provided links. Escape every dynamic value, including names, paths, evidence, suggestions and compare data. Test malicious-looking literal text, ampersands, quotes, Unicode, empty and large reports and existing-file races. Compare sections against Markdown for one model and prove no external loads. Keep R unchanged. Update §6.8 and installed CLI checks.

### #20 · Evidence-backed registry additions

Select Gemini CLI and Kiro IDE as the first two additions to this ongoing issue. Review the vendor evidence separately from testing how the registry uses it. Record rule-level sources and dates, exact scope and exclusions. Never claim an installed client from a generic shared directory. Scan currently derives detection from row agents. Test empty, unrelated and shared-only homes before and after each addition. Preserve existing agents' reach, precedence, candidate ordering and controls.

- [Gemini CLI skills](https://geminicli.com/docs/cli/skills/) and [configuration](https://geminicli.com/docs/reference/configuration/) checked 2026-12-21. Workspace precedes user and .agents/skills precedes .gemini/skills within a tier. Cover native roots and aliases when there is Gemini-specific evidence. Document the conservative detection rule. Verify header identity against the [loader](https://github.com/google-gemini/gemini-cli/blob/main/packages/core/src/skills/skillLoader.ts), supported settings and skills.disabled before implementing. Test same-tier overrides, malformed settings, aliases and disabled names.
- [Kiro skills](https://kiro.dev/docs/skills/) checked 2026-12-21. Target the default IDE agent, with .kiro/skills at workspace and user scopes, workspace first. The declared name must match the directory. Avoid importing CLI-only aliases or custom-agent assumptions. Test a workspace override, a mismatch and an unrelated workspace.
- Verify workspace boundaries, identity, deactivation and evidence for each root, including any undocumented details. Use unverified or ambiguous for uncertainty. Document limits of static discovery. Do not invent upward walking or search real user folders. Use fixtures to compare project, user, aliases and absent clients. Preserve sandbox boundaries, bounded reads, symlink safety, captured-session parity and cancellation.

Update §3, README, packaged registry and agents snapshots. Add precedence and edge goldens per agent. Check agents, scan, why, compare, search, matrix, Doctor evidence, changes and packaged installation. Isolate legitimate registry-driven changes to known-agent lists from rendering changes. Compare old Markdown, unified and JSON outputs with a fixed registry. Review both published evidence and actual resolution before accepting. The user assigned one reviewer for two passes. Do not represent these as approval from two separate reviewers.

## Acceptance

- Verify this plan against its reference before editing. Work from this branch in isolation. Keep changes separate by issue. Preserve unrelated output and exit behavior. Use frozen data models, plain text safety helpers and the existing presentation boundary. No new dependencies, runtime network, telemetry, writes to skills or new disk output.
- Add positive and negative tests in temporary homes with set_test_home. Check failure paths, Windows and Unix behavior and installed-package parity. Read and explain snapshot and golden changes before updating them. Prove each new guard fails when the protected behavior is broken in isolation and passes after restoration. Update relevant specifications, help, README and the unreleased changelog.
- Run pytest --cov=skill_lens (at least 90%), mypy, ruff check ., ruff format --check . and git diff --check. Report the exact revision, results and limitations. Use normal fast-forward pushes to this branch only.
- Review the implementation and its callers independently, reproduce defects and return them for correction. Open one PR against main only after acceptance. Recheck the published diff, discussion, cross-platform CI, packaging and compatibility with the other phases. No merge, release or issue closure.
