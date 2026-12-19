# Refuse oversized snapshots early and reduce repeat work

Status: Agreed

Authorization: The repository owner requested a reviewed plan, implementation, review and conditional merge for [#37](https://github.com/Hazem-Samak/skill-lens/issues/37).

Roster: Change Reviewer plans and reviews, Bob the Coder implements, using their configured OpenBot sessions as requested.

Reference: 01cd26ab551993120688046ac473391141b68750

Risk and review: High. Verify byte limits, permission errors and cancellation separately from capture consistency, timing and cross-platform behavior.

Expected child tasks: One implementation handoff followed by Change Reviewer verification and PR review.

## Outcome and baseline

Opening or refreshing the full-screen interface must do materially less work on a shared skill library. For a known oversized home, refuse before skill parsing, hashing or capture. A failed refresh must keep the previous working view. Never publish an inconsistent result or write to a skill.

Reviewed main at 42e7942def6e61a64da43f0727b18184cb7d85b6. The [discovery cache](https://github.com/Hazem-Samak/skill-lens/commit/9ee7d4fad08c048e25afbdc3ad726673dd573db9) already shares payloads within an unbounded pass. The original issue's counts predate that change. I measured one Linux run of `capture_session` with `scripts/benchmark_discovery_cache.py::build_fixture`, 80 shared skills linked from eight paths plus 320 plugins. These samples establish what is still broken. Repeat them under matched conditions for acceptance.

| Case | Result | Seconds | parse_skill | hash_path | iter_files | parse_skill_bytes |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 256 MiB | 400 entries | 1.793 | 800 | 800 | 1,600 | 400 |
| 1 KiB | Refused 49,120 bytes | 0.450 | 400 | 400 | 800 | 0 |

The fixture is smaller than the issue's 100 KB refusal threshold. Assert the fixture size and use a genuinely smaller limit. In `skill_lens/core/snapshot.py`, the first live discovery precedes sizing. Hashing, sizing, capture and final validation each walk the directories. The two report builds consume supplied indexes. Do not count those as fresh discovery passes.

## Contract and scope

- Keep the capture contract in [FULL_SCREEN_TUI.md §21.4](../../FULL_SCREEN_TUI.md#214-cancellation-and-capture-algorithm), the current incomplete-tree rules in `tests/test_incomplete_tree.py`, and the session controller's refusal and retry behavior. Preserve generation, immutable owned containers, aliases, report order, display mapping and serialized output. Keep navigation free of filesystem reads.
- Work primarily in `skill_lens/core/snapshot.py`, with narrowly scoped support in `discovery.py`, `system.py` and `hasher.py` as required. Keep normal discovery, search refusal semantics, CLI options, default 256 MiB, config interpretation and registry behavior unchanged. No persistent or cross-generation cache.
- Keep the second live discovery and the independent report, path, config and control checks. File size, timestamps and inode alone cannot detect equal-size rewrites with restored timestamps. Never trust a previous alias mapping on refresh.

## Implementation sequence

1. **Prove the two costs first.** Add a repeatable sandbox benchmark under `scripts/` reusing the 400-skill builder. Record calls at their actual import sites, including bounded equivalents, underlying reads, bytes and walks. Add a failing test in `tests/test_snapshot_budget.py` that fails at any discovery parser, file hash or capture read on an oversized declared skill. The existing test only intercepts capture hashing.
2. **Separate listing from materializing.** Reuse discovery's ordered pending entries, canonicalization, root listing cache, alias records and cancellation checks. Supply an optional capture-specific preparation step before the first payload build. Pass the snapshot limit through the live adapter or an equivalent scoped capture context. Leave unrelated callers untouched. Keep one ordered relative file list per resolved target for this pass. Use the existing ignored-file, link, junction and standalone rules. Count raw bytes once per canonical copy, excluding settings and lock files.
3. **Decide refusal after checking completeness.** For positive limits, measure all eligible targets before parsing or hashing. Do not stop at the first overage. An unreadable tree later in the order must still win. Preserve reasons for failed walks and stats. A successful stat need not mean readable. On an otherwise oversized tree, check open permissions without consuming payload bytes where necessary. Limit probes to ordinary files, avoid blocking on special files and close handles promptly. Preserve handling of broken links and non-OK canonical entries. Emit `SnapshotTooLarge` with limit and measured total only for complete oversized input. Zero and None remain unbounded.
4. **Handle standalone qualification explicitly.** Declared skills need no content to establish membership. Roots requiring a description for loose Markdown need a bounded header check before membership is known. Keep the probe separate from full parsing and hashing. Do not equate the remaining budget with a sufficient header length. A tiny limit can split the opening fence. Do not load an incidental file's body to size the home. Cover valid, incidental, malformed and cutoff headers. For a header spanning several chunks, continue the bounded, cancellable probe until a decision is possible. Check malformed UTF-8 beyond the header before admitting a loose file when full validation is needed. Preserve existing qualifying behavior and handle inconclusive cases explicitly. Never silently omit a qualified skill or leak a search-only exception to the UI.
5. **Reuse work within one pass.** Reuse the measured listing for the initial fingerprint and capture where safe. Keep independent observation of captured bytes. If reusing a list would miss a membership change during capture, relist at that boundary. In particular test an added file removed before final validation. Preserve sorted relative paths, standalone source identity, original alias-specific metadata and existing newline and binary hashing. Enforce the remaining raw byte limit while reading chunks, including files grown since sizing. Keep bounded reads for discovery too. Charge the retained payload once even if multiple stages inspect it. Retain the captured aggregate and standalone fingerprint checks plus source reparse with original source path, dictionary, body and raw header comparisons.
6. **Optimize validation without skipping evidence.** Re-enumerate roots, links and file membership freshly. For a validation candidate with matching identity, source selection and membership, compare fresh file bytes against captured data in cancellable chunks. Only reuse a verified parse or fingerprint when the corresponding bytes and interpretation are identical. Fall back to the existing independent computation whenever uncertain, including normalized newline differences. Keep the two indexes independent and preserve the original comparison of their complete ordered entries, hits and unreadable roots. Compare scan, Doctor, display paths, symmetric location pairs, config presence and bytes, resolved controls and effective home again before publication. Keep the validation pass bounded if files grow. Report observed changes through the existing exception contract.
7. **Profile and verify.** Measure where time remains before further changes. If repeated path resolution dominates, restrict any reuse to the same observation phase and prove retargeting is detected at validation. Never trade away an independent check for a timing improvement.

## Tests and measurement

Use temporary mock homes, the sandbox and a non-root account. Keep deterministic mutation hooks and existing assertions in `tests/test_session_snapshot.py`, `tests/test_snapshot_budget.py`, `tests/test_incomplete_tree.py` and controller tests. Add focused cases for the following.

| Trigger | Required observation |
| --- | --- |
| Oversized declared directory, standalone file and many aliases | No skill parse, hash or payload reads before refusal. Exact total, no double count, no result published |
| Exactly at limit, one byte over, zero, None, large settings | Inclusive limit, correct refusal and unchanged exclusions |
| Denied child or file and another oversized skill, both orders | IncompleteTreeError with the original reason, including a file that can be statted but cannot be opened |
| Growth after sizing, including LF to CRLF | Actual raw byte ceiling enforced before buffering an unbounded file |
| Same-size change with restored timestamp, transient standalone change, file added or removed, link retargeted | SnapshotChanged whenever the prior checks would have observed the change |
| Cancel during sizing, chunk reads, validation and final publication | CaptureCancelled, no partial generation, previous view preserved |
| Stable aliases, suffixless target, case variants, binary data and configuration changes | Live report parity on stable input, changed inputs rejected, no reads on navigation |

- Use the same script, machine, Python and fixture on the base and candidate. Warm up, then record at least five runs per case and compare medians for startup, refresh and refusal. Verify identical inventory, report fields and retained data on success. Run both a primary comparison against the same base as the PR and a check against the latest integrated main if it has advanced. Report raw counts and equivalent operations so moving a call behind another helper cannot masquerade as a speedup. Include payload size and limits. Keep timing out of flaky CI assertions.
- Require a clear, repeatable reduction in successful wall time, parsing, hashing and file walks, plus zero payload parsing and hashing on declared oversized input. If measurements are flat or worse, profile and iterate. Report any remaining cost honestly. Check a byte-heavy fixture for memory regressions and confirm no target changes.
- In isolation, reintroduce late refusal, charge aliases twice, ignore unreadability, remove the growth guard, trust unchanged timestamps or skip cancellation individually. Identify the failing test for each, restore clean code and rerun. Keep the existing transient-change and configuration controls meaningful.
- Run focused snapshot, discovery, incomplete-tree and TUI session tests, then `pytest --cov=skill_lens`, `mypy`, `ruff check .`, `ruff format --check .`. Supply results and before/after measurements for review. Open the PR with `Fixes #37` only after review. Verify the final revision and platform checks before merge.

## Review decisions

- Simply forwarding the search budget is insufficient. Search refuses a lower bound early, can skip unmeasurable entries and uses its own exception types. Snapshot refusal needs the full total and correct error precedence.
- Metadata-only validation was rejected because content can change without detectable metadata differences. Reusing the first pass across refreshes or omitting the second pass would also violate the existing consistency tests.
- The previous benchmark is historical. Compare with the verified current base and decouple successful and refused measurements. Count the necessary loose-Markdown qualification separately. Document any residual limitation before sign-off.
