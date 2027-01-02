"""Skill Lens command-line interface.

Line-oriented Typer commands (scan, why, agents, diff, doctor, compare).
Every command supports ``--json`` and returns machine-readable output; the
Rich layer is presentation only.
"""

from __future__ import annotations

import importlib
import importlib.util
import sys
from pathlib import Path
from typing import Annotated, Any, Protocol, cast

import typer

from skill_lens import __version__
from skill_lens.core import paths
from skill_lens.core.changes import BaselineReportError, run_changes
from skill_lens.core.compare import run_compare, validate_compare_agents
from skill_lens.core.diff import build_diff_report
from skill_lens.core.discovery import SearchRefused
from skill_lens.core.doctor import run_doctor
from skill_lens.core.exitcodes import ExitCode, FailOn, exit_code_for, fail_on_help
from skill_lens.core.hasher import IncompleteTreeError
from skill_lens.core.matrix import run_matrix
from skill_lens.core.oscompat import expand_user, is_real_console, prepare_streams
from skill_lens.core.report import run_report
from skill_lens.core.resolver import resolve_skill, resolve_skill_for_agents
from skill_lens.core.scanner import build_scan_report, scan_severities, validate_scan_filters
from skill_lens.core.search import run_search
from skill_lens.core.snapshot import DEFAULT_MAX_SNAPSHOT_BYTES
from skill_lens.models import dumps
from skill_lens.models.enums import Severity
from skill_lens.presentation import agents_payload, markdown_text
from skill_lens.presentation.html import html_text
from skill_lens.registry.loader import AgentDefinition, list_agents, load_registry
from skill_lens.render import (
    _safe,
    make_console,
    render_agents,
    render_changes,
    render_compare,
    render_diff,
    render_doctor,
    render_matrix,
    render_scan,
    render_search,
    render_why,
    render_why_envelope,
)


class _SkillLensTyper(typer.Typer):
    """``typer.Typer`` that prepares the output streams before running.

    Both real start-up routes (the ``skill-lens`` console script and
    ``python -m skill_lens.cli``) call the app object, so piped and
    redirected output is made UTF-8 with LF line ends on Windows before any
    command, ``--help`` or ``--version`` runs. Nothing changes on
    macOS/Linux. Test runners invoke the command object directly and never
    reach this.
    """

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        prepare_streams((sys.stdout, sys.stderr))
        return super().__call__(*args, **kwargs)


app = _SkillLensTyper(
    name="skill-lens",
    help="Local, read-only diagnostics and resolution for AI agent skills.",
    no_args_is_help=False,
    add_completion=False,
)

console = make_console()
error_console = make_console(stderr=True)


class TuiRunner(Protocol):
    """Callable interface for the TUI entry point."""

    def __call__(self, home: Path, cwd: Path, *, max_snapshot_bytes: int | None = None) -> int: ...


def _is_textual_available() -> bool:
    """Return True if the optional Textual library is installed and available.

    Only find_spec returning None indicates Textual is absent.
    Any exception encountered while checking availability is treated as an
    internal fault (exit code 3) in plain English.
    """
    try:
        spec = importlib.util.find_spec("textual")
    except Exception as exc:
        error_console.print(
            f"Error: Failed to check Textual availability: {exc}",
            soft_wrap=True,
            markup=False,
            highlight=False,
            emoji=False,
        )
        raise typer.Exit(code=int(ExitCode.INTERNAL)) from None
    return spec is not None


def _stream_isatty(stream: object, platform: str = sys.platform) -> bool:
    """Return True if the stream is an interactive terminal.

    On Windows only a real console counts (``NUL`` answers ``isatty()`` yet is
    no terminal); macOS/Linux keep ``isatty()``.
    """
    if platform == "win32":
        return is_real_console(stream)
    try:
        return bool(stream is not None and hasattr(stream, "isatty") and stream.isatty())
    except Exception:
        return False


def _load_tui_runner() -> TuiRunner:
    """Lazily load the TUI runner callable."""
    mod = importlib.import_module("skill_lens.tui")
    runner = getattr(mod, "run", None)
    if not callable(runner):
        raise ImportError("skill_lens.tui does not expose a callable 'run'")
    return cast(TuiRunner, runner)


