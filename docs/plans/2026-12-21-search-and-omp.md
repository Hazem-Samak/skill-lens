# Search limits and Oh My Pi namespaced skills

Status: Agreed
Authorization: The owner requested [#40](https://github.com/Hazem-Samak/skill-lens/issues/40) and [#42](https://github.com/Hazem-Samak/skill-lens/issues/42) on one branch, with a PR and merge conditional on two successful reviews.
Roster: Change Reviewer alone coordinates and reviews. Bob the Coder implements and tests in his OpenBot session.
Reference: d8e15b2bcb58d364269da589a3227cd4359b423f
Base: 6c3f55e8cb73abbe80c40a9c80fbd7d773a8722b
Risk and review: High. Inspect resource limits separately from user-visible resolution and output compatibility.
Expected child tasks: One implementation assignment covering both issues, with corrections if necessary.

## Evidence and scope

On the base revision, a synthetic skill with a support file one byte over 256 MiB caused search to exit 2 without recovery instructions. The CLI rejected the requested option even with zero. Two different deploy skills under a Git project's .omp/skills and a test home's .agents/skills produced an active winner and a coexisting copy labelled coexisting_merged with an incorrect undocumented-policy explanation.

[Oh My Pi's skill documentation](https://github.com/can1357/oh-my-pi/blob/main/docs/skills.md#collision-and-duplicate-handling) distinguishes different variants from duplicate paths or identical skill documents. Provider precedence determines which variant keeps the bare name. Skill Lens cannot infer admission order from equal ranks.

## Implementation and review decisions

1. In skill_lens/cli.py, expose the search-only integer option `--max-payload-bytes`. Preserve the existing shared 256 MiB default, pass positive values through to run_search and let zero explicitly remove the payload cap. Reject negatives before sandbox setup or discovery, exit 2, with a useful stderr diagnostic. Preserve validation of the query, agent and sandbox. Tell users how to increase the limit or set zero on a payload refusal. Keep separate qualification failures accurate. Never emit partial output or render user input as markup.
2. Keep the existing accounting for support files, canonical copies, growth and bounded reads. Default refusal on oversized support data is explicitly covered by tests/test_search.py. The optional lazy hashing proposal would change this contract and is outside these fixes. Keep search results, ranking, JSON keys, variant labels, snapshots and TUI limits stable apart from intended Oh My Pi explanations.
3. In the registry and core resolver, model the namespace policy for omp using existing ranks, controls and evidence. A unique top eligible copy keeps the bare name (ACTIVE, winning_entry). Lower eligible variants remain available (COEXISTS, qualified_namespace). Explain both roles plainly. Describe the namespace pattern without inventing exact aliases or suffixes. Preserve inventory and distinguish the upstream rule for identical documents and repeated paths in the explanation. Do not promise those produce separate aliases. Avoid reopening files, comparing arbitrary recursive YAML, or changing scan identity.
4. An unresolved top tie must not invent a winner. Explain the missing ordering evidence in both reasons and notes without calling the whole policy undocumented. Keep invalid, disabled and unsearched candidates out of contention. Preserve unknown loadability warnings, aggregate headline behavior, compare's conservative handling and all other agents' output. No root changes, new schema, new dependencies or snapshot regeneration.
5. Update help, relevant current docs and the unreleased changelog. Leave historical records intact. Commit the two fixes separately on this branch for review.

## Acceptance

- Use temporary homes and portable fixtures only. Pin the default and test refusal, exact boundary, raised cap, zero, negative before any walk, invalid values and clean JSON/stderr separation. Check ordinary results and variant parity with and without overrides, including a real support file.
- Exercise distinct copies in project, shared and managed roots, equal ranks, a lone copy, disabled or invalid contenders, duplicate documents and canonical aliases. Check CLI why in text and JSON, search with an agent filter and resolution from captured input. Cover both reasons and collision codes. Preserve the nine other agents' behavior and golden files.
- Demonstrate failures on the base, then run pytest --cov=skill_lens, mypy, ruff check . and ruff format --check . on the result. Inspect the complete diff, test changes and git diff --check.
- Change Reviewer independently checks the pushed revision and runs focused counterexamples before opening a PR closing both issues. Review the published diff, base, head, comments, CI and packaging again. Recheck any changed revision. Merge only the reviewed head after success, then verify main, post-merge checks and issue closure. No package release.
