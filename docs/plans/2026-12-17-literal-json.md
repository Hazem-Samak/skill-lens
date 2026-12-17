# Preserve literal CLI JSON for issue #22

Status: Agreed
Authorization: Owner requested branch-only planning, two independent approvals, freeze and immediate implementation, followed by independent reviews and coordinator judgment. Owner authorizes additional rounds until both reviewers and coordinator agree. No merge or release.
Roster: Codex GPT-6.3 Astra Medium coordinates, reviews and judges. Pi River DeepSeek V4.1 Flash 1214 Max implements. Grok Build (local CLI) 4.7 High and MiniMax Code M3.1 Flash Max review both stages in fresh T3 contexts. Requested families are distinct. Catalog availability alone does not confirm execution.
Reference: c898bc2e5b15db36a320e57b200588354ccbeb95
Risk and review: High. Scripts consume these bytes. Grok checks compatibility and scope. MiniMax checks whether tests detect corruption across output streams.
Expected child tasks: 5 before corrections (two plan reviews, one implementation, two final reviews).

## Outcome and evidence

On base 44203d16226afbf83e1e2c50192f077f6c392deb, piping the result of
`_emit_json({"description":"score :100: then :rocket:"})` through cat produced
`score 💯 then 🚀`. Valid JSON can silently carry altered values.
In skill_lens/cli.py:152–175 Rich 15.0.0 still processes emoji despite markup being off.
The seven callers are scan, why, agents, diff, doctor, compare and search.
Report already bypasses Rich at lines 720–736. The serializer in
skill_lens/models/__init__.py:84–90 escapes tabs and non-ASCII characters.
A raw pseudo-terminal and a pipe produced the same corrupted emoji and preserved escaped tabs. Tests of parsed objects alone cannot prove exact bytes.

## Scope and implementation

1. In tests/test_cli.py or a new tests/test_cli_json.py, first reproduce the
   shortcode substitution with a failing test. Use temporary fixtures and
   set_test_home from tests/fixtures/oshelpers.py. Never scan the real home.
2. In skill_lens/cli.py route _emit_json through the existing report byte
   writer (a private rename with all callers updated is fine). Write exactly
   `(dumps(payload) + "\n").encode("utf-8")` once, flush, and retain its text
   fallback for streams lacking a buffer. Keep report stdout and exclusive
   file creation unchanged. Preserve stream preparation on Windows.
3. Owner approved literal errors. Disable emoji processing on every
   Skill Lens error_console.print call with emoji=False, retaining
   disabled markup/highlighting, wrapping policy and stderr routing. Test
   quoted names and paths containing shortcodes and brackets, using synthetic
   values where a platform forbids colons. Keep Typer's own messages unchanged.
4. Add a concise Fixed entry under Unreleased in CHANGELOG.md.
   Also allow tests/test_report.py solely for the local cross-command test below. Only these files and this plan are in scope. Preserve all keys, ordering,
   defaults, exit codes, ordinary text rendering, TUI, dependencies, and
   read-only behavior. No snapshot or golden changes.

## Acceptance

- Exercise all eight commands via raw CliRunner (no ANSI stripping). Compare stdout_bytes to canonical
  bytes from the expected model or an independently captured pre-output
  payload, never by reserializing actual stdout. For fixed data such as agents,
  a controlled payload at the model boundary is fine. Include actual skill
  text containing :100:, :rocket:, brackets, a tab and accented and Chinese
  text across the suite. Check a long line, no raw CR and one final LF.
  Use independent standard json.dumps(sort_keys=True, indent=2) on a single
  captured payload before output, plus a literal expected byte example with
  unsorted input keys to pin the serializer. Do not rebuild live data.