def _launch_tui(
    home: Path,
    cwd: Path,
    max_snapshot_bytes: int | None = DEFAULT_MAX_SNAPSHOT_BYTES,
) -> None:
    """Launch the terminal UI through the lazy adapter boundary.

    The budget defaults to the project default so the bare-invocation path,
    which has no flag to pass, is bounded exactly like ``skill-lens tui``.
    """
    try:
        runner = _load_tui_runner()
        code = runner(home, cwd, max_snapshot_bytes=max_snapshot_bytes)
    except typer.Exit:
        raise
    except Exception as exc:
        error_console.print(
            f"Error: Failed to start the terminal UI: {exc}",
            soft_wrap=True,
            markup=False,
            highlight=False,
            emoji=False,
        )
        raise typer.Exit(code=int(ExitCode.INTERNAL)) from None

    if code != int(ExitCode.OK):
        raise typer.Exit(code=int(code))


def _emit_json(payload: object) -> None:
    """Write canonical JSON bytes verbatim without Rich processing.

    Rich's console printer substitutes emoji shortcodes (``:100:``), expands
    tabs and can wrap lines, silently changing script-visible values. JSON is
    therefore sent through the same byte writer as ``report``.
    """
    _emit_report_bytes((dumps(payload) + "\n").encode("utf-8"))


def _emit_report_bytes(data: bytes) -> None:
    """Write one output buffer to stdout verbatim.

    Rich is deliberately bypassed: its console printer substitutes emoji
    shortcodes (``:100:``) and expands tabs, so the bytes would differ from
    the same buffer written by ``--output``. This writes the exact UTF-8 bytes
    under both a real terminal and CliRunner's captured stream.
    """
    buffer = getattr(sys.stdout, "buffer", None)
    if buffer is not None:
        buffer.write(data)
        buffer.flush()
        return
    sys.stdout.write(data.decode("utf-8"))
    sys.stdout.flush()


def _report_output_problem(output: Path) -> str | None:
    """Check the destination before discovery, including dangling symlinks."""
    try:
        output.lstat()
    except FileNotFoundError:
        if output.parent.exists():
            return None
        return f"--output parent directory {output.parent} does not exist; create it first."
    if output.is_dir():
        return f"--output {output} is a directory; choose a file path."
    return f"--output {output} already exists; choose a new path."


def _version_callback(value: bool) -> None:
    if value:
        console.print(f"skill-lens {__version__}")
        raise typer.Exit()


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    version: Annotated[
        bool,
        typer.Option("--version", callback=_version_callback, is_eager=True, help="Show version."),
    ] = False,
    plain: Annotated[
        bool,
        typer.Option(
            "--plain",
            help="Print help instead of opening the terminal UI on bare invocation.",
        ),
    ] = False,
) -> None:
    """Skill Lens: know what skills you have, and why each one wins."""
    if ctx.invoked_subcommand is not None:
        return

    is_interactive = _stream_isatty(sys.stdin) and _stream_isatty(sys.stdout)
    if plain or not is_interactive:
        typer.echo(ctx.get_help())
        raise typer.Exit(code=int(ExitCode.OK))

    if not _is_textual_available():
        typer.echo(ctx.get_help())
        typer.echo("\nTip: Install the terminal UI with: pip install 'skill-lens-cli[tui]'")
        raise typer.Exit(code=int(ExitCode.OK))

    home = _effective_home()
    working_dir = _effective_cwd(None, None)
    _launch_tui(home, working_dir)


def _apply_sandbox(sandbox: Path | None) -> None:
    if sandbox is not None:
        paths.set_sandbox(sandbox)


def _effective_home() -> Path:
    return paths.home()


def _effective_cwd(cwd: Path | None, sandbox: Path | None) -> Path:
    """Resolve the working directory to an absolute path, clamped to the sandbox when active.

    Live execution resolves relative paths against the terminal working directory.
    Sandboxed execution resolves relative paths against the sandbox root and
    ensures neither relative nor absolute paths escape the sandbox.
    """
    effective_sb = sandbox if sandbox is not None else paths.get_sandbox()
    if effective_sb is not None:
        base = effective_sb.resolve()
        if cwd is None:
            cand = paths.terminal_cwd().resolve()
            try:
                cand.relative_to(base)
                resolved = cand
            except ValueError:
                resolved = base
        else:
            expanded = expand_user(Path(cwd))
            resolved = expanded.resolve() if expanded.is_absolute() else (base / expanded).resolve()
        _assert_inside_sandbox(resolved, effective_sb)
        if cwd is not None:
            _assert_cwd_directory(resolved)
        return resolved

    base = paths.terminal_cwd().resolve()
    if cwd is None:
        return base
    expanded = expand_user(Path(cwd))
    resolved = expanded.resolve() if expanded.is_absolute() else (base / expanded).resolve()
    _assert_cwd_directory(resolved)
    return resolved


