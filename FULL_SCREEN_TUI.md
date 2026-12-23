# Skill Lens 0.2 — Full-Screen TUI

> **Status:** ✅ **0.2.0 released** — published on PyPI as `skill-lens-cli`
> 0.2.0 on 2026-11-05, tagged `v0.2.0`, after two independent final reviews, a
> green hosted CI matrix on the release commit and the owner's visual approval.
> C1–C5 (byte/hash helpers, captured engine inputs, capture and cancellation,
> presentation extraction, Step 0 audit) and U1–U3 (optional install, worker
> controller and Home browsing screen) are complete and accepted development work
> on the current branch. U4 (Why detail screen) and U5 (Diff and raw JSON) are
> technically accepted in development after independent review and verified corrections.
> See [U4 acceptance](docs/validation/u4/acceptance.md) and
> [U5 acceptance](docs/validation/u5/acceptance.md). U6 (Agents and Compare) is
> implemented and locally technically verified; see
> [U6 parent verification](docs/validation/u6/coordinator/verification.md) and
> [implementer report](docs/validation/u6/implementation/implementation-report.md).
> U7 (Doctor) is implemented and locally technically verified; see
> [U7 parent verification](docs/validation/u7/coordinator/verification.md).
> U8 (Help, keyboard polish, empty/error states and user documentation) is
> implemented in the current working tree; coordinator technical verification
> passed and both independent final reviews passed on 5 November 2026, with the
> ledger under
> [`docs/validation/u8/coordinator/`](docs/validation/u8/coordinator/).
> U9 prepared and **published 0.2.0** on 2026-11-05: synchronized 0.2.0
> versions and lock, completed archive/installed coverage through U8, a wheel and
> source archive built from a clean export, three fresh installations and an
> automated terminal smoke run, two independent final reviews (wave-A
> findings fixed and re-verified), a green hosted CI matrix on the release
> commit and the owner's visual approval — then the upload and the `v0.2.0`
> tag. Evidence and hashes are
> under [`docs/validation/u9/implementation/`](docs/validation/u9/implementation/)
> (first wave) and `docs/validation/u9/coordinator/precommit/` (rebuilt waves
> and publication receipts; the supersession note in the first folder names
> the live artifact hashes).
> The base install gains nothing: the TUI ships only as the opt-in `[tui]`
> extra, from 0.2.0 (0.1.x had none).
> It overturns a v1 rule ("no full-screen TUI"), so it is deliberately detailed:
> the point of the plan is that the next person can scaffold the work without
> re-litigating the decisions below.
>
> **Version:** 0.2.0 (major surface change; see [§15 Compatibility](#15-compatibility-and-migration))
> **Supersedes:** the "NO full-screen TUI" rule in `AGENTS.md` §1.5 and
> `SKILL_LENS_SPECIFICATION.md` §5.
> **Author:** maintainer, 2026-10-04.
> **Current revision:** 2026-11-06 (0.2.0 published). Original readiness finding dated 2026-10-04
> (checked against source, temporary crash reproductions and published dependency
> metadata at that date) remains a historical record. U3 Home is technically
> accepted with independent review and local gates:
> [U3 acceptance](docs/validation/u3/acceptance.md). Earlier Stage H measurements
> remain historical evidence; operative contracts below are unchanged.
> **Engine prerequisites:** P1 and P2 complete and verified with regression tests.
> P3 speed/memory probe confirms the full-capture contract (§21) is practical and
> retained for its limited fixture result. Findings and prerequisite records are
> in §20; [earlier review history](docs/archive/TUI_PLAN_REVIEWS.md) is retained
> separately. Step 0 implementation (C1–C5) is complete under §21;
> U1–U5 are technically accepted in development. U6 implementation and parent
> technical verification are complete in development.
> U7 implementation and parent technical verification are complete in the
> current tree. U8 implementation and local evidence are complete in the current
> working tree. U9 completed release preparation, and **0.2.0 was published to
> PyPI** (upload 2026-11-06 UTC, tag `v0.2.0`) after two independent final
> reviews, a green hosted CI on the release commits and the owner's visual
> approval — the full campaign is recorded under
> `docs/validation/u9/` with its publication receipt.

> **Q9 confirmed by the maintainer, 2026-10-04:** use Option 1 for 0.2.
> Catalog, skill contents, settings and diagnostic inputs remain fixed until
> explicit refresh (`r`). This settles the remaining behaviour choice; the
> engine prerequisites and implementation gates still apply.

> **Implementer handoff:** [§21](#21-step-0-implementation-contract) specifies
> Step 0 types, function signatures, files and acceptance tests.
> [§22](#22-assignments-for-the-implementer) is the ordered assignment list.
> U5 local technical acceptance is recorded above. U6 parent verification is in
> `docs/validation/u6/coordinator/verification.md`; it is not a release or Git
> delivery. Prerequisites P1→P2→P3 and C1–C5 are complete; U1–U6 are technically
> accepted. U7 (Doctor) is implemented locally; see
> [`docs/validation/u7/implementation/implementation-report.md`](docs/validation/u7/implementation/implementation-report.md).
> [Parent verification](docs/validation/u7/coordinator/verification.md) passed.
> U8 Help/keyboard/docs implementation is present with local evidence under
> [`docs/validation/u8/implementation/`](docs/validation/u8/implementation/);
> U9 release preparation is recorded under
> [`docs/validation/u9/implementation/`](docs/validation/u9/implementation/)
> (first wave) and `docs/validation/u9/coordinator/precommit/` (rebuilt
> waves; see the supersession note), which qualified the 0.2.0 build released
> on 2026-11-05.

---

## 1. Purpose — why we are doing this

Skill Lens today is a **line-oriented CLI**: you run a command, it prints a
report, it exits. That is excellent for scripts and CI, and it is what `0.1.x`
ships. But it makes the tool hard to *explore*.

Concretely, the three questions the tool exists to answer are all **relational**:

1. *What skills exist, and which agents can see them?*
2. *Why is Claude running an old global copy while Codex warns its context is full?*
3. *Is this a shortcut to my shared library, or a local copy someone edited?*

Every one of those is a follow-up question. Today the user answers them by
chaining commands by hand:

```console
$ skill-lens scan                       # spot a name
$ skill-lens why supabase --agent claude   # retype the name
$ skill-lens diff supabase                 # retype the name again
$ skill-lens compare --agent claude --agent codex
```

Each step is a fresh process, a retyped argument, and lost context. For a
developer with 80+ skills across 10 agents, the tool tells them the answer but
gives them no way to *browse* the answers.

**The purpose of 0.2 is to add a browsing layer** — a full-screen terminal UI
you can open once and navigate — **without weakening** the guarantees that make
the CLI trustworthy: read-only, offline, deterministic, JSON-first.

---

## 2. Vision — what 0.2 feels like

> **"Open Skill Lens once, and wander through your skills."**

Picture the experience:

- You type `skill-lens` (with no arguments) and a full-screen interface opens.
- The **left side** lists every skill on the machine, grouped by scope, marked by
  **health** (`*` valid, `x` malformed). It shows **no resolution state** here,
  and that is deliberate — see [§8.3](#83-home-screen-layout).
- You press the **arrow keys** to move through the list. A **right panel**
  previews the highlighted skill: which agents reach it, its canonical path, its
  hash.
- Pressing **Enter** on a skill opens its detail view — the same information
  `why` prints today, but navigable, with one entry per agent.
- Pressing **`d`** on a skill opens the unified diff of its variants.
- Pressing **`c`** opens the two-agent comparison view, with both agents chosen
  from a picker.
- Pressing **`J`** displays the raw JSON of whatever you are looking at.
  Clipboard support is deferred; 0.2 adds no copy action; lifted after 0.2.1 by
  the 2026-11-15 amendment, issue #8 (`y` copies through OSC 52).
- Pressing **`?`** shows a help overlay; **`q`** quits.

The whole thing is **the existing reports, made navigable**. It is not a new
engine and it is not a new source of truth. Think of it as wrapping the CLI's
already-computed answers in a window you can scroll through, the way a file
manager wraps `ls`, `stat` and `diff`.

**Public report data stays the same.** The TUI reads the same frozen report
models as JSON output. Internal session inputs may need new in-memory types
under the chosen consistency policy (§5.1).

---

## 3. The core decision (and what it costs)

A full-screen TUI needs a library that takes over the terminal: raw key input,
alternate screen buffer, layout and re-rendering. Rich alone does not do this.
The standard choice in the Python world is **Textual** (same authors as Rich),
which is why the v1 rule named it explicitly.

**Decision:** add **Textual** as an *optional* dependency and ship a new
`tui` surface behind it. Keep every existing explicit command unchanged; bare
invocation follows the TUI/fallback rules in §7.

### What this changes about the project's rules

- `AGENTS.md` rule 5 said *"NO full-screen TUI (Textual). Line-oriented CLI
  only."* — **this plan lifts that ban** for 0.2. The rule is rewritten to say
  the line-oriented CLI stays the primary **interface** (every command, flag,
  JSON shape and exit code is unchanged), while bare `skill-lens` becomes the
  default **entry point** into the UI. `--plain`, non-terminal input or output, and a
  missing Textual all keep the old behaviour reachable.
- The specification's "Forbidden in v1" list is amended the same way.

### What this must **not** change

These guarantees are load-bearing and survive verbatim:

| Guarantee | Why it must survive |
| --- | --- |
| **100% read-only** | The TUI must not add a single write. It is a viewer. |
| **Offline / no network / no telemetry** | Textual is local; nothing new phones home. |
| **Deterministic** | Same inputs, same core reports; the TUI does not invent resolution rules. |
| **JSON-first / models are the source of truth** | The TUI consumes the frozen dataclasses, never invents fields. |
| **Provenance over hallucination** | Every screen shows the same `rule_id` / `evidence` the CLI does. |
| **No real `$HOME` in tests** | TUI tests use `--sandbox` / monkeypatched `HOME` like everything else. |

---

## 4. Goals and non-goals

### Goals

1. A `skill-lens tui` command (and bare `skill-lens`) that opens a full-screen,
   keyboard-driven interface.
2. Browse skills from `scan`; drill into a skill's resolution (`why`), variants
   (`diff`), and any agent's view of it.
3. Compare two agents (`compare`) from inside the UI.
4. View `doctor` findings in a navigable list that jumps to the offending path.
5. Preserve existing explicit commands, JSON shapes, output and exit codes for
   supported inputs. The two malformed-input crashes in §11 are intentional
   robustness fixes; bare invocation changes as specified in §7.
6. Keep the TUI **presentation-only**: no computation that the CLI does not
   already do.

### Non-goals (explicitly out of scope for 0.2)

- ❌ **No editing, installing, moving, or deleting skills.** Read-only forever.
- ❌ **No file watching / automatic background refresh** in 0.2. `r` requests
  a complete new snapshot of catalog and report inputs, as defined in §21.
- ❌ **No config file, themes marketplace, or plugin system** for the TUI.
- ❌ **No mouse-first design** — keyboard is the contract; mouse is a bonus.
- ❌ **No invented skill facts or changed public report fields.** Session
  generation/loading/error state is presentation state, not a new skill fact.
- ✅ **Windows is supported** (plan `docs/plans/2026-12-02-windows-support.md`). The
  full-screen app opens only in a real Windows console (Windows Terminal works best);
  with input or output redirected, even to `NUL`, the bare command prints help and
  `tui` refuses, as on macOS/Linux.

---

## 5. Architecture — where the TUI sits

The codebase already has the right shape for this. The split is:

```text
skill_lens/
├── core/              # report logic + read-only file access (no terminal/Rich)
├── models/            # the data shapes, with to_dict() for JSON
├── presentation/      # (new) shared, Rich-free display maps + plain-text builders
├── render.py          # Rich line-oriented presentation  ← existing
└── (new) tui/         # Textual full-screen presentation  ← this plan
```

The TUI is **a third presentation layer beside `render.py`**. It must obey the
same rule `render.py` does: *take an already-computed model, and print nothing
else.*

```text
            ┌─────────────┐
            │   core/     │  discovery, resolver, diff, doctor, compare
            │ (read-only) │  → frozen report dataclasses
            └──────┬──────┘
                   │ same models
        ┌──────────┴───────────┐
        ▼                      ▼
  render.py                tui/
  (Rich, line-oriented)    (Textual, full-screen)
        │                      │
        ▼                      ▼
   scan/why/diff/…          interactive screens
```

**The one architectural rule for this phase:** `tui/` may import from `models/`,
`core/` and the new `presentation/`, and must **not** duplicate
resolution/diff/compare logic — nor the display formatting that `render.py` and
`tui/` share through `presentation/`
([§8.4a](#84a-sharing-the-presentation-layer--a-refactor-this-plan-must-budget)).
If a screen needs a value, that value comes from an existing model or it is not
shown.

### 5.1 What the TUI holds in memory (corrected)

A held `ScanReport` contains list rows and counts, but no file contents or
complete report inputs. Holding a discovery index also leaves live reads in
Diff, Why (agent settings), and Doctor (installer lock and path checks).
The TUI therefore needs an owned snapshot built before it publishes a session.

Q9 remains the agreed user behaviour: every view, including its first visit,
shows the same inputs until `r` successfully replaces the whole session.
External edits, additions, deletions, settings changes and retargeted shortcuts
appear together after refresh. Keep the previous snapshot usable if refresh
fails or is superseded. This is an observed consistent capture, not a promise
that the operating system can freeze other programs' writes.

**§21 is the sole definition of session contents, types, engine signatures,
capture algorithm and acceptance tests.** §21.2 defines `SessionSnapshot`;
§21.7 defines the UI's report cache and worker controller. This section is an
overview, not a second field list. All later session references defer to §21.
The early cost probe and capture-scope decision are specified in §9.2.

The current `build_scan_report()`, `resolve_skill()`, `build_diff_report()`,
`build_compare_report()` and `build_doctor_report()` already accept an index.
The `run_compare()` and `run_doctor()` live wrappers do not; §21 supplies their
new optional inputs. Core work also includes captured content/settings,
installation-to-agent name translation and the two prerequisite robustness
fixes. Public JSON fields and supported-input CLI output stay unchanged.

### 5.2 The session index must come from `live_discovery()`

**Rule:** use `live_discovery()` as the session entry point, matching the live
`doctor` and `compare` wrappers. It resolves the effective home through
`paths.py` and delegates to `discover()`. Apply `--sandbox` and validate `--cwd`
through the existing CLI helpers before starting any worker.

The permission guards actually live in `discover()` and its filesystem helpers;
the adapter does not add a separate guarded walk. Calling `discover()` directly
does not inherently lose those guards, but bypasses the agreed environment
entry point. Tests must prove sandbox isolation and unreadable-root reporting
through the TUI's actual launch path, rather than merely checking an import.

The new `index` parameters default to `None`. When `index is None` the function
calls `live_discovery(...)` itself — that is today's code path verbatim, so the
CLI is untouched and `--sandbox` keeps working because `live_discovery()` is what
resolves `paths.home()`. (An earlier draft wrote "default to `live_discovery(...)`";
a function call cannot be a Python default argument evaluated per call, so the
sentinel is `None` and the call happens inside the function.)

---

## 6. Technology choices

| Concern | Choice | Rationale |
| --- | --- | --- |
| TUI framework | **Textual** (optional extra) | Same maintainers as Rich; batteries-included widgets, CSS-like layout, async event loop. |
| Dependency shape | `[project.optional-dependencies] tui = ["textual>=8.2.8"]`; the `dev` extra uses the same floor, rechecked before scaffolding | Keeps the base install lean while keeping the coverage gate able to measure `tui/`. |
| Rendering | Textual widgets over existing models | No new formatting logic where avoidable. |
| Data access | Core capture service, stored scan/doctor, lazy snapshot report services | Reuses the tested engine and prevents live reads during browsing. |
| Key handling | A small keymap module | Testable in isolation; documentable in one place. |

### Why optional, not required

The base tool must keep working for scripts and CI on a machine with no Textual.
The two invocations answer different requests, so they degrade differently:

| Invocation | Textual missing | Why |
| --- | --- | --- |
| `skill-lens tui` (explicit) | Plain-English install hint, **exit `2`** | The user explicitly asked for something that is not installed — that is a usage error. |
| bare `skill-lens` | **Help text + a one-line tip**, **exit `0`** | The user did not ask for the UI, so the tool must not fail. |

The second row matters most: a plain `pip install skill-lens-cli` must never
leave the most basic command broken. Neither path prints a traceback.

### 6.1 CI must test both installs (corrected)

`pyproject.toml` enforces `fail_under = 90` branch coverage, and CI runs macOS +
Linux × Python 3.11–3.14. Adding `skill_lens/tui/` therefore requires:

1. **The `dev` extra gains `textual`**, so `pip install -e ".[dev]"` in CI can
   import *and measure* `tui/`. Without this, `tui/` is unimportable or skipped
   and the coverage gate fails outright.
2. **A second, lean CI lane** that installs the base package *without* the extra
   and asserts both fallback paths (bare → help/exit `0`, `tui` → hint/exit
   `2`). Otherwise the missing-Textual guard is never executed and rots
   unnoticed.
3. **The margin is thin.** The 2026-10-04 review measured **92.67%** coverage
   with branch tracking enabled against the **90%** floor, so a new `tui/`
   package has less than three points of headroom. Budget for it: factor keymap,
   formatting and session-state logic out of widgets so it is unit-testable
   *before* Step 2 lands, not after the gate goes red.

### 6.2 Rich is a shared dependency (coupling risk)

Textual and Skill Lens both depend on Rich. Verified on 2026-10-04 against
[Textual 8.2.8's published metadata](https://pypi.org/pypi/textual/8.2.8/json):

```text
textual 8.2.8  →  requires  rich>=14.2.0
this project   →  declares  rich>=13.0.0   (uv.lock pins 15.0.0)
```

Three consequences:

1. **The combined requirements raise the effective floor to Rich 14.2.0**
   for `[tui]`; Textual does not require exactly 15.0.0. The current lock's
   15.0.0 already satisfies both. Keep the base declaration separate from the
   extra's combined constraints; do not raise the base floor merely because
   an optional dependency needs more. Re-check metadata before scaffolding.
2. **Our pinned output can move for an unrelated reason.** When this plan was
   written, the CLI had 17 plain-text Rich snapshots and 16 JSON goldens. A
   transitive constraint from an *optional* feature could change `render.py`'s
   output and fail the snapshot gate. The installed-wheel tests now check that
   installing `[tui]` keeps the pinned CLI output byte-identical.
3. **Select the current stable floor, then lock the resolved version.**
   `textual>=0.80.0` is an unnecessarily old minimum, not an exact pin; it also
   permits 8.x. The selected baseline floor is **8.2.8**, verified against
   [the stable release page](https://pypi.org/project/textual/) on 2026-10-04.
   Re-check before scaffolding and each release; record any floor change before
   implementing against newer APIs ([§19 Q2](#19-decisions)).

---

## 7. Command surface

New and changed commands:

| Invocation | Behaviour |
| --- | --- |
| `skill-lens` (no args) | Opens the TUI only with Textual installed and both stdin and stdout attached to terminals. Otherwise prints help, adding an install tip only when both streams are interactive and Textual is absent; exit `0`. |
| `skill-lens --plain` | Prints the help text instead of opening the TUI — the escape hatch for scripts and old terminals (✅ decided, Q4). |
| `skill-lens tui` | Explicitly opens the TUI (same as bare invocation). |
| `skill-lens tui --sandbox <dir>` | Opens the TUI against a mock `$HOME`. |
| `skill-lens tui --cwd <dir>` | Opens the TUI with a chosen working directory. |
| All existing commands | **Unchanged**, still line-oriented, still `--json`. |

> **Decided (Q1):** bare launch requires interactive input **and** output.
> `echo something | skill-lens` and `skill-lens > report.txt` both print help
> and exit `0`. `--plain` forces this fallback even in an interactive terminal.
> (See [§19](#19-decisions).)

### 7.1 Exit codes from the TUI

Phase 6 established an exit-code contract and `--fail-on`. An interactive app
needs an explicit answer, so it is decided here:

- **`skill-lens tui` exits `0` on a normal quit**, whatever the findings were. An
  interactive browser that a human drove to completion is not a gate, and making
  the quit key raise a non-zero status would surprise anyone who ran it from a
  shell expecting an app.
- **CI must keep using the line commands** (`doctor --fail-on error`,
  `scan --fail-on warning`). That is the supported way to fail a pipeline, and
  this decision does not weaken it.
- A crash still exits non-zero (`3`, the reserved internal-fault code), so a
  genuinely broken UI is not silently reported as success.
- `skill-lens tui` deliberately has **no `--fail-on`**: there is no threshold for
  a human to cross on their way out.

### 7.2 How bare invocation is wired

The bare-invocation change is CLI mechanics, not UI, and an earlier draft
described the behaviour without saying how it is achieved. Today the app is
declared with `no_args_is_help=True` and a `@app.callback()` that only handles
`--version`; that combination prints help when no arguments are given. Opening
the TUI instead needs three concrete edits in `cli.py`:

1. Set `no_args_is_help=False` on the `Typer` app, and
   `invoke_without_command=True` on the callback, so the callback runs even with
   no subcommand.
2. Add a root `--plain` flag on the callback.
3. Inside the callback, decide in this order:
   - `--version` has already short-circuited (it is `is_eager`).
   - if `ctx.invoked_subcommand is not None` → a real command was given; do
     nothing and let Typer dispatch it.
   - else if `--plain` was passed, or either `sys.stdin.isatty()` or
     `sys.stdout.isatty()` is false → print help and exit `0` (the fallback path).
   - else check whether Textual is absent; if absent print help plus the
     one-line install tip and exit `0`.
   - if present, import the TUI lazily and launch through the §9.1 fault boundary.
     An unrelated import/launch failure is an internal fault (`3`), not a false
     claim that Textual is missing. The explicit `tui` command uses the same
     boundary, with exit `2` only for the missing-extra/usage case.

Add launch tests for all four input/output combinations: both terminals,
input only, output only, and neither. Only the first can automatically launch.
Keep this check on bare invocation; explicit `tui` retains its specified launch
behaviour.

No existing test pins bare-invocation behaviour — the CLI tests all pass an
explicit subcommand — so this is additive. `--help` and the packaging smoke test
(`skill-lens --help`) are unaffected, because neither is a bare invocation.

---

## 8. Screens and navigation

### 8.1 Screen map

```text
Home (Skill list)
 ├── Skill detail ──┬── Resolution per agent (the `why` view)
 │                  ├── Variant diff (the `diff` view)
 │                  └── Raw JSON (the `--json` view)
 ├── Agents ────────┴── Agent detail (policy, evidence, roots)
 ├── Compare ────────── pick two agents → comparison table
 ├── Doctor ─────────── findings list → in-app jump to a skill
 └── Help overlay (?)
```

### 8.2 Keymap (draft)

| Key | Action |
| --- | --- |
| `↑` / `↓` / `j` / `k` | Move selection |
| `Enter` | Open / drill in |
| `Esc` / `Backspace` | Back |
| `Tab` / `Shift+Tab` | Move focus forward / backward between controls and panes on every screen |
| `←` / `→` on the focused agent strip | Choose the previous / next detail agent |
| `/` | Filter the current list (on Home: name, frontmatter name, description and `SKILL.md` text) |
| `a` | Cycle the agent filter |
| `s` | On Home, cycle the scope filter: All scopes, User (Global), Project, System, Plugin |
| `p` | On Home, toggle Problems only (malformed, missing-description, unreadable and broken rows; a healthy shadowed copy is not a problem) |
| `d` | Open diff for the selected skill |
| `h` | Open Doctor |
| `g` | Open Agents |
| `c` | Open compare |
| `J` | Toggle raw JSON for the current view |
| `s` | On the Diff screen, toggle side-by-side layout (falls back to unified below 100 available columns) |
| `y` | Copy the focused content as plain text through the terminal clipboard (OSC 52) |
| `R` | Send the captured session's Markdown report through the terminal clipboard (OSC 52); over 75,000 UTF-8 bytes, sends only metadata and complete Doctor findings if they fit, else nothing; the Compare screen's selected pair is not included |
| `r` | Request a new catalog/session |
| `?` | Help overlay |
| `F1` | Toggle the Help overlay (app-level priority; works even while typing) |
| `q` / `Ctrl-C` | Quit |

**Implemented (development, U1–U8):** Home (`Enter`, `/`, `a`, `s`, `p`, `Tab`,
`g`, `c`), the Agents and Compare screens, the Why detail screen (`←`/`→`,
`Tab`, `Esc`/`Backspace`) and, since U5, `d` and `J`. `d` opens one Diff over
Home (focused, nonempty skill table) or over an
ordinary Why screen — the whole Why screen is the current detail view, so its
opening installation key is used and repeated `d` presses never stack a second
Diff. `J` toggles raw JSON on Home (skill table focused), ordinary Why and
Diff, Agents and Compare; Agents uses the agents array and Compare uses the
accepted ordered-pair report. `Esc`/`Backspace` leaves JSON mode first and only
then acts on the screen. Home `h` opens Doctor when the skill table has focus;
it remains ordinary filter text while the filter input is active. Doctor reads
the published report, supports exact raw JSON, and offers only frozen in-app
catalog selection. Its local technical verification passed; see
[U7 parent verification](docs/validation/u7/coordinator/verification.md).

Since issue #24, the Diff screen's non-priority `s` key toggles a side-by-side
layout of the same accepted `DiffReport` (baseline left, other copy right, paired
change runs, literal source and missing-newline markers). It uses the available
content width inside `#diff-body`; below 100 columns one notice replaces it with
the ordinary unified body. Toggling, resizing and Help/JSON traversal never
request or recompute the report, the state is re-evaluated on resize, and `s`
is inert in raw JSON mode. Help and the key bar list the key; `y` continues to
copy the unified plain-text recipe, and zero/one/identical reports are
unchanged.

Since the 2026-11-15 amendment (issue #8), non-priority `y` copies the focused
content as plain text through OSC 52: the canonical path on Home, the resolution
explanation on Why, the unified diff on Diff, the selected finding on Doctor,
the raw JSON document in any JSON mode, and nothing in ordinary Agents or
Compare mode. tmux and GNU screen are blocked with a clear notice; other
terminals may ignore the sequence. The on-screen "Copied …" line means the
OSC 52 sequence was sent, not that the terminal confirmed a clipboard change.

Since issue #6, and updated by issue #23, non-priority `R` sends the published
session snapshot's Markdown report through the same OSC 52 channel and decision
rules. It assembles one published report model and never re-runs discovery or
report computation. It works on Home, Why, Diff, Agents, Compare and Doctor —
including every raw JSON mode, where it still sends the report rather than the
visible JSON. The report always uses the captured scan, doctor findings and
detected agents and never includes the Compare screen's selected pair. An
explicit `R` binding on the Help modal makes the key work while Help is open,
like its existing `q` and `r` rebinds; while Home's filter input has focus, `R`
is ordinary filter text. Blocked terminals (tmux or GNU screen) are refused
first, and a retained snapshot remains usable during loading, retry, refusal or
fault states; with no published snapshot nothing is sent.

The full original Markdown is sent verbatim when its UTF-8 size is at or under
75,000 bytes. Above that cap, `R` renders only the report metadata table and
the complete Doctor findings section with the existing Markdown escaping and
home-path display, including the no-findings case. If that compact payload
also exceeds 75,000 bytes, nothing is sent; the report is never split or
truncated. At most one OSC 52 sequence is emitted through the existing
clipboard API. The notice says what was sent or refused and gives the full
size, the limit, the fallback size when relevant, and
`skill-lens report --output <file>` for the full report; it never claims the
terminal confirmed receipt. Notifications may use up to 95% of the terminal
width so the complete notice, including every size, the limit and the command,
stays visible even on small, short terminals. The `y` copy key and CLI exports
are unchanged.

Since U8, `?` opens one read-only Help modal over Home, Why, Diff, Agents,
Compare or Doctor, including ordinary, raw JSON, initial-loading and no-session
states. It is non-priority, so it stays literal filter text in Home's input.
The same is true of the non-priority `y` copy key: in the focused Home filter
input, `y` is an ordinary character, exactly like `?`.
The app-level priority `F1` toggles the exact active Help even while typing.
Help has a scrollable body, a visible Close button, live session status and
literal in-memory fault details; `Esc`, `Backspace`, `?`, `F1` and Close
dismiss only that instance, and `Tab`/`Shift+Tab` stay inside Help. Opening Help
starts no capture, report computation or filesystem discovery. Covered Home and
Why use their existing exact-owner suspension; Diff and Compare have bounded
idempotent suspend/resume hooks; Agents and Doctor guard covered selection and
deferred focus. Reconciliation is deferred until reveal so a refresh-driven
removal cannot pop Help, and a successful report or accepted fault still passes
through the controller's existing acceptance gates. U8 local implementer
evidence is under [`docs/validation/u8/implementation/`](docs/validation/u8/implementation/);
coordinator verification and both independent final reviews passed on 5 November
2026 (ledger: [`docs/validation/u8/coordinator/`](docs/validation/u8/coordinator/)). U5 is
technically accepted in development after coordinator verification and both
independent final-review follow-ups; see
[U5 acceptance](docs/validation/u5/acceptance.md). U6 implementation checks are
recorded in [`docs/validation/u6/implementation/`](docs/validation/u6/implementation/);
[parent technical verification](docs/validation/u6/coordinator/verification.md)
also passed on the final tree.

### 8.3 Home screen layout

The existing Home title line shows the captured inventory overview from the
same pure scan-summary helper used by the CLI, for example
`HOME · Found 2 skill copies across 2 agents.` It reflects the captured
snapshot (unreadable roots include the caveat sentence) and refreshes only when
a new capture is accepted, so it stays distinct from any filter counts. The
title may wrap on narrow terminals and adds no engine work.

**There is deliberately no resolution-state column here.** `ScanEntry`
(`core/scanner.py`) has no such field: `ACTIVE` / `SHADOWED` / `AMBIGUOUS` are
computed **per agent** by `resolve_skill()`, and one skill can legitimately be
active for Claude, shadowed for Codex and unsearched for Grok simultaneously.
Inventing a single global state for the list would put resolution logic inside
the TUI — precisely what [§5](#5-architecture--where-the-tui-sits) forbids. The
list shows what `scan` actually knows: **scope** and **parse status**. Resolution
states appear only in the detail view, where an agent is chosen
([§8.4](#84-skill-detail-the-why-view-made-navigable)).

```text
┌ Skill Lens ─────────────────────────────────────────────── ? help  q quit ┐
│ Skills (83)                    │ supabase                                  │
│                                │ Scope:    Global                           │
│ ▸ * agent-browser   Global     │ Path:     ~/.agents/skills/supabase        │
│   * supabase        Global     │ Agents:   Claude, Pi, Grok, Qoder (4)      │
│   x imagegen        System     │ Hash:     sha256:7f83b1…                   │
│   x broken-skill    Project    │ Parse:    valid                            │
│                                │ Variant:  B                                │
│                                │ ────────────────────────────────────────  │
│                                │ Enter: detail   a: agent   d: diff         │
└────────────────────────────────────────────────────────────────────────────┘
Detected: Codex, Claude, Antigravity, Pi, Grok, Qoder, Windsurf           0.2.0
```

* `*` = parse status valid, `x` = invalid (malformed YAML / missing description).
* `/` filters Home by text: a row matches when the query (case-insensitive) is in its
  name, frontmatter `name`, description or `SKILL.md` body (the same fields as
  `skill-lens search`). The body is read from the captured index only when the
  cheaper fields did not match, and no second copy of it is kept. Limits, by design:
  matches are not ranked (rows keep scan order), the preview does not say which field
  matched, and a short query can match many rows; `skill-lens search` ranks.
* `a` cycles an agent filter. **Only while an agent is selected** does the list
  gain a per-agent resolution mark, produced by calling `resolve_skill()` for
  that *one* agent — never for all ten at once (which would also blow the startup
  budget in [§9](#9-data-flow-and-performance)).
* `s` cycles the captured scope filter in fixed order: All scopes, User (Global),
  Project, System and Plugin. The table keeps its existing `Global` wording for
  the user scope; the filter matches the captured `Scope` value, not the label.
  Empty scopes remain in the cycle and show a named empty-state restriction.
* `p` toggles Problems only. It includes rows whose structured parse status is
  malformed, missing-description or unreadable and rows whose captured health
  condition is broken. A healthy shadowed copy is not a problem. It uses the
  captured parse and condition fields, never display-label text matching.
* All four filters (text, agent, scope and Problems only) intersect over the
  captured rows. The filter strip shows Agent, Scope and Health badges (active
  ones highlighted), the legend shows the visible and total skill counts, and
  the empty message names the active restrictions and `Esc` as the reset. Scope
  and health filters never rediscover, read disk or start new resolution work;
  with an agent selected they only reuse or narrow the existing display. Rows
  newly revealed by a scope or Problems only change show `not loaded` (never
  `pending` or `loading`) and stay deferred until deliberate user work such as
  moving the selection, opening a row, changing the agent or text filter, or a
  successful refresh. Late accepted or rejected results from superseded groups
  wake only groups already eligible from the preceding agent/text/generation
  action, so they cannot start deferred work.
* The filter strip stacks independently of the stacked table/preview layout
  whenever the full badges would leave fewer than 24 usable cells in the text
  input, counting the input's two cells of horizontal padding and one reserved
  cell for a possible vertical scrollbar (that one-cell reserve applies once
  across the horizontal threshold, both stacked row comparisons and the
  grid/column choice). When stacked badges still exceed the available row
  width, the agent badge compacts to its id and, if needed, the badges wrap
  into a readable two-row grid (or a column at very narrow widths) instead of
  clipping Scope or Health. Breakpoint table rebuilds restore the selected
  cursor immediately, so a resize preserves the selection and never releases
  deferred rows or starts resolution work.
* Filtering preserves the selection while its row stays visible; otherwise it
  selects the first visible row or clears selection, preview and row actions.
  A successful refresh keeps valid text, agent, scope and Problems only filters
  (a vanished agent falls back to All agents); a failed refresh keeps the old
  captured rows, filters and selection. Doctor jumps clear all Home filters so
  the requested captured row is always revealed. `Esc` leaves raw JSON first
  (the raw JSON view is always the full unfiltered scan), then clears all filters
  and restores focus to the skill table. Typed `s`, `p`, `R` and other command
  letters remain literal in the focused filter input.

### 8.4 Skill detail (the `why` view, made navigable)

`ResolutionReport` resolves **one skill for one agent**, so the screen is built
around an explicit agent selector rather than pretending one report covers all:

- A horizontal **agent strip** lists every agent that reaches this skill (from
  `ScanEntry.agents`), with the current one highlighted.
- Focus the strip with `Tab`; `←` / `→` then choose an agent and request its
  report under the session policy in §21. `Tab` / `Shift+Tab` always move focus,
  including on this screen. Test both focus movement and agent switching.
- Below the strip, one collapsible block per candidate copy, in the same order
  and with the same `rule_id` / `evidence` fields the CLI prints.
- Colours and marks come from the **shared** state-mapping tables (see below) so
  the two layers can never drift.
- A skill reached by **no** agent (a project-local skill, say) shows a
  plain-English explanation in place of the strip, not an empty bar.

**Selection is an installation, not just a name.** Key Home rows by the existing
canonical path, and retain the selected discovery entry. `ScanEntry.name` is
normally the folder name; it is not a universal resolver key. For example,
`.codex/skills/folder-key/SKILL.md` with `name: declared-key` appears in scan as
`folder-key`, but `resolve_skill("folder-key", "codex", ...)` finds nothing.

Before resolving, a core helper derives the lookup name from the selected
entry's existing `ParseResult` and the agent's `identity_source`, using the
resolver's existing identity rules. The TUI calls that helper; it must not
reimplement the rule. Keep the folder name as the key for the existing `diff`
command, which groups on `DiscoveredEntry.name`. The detail report's
`skill_name` and raw JSON use the agent's actual lookup name. Select the
candidate matching the chosen installation when several copies resolve.

Step 0 must test directory names differing from declared names for directory-,
frontmatter- and either-name agents, plus invalid/missing frontmatter and
multiple copies. It must preserve existing `why`/`diff` lookup behaviour and
public JSON fields. For either-name agents, use the folder name already shown
by scan; for frontmatter-only agents, use the existing resolver's declared-name
fallback. Unparsed entries keep the resolver's existing entry-name fallback.

### 8.4a Sharing the presentation layer — a refactor this plan must budget

Two separate problems live here, and an earlier draft fixed only the first.

**Problem 1 — the maps are private.** `_STATE_STYLE` and `_STATE_MARK` currently
live in `render.py` as **private** module-level dicts. That leaves two bad
options: import underscore-prefixed names from another module (fragile, and they
are presentation internals), or copy them into `tui/` — which is the duplication
§5 forbids, and which will drift. The same is true of `_SCOPE_LABEL`, which the
Home preview needs in order to render `Global` / `Project` / `System` / `Plugin`.

**Problem 2 — the sharing is wider than two dicts.** §10 forbids `tui/` from
importing `skill_lens.render`, because a stray `Console().print()` corrupts the
alternate screen buffer. But the unified-diff text layout the Diff screen must
show lives *only* in `render.py` as private helpers — `_unified_text`,
`_range_text`, `_copy_heading`, `_no_differences_message`, `_needs_listing` —
plus `_short`, the path collapser. If the TUI cannot import them it must
re-implement them, which is exactly the drift the §14 risk table warns about. An
earlier draft budgeted only the two dicts and missed this.

**Problem 3 — some helpers are not plain text.** `_copy_heading()` calls
`rich.markup.escape()` and emits tags such as `[dim]`; `_no_differences_message()`
also emits Rich tags. Moving them verbatim violates the proposed package's
no-Rich rule. Returning `str` alone does not make a helper formatting-neutral.

**Decision:** create a small presentation-neutral package
`skill_lens/presentation/`:

```text
skill_lens/presentation/
├── __init__.py    # re-exports the shared names
├── state.py       # STATE_STYLE, STATE_MARK, SCOPE_LABEL
│                  #   HeadlineState/Scope → style string, glyph, label
└── text.py        # shared plain text, heading parts, unreadable reasons,
                   # range_text(), unified_text(), needs_listing()
                   #   no Rich imports, markup tags or Console
```

- Move genuinely plain helpers directly. Split markup-producing helpers into
  shared plain content/heading parts and renderer-specific styling. Include
  `_UNREADABLE_REASON` / `_unreadable_reason`, which headings depend on.
- Shared content keeps names, paths and descriptions unescaped. `render.py`
  owns Rich escaping at its output boundary; Textual widgets display untrusted
  strings with markup disabled and apply styles separately. Do not copy Rich's
  escaping implementation into `presentation/` to evade the import rule.
- `render.py` imports from `skill_lens.presentation` and retains Rich styling,
  escaping and Console-bound glue (`Table`, `Panel`, `_print_notes`).
- `tui/` imports from `skill_lens.presentation` — **never** from `render.py`.
- The package holds **no `rich` import**. Style names remain constants; plain
  text/heading parts carry no embedded markup. Formatting adapters preserve
  the existing visible output, including colour, wrapping and punctuation.
- `models/` is deliberately **not** the home. `models/__init__.py` states the
  rule — *"Presentation (Rich) is always a layer on top of these models — never
  the other way around"* — and `STATE_STYLE` holds Rich style strings. Putting
  them in `models/enums.py` would invert the dependency AGENTS.md rule 4
  enforces.

This is an extraction plus a behaviour-preserving formatting refactor, not a
file move. Budget both into Step 0; all 17 snapshots must remain unchanged.
Test literal markup-looking names, descriptions and paths in both adapters.
See [§19 Q7/Q8](#19-decisions).

### 8.5 Empty and error states

Every screen must handle "nothing found" the way the CLI does — as an answer,
not a crash:
- No agents detected → explanatory panel, still usable.
- No copies of a skill → a message, no traceback.
- Unreadable roots (macOS TCC) → listed as `unreadable`, scan continues.
- Any unexpected internal error → a plain-English panel with in-memory details;
  no log file and no terminal traceback. Exit behaviour is specified in §9.1.

### 8.6 Doctor — what "jump to path" actually does

"Jump" means **select inside the app only**. It never launches an editor, never
shells out, never opens a file — `subprocess` is forbidden outright.

- `Enter` on a finding selects the matching skill in the Home list, when the
  finding's path corresponds to a known entry.
- The detail pane shows every finding field and, for documented budget
  findings, the captured presentation-only longest-counted-descriptions line
  (up to three descriptions by name and length, safely displayed) without a
  live file read. It is not part of `DoctorReport.to_dict()`, so `J` remains
  byte-identical to `doctor --json` and legacy findings keep their payloads.
- When the path is **not** in the catalog (a dangling symlink, an unreadable
  root, a cycle), the panel explains that there is no matching catalog entry and
  displays the path as literal text. There is no clipboard action in 0.2 (Q3);
  0.2 adds no copy action, lifted after 0.2.1 by the 2026-11-15 amendment,
  issue #8 (`y` copies the selected finding's details through OSC 52).

### 8.7 Compare — the picker and its edge cases

- Home's `c` binding opens a two-column picker: pick agent A, then agent B. Both
  columns list every ID in the captured registry, sorted by ID, including agents
  with no detected skills. Typing `c` into the focused Home filter remains text.
- Choosing the **same agent twice** is rejected inline ("Pick two different
  agents."), mirroring the CLI's `--agent`-twice check.
- **Fewer than two registry definitions** → an explanatory panel naming the
  available definitions and how many more are needed; submit is unavailable.
  Detection is not an eligibility filter. If at least two definitions are known,
  either may be compared even when neither is detected.
- Confirming uses `snapshot_compare(state.current, a, b)`, which passes the
  frozen index, captured registry, resolved controls, display data and legacy
  disabled-name fallback to `run_compare()`. A removed ID after refresh clears
  that choice and returns to the picker without substituting an agent. An
  unknown ID uses the CLI error wording in an inline message; ordinary in-app
  input errors do not change the normal-quit exit contract in §7.1.
- Compare rows follow each agent's effective resolution rather than a raw name
  map: disabled and invalid sides contribute no available copy, shadowed and
  unsearched paths are ignored, and a disabled contender never masks an active
  winner. Ambiguous or coexisting results are omitted from counts with a note
  naming the agent, skill, state and `why` command. When only notes remain,
  render the notes without claiming neither agent has skills installed.

### 8.8 What `J` shows on each screen

`J` uses `models.dumps(report.to_dict())` (or the existing agents payload),
exactly the CLI serializer. Byte equality is asserted for **the same arguments
and inputs**. A later live CLI run may see changed files; it cannot be the
oracle for an earlier session. Agent detail uses its translated lookup name
from §8.4, not automatically the Home row's folder name.

| Screen | JSON payload |
| --- | --- |
| Home (list) | full `ScanReport` — same as `skill-lens scan --json` |
| Skill detail | that agent's `ResolutionReport` — same as `why --json` |
| Diff | `DiffReport` — same as `skill-lens diff --json` |
| Compare | `CompareReport` — same as `compare --json` |
| Doctor | `DoctorReport` — same as `doctor --json` |
| Agents | the same list `skill-lens agents --json` emits |

---

## 9. Data flow and performance

- **One published session in memory.** Launch builds the index and scan;
  `r` requests a complete replacement. Input retention, report caches and
  changed-file handling obey §21/Q9.
- **Views use captured inputs.** An `index` argument alone saves catalog
  discovery, not diff's file walk or resolution's settings read. The planned
  capture-aware core APIs must eliminate those live reads during navigation.
- **Keep the event loop responsive.** The event loop is the main task that
  handles keys and redraws. Discovery, file capture, diff, doctor, compare and
  resolution from captured settings run in background workers, never key handlers.
- **Measure the complete startup path:** time `live_discovery()`, Q9 input
  capture, `build_scan_report(index=...)`, and first usable list separately and
  together. Hashing happens in discovery's `_build_entry()` / `hash_path()`;
  `build_scan_report()` with a supplied index does not hash skill contents.
  Measuring that last function alone misses the expensive work. Do not claim
  hashing dominates until measurements show it.
- **Benchmark large synthetic lists.** Choose an actual Textual widget and
  record navigation/filtering responsiveness for 600+ entries. Do not assume
  [`ListView`](https://textual.textualize.io/widgets/list_view/) is virtualised:
  it mounts child `ListItem` widgets. Select the
  widget after checking the chosen Textual release and measurements, without
  building a custom list engine merely to meet an invented target.
- **Progress must be honest.** Show an indeterminate "Scanning…" indicator while
  the worker runs; the current discovery API has no incremental skill count.
  Show `N skills` only once known, or if a tested core progress API is explicitly
  budgeted. Keep help, cancellation and quit responsive throughout.
- **Record measurements, not promises.** P3 (§9.2) measures capture costs before
  C1–C5. Step 1 repeats the measurement against the implemented session service
  on the same reproducible synthetic fixtures. An optional reference-machine
  measurement is a read-only manual check, never a test against real `$HOME`. Record environment
  and fixture size; no unmeasured 1.5s target. UI timing is measured in Step 3.

### 9.1 Background work, refresh and errors

The [Textual worker contract](https://textual.textualize.io/guide/workers/)
requires explicit handling: threads are not stopped like async tasks, UI updates
must return to the main thread, and unhandled worker errors normally terminate
the app with a traceback. Merely adding `@work(thread=True)` is insufficient.

- Each refresh request receives a new generation number. Build its session in
  isolation and publish the whole result on the UI thread. Never mutate the
  currently displayed index while another view uses it.
- Publish only the newest requested generation. A superseded worker may finish
  reading, but its result cannot replace the newer state. Use cancellation
  checks and generation checks together; cancellation alone is not the gate.
- Each view request also carries its arguments/selection and a request number.
  Results update the screen only if generation, request number and current
  selection still match. Leaving a screen prevents its late result updating it.
- A successful refresh clears previous report caches. Preserve selection by
  canonical path when that installation remains; otherwise select a valid row
  or show the empty state. Publish matching scan/report data together.
- Use `call_from_thread()` or thread-safe messages for updates. Workers read
  the validated session home/cwd and do not reset global sandbox state.
- Handle expected conditions (missing skills, unreadable roots, invalid agent
  selection, an oversized capture payload per §9.3) as ordinary model results or
  inline messages.
- Set `exit_on_error=False` for workers and handle their error events. An
  unexpected internal fault shows a plain-English error panel, retains details
  in memory and marks the run as failed. Acknowledging/exiting then returns `3`;
  normal quit with no internal fault returns `0`. CLI launch failures also map
  internal faults to `3` without printing a terminal traceback. Add no log file.
- Quit cancels owned work and prevents late updates. Test prompt return with a
  deliberately slow, controlled worker; if core work needs cooperative stopping,
  budget that API before promising prompt quit. Do not claim thread cancellation
  can forcibly stop an ongoing file read.

**Step 2/3 gates:** delay two refreshes so the older finishes last; change
selection while a report loads; leave a loading screen; inject worker and launch
errors; quit during a slow scan. Assert newest-result publication, safe UI
updates, no traceback, responsive navigation and the defined `0`/`3` exits.

### 9.2 Before Step 0: speed, memory and capture-scope gate (P3)

Run a small throwaway probe after P1/P2 and before C1. Its purpose is to find
an expensive design before committing to the snapshot rewrite. It is a
measurement harness, not a second production snapshot implementation.

- Build fake homes under temporary directories and set `HOME`/sandbox through
  `paths.py`. Use at least 600 distinct skills, including same-name copies in
  different roots, malformed but readable copies, symlinks, nested support files
  and binary assets. Include both mostly unique and heavily duplicated cases.
- Record skill count, file count, total bytes, largest file, Python/OS, and
  whether files were just written and likely cached by the operating system.
  Skill count alone is not a memory estimate: one skill can contain large assets.
- Measure first discovery (including streaming hashes), complete byte capture,
  second discovery, scan/doctor construction and validation separately and
  together. Measure retained bytes and peak memory, including the old snapshot
  being held during refresh. Before C3 exists, label unavailable phases and any
  approximations; record raw runs rather than claiming a completed startup time.
- Compare full capture with a **selective-retention candidate**: keep catalog,
  parsed metadata, fingerprints, settings and diagnostic results for all entries,
  but retain support-file bytes only where the frozen Diff report needs them.
  Use the existing folder-name grouping, Variant A baseline and readable-copy
  rules, including invalid copies. Unique copies, identical hashes and groups
  with no valid baseline must preserve their current no-diff results.
- Selective retention may save memory and the extra byte-capture pass; it does
  **not** remove discovery's hashing or the second validation pass. It must
  never defer a file read until someone first opens Diff.

**Gate:** save a reproducible harness and measurements under `docs/` and review
whether full capture is practical before C1. Q9's complete capture remains the
implementation contract in §21. A selective design is a candidate, not an
approved replacement: if the measured cost warrants it, revise §21.2–21.6 and
review report parity, missing-key handling, first visits and refresh consistency
before dispatching C1. If the costs are unacceptable and no replacement is
agreed, Step 0 waits. Keep the frozen-view behaviour and read-only guarantees;
do not silently truncate inputs, add a disk cache, or relax the coverage floor.
Step 1 repeats the probe on the real implementation; Step 3 measures the actual
widget and keyboard responsiveness. No timings have been measured by this plan
revision.

### 9.3 Capture payload budget (R01)

Stage H recorded R01: capture held every file's bytes with no byte bound, so a
byte-heavy home could pull an unbounded amount of file content into memory. It
is a risk, not a reproduced failure — see
[`resource-risk.md`](docs/validation/assessment-repairs/h/resource-risk.md). The
owner's chosen policy is **explicit refusal**, frozen in
[`docs/plans/2026-10-16-snapshot-capture-budget.md`](docs/plans/2026-10-16-snapshot-capture-budget.md).

- The total skill payload is measured before the capture phase reads any file,
  and the budget is enforced **again** against the bytes actually read, so a file
  that grows after the measurement cannot carry the capture past the limit.
  Normalised fingerprints cannot catch that alone: replacing LF with CRLF doubles
  the raw bytes while leaving the normalised hash unchanged. An oversized home is
  refused and nothing is published. A check placed only after the read would bound
  the retained heap alone and leave the refresh overlap spike intact.
- **What the budget does not cover.** Discovery runs before the measurement and
  parses each skill's source document, retaining its body on the entry; its
  qualification probe also reads a candidate document to decide whether it
  qualifies. Those reads are transient, and they are **not** bounded by this
  budget. What the budget bounds is the payload the capture retains and the
  capture-phase read — the dominant driver R01 measured, since support-file
  assets are only streamed for hashing during discovery and never retained. A
  single skill source document large enough to matter on its own therefore sits
  outside the guarantee. This is a recorded residual, not a hidden one.
- Only skill payload bytes count toward the budget. Captured configuration and
  lockfile bytes are accounted separately and can never tip it over.
- The default budget is 256 MiB, chosen with headroom over the largest measured
  fixture (a 64 MiB payload whose transient refresh peak measured ~152 MiB).
  `skill-lens tui --max-snapshot-bytes <bytes>` overrides it and `0` disables the
  limit; a negative value is a usage error. Bare invocation, which has no flag to
  pass, uses the same default.
- A refusal is an expected condition, not an internal fault. It keeps the
  previously published generation, leaves a normal quit at exit `0`, and is
  reported on its own surface. It must never gain the "press r to retry"
  guidance the transient consistency errors carry: retrying an unchanged
  oversized home cannot help. An accepted internal fault clears a standing
  refusal, so a fault is never masked by it.
- A tree that cannot be read keeps its existing `IncompleteTreeError`. The budget
  never pre-empts it.
- The other line-oriented commands are unaffected by this refusal policy and remain
  the fallback for a home the TUI refuses; `search` opts into the same 256 MiB
  payload limit, measured once per canonical copy before it reads a skill document.
  The line-oriented commands are not a memory guarantee in their own right:
  discovery still retains each parsed source document, and `diff` reads complete
  text files for the copies it compares.
- No temporary files, no disk cache, no silent truncation and no hash-only
  degraded mode. A degraded *text* file would need a third render state and would
  change diff output, so refusing to publish is the honest choice.

---

## 10. Read-only guarantee

The single most important invariant. Enforcement strategy:

1. TUI data comes through `core/`, `models/`, the registry and `presentation/`.
   Textual and read-only standard-library use are allowed; filesystem writes,
   process execution, database and network operations are forbidden.
2. A dedicated AST guard test — written in **Step 2** and gated there, not
   deferred to a cleanup — fails the build if `tui/` reaches for a write.
   Concretely it rejects:
   - imports of `shutil`, `subprocess`, `tempfile`, `sqlite3`, `socket`;
   - `os.remove`, `os.unlink`, `os.rmdir`, `os.rename`, `os.replace`;
   - `open(...)`, `Path.open(...)` or `io.open(...)` with any mode containing
     `w`, `a`, `x` or `+`, including keyword modes; unresolved modes require
     review rather than silently passing;
   - calls to `Path.write_text`, `Path.write_bytes`, `Path.unlink`,
     `Path.mkdir`, `Path.touch`, `Path.rename`, `Path.rmdir`;
   - any `requests` / `httpx` import.

   Check instance calls and imported aliases, not just literal `Path.method`
   spelling. Pair the source guard with before/after fixture checks across
   navigation, refresh, errors and quit. A syntax guard catches known operations;
   it is not proof against every possible indirect write in dependencies.

3. **The guard also bans writes to the terminal**, which the primitive list above
   does not cover. Inside a Textual app the alternate screen buffer belongs to
   Textual; a stray `Console().print()` from `render.py` corrupts the display.
   So the guard rejects, inside `tui/`:
   - any import of `skill_lens.render` (the shared helpers live in
     `skill_lens.presentation`, which `tui/` *may* import);
   - any `rich` import (styling uses Textual; shared content remains neutral);
   - `rich.console.Console` / `Console.print` / `console.print`;
   - bare `print(...)`.

   The TUI renders through Textual widgets only.
4. `--sandbox` semantics carry over exactly: the TUI can be pointed at a mock
   `$HOME`, so a demo can never touch real skills.
5. Mutation-test each guard category, including aliased imports, instance
   `.open(mode="w")`, terminal output and network/process imports. One planted
   banned call proves only that branch, not the entire read-only contract.

---

## 11. Implementation phases (Phase 7)

Numbering continues the existing roadmap. Each step ends with a gate; no step
starts before the previous gate is green.

**Repository state:** the documentation move and original plan already landed
in `d37f218`. The working tree was clean at the 2026-10-04 review. Check actual
Git state before work; there is no pending move to commit.

**Before Step 0 — baseline and two engine fixes (no TUI code):**

- Re-run all four repository checks. The review baseline was 471 passing tests,
  92.67% coverage with branch tracking, clean mypy and lint, but a formatting
  failure in this document's Python example. This revision replaces the examples;
  only a new full gate establishes the current baseline.
- Reproduce each defect in a `tmp_path`/monkeypatched-home regression test:
  `.claude/settings.json` containing `[]` makes `_load_disabled_overrides()`
  raise `AttributeError`; an installer lockfile containing invalid UTF-8 raises
  `UnicodeDecodeError` in `read_json_guarded()` before its JSON handler runs.
- Validate the settings top-level shape before `.get()`; use the existing
  invalid-JSON fallback for non-object JSON. Catch decoding failure at the file
  read boundary and return the existing `ERR_NOT_JSON`, so doctor reports its
  normal invalid-lockfile warning. Preserve valid-input output and report shapes.
- Read Phase 2/4 findings before these narrow fixes. Keep them separate from
  UI plumbing. Passing existing tests does not count as fixing these defects.
- **Gate:** both regressions fail before their fixes and pass after; all four
  checks pass; existing snapshots and goldens remain unchanged. Both P1 and P2
  have been completed and verified with regression tests.

**Then P3 — early capture-cost probe:** P3 measurements (§9.2, `docs/P3_COST_PROBE_RESULTS.md`)
confirmed that full capture is practical (~62–78 ms capture time, under 2.1 MiB retained
data for 600+ skills). The §21 full-capture contract is affirmed before C1–C5.

### Step 0 — Contracts (no UI code)
- Execute assignments C1–C5 in [§22](#22-assignments-for-the-implementer), in order.
  §21 is the technical contract for the frozen-input core API, cache keys and
  capture/refresh rules. Do not redesign those contracts while implementing.
- Re-check the selected Textual 8.2.8 baseline and its declared Rich constraints
  before scaffolding; record any reviewed floor update. Dependency declarations
  and lock changes land in Step 1.
- Add keyword-only `index` and `registry` inputs to **both** `run_compare()` and
  `run_doctor()`, each defaulting to `None`; call `live_discovery()` when
  `index` is `None`
  ([§5.1](#51-what-the-tui-holds-in-memory-corrected), [§5.2](#52-the-session-index-must-come-from-live_discovery)).
- Expose a core installation-to-agent lookup helper using the existing resolver
  identity rules; test the Home → detail mapping in §8.4 without UI code.
- Implement the frozen-input contract in core, with regression tests for edits,
  settings changes, additions/deletions and inconsistent capture reads. All
  views, including first-time visits, use the captured inputs until refresh.
- Create `skill_lens/presentation/`, extract the plain helpers and split the
  markup-producing helpers into neutral content and renderer-specific formatting
  ([§8.4a](#84a-sharing-the-presentation-layer--a-refactor-this-plan-must-budget)).
- **Gate:** existing suite green; `compare --json` and `doctor --json` goldens
  byte-identical for unchanged supported inputs; all 17 render snapshots
  unmoved; full mypy/lint/format/coverage gate green. Name mapping and the selected
  frozen-input contract must pass their new tests before Step 1.

### Step 1 — Optional dependency plumbing
- Add the `tui` extra to `pyproject.toml`, and add `textual` to the `dev` extra
  so the coverage gate can measure `tui/`.
- Add the two-path missing-Textual guard: bare `skill-lens` → help + tip, exit
  `0`; `skill-lens tui` → install hint, exit `2`. Plus the root `--plain` flag.
- Wire the second, lean CI lane that installs without the extra
  ([§6.1](#61-ci-must-test-both-installs-corrected)).
- Add the gate that **[tui] does not change existing output**: install with the
  extra and assert the 17 render snapshots and 16 goldens are byte-identical
  ([§6.2](#62-rich-is-a-shared-dependency-coupling-risk)).
- Measure discovery, any captured inputs, and `build_scan_report(index=...)`
  separately and together on synthetic fixtures; record conditions and timings
  in §9, using the P3 fixture/harness and comparing with its estimates.
  A reference-machine run is an optional manual read-only measurement.
- **Gate:** base install has zero new runtime deps; both fallback paths asserted;
  plumbing mutation-tested (break each branch, confirm exactly one failure).

### Step 2 — TUI skeleton
- `skill_lens/tui/app.py` — the `App` subclass, screen stack, quit handling.
- `skill_lens/tui/__init__.py` — the `run(...)` entry point the CLI calls.
- A placeholder home screen.
- Implement worker error handling and launch fault → exit `3` from §9.1 here;
  do not defer the exception/traceback contract to polish.
- **The read-only AST guard lands here** ([§10](#10-read-only-guarantee)) — it is
  a gate of this step, not a later cleanup — including the terminal-write bans.
- **Strict `mypy` applies immediately.** `[tool.mypy] files = ["skill_lens"]` with
  `strict = true` means the new package is type-checked from its first commit,
  Textual's `@work(thread=True)` typing included.
- **Gate:** `skill-lens tui --sandbox <fixture>` opens and quits on `q` in a
  headless test (Textual's `run_test()` harness); `mypy` strict clean over
  `skill_lens/`; each read-only guard category is mutation-tested; injected
  worker/launch faults produce no terminal traceback and exit `3`.

### Step 3 — Home / skill list
- Use the Step 0 snapshot service under the §21 contract; render the list + preview
  from `ScanReport` (resolution states only with an agent filter, per §8.3).
- Keyboard navigation, filtering, and an agent filter that uses
  `snapshot_why()` for the one selected agent.
- Run discovery in a worker thread, not on the event loop.
- Add generation checks, per-view request checks, cache invalidation and
  whole-session publication from §9.1. Benchmark the actual list widget.
- **Gate:** navigation tests against fixtures; list stays responsive with a
  large synthetic set; older refresh/report results cannot replace newer ones;
  quit during a controlled slow scan returns promptly without late UI updates.

### Step 4 — Skill detail / resolution view
- Reuse `ResolutionReport`; select the lookup key via the core helper from §8.4,
  with one block per candidate and selection matched to the canonical path.
- Show `rule_id` + `evidence` exactly as the CLI does.
- **Gate:** rendered content matches the model; escaping verified (skill text
  can never inject markup, mirroring the existing rule).

### Step 5 — Diff and JSON views
- `d` opens the `DiffReport` view using the folder-name grouping of the existing
  command and coherent inputs under §21; an index alone does not freeze text.
- `J` toggles raw JSON per the mapping in [§8.8](#88-what-j-shows-on-each-screen).
- **Gate:** diff view obeys the same truncation/binary/escaping rules as
  `render.py`; no report mixes old hashes with newly read text; each screen's
  JSON is byte-identical to CLI serialization for the same arguments and inputs.
- **Status (U5, development):** implemented for Home, Why and Diff. The shared
  plain copy/file/truncation notices live in `skill_lens/presentation/text.py`
  and both `render.py` and the TUI consume them; the existing CLI snapshots pass
  unchanged. Final gate evidence, coordinator inspection, terminal smoke and
  mutation rechecks are recorded in `docs/validation/u5/coordinator-verification.md`.
  The Step 5 gate is **technically accepted in development**, with both independent
  follow-ups and the corrected real-terminal focus checks recorded in
  [U5 acceptance](docs/validation/u5/acceptance.md). No release or human visual approval is claimed.

### Step 6 — Agents and Compare
- Home `g` opens Agents, which lists captured definitions and their policy/root
  details; `J` shows the existing agents JSON payload.
- Home `c` opens Compare per [§8.7](#87-compare--the-picker-and-its-edge-cases).
  Its ordered pair result and raw JSON use the existing captured report service.
- **Gate:** unknown-agent handling matches the CLI; same-agent-twice rejected;
  missing choices and fewer-than-two registry definitions handled; undetected
  known agents remain eligible; snapshot service supplies the frozen index and
  captured registry. Existing CLI JSON and text output stay unchanged.

**Implementation status:** U6 implementation and local checks are recorded in
[`docs/validation/u6/implementation/`](docs/validation/u6/implementation/).
[Parent technical verification](docs/validation/u6/coordinator/verification.md)
passed on the final tree. This status does not claim
human visual approval, hosted CI acceptance or release.

### Step 7 — Doctor screen
- Findings list sorted by severity, with "jump" defined exactly as in
  [§8.6](#86-doctor--what-jump-to-path-actually-does) — in-app selection only.
- **Gate:** severity ordering and message text match the model; a finding whose
  path is not in the catalog explains itself instead of crashing.
- **Implementation status:** U7 is implemented in the current tree. Local tests,
  mutation evidence and full repository checks are recorded in
  [`docs/validation/u7/implementation/implementation-report.md`](docs/validation/u7/implementation/implementation-report.md).
  [Parent verification](docs/validation/u7/coordinator/verification.md) passed.
  This is not human visual approval, hosted CI acceptance or a release.

### Step 8 — Polish, help, docs
- Help overlay, final keymap, empty/error states.
- Update README, DEVELOPMENT, CHANGELOG, SPEC references.
- **Gate:** full repo gate green, coverage ≥ 90% **with `tui/` measured**.
- **Status:** implemented in the current working tree (U8) with local semantic,
  mutation and gate evidence under `docs/validation/u8/implementation/`.
  Coordinator verification passed and both independent final reviews passed
  with no blockers on 5 November 2026 (ledger:
  `docs/validation/u8/coordinator/review-receipt.json`).

### Step 9 — Release 0.2.0
- Bump versions, refresh lock, follow `DEVELOPMENT.md` `Releasing`.
- **Gate:** all release checks pass; TUI smoke-tested from the built wheel.
- **Release status (U9):** versions, `uv.lock`, changelog and status
  documents are synchronized at 0.2.0; the wheel and source archive were built
  from a clean source export and passed `twine check`, archive metadata and
  content checks; base, minimum-Textual and latest-Textual installations passed
  outside the checkout; the installed terminal interface was driven at 100×30
  and 60×24. The gate was met and the release shipped on 2026-11-05: two
  independent final reviews passed, hosted CI ran green on the release commit,
  the owner visually approved the interface, and the upload came before the
  `v0.2.0` tag. The checklist lives in
  [`DEVELOPMENT.md`](DEVELOPMENT.md#020-candidate-qualification-u9). Evidence:
  [`docs/validation/u9/implementation/`](docs/validation/u9/implementation/)
  (first wave) and `docs/validation/u9/coordinator/precommit/` (rebuilt
  waves; see the supersession note).

---

## 12. Testing and verification strategy

The existing protocol is strict (100% … well, 90% branch coverage, mutation-tested
gates, snapshot discipline). The TUI must meet it.

| Layer | How it is tested |
| --- | --- |
| Keymap / navigation logic | Unit tests plus headless key presses: Tab/Shift+Tab move focus on every screen; left/right change agents only on the focused strip. |
| Screens | Textual's built-in `run_test()` headless harness — drive keys, assert on the rendered tree. |
| Models consumed | Reuse existing golden JSON — assert the TUI reads the same objects. |
| Read-only guard | Source checks for all banned categories plus before/after fixture checks; mutation-test each category (§10). |
| Bare launch / missing Textual | Test all four stdin/stdout terminal combinations. Only both-terminal input/output can launch; all other combinations give help + `0`. Test interactive bare help/tip + `0` and explicit `tui` hint + `2` without Textual in a true base install. Unrelated import faults must exit `3`. |
| Input consistency | Change skill bytes, settings and lockfile; add/delete skills; assert all views remain unchanged until refresh, then update together. Cover inconsistent capture and failed refresh (§21). |
| Lookup identity | Drive Home → detail with folder/declared names differing across identity policies; preserve `why` and `diff` keys. |
| Worker lifetime | Delay/out-of-order refreshes and view results; change selection, leave screens, inject faults and quit during controlled slow work (§9.1). |
| Existing engine defects | Non-object settings JSON and non-UTF8 lockfile regressions must fail before the prerequisite fixes and pass after. |
| Screen behaviour | Textual's `Pilot` API (`app.run_test()`): drive real key presses and assert on widget state, focus and bindings — **semantic, not pixels**. |
| Gate integrity | Any new gate is **mutation-tested** — deliberately broken to prove it fails (the repo's own rule). |

> **No full-screen text-grid snapshots.** An earlier draft of this plan proposed
> pinning plain-text screen exports. That was a bad idea and has been removed:
> CI runs macOS + Linux × Python 3.11–3.14, and full-screen dumps vary with
> terminal size, Unicode cell widths and Textual's own renderer. They would flap,
> and a flapping suite trains everyone to regenerate blindly — the exact habit
> this repo forbids. Behaviour is asserted through `Pilot` instead. The few
> genuinely textual widgets (the diff body, the `why` blocks) reuse the
> **existing** line-oriented snapshot harness, which is already stable.

---

## 13. Documentation changes required

This plan implies edits to the repository's own rules. The list:

| File | Change |
| --- | --- |
| `AGENTS.md` | TUI allowance already landed; bare invocation now requires both interactive input and output. |
| `SKILL_LENS_SPECIFICATION.md` | Align bare-launch conditions; correct Phase 6 `omp`/`dsh` evidence and code `1` wording without changing registry behaviour. |
| `docs/archive/PHASE2_FINDINGS.md` | Historical record; the 0.2 amendment already exists. Keep the original findings. |
| `docs/archive/PHASE3_FINDINGS.md` | Historical record; the 0.2 amendment already exists. Keep the original findings. |
| `docs/archive/` | Finished records were moved, not deleted, in `d37f218`; no pending move. |
| `README.md` | Add a short "Interactive mode" section and a roadmap line. |
| `DEVELOPMENT.md` | Phase 7 entry already exists; retain readiness prerequisites and update verified implementation results as steps land. |
| `CHANGELOG.md` | Planned/Unreleased note already exists; record shipped changes only when implemented. |
| `FULL_SCREEN_TUI.md` (this file) | Update as decisions land. |

**Why amendment notes for the findings files:** the repo treats those documents
as permanent, point-in-time records of what was wrong and why. Rewriting them
would destroy provenance, which is exactly what the project forbids elsewhere.
An added note keeps the history honest while marking the rule as since-changed.

---

## 14. Risks and mitigations

| Risk | Likelihood | Impact | Mitigation |
| --- | --- | --- | --- |
| Full-screen snapshots flap across terminals/versions | High | Medium | **Avoided by design**: no text-grid snapshots. Assert via `Pilot`; any narrow snapshot stays pure text and reuses the existing harness. |
| "No system bloat" rule violated by a heavy dep | Medium | High | Optional extra only; base install unchanged; guard message when absent. |
| A write sneaks into the TUI | Low | Critical | Import/AST read-only guard + sandbox-only demos. |
| The TUI drifts from the CLI's answers | Medium | High | TUI reads the same models; no logic duplication; shared display maps **and** text builders via `skill_lens/presentation/` ([§8.4a](#84a-sharing-the-presentation-layer--a-refactor-this-plan-must-budget)). |
| Scope creep into editing/install | Medium | Critical | Non-goals are explicit; read-only guard enforces it. |
| Accessibility / non-interactive shells | Medium | Medium | `skill-lens --plain` forces plain text; non-terminal input or output falls back automatically. |
| Coverage gate hard to hit for UI code | Medium | Medium | `dev` extra includes `textual` so `tui/` is measured; factor logic out of widgets (keymap, formatting, session state) so it is unit-testable. |
| Coverage headroom is thin (92.67% vs 90% at review) for a whole new package | Medium | Medium | Extract widget logic (keymap, formatting, session state) so it is unit-testable; land tests with each step, never after the gate goes red ([§6.1](#61-ci-must-test-both-installs-corrected)). |
| CI never exercises the base install | Medium | High | Second lean CI lane without the extra, asserting both missing-Textual paths ([§6.1](#61-ci-must-test-both-installs-corrected)). |
| A resolution state leaks into the UI | Medium | High | Only `ScanReport` fields on Home; resolution strictly per-agent in the detail view ([§8.3](#83-home-screen-layout)). |
| Full capture retains large support assets unnecessarily | Medium | High | P3 measures bytes, peak memory and both discovery passes before C1; compare selective retention without changing Q9 or allowing reads during navigation (§9.2). |
| Byte and streaming helpers drift | Medium | High | One shared decoded-text parser and shared normalization/aggregate rules; keep the CLI streaming path, with boundary/binary/parsing parity tests in C1 (§21.3/21.6). |
| Reports mix inputs from different times | High | High | Capture all report inputs in core; use them until explicit refresh; test edits between views and inconsistent capture (§21). |
| Home opens a nonexistent agent lookup name | Medium | High | Key selection by canonical path; core identity helper translates names; fixture with differing folder/declared names (§8.4). |
| An older worker overwrites a newer screen | Medium | High | Generation and request checks; whole-session publication; controlled out-of-order tests (§9.1). |
| Malformed settings/lockfile abort browsing | Medium | High | Reproduce and fix both engine crashes before Step 0; retain regression tests (§11). |

---

## 15. Compatibility and migration

- **CLI:** existing explicit commands, flags, JSON shapes and supported-input
  output/exit codes are unchanged. Malformed-input crashes are fixed in the
  prerequisites; they are not output formats to preserve.
  This is a **major** version bump because the *surface* grows, not because
  anything breaks.
- **Scripts:** existing explicit command invocations are unaffected for supported
  inputs. `--json` output is byte-identical for the same inputs.
- **No-arg invocation:** changes to open the TUI (✅ Q1). `--plain` restores the
  old help output; non-terminal input or output, or missing Textual, falls back
  to help automatically — so a base install never regresses.
- **Install:** base install unchanged; `[tui]` extra is opt-in.
- **Removing the extra:** keeps explicit CLI commands available. Bare invocation
  still follows the new help/exit-`0` fallback, rather than claiming it restores
  every detail of 0.1.x bare invocation.

---

## 16. Launch flow (implementation reference)

This is control flow, not runnable Python. Implement it with typed functions;
§7 and §9.1 define the observable behaviour and fault handling.

```text
Root callback:
  --version / --help             → existing eager output
  explicit existing subcommand   → existing dispatch
  bare --plain or non-TTY stdin/stdout → help, exit 0
  bare with Textual absent       → help + install tip, exit 0
  bare with Textual present      → validated launch below

Explicit tui command:
  apply sandbox and validate cwd using existing CLI helpers
  Textual absent                 → install hint, exit 2
  Textual present                → validated launch below

Validated launch:
  lazily import TUI (other import errors are internal faults)
  start responsive app; capture complete frozen-input session in worker
  update screens only with matching generation/request results
  expected empty/unreadable/input state → model result or inline explanation
  unexpected worker fault        → error panel, details in memory, failed run
  unexpected import/launch fault → plain-English CLI error, exit 3
  quit / acknowledge fatal panel → clean terminal restoration; 0 or 3 per §9.1
```

Detect missing Textual specifically (for example, check its module availability
before importing the UI). A broad `except ImportError` around the entire TUI
would mislabel an implementation defect as a missing optional installation.
Tests exercise both cases.

---

## 17. Success criteria

0.2 is done when:

1. Bare `skill-lens` opens a navigable interface on macOS and Linux when
   Textual is installed and both input/output are terminals. Either stream being
   non-interactive gives help + `0`; `--plain` does likewise. Explicit `tui`
   retains its specified launch behaviour.
2. Existing explicit commands retain supported-input behaviour, JSON shapes and
   snapshots. The two malformed-input regressions pass after their fixes.
3. Skill facts come from existing report/discovery data; session status is
   presentation state, and internal capture types do not change public JSON.
4. Read-only source guards and before/after navigation/refresh/error fixture
   checks pass; every guard category has a failing mutation test.
5. Base install pulls **zero** new runtime dependencies, and a base install
   running bare `skill-lens` prints help rather than failing.
6. Both CI lanes pass: full (`[dev]` + `tui`, under coverage) and lean (base
   install, missing-Textual paths).
7. The full repository gate is green, coverage ≥ 90% **including `tui/`**, and
   every new gate is mutation-tested.
8. No resolution state is displayed anywhere the models do not define one.
9. Installing `[tui]` leaves all 17 render snapshots and 16 goldens
   **byte-identical** — the optional feature cannot move the existing output.
10. The session index comes from `live_discovery()` with validated home/cwd;
    actual launch-path tests verify sandbox isolation and unreadable roots.
11. `skill-lens tui` exits `0` on a normal quit, `3` on an internal fault, and
    offers no `--fail-on` ([§7.1](#71-exit-codes-from-the-tui)).
12. `tui/` imports neither `render.py` nor `rich`; all shared display logic comes
    from `skill_lens/presentation/`
    ([§8.4a](#84a-sharing-the-presentation-layer--a-refactor-this-plan-must-budget)).
13. All report inputs remain frozen until `r`: edits/additions/deletions and
    settings/lockfile changes do not affect any view before refresh, and appear
    together after a successful refresh. Consistency tests cover first-time views.
14. Home rows with differing folder/declared names open the correct per-agent
    report; diff keeps the existing folder-name grouping.
15. Superseded refreshes and report requests cannot overwrite current state;
    worker/launch fault handling and slow-scan quit tests satisfy §9.1.
16. P3 measures capture time and memory before C1; Step 1 measures the complete
    implemented capture/validation path on those fixtures. Step 3 measures list
    responsiveness with the chosen widget. Capture scope follows the reviewed
    §21 contract, with no silent optimization or delayed live reads.

---

## 18. Glossary (plain English)

- **TUI** — "text user interface": a full-screen app *inside* the terminal, like
  `htop` or `lazygit`, that takes over the window and responds to key presses.
- **CLI** — "command-line interface": typing a command, getting output, and
  exiting. What Skill Lens is today.
- **Textual** — the Python library that makes full-screen terminal apps; made by
  the same people as Rich.
- **Rich** — the Python library Skill Lens uses today to print coloured tables
  and panels, one screen at a time.
- **Read-only** — the tool only looks; it never changes your files.
- **Frozen model / dataclass** — a plain data object that cannot be changed after
  it is created; the single source of truth the UI renders.

---

## 19. Decisions

Q1–Q9 are locked. The maintainer selected Option 1 for Q9: all report inputs
remain fixed until explicit refresh. Step 0 implements that contract; it does
not reopen the behaviour choice.

**Q1 — Bare `skill-lens` opens the TUI.** ✅ *Decided: open the UI.* Typing
`skill-lens` with no command opens the full-screen interface. **Refined after
review:** if Textual is not installed, bare invocation prints help plus a tip
instead of failing — a base install must never regress. `skill-lens --plain` is
the explicit escape hatch (see Q4).

**Q2 — Require the newest stable version of Textual.** ✅ *Decided.* The
baseline selected on 2026-10-04 is **8.2.8**. Re-check the latest stable release
before scaffolding, updating the recorded floor if needed. The
*floor* goes in `pyproject.toml` (`textual>=X`) so downstream installs are never
hard-pinned, and the *exact* pin is carried by `uv.lock` for reproducible local
and CI runs. Revisit the floor at each release.

**Q3 — `J` only displays the JSON.** ✅ *Decided: display only.* Pressing `J`
shows the raw JSON in the UI; copying to the clipboard is deferred to a later
version. *(The reviewer noted Textual can copy via OSC 52 with no extra
dependency, so a `y` key would be cheap to add — but display-only stands for
0.2.)*

*Amendment 2026-11-15 (issue #8):* after the published 0.2.1 release, the owner
lifted the deferral for the TUI with three decisions: (1) block known blockers —
tmux and GNU screen — and emit elsewhere behind a 75,000-byte payload guard;
(2) keep the issue's "Copied …" confirmation as explicitly best-effort, with the
limitation stated in Help, README and this specification; (3) do not special-case
Terminal.app — emit and trust the macOS 14+ report. The evidence conflicts are
recorded rather than hidden: Textual's `App.copy_to_clipboard` docstring says it
does not work on macOS Terminal, while community evidence reports Terminal.app
accepting OSC 52 writes from macOS 14; the tmux wiki says it forbids inner
applications, while VTE 0.76+ is reported to support OSC 52. VTE, xterm and
iTerm2 settings are undetectable and remain documented limitations. The
historical readiness row "Doctor offered clipboard support despite Q3" (the
§20 readiness checklist) remains a record of the 0.2 decision, not a current
prohibition.

**Q4 — Add a `--plain` flag.** ✅ *Decided: yes.* `skill-lens --plain` forces the
old line-oriented behaviour (printing help rather than opening the UI) for
scripts, pipes and terminals that cannot run a full-screen app. As safety nets, a
non-interactive stdin or stdout (input or output not attached to a terminal),
or missing Textual, falls back to help automatically. Piped bare invocations
therefore print help; a base install stays usable.

**Q5 — What exit code does the TUI return?** ✅ *Decided.* `skill-lens tui` exits
`0` on a normal quit regardless of findings, `3` on an internal fault, and has
no `--fail-on`. CI keeps using `doctor --fail-on` / `scan --fail-on`, which
remain the supported way to fail a pipeline. See [§7.1](#71-exit-codes-from-the-tui).

**Q6 — What is the real startup time?** ✅ *Decided: measure it, don't guess.*
P3 measures time and memory on synthetic fixtures **before C1–C5**, as defined
in §9.2. Step 1 measures the complete implemented path on the same fixtures and
records the environment; reference-machine timing is an optional manual check.
A truthful progress indicator is mandatory either way
([§9](#9-data-flow-and-performance)).

**Q7 — Where do the shared display maps live?** ✅ *Decided: a new
`skill_lens/presentation/` package.* **Not** `models/enums.py`, which is pure
data; `STATE_STYLE` holds Rich style strings and would invert the model layer's
"presentation on top, never the other way around" rule. `render.py` and `tui/`
both import from `presentation/`; `tui/` still may not import `render.py`. See
[§8.4a](#84a-sharing-the-presentation-layer--a-refactor-this-plan-must-budget).

**Q8 — How wide is the shared-presentation refactor?** ✅ *Decided: share
plain content and display maps, with renderer-specific styling.* Pure builders
move directly; markup-producing helpers are split before extraction. Include
their unreadable-reason dependencies. Rich escaping/styling stays in `render.py`;
Textual uses literal content and separate widget styles. See §8.4a.

**Q9 — What remains fixed until refresh?** ✅ *Decided by the maintainer:
Option 1 for 0.2.* Capture catalog, skill file contents, settings, installer-lock
input and diagnostic metadata in memory. All views use that captured state,
including views opened for the first time. External changes appear only after
`r` successfully publishes a complete replacement snapshot. §21 defines the
capture and consistency gates; holding an index alone does not fulfil them.

---

## 20. Readiness review checklist (2026-10-04)

These findings were checked against source; behavioural reproductions used
temporary mock homes. This table records plan corrections, not completed code.

| Finding | Correction / implementation gate |
| --- | --- |
| Held index does not freeze contents, settings or lockfile | Q9 selects complete in-memory input capture; §21/Step 0 require its core scope and consistency tests. |
| Folder name can fail as an agent lookup key | §8.4 defines selection and core name translation; Step 0 tests differing names. |
| Proposed shared helpers use Rich escaping/tags | §8.4a budgets splitting plain content from renderer formatting; Step 0 preserves all snapshots. |
| Background refresh, selection and errors lacked a contract | §9.1 specifies generations, request checks, publication, error exits and cancellation tests in Steps 2/3. |
| Non-object Claude settings JSON crashes resolution | §11 requires defensive shape validation and a regression before Step 0. |
| Invalid UTF-8 installer lockfile crashes doctor | §11 requires read-boundary decoding handling and a regression before Step 0. |
| Textual was claimed to require exactly Rich 15 | §6.2 cites published `rich>=14.2.0` metadata and separates requirements from the lock. |
| Startup measurement followed the largest core rewrite | P3 (§9.2) measures time/memory before C1, comparing full capture and selective retention; Step 1 then measures the implemented path. |
| Possible over-capture | §9.2 evaluates selective retention using the current diff baseline/hash rules; §21 stays authoritative until a measured, reviewed revision. |
| Byte helpers add upkeep | §21.3 requires a shared decoded-text parser and common hashing rules, with streaming/byte parity in §21.6. |
| Bare launch checked output only | §7/§16 and AGENTS/spec require terminal input and output; §12 tests all four combinations. |
| Tab meant both focus and agent switching | §8.2/§8.4 reserve Tab for focus and left/right for the focused agent strip; key tests cover both. |
| Session fields and review history obscured current design | §5.1 now links to the sole session contract in §21; earlier header reviews moved to docs/archive/TUI_PLAN_REVIEWS.md. |
| Specification retained pre-Phase-6 evidence/exit wording | §3 now matches registry evidence, including omp modelling limits and inferred dsh plugins; §6 includes code 1 and default never. |
| Documentation move was described as pending | §11/§13 record the committed move (`d37f218`). |
| Default behaviour contradicted project rules | §3/§7 and companion AGENTS/spec wording distinguish primary CLI from bare-invocation TUI. |
| Doctor offered clipboard support despite Q3 | §8.6 displays unmatched paths; copy actions remain deferred, including JSON in §2. |
| Full gate was claimed green despite formatting failure | Non-runnable Python sketches replaced with explicit launch flow; §11 records the review baseline and requires a new full gate. |

**Readiness:** the architectural direction remains suitable. Engine prerequisites
P1 (settings robustness) and P2 (lock decoding) have been completed and pass all
gates. P3's speed/memory probe and capture-scope review confirmed that full
capture under Q9 is practical and cost-effective. Implementation proceeds to
Step 0 assignments C1–C5 under the authoritative §21 contract.

---

## 21. Step 0 implementation contract

This section supplies the design decisions that an implementer would otherwise
have to invent. It is authoritative for Step 0. §22 splits it into assignments;
§11 still governs dependency installation, screens and release. These are
planned APIs, not functions already present in the repository.

Read `SKILL_LENS_SPECIFICATION.md`, `DEVELOPMENT.md`, and the Phase 2, 3 and 4
findings before changing their respective engines. Read the Phase 5 walkthrough
before Step 1 changes packaging. Preserve public report fields, JSON shapes,
precedence, variant ordering, diff limits and CLI defaults. Internal snapshot
objects are not a new public JSON format.

### 21.1 File ownership and dependency direction

| File | Responsibility in this contract |
| --- | --- |
| `core/snapshot_models.py` (new) | Captured input and session dataclasses; no filesystem operations. |
| `core/snapshot.py` (new) | Capture, validation and report services. The only session service allowed to read the machine is `capture_session()`. |
| `core/cancellation.py` (new) | Cancellation exception and checkpoint helper; no UI dependencies. |
| `core/hasher.py` | Add byte-based helpers; retain the streaming CLI path. |
| `core/parser.py` | Extract parsing from captured bytes while retaining live read-error handling. |
| `core/resolver.py` | Shared lookup-name helper, pure settings decoder, explicit captured overrides. |
| `core/diff.py` | Explicit captured-file input; existing comparison and truncation rules. |
| `core/discovery.py`, `core/system.py` | Optional cancellation checkpoints; existing discovery and permission guards. |
| `core/compare.py`, `core/doctor.py` | Injected index/registry in wrappers. Doctor is computed before publication. |
| `core/scanner.py` | Existing builder is used before publication; no new live navigation path. |
| `presentation/__init__.py`, `state.py`, `text.py` (new) | Shared constants and plain text/heading parts. |
| `render.py` | Rich adapters over shared content; existing visible output. |
| `tests/test_snapshot_inputs.py`, `test_session_snapshot.py`, `test_presentation.py` (new) | Step 0 acceptance tests below. Extend existing engine tests where the behaviour belongs there. |

Use future annotations and `TYPE_CHECKING` imports for report type references
where necessary. `discovery`, `hasher` and `parser` must not import `snapshot.py`
or Textual. `snapshot.py` may call the existing engines. Avoid a dependency loop:
`snapshot_models.py` can reference discovery types; discovery must not import
snapshot models. Widen index annotations only in consumers that accept the frozen
index, including their private helpers. Do not suppress strict typing with `Any`.

### 21.2 Exact internal data structures

All new dataclasses below use `frozen=True, slots=True`. Import existing
`DiscoveredEntry`, `UnreadableRoot`, `AgentDefinition`, `ScanReport` and report
models; do not duplicate their fields or resolution logic.

```text
CapturedFile
    relative_path: str
    data: bytes
    fingerprint: str

CapturedInput
    path: str
    data: bytes | None
    error: Literal["missing", "unreadable"] | None

FrozenDiscoveryIndex
    home: str
    cwd: str
    entries: tuple[DiscoveredEntry, ...]
    unreadable_roots: tuple[UnreadableRoot, ...]
    all_agents(self) -> set[str]

SessionSnapshot
    generation: int
    home: Path
    cwd: Path
    registry: tuple[AgentDefinition, ...]
    index: FrozenDiscoveryIndex
    files: Mapping[str, tuple[CapturedFile, ...]]
    config_inputs: Mapping[str, CapturedInput]
    disabled_overrides: Mapping[str, frozenset[str]]
    display_paths: Mapping[str, str]
    same_locations: frozenset[tuple[str, str]]
    scan: ScanReport
    doctor: DoctorReport
```

- `files` uses **`discovery.canonical_key(entry)`**, never a hand-built key.
  Every index entry has a key, including an unreadable copy with an empty tuple.
  Directory files use sorted relative POSIX paths and the existing ignore rules.
  A standalone file uses its canonical filename, matching `_copy_files()` today.
- `data` is the entire file, including binary files. No prefix limit, text-only
  shortcut, disk cache or silent skipping. Decode only for parsing/comparison;
  never display binary bytes. Preserve the existing output truncation budgets.
- `config_inputs` is keyed by absolute path. Capture the installer lock and every
  configured agent settings file, including missing/unreadable status.
  `disabled_overrides` has an entry for **every** registry agent, even when empty.
  A successful read has bytes (possibly empty) and `error=None`; a failed read
  has `data=None` and one of the two error codes. No ambiguous third state.
- Copy dictionaries and wrap them in `MappingProxyType` before publication.
  Keep registry order from `load_registry()`; reconstruct an owned
  `{agent.id: agent for agent in snapshot.registry}` for existing engine calls.
- Copy the original index lists into tuples. Deep-copy each parse's
  `frontmatter`, which is a mutable dictionary inside a frozen `ParseResult`.
  Deep-copy nested containers in stored reports. Published objects are owned by
  the session and must never be mutated. Do not change existing public model
  field types to claim deep immutability; frozen dataclasses alone do not provide it.
- `all_agents()` returns the same set derived from hits as the existing index.
  Returning a new set does not expose owned state for mutation.
- `same_locations` stores both ordered forms of each true
  `(entrypoint_path, canonical_path)` comparison needed by Why, evaluated during
  capture. Equal strings are also equal without a disk probe.
- `display_paths` includes home/cwd, canonical and entrypoint paths, all hit
  entrypoints, unreadable roots, shared library, lock and settings paths. Compute
  their displayed strings through `paths.display()` during capture. Doctor's
  message/path strings are already stored in its report. An unknown display key
  returns its original string; it must never trigger a live fallback.

### 21.3 Byte helpers and engine signatures

The following signatures are the implementation target. Code blocks here are
interface definitions, not runnable examples. Existing positional parameters
stay positional; new input parameters are keyword-only.

```text
# core/hasher.py
normalized_text(data: bytes) -> str | None
hash_bytes(data: bytes) -> str
hash_captured_directory(files: Sequence[tuple[str, str]]) -> str

# core/parser.py
parse_skill_bytes(data: bytes, *, source_path: str) -> ParseResult

# core/resolver.py
lookup_name_for_entry(entry: DiscoveredEntry, agent: AgentDefinition) -> str
disabled_overrides_from_bytes(
    agent: AgentDefinition, data: bytes | None
) -> frozenset[str]
resolve_skill(
    name: str, agent_id: str, cwd: Path, home: Path,
    index: DiscoveryIndex | FrozenDiscoveryIndex | None = None,
    registry: dict[str, AgentDefinition] | None = None,
    *, disabled_overrides: frozenset[str] | None = None
) -> ResolutionReport

# core/diff.py
build_diff_report(
    name: str, cwd: Path, home: Path, *,
    index: DiscoveryIndex | FrozenDiscoveryIndex | None = None,
    registry: dict[str, AgentDefinition] | None = None,
    captured_files: Mapping[str, tuple[CapturedFile, ...]] | None = None
) -> DiffReport

# core/compare.py
build_compare_report(
    agent_a: str, agent_b: str, home: Path, cwd: Path,
    index: DiscoveryIndex | FrozenDiscoveryIndex | None = None,
    registry: dict[str, AgentDefinition] | None = None, *,
    controls: Mapping[str, ResolvedAgentControls] | None = None,
    disabled_overrides: Mapping[str, frozenset[str]] | None = None,
    display_paths: Mapping[str, str] | None = None
) -> CompareReport
run_compare(
    agent_a: str, agent_b: str, cwd: Path | None = None, *,
    index: DiscoveryIndex | FrozenDiscoveryIndex | None = None,
    registry: dict[str, AgentDefinition] | None = None,
    controls: Mapping[str, ResolvedAgentControls] | None = None,
    disabled_overrides: Mapping[str, frozenset[str]] | None = None,
    display_paths: Mapping[str, str] | None = None
) -> CompareReport

# core/doctor.py (only the live index is needed here)
run_doctor(
    cwd: Path | None = None, *, index: DiscoveryIndex | None = None,
    registry: dict[str, AgentDefinition] | None = None
) -> DoctorReport
```

`normalized_text()` decodes UTF-8 and replaces CRLF with LF; invalid UTF-8 returns
`None`. A lone CR stays unchanged, and a NUL byte does not by itself make a file
binary: preserve the existing UTF-8 rule. `hash_bytes()` hashes that normalized
UTF-8 text, or raw bytes if decoding fails, with the existing `sha256:` prefix.
`hash_captured_directory()` sorts `(relative_path, fingerprint)` pairs and hashes
the existing `relative_path + NUL + fingerprint + LF` sequence. These helpers
must agree with the current streaming hasher, which remains the CLI default.
Keep one definition of newline normalization and directory hash framing wherever
streaming allows it; do not add a second set of YAML validation or identity rules.
Parity tests guard the unavoidable difference between chunked file reads and
in-memory bytes; they do not justify duplicating the underlying rules.

`parse_skill_bytes()` preserves the current parser's universal-newline behaviour
(CRLF and lone CR become LF), BOM handling, YAML checks and metadata coercion.
Derive directory/file identity from `source_path`, using the existing filename
rules. Extract a shared decoded-text parser so both byte and live paths use the
same validation. Live `parse_skill_document()` retains its OSError handling;
undecodable captured bytes produce the same `ERR_UNDECODABLE_TEXT` result.

`lookup_name_for_entry()` reuses `_identity_names()` and the agent policy. Choose
directory name for `directory_name` or `either`, frontmatter name with the current
directory fallback for `frontmatter_name`, and `entry.name` when no parse exists.
The returned name must belong to `_identity_names(agent, entry)`. This is a
lookup key, not a replacement for the Home row's displayed name. Preserve
override matching against `entry.name`; do not introduce a settings-key migration.

The settings decoder returns an empty set for missing/unreadable/undecodable
input, invalid JSON, a non-object top level or a non-object overrides member.
Only a value that **is `False`** disables a name. The live loader reads its file
and delegates to this decoder; do not duplicate JSON rules in `snapshot.py`.

**Explicit input must never fall back to live reads.** `None` means the current
CLI path. A supplied empty set/map means captured emptiness. In `resolve_skill`,
supplied overrides require both index and registry, then `_candidates_for()` uses
the supplied set. In `build_diff_report`, supplied files require both index and
registry, then `_copy_files()` uses that map and converts captured bytes to
`_Collected` using the shared helpers. A missing map key is a `ValueError`
contract violation, not an invitation to read disk or return an empty copy.
These contract violations become unexpected worker errors in the UI.

For a `FrozenDiscoveryIndex`, reject omitted overrides in resolution, omitted
captured files in diff, or omitted registry in any consumer. This prevents a
caller accidentally making the frozen index behave like a live CLI request.
Widen `build_compare_report()` and its helper annotations to accept the frozen
index too; a bare frozen compare uses explicit neutral overrides and never reads
live configuration, while a captured snapshot supplies its stored controls and
display paths. Both wrappers use provided registry definitions and index
home/cwd; when omitted, keep their existing live defaults.
In doctor, call `list_agents()` only when no registry was supplied; the current
unconditional call before replacing its result is an unnecessary packaged-file
read. The supplied definitions govern its evidence check throughout capture.
Do not call `run_doctor()` on view navigation: the stored report is the answer.

### 21.4 Cancellation and capture algorithm

Add `CaptureCancelled(Exception)` and
`check_cancelled(cancelled: Callable[[], bool] | None) -> None` in
`core/cancellation.py`. The helper raises when the predicate returns true.
Add keyword-only `cancelled: Callable[[], bool] | None = None` to
`live_discovery()`, `discover()`, `hash_path()`, `hash_directory()` and
`hash_file()`, and to `iter_files()`. Pass it down and check between roots,
entries, walked directories, files and streaming chunks. Snapshot byte reads use
chunks with the same checkpoints. Defaults
preserve CLI calls. Do not swallow cancellation as an unreadable-file error.
Check between scan/doctor/validation phases as well. This is cooperative
cancellation: it cannot force a blocked operating-system read to return.

```text
# Existing positional parameters remain accepted.
live_discovery(
    cwd: Path | None = None,
    registry: dict[str, AgentDefinition] | None = None, *,
    cancelled: Callable[[], bool] | None = None
) -> DiscoveryIndex
discover(
    home: Path, cwd: Path,
    registry: dict[str, AgentDefinition] | None = None, *,
    cancelled: Callable[[], bool] | None = None
) -> DiscoveryIndex
iter_files(root: Path, *, cancelled: Callable[[], bool] | None = None) -> list[Path]
hash_file(path: Path, *, cancelled: Callable[[], bool] | None = None) -> str
hash_directory(root: Path, *, cancelled: Callable[[], bool] | None = None) -> str
hash_path(path: Path, *, cancelled: Callable[[], bool] | None = None) -> str
```

The public capture and browsing services in `core/snapshot.py` are:

```text
capture_session(
    *, generation: int, home: Path, cwd: Path,
    cancelled: Callable[[], bool] | None = None
) -> SessionSnapshot
entry_for_path(snapshot: SessionSnapshot, key: str) -> DiscoveredEntry
snapshot_why(
    snapshot: SessionSnapshot, key: str, agent_id: str
) -> ResolutionReport
snapshot_diff(snapshot: SessionSnapshot, key: str) -> DiffReport
snapshot_compare(
    snapshot: SessionSnapshot, agent_a: str, agent_b: str
) -> CompareReport
snapshot_path(snapshot: SessionSnapshot, path: str) -> str
snapshot_same_location(snapshot: SessionSnapshot, a: str, b: str) -> bool
```

Add `SnapshotChanged(Exception)` in `snapshot.py`. It means capture observed
changing inputs and cannot publish a consistent replacement. It is an expected
inline error, with the message “Files changed while scanning. Press r to retry.”
It does not set the internal-error exit flag. Never automatically spin retries.

Implement `capture_session()` in this order:

1. The launcher has already applied sandbox and validated cwd. Verify that the
   supplied home matches `paths.home()` before starting. Load registry once;
   call `live_discovery(cwd=cwd, registry=registry, cancelled=cancelled)`.
   Use the resulting normalized index home/cwd in the snapshot.
2. Capture settings and lock bytes/status through one guarded reader. Distinguish
   `FileNotFoundError` (`missing`) from other OSError (`unreadable`). Invalid UTF-8
   remains bytes, allowing each existing decoder to apply its normal policy.
   Derive all agents' disabled sets using the pure decoder.
3. For each discovered canonical copy with a non-None content hash, collect all
   hashable files using `iter_files()` or its standalone filename. Read complete
   bytes and calculate file hashes from those bytes. The aggregate hash must
   equal `entry.content_hash`. A read failure for a previously hashable copy is
   `SnapshotChanged`; a stably unreadable copy with no hash remains an empty tuple.
4. Where a parse has readable source bytes, parse the captured document using
   its original `parse.source_path`; compare both `to_dict()` **and `body`** with
   discovery's result. Dataclass equality alone misses frontmatter differences.
   `SKILL.md`/`skill.md` selection and standalone source naming remain unchanged.
   A stable undecodable document retains its captured unreadable parse result.
5. Build scan and doctor from the live index with the loaded registry. Capture
   display strings and link equality for the path set in §21.2. This deliberately
   pays for doctor once at startup; opening Doctor later simply uses stored data.
6. Validate before publication: perform a second `live_discovery()` with the
   same registry. Compare ordered entries,
   canonical metadata, hits, entrypoint paths, names, parse dictionaries/bodies,
   hashes, variant labels and unreadable roots. Rebuild scan/doctor and the path
   display/link decisions against this validation index and compare results.
   Finally reread configs and compare bytes/status with the captured inputs.
   Any difference raises `SnapshotChanged`. Do not publish either partial pass.
7. Check cancellation and that effective home still agrees. Copy/freeze owned
   containers and return one complete `SessionSnapshot`. Do not set current UI
   state here. The UI publishes it only if its generation is still the newest.

This validation detects observable changes; it is not a filesystem transaction.
An external change that happens and is completely undone between checks may be
unobservable. Do not advertise stronger atomicity. Include both discovery
passes, byte capture and doctor validation in both the P3 probe (approximated
where necessary) and the Step 1 implementation benchmark (§9.2). If this
is too slow on the synthetic gate, report measurements before changing the
locked consistency behaviour. Memory exhaustion is an unexpected worker error;
do not silently cap inputs or create temporary files to work around it.

Browsing service rules:

- `entry_for_path()` matches `canonical_key(entry)` and raises `KeyError` if
  absent. It does not resolve a path or discover a newly added skill.
- `snapshot_why()` validates agent against the captured registry, translates
  the selected entry through `lookup_name_for_entry()` and calls `resolve_skill`
  with frozen index, registry and that agent's captured overrides.
- `snapshot_diff()` uses the entry's **directory grouping name (`entry.name`)**
  with captured index/registry/files. It preserves CLI grouping even when Why
  uses a different frontmatter name.
- `snapshot_compare()` validates both ids and rejects identical ids before
  calling `run_compare(index=..., registry=...)` with the snapshot's captured
  controls, legacy disabled-name fallback and display paths. Compare uses each
  agent's effective resolution: disabled/invalid sides are unavailable, a
  disabled contender does not mask an active winner, and ambiguous or
  coexisting results are omitted with notes instead of selecting a copy.
- Scan and Doctor use `snapshot.scan` and `snapshot.doctor`. Agents uses
  `snapshot.registry`. JSON serializes these same report objects using the
  existing CLI encoder/options, not a fresh live command.
- `snapshot_path()` is a map lookup with literal-string fallback.
  `snapshot_same_location()` checks equal strings or the captured pair set.
  Neither calls `Path.resolve`, `paths.display`, `paths.home` or `same_location`.

### 21.5 Presentation interfaces

Re-export `STATE_STYLE`, `STATE_MARK` and `SCOPE_LABEL` from `presentation/state.py`
with their current keys/values. Add the following in `presentation/text.py`:

```text
HeadingParts (frozen, slots)
    mark: str
    style: str
    path: str
    variant: str
    scope: str
    parse_status: str
    status: str

NoticeParts (frozen, slots)
    label: str
    style: str
    body: str

range_text(start: int, count: int) -> str
unified_text(file: DiffFile) -> str
unreadable_reason(copy: DiffCopy) -> str
copy_heading(
    copy: DiffCopy, *, baseline_exists: bool, display_path: str
) -> HeadingParts
no_differences_message(report: DiffReport) -> NoticeParts
needs_listing(report: DiffReport) -> bool
```

Move the existing range/unified/reason/listing algorithms unchanged. Heading
parts retain the current marker/style/status branches, variant text (including
its leading space), scope and parse status. Notice parts retain current wording,
with a separate `label` such as `Not compared:` and body including the following
space. `copy_heading()` takes an already displayed path; no filesystem dependency
belongs in these helpers. Literal user strings may contain brackets; the package
must not add escaping or formatting tags to them.

`render.py` uses `paths.display()` for its live CLI path and joins/escapes parts
into the current Rich output. The TUI passes `snapshot_path()` results, uses
markup-disabled widgets, and applies the parts' styles separately. Retaining
small private Rich adapter functions in `render.py` is allowed; duplicated
status/wording logic is not. Re-export these public helpers through
`presentation/__init__.py`. No Rich/Textual/Console imports in this package.

### 21.6 Concrete acceptance tests

All fixtures use `tmp_path` and paths.py-based sandbox/home isolation. Construct
expected reports **before** banning reads or modifying fixtures. Use synthetic
skills and settings only. Do not inspect installed skills in the developer's home.

| Test / location | Setup and required assertion |
| --- | --- |
| `test_non_object_settings_are_ignored` in existing resolver tests | Parametrize `[]`, `null`, a string and a number. Resolution completes with the normal empty-override result; valid object overrides still work. |
| `test_non_utf8_lock_reports_invalid_json` in system/doctor tests | Write invalid UTF-8 lock bytes in fake home. Reader returns `ERR_NOT_JSON`; doctor produces its existing invalid-lock warning. |
| `test_hash_bytes_matches_streaming` in `test_snapshot_inputs.py` | Compare helper and live hash for LF, CRLF crossing the 64 KiB boundary, lone CR, BOM, valid UTF-8 with NUL, invalid UTF-8 and a >1 MiB file changed near the end. |
| `test_captured_directory_matches_live_hash` in the same file | Nested files and renamed files; `.git`, `.DS_Store`, `._*` exclusions; input order shuffled; directory aggregate equals live hash. Standalone file hash is not a directory aggregate. |
| `test_byte_parser_matches_live_parser` in the same file | Valid, malformed, missing description, lowercase document, standalone file, BOM, lone CR and undecodable bytes. Compare `to_dict()` plus body, preserving source-path identity. |
| `test_selected_entry_uses_agent_identity` in resolver tests | `folder-key/SKILL.md` declares `name: declared-key`; directory/frontmatter/either agents find the selected installation using the helper. Include absent parse/name and invalid metadata with a usable declared name. |
| `test_explicit_empty_inputs_never_fall_back` in engine tests | Supplied empty override set remains enabled despite a live disabled setting. Captured empty file tuple remains empty; missing copy key raises. Patch live settings/file collection to raise if invoked. Frozen-index calls missing required captured arguments raise. |
| `test_snapshot_reports_match_live_reports` in `test_session_snapshot.py` | Before external changes, compare scan, every selected-name/agent Why, Diff, Doctor and all valid compare pairs against current builders using identical index/registry/settings. Assert report dictionaries and existing CLI JSON serialization match. |
| `test_first_visits_do_not_read_files` in the same file | Capture; edit/delete/add skills, change settings/lock and retarget a shortcut. On **first** visits to Why/Diff/Compare/Doctor/Agents/JSON, reports and displayed paths remain equal to the original expected data. |
| `test_navigation_has_no_filesystem_fallback` in the same file | After capture, patch live discovery, registry loading, settings loading, diff collection, `paths.home/display/same_location`, filesystem read/walk/stat/resolve/link probes to raise. Call every browsing service and shared presentation helper; no call reaches a patched boundary. Scope patches to navigation so pytest can still read its own files. |
| `test_refresh_sees_changed_inputs` in the same file | A second successful capture after the above changes shows the new inventory, settings, diff and doctor findings together. Original snapshot remains unchanged. |
| `test_change_during_capture_is_rejected` in the same file | Deterministic monkeypatch hooks change file bytes, config bytes, file membership or a symlink between capture phases. Each causes `SnapshotChanged`; no candidate is returned. Do not use sleep races. |
| `test_cancelled_capture_does_not_publish` in the same file | A controlled predicate becomes true during hashing/byte capture/validation. `CaptureCancelled` propagates; no partial snapshot escapes. |
| `test_snapshot_owns_its_containers` in the same file | Mutate original discovery lists and nested parse frontmatter after capture. Snapshot data is unchanged; its mapping tables reject assignment. |
| `test_capture_never_writes_target` in the same file | Compare fake-home files' bytes, modes and symlink targets before/after capture and navigation, not just the filename list. |
| `test_plain_parts_preserve_literal_text` in `test_presentation.py` | Names/paths containing `[red]`, closing tags and backslashes survive literally in parts; binary payloads never become printable content. Rich snapshots remain byte-identical. Textual rendering is checked later in Step 4/5. |

The first two regressions must fail on the pre-fix implementation. New gate
tests must be mutation-tested: temporarily break the empty-input check, captured
diff branch, identity translation, capture validation and no-live-read boundary,
one at a time; each corresponding test must fail. Restore each change before
the next mutation. Record the mutations and results; surviving mutations block
the gate. Never alter expected snapshots/goldens to make this contract pass.

### 21.7 Refresh and report handoff contract for Steps 2–3

Keep report caching and worker control in the UI, outside `SessionSnapshot`.
A **generation** identifies a published capture; a **request id** identifies one
attempt to fill a particular view. Workers receive an owned snapshot/reference
and immutable arguments. The UI owns these fields:

```text
current: SessionSnapshot | None
next_generation: int                    # starts at 1; never reused
pending_generation: int | None
next_request_id: int                    # starts at 1; never reused
active_requests: dict[ViewName, ViewRequest]
cache: dict[tuple[int, ViewName, tuple[str, ...]], ReportValue]
selected_key: str | None                # discovery.canonical_key
failed: bool                           # unexpected accepted error occurred
closed: bool

ViewName = Literal["why", "diff", "compare"]
ReportValue = ResolutionReport | DiffReport | CompareReport
ViewRequest (frozen, slots)
    generation: int
    request_id: int
    view: ViewName
    arguments: tuple[str, ...]
```

Why arguments are `(selected_key, agent_id)`; Diff arguments are `(selected_key,)`;
Compare arguments are `(agent_a, agent_b)` in selected order. Scan/Doctor/Agents
need no background report request because capture already supplies their data.
The Home agent filter uses the Why service and this same cache contract.

1. Refresh allocates a generation and its own `threading.Event`. Superseding
   refresh/quit sets the old event. Capture receives `event.is_set`; it must not
   read widget state from its worker thread. Old snapshot remains available.
2. Accept a capture result only while open and when its generation equals
   `pending_generation` and the returned snapshot's generation. On the UI thread,
   swap current, clear report cache/requests, and preserve selected key if it
   still exists; otherwise choose the first row, or None for an empty catalog.
3. A view request allocates an id and records generation/view/arguments together.
   Use cache only for that full key. Accept a result/error only if current
   generation and the active request all match. Changing arguments or leaving
   the view invalidates the prior request. Ignore stale results **and errors**.
4. An expected `SnapshotChanged` refresh error keeps current and displays its
   retry message. Cancellation is quiet. An accepted unexpected error keeps the
   previous usable data, sets `failed=True`, and exposes an in-memory error panel
   with optional traceback details. No terminal print or logfile.
5. Quit marks closed, sets all worker events, invalidates pending requests and
   returns `3` if failed, otherwise `0`. Callbacks after close are ignored.
   Do not wait for an entire scan to finish before leaving the interface.

Implement these transitions in a small UI controller module without Textual
imports (`tui/session.py`), then connect worker completion through Textual messages or
`call_from_thread()` on the UI thread. Use `exit_on_error=False`; the controller,
not Textual's default worker crash handling, owns the error path.

Required deterministic tests: complete refresh 3 before refresh 2; report request
2 before request 1; change selection/agent during work; leave and return to a
view; quit before completion; fail a newest refresh with and without an existing
snapshot; ignore a superseded worker's exception. Verify one atomic publication,
no stale cache entry/update, and exact 0/3 exit behaviour. Use controlled events,
not timing assumptions. Headless Textual integration tests then prove the worker
adapter obeys those transitions and controlled slow-scan quit is prompt.

## 22. Assignments for the implementer

Dispatch **one row at a time**, with this document and AGENTS.md as context.
Finish its tests and full repository gate, then review its diff before dispatching
the next row. A row's allowed scope includes its named files and corresponding
tests only. If source differs from this contract or a required check fails,
report the concrete discrepancy; do not silently redesign behaviour or proceed
to screens. This is a sequence of supervised assignments, not a promise that
an arbitrary model can safely implement the whole project in one prompt.

| Assignment | Allowed scope / concrete deliverable | Review gate |
| --- | --- | --- |
| P1 — settings robustness | `core/resolver.py`, existing resolver tests. Fix non-object settings crash only. | New failing-before/passing-after shape tests; valid settings behaviour unchanged. |
| P2 — lock decoding | `core/system.py`, existing system/doctor tests. Invalid UTF-8 follows `ERR_NOT_JSON` path. | Regression proves doctor warning; existing doctor goldens unchanged. |
| P3 — cost and capture-scope review | Temporary synthetic-fixture probe plus reproducible harness/results under `docs/`; §9.2. No production snapshot/UI code. | Measure full capture and selective retention before C1. Retain §21 or review a complete scope revision before continuing. |
| C1 — bytes and identity | `core/hasher.py`, `parser.py`, `resolver.py`, `test_snapshot_inputs.py`, relevant existing tests. Implement pure helpers, identity helper and settings decoder from §21.3. | Hash/parser parity and identity cases in §21.6; no snapshot/TUI code yet. |
| C2 — explicit captured engine inputs | `core/snapshot_models.py`, `resolver.py`, `diff.py`, `compare.py`, `doctor.py`, engine tests. Implement data types and signatures. | Live default parity; empty inputs never fall back; frozen calls reject missing inputs. |
| C3 — capture and cancellation | `core/snapshot.py`, `cancellation.py`, `discovery.py`, `system.py`, `hasher.py`, `test_session_snapshot.py`. Implement §21.4 and cancellation propagation. | First-visit freeze, no-live-read tests, capture consistency, refresh, ownership, read-only and cancellation all pass. |
| C4 — presentation extraction | `presentation/`, `render.py`, `test_presentation.py`. Implement §21.5 without Rich in shared code. | All 17 existing snapshots unchanged; literal text checks; dependency direction clean. |
| C5 — Step 0 audit | Relevant tests and a factual Step 0 walkthrough under `docs/`; correction to this plan only if a reviewed source mismatch requires it. No new feature code. | Run mutation checks from §21.6; report files/API/read boundaries and all four gates. Step 0 is complete only after review. |
| U1 — optional install | Step 1 files: `pyproject.toml`, `uv.lock`, `cli.py`, CI and packaging/CLI tests; Phase 5 record read first. | Both installation lanes, exact fallback exits, CLI output parity and mutation-tested launch gate. |
| U2 — worker controller and skeleton | `tui/`, CLI launch adapter and TUI tests; Steps 2 and §21.7. Placeholder screen only. | Controller races/errors/quit, read-only guard mutations, strict mypy, headless launch. |
| U3 — Home | Home widgets/tests and measured benchmark; Step 3. Reuse C3 capture and U2 controller. | Canonical selection, filters, empty state, complete refresh and actual 600-skill widget responsiveness. |
| U4 — Why | Why screen/tests; Step 4. Call snapshot service and shared parts. | Agent identity mapping, evidence display and literal markup rendering. |
| U5 — Diff and JSON | Diff/JSON screens/tests; Step 5. No new engine algorithms. | Existing binary/truncation rules and same-input CLI JSON equality on every implemented screen. |
| U6 — Agents and Compare | Picker/screens/tests; Step 6. | Captured registry definitions, fewer than two registry definitions, known-but-undetected choices, same/unknown/missing choice errors, exact JSON and frozen comparison. |
| U7 — Doctor | Doctor screen/tests; Step 7. Use stored report. | Severity/message parity; in-app jump and unmatched paths; no live doctor rerun. |
| U8 — polish | Step 8 help/keymap/error/empty states and user docs. | Complete headless browsing flow, full gate with TUI coverage, measured limitations recorded. |
| U9 — release preparation | Step 9 version/lock/release checklist and built-wheel smoke tests. | Follow DEVELOPMENT release rules; passing preparation does not itself authorize publishing. |

U2–U9 define scope and acceptance conditions, not complete screen designs.
Before dispatching each one, review its concrete implementation plan and named
tests against the completed earlier rows. Expand only that assignment's details;
the outline is not permission to invent new product behaviour.
U6 implementation and local checks are recorded under
`docs/validation/u6/implementation/`; final parent technical verification is under
`docs/validation/u6/coordinator/verification.md`. U8 implementation and local
checks are recorded under `docs/validation/u8/implementation/`; coordinator
verification and both independent final reviews passed on 5 November 2026
(`docs/validation/u8/coordinator/review-receipt.json`). U9's frozen plan is
`docs/plans/2026-11-05-tui-u9-release-preparation.md`; its implementation and
artifact evidence are under `docs/validation/u9/implementation/` (first wave)
and `docs/validation/u9/coordinator/precommit/` (rebuilt waves; see the
supersession note), which
record the released 0.2.0 candidate and the checks the coordinator completed
before publication.

After **each row**, run `pytest --cov=skill_lens`, `mypy`, `ruff check .` and
`ruff format --check .` using the repository environment. State what changed,
why, test results and remaining blockers. Do not mark later rows complete,
regenerate pinned output without reviewing the difference, publish a release,
or create a commit unless the current assignment authorizes it. The maintainer
or supervising reviewer verifies each row before handing over the next one.
