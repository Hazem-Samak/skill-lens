# Skill Lens

[![CI](https://github.com/Hazem-Samak/skill-lens/actions/workflows/ci.yml/badge.svg)](https://github.com/Hazem-Samak/skill-lens/actions/workflows/ci.yml)

Find the skills your AI coding agents can see, which copy each agent uses, and
why. Skill Lens checks local `SKILL.md` files offline and leaves them untouched.

![Skill Lens 0.3.0 browses the skill inventory and compares agents in the terminal.](https://raw.githubusercontent.com/Hazem-Samak/skill-lens/main/docs/assets/skill-lens-0.3.0.gif)

## Quick start

Requires Python 3.11+ on macOS, Linux or Windows 10/11 (see
[Windows notes](#windows-notes)).

```sh
uv tool install skill-lens-cli
skill-lens scan
skill-lens search "release notes"
skill-lens doctor --suggest
```

`scan` shows detected agents and their skill inventory. `search` shows where
your words match, and `doctor --suggest` gives you a next step when a finding
supports one.

Already installed? Run `uv tool upgrade skill-lens-cli`. You can also install
with `pipx install skill-lens-cli` or use `pip install skill-lens-cli` in a
Python 3.11+ virtual environment. The package is `skill-lens-cli` and the
command is `skill-lens`.

To run from a source checkout on macOS or Linux:

```sh
git clone https://github.com/Hazem-Samak/skill-lens.git
cd skill-lens
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[tui]"   # omit [tui] for the line-oriented commands only
skill-lens --version
```

On Windows, use `python -m venv .venv`, activate with
`.venv\Scripts\activate` in PowerShell or `cmd`, then run
`pip install -e ".[tui]"`.

## Browse in the terminal

```sh
uv tool install 'skill-lens-cli[tui]'
skill-lens
```

Press `/` to filter by name, description, or skill text. On Home, `a` cycles
agents, `s` cycles scopes (User (Global), Project, System, Plugin) and `p`
toggles Problems only; `Esc` clears all active filters. Press Enter to see why
an agent picks a skill, `d` to compare its copies, `h` for Doctor, and `?` for
the available keys. Press `r` to refresh the captured inventory. `y` copies the
focused content through the terminal clipboard (OSC 52). `R` sends the captured
Markdown report through the terminal clipboard. If the report is over the
75,000-byte limit, `R` sends only the report metadata and complete Doctor
findings when they fit, and otherwise sends nothing; the notice gives the sizes
and points to `skill-lens report --output <file>`.

Copy sends one OSC 52 terminal escape sequence (no file, process or network
write); the terminal may ignore it, and tmux or GNU screen block it, so the
clipboard can stay unchanged.

The optional full-screen interface opens when the extra is installed and both
streams are interactive. Use `skill-lens --plain` for command help.

[Home inventory](https://raw.githubusercontent.com/Hazem-Samak/skill-lens/main/docs/assets/shot_home.png) ·
[Agent picker](https://raw.githubusercontent.com/Hazem-Samak/skill-lens/main/docs/assets/shot_compare_picker_ready.png) ·
[Claude Code vs. Pi Agent](https://raw.githubusercontent.com/Hazem-Samak/skill-lens/main/docs/assets/shot_compare_claude_vs_pi.png) ·
[Claude Code vs. Grok CLI](https://raw.githubusercontent.com/Hazem-Samak/skill-lens/main/docs/assets/shot_compare_claude_vs_grok.png)

## Commands

| Command | What it shows |
| --- | --- |
| `skill-lens scan [--agent <id>]... [--scope <scope>]...` | Skills across detected agents, grouped by scope; optional repeatable filters. |
| `skill-lens search <words> [--agent <id>] [--phrase] [--fuzzy] [--max-payload-bytes <bytes>]` | Matches all words in any order in names, descriptions, or text, ranked in that order; `--phrase` keeps whole-phrase matching and `--fuzzy` allows one small typo per word. |
| `skill-lens why <skill> [--agent <id>]` | Which copy an agent uses and the evidence behind that choice; omit `--agent` to explain every reaching agent in one pass. |
| `skill-lens diff <skill>` | A unified diff between differing copies. |
| `skill-lens agents` | Known agents and the evidence for their precedence rules. |
| `skill-lens compare --agent A --agent B` | Skills two agents effectively share and where their winners or availability differ. |
| `skill-lens matrix [--agent <id>]... [--only-diverged]` | Every skill copy against every detected agent's state, with proof for each reachable cell. |
| `skill-lens changes --against <report.json>` | What changed since a saved report: added, removed, changed, Doctor findings and agent coverage. |
| `skill-lens doctor [--suggest]` | Broken links, metadata problems, budget warnings, and supported next steps. |
| `skill-lens report [--format md\|html]` | A shareable inventory and diagnostics report in Markdown (default) or one standalone HTML file, with an optional agent comparison. |

Ordinary `scan` and `doctor` text output starts with a short
plain-English overview (for example `Found 3 skill copies across 2 agents.` or
`1 error and 2 warnings need attention.`); filtered or unreadable scan views
say so honestly, a clean Doctor run says `No problems found.`, and JSON output
is unchanged. When a filtered view has reachable copies but no detected agents,
the overview says so without calling those copies undetected. The full-screen
Home header shows the same captured-inventory overview.

Every command supports `--json`. Doctor findings in JSON include a
nullable `suggestion` field. Suggestions are advice you can act on yourself.

Skill Lens knows twelve agents: Antigravity CLI, Claude Code, OpenAI Codex,
DSH, Gemini CLI, Grok CLI, Kiro IDE, Oh My Pi, OpenCode V2, Pi Agent, Qoder CLI
and Windsurf. `skill-lens agents` prints each agent's precedence policy, root
count, evidence and source.

```sh
skill-lens report --agent claude --agent codex
skill-lens report --json --output diagnostics.json
```

Reports use Markdown by default. `--format html` writes one
self-contained page with the same sections, inline light/dark styles and
expandable sections; it loads no scripts or outside assets. `--json` overrides
either format.
`--output` creates one new file at the path you choose and refuses an existing
path; stdout and the file receive identical bytes. This is the only operation
that writes a file. The full-screen `R` key copies the Markdown report, using
the compact fallback described above when it is over the clipboard limit.
Inspect a report for local paths before sharing it.

`scan` accepts repeatable `--agent` and `--scope` values.
Repeats within one flag form a union (duplicates are ignored), and both flags
together keep only skills matching a selected agent and a selected scope:

```sh
skill-lens scan --agent claude
skill-lens scan --scope project --json
skill-lens scan --agent codex --scope user --json
skill-lens scan --agent claude --agent codex --scope user --json
```

Filtered scans describe only the visible inventory: row agents and unique
entrypoint counts when filtering by agent, summary counts, detected agents and
symlink totals all come from the filtered rows, and `canonical_skill_count`
counts only visible user skills. `--scope` filters on the scope shown for the
whole row, so a shared project/user copy appears only under its displayed
scope. `--agent` matches any agent that can reach a skill, even if that agent's
settings disable it. Unreadable-root warnings are filtered by agent and root
scope. Invalid agent or scope values exit `2` before discovery, and `--fail-on`
evaluates only the filtered report.

`diff --side-by-side` shows the baseline copy on the left and the other copy on the
right, with paired deletion/insertion runs and the usual source markers. Below 100
available columns it prints one notice and falls back to unified output. `--json` ignores
the flag, and in the full-screen Diff screen `s` toggles the same view (re-evaluated on
resize; Help lists the key). `y` still copies the unified plain-text diff.

`search` accepts `--max-payload-bytes <bytes>` for the same
**256 MiB** skill-payload limit used by TUI capture. Use
`--max-payload-bytes <bytes>` to raise it or `--max-payload-bytes 0` to disable
it; a negative value exits `2` before any discovery walk.

`search` needs every word of the query in one field of a skill
(name, description, or body), in any order. `--phrase` keeps the old exact
phrase behavior, and `--fuzzy` allows one insertion, deletion, substitution or
adjacent swap per word against complete word tokens, marking approximate hits
`(fuzzy)`. Combining `--phrase` and `--fuzzy` exits `2` before discovery.
Single-word queries and `--phrase` keep their old JSON keys; new modes add
optional `matched_words` and `fuzzy` metadata to hit objects.

`scan --json` also reports per-copy `runnable_files` and `declarations`.
`runnable_files` lists sorted relative paths from the existing inventory whose
extension is a common script type (`.sh`, `.py`, `.js`, `.ts`, `.rb` and other
documented scripting extensions) or whose POSIX execute bit is set; Skill Lens
never runs them. `declarations` preserves declared `license`, `compatibility`,
`metadata` and `allowed-tools` values, with `null` when absent. Reports can
therefore contain declared metadata; these are header values, not a security
or enforcement claim. Doctor adds informational findings for those facts and
advisory checks against a valid version 3 installer record: confirmed folder
hash mismatches and missing recorded skills are warnings, unrecorded shared
copies are informational, and unsupported or inconclusive cases are explicitly
unverified.

Claude Code `settings.json` and OpenCode `opencode.json` are
parsed as JSON/JSONC only when nested at most 64 containers deep (the root
counts as one); deeper settings are treated as malformed on every Python
version, and brackets inside comments or strings do not count.

## Exit codes and CI use

`scan` and `doctor` can fail a pipeline when findings reach your chosen threshold.

```sh
skill-lens scan --fail-on warning
skill-lens doctor --fail-on error
```

| Code | Meaning |
| --- | --- |
| `0` | The command completed and no configured threshold was reached. |
| `1` | Findings reached the configured threshold. |
| `2` | Bad usage or a user-actionable input or output error. |
| `3` | Reserved for an unexpected internal fault; never used for normal findings or bad input. |

Doctor also checks the Agent Skills standard (`name` format and folder match
are informational; descriptions over 1,024 characters are warnings), reports
clear local file references that point to missing skill files, and adds
observational notes for always-shadowed copies, uneven symlink farms and
identical copies with different names. Codex keeps its existing approximate
8,000-character context-budget warning. Claude Code is checked for a fixed
listing budget only when `SLASH_COMMAND_TOOL_CHAR_BUDGET` is set to a positive
character count (in the environment or `settings.json` `env`); its default
budget scales with context and is not guessed. Antigravity, Qoder, Gemini CLI,
Kiro IDE and any agent without an actionable documented character threshold get
no numeric budget warning. Budget suggestions and `doctor --suggest` can name
the longest counted descriptions to shorten first; the findings themselves
always state what was counted without claiming which skills an agent removed.

## Windows notes

- **Install.** Install with `uv tool install skill-lens-cli`,
  `pipx install skill-lens-cli`, or `pip install skill-lens-cli` in a Python
  3.11+ virtual environment. Add the full-screen app with
  `uv tool install "skill-lens-cli[tui]"` or
  `pip install "skill-lens-cli[tui]"`. Run `skill-lens` in PowerShell or `cmd`.
  From a source checkout, run `python -m pip install -e ".[tui]"` in the
  checkout instead.
- **Home folder.** Your home folder is `%USERPROFILE%`. Paths under it are shown
  as `~/...` with forward slashes, and `--json` keeps full Windows paths.
- **Junctions and symlinks.** Skill Lens treats a folder junction
  (`mklink /J`) like a folder symlink, and `is_symlink` is `true` for both in
  JSON. You can make a junction without special rights. A real symlink needs
  Developer Mode or an administrator account.
- **Codex system skills** are read from `%ProgramData%\OpenAI\Codex\skills`,
  the Windows version of `/etc/codex/skills`.
- **Terminals.** Windows Terminal shows the full-screen interface best and
  supports clipboard copy (OSC 52). An older console window may draw it less
  well and ignore the copy. Git Bash (mintty) opens the full-screen interface
  when it gives programs a real Windows console, as current Git for Windows
  does. When it does not (an older Git for Windows, or `MSYS=disable_pcon`),
  it is treated like a pipe: `skill-lens tui` stops with "The terminal UI
  requires an interactive terminal." and bare `skill-lens` prints help. Run it
  from Windows Terminal, PowerShell or `cmd` instead, or as
  `winpty skill-lens`.
- **A file locked by another program** is reported as "permission denied",
  the same as a file you are not allowed to read.
- **OneDrive.** Skill Lens reads every file in a skill to fingerprint it. In a
  OneDrive folder with Files On-Demand, this can make Windows download files
  that were only placeholders.
- **Saving output.** Piped and redirected output is UTF-8 with LF line ends.
  Windows PowerShell 5.1's own `>` changes what any program writes (it adds a
  byte-order mark and CRLF line ends). Use `--output` for a report file, or
  PowerShell 7.
- **Piping in PowerShell.** PowerShell reads a program's output with its own
  console encoding, so non-English text (for example Arabic) can come out
  garbled when you pipe `skill-lens` into another command. Run
  `[Console]::OutputEncoding = [Text.Encoding]::UTF8` first, or write to a
  file with `report --output` and read that file.

## Project links

[0.4.0 release](https://github.com/Hazem-Samak/skill-lens/releases/tag/v0.4.0) ·
[0.3.0 release](https://github.com/Hazem-Samak/skill-lens/releases/tag/v0.3.0) ·
[PyPI](https://pypi.org/project/skill-lens-cli/) ·
[Changelog](https://github.com/Hazem-Samak/skill-lens/blob/main/CHANGELOG.md) ·
[Development](https://github.com/Hazem-Samak/skill-lens/blob/main/DEVELOPMENT.md) ·
[MIT license](https://github.com/Hazem-Samak/skill-lens/blob/main/LICENSE)
