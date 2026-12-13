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
- **Codex config with a byte-order mark, on every platform (review follow-up 3,
  2026-12-10).** `core/config.py:216` decodes a Codex `config.toml` with
  `utf-8-sig`, so on macOS and Linux a file whose first three bytes are
  `EF BB BF` now parses instead of being reported `malformed`.
  - The frozen text forbids this read literally: "Not allowed: any change to
    macOS/Linux output, exit codes, JSON shapes", and the pull-request
    description says macOS/Linux behaviour is unchanged.
  - Kept, by the owner's decision of 2026-12-10: the bytes after the mark are the
    same TOML document, so the same file should get the same answer on all three
    platforms. Refusing it only on macOS and Linux is the parity problem, not the
    goal.
  - Effect on macOS/Linux: exactly one input class changes — a Codex
    `config.toml` carrying a byte-order mark. It moves from
    "Malformed codex config" (and its "configuration confidence is unknown" note)
    to being read. No file without a mark, and no output that was already valid,
    changes at all.
  - Recorded only: no product code and no test changed for this item.
- **D5 root display: the resolver reason now names the real folder (review
  follow-up 1, 2026-12-10).** The frozen D5 bullet says that wherever a root's
  path is shown — naming "the resolver's `absolute root ...` reason at
  `resolver.py` ~L510`" — "the registry text is shown as written, so Windows
  users read `%ProgramData%/OpenAI/Codex/skills`". The owner accepted the review
  finding that this is wrong for that one site:
  - A `why` reason is read as a location ("Suppressed by the higher-priority
    copy in the absolute root …"), and on Windows the template names a folder that
    does not exist. D2 requires a path outside home in the operating system's own
    form, and D3 keeps real paths real.
  - `resolver._winner_label` now expands a `%ProgramData%` template through the
    existing pure helper `oscompat.system_root_folder`, via a new pure helper
    `resolver._absolute_root_text(path_text, environ)`. No new enum, base,
    registry field or TOML entry.
  - Left as written, by the same owner decision: `tui/agents.py:84` prints
    `Path template: {root.path}`, which is labelled a template listing, and the
    `agents` table and JSON, which show only root counts.
  - macOS/Linux are byte-identical: the load-time filter drops every
    `%ProgramData%` root, so the new branch never runs, and
    `_absolute_root_text("/etc/codex/skills", …)` returns the text unchanged
    (pinned by a test on every platform).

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
| `resolver._absolute_root_text` expansion branch (added by review follow-up 1) | `test_absolute_root_text_names_the_real_folder` and `test_winner_label_never_shows_the_windows_template[win32]`, both with an injected or patched `ProgramData` |

No line is known to be unreachable off Windows, and no `# pragma: no cover`
was added. The proof is the per-OS coverage figure in CI, now closed by
run 47952952064 (Acceptance 4, see "Second CI run").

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
| 4 | **Met**: CI run 47952952064 on head `04f45d0` (2026-12-08) is green on ubuntu, macOS and Windows for Python 3.11-3.14, plus the packaging job on ubuntu and Windows. Windows 1718 passed / 4 skipped at 90.92% coverage, macOS 1714 / 8 at 91.03%, ubuntu 1714 / 8 at 90.96%. The Windows run skipped *fewer* tests than macOS/Linux, so the real-symlink side ran there. |
| 5 | Met: see the mutation record above; no survivors. |
| 6 | Met, by the coordinator (receipt below). |
| 7 | **Met** as a CI result: the packaging job built, installed and ran the wheel on Windows in that same run. The coordinator's local smoke lanes also passed (receipt below). |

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

### First CI run and fixes (2026-12-08)

