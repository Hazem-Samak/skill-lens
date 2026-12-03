# Plan: native Windows support

Status: Agreed

Authorization: The contributor (GitHub `tezo18`) asked for a Windows version with
feature parity, heavy testing on Windows, and the usual GitHub steps (fork
branch, pull request). **Owner decisions still open**, each stated in the pull
request and accepted only by merging it: (1) `AGENTS.md` golden rule 5 and the
specification say "no Windows support in v1"; this plan proposes lifting that
rule. (2) One new registry root for Codex on Windows, labelled `documented`
from the vendor's source repository (D5). Nothing here releases, publishes, or
bumps a version.

Reference: da8320406c66b8b6fdf8a4d70301c24e2c3e45e5

Risk and review: **High** (council §5). The work touches path resolution
(`core/paths.py`), symlink handling, unreadable-directory handling, the test
harness, CI and the "no Windows" project rule. Two plan critics and two final
critics, with complementary questions: (A) project rules, compatibility and
unchanged macOS/Linux behaviour; (B) Windows behaviour and test gaps.

Expected child tasks: 2 plan critics + 2 implementer phases + 2 final critics = 6
before corrections.

## Roster

Named by the contributor for this mission only.

- Coordinator, planner and reviewer: Anthropic Claude Fable 5.2, effort high
  (Claude Code desktop session).
- Implementer: Anthropic Claude Opus 5.5, effort medium (Claude Code subagent).
- Critics (plan and final): Anthropic Claude Fable 5.2, effort high, each in a
  fresh subagent context with the verbatim read-only guard.
- **Family disclosure:** every participant is in the Anthropic Claude family.
  Critics have context independence, not family diversity. The contributor
  named this set, which is the recorded acceptance of the overlap for this
  mission; the owner may ask for a different-family review before merge.
- Evidence: requested as above. Configured: the Agent tool was called with
  `model: "fable"`, `effort: "high"` for critics and will be called with
  `model: "opus"`, `effort: "medium"` for the implementer. Confirmed: each
  critic's session reported model id `claude-fable-5-2`; the effort setting is
  not visible from inside a session and stays unverified.

## Outcome

`pip install skill-lens-cli` works on Windows 10/11 with Python 3.11 to 3.14, and
every existing feature behaves the same there as on macOS and Linux: `scan`,
`why`, `agents`, `diff`, `doctor` (with `--suggest`), `compare`, `search`,
`report` (with `--output`), `--json`, `--sandbox`, `--cwd`, `--fail-on` exit
codes, and the optional full-screen app. Output on macOS and Linux does not
change by one byte. CI proves it on `windows-latest`.

## Current state (measured 2026-12-02, upstream `main` at `261cbce`)

Machine: Windows 11, Python 3.13.14, Textual 8.2.8, tools pinned as in `uv.lock`.
Git `core.autocrlf=true`; the account has **no** symlink privilege (Developer
Mode off), which is the normal state of a Windows PC.

Baseline: `pytest` gives **279 failed, 1 collection error, 1282 passed, 14
skipped**. Grouped by cause:

| Count | Cause | Kind |
|---|---|---|
| ~202 | Tests create symlinks; Windows refuses without the privilege (`WinError 1314`) | test harness |
| 1 file | `tests/test_parser.py` calls `os.geteuid()` at import; it does not exist on Windows | test harness |
| ~25 | Text snapshots and assertions see `~/.claude\skills\deploy` (mixed separators) | **product** (`paths.display`) |
| ~10 | Tests make a folder unreadable with `chmod 000`, which Windows ignores | test harness |
| 4 | Tests create names that Windows forbids (`WinError 123`) | test harness |
| several | Git checked fixtures out with CRLF line endings; no `.gitattributes` | repo |
| 2 | Codex "disabled skill" matching splits on `/SKILL.md` only | **product** (`core/config.py`) |
| ~12 | Rich draws square boxes instead of rounded ones when it detects an old-style Windows console (it does under pytest), so snapshots differ | test harness + D7 |
| 13 | `scripts/smoke_wheel.py` assumes the POSIX virtual-environment layout | script |
| rest | Follow-on failures of the causes above (`StopIteration`, JSON errors) | to confirm |

The commands already run on Windows (checked by hand with `--sandbox`): no crash,
JSON is valid, absolute paths are native (`C:\Users\...`).

Product defects found by reading the source:

1. `paths.display` builds `f"~/{relative}"`, so Windows shows `~/.claude\skills\x`.
2. `resolver._lexical_display` and `ResolvedControls` Codex matching in
   `core/config.py` (lines ~512-533) compare path strings using `/` only.
3. `paths.home()` reads `HOME` first. Windows agents do not: Node's
   `os.homedir()` and Rust's home lookup use the user profile. A shell that sets
   a different `HOME` (MSYS2, Cygwin) would make Skill Lens inspect the wrong
   folder.
4. A **junction** (the folder link Windows users can create without special
   rights, `mklink /J`) is not a symlink to Python: `Path.is_symlink()` is
   false and `stat.S_ISLNK` is false. Today a junction-based skill farm is
   reported as plain copied folders, the cycle guard in `parser.canonicalize`
   never sees it, and Doctor's link checks skip it.
5. `registry/loader.AgentRoot.is_absolute` is `path.startswith("/")`. On Windows
   `/etc/codex/skills` would be probed as `<current drive>:\etc\codex\skills`.
6. When output is piped or redirected, Python on Windows encodes with the legacy
   code page (cp1252 here). A skill name or description outside that code page
   raises `UnicodeEncodeError`.

Unknowns to settle during implementation are listed under "Open questions".

## Decisions (the contract)