def _assert_cwd_directory(cwd: Path) -> None:
    """Refuse an explicit ``--cwd`` that is missing or not a directory.

    Without this, ``scan --cwd missing`` exits 0 with plausible-looking global
    results for a directory nobody asked to scan.
    """
    if not cwd.exists():
        raise typer.BadParameter(f"--cwd does not exist: {cwd}")
    if not cwd.is_dir():
        raise typer.BadParameter(f"--cwd is not a directory: {cwd}")


def _assert_inside_sandbox(cwd: Path, sandbox: Path) -> None:
    """Refuse a ``--cwd`` that points out of the sandbox.

    Relative values are clamped first (see :func:`_effective_cwd`), but an
    *absolute* one was accepted verbatim and let a sandboxed run read any
    directory on the machine. Resolving both sides means the check still holds
    when the sandbox itself sits behind a symlink (macOS ``/tmp``).
    """
    if paths.same_location(cwd, sandbox):
        return
    try:
        cwd.resolve().relative_to(sandbox.resolve())
    except ValueError:
        raise typer.BadParameter(f"--cwd must stay inside --sandbox {sandbox}; got {cwd}") from None


_CWD_HELP = "Working directory (defaults to the current terminal folder)."


def _finish(severities: tuple[Severity, ...], fail_on: FailOn) -> None:
    """Exit with the status the threshold implies, once output is already sent.

    Called only *after* the report has been printed, so a failing run still
    shows the user everything that caused the failure. An exit raised before the
    report would make ``--fail-on`` a way to hide the evidence.
    """
    code = exit_code_for(severities, fail_on)
    if code is not ExitCode.OK:
        raise typer.Exit(code=int(code))


@app.command()
def tui(
    sandbox: Annotated[
        Path | None,
        typer.Option("--sandbox", help="Treat this directory as a mock $HOME."),
    ] = None,
    cwd: Annotated[
        Path | None,
        typer.Option("--cwd", help=_CWD_HELP),
    ] = None,
    max_snapshot_bytes: Annotated[
        int,
        typer.Option(
            "--max-snapshot-bytes",
            help=(
                "Refuse to open a home whose captured skill payload exceeds this many "
                f"bytes (default {DEFAULT_MAX_SNAPSHOT_BYTES}). 0 disables the limit. "
                "The line-oriented commands are unaffected."
            ),
        ),
    ] = DEFAULT_MAX_SNAPSHOT_BYTES,
) -> None:
    """Open the interactive terminal UI."""
    if max_snapshot_bytes < 0:
        error_console.print(
            "Error: --max-snapshot-bytes must be 0 (no limit) or a positive byte count.",
            soft_wrap=True,
            markup=False,
            highlight=False,
            emoji=False,
        )
        raise typer.Exit(code=int(ExitCode.USAGE))
    _apply_sandbox(sandbox)
    home = _effective_home()
    working_dir = _effective_cwd(cwd, sandbox)
    if sandbox is not None:
        _assert_inside_sandbox(working_dir, home)
    if not _is_textual_available():
        error_console.print(
            "Error: The terminal UI requires 'skill-lens-cli[tui]'. "
            "Install it with: pip install 'skill-lens-cli[tui]'",
            soft_wrap=True,
            markup=False,
            highlight=False,
            emoji=False,
        )
        raise typer.Exit(code=int(ExitCode.USAGE))
    if not (_stream_isatty(sys.stdin) and _stream_isatty(sys.stdout)):
        error_console.print(
            "Error: The terminal UI requires an interactive terminal.",
            soft_wrap=True,
            markup=False,
            highlight=False,
            emoji=False,
        )
        raise typer.Exit(code=int(ExitCode.USAGE))
    _launch_tui(home, working_dir, max_snapshot_bytes=max_snapshot_bytes)


