# Plan: Index repeated resolution for search and TUI (#38)
Status: Agreed
Authorization: User requested linked branches, frozen plans, immediate implementation, sole coordinator review and unmerged PRs for #36 and #38.
Roster: openai-codex/gpt-6.3-astra, current session settings, sole planner/coordinator/reviewer. Pi worker tokenharbor/deepseek-v4.1-flash-1214, max thinking, explicitly confirmed after catalog check. Runtime evidence pending.
Reference: 0b0b43449d05873559f5acfd49d9bafcf180b818
Risk and review: High — affects shared discovery or resolution. User explicitly replaces independent panels with sole coordinator review of correctness and performance.
Expected child tasks: One Pi implementer before corrections.

## Outcome
Index repeated resolution for search and TUI. Preserve byte-identical public results and ordering.

## Current state
Base fadb37be6838604d0c7609d428e756c6f61b98fe. core/resolver.py _candidates_for scans all entries even for non-reaching agents. core/search.py caches reports by agent/name, not candidate sets. core/snapshot.py scans canonical keys and reconstructs the registry per Why call. Frozen models are slotted dataclasses.

## Scope and boundaries
Only listed production modules, focused tests and a reproducible synthetic benchmark under tests/ or scripts/. No dependencies, public schema, golden, snapshot fixture, CLI, exit code or registry policy changes. Never use real user skills. Use tmp_path and set_test_home for tests.

## Implementation steps
1. In skill_lens/core/resolver.py or a small core lookup helper build ordered candidate buckets once per search or frozen index. Include entry names, hit-specific aliases, all entrypoint paths, file stems and frontmatter. Deduplicate per entry/name without reordering. Filter only the input to existing identity, rank, controls and non-searched logic.
2. Wire core/search.py to share the lookup across _lookup_states calls. Do not leave stale state on mutable DiscoveryIndex; keep direct calls compatible. In core/snapshot_models.py and snapshot.py derive immutable lookup maps for frozen candidates, canonical keys (first match) and agent IDs. Preserve errors, constructors, equality, serialization and no live reads; use tuples and read-only maps. Verify Home and Why consumers reuse the lookup. In core/config.py bound compiled OpenCode pattern reuse without changing match semantics.
3. Add tests under tests/ comparing indexed and reference results, including non-reaching agents, file and directory aliases, duplicate names, frontmatter, ties, control overrides, missing keys, rebuilt snapshots, strict immutability and operation counts.
4. Benchmark base and branch using identical 400-skill all-match fixture (80 shared across eight agents plus 320 distinct), all agents, excluding discovery but including search index construction. Record search and 80 Claude snapshot Why timings and output parity. Search must be well below 300 ms.

## Acceptance
Record before/after measurements in the PR, not timing assertions in CI. Verify deterministic work reduction, unchanged CLI/JSON, snapshots and exit codes. Run pytest --cov=skill_lens, mypy, ruff check . and ruff format --check . before and after. Coordinator reviews the diff and commits; no merge.

## Review decisions
Accepted: over-include candidates before existing exact checks, since alias and frontmatter policies differ by agent. Reject global identity caches and mutable lazy state in published snapshots. No capture I/O or budget changes (#37), policy changes (#42), or UI redesign.