**D1. Home folder.** On Windows `paths.home()` returns the sandbox if set, else
`%USERPROFILE%`, else `HOME`, else `Path("~").expanduser()`. macOS/Linux keep
today's rule (`HOME`, else `~`). Still resolved at call time, never at import.
The platform test is a parameter of a small pure helper, so both branches are
unit-tested on every operating system. A leading `~` in `--cwd` and `--sandbox`
(`cli.py` ~L234/242, `discovery.normalize_cwd`, `paths.set_sandbox`,
`paths.xdg_config_home`) expands, on Windows, through the same
environment-only helper (never the sandbox), so `~` and the un-sandboxed home
can never name different folders. macOS/Linux keep `expanduser()` exactly as
it is, including `~user` forms and today's refusals.

**D2. Display form.** A path under the home folder is shown as `~/a/b/c` with
forward slashes on every platform (`~` is shorthand, not a real path, and
PowerShell accepts it). A path outside home is shown in the operating system's
own form. `resolver._lexical_display` follows the same rule and stays free of
file-system access. Text snapshots therefore stay identical across platforms.

**D3. JSON.** No key is added, renamed or removed. Path values stay real,
absolute, native paths (`C:\Users\me\.claude\skills\x` on Windows).
`relative_path` values that already use `as_posix()` keep doing so. The few
JSON strings that already carry a `~` display form (Doctor messages) follow D2.

**D4. Links.** One shared helper decides "is this a link": a symlink on any
platform, or a junction on Windows (reparse tag `IO_REPARSE_TAG_MOUNT_POINT`,
readable from `lstat()` on Python 3.11+, so no `Path.is_junction` dependency).
It branches on `sys.platform == "win32"` so `mypy --strict` passes on every
platform.

- Every current `is_symlink()` / `S_ISLNK` decision in `skill_lens/` goes
  through it. The JSON field keeps its name `is_symlink` and is true for a
  junction.
- **Tree walks treat a junction inside a skill as macOS/Linux treat a
  directory symlink there today.** Measured on Windows now: a junction back to
  its own skill folder was followed 190 levels deep, and a junction to an
  outside folder pulled that folder's files into the skill's fingerprint.
  Today's macOS/Linux behaviour (read from `os.walk` and the source), which
  the Windows junction must reproduce:
  - a *live* directory link is not descended and contributes no entry, hash or
    size to `hasher.iter_files` and its users (`discovery.py` ~L895,
    `snapshot.py` ~L325, `diff.py` ~L165);
  - a link that cannot be resolved (broken, unreadable, or pointing at itself
    so that it never reaches a real folder)
    makes the tree incomplete (`IncompleteTreeError`), with the same reason the
    matching symlink case gives today. It is never silently dropped;
  - in the OpenCode walk (`discovery.py` ~L692-740) a nested link stays visible
    as an entry and is then not descended; the Pi walk (~L781) and the generic
    walk (~L817) keep their own current rules for links.
  The folder a walk *starts* from may itself be a link and is still walked
  (`tests/test_hasher.py` relies on that). The change is a Windows-only
  addition for junctions: the walk code that runs on macOS/Linux is not
  altered, and trees without links hash exactly as before. A macOS/Linux twin
  test pins the directory-symlink side of this rule, which nothing pins today.