@app.command()
def scan(
    sandbox: Annotated[
        Path | None,
        typer.Option("--sandbox", help="Treat this directory as a mock $HOME."),
    ] = None,
    cwd: Annotated[
        Path | None,
        typer.Option("--cwd", help=_CWD_HELP),
    ] = None,
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Emit machine-readable JSON."),
    ] = False,
    fail_on: Annotated[
        FailOn,
        typer.Option("--fail-on", help=fail_on_help()),
    ] = FailOn.NEVER,
    agent: Annotated[
        list[str] | None,
        typer.Option("--agent", help="Only show skills this agent can reach. Repeatable."),
    ] = None,
    scope: Annotated[
        list[str] | None,
        typer.Option(
            "--scope",
            help="Only show skills in this scope: user, project, system or plugin. Repeatable.",
        ),
    ] = None,
) -> None:
    """Inventory skills across every detected agent."""
    _apply_sandbox(sandbox)
    home = _effective_home()
    working_dir = _effective_cwd(cwd, sandbox)
    if sandbox is not None:
        _assert_inside_sandbox(working_dir, home)
    if agent or scope:
        registry = load_registry()
        try:
            selected_agents, selected_scopes = validate_scan_filters(agent, scope, registry)
        except (KeyError, ValueError) as exc:
            error_console.print(
                _safe(f"Error: {exc.args[0]}"),
                soft_wrap=True,
                markup=False,
                highlight=False,
                emoji=False,
            )
            raise typer.Exit(code=int(ExitCode.USAGE)) from None
        report = build_scan_report(
            home,
            working_dir,
            registry=registry,
            agents=selected_agents,
            scopes=selected_scopes,
        )
    else:
        report = build_scan_report(home, working_dir)
    if as_json:
        _emit_json(report.to_dict())
    else:
        render_scan(report, console, filtered=bool(agent or scope))
    _finish(scan_severities(report), fail_on)


@app.command()
def why(
    skill_name: Annotated[str, typer.Argument(help="Skill name to resolve.")],
    agent: Annotated[
        str | None,
        typer.Option(
            "--agent",
            help="Target agent id (e.g. claude). Omit to explain every reaching agent.",
        ),
    ] = None,
    cwd: Annotated[
        Path | None,
        typer.Option("--cwd", help=_CWD_HELP),
    ] = None,
    sandbox: Annotated[
        Path | None,
        typer.Option("--sandbox", help="Treat this directory as a mock $HOME."),
    ] = None,
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Emit machine-readable JSON."),
    ] = False,
) -> None:
    """Explain how a skill resolves for one agent or every reaching agent."""
    _apply_sandbox(sandbox)
    home = _effective_home()
    working_dir = _effective_cwd(cwd, sandbox)
    if sandbox is not None:
        _assert_inside_sandbox(working_dir, home)
    if agent is not None:
        try:
            report = resolve_skill(skill_name, agent, working_dir, home)
        except KeyError as exc:
            error_console.print(
                f"Error: {exc.args[0]}",
                soft_wrap=True,
                markup=False,
                highlight=False,
                emoji=False,
            )
            raise typer.Exit(code=2) from None
        if as_json:
            _emit_json(report.to_dict())
            return
        render_why(report, console)
        return
    envelope = resolve_skill_for_agents(skill_name, working_dir, home)
    if as_json:
        _emit_json(envelope.to_dict())
        return
    render_why_envelope(envelope, console)


@app.command()
def agents(
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Emit machine-readable JSON."),
    ] = False,
) -> None:
    """List the known agent definitions and their precedence policy."""
    definitions = list_agents()
    if as_json:
        _emit_json(agents_payload(definitions))
        return
    render_agents(definitions, console)


