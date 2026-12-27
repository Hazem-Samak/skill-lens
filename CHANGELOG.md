# Changelog

All notable changes to Skill Lens are recorded here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

Every **released** entry below was verified against the repository gate:
`pytest --cov=skill_lens`, `mypy`, `ruff check .` and `ruff format --check .`
all clean. Earlier unreleased work (including Stage H) records local-only
verification. The later CI repair was verified on all nine GitHub jobs; the
dated evidence below distinguishes those results from the historical records.

---

## [Unreleased]

Nothing yet; future changes will be listed here before a release is prepared.

## [0.4.0] — 2026-12-27

Skill Lens 0.4.0 adds Windows support, Gemini CLI and Kiro IDE for 12 known
agents, two commands (`matrix` and `changes`), standalone HTML reports,
side-by-side diff, scan filters, all-word and fuzzy search, plain-language
overviews, expanded Doctor checks, Home scope and health filters, and a
report-copy fallback.

### Added

- **Home scope and health filters (issue #43).** The full-screen Home list now
  cycles captured scopes with `s` through All scopes, User (Global), Project,
  System and Plugin while keeping the table's existing Global wording, and
  toggles Problems only with `p`. Problems uses the structured parse status and
  captured health condition to include malformed, missing-description,
  unreadable and broken rows without treating a healthy shadowed copy as broken.
  All four filters (text, agent, scope and Problems only) intersect strictly in
  memory over the captured snapshot, without rediscovery, disk reads or new
  resolution work; rows newly revealed by scope or health changes show
  `not loaded` and wait for deliberate selection, opening or agent/text filter
  work (late accepted or rejected results never start them). The filter strip shows
  active Agent, Scope and Health badges, stacks above the table independent of
  the table layout whenever the badges would leave fewer than 24 usable input
  cells (counting input padding and one reserved scrollbar cell across every
  width threshold), and compacts or wraps badges rather than clipping them.
  Breakpoint layout rebuilds restore the selected cursor immediately, so a
  resize keeps selection and never releases deferred rows. The legend shows
  visible and total counts, and an empty result
  names the active restrictions and `Esc` as the reset. Filtering preserves a
  visible selection or selects a visible row or clears the preview and actions;
  successful refreshes retain valid filters and fall back to All agents when an
  agent vanished, failed refreshes retain rows and filters, and Doctor jumps
  reveal hidden targets by clearing all filters. `Esc` leaves unfiltered raw
  JSON first, then clears every filter and restores table focus; key hints, Help
  and `FULL_SCREEN_TUI.md` document the new keys.
- **Useful fallback for the report copy key (issue #23).** In the full-screen
  interface, `R` still sends the original Markdown report when it is at or under
  the 75,000-byte terminal clipboard limit. Above the limit it now renders only
  the report metadata table and the complete Doctor findings section with the
  existing escaping and home-path display, including the no-findings case; if
  that compact payload also exceeds the limit, it sends nothing. Reports are
  never split or truncated, one published model is assembled, and at most one
  OSC 52 sequence is sent through the existing clipboard API. Notices state
  what was sent or refused with the full size, limit, fallback size where
  relevant, and `skill-lens report --output <file>` without claiming terminal
  receipt; notifications use up to 95% of terminal width so those complete
  notices stay visible on small, short terminals. Blocked terminals keep
  precedence and no-snapshot behavior stays clear. The `y` copy key and CLI
  exports are unchanged; Help, key bars and `FULL_SCREEN_TUI.md` describe the
  fallback.
- **Advisory scan facts and installer record checks (issue #15).** Every scan
  row now includes sorted `runnable_files` (common script extensions plus
  meaningful POSIX execute bits, using the existing inventory exclusions and
  never executing or following extra links) and bounded `declarations`
  (`license`, `compatibility`, `metadata`, `allowed-tools`, null when absent)
  in scan and nested report JSON. Doctor adds informational `runnable_files`
  and `declarations` findings and checks valid version 3 installer records from
  `~/.agents/.skill-lock.json` against the shared library using the pinned
  installer naming, placement and folder-hash algorithm, kept separate from
  Skill Lens's own content hash. Confirmed edits and missing recorded skills
  are warnings, unrecorded shared copies are informational, and malformed,
  colliding, copy-only, unsupported or inconclusive cases are explicitly
  unverified. Git tree IDs are compared only where exact equivalence can be
  established; source URLs and `skillPath` values are never printed or opened.
  Direct shared-library aliases are matched, copy-only checks require the
  installed global folder name (ignoring frontmatter and symlink target names),
  support hashing streams in bounded chunks without blocking on FIFOs, and
  Windows junction metadata is checked before descent so hashing never follows
  links outside a skill or cycles and reports uncertain metadata as unverified.
  40-digit Git tree IDs skip folder hashing. Snapshot capture forwards its
  cancellation predicate into installer hashing. Existing
  missing/unreadable/bad-JSON lockfile behavior is retained, while an explicit
  iterative guard rejects JSON nested more than 64 containers deep before
  decoding (including on Python versions whose decoder accepts it), and decoder
  recursion or integer limits produce clean invalid-JSON diagnostics instead of
  crashing.
- **`why` across reaching agents (issue #41).** `skill-lens why <skill>` no
  longer requires `--agent`: one shared discovery walk, candidate lookup and
  registry resolve the skill through the existing resolver for every agent
  whose own roots genuinely reach it, honoring controls, lookup names, aliases,
  disabled, malformed and ambiguous candidates and omitting agents whose only
  candidates are unsearched. Reports are ordered by agent ID and each is
  identical to the explicit `--agent` invocation; JSON returns a frozen
  `skill_name`/`cwd`/`reports` envelope, text reuses the existing detailed
  blocks, and a missing skill exits zero with a clear message or an empty
  `reports` array. Configuration controls are read only for agents that reach
  the skill, so malformed or unresolvable Codex config for an unrelated agent
  cannot break the command; a reached Codex agent keeps the existing
  malformed-config and unresolvable-path diagnostics. Claude and OpenCode
  settings JSON/JSONC nested more than 64 containers deep (root counted) are
  rejected as malformed before decoding on every Python version, while brackets
  in comments and strings do not count. Explicit `--agent` output, errors and
  sandbox behavior are unchanged.
- **All-word and fuzzy search (issue #17).** `skill-lens search` now requires
  every whitespace-separated query word within one field (name alias,
  description or body) in any order, keeping case-folded substring matching and
  existing phrase hits. `--phrase` preserves the exact legacy whole-phrase
  behavior and JSON keys; `--fuzzy` allows one insertion, deletion,
  substitution or adjacent swap per word against complete word tokens, marks
  approximate text hits `(fuzzy)` and adds optional `matched_words`/`fuzzy`
  metadata in new modes only. Ranking stays name, description, body; within a
  field exact matches beat approximate ones, then the shortest covering span
  with stable scan ties. Single-word legacy behavior, snippets, ordering,
  payload refusal and the 256 MiB limit are preserved, the Home slash filter is
  unchanged, and `--phrase` with `--fuzzy` exits `2` before discovery. Matching
  is streaming and chunked without edit matrices or full position arrays;
  measurements are recorded in the plan and the CLI specification documents
  the modes.
- **Plain-language scan and Doctor overviews (issue #25).** Ordinary text
  output for `scan` and `doctor` now begins with at most two short sentences
  from pure presentation helpers over the existing `ScanSummary` and
  `DoctorReport`: `Found 3 skill copies across 2 agents.`, singular and zero
  forms, a `Showing ... for the active filters.` form for filtered scans, a
  second unreadable-root sentence that avoids implying complete access, a
  reachable-but-undetected form when shared aliases show copies without a
  detected agent, and Doctor error/warning counts with informational notes
  (clean runs say `No problems found.`). JSON output, other commands, suggestions, wrapping,
  exit thresholds and the rest of the rendered output after the prefix are
  unchanged. The full-screen Home title reuses the same captured-inventory
  scan summary, distinct from filter counts, with automatic refresh on a new
  capture and narrow-terminal wrapping; scan/Doctor snapshots change only by
  the two-line summary prefix.
- **Changes against a saved report (issue #13).** `skill-lens changes --against
  <saved-report.json> [--sandbox <dir>] [--cwd <dir>] [--json]` validates the
  saved Skill Lens report before any discovery walk, computes the current
  report once, and lists added, removed, changed, newly broken, fixed and agent
  coverage changes in fixed order. Moves are removed plus added; incomplete
  observations and missing hashes are reported separately as unverified rather
  than as edits. Doctor findings compare by code, rule, path and severity,
  ignoring volatile prose and order while respecting duplicates and keeping
  informational changes distinct from damage. Incomplete search roots in either
  report keep affected rows, coverage and finding deltas unverified, using
  symlink-and-agent alias evidence when an entrypoint lies outside the
  incomplete root, while preserving unrelated deltas; report metadata and agent
  names are sanitized for text output. Version, platform and home differences warn before results
  and in JSON. Older reports without new scan fields and reports with or
  without compare are accepted; invalid input, including nonstandard JSON
  constants and decoder limits, exits `2` with clean stderr and no partial
  output. The command always exits `0` when the comparison ran and has no
  `--fail-on`.
- **Doctor hygiene checks (issue #18).** Doctor adds seven deterministic checks
  with stable codes, unique `doctor_`-prefixed rule IDs and nullable suggestions:
  informational `name_folder_mismatch` (canonical target folder vs declared
  header name, explaining reaching agents' identity rules from the registry and
  excluding standalone files/alias folders) and `name_format_invalid` (Agent
  Skills 1–64 character NFKC lowercase alphanumeric/hyphen rule, no leading,
  trailing or doubled hyphens; malformed headers skipped); warning
  `description_too_long` (more than 1,024 characters, not bytes); informational
  `never_wins` (positive evidence that every reachable lookup is shadowed; one
  winning, coexisting, disabled, ambiguous, invalid or unknown alternative
  prevents it); informational `uneven_farm` (participating link farms into the
  same shared library, skipping nonparticipants, folder aliases, direct shared
  discovery and incomplete observations); warning `broken_reference` (clear
  Markdown links/definitions or quoted relative paths with extensions compared
  against the complete captured inventory, rejecting schemes, absolute paths,
  traversal, escapes, ignored subtrees, symlinks, junctions and incomplete
  reads, with platform case and fragment/duplicate handling and no live path
  probes); and informational `identical_clones` (distinct canonical
  installations with different names and equal complete nonempty hashes,
  excluding aliases, same-name copies and missing hashes). Findings keep fixed
  severity/code/path/detail order and informational checks never trip warning
  or error thresholds. Existing findings and goldens are unchanged; new golden
  scenarios and snapshots cover the checks, and budget suggested-action output
  adds a safely escaped presentation-only longest-counted-descriptions line
  outside serialized findings.
- **Documented context budgets (issue #19).** A dated, sourced budget table in
  `core/budgets.py` records verified units, overflow behavior and exclusions:
  Codex keeps its exact existing approximate 8,000-character fallback warning
  (model-dependent limit and description shortening documented); Claude Code
  gets one documented `claude_context_budget` warning only when a positive
  fixed `SLASH_COMMAND_TOOL_CHAR_BUDGET` override is captured at the input
  boundary, with eligible listed descriptions under real controls, per-entry
  caps (`skillListingMaxDescChars`, default 1,536), exclusions for manual-only,
  disabled, name-only/user-only and duplicate entries, conservative treatment
  of unset/invalid/uncertain settings, longest contributors in the suggestion,
  and wording that never claims which skills disappeared. Antigravity's shared
  token pool and Qoder's unspecified prompt budget are explicitly excluded from
  numeric checks, as are DSH, Grok, Oh My Pi, OpenCode, Pi and Windsurf where
  no actionable character threshold was found. Snapshot capture preserves the
  captured setting and contributors without rereading files; Claude and
  OpenCode settings JSONC nested more than 64 containers deep (root counted)
  are rejected as malformed before decoding on every Python version, while
  brackets in comments and strings do not count. Report JSON keys and existing
  Codex output stay unchanged.
- **Agent matrix (issue #14).** `skill-lens matrix [--agent <id>]...
  [--only-diverged] [--json]` shows every scan copy in scan order against
  detected agents in registry order, or unique explicit columns. Each cell
  carries every distinct resolution state with its lookup name, `rule_id` and
  evidence, marks unreachable cells as `not reachable`, and never borrows a
  different copy's headline. `--only-diverged` needs at least two reachable
  agents with unequal state sets. The matrix defers entry building until all
  listings finish and shares reads of actual discovered documents, including
  embedded skill documents and qualified standalone files cached before parent
  hashing in either discovery order, while support Markdown stays streamed and
  unparsed. Cached and uncached standalone qualification skip incidental
  Markdown with YAML date/recursion/overflow errors, discard failed cache
  entries, preserve cancellation, and keep valid standalone and malformed
  declared documents. It reuses one inventory listing, caches controls and
  resolutions, and folds into a readable block layout on narrow terminals. Unknown agents exit `2` before any folder walk; there is no
  `--fail-on`.
- **Side-by-side diff view (issue #24).** `skill-lens diff --side-by-side`
  renders the same `DiffReport` as two columns with the baseline on the left and
  the other copy on the right, pairing deletion/insertion runs inside hunks
  while preserving context, blank lines, source and missing-newline markers,
  headers, notes, binary/truncation notices and file lists. Markers keep changes
  clear without colour; controls, markup, tabs, wide/combining characters and
  long lines are escaped and wrapped inside their cells without losing text.
  Below 100 available columns one notice is printed and unified output is used;
  zero/one/identical copies, default unified output, `--json` (which ignores
  the flag), the copy action, baseline choice and truncation limits are
  unchanged. The full-screen Diff screen adds an `s` toggle listed in Help and
  the key bar, re-evaluated on resize using available content width without
  requesting or recomputing the report, and inert in raw JSON mode.
- **Standalone HTML report (issue #21).** `skill-lens report --format html`
  renders one self-contained, script-free HTML page from the same frozen
  `ReportModel` and home-collapsed paths as Markdown, with matching section
  order, values, empty cases and optional compare. It uses semantic headings,
  captioned tables, wrapping paths, native expanded-by-default `<details>`
  sections, text severity labels plus accessible colour, and inline CSS that
  follows light/dark `prefers-color-scheme`. Every dynamic value including
  names, paths, evidence, suggestions and compare data is HTML-escaped; no
  external assets or active user links are emitted. stdout and a new `--output`
  file contain identical UTF-8 bytes with one trailing newline, existing-file
  rules and races are unchanged, `--json` still wins over both formats while
  unknown formats remain usage errors, and the TUI `R` export remains Markdown.
- **Evidence-backed registry additions: Gemini CLI and Kiro IDE (issue #20).**
  `skill-lens agents`, `scan`, `why`, `compare`, `search`, `matrix`, `doctor`
  and `report` now know `gemini` and `kiro`. Gemini CLI follows vendor-stated
  precedence (workspace over user; `.agents/skills` alias over `.gemini/skills`
  within a tier), requires frontmatter name/description, reads
  case-insensitive `skills.disabled` unions and `skills.enabled=false` from
  user/workspace settings, and never reports Gemini as detected from a generic
  shared `.agents/skills` directory alone. Kiro IDE models the default agent's
  workspace and global `.kiro/skills` roots with workspace precedence, excludes
  the CLI-only `.agents/skills` alias and custom-agent assumptions, and rejects
  a declared name that does not match its folder or breaks Kiro's lowercase,
  length or hyphen format rules. Gemini name sanitization is modeled for lookup
  and disabled matching; root `SKILL.md` is documented as an unsupported static
  limit, and deeply nested Gemini settings are malformed before decoding on
  every Python version. Both use the cwd-only `workspace_root` boundary without
  upward walking, preserve existing agents' reach/precedence/detection, and
  record vendor sources, dates and static discovery limits in registry comments
  and specification §3.
- **Model namespaced coexistence for Oh My Pi (issue #42).** `omp` now uses the
  documented `namespace` coexistence policy: a unique highest-ranked eligible
  copy is `ACTIVE` with `winning_entry` and keeps the bare name, while lower
  eligible variants are `COEXISTS` with `qualified_namespace` and a plain
  explanation of the `<namespace>/<name>` pattern. Only equally ranked top
  contenders tied for the bare name are `AMBIGUOUS` and explain the missing
  admission-order evidence without claiming the policy is undocumented; lower
  differing variants remain `COEXISTS`. Notes distinguish upstream deduplication
  of identical documents and repeated paths from differing variants. Resolution,
  frozen snapshots, search states and compare's conservative handling agree;
  other agents, search output and the TUI limit are unchanged.
- **Search payload limit control (issue #40).** `skill-lens search` accepts
  `--max-payload-bytes <bytes>` with the shared 256 MiB default. `0` disables
  the limit, and a negative value exits `2` before sandbox setup or any
  discovery walk. A payload refusal now tells the user how to raise or disable
  the limit with the flag. Existing payload accounting, search results, JSON
  shape and the TUI limit are unchanged.
- **Filter `skill-lens scan` by agent and scope (issue #39).** `scan` now
  accepts repeatable `--agent <id>` and `--scope <scope>` filters: repeats
  within a flag are combined, and both flags together narrow the inventory
  further. Filtered text and JSON report only matching rows, with summary
  counts, detected agents and symlink totals reflecting what is visible.
  Invalid filter values exit `2` before discovery, and `--fail-on` evaluates
  only the filtered report; unfiltered output is unchanged.
- **Native Windows support.** Skill Lens now supports Windows; Windows 10 and
  11 are the target. CI runs the tests on `windows-latest` with Python
  3.11–3.14, and the change was checked by hand on Windows 11 with Python
  3.13.
  - The home folder is `%USERPROFILE%` (then `HOME`). A leading `~` in
    `--cwd` and `--sandbox` means the same folder.
  - Paths under home are shown as `~/a/b` with forward slashes, as on
    macOS/Linux. JSON keeps full native paths.
  - A folder **junction** counts as a link everywhere a symlink does: farms,
    broken links, loops, Doctor findings, and `is_symlink` in JSON. A
    junction inside a skill folder is not followed, the same as a folder
    symlink.
  - Codex's system skills are read from `%ProgramData%\OpenAI\Codex\skills`
    (live scans only, never under `--sandbox`). Codex `[[skills.config]]`
    paths match on Windows whatever the slash direction or letter case.
  - A Codex `config.toml` saved with a UTF-8 byte-order mark is read as UTF-8
    on every platform instead of being reported malformed; on macOS and Linux
    this is the only behaviour change.
  - Piped and redirected output is UTF-8 with LF line ends and the same
    rounded tables as macOS/Linux. Output sent to `NUL` no longer crashes.
    The bare command and `tui` no longer open the full-screen interface when
    their streams go to `NUL`.
  - The README has a short "Windows notes" section.

### Fixed

- **Sanitize CLI text output.** Terminal text reports for `scan`, `why`,
  `diff`, `doctor`, `compare`, `agents` and `search` now show C0/DEL/C1
  control characters (including ANSI and OSC escape sequences) in skill
  names, descriptions, paths and diff bodies as `?`, so untrusted skill text
  cannot inject terminal escapes. Literal emoji shortcodes such as `:100:`
  and `:rocket:` stay verbatim instead of being rewritten into emoji
  characters. JSON, report exports, exit codes and read-only behavior are
  unchanged.
- **Preserve emoji shortcodes in JSON and errors.** Commands using `--json`
  now keep text such as `:100:` and `:rocket:` intact on terminals and in
  pipes. Tabs and non-ASCII characters retain their usual JSON escapes.
  Skill Lens also preserves shortcodes in names and paths quoted in errors.
  Ordinary text reports, JSON fields, exit codes and read-only behavior
  are unchanged.

[0.4.0]: https://github.com/Hazem-Samak/skill-lens/releases/tag/v0.4.0

## [0.3.0] — 2026-12-01

Find skills by their text, export a diagnostic report, and get suggested next
steps from Doctor. The optional full-screen interface adds clipboard copy and
searches skill text from Home.

### Added

- **`skill-lens doctor --suggest` (issue #5).** Doctor can now print one
  advisory hint under each finding whose own evidence supports a safe next
  step: fill in a missing `description` field, save a skill document that is
  not valid UTF-8 as UTF-8, or shorten Codex-reachable skill descriptions to
  the reported character budget. Errors and warnings without a verified fix
  show `Suggestion: Manual inspection needed.`; a null informational finding
  adds no line. Every finding in `doctor --json`, and in the report's nested
  `doctor` payload, carries a nullable `suggestion` whether or not the flag is
  passed, and `--suggest` leaves `--json` output byte-identical. Default text
  output, exit codes, the `report` Markdown columns and the read-only
  guarantee are unchanged: suggestions are printed advice, never a command and
  never a repair. The TUI Doctor detail pane shows the captured hint, or
  `(none)` when there is none, alongside the other report fields. No new
  dependency; no new finding type.
- **`skill-lens search <words>` (issue #7).** Finds skills by name (folder
  name or frontmatter `name`), description and `SKILL.md` body text,
  case-insensitively, ranked name > description > body, with a one-line
  excerpt per result, its scope (plugin skills included and labelled), and
  `--agent <id>` to keep only that agent's skills. The selected agent's state
  follows the alias the query matched (so it agrees with `why`), and mixed
  alias states are reported explicitly; without `--agent` each result lists
  every reachable agent and lookup name with its state. `--json` emits the new
  `SearchReport` shape. Search applies the same 256 MiB skill-payload limit as
  TUI capture and refuses an oversized inventory, before reading an oversized
  skill document, with exit `2` and no partial output. Zero results exit `0`;
  an empty query or unknown agent exits `2` before any filesystem walk.
  Read-only; no skill file is read again (it reuses the discovery pass); no new
  dependency.
- **TUI Home filter searches text too.** The `/` filter now also matches
  a skill's frontmatter `name` and its `SKILL.md` body, without holding a
  second copy of the bodies. Row order and every other Home behaviour are
  unchanged.
- **TUI clipboard copy (`y`).** In the optional `[tui]` extra, pressing `y`
  copies the focused content as plain text through the terminal's OSC 52
  clipboard sequence: the selected canonical skill path on Home, the resolution
  explanation on Why, the unified diff on Diff, the selected finding on Doctor,
  or the raw JSON document in any JSON view. The confirmation is best effort:
  the terminal may ignore OSC 52, and tmux and GNU screen are blocked with a
  clear notice. No new dependency; no file, process or network write.

- **Combined diagnostic report (`skill-lens report`).** One shareable document
  combining the detected agents, the known-agent precedence catalog, the
  canonical-library summary, the per-agent skill inventory, every doctor
  finding and an optional pairwise compare section — Markdown by default or one
  combined canonical JSON document with `--json`. `--output <file>` writes
  exactly the stdout bytes to one explicitly requested new file (the only write
  Skill Lens ever performs); an existing file, a directory or a missing parent
  is refused. The TUI `R` key copies the captured session's Markdown report
  through the existing OSC 52 clipboard path, without re-running discovery and
  without the Compare screen's selected pair. No new dependency; no change to
  any existing command, JSON shape or exit code.

[0.3.0]: https://github.com/Hazem-Samak/skill-lens/releases/tag/v0.3.0

---

## [0.2.1] — 2026-11-15

A TUI visual-polish release. No line-oriented command, flag, JSON shape or exit
code changed; all changes are presentation-only inside the optional `[tui]`
extra.

### Changed

- **Brand theme and visual hierarchy.** The TUI now registers a dedicated
  `skill-lens` theme with a semantic state palette, giving the browser a
  consistent identity instead of inheriting Textual defaults. Panes have
  clearer hierarchy and readable spacing.
- **Organised key bar and centred title.** The footer key bar is grouped by
  function, the screen title is centred, and tables have more room. Every key
  the current screen answers to is named in the bar, and the bar wraps on
  narrow terminals instead of clipping.
- **Compare results render as a readable table.** One table row per skill
  (`Skill`, `Relation`, `Path A`, `Path B`) instead of a stacked four-line
  block. Column widths follow the terminal width; long names and paths are
  middle-truncated, and terminals too narrow for four columns fall back to
  full-path rows. The table lays out on first display. `J` still shows the
  exact JSON report.
- **Development Status classifier** updated from Pre-Alpha to Beta.

[0.2.1]: https://github.com/Hazem-Samak/skill-lens/releases/tag/v0.2.1

---

## [0.2.0] — 2026-11-05

**Published 2026-11-05.** `skill-lens-cli` 0.2.0 is live on PyPI with the
optional `[tui]` extra and tagged `v0.2.0`. Publication followed the plan's
order: frozen plan → implementation → coordinator verification → two
independent final reviews (findings fixed and re-verified) → release wording
finalized → clean-export rebuild and full requalification → hosted CI green on
the release commit → upload → tag. Nothing about the six line-oriented
commands changed; the TUI is additive and opt-in.

Verified before upload (commands, hashes and logs under
[`docs/validation/u9/implementation/`](docs/validation/u9/implementation/)
for the first wave and
[`docs/validation/u9/coordinator/precommit/`](docs/validation/u9/coordinator/precommit/)
for the rebuilt waves — the supersession note names the live archive hashes
of the shipped 0.2.0):

- the four source gates (`pytest --cov=skill_lens`, `mypy`, `ruff check .`,
  `ruff format --check .`) on macOS / Python 3.11.16 / Textual 8.2.8;
- a wheel and a source archive built from a clean export of the reviewed sources,
  with recorded SHA-256 hashes and `twine check` metadata PASS;
- three fresh installations outside the checkout — a base install without
  Textual (CLI lifecycle fallback checks), plus `textual==8.2.8` and
  unconstrained-latest TUI installs that each ran the 14 installed selections
  (461 tests, zero skips), including the 17 CLI snapshots and 16 JSON goldens;
- an automated terminal smoke run of the installed candidate at 100×30 and 60×24.

Before publication the owner visually approved the running interface, and the
hosted CI matrix ran green on the release commit; receipts in
`docs/validation/u9/coordinator/`. Earlier green runs (including U8's packaging
job and this branch's baseline gates) proved their own commits, not this
release.

### Added

- **Optional full-screen TUI (major surface change).** `skill-lens` can now be
  opened once and navigated: Home, Why, Diff, Agents, Compare and Doctor screens,
  a raw JSON mode of every view, and a read-only Help overlay. It is *optional*,
  additive, strictly read-only and presentation-only — it reads the same frozen
  models the `--json` output is built from — and it ships as the opt-in `[tui]`
  extra over `textual>=8.2.8`, so the base install gains no new runtime
  dependency. All existing commands, flags, JSON shapes and exit codes are
  unchanged, and the line-oriented CLI remains the primary interface. Launch
  rules: bare `skill-lens` opens the TUI only when Textual is installed and both
  stdin and stdout are interactive; `--plain`, a non-interactive stream or a
  missing extra prints help instead and exits `0` — the install tip appears only
  when both streams are interactive and the extra is missing — and explicit
  `skill-lens tui` without the extra exits `2`. Screens stay on one captured
  session until a successful refresh; the default capture budget is 256 MiB
  (`--max-snapshot-bytes`, `0` disables it); a normal quit exits `0` and an
  accepted unexpected internal fault makes quit exit `3`. This overturns the v1
  "no full-screen TUI" rule for 0.2. Design: [`FULL_SCREEN_TUI.md`](./FULL_SCREEN_TUI.md).
  Implementation record: C1–C5 (byte/hash helpers, captured engine inputs,
  capture and cancellation, presentation extraction, Step 0 audit) and U1–U8 are
  complete. U5 (Diff and raw JSON) final local gate evidence recorded 1192
  passed, 1 skipped, 90.15% combined coverage — see
  [U5 acceptance](docs/validation/u5/acceptance.md). U6 and U7 carry local
  implementer evidence plus passing parent verification
  (`docs/validation/u6/coordinator/verification.md`,
  `docs/validation/u7/coordinator/verification.md`). U8's coordinator
  verification and both independent final reviews passed on 5 November 2026
  (`docs/validation/u8/coordinator/`). U9 prepared this candidate; its evidence
  is under [`docs/validation/u9/implementation/`](docs/validation/u9/implementation/)
  (first wave) and `docs/validation/u9/coordinator/precommit/` (rebuilt
  candidate; see the supersession note).

- **Help overlay, contextual keymap and empty-state polish (U8).** The
  TUI now has one read-only Help modal over Home, Why, Diff, Agents,
  Compare and Doctor, including raw JSON, initial-loading and no-session states.
  `?` opens it outside the Home filter input; the app-level priority `F1` toggles
  it even while typing. The body is scrollable, keeps the Close button visible,
  and names the keys that actually work for the current screen, mode and focus.
  It shows live session status, distinguishes an initial scan from a refresh with
  retained data, and keeps literal in-memory fault details visible. Opening Help
  starts no capture, report computation or filesystem discovery; covered Home,
  Why, Diff and Compare work is suspended through the existing exact-owner
  tokens and reconciled once on reveal. Diff and Compare gain bounded suspend and
  resume hooks; Agents and Doctor guard covered selection and deferred focus.
  Home's filter now explains that `Esc` clears a no-match filter. The README,
  DEVELOPMENT, specification, TUI design and this changelog describe the tested
  behavior; the six line-oriented commands remain primary. Local implementer
  evidence, mutation results and gates are under
  `docs/validation/u8/implementation/`. Coordinator technical verification passed
  and both independent final reviews passed with no blockers (ledger under
  `docs/validation/u8/coordinator/`); this is not a 0.2 release claim.

- **Why resolution screen (U4).** The TUI now provides a dedicated
  Why resolution screen accessible by pressing Enter on a focused Home skill row.
  Shows candidate collapsibles in resolution order, active agent switching strip,
  lookup details, and honest loading/refreshed states. See the
  [U4 walkthrough](docs/TUI_U4_WALKTHROUGH.md) and
  [local technical acceptance](docs/validation/u4/acceptance.md). Human visual
  approval and 0.2 publishing remain separate and are not claimed here.

- **Home browsing screen (U3).** The TUI now shows a skill table,
  scrollable metadata preview, text and agent filters, and optional per-agent
  resolution states. Selection, refresh and late worker results preserve the
  frozen session contract; browsing stays read-only. Local checks, a synthetic
  600-skill benchmark and six mutation checks were independently reviewed.
  See the [U3 walkthrough](docs/TUI_U3_WALKTHROUGH.md) and
  [acceptance record](docs/validation/u3/acceptance.md). Human visual approval
  and 0.2 publishing are separate; neither is claimed here.

- **Bounded TUI snapshot capture (R01).** The TUI now refuses to open a home
  whose captured skill payload exceeds a byte budget, instead of reading an
  unbounded amount of file content into memory. The total is measured before the
  capture phase reads any file and is enforced again against the bytes actually
  read, so a file that grows after the measurement cannot carry the capture past
  the limit. Only skill payload counts; captured configuration and
  lockfile bytes are accounted separately. The default budget is 256 MiB —
  headroom over the largest measured fixture (a 64 MiB payload whose transient
  refresh peak measured ~152 MiB). `skill-lens tui --max-snapshot-bytes <bytes>`
  overrides it and `0` disables the limit; a negative value is a usage error, and
  bare invocation uses the same default. A refusal is an expected condition: it
  keeps the previously published generation, leaves a normal quit at exit `0`,
  and never suggests a retry that cannot help. An accepted internal fault clears
  a standing refusal, so a fault is never masked by it. The line-oriented
  commands are unaffected by this policy and remain the fallback for any size. No
  temporary files, no disk cache and no truncation; a tree that cannot be read
  still raises `IncompleteTreeError`. Discovery parses each skill source document
  before the measurement, so that read is a recorded residual rather than a
  bounded one; see `FULL_SCREEN_TUI.md` §9.3. This supersedes the "no resource
  policy is approved or implemented" note in the Stage H section above. Policy:
  [`FULL_SCREEN_TUI.md`](./FULL_SCREEN_TUI.md) §9.3; plan:
  [`docs/plans/2026-10-16-snapshot-capture-budget.md`](./docs/plans/2026-10-16-snapshot-capture-budget.md).

### Fixed

- **Installed-lane receipts under-reported their test counts.** pytest appends an
  elapsed parenthetical to its summary line; the packaging harness's pattern did
  not allow for it, so a lane that really ran 451 tests was receipted as
  `test_count: 0`, and nothing failed. The pattern now accepts both forms, an
  unparsable summary raises instead of silently defaulting to zero, a lane with no
  passed tests is rejected, and the receipt records the summary line and duration.
  Each new guard is mutation-tested.

- **TUI Home could stay empty after its initial scan.** If the first capture
  finished before the Home screen finished mounting, the ready snapshot was
  published while the screen still treated itself as unmounted, and no later
  event repopulated the table. The post-mount update now runs after the screen
  has finished mounting. A regression test covers the early-completion ordering.

- **Codex configuration symlink loops on Python 3.13 and later.** Resolve
  existing configuration paths strictly before allowing missing paths. A
  circular shortcut is reported as unsupported instead of silently surviving
  non-strict path resolution. Missing paths retain their existing behavior.

- **Linux cancellation coverage.** Isolated the cancellation case that needs a
  case-insensitive filesystem and skip only that case when unavailable. The
  remaining capture-cancellation phases still run on Linux and macOS.

- **TUI quit checks and packaging diagnostics.** Two blocked-worker tests allow
  the screen to finish mounting before sending `q`, avoiding the observed
  Python 3.13 hang while retaining their quit watchdogs. Installed-wheel TUI
  checks now have a 300-second limit and include partial output on timeout.
  The repaired packaging job completed in 98 seconds. Diagnosis and limits:
  [overnight CI record](docs/validation/overnight/2026-10-24/ci/diagnosis.md).

- **The install instructions did not work on a stock Mac.** `pip install
  skill-lens-cli` was the only documented route, and it fails on a new Mac two
  different ways: Apple's built-in `python3` is 3.9, below the declared
  `requires-python = ">=3.11"`, so pip reports *"No matching distribution
  found"* — which reads as "this package does not exist" and sends the reader
  hunting for a publishing mistake. Installing into Homebrew's Python instead is
  refused by PEP 668 with `externally-managed-environment`. The install section
  now leads with `uv tool install` / `pipx install`, which carry their own
  interpreter, and explains both error messages in plain English, including the
  `python3 --version` check and a warning against `--break-system-packages`.
  Both routes were verified against real installs, and the README was rendered
  through PyPI's own `readme_renderer` to confirm the new `<details>` block and
  its page anchor survive there.

### Documentation and process records

Recorded because they are repo-visible work on this branch. They are
documentation and measurement changes only; none of them ships inside the wheel.

#### Workflow documentation

- Corrected T3 Nightly model readback, delegated worktree isolation, and launch
  request IDs against the installed API. Shared policy now routes explicitly to
  T3, Herdr, BB, and Rex without leaking one host's permission or lifecycle rules
  into another.
- Repaired Herdr status fields, parent report addresses, blocked-answer handling,
  existing-worker display, and per-terminal cleanup. Added native BB and Rex
  adapters covering explicit checkout selection, complete evidence, waits,
  messaging, optional workflow capabilities, and ownership-safe cleanup.

#### Development documentation and resource measurements (Stage H)

These are documentation and measurement repairs only — no product, test, CI,
dependency, snapshot or golden changes. Local verification and independent
review are recorded in the [Stage H acceptance record](docs/validation/assessment-repairs/h/acceptance.md).

- **README/DEVELOPMENT status reconciliation.** Published 0.1.1 (six CLI
  commands, no TUI extra) vs current development (six CLI commands plus C1–C5
  and U1–U2 TUI entrypoint/controller/skeleton; U3–U9 future work). Dated gate
  numbers linked instead of stale counters; historical measurements preserved.
- **FULL_SCREEN_TUI.md status header.** Reflects C1–C5 + U1–U2 as complete
  development work and U3–U9 as future work; operative contract and historical
  metrics preserved.
- **AGENTS.md architecture map/pointers.** Read-before-changing pointers updated
  to reference Stage H validation evidence.
- **Resource-risk measurement.** Byte-heavy capture/refresh benchmarks on
  synthetic fixtures (8 skills × 2 MiB, 8 × 8 MiB, one larger aggregate file,
  3 repeats each) with tracemalloc traced heap, retention and preservation
  reporting. See
  [`docs/validation/assessment-repairs/h/resource-risk.md`](./docs/validation/assessment-repairs/h/resource-risk.md)
  and [`benchmark_capture.py`](./docs/validation/assessment-repairs/h/benchmark_capture.py).
  No resource policy is approved or implemented; the snapshot remains
  unbounded by bytes.

[0.2.0]: https://github.com/Hazem-Samak/skill-lens/releases/tag/v0.2.0

---

## [0.1.1] — 2026-10-01

A documentation and packaging fix. No behaviour changed: no command, exit code or
output differs from 0.1.0.

### Fixed

- **Eleven dead links on the PyPI project page.** PyPI renders `README.md` as the
  project description but does not resolve relative links, so every
  `[LICENSE](./LICENSE)`-style target pointed at pypi.org and 404'd. All README
  links are now absolute URLs to this repository, and
  `test_readme_has_no_relative_links` fails if a relative one is reintroduced.
  (An HTTP-status check cannot catch this class of bug: PyPI answers *every*
  unknown path with the same page, so the dead links report `200`.)

### Changed

- **The README is now user-facing.** The six-phase build diary and the release
  checklist moved to [`DEVELOPMENT.md`](./DEVELOPMENT.md), which the README links
  to. Someone arriving from PyPI now sees what the tool is, how to install it and
  how to use it, without the maintainer notes in between.

[0.1.1]: https://github.com/Hazem-Samak/skill-lens/releases/tag/v0.1.1

## [0.1.0] — 2026-10-01

First release. A local, strictly read-only diagnostics and resolution engine for AI
agent skills (`SKILL.md`), shipped as the `skill-lens` command.

> **Published to PyPI on 2026-10-01** as `skill-lens-cli` 0.1.0, and tagged
> `v0.1.0`. Phase 6 (below) is part of what `0.1.0` contains rather than a change
> after it. Publishing remains deliberately manual — see
> [`PHASE5_WALKTHROUGH.md`](./docs/archive/PHASE5_WALKTHROUGH.md).

### Added

- **Exit-code contract.** `skill-lens doctor` and `skill-lens scan` can now gate
  a pipeline. `0` means the command ran with nothing over the threshold, `1`
  means findings reached it, `2` means the command could not run (bad usage,
  unknown agent), and `3` is reserved for an unexpected internal fault.
- **`--fail-on {never,error,warning,info}`** on `doctor` and `scan`. The default
  is `never`, so every `0.1.0` exit status is unchanged. The report is always
  printed before a non-zero exit, so a gate never hides its own evidence.
- **Registry evidence invariant.** No agent may claim `documented` or
  `empirical` evidence without a citable `source` URL, and no root may claim
  `documented` evidence without one. Previously this was a convention with
  nothing enforcing it.
- **A self-audit check in `doctor`** that reports agents whose precedence had to
  be inferred, so the tool states its own limits instead of only the user's.
  Informational severity; silent with the registry as shipped.

### Fixed

- **`dsh` was missing both user-level skill roots.** Its registry entry knew only
  the two project roots and a plugin root, so Skill Lens could not see
  `~/.dsh/skills` or `~/.agents/skills` — where a real dsh user's skills actually
  live. Both are now declared, in the order the vendor documentation specifies.
- **`omp`'s managed-skills folder was ranked above the folders that should win.**
  The vendor documents the `omp-managed` provider at priority 5 of 9, always
  deferring to an authored skill; the registry ranked it at 70, claiming the
  opposite.
- **dsh's documented rank direction is inverted relative to Skill Lens.** The
  upstream numbers are now translated rather than copied, with the translation
  recorded in the registry file and asserted by a test.

### Changed

- `dsh` and `omp` are no longer entirely `inferred`. Both now cite primary
  vendor documentation, taking the registry to 10 of 10 agents with a source.
- `omp` deliberately keeps `coexist_policy = "ambiguous"` even though its
  collision behaviour is now documented. Neither `shadow` nor `merge` can
  express namespaced coexistence, and both would emit a false statement;
  under-claiming is the correct direction of error. See the walkthrough.
- Dropped the legacy `License :: OSI Approved :: MIT License` classifier. The
  SPDX `license = "MIT"` expression is authoritative under PEP 639, and shipping
  both left the metadata self-contradictory. `twine check` still passes.

### Verification hardening (post-Phase 6)

The release gate now checks two properties it previously only asserted in prose.

- **Strict type checking.** `mypy --strict` runs over `skill_lens/` in CI, with
  `types-PyYAML` supplying the one missing stub. The `py.typed` marker and the
  `Typing :: Typed` classifier already shipped; a strict checker is what makes
  that promise verifiable rather than decorative. It surfaced exactly two
  findings, both fixed: an unparameterised `dict` in the registry loader, and a
  presentation-layer import that reached through `core.resolver` for a model it
  should have taken from `models.resolution`.
- **A coverage gate.** `pytest --cov=skill_lens` now fails below 90% branch
  coverage; the suite currently measures **93%**. The threshold lives in
  `[tool.coverage.report]` and the type-check scope in `[tool.mypy]`, so CI
  enforces exactly what a local run does.
- **Drift guards for both.** Five assertions in `tests/test_phase5_gate.py` pin
  the dev-dependency list, the mypy scope, the coverage threshold, and that CI
  actually invokes both. Each was mutation-tested: breaking the declaration
  produces exactly one failure.

### Known limitations

- Namespaced coexistence — a losing variant that survives under
  `<namespace>/<name>` — is not modelled. `omp` under-claims as a result.
- `--fail-on info` fails on essentially any machine, because `doctor` reports
  normal setups as informational notes. Use `error` or `warning` for a gate.

### Also in this release (Phases 0–5)

The engine itself:
- **`scan`** — inventory of every skill visible to an agent, grouped by canonical
  library versus entrypoint, with status labels (`ACTIVE`, `COEXISTS`, `SHADOWED`,
  `DISABLED`, `INVALID`, `AMBIGUOUS`, `UNREADABLE`, `UNSEARCHED`).
- **`why <skill> --agent <agent>`** — explains, axis by axis, why a given agent
  resolves a given skill to the copy it picked. Every reason carries a stable
  `rule_id` and an evidence level.
- **`diff`** — unified diff between every copy of one skill, with truncation that
  is honest about what it dropped.
- **`agents`** — the agent registry table: collision policy, evidence kind, and
  how many roots each agent declares.
- **`doctor`** — hygiene checks: broken symlinks, unreadable (TCC-blocked)
  directories, malformed frontmatter, and the Codex context-budget check.
- **`compare --agent A --agent B`** — pairwise capability comparison between two
  agents, including the skills only one of them can see.
- **Three-axis resolver** — agent, location rank, and variant identity resolved
  independently, then reconciled.
- **Agent registry** — 10 agent definitions as TOML with per-rule provenance
  (`documented`, `empirical`, `inferred`). Rules without evidence are reported as
  `ambiguous` or `unverified` rather than guessed.
- **`--json` on every command** — stable, sorted-key, machine-readable output. The
  presentation layer is strictly downstream of the data.
- **Golden fixtures** — 16 hand-written scenarios pinning behaviour (the spec's 12
  core scenarios plus the Phase 3 and Phase 4 additions), plus 17 plain-text
  render snapshots.
- **Packaging** — `skill-lens` console script, `py.typed` marker, tracked
  `uv.lock`, and a CI job that asserts the wheel carries all 10 registry files.

### Fixed (engine, Phases 0–5)

- A symlink cycle no longer crashes `scan` or `doctor` on Python 3.11–3.12,
  where `Path.resolve()` raises `RuntimeError` rather than `OSError`.
- A permission-blocked directory is now reported as `unreadable` on Python
  3.11–3.13 instead of crashing discovery — those versions re-raise
  `PermissionError` from `is_file()`/`is_dir()` where 3.14 returns `False`.
- CLI test assertions strip ANSI escapes, so they no longer depend on whether
  the host terminal happens to be colourised.

### Known limitations (engine, Phases 0–5)

- macOS and Linux only. Windows is out of scope for v1.
- Live discovery is advisory. Where an agent's real precedence behaviour is not
  documented, Skill Lens says `inferred` or `unverified` instead of guessing.
  *(Closed for the two agents that were uncited in Phase 6; all 10 agents now
  cite a primary source.)*

[0.1.0]: https://github.com/Hazem-Samak/skill-lens/releases/tag/v0.1.0
