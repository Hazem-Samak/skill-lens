# Skill Lens — Definitive Product Specification & Implementation Blueprint

> **"Your AI skills, in one place. And why each one is there."**

**Technical Positioning:** A local diagnostics and resolution engine for AI agent capabilities (`SKILL.md` and file-based skills).  
**Primary Interface:** Line-oriented Python CLI with `Rich` terminal formatting. From **0.2**, an additive, optional full-screen TUI (Textual) may be layered on top as a browsing surface; the line-oriented CLI remains the primary interface. Bare `skill-lens` opens the TUI when Textual is installed and both stdin and stdout (terminal input and output) are interactive; `--plain`, either stream being non-interactive, or missing Textual prints help instead.<br>
**Supported Platforms:** macOS, Linux and Windows (Windows 10 and 11 are the target; CI runs `windows-latest`; checked by hand on Windows 11 with Python 3.13). On Windows the home folder is `%USERPROFILE%`, and a folder junction counts as a link.<br>
**Target Audience:** Multi-agent developers using AI coding assistants (Codex, Claude Code, Antigravity, OpenCode, Pi, Grok, Qoder, Windsurf, OMP, DSH).  
**Execution Strategy:** Built for AI-assisted development — Modular, Provenance-Tagged, Golden Fixture-Driven, Zero Systems Overhead.

---

## 1. Executive Summary & The Empirical Truth

As developers adopt multiple AI coding agents, their machines accumulate skill capabilities. On modern developer workstations, skills are not isolated silos—they form **symlink farms**.

On the reference machine, live inspection reveals the real topology:
* **1 Canonical Skill Library:** `~/.agents/skills` (83 skills).
* **8 Active Consumer Symlink Roots:** 526 entrypoints mapped into `~/.claude/skills`, `~/.pi/agent/skills`, `~/.grok/skills`, `~/.qoder/skills`, `~/.codeium/windsurf/skills`, `~/.commandcode/skills`, `~/.gemini/config/skills`, and `~/.pi/skills`.
* **Bundled & System Skills:** `~/.codex/skills/.system` (5 system skills), `~/.gemini/antigravity/builtin/skills`, `~/.grok/bundled/skills`.
* **Plugin Skills:** Over 600 dynamically downloaded plugin skills (e.g., in `~/.codex/.tmp/plugins`).

Developers face three core problems:
1. **Capability Blindness:** "What skills exist on my machine, which are user-authored vs bundled vs plugin, and which agents can access them?"
2. **Precedence & Collision Confusion:** "Why is Claude running an outdated global skill, while Codex warns that context is full?"
3. **Symlink Farm & Variant Divergence:** "Is this skill an identical symlink to my shared library, or did someone edit a local copy in this project?"

**Skill Lens** is the `which`, `brew doctor`, and capability inspector for AI agent skills. It discovers, fingerprints, and explains agent skill resolution using 100% local, offline, deterministic logic grounded in empirical agent behavior.

---

## 2. Core Mental Model & The 3-Axis Resolver

Skill Lens models capability execution dynamically:

```text
       Skill Identifier (Directory Name or Frontmatter Name)
                               ↓
   Physical Installation (Folder with SKILL.md or standalone .md file)
                               ↓
    Runtime Resolution   (Computed for: Agent + Working Directory + Settings)
                               ↓
                          Target Agent
```

### The 3-Axis Resolution Model
Underneath the UI, Skill Lens evaluates every discovered skill installation along three independent axes, deriving a deterministic headline state:

```text
Parse Status   (valid | malformed_yaml | missing_description | unreadable)
      ×
Visibility     (active_root | unsearched_root | outside_walk_boundary | disabled)
      ×
Collision      (winning_entry | suppressed_shadow | coexisting_merged | qualified_namespace | ambiguous_tie | unverified_policy)
```

### Derived Headline Output States (`skill-lens why`)
1. **`[ACTIVE]`**: The eligible winning copy for this name under the agent's precedence rules.
2. **`[SHADOWED]`**: Valid copy in a searched path, but suppressed because a higher-priority location outranked it (e.g., Claude personal over project, or Antigravity project over global).
3. **`[COEXISTS]`**: Multiple copies share a name and both are actively available:
   - **Qualified / Namespaced:** The agent distinguishes them by path or plugin prefix (e.g. Claude `apps/web:deploy` or `/plugin:skill`).
   - **Merged:** Discovered across roots with no documented winner; both remain accessible in selectors.
4. **`[DISABLED]`**: Discovered in an active path, but explicitly turned off by agent configuration (e.g. Claude `skillOverrides`, Antigravity `/skills disable`, or Codex `skills.config enabled=false`). If disable state is not persisted in readable config, Skill Lens reports `unknown`.
5. **`[UNSEARCHED]`**: Exists on disk, but this specific agent's search rules never look in that location.
6. **`[INVALID]`**: Discovered in a searched path, but rejected by parser rules (malformed YAML, missing required description, or unknown frontmatter keys where strictly validated).
7. **`[AMBIGUOUS]`**: Two copies tie in rank or the agent's collision policy is undocumented.

---

## 3. Provenance-Tagged Agent Discovery Matrix

*Every root and precedence rule carries an explicit evidence tag (`documented`, `empirical`, or `inferred`) with source URLs and verification dates.*

