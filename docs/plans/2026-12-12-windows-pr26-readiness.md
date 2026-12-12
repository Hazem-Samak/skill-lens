# Windows PR #26: merge readiness

Status: Agreed
Authorization: Owner requested review and repair of #26, with the coordinator as sole reviewer and DeepSeek implementing; no council or independent reviewers. No merge or release.
Roster: OpenAI Codex GPT-6.3 Astra (high requested) coordinating; OMP task model tokenharbor/deepseek-v4.1-flash-1017:max implementing. Configured identities from the session and task catalog; no separate provider attestation.
Reference: aecd6492d725c2d128de5b02cc29ee08279078dd
Risk and review: High (filesystem traversal, config, frozen reports and packaging). Coordinator reviewed the Windows contract and branch against main b340210; owner explicitly replaced independent review for this mission.
Expected child tasks: eight parallel implementation units before corrections. Coordinator owns gates and commits.

## Outcome and boundaries

Finish [the Windows plan](2026-12-02-windows-support.md) on #26 head 70fb5b2. Preserve its documented BOM exception, system-root evidence, public output, supported versions, read-only guarantees and real-home isolation. No new dependencies, registry policy, workflow permissions, version changes, snapshot or golden updates. Only the PR branch is a delivery target.

## Findings and decisions

All below accepted. Each row owns the named code and its focused regression cases.

1. Doctor: failed Windows 3.11 job 149788488742 saw offset 3, not 0. Delaying Textual's second deferred redraw reproduced it locally. In `tests/test_tui_doctor.py` wait for actual restored focus, selection and scroll with existing deadlines; retain exact assertions and preserve the held refresh/quit check.
2. Console: `-u` exposes the raw console as the buffer itself. `core/oscompat.py` (console section) and `tests/test_output_bytes.py`: recognize both wrappers without treating NUL, files or pipes as interactive.
3. Links: `is_junction` treats failed metadata reads as ordinary directories, so a walker may descend an unknown target. In `core/oscompat.py` (link section), `core/hasher.py` and `tests/test_incomplete_tree.py`, prune uncertain children, surface incomplete hashes with path/reason, keep siblings visible and avoid quadratic pruning. Keep POSIX and explicit walk starts unchanged.
4. System root: `_winner_label` used a changed ProgramData instead of the discovered location. Use the winning entrypoint's parent for the nonrecursive Windows admin root; preserve Unix text. `core/resolver.py`, `tests/test_windows_support.py`.
5. Codex: Python 3.11 treats a single leading slash as absolute on Windows; it can resolve against an unintended drive. `core/config.py` and `tests/test_windows_behaviour.py`: require a fully qualified Windows path, preserve UNC, normalize disabled folder/document keys once for repeated queries, avoid doubled document suffixes, and keep POSIX matching exact.
6. Test isolation: `tests/fixtures/oshelpers.py`, `tests/conftest.py`, `tests/test_fixtures.py`. Do not traverse links during deny setup, lose failed restores from tracking or stop cleanup at the first failure. Keep inherited XDG config outside Windows tests. Exercise failures without changing real permissions.
7. Wheel validation: `scripts/smoke_wheel.py` and `tests/test_tui_packaging.py`. Substring matching accepted sibling prefixes, parent escapes and outward links. Require resolved containment while accepting aliases. Make Python provenance probes emit UTF-8 even with a legacy default; test behavior rather than counting source strings.
8. `README.md`, `CHANGELOG.md`, `SKILL_LENS_SPECIFICATION.md`: distinguish unreleased support from published installs, note the cross-platform Codex BOM exception and retain Markdown layout without added trailing whitespace.

## Acceptance

The coordinator verifies the actual changes, negative controls, delayed redraw, synthetic HOME cases and the four gates (`pytest --cov=skill_lens`, `mypy`, `ruff check .`, `ruff format --check .`). Require coverage at least 90%, unchanged goldens and snapshots, the two wheel jobs and all twelve platform/Python jobs green on the final PR head. Confirm no conflicts or outstanding change requests. The contributor's earlier Windows 11 manual pass is historical evidence, not a new run.

## Execution receipt

Eight OMP implementation tasks used `tokenharbor/deepseek-v4.1-flash-1017:max` (task receipts). Ten follow-up turns on those same tasks addressed review findings, mainly reducing duplicate helpers and tests, strengthening wheel checks and waiting for actual widget state. No review agents, failed launches or model substitutions. About 25 minutes from freeze to focused proof; billed token totals unavailable. The coordinator reviewed and ran checks. Console tests reuse the existing D7 fixtures in `test_windows_support.py`; two pruning test doubles there were updated for the error callback.

The original macOS baseline passed (1,719 tests, eight skips, 91.12% coverage). The focused run passed 393 tests with eight platform skips. A delayed Doctor redraw reproduced the CI failure before and passed after; a pseudo-terminal session opened Doctor, opened and closed JSON, and quit with exit 0. Running selected new cases against the old code produced 14 failures, including incorrect wheel origins, unsafe walks, console detection, stale roots and failed cleanup. Retaining inherited XDG config and removing UTF-8 from interpreter probes also failed their respective checks. Final hosted evidence belongs to the checks on the PR head, not an earlier green revision.

### Hosted correction to finding 1

On `0664ed1`, [Windows 3.11 passed but Windows 3.12 failed](https://github.com/Hazem-Samak/skill-lens/actions/runs/49029852314) in a different test. Diff JSON was still at row 261 when the test checked for row 0 after Home. Delaying the scroll by 360 ms locally exposed the same fixed-wait assumption in five of six related cases. The same DeepSeek task made one further test-only correction in `tests/test_tui_json.py`: wait for the expected position and focus using existing deadlines, and require PageDown to advance beyond Down. Recheck the delayed case and qualify the new head, not a retry of this run.