- Require a literal shortcode in each expected payload before comparing.
  For scan, why and report use a real skill description. For search
  match a description so the returned snippet contains the shortcode.
  For diff use changed body lines, doctor a finding message, compare a
  skill name, agents an agent name. Where data is fixed or hard
  to produce portably, inject a shortcode into an existing field of the
  test payload (for agents, a list entry’s name) before serialization, keeping the actual
  command and output path live. Prove each affected command fails on old
  behavior. Report already works, so use a temporary report-only mutation for that guard.
  Add a shortcode skill locally after build_acceptance_farm in
  tests/test_report.py::test_nested_payloads_are_byte_identical_to_command_json,
  leaving shared fixtures and goldens unchanged. Use a colon-free folder
  and valid quoted YAML such as `description: "score :100: then :rocket:"`.
  Before comparing, require literal `:100:` in the new skill’s description
  in report’s nested scan and in the standalone scan (including its raw
  stdout bytes). Missing descriptions must fail even if both scans agree.
  Resolve sandbox paths consistently. Verify the text-only
  fallback separately. Retain report file/stdout parity checks.
- Verify exact output before exit 1 for both scan and doctor with triggering
  --fail-on fixtures. Check default exit 0 for the same data.
  Require raw stderr bytes preserving quoted shortcodes and brackets for
  why with an unknown agent and report with an existing output destination
  (mock _report_output_problem where needed, keeping error_console live), empty stdout and exit 2.
  Guard all CLI error_console.print sites statically for explicit
  emoji=False, markup=False and highlight=False,
  ensuring the guard visits calls and detects a removed keyword.
- Demonstrate the same adversarial JSON through an actual subprocess pipe
  and a terminal (a POSIX pseudo-terminal with output translation disabled
  is suitable). Record commands and results. Keep automated tests portable,
  with Windows paths free of illegal filename characters. Distinguish local
  proof from platforms only covered by CI.
- Prove regression guards fail for the intended reason on old behavior or
  controlled temporary mutations, then pass on restored code. Retain evidence
  outside the checkout. Run pytest --cov=skill_lens, mypy, ruff check . and
  ruff format --check . on baseline and final tree. Coordinator verifies
  scope, results and reviewer decisions before branch delivery.

## Review decisions

Round 1 on 3b6542dd: Grok passed. Adopt its per-call stderr, Windows,
raw writer and exit checks. MiniMax requested changes B1–B4, accepted:
14 sites need coverage, a description did not reach doctor or compare,
the serializer must not verify itself, and the nested scan differed from
standalone scan on a shortcode fixture. Report itself passed before the fix,
so a mutation replaces the impossible old-code failure for that command.
Accept S1/S3 raw runner and single capture. S4/S6 ordinary text and TUI
stay unchanged. Defer S2 pre-flush because no earlier stdout text exists
on these paths. Keep S5 terminal proof external per Grok for portability.
Both tasks completed without checkout changes.

Round 2 on ad15b086. MiniMax passed. Grok requested a valid quoted
description and explicit token assertions in the parity test. Accepted
after reproducing equal, token-free scans with unquoted YAML and unequal
scans with quoted YAML. Adopt both reviewers’ field corrections, report-only
mutation, stream and path guidance. Keep the static guard scoped to CLI
errors because all 14 calls are there. Note unchanged human rendering
in the changelog. T3 confirmed requested reviewer settings and full-access
plan mode in both rounds. Upstream effort remains unverified.
Both reviews completed without checkout changes.

Round 3 on 203abbf5f8cc4e94d3c6efda2e6a78b832c384113d220e2505206dbddd747c5e.
Grok and MiniMax passed. Coordinator agrees. Both withdrew the parity concern.
All six planning tasks settled. Fingerprints stayed unchanged during each
wave. T3 confirmed the requested models, settings and modes, with no
independent upstream effort confirmation. Baseline checks passed locally
with 1,739 tests passed and 9 skipped.

Use raw quoted YAML in the local parity test and the same resolved sandbox.
Keep the existing builders. Item 1 authorizes the CLI test file. Existing
raw runner and block scalar examples are useful for the other tests.
Exact bytes already detect ANSI. Each affected command needs its own
failure evidence and report needs its own mutation. Windows pipes already
request LF, so no claim of a new Windows line ending policy is warranted.
The stderr fix preserves shortcodes and brackets. Rich still expands tabs
in human messages. Raw stderr is outside this issue's formatting change.
