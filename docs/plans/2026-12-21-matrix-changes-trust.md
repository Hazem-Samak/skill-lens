# See skill availability, changes and installer records

Status: Agreed
Authorization: The owner requested [#14](https://github.com/Hazem-Samak/skill-lens/issues/14), [#13](https://github.com/Hazem-Samak/skill-lens/issues/13) and [#15](https://github.com/Hazem-Samak/skill-lens/issues/15) together using the workflow from PR #59.
Roster: Change Reviewer alone plans, coordinates and reviews. Bob the Coder implements and tests in his OpenBot session.
Reference: 5aae0da600340eec96257c85cb42b8fccf8fba41
Base: de255681571cea68e0f336d384599997e975afe6
Risk and review: High. Verify the public reports, evidence, untrusted files and cross-platform behavior separately. Review the implementation first and the published PR again before merge.
Expected child tasks: One implementation assignment on this branch, with corrections as needed.

## Baseline and boundaries

The goal is to show which agents can reach each copy, what changed since a saved report and what can be verified about installed files.

On the base, matrix and changes are unknown commands. A sandbox scan omitted a Python file and declared license and allowed-tools. Doctor described a version 3 record with a list in place of its skills map as parsing cleanly. The 29 focused baseline checks for aliases, saved reports, discovery, unreadable roots and record handling passed.

Reuse the live discovery adapter, sandbox and working-directory checks, registry, candidate lookup, controls, scan ordering, report builders and existing text safety helpers. Keep frozen data models and sorted JSON separate from presentation. Engines import neither Typer nor Rich. Preserve existing keys, exit policies, scan filters, search limits, compare behavior, evidence vocabulary and captured report consistency. No new dependencies, network requests, telemetry, execution of skill content, repair, persistent state or writes by the new features. No new full-screen views, publishing or release.

## Implementation and review decisions

### #14 · Agent matrix

- Add `matrix [--cwd DIR] [--sandbox DIR] [--agent ID]... [--only-diverged] [--json]`. Validate every ID before walking folders. Return 2 on usage errors, 0 for successful or empty results. No fail-on option.
- Build a frozen MatrixReport from one inventory. Keep every scan copy, including plugins, in scan order, distinguish duplicate names and preserve variant labels. Use detected agents in registry order by default. Explicit IDs select unique columns in registry order, including a known agent with no hits. Keep cells for unreachable copies explicit in JSON and text.
- Use the actual candidate states, lookup names, rule IDs and evidence from resolution. Follow core/search.py alias handling including several entrypoints per lookup and unresolved links. Never substitute the winning copy's headline for a different copy. Show every distinct state. Divergence requires at least two reachable selected agents with unequal sets of states. Unreachable cells, duplicate aliases and state order alone never cause divergence.
- Cache per-agent controls and per-agent/name resolution. Instrument actual file reads on directory, standalone, nested and symlink fixtures. Discovery currently parses and fingerprints separately. Share reads on the matrix path so a skill file is read once, including qualification and aliases. Avoid retaining all support bytes. Measure elapsed time and reads on a synthetic fixture of about 83 library and 600 plugin skills. Check wide tables in narrow terminals.

### #13 · Compare now with a saved report

- Add `changes --against FILE [--cwd DIR] [--sandbox DIR] [--json]`. Before discovery validate the supplied report, including nested types and identities. ReportModel.from_dict alone passes scan through unchecked. Refuse missing, unreadable, non-regular, non-UTF-8, malformed, deeply nested or unrelated input cleanly on stderr with exit 2 and no partial output. Never follow paths named inside the report. Accept genuine earlier reports without the new scan fields and reports with or without compare.
- Compute the current report once using core/report.py. Match by canonical path with scan's existing fallback. Keep a fixed order of added, removed, changed, newly broken, fixed and agent coverage. Moves count as removed plus added. Compare available content hashes and agent sets for common copies. Report lost and gained agents. Distinguish incomplete observations from proven changes.
- Compare Doctor findings by stable identity including code, rule and path, accounting for repeated findings and severity. Ignore volatile prose, timestamps, order and hints. Keep informational changes distinct from actual damage in the wording. Warn about version, home or platform differences before results and in JSON. Compare what can be compared without guessing. Report no differences plainly for an unchanged fresh baseline. Successful comparisons always return 0. No fail-on option.
- Define frozen ChangesReport and pin its JSON before display work. Test all six groups individually and together, same-name copies, moves, missing hashes, permissions, duplicates, unknown extra fields and unchanged reruns.

### #15 · Advisory facts in scan and Doctor

- Add per-copy `runnable_files` and `declarations` to scan JSON, including nested report data. Use sorted relative paths from the existing inventory for common script extensions including .sh, .py, .js, .ts and .rb, and executable permission bits where meaningful. Document the extension set. Preserve exclusions and incomplete traversal signals. Do not follow additional links, launch code or inspect script meaning.
- Preserve the declared values and spelling of license, compatibility, metadata and allowed-tools when present, as defined in the [Agent Skills specification](https://agentskills.io/specification#frontmatter). Handle unusual YAML types, recursive aliases and control characters without crashes, unsafe rendering or unbounded expansion. Do not claim enforcement or safety. Explain that reports can contain declared metadata.
- Add stable informational findings for runnable files and declarations. Keep existing lockfile diagnostics. Use the existing home-relative global record and shared library. Give every new finding its own documented code, rule ID, supported evidence and nullable suggestion. A confirmed content mismatch or missing recorded installation is a warning. A shared copy absent from a valid record is informational. Use an explicit unverified finding for unexpected formats, missing or unsupported fingerprints and inconclusive checks. Retain the current missing-file, access and bad-JSON behavior. Never infer that all copies are unrecorded from a failed read.
- [Global record v3](https://github.com/vercel-labs/skills/blob/fbf1a44bbc4ba991ba6efdba08580f82dbbb8c75/src/lock/global.ts#L8-L64) and [the actual writer](https://github.com/vercel-labs/skills/blob/fbf1a44bbc4ba991ba6efdba08580f82dbbb8c75/src/commands/add/pipeline.ts#L1344-L1446) distinguish Git tree IDs, installer folder hashes and empty values. The recorded skillPath identifies source material. Never open it or print source URLs. Match installed names against observed library entries using [installer naming](https://github.com/vercel-labs/skills/blob/fbf1a44bbc4ba991ba6efdba08580f82dbbb8c75/src/skills/sanitize.ts) and [placement](https://github.com/vercel-labs/skills/blob/fbf1a44bbc4ba991ba6efdba08580f82dbbb8c75/src/agents/installer.ts). Account for aliases, renames, copy-only installs, collisions and inaccessible roots. Unknown placement cannot prove absence.
- Do not compare Skill Lens content_hash directly with an installer fingerprint. Implement verifiable comparisons using the [installer folder algorithm](https://github.com/vercel-labs/skills/blob/fbf1a44bbc4ba991ba6efdba08580f82dbbb8c75/src/skills/hash.ts#L6-L65) for supported v3 records, including local folder installs. Verify against independent known values, including nested files, binary data, exclusions and CRLF. Handle Git tree IDs only where exact equivalence can be established. Otherwise say unverified and explain why. Do not treat different representations as edits. Keep the existing scan fingerprint unchanged.
- Test matching, edited, missing and unrecorded skills, unsupported and unreadable records, empty and malformed entries, scripts with and without execute bits, all four declarations, absent fields and read-only behavior. Ensure changes against a newly saved report stays quiet with these findings present.

## Acceptance and handoff

1. Use isolated temporary homes and set_test_home. Work in reviewable issue-specific changes. Write regression cases first. Pin matrix and changes JSON, read each existing golden or snapshot difference before updating and document all intended additions in specification §6, README and the unreleased changelog.
2. Run pytest --cov=skill_lens, mypy, ruff check ., ruff format --check . and git diff --check. Deliberately break each new guard in isolation, confirm failure, restore and recheck. Supply results, timing, unresolved limits and the exact implementation revision.
3. Independently inspect every changed file, its callers and test evidence. Check synthetic end-to-end cases and backwards compatibility. Send concrete defects back for correction. Open one PR closing all three issues only after review passes. Recheck the published diff, head and base, discussion, CI and packaging. Review any changes again. Merge only the cleared revision after success, then verify main, post-merge checks and all three issue closures.