@app.command()
def diff(
    skill_name: Annotated[str, typer.Argument(help="Skill name whose variants to diff.")],
    sandbox: Annotated[
        Path | None,
        typer.Option("--sandbox", help="Treat this directory as a mock $HOME."),
    ] = None,
    cwd: Annotated[
        Path | None,
        typer.Option("--cwd", help=_CWD_HELP),
    ] = None,
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Emit machine-readable JSON."),
    ] = False,
    side_by_side: Annotated[
        bool,
        typer.Option(
            "--side-by-side",
            help=(
                "Show the baseline and other copy in two columns; falls back to "
                "unified below 100 columns."
            ),
        ),
    ] = False,
) -> None:
    """Unified diff between the differing variants that share one name."""
    _apply_sandbox(sandbox)
    home = _effective_home()
    working_dir = _effective_cwd(cwd, sandbox)
    if sandbox is not None:
        _assert_inside_sandbox(working_dir, home)
    try:
        report = build_diff_report(skill_name, working_dir, home)
    except IncompleteTreeError as exc:
        error_console.print(
            f"Error: {exc}",
            soft_wrap=True,
            markup=False,
            highlight=False,
            emoji=False,
        )
        raise typer.Exit(code=int(ExitCode.USAGE)) from None
    if as_json:
        _emit_json(report.to_dict())
        return
    render_diff(report, console, side_by_side=side_by_side)


@app.command()
def doctor(
    sandbox: Annotated[
        Path | None,
        typer.Option("--sandbox", help="Treat this directory as a mock $HOME."),
    ] = None,
    cwd: Annotated[
        Path | None,
        typer.Option("--cwd", help=_CWD_HELP),
    ] = None,
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Emit machine-readable JSON."),
    ] = False,
    suggest: Annotated[
        bool,
        typer.Option("--suggest", help="Show suggested fixes and manual inspection notices."),
    ] = False,
    fail_on: Annotated[
        FailOn,
        typer.Option("--fail-on", help=fail_on_help()),
    ] = FailOn.NEVER,
) -> None:
    """Check skill hygiene: broken links, bad frontmatter, budget risks."""
    _apply_sandbox(sandbox)
    home = _effective_home()
    working_dir = _effective_cwd(cwd, sandbox)
    if sandbox is not None:
        _assert_inside_sandbox(working_dir, home)
    # The CLI goes through the live adapter (system.py) so the OSError-
    # guarded bridge is the production path, not a test-only helper.
    report = run_doctor(cwd=working_dir)
    if as_json:
        _emit_json(report.to_dict())
    else:
        render_doctor(report, console, suggest=suggest)
    _finish(tuple(finding.severity for finding in report.findings), fail_on)


@app.command()
def compare(
    agents: Annotated[
        list[str],
        typer.Option("--agent", help="Agent id to compare. Pass exactly two."),
    ],
    sandbox: Annotated[
        Path | None,
        typer.Option("--sandbox", help="Treat this directory as a mock $HOME."),
    ] = None,
    cwd: Annotated[
        Path | None,
        typer.Option("--cwd", help=_CWD_HELP),
    ] = None,
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Emit machine-readable JSON."),
    ] = False,
) -> None:
    """Compare which skills two agents can reach: shared, diverged, one-sided."""
    if len(agents) != 2:
        raise typer.BadParameter(
            f"pass --agent exactly twice (two agents to compare); got {len(agents)}."
        )
    _apply_sandbox(sandbox)
    home = _effective_home()
    working_dir = _effective_cwd(cwd, sandbox)
    if sandbox is not None:
        _assert_inside_sandbox(working_dir, home)
    try:
        report = run_compare(agents[0], agents[1], cwd=working_dir)
    except (KeyError, ValueError) as exc:
        error_console.print(
            f"Error: {exc.args[0]}",
            soft_wrap=True,
            markup=False,
            highlight=False,
            emoji=False,
        )
        raise typer.Exit(code=2) from None
    if as_json:
        _emit_json(report.to_dict())
        return
    render_compare(report, console)


@app.command()
def matrix(
    sandbox: Annotated[
        Path | None,
        typer.Option("--sandbox", help="Treat this directory as a mock $HOME."),
    ] = None,
    cwd: Annotated[
        Path | None,
        typer.Option("--cwd", help=_CWD_HELP),
    ] = None,
    agent: Annotated[
        list[str] | None,
        typer.Option(
            "--agent",
            help="Limit columns to this known agent id. Repeatable; registry order is kept.",
        ),
    ] = None,
    only_diverged: Annotated[
        bool,
        typer.Option("--only-diverged", help="Keep only rows where two reachable agents differ."),
    ] = False,
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Emit machine-readable JSON."),
    ] = False,
) -> None:
    """Show one state table: every skill copy against every detected agent."""
    _apply_sandbox(sandbox)
    home = _effective_home()
    working_dir = _effective_cwd(cwd, sandbox)
    if sandbox is not None:
        _assert_inside_sandbox(working_dir, home)
    try:
        report = run_matrix(working_dir, agent_ids=agent, only_diverged=only_diverged)
    except (KeyError, ValueError) as exc:
        error_console.print(
            _safe(f"Error: {exc.args[0]}"),
            soft_wrap=True,
            markup=False,
            highlight=False,
            emoji=False,
        )
        raise typer.Exit(code=int(ExitCode.USAGE)) from None
    if as_json:
        _emit_json(report.to_dict())
        return
    render_matrix(report, console)