| Agent | Global Roots | Project Roots | Collision Policy | Identity Source | Walk Boundary | Evidence / Status |
|---|---|---|---|---|---|---|
| **OpenAI Codex** | `~/.codex/skills`, `~/.agents/skills`, `/etc/codex/skills` (Windows: `%ProgramData%\OpenAI\Codex\skills`) | `.agents/skills` (ancestor walk) | **Unverified / Merged** (Both listed; 8,000 char budget warning) | Frontmatter `name` | `project_root_markers` (fallback `.git`) | `empirical` + `documented` (`developers.openai.com/codex/skills`) |
| **Claude Code** | `~/.claude/skills` (Personal), Enterprise managed | `.claude/skills` | **Personal > Project** (Personal wins `/cmd`; nested qualify as `dir:cmd`) | **Directory Name** (frontmatter `name` is display label) | Git worktree root | `documented` (`code.claude.com/docs/en/skills.md`) |
| **Antigravity CLI** | `~/.gemini/config/skills/`, `builtin/skills/` | `.agents/skills`, `.agent/skills` (legacy) | **Shadow** (Project > User > Builtin; supports standalone `.md`) | Hybrid | Git repository root | `empirical` (25 live skills) + `documented` |
| **Pi Agent (`pi`)** | `~/.pi/agent/skills` (live 83-link farm), `~/.pi/skills` | `.pi/skills`, `.agents/skills` | **Shadow** (Project `.pi` > Project `.agents` > Global) | Directory Name | Git repository root | `empirical` (83 symlinks verified) |
| **Grok CLI** | `~/.grok/skills` (live 83-link farm), `bundled/skills` | `.agents/skills` | **Shadow** (Project > Global) | Frontmatter `name` | Git repository root | `empirical` (83 symlinks + 28 bundled) |
| **Qoder CLI** | `~/.qoder/skills` (live 83-link farm) | `.qoder/skills`, `.agents/skills` | **Shadow** (Project > Global) | Frontmatter `name` | Git repository root | `empirical` (83 symlinks verified) |
| **Windsurf** | `~/.codeium/windsurf/skills` (live 83-link farm) | `.windsurf/skills`, `.agents/skills` | **Shadow** (Project > Global) | Hybrid | Git repository root | `empirical` (83 symlinks verified) |
| **OpenCode** | `~/.config/opencode/skills/`, `~/.agents/skills` | `.opencode/skills`, `.agents/skills` | **Ambiguous** on duplicate; searches upward | Frontmatter `name` | Git worktree root | `empirical` (1 native skill verified) |
| **Oh My Pi (`omp`)** | `~/.agents/skills`, `~/.omp/agent/` (managed, lowest priority) | `.omp/skills`, `.agents/skills` | **Namespace:** the highest-precedence differing variant keeps the bare name; lower differing variants are `COEXISTS` under namespaced names of the form `<namespace>/<name>` (`qualified_namespace`); equally ranked top contenders tied for the bare name are `AMBIGUOUS` because admission order cannot be inferred, while lower differing variants remain `COEXISTS`; identical documents and repeated paths are deduplicated upstream | Frontmatter `name` | Git repository root | `documented` ([vendor skills guide](https://github.com/can1357/oh-my-pi/blob/main/docs/skills.md#collision-and-duplicate-handling)) |
| **DSH** | `~/.dsh/skills`, `~/.agents/skills`, `~/.dsh/profiles` (plugin traversal) | `.dsh/skills`, `.agents/skills` | **Shadow** (Project `.dsh` > Project `.agents` > User `.dsh` > User `.agents`) | Directory Name | Git repository root | Native roots/policy `documented` ([vendor skills guide](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/subsystems/skills.md)); plugin traversal remains `inferred` |
| **Gemini CLI (`gemini`)** | `~/.gemini/skills`; `~/.agents/skills` alias (alias wins within user tier) | cwd workspace only: `.gemini/skills`; `.agents/skills` alias (alias wins; workspace wins over user) | **Shadow** (Workspace > User; `.agents/skills` before `.gemini/skills` within a tier) | Frontmatter `name` (required, with `description`; loader sanitization replaces `: \\ / < > * ? " \|` with `-` for lookup and disabled matching) | `workspace_root` (effective cwd only; no upward walk, home is not a workspace) | `documented` ([vendor skills](https://geminicli.com/docs/cli/skills/), [configuration](https://geminicli.com/docs/reference/configuration/), and Gemini CLI `skillManager.ts`/`skillLoader.ts`/`settings.ts` checked 2026-12-21/22). `skills.disabled` is a case-insensitive name list unioned across user/workspace settings; `skills.enabled=false` disables all (workspace overrides user); settings JSONC accepts comments but rejects trailing commas and JSON nested more than 64 containers deep is malformed by an iterative guard before decoding. `.agents/skills` hits are reachable but never detect Gemini alone. Workspace-trust gate, built-in/extension skills, system/admin settings, `GEMINI_CLI_SYSTEM_SETTINGS_PATH`, and a root `SKILL.md` directly inside a skills directory (only `*/SKILL.md` directories are modeled) are not modeled |
| **Kiro IDE (`kiro`)** | `~/.kiro/skills` | cwd workspace only: `.kiro/skills` (workspace wins over global) | **Shadow** (Workspace > Global) | Hybrid; frontmatter `name` must equal folder name and be 1-64 lowercase ASCII letters, digits or hyphens with no leading/trailing/double hyphen (mismatch/missing uses `kiro_name_directory_mismatch`, format uses `kiro_name_format_invalid`; both INVALID) | `workspace_root` (effective cwd only; no upward walk, home is not a workspace) | `documented` ([vendor skills](https://kiro.dev/docs/skills/) and linked [Agent Skills name rules](https://agentskills.io/specification) checked 2026-12-21/22). Default IDE agent only: CLI-only `.agents/skills` alias, custom-agent `skill://` profiles, cloud/Power/MCP skills and permissions capability rules are excluded from static discovery; no documented per-skill disable list exists. Workspace-trust gate is assumed trusted |

**Detection limits.** `scan` derives `detected_agents` from visible row hits. Gemini's `.agents/skills` roots are generic shared aliases: those hits keep Gemini reachability on rows but do not add Gemini to `detected_agents` by themselves (so a shared-only home keeps the pre-existing detected-agent list, and neither new agent is claimed without a native root). Kiro has no shared-alias roots. Generic `.agents/skills` discovery for the earlier agents is preserved unchanged.

---

## 4. Filesystem, Symlinks, & Fingerprinting Rules

### Symlinks: Entrypoint vs. Canonical Target
On modern developer setups, agents share a canonical library via symlinks (e.g. `~/.pi/agent/skills/* -> ~/.agents/skills/*`).
* **Precedence & Collision:** Evaluated against the **entrypoint path** (a project symlink `./.agents/skills/deploy` wins project precedence even if pointing to a global file).
* **Inventory & Identity:** Evaluated against the **canonical target path** (an 83-link symlink farm is reported as **1 canonical library with N active agent entrypoints**, never 249 duplicate installations).
* **Cycle & Exhaustion Guard:** Traversal tracks visited `(st_dev, st_ino)` tuples. Cycles and broken symlinks are flagged as `[INVALID]` dangling links without crashing or hanging.

### Streaming Content Fingerprint (SHA-256)
* Sorted relative file paths with forward slashes `/`.
* **Text normalization:** Text files decoded as UTF-8 with `\r\n` normalized to `\n`.
* **Binaries:** Hashed raw without alteration.
* **Streamed full-file hashing:** Hashes the entire file in chunks to eliminate false prefix collisions (no 1 MiB truncation).
* **Exclusions:** Excludes `.git/`, `.DS_Store`, AppleDouble `._*`.

### Scopes: User vs. System vs. Plugin
* **`scope: user`**: Skills authored or symlinked in global agent directories.
* **`scope: project`**: Skills located in workspace repositories.
* **`scope: system`**: Skills bundled into CLI runtimes (e.g. `~/.codex/skills/.system`). Hidden directories (`.system/`) are treated as transparent containers, not skill names.
* **`scope: plugin`**: Skills downloaded by plugins (e.g. `~/.codex/.tmp/plugins`). These are indexed separately and not mixed into the primary user catalog count.

### macOS TCC, Windows Access Denied & Walk Resilience
* All filesystem walks catch `OSError` at the **per-directory iteration layer**.
* If a protected directory (Desktop/Documents) is denied by macOS TCC permissions, Skill Lens records that root as `unreadable` and continues scanning remaining paths.
* Windows works the same way: a folder the account may not read (an access-control deny entry), or a file another program has locked, is reported as `unreadable` (permission denied) and the scan continues.

---

## 5. Technology Stack & Architecture

- **Language:** **Python 3.11+**
- **CLI Framework:** **`Typer`**
- **Terminal UI & Output:** **`Rich`** (line-oriented tables, trees, syntax diffs. Descriptions escaped with `rich.markup.escape()`).
- **Data & Config:** Standard library **`tomllib`** + **`PyYAML`** (`yaml.safe_load`).
- **Path Isolation:** Central `skill_lens/core/paths.py` resolving `os.environ["HOME"]` at call-time (enables 100% leak-proof test monkeypatching).
- **Code Quality:** **`ruff`** + **`pytest`** (placed in `[project.optional-dependencies] dev`).

### Forbidden in v1
- ❌ **NO Full-Screen TUI / Textual:** v1 is strictly line-oriented CLI. **Amended for 0.2:** an optional, additive, read-only full-screen TUI is permitted from 0.2 as the `[tui]` extra; the line-oriented CLI stays primary. See [`FULL_SCREEN_TUI.md`](./FULL_SCREEN_TUI.md).
- ❌ **NO Write Operations:** Zero file installations, deletions, or modifications. **Amended for issue #6 (2026-11-19, owner decision):** the only file Skill Lens ever writes is the explicitly requested report output (`skill-lens report --output <file>`); every other operation remains strictly read-only.
- ❌ **NO Script Execution:** Never runs executable scripts inside skill folders.
- ❌ **NO Unbounded Crawling:** Strictly registry roots and `$HOME/.*/skills` up to depth 4.

---

## 6. CLI Command Specifications

Every existing report command supports `--json` returning structured data models.
Exit codes follow the Phase 6 contract: `0` means the command ran and no findings
reached the chosen threshold (including "nothing found" and "no differences");
`1` means findings reached the `--fail-on` threshold on `scan` or `doctor`;
`2` means a usage error or an unknown agent. `--fail-on` defaults to `never`, so
findings alone do not change the exit status. Code `3` is reserved for an
unexpected internal fault; the TUI uses it as specified in its plan.

### 1. `skill-lens scan [--agent <agent_id>]... [--scope <scope>]... [--sandbox <dir>] [--cwd <dir>] [--json] [--fail-on <level>]`
Inventories skills across detected agents, separating canonical user skills from plugins.
Ordinary text begins with at most two short plain-English sentences over the
existing `ScanSummary`: `Found 3 skill copies across 2 agents.` (with correct
singular and zero forms). When `--agent` or `--scope` is active the first
sentence starts `Showing ... for the active filters.` instead of implying the
whole home; when copies are reachable through shared aliases but no agents are
detected, it says the shown copies are reachable while no agents are detected.
When folders could not be read, a second sentence states how many folders
could not be read and that totals may be incomplete. JSON output is unchanged.
The full-screen Home header shows the same captured-inventory summary, distinct
from filter counts. `--agent` and `--scope` are repeatable filters:

- Repeating `--agent` keeps skills reachable by any selected agent (a union;
  duplicates have no extra effect). Reachable means any discovery hit for that
  agent, independent of disabled settings or resolution priority.
- Repeating `--scope` keeps skills in any selected scope (`user`, `project`,
  `system`, `plugin`); duplicates have no extra effect. Scope describes the
  whole inventory row (its displayed scope), so a copy reached from both user
  and project roots appears only under its most project-specific scope.
- Both flags together intersect: a row must match a selected agent and a
  selected scope.
- With agent selection, each retained row shows only the selected agents that
  reach it and counts their unique entrypoint paths. Entrypoint counts, link
  flags and symlink totals come from those paths (using the platform link
  check, including Windows junctions), never counting one path twice when
  several roots reach it. With scope alone, retained rows keep full metadata.
- Summary counts, `detected_agents`, `total_skills` and `symlink_entrypoints`
  are recomputed from the visible rows; `canonical_skill_count` continues to
  count only visible user rows. No matches give zero counts and empty arrays
  with the same JSON shape. Row order is preserved, and variant labels are
  computed over the full inventory before filtering, so a visible Variant B
  stays B.
- Unreadable-root warnings (including depth-limit truncation) are filtered by
  agent and by the registry root's scope (`agent.root_by_id(root_id).scope`).
  An unknown root scope cannot match a requested scope; with no scope
  selection, matching warnings are kept even when the root ID is missing.
  Warnings for selected blocked roots are kept even when those roots yield zero
  rows.
- Every supplied agent ID is validated against the loaded registry and every
  scope against `user`, `project`, `system`, `plugin` before discovery.
  Unknown, empty or malformed values exit `2` with a literal stderr diagnostic
  and emit no partial JSON.
- **Advisory facts per row.** Each scan row (and the nested `report --json`
  scan data) includes `runnable_files` and `declarations`.
  `runnable_files` is a sorted array of relative forward-slash paths from the
  existing inventory listing (`iter_files`; `.git/`, `.DS_Store` and `._*`
  remain excluded). A file counts when its suffix is one of
  `.sh`, `.py`, `.js`, `.ts`, `.rb`, `.bash`, `.zsh`, `.fish`, `.jsx`, `.mjs`,
  `.cjs`, `.tsx`, `.pl`, `.php`, `.lua`, `.ps1`, `.bat` or `.cmd`, or when on
  POSIX a regular non-script file has an execute bit. Symbolic links are
  classified by extension only (their target mode is not followed); nothing is
  executed, interpreted or judged safe. Incomplete traversal keeps its
  existing `traversal_complete`/`error_reason`/health signals and reports no
  invented inventory.
  `declarations` is an object with `license`, `compatibility`, `metadata` and
  `allowed-tools`, preserving the declared value and spelling (strings,
  booleans, numbers, lists, mappings) and `null` when absent. YAML dates and
  other unusual scalar types become their stable string form; recursive
  aliases become `<recursive YAML alias>` and pathological repeated/depth
  structures become `<declaration truncated>` so conversion is bounded.
  Reports can contain declared metadata; these values describe what the header
  says, never whether an agent enforces them or whether a skill is safe.
- The same filtered report feeds the existing renderer, JSON output,
  `scan_severities` and `--fail-on`; filtering never changes the exit-code
  policy. Existing keys and unfiltered text are preserved; JSON gains the two
  documented per-row keys.

```text
$ skill-lens scan

╭─────────────────────────── Skill Lens: Discovered Skills ───────────────────────────╮
│ Detected Agents: Codex, Claude Code, Antigravity, Pi, Grok, Qoder, Windsurf         │
│ Canonical Library: 83 skills (in ~/.agents/skills across 7 symlink farms)            │
│ Local Project Skills: 3  •  System/Bundled: 12  •  Plugin Skills: 600               │
╰─────────────────────────────────────────────────────────────────────────────────────╯

┌────────────────────┬──────────┬───────────────────────────────┬─────────────────────┐
│ Skill Name         │ Scope    │ Canonical Path                │ Active Entrypoints  │
├────────────────────┼──────────┼───────────────────────────────┼─────────────────────┤
│ agent-browser      │ Global   │ ~/.agents/skills/agent-br…    │ Claude, Pi, Grok, … │
│ supabase           │ Project  │ ./my-app/.agents/skills/su…   │ Codex, Antigravity  │
│ imagegen           │ System   │ ~/.codex/skills/.system/im…   │ Codex               │
└────────────────────┴──────────┴───────────────────────────────┴─────────────────────┘
```

### 2. `skill-lens why <skill_name> [--agent <agent_id>] [--cwd <dir>] [--json]`
Explains runtime resolution for a specific agent and directory. `--agent` is
optional: with it, text and JSON output are unchanged. Without it, `why` runs
one discovery walk, one candidate lookup and one registry load, resolves the
skill through the existing resolver for every agent whose own roots genuinely
reach it (honoring controls, lookup names, aliases, disabled, malformed and
ambiguous candidates), orders the reports by agent ID, and omits agents whose
only candidates are unsearched. Only agents with a matching searched candidate
have their configuration controls read, so malformed or unresolvable config for
an unrelated agent cannot break the command; a reached Codex agent keeps the
existing malformed-config and unresolvable-path diagnostics. Claude Code
settings and OpenCode config are decoded as JSON/JSONC after stripping comments
and trailing commas; documents nested more than 64 containers deep (the root
counts as one, checked iteratively before decoding) are treated as malformed on
every Python version, while brackets inside comments and strings do not count.
Unrelated unsearched copies never add a report.
The JSON envelope has exactly `skill_name`, `cwd` and `reports`; each report is
identical to the corresponding explicit `--agent` JSON object. Detailed text
blocks reuse the existing renderer in agent-ID order. A missing or wholly
unsearched skill exits `0` with a clear text message and an empty `reports`
array.
```text
$ skill-lens why supabase --agent claude --cwd ~/Projects/my-app

╭──────────────────────── Resolution: 'supabase' for Claude ────────────────────────╮
│ Agent:            Claude Code                                                     │
│ Working Dir:      /Users/dev/Projects/my-app                                      │
│ Collision Policy: Personal > Project (Documented)                                 │
╰───────────────────────────────────────────────────────────────────────────────────╯

● [ACTIVE] (Winning Copy)
  Path:   /Users/dev/.claude/skills/supabase
  Reason: Personal user skill takes precedence over project repository skill.
  Rule:   claude_personal_beats_project (Evidence: documented)
  Hash:   sha256:7f83b1...

○ [SHADOWED]
  Path:   /Users/dev/Projects/my-app/.claude/skills/supabase
  Reason: Suppressed by personal copy above. Different content (Variant B).
  Rule:   claude_project_skills
  Hash:   sha256:1a49c2...
```

### 3. `skill-lens agents [--json]`
Lists the known agent definitions with their collision policy, provenance evidence and
root count. Shipped in Phase 2.

### 4. `skill-lens compare --agent <agent_a> --agent <agent_b> [--cwd <dir>] [--json]`
`compare` uses the same rules and settings as `why` to identify the copy each
agent would use. It sorts the union of both agents' lookup names and resolves
each name once per agent. Depending on the agent's rules, a name can come from
frontmatter, an entrypoint alias, or both.

- **Selection.** Use the single `ACTIVE` copy's entrypoint and canonical path.
  Ignore `SHADOWED` and `UNSEARCHED` copies. If `DISABLED` or `INVALID` copies
  leave an agent with no active copy, explain the exclusion in a note.
- **Ambiguity.** If either agent reports `AMBIGUOUS` or `COEXISTS`, omit the
  name from rows and counts, even if another candidate is `ACTIVE`. A note
  names the agent, skill and state and suggests a `why` command. Keep notes
  visible even when there are no rows.

For the remaining names, classify the selected copies as follows.

| Resolved copies | Relation |
| --- | --- |
| Both active, complete and verified with equal content hashes, even at different paths | `shared` |
| Both active with verified, different content | `diverged`, with a `diff` suggestion |
| Both active but either traversal is incomplete or either hash is missing | `diverged`, with a note that equality could not be verified, even at the same canonical path |
| Only the first or second agent has an active copy | `only_a` or `only_b`, respectively |
| Neither agent has an active copy | No row |

For example, if both agents can see a project copy but one agent selects a
personal copy with different verified content, the result is `diverged`.

Snapshot comparisons use captured settings, registry and skill data without
rereading live files. Configuration errors appear once per affected agent,
without file contents or absolute home paths. The terminal and Markdown
renderers replace control characters in comparison rows and notes with `?`.
JSON preserves the original names and paths. The four relation values, JSON
fields and exit codes are unchanged.

### 5. `skill-lens diff <skill_name> [--sandbox <dir>] [--cwd <dir>] [--side-by-side] [--json]`
Unified syntax diff between the differing variants that share one name.

- **Inputs.** Built from `DiscoveryIndex` entries selected in discovery order by an
  exact, case-sensitive match on any of: the stored name, a nonempty parsed frontmatter
  name, or an entrypoint alias (the directory name, or the stem for a standalone file;
  a directory ending in `.md` keeps its suffix). Lookup is independent of agent
  controls, matches each merged copy once, keeps the actual stored paths, and does not
  follow one matched copy's other names to unrelated copies. Selected copies are
  grouped together for variant labelling by the query name rather than by stored
  inventory name. The index is already deduplicated by canonical target: one library
  reached through N symlink entrypoints is one copy, so symlinked copies of a target
  can never produce a diff. `diff` must not re-implement that grouping.
- **Comparability.** Every *readable* copy is a diff participant — including copies that
  fail frontmatter validation (malformed YAML, missing `description`), because a broken
  copy is usually the one worth inspecting. The content hash is computed as soon as the
  symlink resolves, so such a copy is still hashable and diffable. Two rules keep this
  consistent with `scan` and `why`: a copy that failed validation is **flagged as invalid
  and given no Variant letter** (only `discovery.variant_labels`'s valid set is labelled),
  and it is **never the baseline**. Copies that cannot be read at all — dangling symlinks,
  cycles, permission-denied roots — have no content and are listed with no diff.
- **Baseline.** The copy `discovery.variant_labels` labels **Variant A** (scope
  specificity via `discovery.entry_scope`, then discovery order). Every other distinct
  copy — valid or invalid — is diffed against it; an invalid copy is never itself the
  baseline. Copies past A–F are reported unlabelled, never with an invented letter.
- **File comparison.** Directory skills are compared over exactly `hasher.iter_files()`
  (the same sorted, forward-slash relative set, with `.git/`, `.DS_Store` and AppleDouble
  `._*` excluded) **and with the same normalization** as `hash_file` (UTF-8 decode,
  `\r\n` → `\n`). Two copies that differ only by line endings therefore share a content
  hash and must produce no diff — a raw byte comparison here would contradict the hash
  and repeat finding F-16. Files match by relative path, so added, removed and renamed
  files appear as such. Standalone `.md` (file) skills are compared as a single file.
- **Binary files** are reported as differing; their contents are never printed.
- **Outcomes.** Zero copies → clear message, `found: false`, exit code `0` (matching
  `why`, finding F-10). Exactly one distinct copy, or all copies identical → "no
  differences", exit code `0`. Neither is an error.
- **Truncation.** 400 changed lines per copy and 20,000 characters per report; the JSON
  carries `truncated: true` and the terminal states how much was omitted.
- **Escaping.** All file content and paths pass through `rich.markup.escape()` before
  display.

- **Side-by-side (issue #24).** `--side-by-side` lays out the same `DiffReport` without
  recomputing it: baseline copy on the left, the other copy on the right. Source markers
  (` `, `-`, `+`) stay literal on their own sides, deletion/insertion runs inside each
  hunk are paired row by row, and context lines, blank lines, missing-newline markers,
  file lists, binary and truncation notices, headers and notes are preserved. Changes are
  clear from the `-`/`+` markers without relying on colour. Paths, tabs, control
  characters, wide and combining characters and long lines are made literal and wrapped
  inside their cell without dropping text. Below **100 available columns** one notice is
  printed and the ordinary unified output is used. Zero copies, one copy, identical
  copies, default unified output, `--json` (the flag has no effect), the TUI copy action
  (`y` still copies unified plain text), baseline selection and truncation limits are
  unchanged. The full-screen Diff screen has an `s` toggle that uses the available
  content width (screen width minus padding), shows the same single fallback notice below
  100 columns, lists the key in Help and the key bar, and re-evaluates on resize without
  requesting or recomputing the report. `Pygments` is not added to `pyproject.toml`.

### 6. `skill-lens doctor [--json] [--suggest]`
Performs hygiene and ecosystem health diagnostics. Ordinary text begins with at
most two short plain-English sentences over the existing `DoctorReport` counts:
errors and warnings that need attention (for example `1 error and 2 warnings
need attention.`), followed when present by `There are 3 informational notes.`
(or singular `There is 1 informational note.`); a clean run says `No problems
found.` and an info-only run keeps that sentence plus the informational-note
sentence. JSON output is unchanged, and the summary prefix does not alter the
rest of the rendered output, suggestions, wrapping or exit thresholds.
- ❌ Dangling symlinks and symlink cycles.
- ❌ Malformed frontmatter (invalid YAML or missing required `description`).
- ⚠️ Codex Context Budget (`codex_context_budget`, rule `doctor_codex_context_budget`,
  documented): warns when total valid reachable descriptions exceed the ~8,000-character
  documented fallback. Codex's real limit can scale with the model context (about 2%);
  it shortens descriptions before it may omit skills. Disabled Codex paths are skipped
  and distinct enabled aliases of one copy count once. The existing finding prose,
  detail and suggestion are preserved byte for byte.
- ⚠️ Claude Code listing budget (`claude_context_budget`, rule
  `doctor_claude_context_budget`, documented): checks eligible descriptions only when
  a positive fixed `SLASH_COMMAND_TOOL_CHAR_BUDGET` override is configured (in
  `settings.json` `env` or the process environment, captured once at the input
  boundary). Claude's default budget scales with context and is not guessed. Counts
  valid listed descriptions, capped per entry by `skillListingMaxDescChars` (default
  1,536), with actual Claude controls; disabled, `off`, `name-only`,
  `user-invocable-only`/manual-only and duplicate canonical entries are excluded. Emits
  one warning only for a demonstrable overage; unset, invalid, empty or uncertain
  settings are skipped. The message says Claude may drop descriptions (names remain),
  never which skills disappear; the suggestion lists the longest counted contributors.
- ⚠️ TCC permission-blocked search roots.
- ⚠️ Traversal hazards (e.g. `node_modules/**/SKILL.md`).
- ⚠️ Description length (`description_too_long`, rule `doctor_description_too_long`,
  documented): valid headers whose description exceeds 1,024 characters, counted as
  characters rather than bytes; suggestion to shorten.
- ⚠️ Missing local references (`broken_reference`, rule `doctor_broken_reference`,
  empirical): clear local Markdown links/definitions or quoted relative paths with a
  file extension in the body are normalized (fragments stripped, duplicates collapsed,
  platform case handled) and compared with the complete captured inventory. Schemes,
  absolute paths, traversal, escapes, ignored subtrees, symlinks, junctions,
  ambiguous text and incomplete reads are skipped rather than guessed; no live probe
  of a referenced document path is made. Each missing path is a warning with a
  suggestion to add it or fix the reference.
- ℹ️ Symlink farm health and installer lockfile (`~/.agents/.skill-lock.json`) status.
- ℹ️ Runnable files present: code `runnable_files`, rule `doctor_runnable_files`,
  evidence `empirical`, suggestion `null`, listing the relative runnable paths
  from scan facts and stating that Skill Lens never runs them.
- ℹ️ Declared header metadata: code `declarations`, rule `doctor_declarations`,
  evidence `empirical`, suggestion `null`, listing only the present standard
  fields and stating that they are declared values, not enforced or verified.
- ℹ️ Agent Skills metadata (`doctor_name_folder_mismatch`,
  `doctor_name_format_invalid`, documented): informational checks for valid headers.
  `name_folder_mismatch` compares the declared header name with the canonical target
  folder for directory skills (standalone files and symlink alias folder names are
  excluded) and explains reaching agents' identity rules from the registry.
  `name_format_invalid` applies the standard's 1–64 character, NFKC lowercase
  alphanumeric/hyphen rule (no leading, trailing or doubled hyphens); malformed,
  unreadable and missing-description headers are skipped.
- ℹ️ `never_wins` (rule `doctor_never_wins`, empirical): a copy is reported only with
  positive evidence that every lookup name for every reaching agent resolves it as
  `SHADOWED`; any winning, coexisting, disabled, ambiguous, invalid, unsearched or
  unknown alternative prevents the conclusion.
- ℹ️ `uneven_farm` (rule `doctor_uneven_farm`, empirical): compares actual
  participating link farms into the same shared library. Requires a shared target
  linked by multiple agents and missing from another participating farm; direct
  shared discovery is not a link, nonparticipants, folder aliases and incomplete
  observations are skipped.
- ℹ️ `identical_clones` (rule `doctor_identical_clones`, empirical): distinct
  canonical installations with different canonical names and equal complete,
  non-empty content hashes; aliases of one target, same-name copies, missing hashes
  and incomplete reads are excluded.
- **Documented budget audit table.** `core/budgets.py` keeps the dated, sourced list
  checked 2026-12-22. Codex and Claude Code have documented budgets above. Antigravity
  (shared 20,000-token customization pool with other customizations; tokenization
  unknown) and Qoder (prompt budget with no usable fixed character threshold) are
  excluded from numeric warnings; DSH, Grok, Oh My Pi, OpenCode, Pi and Windsurf have
  no actionable aggregate character threshold identified in their checked material.
  Planned Gemini CLI and Kiro IDE additions are also recorded as sourced, dated
  exclusions (`geminicli.com/docs/cli/skills/`, `kiro.dev/docs/skills/`) so a future
  registry addition keeps the strict registry coverage check while emitting no
  guessed numeric warning.
  Unsupported agents, including future registry additions, emit no budget warning;
  no guessed token conversion is performed. Findings, JSON, snapshots and the TUI
  Doctor view remain stable and read only captured data.
- **Settings JSON bound.** Claude Code settings and OpenCode config are decoded
  as JSONC after stripping comments and trailing commas; documents nested more
  than 64 containers deep (the root counts as one, checked iteratively before
  decoding) are treated as malformed on every Python version, while brackets
  inside comments and strings do not count.
- ⚠️ Advisory installer record checks for version 3 global records
  (`~/.agents/.skill-lock.json`, shared library `~/.agents/skills`), using the
  pinned writer/hash sources from `vercel-labs/skills` commit
  `fbf1a44bbc4ba991ba6efdba08580f82dbbb8c75`. The installer's folder algorithm
  (`path NUL normalized_length NUL content`, sorted UTF-8 paths, CRLF-to-LF in
  text without NUL, exclusions `metadata.json` files and `.git`, `__pycache__`,
  `__pypackages__` directories) is kept separate from Skill Lens's
  `content_hash`; Git tree IDs are compared to observed files only where exact
  equivalence can be established (SHA-1/SHA-256 tree recomputation), otherwise
  they report unverified rather than an edit. Findings share rule
  `doctor_installer_record` and documented evidence:
  `installer_content_mismatch` (warning, suggestion to reinstall if not
  edited) for confirmed folder-hash mismatch, `installer_missing_skill`
  (warning, reinstall/update suggestion) for a recorded shared skill absent
  from a readable shared library, `installer_unrecorded_skill` (info, null
  suggestion) for a shared copy absent from a valid record,
  `installer_record_unverified` (warning) for unexpected record shape/version
  or an inaccessible shared library, and `installer_skill_unverified`
  (warning) for malformed/empty entries, sanitized-name collisions, missing or
  unsupported fingerprints, copy-only placement that cannot prove absence,
  unreadable copies or Git tree equivalence that cannot be established.
  Installer naming follows `sanitizeName` (lowercase NFC, runs of disallowed
  characters collapse to one hyphen, kebab/ASCII rules); record keys are
  matched to shared folder names and direct shared-library symlink aliases,
  `--rename` uses the new installed key, aliases do not hide canonical copies,
  and copy-only installs match only actual global placement folders (not
  frontmatter names or symlink target names), staying unverified when no
  global placement can be matched or the match is ambiguous. The folder and
  Git-tree hashing paths stream support files in bounded chunks, skip or reject
  non-regular targets such as FIFOs, detect Windows junctions from reparse
  metadata before descending (including Python 3.11), never enumerate outside
  the skill or revisit a cycle, report uncertain metadata as unverified, guard
  reads with no-follow and non-blocking flags, check cancellation and link
  boundaries (including snapshot capture), and never compute a folder hash for
  a 40-digit Git tree ID.
  `source` URLs and `skillPath` values are never opened, inferred or printed.
  Existing `installer_lockfile` missing, unreadable and bad-JSON behavior is
  unchanged; JSON nested more than 64 containers deep is rejected by an
  explicit iterative guard before decoding, independent of the Python JSON
  decoder's recursion limit, and decoder recursion or integer limits are
  reported as invalid JSON; a failed/unreadable record or shared library never
  infers that copies are unrecorded.

- **Advisory suggestions.** Every finding carries a nullable `suggestion`:
  `null` unless the check's own evidence supports a safe next step. Doctor
  populates it for a missing `description` field, invalid UTF-8 (save the
  skill document as UTF-8), description length, clear missing references, the
  metadata standard checks, and the documented context budgets. The Codex
  suggestion remains unchanged; the Claude suggestion includes up to three
  longest counted contributors. Broken links, loops, permission problems,
  malformed YAML, a missing frontmatter fence and observational checks without
  safe advice carry `null`. With `--suggest`, text output prints a literal
  `Suggestion: <text>` under each finding with a tip, and
  `Suggestion: Manual inspection needed.` under a null error or warning; a null
  informational finding adds no extra line. For budget findings the suggested
  action display also prints a separate safely escaped
  `Longest counted descriptions: ...` line with up to three longest counted
  descriptions by name and character length, using stable name/path ties and
  the exact same eligible copies computed once (never serialized into findings
  or JSON). The captured TUI Doctor detail and clipboard text show the same
  presentation detail without rereading files. `--json` always includes the
  finding fields, and `--json --suggest` is byte-identical to `--json`.
  Suggestions are advice only: Doctor never edits a skill, runs a command or
  performs a repair.

### 7. `skill-lens search <query> [--agent <agent_id>] [--phrase] [--fuzzy] [--max-payload-bytes <bytes>] [--cwd <dir>] [--sandbox <dir>] [--json]`
Answers "which of my skills can help with X?" over one discovery pass (no skill file is read again).

- **Rows.** Exactly the `scan` rows: one per skill copy, same scopes, agents and order.
  Plugin and system skills are searched and keep their scope.
- **Matching.** Case-insensitive (`casefold`) substring matching. By default, every
  whitespace-separated query word must appear inside one field of a copy, including
  within one single name alias; word order is free and missing words never match.
  `--phrase` keeps the legacy whole-phrase query exactly, while single-word queries
  without `--fuzzy` keep legacy behavior and JSON keys. With `--fuzzy`, each query
  word may also match one complete alphanumeric word token by one insertion, deletion,
  substitution or adjacent swap; two edits and prefixes of longer tokens do not match.
  `--phrase` with `--fuzzy` exits `2` before any discovery walk. No regex or semantic
  matching. Searched fields, in rank order: name (folder name, and the frontmatter
  `name` when it differs), description, then the `SKILL.md` body after the frontmatter.
  Other files in a skill directory are not searched. A copy appears once, in the tier
  of the first field that matched.
- **Order.** Name > description > body. Within a field, exact matches rank before
  approximate fuzzy matches, then the shortest covering span wins, with ties keeping
  `scan` order. Single-word legacy name matches keep exact, prefix, then other name
  closeness. The chosen name alias follows the actual matched alias for state.
- **Excerpt.** One cleaned line (control characters removed, whitespace collapsed) of at
  most 80 characters around the earliest matched text (the earliest matched term or
  approximate token), or the description for a name match. A casefold that expands
  earlier characters (`ß` becomes `ss`) is mapped back to the original offsets, so the
  match stays in the excerpt.
- **Fuzzy metadata.** Approximate hits show `(fuzzy)` in the text Match column. In new
  modes only, JSON hit objects add optional `matched_words` and `fuzzy` keys; legacy
  single-word and `--phrase` JSON objects keep exactly their old keys. Matching remains
  chunked and deterministic with bounded memory and no edit matrices or full occurrence
  arrays.
- **`--agent`.** Keeps only copies that agent reaches and adds the selected agent's
  resolution state. When the query matched a name that is one of that agent's usable
  aliases, the state is that alias's state, so it agrees with `why`; a
  description/body match reports every distinct state across the copy's aliases
  (`"ACTIVE, SHADOWED"`) rather than inventing a representative winner. The `states`
  array always carries the evidence as `{"agent", "name", "state"}` objects.
- **States without `--agent`.** `state` is `null` (a copy's state belongs to one agent),
  and `states` lists every reachable agent and lookup name with its state, because one
  physical copy can resolve differently through different aliases.
- **Payload limit.** Search applies the same **256 MiB** skill-payload limit as TUI
  capture by default. `--max-payload-bytes <bytes>` raises the limit; `0` disables it,
  and a negative value exits `2` before sandbox setup or any filesystem walk. A payload
  refusal names the flag and how to raise or disable the limit. The inventory is
  measured once per canonical copy, support files included, before any skill document
  is read; actual reads share the remaining aggregate allowance, and a standalone
  qualification read is hard-bounded to its frontmatter prefix. A valid frontmatter
  header qualifies a large-body skill; incidental Markdown without one is not promoted.
  An inconclusive frontmatter bound is reported rather than guessed. An oversized home
  is refused on stderr with exit `2` and no partial output. The other line-oriented
  commands keep their existing, unbounded discovery behaviour.
- **Exit codes.** `0` whenever the search ran, including zero results; `2` for an empty
  query, an unknown agent, the conflicting `--phrase --fuzzy` pair (all rejected before
  any filesystem walk), an invalid `--max-payload-bytes`, or an oversized inventory
  refused before reading it. No `--fail-on`.

### 8. `skill-lens report [--sandbox <dir>] [--cwd <dir>] [--format md|html] [--json] [--output <file>] [--agent <id> --agent <id>]`
Exports one shareable diagnostic document: the detected agents, the known-agent
precedence catalog, the canonical-library summary, the per-agent skill inventory,
every doctor finding with severity, and — when exactly two `--agent` ids are
given — a pairwise compare section.

- **Format.** `--format` accepts `md` (default) or `html`; any other value is a
  usage error. `--json` overrides either supported format and emits one combined
  canonical JSON document whose `compare` key is always present (`null` without
  a pair).
- **Agents.** `--agent` may be passed zero times (no compare) or exactly twice.
  One or three ids, an unknown id, or a duplicate id is a usage error, decided
  before any discovery walk.
- **Timestamp.** The Markdown/HTML metadata block and `meta.generated_at` use ISO
  8601 UTC with a pinned `+00:00` offset, for example
  `2026-11-19T14:20:00+00:00`.
- **Sections (fixed order).** Metadata (timestamp, version, platform, home,
  cwd); detected agents; known agents and precedence; canonical library summary;
  per-agent skill inventory; doctor findings (Severity, Evidence, Rule, Code,
  Message, Path and Detail columns, engine order); compare highlights (only with
  a pair). `report --json` includes each finding's nullable `suggestion` through
  the nested `doctor` payload; the Markdown table does not add a suggestion
  column. All displayed paths are home-collapsed (`~`), and every interpolated
  value is escaped for Markdown.
- **Standalone HTML (issue #21).** `--format html` builds one self-contained page
  from the same frozen `ReportModel` and home display as Markdown, with the same
  section order, values, empty cases and optional compare. It uses semantic
  headings, captioned tables, wrapping path cells, native `<details>`/`<summary>`
  sections (expanded by default), text severity labels alongside colour, and
  inline CSS honouring light and dark `prefers-color-scheme`. Every dynamic value
  (names, paths, evidence, descriptions, messages, Doctor advice and compare
  data) is HTML-escaped; no script, external asset, automatic navigation or
  user-provided active link is emitted. Doctor's table keeps Markdown's columns
  while any non-null finding suggestions are listed in an expandable Suggestions
  block. Output is identical UTF-8 bytes with one trailing newline on stdout and
  in a new `--output` file; the TUI `R` export remains Markdown.
- **Destination.** Without `--output` the document goes to stdout and the
  command exits `0` even when findings exist. `--output` writes exactly the same
  UTF-8 bytes, including one trailing newline, to one new file and refuses an
  existing file, a directory, or a missing parent directory; nothing is created
  or overwritten. The destination is explicitly user-named and is not clamped
  by `--sandbox`, which governs reads only. No `--fail-on`.

### 9. `skill-lens matrix [--sandbox <dir>] [--cwd <dir>] [--agent <id>]... [--only-diverged] [--json]`
Shows one state table over one inventory: every scan copy in scan order
(including plugin copies and duplicate names with their variant labels) against
either the detected agents in registry order or the unique explicit `--agent`
ids in registry order (including a known agent with no hits).

- **Cells.** Each cell is computed from the actual resolution candidates for
  that physical copy, following `search`'s alias handling for several lookup
  names and unresolved links. A reachable cell lists every distinct state (for
  example `ACTIVE, SHADOWED`); its JSON `states` array carries each lookup name,
  state, `rule_id` and evidence proof. An unreachable cell is explicit in JSON
  (`reachable: false`, `state: null`, `states: []`) and text (`not reachable`).
  A copy's cell never substitutes another copy's or headline's state.
- **Divergence.** `--only-diverged` keeps a row only when at least two reachable
  selected agents have unequal sets of states. Unreachable agents, duplicate
  aliases with the same states and state ordering never create divergence.
- **Read sharing.** The matrix path defers entry building until all root
  listings finish, prefetches only actual discovered skill documents, and
  shares one physical read across standalone qualification, parsing,
  fingerprinting, symlink aliases and parent-directory hashing of embedded
  skill documents and qualified standalone files in either discovery order.
  Support files, including unrelated Markdown, are streamed and never
  speculatively YAML-parsed or retained. Cached and uncached standalone
  qualification both skip incidental Markdown whose frontmatter hits YAML date,
  recursion or overflow errors, discard failed cache entries, keep cancellation
  propagating, and still admit valid standalone and malformed declared
  documents. Ordinary discovery also reuses one inventory listing for hashing
  and runnable-file classification. Controls and per-agent/per-name
  resolutions are cached for the pass.
- **JSON and text.** `MatrixReport` is frozen and canonical JSON, with `home`,
  `cwd`, `agents`, `only_diverged`, `rows` (name, scope, canonical path, parse
  status, variant label, cells) and `unreadable`. Text output is safe and folds
  into a per-skill block layout at narrow widths so wide agent columns stay
  readable.
- **Exit codes.** `0` when it ran, including empty results; `2` for a usage
  error or unknown/empty agent id, decided before any folder walk. No
  `--fail-on`.

### 10. `skill-lens changes --against <saved-report.json> [--sandbox <dir>] [--cwd <dir>] [--json]`
Compares the current machine with a report saved earlier and prints six groups
in fixed order: `added`, `removed`, `changed`, `newly_broken`, `fixed` and
`agent_coverage`.

- **Baseline validation.** Before discovery, the supplied path must be a
  readable regular UTF-8 file containing valid JSON shaped like a Skill Lens
  report. Nested types and identities, including agent ids, unique scan copy
  paths, scopes, Doctor severity/evidence and compare relations, are checked.
  Input nested more than 64 containers deep (checked iteratively), malformed
  JSON, nonstandard JSON constants, decoder recursion or integer limits,
  non-regular files, unreadable files and unrelated JSON exit `2` on stderr
  with no partial output. Unknown extra fields
  are accepted. Older reports without the new scan fields and reports with or
  without `compare` are accepted. Paths named inside a report are never opened.
- **Comparison.** The current report is built once through `core/report.py`.
  Copies match by canonical path (with scan's entrypoint fallback for unresolved
  links). Moves are `removed` plus `added`. For common copies, two available
  content hashes that differ make `changed`; missing hashes or incomplete
  traversal are listed under `unverified` instead of being called edits. Agent
  sets are compared for common copies and report `lost_agents` and
  `gained_agents`. An incomplete search root in either report keeps affected
  added or removed copies, coverage changes and finding deltas under
  `unverified` instead of asserting them. Alias evidence (a symlink row and an
  affected reaching agent) identifies copies whose canonical target lies
  outside the incomplete root; unrelated deltas are preserved.
- **Doctor findings.** Findings match by stable identity `(code, rule_id, path,
  severity)` and multiset counts, ignoring message/detail prose, suggestions,
  timestamps and order. New and fixed informational findings are worded
  separately from actual errors and warnings in text.
- **Warnings and JSON.** Version, platform or home differences appear as
  warnings before results and in `warnings`. Text output replaces control
  characters in report dates, versions, paths, messages and agent names before
  display. `ChangesReport` is a frozen model whose canonical JSON has
  `baseline`, `current`, `warnings`, all six groups and `unverified`; each
  snapshot records `generated_at`, `skill_lens_version`, `platform` and `home`.
- **Exit codes.** `0` whenever the comparison ran, including differences or no
  differences; `2` for bad usage or an invalid baseline. No `--fail-on`.

---

## 7. Implementation Roadmap & Acceptance Gates

Development follows a strict test-first protocol. Tests run against mock fixtures inside `tmp_path`.

### Phase 0: Contracts, Frozen Models & Fixtures
- Setup `pyproject.toml` with `typer`, `rich`, `pyyaml`, and dev dependencies (`ruff`, `pytest`).
- Create `skill_lens/core/paths.py` with lazy, call-time resolution of `os.environ["HOME"]` and `os.environ["XDG_CONFIG_HOME"]` (for OpenCode `~/.config/opencode`).
- Define `--sandbox <dir>` explicitly as a mock `$HOME` directory root for tests and safe demos.
- Define frozen dataclasses in `skill_lens/models/`:
  - `SkillInstallation`, `CandidateResolution`, `ResolutionReport`, `DoctorFinding`.
- Build `tests/fixtures/` with hand-written golden `expected.json` files for 12 core scenarios:
  1. `claude_personal_beats_project`: Personal directory copy overrides project copy (empirically grounded).
  2. `claude_nested_qualification`: Monorepo subdirectory skill loads as `dir:skill`.
  3. `symlink_farm_multi_agent`: 1 canonical target with 3 entrypoints.
  4. `symlink_cycle_guard`: Circular link flagged `[INVALID]` without infinite loop.
  5. `antigravity_file_based`: Standalone `.md` skill loaded alongside directory skills.
  6. `tcc_permission_error`: Blocked directory logged as `unreadable` without scan failure.
  7. `opencode_ambiguous`: Two identical rank locations flag `[AMBIGUOUS]`.
  8. `variant_hash_detection`: Differing bytes produce Variant A/B labels.
  9. `worktree_dotgit_file`: Walk stops correctly when `.git` is a worktree file.
  10. `system_container_traversal`: Hidden container `.system/` parsed transparently.
  11. `disabled_override`: Agent settings file turns off a skill, resulting in `[DISABLED]`.
  12. `malformed_frontmatter`: Invalid YAML syntax or missing required `description`, resulting in `[INVALID]`.
- **Phase 0.5 Acceptance Gate (Fixture Inventory Reconciliation):**
  - Run `scan --sandbox <fixture-farm> --json` proving the tool accurately groups canonical libraries vs entrypoints.

### Phase 1: Metadata Parser & Streaming Hasher
- Implement `skill_lens/core/parser.py`:
  - Frontmatter extraction via `yaml.safe_load`.
  - Directory-based and frontmatter-based identity extraction.
  - Streaming SHA-256 hasher with newline normalization.
  - Symlink canonicalization with visited-inode tracking.
- **Gate:** Parser passes 100% of unit tests against all mock fixtures.

### Phase 2: Registry Loader & 3-Axis Resolver
- Implement TOML loader reading `skill_lens/registry/agents/*.toml` with provenance fields.
- Implement `skill_lens/core/resolver.py`:
  - Upward directory walk stopping at git root / worktree.
  - 3-axis resolution engine emitting `ACTIVE`, `COEXISTS`, `SHADOWED`, `DISABLED`, `UNSEARCHED`, `INVALID`, `AMBIGUOUS`.
  - Machine-checkable `rule_id` and `evidence` attached to every candidate resolution reason.
- Build CLI commands:
  - `skill-lens why <skill> --agent <agent> [--cwd <dir>] --json`
  - `skill-lens scan --sandbox <dir> --json`
- **Gate:** Semantic JSON output (`json.dumps(sort_keys=True)`) matches golden `expected.json` across all fixtures.

### Phase 3: Rich Terminal Presentation Layer & `diff`

**Already shipped in Phase 2 — do not rebuild:** the Rich formatters for `scan` and `why`
(`render_scan`, `render_why` in `skill_lens/render.py`) and safe markup escaping
(`rich.markup.escape`) for every description, path and diff body, covered by
`test_markup_is_escaped_in_output`. Phase 3 therefore covers the work below.

- **Step 1 — models first.** Add frozen dataclasses in `skill_lens/models/diff.py`
  (`DiffReport`, `DiffCopy`, `DiffFile`, `DiffHunk`), each with `to_dict()`, and export
  them from `skill_lens/models/__init__.py`. `skill-lens diff --json` emits
  `dumps(DiffReport)` (sorted keys) and is pinned by a golden
  `tests/fixtures/golden/diff_*.json` **before** any Rich renderer exists (AGENTS.md
  rule 4).
- **Step 2 — pure computation.** `skill_lens/core/diff.py` builds the `DiffReport` from
  `DiscoveryIndex` entries and imports **no `rich`**.
- **Step 3 — presentation.** `render_diff(report, console)` in `skill_lens/render.py`
  formats an already-complete model and prints nothing else. Move the `agents` table out
  of `cli.py` into `render.py` as `render_agents(...)`, so `cli.py` holds no Rich layout
  code.
- **Step 4 — snapshot harness.** Plain-text goldens under `tests/fixtures/snapshots/`
  (no new dev dependency). Every snapshot renders into
  `Console(record=True, width=<fixed>, no_color=True, force_terminal=False,
  highlight=False)` and is compared via `export_text()`; the fixed width is asserted,
  not assumed. Regeneration is a documented in-repo switch (e.g.
  `pytest tests/test_render_snapshots.py --update-snapshots`). Cover `scan`, `why` and
  `diff`.
- **Boundaries.** `doctor`, multi-agent `compare` and the live scanner
  (`skill_lens/core/system.py`) stay in Phase 4. No new *declared* dependencies: the
  unified diff uses the standard-library `difflib` plus Rich's existing `Syntax`
  (`Pygments` arrives transitively via Rich and is not added to `pyproject.toml`). No
  full-screen TUI in Phase 3 (AGENTS.md rule 5 as it stood then). The optional TUI is
  new scope for 0.2 — see [`FULL_SCREEN_TUI.md`](./FULL_SCREEN_TUI.md).
- **Gate:** `pytest` green — including the new snapshot tests and a `diff` golden
  scenario built on the existing `variant_hash_detection` fixture — `ruff check .` clean
  and `ruff format .` clean.

### Phase 4: Doctor, Multi-Agent Compare & Safe Live Adapter
- Implement `skill_lens/core/doctor.py`:
  - Broken symlink detection, TCC unreadable reporting, Codex context budget check.
- Implement `skill-lens compare --agent A --agent B`.
- Implement `skill_lens/core/system.py`:
  - Live discovery adapter querying actual user directories with per-directory `OSError` guards.
- **Gate:** Live smoke test monkeypatching `HOME` to fixtures runs with zero regressions.

### Phase 5: Packaging & Release
- Setup console script entrypoint `skill-lens`.
- Verify execution via `pip install .` and `uvx --from . skill-lens --help`.
- Create repository `AGENTS.md` documenting architecture rules.
- **Gate:** `ruff check .` passes with zero warnings, 100% green `pytest`.

### Phase 6: Enforceable Findings & Evidence Integrity

> **Added after 0.1.0, by owner decision.** Phases 0–5 above are the original
> roadmap and are all complete. This phase is new scope chosen after the Phase 5
> review, which found that a live run of the tool exposed two gaps: its findings
> could not change an exit status, and two registry entries had no citation.
> See `docs/archive/PHASE6_PLAN.md` for the plan and
> `docs/archive/PHASE6_WALKTHROUGH.md` for what shipped.

- Implement an explicit **exit-code contract** in a pure core module
  (`skill_lens/core/exitcodes.py`), which imports no Typer and no Rich:
  | Code | Meaning |
  | --- | --- |
  | `0` | The command ran; nothing reached the threshold. |
  | `1` | The command ran; findings reached the threshold. |
  | `2` | The command could not run: bad usage or unknown agent. |
  | `3` | Reserved for an unexpected internal fault. |
- Add `--fail-on {never,error,warning,info}` to `doctor` and `scan`.
  - **Default `never`**, which preserves every pre-Phase-6 exit status exactly.
  - A threshold is a comparison, never a count.
  - The report is always printed *before* the non-zero exit, so a gate can never
    hide the evidence that tripped it.
  - `--fail-on` is deliberately absent from `why`, `diff`, `compare` and
    `agents`: a missing skill is an answer, not a fault.
- **Evidence integrity.** Every agent definition claiming `documented` or
  `empirical` evidence must carry a citable `source`. This becomes an enforced
  invariant rather than a convention (AGENTS.md rule 6).
- **Correct any registry entry contradicted by primary vendor documentation**,
  and record what remains genuinely unknown rather than guessing it.
- **Gate:** `pytest`, `ruff check .` and `ruff format --check .` clean; every new
  guard mutation-tested; every changed golden or snapshot reviewed and explained.

### Phase 7 (0.2): Interactive Full-Screen TUI — implemented through U8; published as 0.2.0 (2026-11-05)

> **New scope after 0.1.x, owner decision.** Overturns the v1 "no full-screen
> TUI" rule for 0.2. The full design — purpose, vision, screens, phasing and
> gates — lives in [`FULL_SCREEN_TUI.md`](./FULL_SCREEN_TUI.md). This section
> describes the released implementation; the plan remains authoritative.

- The optional **`textual` dependency** is the `[tui]` extra; the base install
  gains no new runtime dependency. It ships from 0.2.0; 0.1.x had no TUI.
- `skill-lens tui` is an explicit **read-only, presentation-only** browsing
  layer over the existing frozen models: Home, Why, Diff, Agents, Compare,
  Doctor, raw JSON mode and the Help overlay. No new engine or data fields.
- Bare `skill-lens` opens the TUI only when Textual is installed and both stdin
  and stdout are interactive; `--plain`, a non-interactive stream or a missing
  extra prints help instead. A bare launch without the extra exits `0` with an
  install tip; explicit `skill-lens tui` without it exits `2`.
- Main keys: arrows/`j`/`k` move, `Enter` opens, `Esc`/`Backspace` go back
  (Help first, then raw JSON, then the screen), `/` filters, `a` cycles the
  agent filter, `d` opens Diff, `g` opens Agents, `c` opens Compare, `h` opens
  Doctor, `J` toggles raw JSON, `r` refreshes, `?` opens Help, `F1` toggles Help
  even while typing, and `q`/`Ctrl+C` quit. Help reflects the real screen,
  mode and focus rather than promising every key everywhere.
- Sessions stay captured until a successful `r`; the default capture budget is
  256 MiB (`--max-snapshot-bytes`, `0` disables). A normal quit exits `0`; an
  accepted unexpected internal fault is sticky, is retained in memory, and
  makes quit exit `3`.
- **Gate:** see the plan's success criteria — read-only guard test, no new base
  dependency, full repository gate green, snapshots reviewed. U8 local
  implementer evidence is under `docs/validation/u8/implementation/`.
- **Release status (U9):** 0.2.0 is synchronized across
  `pyproject.toml`, `__version__` and the `uv.lock` root package; a wheel and
  source archive were built from a clean export of the reviewed sources and
  qualified in fresh base, `textual==8.2.8` and unconstrained-latest
  installations, with the installed terminal interface exercised at 100×30 and
  60×24. Evidence:
  [`docs/validation/u9/implementation/`](docs/validation/u9/implementation/)
  (first wave) and `docs/validation/u9/coordinator/precommit/` (rebuilt
  waves and publication receipts; see the supersession note).
  **Published on PyPI as `skill-lens-cli` 0.2.0 on 2026-11-05**, tag `v0.2.0`,
  after two independent final reviews, a green hosted CI matrix on the release
  commit and the owner's visual approval of the interface.

---

## 8. Safety & Explainability Contract

1. **Strictly Read-Only:** Skill Lens never modifies, creates, moves, or deletes user files. **Amended for issue #6 (2026-11-19, owner decision):** the single exception is the explicitly requested report output file; no skill, agent file, or directory is ever created, modified, moved, or deleted.
2. **Deterministic & Machine-Checkable:** Every resolution reason cites a specific `rule_id` and provenance level (`documented`, `empirical`, `inferred`).
3. **Transparent Divergence:** Skill Lens clearly flags documented vs observed agent quirks rather than making false claims of perfection.
