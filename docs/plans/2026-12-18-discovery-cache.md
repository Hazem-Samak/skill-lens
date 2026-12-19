# Plan: Read each physical skill once per discovery pass (#36)
Status: Agreed
Authorization: User requested linked branches, frozen plans, immediate implementation, sole coordinator review and unmerged PRs for #36 and #38.
Roster: openai-codex/gpt-6.3-astra, current session settings, sole planner/coordinator/reviewer. Pi worker tokenharbor/deepseek-v4.1-flash-1214, max thinking, explicitly confirmed after catalog check. Runtime evidence pending.
Reference: 2d1b68dbd03de315d6f25c43b7f3b917b1e42e4f
Risk and review: High — affects shared discovery or resolution. User explicitly replaces independent panels with sole coordinator review of correctness and performance.
Expected child tasks: One Pi implementer before corrections.

## Outcome
Read each physical skill once per discovery pass. Preserve byte-identical public results and ordering.

## Current state
Base fadb37be6838604d0c7609d428e756c6f61b98fe. In core/discovery.py discover builds every unbounded hit before _merge_entries; only the positive-budget path reuses targets. Roots repeat probes and listings. The recursive walker can report truncation and Pi has special qualification. hash_file retries binary reads, diff._collect hashes then reads, and registry/loader.py reloads bundled TOMLs.

## Scope and boundaries
Only listed production modules, focused tests and a reproducible synthetic benchmark under tests/ or scripts/. No dependencies, public schema, golden, snapshot fixture, CLI, exit code or registry policy changes. Never use real user skills. Use tmp_path and set_test_home for tests.

## Implementation steps
1. In skill_lens/core/discovery.py memoize unbounded builds by successful canonical path for this call only. Reuse parsing, fingerprint and incomplete status, not alias metadata. Reconstruct each hit’s name, canonical result, link/file flags and paths. Keep unresolved entries separate, merge order, cancellation and positive-budget preflight intact.
2. Reuse boundaries per kind and unbounded root probes/listings per exact lexical base and equivalent listing policy (format, recursion, Pi semantics). Attribute errors per agent/root; replay diagnostics or bypass unsafe cases. Never globally cache filesystem state.
3. In core/hasher.py stream binary and normalized UTF-8 fingerprints in one pass, retaining chunk boundary, cancellation and error behavior. In core/diff.py derive text and digest from one read with existing normalization helpers. In registry/loader.py cache only bundled definitions by platform and registry location, returning independent dictionaries; explicit directories stay fresh.
4. Add focused tests under tests/ for call counts, aliases, shared roots and diagnostics, failure/cancellation, refresh, hashing and registry isolation. Measure 400+ unique skills (80 shared via eight agent paths plus 320 distinct) on base and branch with identical fixture and environment; report elapsed times and parse/hash/walk counts.

## Acceptance
Record before/after measurements in the PR, not timing assertions in CI. Verify deterministic work reduction, unchanged CLI/JSON, snapshots and exit codes. Run pytest --cov=skill_lens, mypy, ruff check . and ruff format --check . before and after. Coordinator reviews the diff and commits; no merge.

## Review decisions
Accepted: cache payloads before merging, not whole hits (Phase 2 F-06/F-14). A base-only listing key would conflate different policies. Use the issue’s diff alternative rather than coupling parser and hasher. Defer scanner/doctor link probe changes and #35/#37; these require separate behavior or capture decisions.