@app.command()
def changes(
    against: Annotated[
        Path,
        typer.Option("--against", help="Saved report JSON file to compare against."),
    ],
    sandbox: Annotated[
        Path | None,
        typer.Option("--sandbox", help="Treat this directory as a mock $HOME."),
    ] = None,
    cwd: Annotated[
        Path | None,
        typer.Option("--cwd", help=_CWD_HELP),
    ] = None,
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Emit machine-readable JSON."),
    ] = False,
) -> None:
    """Compare the current machine with a report saved earlier."""
    _apply_sandbox(sandbox)
    home = _effective_home()
    working_dir = _effective_cwd(cwd, sandbox)
    if sandbox is not None:
        _assert_inside_sandbox(working_dir, home)
    try:
        report = run_changes(against, cwd=working_dir)
    except (BaselineReportError, KeyError, ValueError) as exc:
        error_console.print(
            _safe(f"Error: {exc.args[0]}"),
            soft_wrap=True,
            markup=False,
            highlight=False,
            emoji=False,
        )
        raise typer.Exit(code=int(ExitCode.USAGE)) from None
    if as_json:
        _emit_json(report.to_dict())
        return
    render_changes(report, console)


@app.command()
def search(
    query: Annotated[
        str,
        typer.Argument(
            help=(
                "Words to look for in skill names, descriptions and SKILL.md text. "
                "A query starting with '-' goes after '--'."
            )
        ),
    ],
    agent: Annotated[
        str | None,
        typer.Option("--agent", help="Only skills this agent can reach, with its state."),
    ] = None,
    phrase: Annotated[
        bool,
        typer.Option("--phrase", help="Match the query as one exact case-insensitive phrase."),
    ] = False,
    fuzzy: Annotated[
        bool,
        typer.Option(
            "--fuzzy",
            help="Allow one insertion, deletion, substitution or adjacent swap per word.",
        ),
    ] = False,
    max_payload_bytes: Annotated[
        int | None,
        typer.Option(
            "--max-payload-bytes",
            help=(
                "Refuse to search a home whose skill payload exceeds this many bytes "
                f"(default {DEFAULT_MAX_SNAPSHOT_BYTES}). 0 disables the limit."
            ),
        ),
    ] = None,
    sandbox: Annotated[
        Path | None,
        typer.Option("--sandbox", help="Treat this directory as a mock $HOME."),
    ] = None,
    cwd: Annotated[
        Path | None,
        typer.Option("--cwd", help=_CWD_HELP),
    ] = None,
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Emit machine-readable JSON."),
    ] = False,
) -> None:
    """Find skills by name, description or SKILL.md text, ranked in that order."""
    if phrase and fuzzy:
        error_console.print(
            "Error: --phrase cannot be combined with --fuzzy.",
            soft_wrap=True,
            markup=False,
            highlight=False,
            emoji=False,
        )
        raise typer.Exit(code=int(ExitCode.USAGE))
    payload_limit = DEFAULT_MAX_SNAPSHOT_BYTES if max_payload_bytes is None else max_payload_bytes
    if payload_limit < 0:
        error_console.print(
            "Error: --max-payload-bytes must be 0 (no limit) or a positive byte count.",
            soft_wrap=True,
            markup=False,
            highlight=False,
            emoji=False,
        )
        raise typer.Exit(code=int(ExitCode.USAGE))
    _apply_sandbox(sandbox)
    home = _effective_home()
    working_dir = _effective_cwd(cwd, sandbox)
    if sandbox is not None:
        _assert_inside_sandbox(working_dir, home)
    try:
        report = run_search(
            query,
            cwd=working_dir,
            agent_id=agent,
            max_payload_bytes=payload_limit,
            phrase=phrase,
            fuzzy=fuzzy,
        )
    except SearchRefused as exc:
        error_console.print(
            f"Error: {exc}",
            soft_wrap=True,
            markup=False,
            highlight=False,
            emoji=False,
        )
        raise typer.Exit(code=int(ExitCode.USAGE)) from None
    except (KeyError, ValueError) as exc:
        error_console.print(
            f"Error: {exc.args[0]}",
            soft_wrap=True,
            markup=False,
            highlight=False,
            emoji=False,
        )
        raise typer.Exit(code=int(ExitCode.USAGE)) from None
    if as_json:
        _emit_json(report.to_dict())
        return
    render_search(report, console)