The branch was first merged with upstream `main` (`b340210`, "chore: ignore
tool scratch directories"): a merge commit, no conflict, because the branch
is already public.

CI run 47207285262 on `66c774e`: macOS and Ubuntu green on 3.11-3.14, both
packaging jobs green (Windows included). The Windows test jobs failed. Each
cause was reproduced on this PC before it was fixed.

- **CRLF in a snapshot fixture (all Windows versions, 1 test).**
  `test_snapshot_reports_match_live_reports` compares captured bytes with
  `b"nested text file\n"`, but its fixture wrote the file with
  `write_text` in text mode, which writes CRLF on Windows. The test needs a
  file symlink, so it is skipped here and ran only on the runner. Reproduced
  by standing a copy in for the file symlink: the CI message before the fix,
  a pass after. The fixture now writes with `newline=""`, as the shared
  builders do. Not a `.gitattributes` or `core.autocrlf` problem: the file
  is written at run time.
- **Broken or self-pointing directory symlink inside a skill (all Windows
  versions, 2 tests).** The runner may create real symlinks, so the test
  helper made a directory symlink there, not a junction. `os.walk` cannot
  tell that such a link is a folder and lists it as a file (on every
  platform). Reading it as a file then fails: macOS/Linux say "not found" or
  "too many levels of links"; Windows says "access denied" for both, so the
  reason was `denied` instead of `disappeared` / `io`. Measured here with
  junctions: opening a broken or self-pointing junction as a file raises
  `PermissionError` (errno 13), while `os.stat` raises `FileNotFoundError`
  (WinError 2) and `OSError` (WinError 1921) for them.
  New `oscompat.read_error_reason` keeps the old mapping and, on Windows only,
  asks `unresolvable_link_reason` when a `PermissionError` comes from a link.
  The hasher's four file-read mappings use it. Tests: a pure test of both
  branches on every platform, and a test that reads a broken and a
  self-pointing folder link as a file through `hash_file` and
  `hash_path_bounded` (a real symlink on POSIX and on the runner, a junction
  here). Mutation: with the Windows branch switched off, 3 tests fail.
  This PC cannot create a real symlink (no privilege, Developer Mode off), so
  the symlink side is proved by the next CI run.
- **Full-screen app tests timing out on Windows with Python 3.11 and 3.12
  (about 310 tests).** Not a product fault. Before 3.13, Windows'
  `time.monotonic()` (the asyncio clock) moves in 15.6 ms steps; 3.13 switched
  to a 0.1 µs clock. asyncio runs a timer due within one step at once, so the
  tests' `pilot.pause(0.01)` polling hardly slept (4210 polls in 19 s). The
  busy main thread starved the capture worker thread of the interpreter lock
  after each file-system call: one capture took 17-20 s instead of 0.4 s
  (0.6 s with a 0.2 ms lock switch interval, or with a 20 ms pause). The
  polling loops that wait for background work now pause
  `tests/fixtures/tui_timing.POLL_SECONDS` = max(10 ms, two clock steps):
  10 ms as before on macOS, Linux and Windows 3.13+, about 31 ms on Windows
  3.11/3.12. Time limits and assertions are unchanged.
- **Animated scrolls (found by the 3.11 run after that fix).** `end` and
  `home` scroll with Textual's 1 s animation. A key press sometimes returns
  before it ends (measured on 3.11: 0.04 s, offset 8 of 75 after a further
  50 ms; on 3.13 the press returned after 1.06 s at the end). Two tests then
  failed on 3.11, one every time and one under load. The tests that assert an
  exact end or top position after `end` / `home` now wait for it with their
  own wait helper instead of a fixed pause; the assertions are unchanged.

- **More timing races and a 3.11 junction walk (found by full local runs
  on 3.11 and 3.12).**
  - The Doctor scroll test read the offset while the `end` animation was
    still moving it (3.11 "assert 0 > 0", 3.12 "assert 16 == 14"); it now
    waits for the end first. A Home status test read the status before
    Home's after-refresh update ran under load; it now waits for it. The
    two Help "restores scroll" tests now let the screen's report worker
    land before setting a position the report would reset.
  - `Path.rglob` on Python 3.11 descends a Windows junction (3.12+ does
    not), so with this PC's junction fallback a junction loop or a broken
    junction made six fixture walks fail (WinError 1921 / 3). The fixture
    discovery walk and a new `tree_entries` helper use `oscompat.walk`
    instead. CI's runner makes real symlinks, which `rglob` never enters,
    so CI did not see this. On macOS/Linux the lists are unchanged.

Git Bash note (README, Terminals). Measured with Git for Windows' mintty
3.8.1: by default it gives programs a real Windows console, and the
full-screen app starts. With `MSYS=disable_pcon` (as in older versions)
stdin and stdout are pipes: `skill-lens tui` stops with "The terminal UI
requires an interactive terminal." (exit 2) and the bare command prints
help (exit 0). `winpty` gives the program a real console again and the app
starts.

Gates on this PC after the fixes (`GITHUB_ACTIONS=true CI=true`, uv-managed
CPython, `uv.lock` synced):

| Python | `pytest --cov=skill_lens` | Coverage |
|---|---|---|
| 3.11.18 | 1695 passed, 27 skipped, 0 failed | 90.42% |
| 3.12.16 | 1695 passed, 27 skipped, 0 failed | 90.41% |
| 3.13.18 | 1695 passed, 27 skipped, 0 failed | 90.32% |

The 27 skips are the D10 list above (23 x (a), 4 x (b)) on every version.
`mypy` (also with `--platform linux` and `--platform darwin`), `ruff check .`
and `ruff format --check .` are clean. The only product change is
`oscompat.read_error_reason` and its use in `hasher.py`; off Windows it
returns exactly the old mapping without looking at the path (pinned by a
test with `stat`/`lstat` that fail if called). Its Windows-only lines run on
every operating system through the platform parameter. CI must still show
the real-symlink side (Acceptance 4). *(Closed by the next run: see "Second CI
run".)*

### Second CI run and review follow-ups

Appended 2026-12-10 as the implementation record of the accepted PR #26 review
findings. Nothing above the freeze line changed. Two entries were added to the
existing "Deviations from the frozen text" section, and three earlier statements
in the record were amended — rather than only appended to — because they say
something that is no longer true: the "still open (Acceptance 4)" note in the
D10 coverage section, the closing sentence of "First CI run and fixes", and
acceptance rows 4 and 7.

#### Second CI run (2026-12-08, head `04f45d0`)

CI run 47952952064 is green on ubuntu, macOS and Windows for Python 3.11-3.14,
plus the packaging job on ubuntu and Windows.

| OS | Result | Coverage |
|---|---|---|
| Windows | 1718 passed, 4 skipped | 90.92% |
| macOS | 1714 passed, 8 skipped | 91.03% |
| ubuntu | 1714 passed, 8 skipped | 90.96% |

This closes Acceptance 4 (and Acceptance 7's CI half). The Windows run skips
fewer tests than macOS/Linux, so the real-symlink cases the development PC
cannot create ran there.

The commits after that run are the review follow-ups recorded in this section,
and they are re-proved by the next CI run rather than by this one.

#### Plan step 7a: the path-string audit (2026-12-10)

Every string comparison, dictionary key and sort key built from a path in
`skill_lens/`, checked for case and separator sensitivity on Windows. One row
per construct. Verdicts: `windows-safe` (correct as written there),
`already handled` (a Windows branch built for this), `fixed` (changed here),
`nothing found` (not a path construct), and `not fixed, reported` for the one
real Windows gap whose only fix would move macOS/Linux output — the brief for
this change forbids that, so it goes to the owner instead.

| Location | Construct | Verdict | Why |
|---|---|---|---|
| `core/hasher.py:60-63` | `_is_ignored`: `part in _IGNORED_DIRS`, `name in _IGNORED_FILES`, `name.startswith("._")` | windows-safe | Matched against `Path.parts` components, never a separator-split string; `.git` and `.DS_Store` are written by their own tools in that spelling. |
| `core/hasher.py:82` | `d not in _IGNORED_DIRS` inside the walk's `dirnames` filter | windows-safe | Same name-level comparison; the Windows-only junction prune runs after it. |
| `core/hasher.py:82,111` | `sorted(...)` and the fingerprint's sort key `p.as_posix()` | windows-safe | `as_posix()` gives one separator spelling on Windows, so keys never mix `\` and `/`. Case is ordinal, but NTFS cannot hold two names differing only by case, so the order is still unique. |
| `core/hasher.py:192,303` | `relative.as_posix()` as a hash input (`format_directory_entry`) | windows-safe | D3 keeps relative paths in POSIX form; one tree fingerprints identically on every platform. |
| `core/oscompat.py:98-100` | `link_cycle_key` adds `ntpath.normcase(ntpath.abspath(path))` for a zero Windows file id | already handled | D4's cycle key folds case and separators before joining; pinned by `test_link_cycle_key_adds_the_path_only_for_a_zero_windows_file_id`. |
| `core/oscompat.py:231` | `is_display_form`: `path == "~" or path.startswith("~/")` | already handled | Windows-only pass-through of `paths.display` output. A drive-relative spelling such as `~\x` is not recognised and is rewritten by `Path` — cosmetic, recorded under the not-adopted suggestions. |
| `core/oscompat.py:256-259` | `root_applies_to_platform`: `path_text.startswith("/")` / `startswith("%ProgramData%")` | windows-safe | Read on registry *template* text, which this repository writes with `/`. Pinned by `test_root_platform_filter` and by the TOML itself. |
| `core/oscompat.py:271-275` | `system_root_folder`: `path_text[len(prefix):].split("/")` | windows-safe | Same template contract. A `\`-spelled rest would collapse to one component, so the `/` spelling stays a registry authoring rule, not a runtime risk. |
| `core/config.py:529-538` | `_windows_codex_key`: `ntpath.normcase`, `rstrip("\\")`, `endswith("\\skill.md")` | already handled | D6's fold: case and separators normalised before the trailing document name is dropped. |
| `core/config.py:554-558` | `codex_path_disabled` Windows branch: a `set` of folded keys, `in` membership | already handled | Folder and document match each other in either direction, in any case or separator spelling (measured). |
| `core/config.py:561-575` | the POSIX branch's `endswith("/SKILL.md")`, `rsplit("/SKILL.md", 1)`, exact `.get(c)` | already handled | Byte-exact by design (a POSIX file name may hold a backslash); pinned by a backslash-in-a-folder-name test. |
| `core/config.py:793-804` | building `codex_paths_map`: `os.path.normpath`, `os.path.join(norm, "SKILL.md")`, `norm.endswith("/SKILL.md")` | windows-safe | On Windows `os.path` is `ntpath`, so `endswith("/SKILL.md")` is always false (measured) and the extra key written is `…\SKILL.md\SKILL.md`. Harmless: the `norm` key itself already folds to the folder, so both directions match; the junk key only matches a folder literally named `SKILL.md`; and the map never reaches any output. |
| `core/config.py:787` | `os.path.isabs(p_str)` on a configured path | windows-safe | Windows answers true for a drive-less `/etc/x`, which then matches nothing real. Such an entry is inert, not misread. |
| `core/config.py:346` | `effect.lower()` | nothing found | A JSON permission effect (`allow`/`deny`/`ask`), not a path. |
| `core/config.py:664-675` | `_resolve_config_path` → `str(path.resolve(strict=True))` | already handled | Case and separators come back normalised from the volume, and 8.3 names expand. |
| `core/resolver.py:281-286` | `best: dict[str, RootHit]` keyed by `hit.entrypoint_path`, exact string | windows-safe | Every key is produced by one discovery pass from one root spelling, so two spellings of one folder cannot both appear. |
| `core/resolver.py:700-711` | `_sort_resolutions`: `seen` set on `(entrypoint_path, state)` and a sort key ending in `entrypoint_path` | windows-safe | Same single-pass source. The sort is ordinal rather than case-folded, which only affects display order, and NTFS cannot hold two names differing only by case. |
| `core/resolver.py:719` | `labels.get(resolution.installation.entrypoint_path)` | windows-safe | The label map is built from the same pass, keyed the same way. |
| `core/resolver.py:728-740` | `_lexical_display_windows`: `ntpath.normcase` on both sides, separators rstripped, `PureWindowsPath(...).as_posix()` tail | already handled | D2's rule, pinned by `test_lexical_display_windows_ignores_case_and_separators`. |
| `core/resolver.py:743-766` | the POSIX `_lexical_display`: exact `startswith` prefix collapse and the `/private` alias rule | already handled | Deliberately byte-exact off Windows; pinned by `test_lexical_display_posix_keeps_a_backslash_in_a_folder_name`. |
| `core/resolver.py:532` | `candidate.canonical_key == _UNREADABLE_CANONICAL` | nothing found | Compares the sentinel `"unreadable"`, not a path. |
| `core/resolver.py:512` | `_winner_label`: `f"the absolute root {root.path}"` | **fixed** | Showed the raw `%ProgramData%` template as if it were a folder. Now expanded by `_absolute_root_text`; see the follow-up note below. |
| `core/resolver.py:867-868` | `ur.path in display_paths` and `display_paths[ur.path]` | windows-safe | An exact-string map built at `snapshot.py:179` from these same `UnreadableRoot.path` values, with two lexical fallbacks. |
| `core/discovery.py:401-407` | `_directories_for_root`: `system_root_folder(root.path, os.environ)`, `home / root.path`, `root.path.startswith(".config/")` | windows-safe | The template is joined with `Path`, so Windows gets native separators; the `.config/` test reads registry text, not a filesystem path. |
| `tests/conftest.py:41-61` | the D9 protected-root guard `_is_protected_text`, which decides when a real system folder must be refused | already handled | Case and separators are normalised on Windows, so it refuses `\etc\codex`, `/etc/codex/skills` and the resolved `ProgramData\OpenAI\Codex`; the POSIX branch is unchanged. Pinned by `test_protected_root_guard_windows_rule` and `test_protected_root_guard_posix_rule`, both run on every platform. |
| `core/discovery.py:437` | `_has_exact_skill_md`: `"SKILL.md" in os.listdir(directory)` | already handled | The literal-name rule is deliberate and identical on every platform: it is what stops a case-insensitive volume (APFS here, NTFS there) from passing off `skill.md` as a qualified document. |
| `core/discovery.py:599-617,685-689,765-772` | `child.name == "SKILL.md"`, `child.suffix.lower() == ".md"` | already handled | The extension is already folded; the literal document name follows the rule above, so Windows behaves as macOS does. |
| `core/discovery.py:747` | `root.id.startswith("pi_") or root.rule_id.startswith("pi_")` | nothing found | Registry identifiers, not filesystem paths. |
| `core/discovery.py:795-798` | `d.startswith(".")` and `d != "node_modules"` | windows-safe | A layout filter, applied from the same text on every platform. |
| `core/discovery.py:1049-1051` | `built.get(copy_key)` with `copy_key = item.canonical.resolved_path or f"@{item.entrypoint}"` | windows-safe | `resolved_path` comes from `canonicalize`, so the volume's own spelling and case key the cache. |
| `core/discovery.py:1201-1206` | `_merge_entries` keyed by `entry.canonical_path or f"@{entry.entrypoint_path}"` | windows-safe | Same: `os.path.realpath` on Windows returns the canonical case and the long name, so mixed-case spellings of one folder merge. |
| `core/discovery.py:168-181` | `variant_labels`: `by_hash` keyed by content hash, `labels` keyed by canonical path | windows-safe | Hash keys are opaque; the copy key is the resolved path from one pass. |
| `core/scanner.py:176-186` | `canonical = entry.canonical_path or entry.entrypoint_path` then `labels.get(canonical)` | windows-safe | Both sides read the same resolved string from the same entry. |
| `core/scanner.py:200` | `skills.sort(key=lambda s: (_SCOPE_ORDER.get(s.scope, 9), s.name))` | windows-safe | The tie-breaker is the skill *name*, never a path, so no separator or case rule is involved. |
| `core/scanner.py:225-232` | the `unreadable` tuples built from `root.path` | windows-safe | Order comes from discovery, and `UnreadableRoot.path` is the already-expanded folder (checked, correct). |
| `core/snapshot.py:312-313` | `captured_files[canonical_key(entry)]` | windows-safe | The same resolved key the scanner uses. |
| `core/snapshot.py:362` | `relative_path=rel.as_posix()` | windows-safe | D3: relative values stay POSIX-form on every platform. |
| `core/snapshot.py:405-420` | `Path(entry.parse.source_path).relative_to(entry.entrypoint_path)`, then `rel_key in files_by_rel` | already handled | `relative_to` is lexical, and a miss is not a failure: the code falls back to `os.path.samefile`, which compares by file identity on every platform. |
| `core/snapshot.py:525` | `display_paths != dp2` (dict equality as a "changed while scanning" check) | windows-safe | Both maps are built the same way from the same index, so no case or separator drift; a real change still differs. |
| `core/diff.py:169` | `files[relative.as_posix()] = collected` | windows-safe | One key form for both sides of the comparison, and `iter_files` produced it. |
| `core/diff.py:386` | `raw_lines[i + 1].startswith("\\")` | nothing found | The `\ No newline at end of file` marker in a unified diff, not a path. |
| `core/paths.py:79-81` | `_resolved(cand).relative_to(_resolved(sandbox))` | windows-safe | Both sides resolved, and `relative_to` on a Windows path ignores case and separator style — measured here with `PureWindowsPath`, the lexical class `WindowsPath` inherits that comparison from. |
| `core/paths.py:120-148` | `display()`: `candidate.relative_to(root)` over the as-written and resolved forms, then `f"~/{relative.as_posix()}"` | already handled | D2, plus `is_display_form` passing its own output through on Windows. |
| `core/paths.py:160` | `same_location`: `Path(left).resolve() == Path(right).resolve()` | windows-safe | Identity decided by the resolved location, so case and separators cannot split it. |
| `core/search.py:243-246` | `folded.startswith(needle)` and `needle in folded` | windows-safe | Skill names casefolded for search relevance; no separator is involved and the fold is the intended behaviour everywhere. |
| `core/parser.py:69-72` | `entrypoint / filename` then `candidate.is_file()` over `("SKILL.md", "skill.md")` | already handled | The lookup is the operating system's, so a case-insensitive volume answers for both spellings on macOS and Windows alike. |
| `core/parser.py:120` | `p.name.lower() in _SKILL_FILENAMES` | windows-safe | Already case-folded. |
| `core/parser.py:375` | the canonicalize `visited` set (`(dev, ino)`, or `(dev, ino, normcase(path))`) | already handled | D4's cycle key. |
| `core/doctor.py:425-429` | `seen: set[tuple[str, str]]` on `(agent_id, root_id)` | nothing found | Registry identifiers. |
| `core/doctor.py:501` | `_under`: `Path(path_str).relative_to(parent_str)` | windows-safe | `WindowsPath` comparison ignores case and separator style, which is what Windows wants here. |
| `cli.py:253,281` | `cand.relative_to(base)`, `cwd.resolve().relative_to(sandbox.resolve())` | windows-safe | Both sides resolved first; same `WindowsPath` tolerance. |
| `registry/loader.py:49` | `is_absolute`: `path.startswith("/")` or `startswith(PROGRAM_DATA_PREFIX)` | already handled | D5's rule, decided from template text. |
| `registry/loader.py:142,150` | `sorted(registry_dir.glob("*.toml"))`, `sorted(... key=lambda agent: agent.id)` | windows-safe | File names and ids are ours; the sort is for load order only. |
| `registry/loader.py:73` | `root.id == root_id` | nothing found | An identifier lookup. |
| `render.py:114,514` | `SCOPE_LABEL.get(skill.scope, ...)` | nothing found | Enum-keyed dictionaries. |
| `tui/doctor.py:105-118` | reverse display lookup `display_path == path`, then `candidate == entry_path or snapshot_same_location(...)` | already handled | Keeps every match on purpose so the ambiguity stays visible, and falls back to location identity. |
| `tui/why.py:1393`, `tui/diff.py:127-133`, `tui/clipboard.py:56` | button ids, unified-diff markers, `$TMUX`/`$TERM` | nothing found | Not path comparisons. |
| `tui/agents.py:84` | `f"Path template: {root.path}"` | already handled | Labelled as a template listing; left as written by owner decision. |
| `core/hasher.py:82` / `_IGNORED_FILES` | Windows' Explorer metadata `Thumbs.db` is not in the ignored set, where macOS' `.DS_Store` is | **not fixed, reported** | Adding it would change macOS/Linux fingerprints for any folder holding a file named `Thumbs.db`, which the frozen text forbids. Reported to the owner as a follow-up rather than fixed here. |

Two things came out of the sweep that are worth stating plainly:

- The only construct that was actually wrong for a Windows user was
  `resolver.py:512`, and it is fixed below.
- `Thumbs.db` is the one genuine Windows asymmetry found. It is a fingerprint
  input, not a comparison, and the fix is not free on macOS/Linux, so it is
  reported instead of changed.

#### Review follow-up 1: the resolver names the real folder (2026-12-10)

- `skill_lens/core/resolver.py`: a new pure helper `_absolute_root_text(path_text,
  environ)` sits just above `_winner_label`. It returns the text unchanged unless
  it starts with `%ProgramData%`, and otherwise `str(system_root_folder(path_text,
  environ))` — the same helper `discovery.py:401` uses to build the folder, so the
  reason and the search can never disagree.
- `_winner_label` calls it with `os.environ`, read at call time (no module-level
  expansion).
- Tests, in `tests/test_windows_support.py`, all of which run on macOS:
  - `test_absolute_root_text_names_the_real_folder` — `ProgramData` set to
    `D:\Data`, and no `ProgramData` variable at all;
  - `test_absolute_root_text_leaves_other_roots_as_written` — the POSIX root
    `/etc/codex/skills` with and without the variable, plus a home-relative root;
  - `test_winner_label_never_shows_the_windows_template[linux|win32]` — the same
    agent loaded for each platform, so the wiring through `_winner_label` is
    pinned and the macOS/Linux text is asserted byte for byte.
- Mutation: with the expansion switched off (the prefix test made impossible to
  match), 2 tests fail — `test_absolute_root_text_names_the_real_folder` and
  `test_winner_label_never_shows_the_windows_template[win32]` — and the two
  unchanged-text tests still pass, which is the point: they must not depend on
  the expansion. The file was restored and `git status` shows the product files
  changed only as described.
- Known limit, same class as the rest of the display layer: the label is built at
  answer time from the live `ProgramData`, so replaying a captured session on a
  machine where that variable changed shows the new folder. Absolute roots are
  live-only and never scanned under a sandbox, so this cannot affect a
  deterministic run.

#### Review follow-up 5: the CI packaging gate's negative control (2026-12-10)

`tests/test_phase5_gate.py::test_ci_packaging_guard_rejects_a_fixed_runner_and_a_powershell_default`
mutates the loaded workflow twice, leaving the other two assertions true each
time:

- `runs-on` set to the literal `ubuntu-latest` → the guard raises
  `AssertionError` naming `runs-on`;
- `defaults.run.shell` set to `pwsh` → it raises `AssertionError` naming the
  default shell.

The two assertions needed messages for the control to name the failing one, so
they now carry them. `test_ci_matrix_guard_rejects_a_matrix_without_windows` is
unchanged, and `.github/workflows/ci.yml` was not touched.

That the control is not vacuous was itself checked, by deleting each guard
assertion and running the file (22 tests, restored byte for byte afterwards):

| Mutation | Result |
|---|---|
| `runs-on` assertion removed from the guard | the control fails — `DID NOT RAISE AssertionError` at its `runs-on` leg |
| `defaults.run.shell` assertion removed | the control fails — `DID NOT RAISE AssertionError` at its shell leg |

#### Review suggestions considered and not adopted (2026-12-10)

Recorded so the next reader knows they were weighed, not missed.

- `core/hasher.py:79-109` — a junction error is dropped when a walk error also
  exists. Not adopted: the tree is still reported incomplete, so there is no
  false clean verdict, and the change would only alter which path and reason are
  named, on Windows only, where this machine cannot verify it.
- `core/oscompat.py` `is_display_form` — a drive-relative path literally spelled
  `~/x` is passed through. Not adopted: cosmetic and practically unreachable.
- `tests/test_windows_support.py:649` — patches the real `os` module instead of
  the file's `_fake_os` helper. Not adopted: a Windows-only test that cannot be
  run or verified here.
- `tests/test_windows_behaviour.py:418-421` — recovers a function through
  `__closure__` reflection. Not adopted: the same reason.
- `scripts/smoke_wheel.py` — `encoding="utf-8", errors="replace"` repeated at
  about 20 call sites. Not adopted: cosmetic, and a helper would touch every call
  site of a script that runs in the packaging lanes.
- About 20 `platform == "win32"` checks across `oscompat.py`, `config.py`,
  `resolver.py`, `loader.py`, `cli.py`, `render.py` and `smoke_wheel.py`. Not
  adopted: the platform parameter is deliberate, because the plan requires
  Windows-only lines to be driven on every operating system, and centralising it
  is a refactor with regression risk on a merge-ready pull request.
