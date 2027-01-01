# Plan: Prevent Special Files From Blocking Skill Inspection

Status: Agreed

Authorization: The owner requested [#70](https://github.com/Hazem-Samak/skill-lens/issues/70) with the same implementation and review process as #69. Use a dedicated branch, review the worker's changes and open a pull request against main only after verification. No merge requested.

Roster: Raycast Agents (Auto), active ChatGPT subscription. GPT-6.3 Astra High is coordinator and sole reviewer, GPT-6 Luna Max is implementer. The owner selected this same-family, sole-reviewer exception for this mission by referring to the preceding assignment. Raycast confirms the active Astra model and lists Luna with Max available. Coordinator effort and provider-side execution are not independently visible. Implementation dispatch pending.

Reference: c104dd1f80ff2e49f9a5ffc826370fc3c7516301

Risk and review: High. File reads affect fingerprints, permission errors, and the reliability of several commands. Coordinator reviews the plan and resulting code for safety, compatibility and test effectiveness in place of separate critics.

Expected child tasks: One implementation task before corrections.

## Outcome

A named pipe is a special file that may wait for another program indefinitely. Finding one, directly or through a file link, alongside a skill document must not hang scan, Doctor or search. Keep the healthy skills and mark the affected fingerprint unverifiable.

## Current State

On main at `76e3d28bf5daa6523f748dd3225d503c227af054`, a temporary two-skill home returned two complete hashes. After creating an unopened pipe next to one SKILL.md, each of scan, Doctor and search timed out separately at three seconds.

In `skill_lens/core/hasher.py`, `iter_files` lists support files. Both `hash_file` and `_hash_file_bounded` use a blocking open before the read loop. Discovery already converts an `IncompleteTreeError` to an absent hash and incomplete traversal. The scanner and health checks consume that evidence. The separate installer checker in `core/installer_record.py` demonstrates checking file type before and after a nonblocking open, but has its own link restrictions.

## Scope and Boundaries

- Product changes: `skill_lens/core/hasher.py` only. Keep existing file inclusion and link semantics for ordinary files. Do not silently drop special files from the listing. No change to CLI schemas, settings, registry, snapshots, installer rules, dependencies or hash format.
- Tests: `tests/test_hasher.py`, `tests/test_incomplete_tree.py`, `tests/test_matrix.py`, `tests/test_search.py` and/or a new `tests/test_special_files.py`. Only adjust existing instrumentation where the file-opening mechanism changes. Preserve the strength of error injection, open-count and cancellation assertions. The coordinator owns this plan and receipt.
- Keep all tests in isolated temporary homes using existing fixtures or `set_test_home`. Leave unrelated local files untouched. Report a need for wider scope before proceeding.

## Implementation Steps

1. Write the failing regression first. Run any potentially blocking operation in a child process with a hard timeout. Cover a real named pipe and a separate link-only fixture whose target is outside the hashed tree. Never supply a writer.
2. Use one read-only opening path for both fingerprint modes. Reject known nonregular targets before opening them. Where supported, open nonblocking and validate the opened handle is a regular file before reading, even if the earlier file check was stale. Close handles on every path. Follow links to regular files as before, including binary mode on Windows.
3. Use the existing incomplete-tree error vocabulary and keep byte counts for completed reads. Preserve one-pass streaming, cancellation, text normalization, binary hashes, size limits and ordinary error classification. Check consumers rather than introducing new result fields.

## Acceptance

- Scan, Doctor and default bounded search return promptly in separate timeout-protected runs for pipes and links. Check real JSON outcomes, not just exit: the affected scan has no hash and incomplete traversal, Doctor diagnoses the problem, and a healthy sibling remains usable. Confirm bounded hashing independently refuses partial evidence.
- Prove that stale file-type information cannot result in a hang or false empty hash. Exercise links to regular files, permission and disappearance failures, byte budgets and cancellation. Use portable controls on Windows and skip actual pipe creation only where unavailable.
- Show the regressions fail without the fix, including a deliberate guard mutation in a time-limited process. Keep the existing test suite meaningful. Do not regenerate snapshots or weaken guards.
- Require passing `pytest --cov=skill_lens`, `mypy`, `ruff check .`, `ruff format --check .` and `uv lock --check`. The coordinator inspects the complete change and runs final verification before acceptance.

## Review Decisions

Accepted by the coordinator. The reproducible waits are in both fingerprint readers, not in the byte limit or the parser. A file-type check alone leaves a gap if a regular file is replaced with a pipe between checking and opening. Require nonblocking open and handle validation on POSIX. Rejecting all links or filtering the listing would break the specification's regular-link behavior or produce a misleading complete hash. Preserve the existing read-only and error checks, including matrix support-file open counts.

Baseline reuse under implementation loop step 1: the merged main tree and the verified #69 head have identical Git tree ID `08094112031fcbefb25586ae52c425163e5b202a`. The same session's macOS Python 3.11.16 virtual environment, commands and checked sources are unchanged. The full run had 2,427 passes, 12 skips, 90.79% coverage and passing type, lint, format and lock checks. The plan is the only new tracked material before implementation.

## Execution Receipt

One implementation task, as planned. Raycast accepted the active subscription's exact GPT-6 Luna ID with Max effort. The worker could not independently verify the configured settings or provider execution. About 20 minutes elapsed from the reference commit to the worker report. Token usage was unavailable.

The worker reported that seven timeout cases failed before the fix and passed afterward, with 319 focused tests passing. Removing the nonblocking flag made the stale-check case time out again. The worker restored the guard.

The coordinator reviewed the two readers, their callers and the test instrumentation. Both readers validate the opened file before reading. The coordinator's separate temporary Claude fixture returned valid JSON from all three commands within their time limits. The healthy hash stayed identical, the affected skill had no hash, and bounded hashing accounted for all 87 bytes read before the pipe. A link to a regular binary file still matched its target in both modes. Final suite results belong in the pull request.