@app.command()
def report(
    sandbox: Annotated[
        Path | None,
        typer.Option("--sandbox", help="Treat this directory as a mock $HOME."),
    ] = None,
    cwd: Annotated[
        Path | None,
        typer.Option("--cwd", help=_CWD_HELP),
    ] = None,
    output_format: Annotated[
        str,
        typer.Option("--format", help="Report format: 'md' or 'html'."),
    ] = "md",
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Emit one combined machine-readable JSON document."),
    ] = False,
    output: Annotated[
        Path | None,
        typer.Option("--output", help="Write the report to this new file instead of stdout."),
    ] = None,
    agents: Annotated[
        list[str] | None,
        typer.Option("--agent", help="Agent id to compare. Pass zero or exactly twice."),
    ] = None,
) -> None:
    """Export one shareable diagnostic report: agents, scan, doctor and compare."""
    if output_format not in ("md", "html"):
        raise typer.BadParameter(
            f"unsupported --format '{output_format}'; only 'md' and 'html' are supported "
            "(use --json for JSON)."
        )

    selected = list(agents or ())
    if len(selected) not in (0, 2):
        raise typer.BadParameter(
            "pass --agent zero times (no compare) or exactly twice (two agents to compare); "
            f"got {len(selected)}."
        )

    compare_agents: tuple[str, str] | None = None
    registry: dict[str, AgentDefinition] | None = None
    if selected:
        registry = load_registry()
        try:
            validate_compare_agents(selected[0], selected[1], registry)
        except (KeyError, ValueError) as exc:
            error_console.print(
                f"Error: {exc.args[0]}",
                soft_wrap=True,
                markup=False,
                highlight=False,
                emoji=False,
            )
            raise typer.Exit(code=int(ExitCode.USAGE)) from None
        compare_agents = (selected[0], selected[1])

    if output is not None:
        try:
            output_problem = _report_output_problem(output)
        except OSError as exc:
            output_problem = f"could not inspect --output {output}: {exc}"
        if output_problem is not None:
            error_console.print(
                f"Error: {output_problem}",
                soft_wrap=True,
                markup=False,
                highlight=False,
                emoji=False,
            )
            raise typer.Exit(code=int(ExitCode.USAGE))

    _apply_sandbox(sandbox)
    home = _effective_home()
    working_dir = _effective_cwd(cwd, sandbox)
    if sandbox is not None:
        _assert_inside_sandbox(working_dir, home)

    try:
        model = run_report(
            cwd=working_dir,
            compare_agents=compare_agents,
            registry=registry,
        )
    except (KeyError, ValueError) as exc:
        error_console.print(
            f"Error: {exc.args[0]}",
            soft_wrap=True,
            markup=False,
            highlight=False,
            emoji=False,
        )
        raise typer.Exit(code=int(ExitCode.USAGE)) from None

    if as_json:
        text = dumps(model.to_dict())
    elif output_format == "html":
        text = html_text(model, paths.display)
    else:
        text = markdown_text(model, paths.display)
    data = (text + "\n").encode("utf-8")
    if output is not None:
        try:
            # A destination can appear while discovery runs.
            with output.open("xb") as destination:
                destination.write(data)
        except OSError as exc:
            error_console.print(
                f"Error: could not write the report: {exc}",
                soft_wrap=True,
                markup=False,
                highlight=False,
                emoji=False,
            )
            raise typer.Exit(code=int(ExitCode.USAGE)) from None
        return
    _emit_report_bytes(data)


if __name__ == "__main__":  # pragma: no cover
    app()