- `canonicalize` follows junctions with the same cycle, broken and unreadable
  results as symlinks. From the text `os.readlink` returns it strips `\\?\`
  only in front of a drive letter and turns `\\?\UNC\` into `\\`; a
  `\\?\Volume{...}` target (a mounted volume) is left as is and resolved by
  `realpath`. Where Windows reports a file ID of 0 (FAT, some network shares)
  the cycle guard adds the normalised path to its key so two different links
  are not mistaken for a loop. macOS/Linux code paths are unchanged.

**D5. System root.** Codex's admin folder is `/etc/codex/skills` on Unix and
`%ProgramData%\OpenAI\Codex\skills` on Windows (see "Registry evidence").

- `codex.toml` gains one root, `codex_programdata`, placed immediately after
  `codex_etc`, with `path = "%ProgramData%/OpenAI/Codex/skills"` and the same
  kind, scope, rank and rule as `codex_etc`. `evidence = "documented"` (the
  project already accepts a vendor's canonical repository as documentation:
  `pi.toml`, `docs/archive/PHASE6_PLAN.md`). Commit-pinned permalinks go in a
  TOML comment, because the agent-level `source` URL names only the Unix path.
  No new TOML key and no new enum value is needed.
- **The platform filter lives at load time**, in the registry loader, as a pure
  function that takes the platform as a parameter and decides from the path
  text alone: a path starting with `/` is dropped on Windows; a path starting
  with `%ProgramData%` is dropped everywhere else. On macOS/Linux the loaded
  Codex definition has exactly today's 6 roots in today's order. On Windows it
  also has 6, with `codex_programdata` where `codex_etc` was. Nothing
  downstream filters, so `agents` output, root counts in goldens and the
  full-screen app cannot differ from today on macOS/Linux.
- `AgentRoot.is_absolute` keeps its name and means "system root outside the
  home folder": true for a path starting with `/` or with `%ProgramData%`.
  The seams that only *ask* that question cover the new root unchanged: live
  scans only and never under a sandbox (`discovery._absolute_roots_allowed`),
  and the three test-isolation points (`tests/conftest.py`,
  `tests/test_live_system_root.py`, `tests/fixtures/discovery.py`).
- The seam that *builds the folder* does change: `discovery.py` ~L400 returns
  `Path(root.path)` today. One pure function, with the environment passed in,
  turns a system root into a real folder: `/...` as today; `%ProgramData%/...`
  becomes the `ProgramData` variable (else `C:\ProgramData`) joined natively
  with the rest. Codex asks Windows for the same known folder; the TOML comment
  records that the variable is our stand-in for that call. Because the autouse
  test isolation replaces this seam, the function gets its own unit tests on
  the un-patched code, and a mutation.
- Wherever a root's path is shown (the resolver's "absolute root ..." reason at
  `resolver.py` ~L510 and the full-screen app's Agents detail; the `agents`
  table and JSON show only a root count) the
  registry text is shown as written, so Windows users read
  `%ProgramData%/OpenAI/Codex/skills`. Discovered skill paths are real native
  paths as everywhere else (D3).
- The root-specificity value used for tie-breaking (`discovery.py` ~L1024,
  `len(Path(root.path).parts)`) is pinned by a test so the Windows root sorts
  exactly as `codex_etc` does.

**D6. Path text matching.** Wherever product code compares path *strings*
(Codex `[[skills.config]]` disabled paths, home-prefix collapsing), Windows
comparison ignores the difference between `\` and `/` and between upper and
lower case. macOS/Linux comparison is unchanged, byte for byte.

**D7. Piped output.** Measured today on Windows: a redirected `search` with an
Arabic description exits 1 with `UnicodeEncodeError`; redirected `scan --json`
has CRLF line ends while `report` has LF; tables fall back to ASCII boxes.

- **No entry-point change.** The installed command stays
  `skill-lens = "skill_lens.cli:app"` (pinned by `tests/test_phase5_gate.py`).
  `app` becomes an instance of a small `typer.Typer` subclass whose `__call__`
  prepares the streams and then runs Typer as before. Both real start-up routes
  go through `__call__`: the console script and `python -m skill_lens.cli`.
  Typer's eager `--help` / `--version` run inside it, so they are covered.
  Test runners that invoke the command object directly do not call it, so
  tests never reconfigure pytest's streams.
- Preparation, Windows only, for each of `stdout` and `stderr` separately when
  that stream is **not a real console**: `reconfigure(encoding="utf-8",
  newline="\n")`, skipped quietly for a missing stream or one without
  `reconfigure`. It changes the existing stream object in place, so consoles
  created earlier see it (Rich reads the encoding at print time; verified).
- "Real console" is decided by the stream's underlying raw object being a
  Windows console object, **not** by `isatty()`: `NUL` answers `isatty() ==
  True` yet still encodes with the legacy code page, and `search ... > NUL`
  crashed with an `isatty`-based check (measured). One pure helper holds this
  test.
- The "is this an interactive terminal?" gate that decides whether the bare
  command and `tui` open the full-screen app (`cli.py` ~L192 and ~L322,
  `_stream_isatty`) uses the same real-console helper on Windows. Measured
  today: with stdin and stdout on `NUL` both commands start the full-screen app
  and hang, where macOS/Linux print help (exit 0) and refuse `tui` (exit 2).
  macOS/Linux keep `isatty()` unchanged.
- Skill Lens's own Rich consoles (`cli.py`, `render.py`) are built through one
  factory that passes `legacy_windows=False` when the stream it writes to is
  not a real console, decided per stream, and passes nothing else, so on
  macOS/Linux the result is `Console()` exactly as today. Verified: redirected
  tables then use the same rounded boxes as macOS/Linux.
- Result: piped and redirected output of Skill Lens's own commands is UTF-8
  with LF line ends, the same bytes as macOS/Linux (verified by experiment for
  `scan`, `search`, `doctor`, `agents`, `why`, `diff`, `report`, each with
  `--json` where it exists, `--version`, and usage errors).
- Honest limits: panels that Typer itself draws (`--help`, usage errors) are
  UTF-8, LF and crash-free when piped, not box-for-box identical, because Typer
  builds that console internally. A file name that is not valid Unicode can
  still fail to print, as on macOS/Linux. Windows PowerShell 5.1's own `>`
  re-encodes whatever a program writes (it adds a byte-order mark and CRLF);
  that is outside the program and gets a README line.
- Tests pin `legacy_windows=False` through a fixture, not only by
  construction, so `pytest -s` in an old console cannot bring square boxes
  back. Byte assertions go through subprocess pipes or files, never a shell
  redirect.

**D8. Unreadable folders.** No product change is expected: an access-denied
folder raises `PermissionError` (errno 13) on Windows, confirmed by experiment.
Tests cannot use `chmod`. The test helper adds a deny entry for the **current
process's own security identifier** (looked up at run time, not the user name:
a deny by `%USERNAME%` was accepted by `icacls` and then not enforced), checks
that listing the folder now really fails before the test body runs, and removes
the entry in a finalizer even when the test fails. The entry is inheritable
(`(OI)(CI)(R)`), and the helper also checks that a child cannot be opened by
its full path, because `chmod 000` blocks children too and a plain folder-only
deny does not (measured). A file variant covers tests that make one file
unreadable. If the denial cannot be made
to take effect the helper fails or skips under D10 (d); it never lets the test
pass silently.

**D9. Read-only guarantee and "no real home in tests"** stay absolute. The
Windows mechanism is fixed here, not left to the implementer:

- One test helper, `set_test_home(monkeypatch, path)`, sets `HOME` on every
  platform and additionally `USERPROFILE`, `HOMEDRIVE` and `HOMEPATH` on
  Windows. `mock_home`, `bare_home` and every test that sets `HOME` directly
  (`test_live_system_root.py`, `test_paths.py`, `test_stage_c_repairs.py`,
  `test_tui_packaging.py`) use it. On macOS/Linux it does exactly what
  `monkeypatch.setenv("HOME", ...)` does today.
- An autouse fixture with its own `MonkeyPatch` points the same variables at an
  empty decoy folder before every test on Windows, so a test that sets nothing
  still cannot reach the real profile, including after `monkeypatch.undo()`.
- `scripts/smoke_wheel.py` gives child processes its scratch home through
  `USERPROFILE` as well as `HOME`, points `APPDATA`, `LOCALAPPDATA` and `TEMP`
  into the scratch folder, passes `SystemRoot` through (Windows programs need
  it), and never inherits the real profile.
- The protected-root guard compares with separators and case normalised on
  Windows, so it refuses both `\etc\codex` (what `Path("/etc/codex")` becomes
  there) and the resolved `ProgramData\OpenAI\Codex` folder.
- Real-profile guard: the real profile is captured once at
  `pytest_configure`; the autouse fixture asserts at the end of **every** test
  that `paths.home()` is not that folder. It is on the mutation list.

**D10. Tests are not weakened.** No existing test is deleted and no assertion is
loosened for macOS/Linux. On Windows a test may be skipped only for a stated
reason from this closed list: (a) needs a *file* symlink and the account lacks
the privilege (runs in CI, where the runner has it); (b) needs a file name
Windows cannot store; (c) asserts a POSIX-only fact (`/private` aliasing, mode
bits, root user); (d) the account cannot be denied access to its own folder
(the D8 helper proved it). Directory links in tests fall back to a junction
when the symlink privilege is missing, so link behaviour is still exercised
locally. Coverage must hold on each operating system separately
(`fail_under = 90`): logic that differs by platform is written as pure
functions taking the platform as a parameter and is tested on all three; a
`# pragma: no cover` is allowed only on a line that physically cannot run on
the other platform, each one listed in the implementer's report.

## Scope and boundaries

Allowed to change:

- `skill_lens/core/paths.py`, `parser.py`, `discovery.py`, `resolver.py`,
  `config.py`, `doctor.py`, `scanner.py`, `hasher.py`, `snapshot.py`,
  `system.py`, `skill_lens/registry/loader.py`,
  `skill_lens/registry/agents/codex.toml` (the one root in D5 only),
  `skill_lens/cli.py`, `skill_lens/render.py` (console construction, D7), and
  one new small module for the platform helpers (link test, console test,
  system-root folder) if cleaner. Other `skill_lens/` files only
  where a measured Windows failure requires it, reported as a deviation.
- `tests/**` (helpers, fixtures, new Windows tests), `scripts/smoke_wheel.py`.
- `.gitattributes` (new), `.github/workflows/ci.yml`, `pyproject.toml`
  (the Windows classifier only; `[project.scripts]` is not touched), `README.md`, `DEVELOPMENT.md`, `CHANGELOG.md` (Unreleased
  entry).
- Rule and specification wording, **in one separate commit** so the owner can
  accept or reject it on its own: `AGENTS.md` (rule 5; the "tests never touch
  real `$HOME`" rule gains the Windows variables), `SKILL_LENS_SPECIFICATION.md`
  (platform line, the Codex roots row, the TCC paragraph),
  `FULL_SCREEN_TUI.md` (its "No Windows support" line),
  `docs/process/profiles/project-profile.md` (bloat rule and test-isolation
  wording).

Not allowed:

- Any change to macOS/Linux output, exit codes, JSON shapes, goldens or
  snapshots. A snapshot or golden that needs regenerating means the change is
  wrong.
- Any registry TOML edit other than the single cited Codex root in D5.
- A blanket replacement of `\` with `/` anywhere: a POSIX file name may contain
  a backslash. D2 uses `as_posix()` on a relative path; D6 is a Windows-only
  branch. `resolver._lexical_display` and the Codex matching stay byte-identical
  on macOS/Linux, pinned by a POSIX test with a backslash in a folder name.
- New runtime dependencies (no `pywin32`, no `colorama`).
- Version bump, release, publishing, or any write to the user's machine.
- WSL-specific work (WSL is Linux and is already supported).

## Registry evidence

Researched 2026-12-02 against vendor sources (read-only research task; the
coordinator re-read the quoted Codex lines in the downloaded files).

| Item | Windows behaviour | Evidence | Plan action |
|---|---|---|---|
| Codex admin root `/etc/codex/skills` | `%ProgramData%\OpenAI\Codex\skills` | openai/codex at `986dc881`: `codex-rs/ext/skills/src/host_roots.rs` L174-179 (admin root is the system config folder plus `skills`), `codex-rs/config/src/state.rs` L231 (that folder is the parent of the system `config.toml`), `codex-rs/config/src/loader/mod.rs` L95-98 and L855-887 (`ProgramData` known folder, default `C:\ProgramData`, then `OpenAI\Codex\config.toml`). The public skills page names only the Unix path. | Add the root (D5) with `evidence = "documented"`, citing the canonical repository at a pinned commit, as `pi.toml` already does. An `inferred` label would make the same admin skill report "loadability unknown" on Windows only (`core/config.py` ~L394), which is not parity. The owner is asked to confirm this label in the pull request. |
| Claude Code `~/.claude` | `%USERPROFILE%\.claude` | "On Windows, `~/.claude` means `%USERPROFILE%\.claude`" (code.claude.com/docs/en/settings) | Covered by D1. No TOML change. |
| OpenCode config base | `%XDG_CONFIG_HOME%\opencode`, else `<home>\.config\opencode`; no `%APPDATA%` | anomalyco/opencode at `19a6b788`, `packages/util/src/global-roots.ts` L4-7 | Matches today's `xdg_config_home` rule. No change. |
| pi, grok, omp, dsh, qoder, windsurf, antigravity | No vendor statement that Windows differs from the home-relative paths | docs checked; nothing found | No change. |
| `skills` installer (vercel-labs/skills at `e097e348`) | Creates a **junction with an absolute target** on Windows, a relative symlink elsewhere; falls back to a copy if linking fails | `src/agents/installer.ts` L311-314, L446-447 | This is why D4 is required for parity. |

Seen but **out of scope** because they are not Windows gaps (the same gap exists
on macOS/Linux today): `CODEX_HOME`, `CLAUDE_CONFIG_DIR` and
`OPENCODE_CONFIG_DIR` overrides; Claude Code managed/enterprise skills;
OpenCode's system folder; the Windsurf and Antigravity documentation pages no
longer matching their TOML files. These are reported to the owner in the pull
request as follow-ups.

## Implementation steps

Phase 1 - make the existing suite honest on Windows.

1. `.gitattributes` with `* text=auto eol=lf` (never a forced `text`): text is
   checked out with LF on every platform and the 57 tracked binary files are
   left alone. The index is already LF, so this adds no renormalisation diff.
2. Test helpers in `tests/fixtures/`: create a link (symlink, or junction
   fallback for folders on Windows), make and restore an unreadable folder,
   detect privilege, write text with LF. Replace direct `symlink_to` / `chmod` /
   `geteuid` calls in tests with the helpers. Extend the protected-root guard
   and the home fixtures per D9.
3. Product fixes D1, D2, D4, D5, D6, each with a focused test.
4. `scripts/smoke_wheel.py` and its tests work with the Windows
   virtual-environment layout (`Scripts\python.exe`).

Phase 2 - Windows-specific behaviour and delivery.

5. D7, with subprocess tests that assert **raw bytes**: non-cp1252 text piped
   from `search` and `scan --json` (UTF-8, no `\r`), piped `--help` and
   `--version`, stderr redirected alone, `python -m skill_lens.cli`, and
   stdout and stderr sent to `NUL` with the exit code asserted (including a
   `doctor --fail-on` case), and the bare command and `tui` with stdin and
   stdout on `NUL`, which must exit 0 and 2 under a timeout instead of
   hanging. Child output that may be non-ASCII is read with
   `encoding="utf-8"`, never the locale default.
6. New Windows tests (skipped elsewhere unless the logic is
   platform-parameterised):
   - junction farm reported as one canonical skill with N entrypoints;
     junction cycle; broken junction; Doctor link findings over junctions;
   - a junction **inside** a skill folder: to an outside folder and back to
     the skill itself (not descended, fingerprint equals the same skill
     without it, walk ends); broken (tree reported incomplete, not clean);
     and inside an OpenCode root (still listed as an entry);
   - access-denied folder via the D8 helper, in `scan`, `doctor` and `report`;
   - CRLF `SKILL.md`, and BOM plus CRLF, parse and hash like the LF twin;
   - drive-letter and mixed-case spellings of one folder; Codex disabled path
     written with `\`, with `/`, and in another case;
   - `--cwd` on a different drive under `--sandbox` (clean refusal, no
     traceback) and, where the machine has a second drive, a junction to it;
   - home given by its 8.3 short name where the volume provides one;
   - `USERPROFILE` beats `HOME`; `~` in `--cwd` / `--sandbox` agrees with it;
     `/etc/codex/skills` never probed and the `ProgramData` root scanned live
     only, with the folder-building function tested un-patched; display form;
     `report --output`.
7. Audits the plan review could not finish, each ending in a fix or a recorded
   "nothing found": (a) every string comparison, dictionary key and sort key
   built from a path in `skill_lens/`, for case and separator sensitivity;
   (b) every baseline TUI failure that is not a link-privilege failure
   (`test_tui_clipboard.py`, `test_tui_help.py`, `test_tui_home.py`,
   `test_tui_app.py` ...), fixed without removing coverage;
   (c) everything POSIX-only in `scripts/smoke_wheel.py` and in
   `tests/test_tui_packaging.py` (which pins `venv/bin`).
8. CI: add `windows-latest` to the test matrix for Python 3.11-3.14, run the
   packaging job's wheel checks on Windows as well, and extend the CI-matrix
   gate in `tests/test_phase5_gate.py` to require the Windows entry.
9. Documentation and metadata listed in scope. The README gains a short
   "Windows notes" section: install; junction versus symlink; which terminals
   show the full-screen app and clipboard copy best; a file locked by another
   program is reported as "permission denied"; scanning a OneDrive-backed
   folder can make Windows download placeholder files.

## Acceptance

1. On Windows the four gates pass: `pytest --cov=skill_lens` (coverage >= 90%),
   `mypy`, `ruff check .`, `ruff format --check .`. Zero failures, zero errors.
   The loaded Codex definition has 6 roots on every operating system.
2. Every Windows skip matches a D10 reason, and the coordinator publishes the
   full skip list with reasons. Target on this PC: only file-symlink skips.
3. `git diff` shows no change to any file under `tests/fixtures/snapshots/` or
   `tests/fixtures/golden/` (after line-ending normalisation).
4. CI is green on ubuntu, macOS and Windows for all four Python versions; this
   is the proof that macOS/Linux did not regress and that real symlinks work on
   Windows.
5. Every new guard is mutation-tested: each of D1, D2, D4 (detect, cycle,
   broken, walk descends a live junction, broken junction dropped silently),
   D5 (platform filter, system-root flag, folder-building function), D6, D7
   (encoding, newline, console test using `isatty`, interactive gate using
   `isatty`, per-stream console), D9
   (real-profile guard) and
   the CI-matrix gate is deliberately broken once and a test must fail.
   Survivors are recorded.
6. A manual end-to-end pass on real Windows (PowerShell and `cmd`, plus the
   full-screen app in Windows Terminal) over a sandbox that contains a junction
   farm, a broken junction, a CRLF skill, a non-ASCII skill and an
   access-denied folder; every command and every screen is exercised and the
   transcript is kept.
7. A built wheel installs into a clean Windows virtual environment and
   `skill-lens --version`, `scan --json` and the full-screen app's import check
   run from it.

## Open questions

- Does any Windows-only Textual driver behaviour break a TUI test once links
  and paths are fixed? Settle by running the suite after Phase 1.
- Real symlinks cannot be created on the development PC. They are covered by
  CI. If CI shows a symlink-only defect, it is fixed before the PR leaves draft.

## Review decisions

Plan review round 1 (2026-12-02), two fresh-context critics, both
`changes_required`. Every blocker was accepted; none rejected or deferred.

| # | Critic | Finding | Decision |
|---|---|---|---|
| A-B1 | A | "Neutralise `USERPROFILE`" was undefined; unsetting it or faking it each breaks named tests, and the last fallback reaches the real profile | Accepted. D9 now fixes the mechanism (`set_test_home`, autouse decoy, `smoke_wheel` environment, real-profile guard test). |
| A-B2 | A | D5 did not say where the platform filter lives; a use-time filter would change `agents` output and golden root counts on macOS/Linux; test isolation keys on `is_absolute` | Accepted. D5: load-time filter, 6 roots on every platform, `is_absolute` covers the new root, protected-root guard extended. |
| A-B3 | A | `evidence = "inferred"` silently changes loadability to "unknown" on Windows only | Accepted. `documented` with pinned permalinks, following `pi.toml`; owner asked to confirm in the pull request. |
| A-B4 | A | Scope list missed `render.py`, `FULL_SCREEN_TUI.md`, the spec's Codex row, and the test-isolation wording | Accepted. Scope extended; rule and spec wording in a separate commit. |
| B-B1 | B | Tree walks descend junctions inside a skill (190-level self-loop; outside files hashed in) | Accepted. D4 "tree walks never descend a link", with tests and a mutation. |
| B-B2 | B | Piped JSON has CRLF line ends; encoding alone does not give identical bytes | Accepted. D7 sets `newline="\n"`; tests assert raw bytes. |
| B-B3 | B | D7 had no start-up point: consoles are built at import and `--help` / `--version` are eager | Accepted. D7 wrapper entry point, per-stream console factory, stated Typer limit. |
| B-B4 | B | `icacls /deny %USERNAME%` reported success but was not enforced | Accepted. D8 denies by the process's own identifier, verifies, restores; D10 (d) added. |

Suggestions adopted: `as_posix()` and Windows-only branches instead of blanket
replacement (A); `* text=auto eol=lf` (A); per-platform coverage rule (A, B);
CI-matrix gate extended and mutation-tested (A); root specificity pinned (A);
`\\?\` stripping limited to drive and UNC forms (B); file-ID-0 cycle key (B);
`sys.platform` for type checking (B); extra tests and README notes (B).
Suggestion not adopted: resolving `ProgramData` through a Windows API call
instead of the environment variable (A). The variable is set by Windows for
every process and avoids `ctypes`; the TOML comment records the difference.

Areas critic B could not finish (path-string audit, non-link TUI failures,
`smoke_wheel.py`) are now explicit implementation step 7 and are in the final
critics' questions.

Plan review round 2 (2026-12-02), two fresh-context critics. Both confirmed
their round-1 blockers closed (A-B1..A-B4, B-B1..B-B4, re-measured on Windows)
and each returned `changes_required` for narrow plan-text points, "no
redesign". All were accepted and are in the text above.

| # | Critic | Finding | Decision |
|---|---|---|---|
| A2-B1 / N1 | A, B | Moving the console script to a new `_entry` module breaks the pinned gate `tests/test_phase5_gate.py:87` and changes the wheel's entry point on every platform | Accepted, and resolved by **withdrawing the entry-point change**: D7 now prepares streams inside `app.__call__`. No packaging metadata changes; `python -m skill_lens.cli` is covered too. |
| N2 | B | "Not a console" was undefined and `isatty()` is wrong for `NUL` (measured crash, wrong exit code) | Accepted. D7 defines the console test and adds `NUL` tests with exit codes. |
| N3 | B | D5's "seams unchanged" was false where the folder is built (`discovery.py` ~L400) and where the root is named (`resolver.py` ~L510); test isolation hides both | Accepted. D5 names the folder-building function, what is displayed, an un-patched unit test and a mutation. The root is now written `%ProgramData%/...` in the TOML, so no new base or enum is needed. |
| N4 | B | "Never descend a link" was incomplete: a broken junction pruned silently would report a clean tree where macOS/Linux report an incomplete one | Accepted. D4 states the live, unresolvable and OpenCode cases, with tests and a mutation. |

Suggestions adopted in round 2: filter key derived from the path text and new
root placed after `codex_etc` (A); walk start may be a link, macOS/Linux walk
code untouched, macOS/Linux twin test (A); real-profile guard mechanism (A);
`smoke_wheel` environment and the `venv/bin` pin (A); roster evidence and the
list of owner-open decisions (A); `~` expansion through one helper (B);
inheritable deny entry plus a file variant (B); byte assertions through pipes
and the PowerShell 5.1 note (B); guarded stream preparation and the softened
"never raises" wording (B); fixture-pinned console setting (B);
separator-normalised protected-root guard (B).

Process note: council section 5 stops at two broad review rounds. Round 2
produced no disagreement, only accepted corrections, so no third broad wave was
run. Each round-2 critic was instead asked, in its existing context, one
targeted question: do the corrected paragraphs close your round-2 blockers?
Their answers are recorded below before the freeze.

Targeted confirmation (2026-12-02, same critics, existing contexts):

- Critic A: **pass**. A2-B1 closed; no test depends on `type(app)` and no
  registry test rejects the `%ProgramData%/...` path text; the plan "can be
  frozen as written". Wording suggestion on where a root path is displayed
  applied.
- Critic B: N1-N4 **closed**, re-measured (13 commands x 3 sinks: file, pipe,
  `NUL`; UTF-8, no `\r`, expected boxes and exit codes with the
  `app.__call__` design). One further finding of the same family, N5: the
  interactive-terminal gate also trusts `isatty()`, so the bare command and
  `tui` hang with stdin and stdout on `NUL` (measured on the unmodified
  build). Accepted exactly as the critic's "expected" text: one D7 bullet, two
  tests under a timeout, one mutation. Its three wording suggestions (D1 `~`
  rule limited to Windows, D4 "points at itself", UTF-8 decoding of child
  output) were applied.

Every blocker raised in planning is accepted and reflected above; none was
rejected or deferred. The contract is frozen at this text.


## Implementation and review record

Appended after the freeze; nothing above this heading was changed.

### Acceptance 5: mutation record (2026-12-03, Windows 11, Python 3.13)

Each guard was broken on purpose, one at a time. The focused tests
(`tests/test_windows_support.py` and `tests/test_windows_behaviour.py`) were
run against the broken code, the failing tests were written down, and the file
was restored byte for byte. `git status` showed the product files unchanged
afterwards. No mutant survived.

| Guard | What was broken | Tests that failed (count: examples) |
|---|---|---|
| D1 home | `USERPROFILE` and `HOME` order swapped in `oscompat.env_home` | 4: `test_env_home_windows_prefers_userprofile`, `test_expand_user_windows_uses_the_environment_home`, `test_tilde_cwd_agrees_with_the_home` |
| D1 `~` | Windows `~` no longer goes through `env_home` (`oscompat.expand_user`) | 1: `test_expand_user_windows_uses_the_environment_home` |
| D2 display | `paths.display` builds `~/{relative}` without `as_posix()` | 4: `test_display_is_idempotent_on_its_own_output`, `test_doctor_reports_a_junction_farm_and_a_broken_junction`, `test_home_given_by_its_short_name` |
| D2 lexical | Windows branch of `resolver._lexical_display` switched off | 1: `test_lexical_display_windows_ignores_case_and_separators` |
| D4 detect | `oscompat.is_link_stat` never reports a junction | 15: `test_broken_junction_is_reported_dangling`, `test_junction_cycle_ends_and_is_reported`, `test_doctor_reports_a_junction_farm_and_a_broken_junction` |
| D4 cycle | file-ID-0 path no longer joins the cycle key | 1: `test_link_cycle_key_adds_the_path_only_for_a_zero_windows_file_id` |
| D4 prefix | `\\?\C:\...` no longer stripped | 4: `test_canonicalize_follows_a_folder_link`, `test_junction_farm_is_one_canonical_skill_with_n_entrypoints` |
| D4 walk descends a live junction | `oscompat.walk` no longer prunes junctions | 1: `test_walk_lets_the_caller_see_a_link_before_skipping_it` |
| D4 broken junction dropped silently | `hasher.iter_files` no longer raises the link error | 3: `test_broken_junction_inside_a_skill_makes_it_incomplete`, `test_broken_folder_link_inside_a_skill_makes_the_tree_incomplete`, `test_self_pointing_folder_link_inside_a_skill_makes_the_tree_incomplete` |
| D5 platform filter | `/...` roots kept on Windows | 3: `test_root_platform_filter`, `test_codex_has_six_roots_on_every_platform[win32-...]`, `test_system_root_is_scanned_live_only_and_built_unpatched[win32]` |
| D5 system-root flag | `AgentRoot.is_absolute` false for `%ProgramData%` | 2: `test_codex_has_six_roots_on_every_platform[win32-...]`, `test_system_root_is_scanned_live_only_and_built_unpatched[win32]` |
| D5 folder-building function | `system_root_folder` ignores the `ProgramData` variable | 1: `test_system_root_folder_unpatched` |
| D6 Codex matching | Windows branch of `config.codex_path_disabled` switched off | 4: `test_codex_disabled_path_spellings[backslash/forward/other-case]`, `test_codex_disabled_windows_matching_ignores_case_and_separators` |
| D7 encoding | `prepare_streams` no longer sets UTF-8 | 2: `test_prepare_streams_really_switches_a_text_stream_to_utf8_lf`, `test_prepare_streams_reconfigures_only_windows_non_consoles` |
| D7 newline | `prepare_streams` no longer sets LF | 2: the same two tests |
| D7 console test using `isatty` | `is_real_console` answers `isatty()` | 3: `test_real_console_is_decided_by_the_raw_object_not_isatty`, `test_interactive_gate_uses_the_console_test_on_windows` |
| D7 per-stream console | `needs_modern_windows_console` ignores the stream | 1: `test_modern_console_needed_only_for_windows_non_consoles` |
| D7 interactive gate using `isatty` | `cli._stream_isatty` answers `isatty()` on Windows | 1 in the focused tests: `test_interactive_gate_uses_the_console_test_on_windows`. Also run against `tests/test_output_bytes.py`: 2 failed (`test_bare_command_with_stdin_and_stdout_on_the_null_device_prints_help`, `test_tui_with_stdin_and_stdout_on_the_null_device_refuses`, both hung until the 120 s timeout) |
| D7 start-up | `app.__call__` no longer calls `prepare_streams` | 1 in the focused tests: `test_app_call_prepares_streams_before_running`. Against `tests/test_output_bytes.py`: 20 of 29 failed (every piped or `NUL` byte test with non-ASCII text or a table) |
| D9 real-profile guard | `check_not_real_profile` never fails | 1: `test_real_profile_guard_fails_on_the_real_profile` |
| D9 protected root | Windows rule of `_is_protected_text` never matches | 1: `test_protected_root_guard_windows_rule` |
| CI-matrix gate | `windows-latest` removed from the test matrix in `ci.yml` | `test_ci_matrix_covers_both_claimed_platforms` |
| CI packaging gate | `windows-latest` removed from the packaging matrix in `ci.yml` | `test_ci_packaging_checks_run_on_windows_too` |

The CI gates also have a permanent negative-control test
(`test_ci_matrix_guard_rejects_a_matrix_without_windows`).

Survivors: none.

### Notes found during the mutation run

- A Phase 1 test (`test_app_call_prepares_streams_before_running`) patched
  the Rich console's `file` property. Undoing that pinned the shared console
  to pytest's capture stream, so later in-process tests lost their output
  whenever they ran after it. It now patches the private `_file` slot. It
  did no harm in Phase 1 only because no test file that runs later used the
  shared console; the new `test_windows_behaviour.py` does.

### Final correction round (2026-12-03)

Both final critics reported. Critic A passed; critic B found one blocker. Both
were fixed in one commit on top of the branch, with these changes:

- **B1 (blocker).** Two new tests matched Typer's error text while CI forced
  colour: under `GITHUB_ACTIONS` Typer treats any output as a terminal and
  splits `--cwd` with colour codes. The fixes:
  - The in-process runner now strips colour codes. It is one shared
    `tests/fixtures/plain_runner.py`, also used by `test_cli.py` and
    `test_tui_routing.py` instead of their two copies.
  - The child processes in `test_output_bytes.py` no longer inherit the
    colour-forcing variables.
  - The whole suite was run once with `GITHUB_ACTIONS=true CI=true`.
- **Wording (S2, S3).** The docs no longer state as measured fact that
  Skill Lens runs on Windows 10 and 11. They now say:
  - Windows 10 and 11 are the target;
  - CI runs `windows-latest` with Python 3.11–3.14;
  - the hand check was on Windows 11 with Python 3.13.
- **Doctor wording (S7).** On Windows, an unreadable root is explained as
  "access is denied (permissions)". The macOS/Linux text is unchanged.
- **Codex config with a byte-order mark (S10).** A Codex `config.toml` saved
  with a byte-order mark is now read as UTF-8 instead of being called
  malformed. This applies on every platform.
- **Smoke script (S5).** `scripts/smoke_wheel.py`:
  - uses the spelling-tolerant `is_inside()` for both provenance checks;
  - passes `ProgramData` through to its child processes.
- **Flaky timer test.** `test_tui_clipboard.py::test_notice_timer_is_replaced_and_expires`
  failed once in a full local run: its 0.4 s timer had margins of tens of
  milliseconds. It now uses a 2 s notice and places each check by the clock.
  It still fails if the first timer is not stopped.

### Deviations from the frozen text, recorded here

- **D8 deny entry.** The plan says `(OI)(CI)(R)`; the helper uses
  `(OI)(CI)(RD)`.
  - Measured: `(R)` also denies SYNCHRONIZE and READ_CONTROL, so the owner can
    no longer remove the entry. A probe folder was locked out and had to be
    recovered by low-level means.
  - `(RD)` ("list folder / read data") blocks listing and reading as
    `chmod 000` does, and restores cleanly.
  - `restore_read` is not recursive (no `/t`). Removing the entry from the
    folder also removes the copies its children inherited (measured), and a
    recursive `icacls` could follow a junction out of the test tree.
- **Accepted Phase 1 deviations.** The coordinator accepted these:
  - tree walks in the Pi and generic discovery walks also skip junctions;
  - `paths.display` passes its own `~/...` output through on Windows;
  - test builders write with `newline=""`;
  - the packaging mock also covers the `pip` fallback;
  - the TUI markup test name is `[x]y` on Windows;
  - three skips that already existed were relabelled with D10 (b) reasons.

### Windows-only lines and coverage off Windows (D10)

Coverage must hold on each operating system separately. These lines run in
real use only on Windows. Each is now also driven on every operating system,
through its platform parameter or a patched helper:

| Lines | How they run off Windows |
|---|---|
| `hasher.py` 84-86, 105 | `test_iter_files_records_a_pruned_link_it_cannot_resolve` patches the helpers |
| `oscompat.py` 116-117 | `test_unresolvable_link_reason_maps_every_error` |
| `oscompat.py` 131-134 | `test_prune_junctions_windows_branch_on_plain_folders` |
| `paths.py` 135 | `test_display_passes_its_own_output_through_on_windows` |
| `render.py` 67-69 | `test_make_console_windows_branch_on_every_platform` |
| `oscompat.unreadable_cause` (Windows text) | `test_unreadable_cause_wording_per_platform` |

No line is known to be unreachable off Windows, and no `# pragma: no cover`
was added. The proof is the per-OS coverage figure in CI, which is still open
(Acceptance 4).

### Windows skip list (this PC: Windows 11, Python 3.13, no symlink right)

27 skips, each with a D10 reason:

- 23 × D10 (a): the test needs a file symlink and the account lacks the right
  (`tests/fixtures/oshelpers.py`).
- 4 × D10 (b): file names Windows cannot store:
  - `|` in a folder name (`test_report.py`);
  - ESC in a folder name and in a file name (`test_search.py`, ×2);
  - two names that differ only by letter case (`test_session_snapshot.py`).

### Acceptance status

| # | Status |
|---|---|
| 1 | Met on Windows 11 / Python 3.13: four gates clean, coverage >= 90%, six Codex roots on every platform. |
| 2 | Met: every skip has a D10 reason (list above). |
| 3 | Met: no change under `tests/fixtures/snapshots/` or `tests/fixtures/golden/`. |
| 4 | **Open**: CI green on ubuntu, macOS and Windows has not run yet. |
| 5 | Met: see the mutation record above; no survivors. |
| 6 | Met, by the coordinator (receipt below). |
| 7 | **Open** as a CI result. The coordinator's local smoke lanes passed (receipt below). |

**Acceptance 6 receipt (coordinator, manual, Windows 11, Python 3.13).**

- The sandbox held: a junction farm; a broken junction; a junction loop and an
  outside junction inside a skill (not descended); a CRLF skill; Arabic text;
  an ACL-denied folder; and a divergent duplicate.
- Every command was run over it, and every one passed.
- Piped output was UTF-8 with no `\r`.
- `--cwd` on another drive gave a clean exit 2.
- The full-screen app opened in a real console and listed 9 skills.
- The smoke lanes archive, base, min, latest and tui all passed with
  uv-managed CPython 3.13.18.

### Roster and process notes

- The `Reference:` line at the top of this plan was filled in by commit
  `9d0a4f5` itself ("record plan ... frozen reference"). That change is the
  only edit above the freeze line after `da83204`.
- The coordinator is now Opus 5.5: the user switched the session model. The
  critics were Fable 5.2 at high effort. The implementer was Opus 5.5 at
  medium effort.
