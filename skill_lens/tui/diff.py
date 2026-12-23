"""Read-only unified Diff screen for Skill Lens (Assignment U5).

Specification reference: ``FULL_SCREEN_TUI.md`` §8.2, §8.5, §9.1, Step 5,
§21.5–21.7 and §22 U5.

The screen shows the :class:`~skill_lens.models.diff.DiffReport` the session
already owns for one canonical installation key. It never walks files, re-groups
entries or re-compares copies: the unified hunks, the baseline choice, the
truncation totals and the binary decisions all come from the model, and every
sentence comes from the shared plain helpers in :mod:`skill_lens.presentation`
so the CLI and this screen cannot drift apart.

Report ownership follows the U4 convention exactly. The screen owns at most one
complete :class:`~skill_lens.tui.session.ViewRequest` for ``(key,)``; it peeks at
the controller cache first, refuses to redraw over an identical request, and
dispatches only on a true miss.
"""

from __future__ import annotations

import contextlib
import os
from typing import ClassVar, Protocol, cast

from textual import events
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Vertical, VerticalScroll
from textual.content import Content
from textual.css.query import NoMatches
from textual.screen import Screen
from textual.timer import Timer
from textual.widget import Widget
from textual.widgets import Header, Static

from skill_lens.core.discovery import canonical_key
from skill_lens.core.exitcodes import ExitCode
from skill_lens.core.snapshot import snapshot_path
from skill_lens.core.snapshot_models import SessionSnapshot
from skill_lens.models import dumps
from skill_lens.models.diff import DiffCopy, DiffFile, DiffReport
from skill_lens.presentation import (
    BASELINE_LABEL,
    BINARY_MARKER,
    COPIES_LABEL,
    NOTE_LABEL,
    HeadingParts,
    NoticeParts,
    baseline_text,
    copy_body,
    copy_heading,
    copy_truncation_notice,
    file_notice,
    needs_listing,
    no_differences_message,
    not_found_message,
    report_truncation_notice,
    safe_display_text,
    unified_text,
)
from skill_lens.presentation.side_by_side import (
    SIDE_BY_SIDE_FALLBACK_NOTICE,
    SIDE_BY_SIDE_MIN_WIDTH,
    SideBySideLine,
    side_by_side_file_lines,
)
from skill_lens.tui import clipboard
from skill_lens.tui.help import HelpContext, HelpRow
from skill_lens.tui.json_view import JsonView, session_explanation
from skill_lens.tui.session import ReportValue, SessionController, ViewName, ViewRequest
from skill_lens.tui.theme import KeyBar

_LOADING_TEXT = "Loading report…"
_NO_REPORT_TEXT = "No report available."


class _DiffHost(Protocol):
    """The small part of :class:`SkillLensApp` the Diff screen needs."""

    controller: SessionController

    def request_report(self, view: ViewName, arguments: tuple[str, ...]) -> ReportValue | None:
        """Return a cached report or start the existing report worker."""
        ...

    def close_diff(self, removal_notice: str | None = None) -> None:
        """Close the Diff screen and reconcile its origin."""
        ...

    def _update_ui(self) -> None:
        """Ask the host app to refresh its status/error presentation."""
        ...

    def action_refresh(self) -> None:
        """Request a session refresh."""
        ...


def _span(text: str, style: str) -> Content:
    """One literal fragment, styled only when a style is supplied."""
    if not style:
        return Content.from_text(text, markup=False)
    return Content.styled(text, style)


def _join_lines(lines: list[Content]) -> Content:
    """Join composed lines into one literal, multi-line :class:`Content`."""
    return Content("\n").join(lines)


def _heading_content(parts: HeadingParts) -> Content:
    """One copy heading: styled mark, literal path/Variant/scope, styled status."""
    return Content.assemble(
        _span(parts.mark, parts.style),
        " ",
        safe_display_text(parts.path),
        safe_display_text(parts.variant),
        f" ({safe_display_text(parts.scope)}, {safe_display_text(parts.parse_status)})",
        "  ",
        _span(safe_display_text(parts.status), parts.style),
    )


def _notice_content(notice: NoticeParts, *, indent: str = "") -> Content:
    """One notice banner: a styled label plus a literal body."""
    return Content.assemble(
        indent,
        _span(notice.label, notice.style),
        Content.from_text(notice.body, markup=False),
    )


def _side_by_side_content(row: SideBySideLine) -> Content:
    """One literal side-by-side row, with optional structural styling."""
    if row.kind == "header":
        return Content.styled(row.text, "bold")
    if row.kind == "hunk":
        return Content.styled(row.text, "cyan")
    if row.kind == "marker":
        return Content.styled(row.text, "yellow")
    return Content.from_text(row.text, markup=False)


def _hunk_line(text: str) -> Content:
    """One unified-diff line, coloured by its marker but never re-worded."""
    if text.startswith("+++") or text.startswith("---"):
        return Content.styled(text, "bold")
    if text.startswith("+"):
        return Content.styled(text, "green")
    if text.startswith("-"):
        return Content.styled(text, "red")
    if text.startswith("@@"):
        return Content.styled(text, "cyan")
    return Content.from_text(text, markup=False)


def _entry_name(snapshot: SessionSnapshot, key: str) -> str | None:
    """The captured folder name for one canonical key, or ``None`` when absent."""
    for row in snapshot.scan.skills:
        if row.canonical_path == key:
            return row.name
    return None


def _copy_plain_text(copy: DiffCopy, *, baseline_exists: bool, snapshot: SessionSnapshot) -> str:
    """One copy block exactly as the screen's ``#diff-content`` renders it."""
    parts = copy_heading(
        copy,
        baseline_exists=baseline_exists,
        display_path=snapshot_path(snapshot, copy.path),
    )
    lines = [
        f"{parts.mark} {parts.path}{parts.variant} "
        f"({parts.scope}, {parts.parse_status})  {parts.status}"
    ]
    body = copy_body(copy, baseline_exists=baseline_exists)
    if body is not None:
        lines.append(f"  {body}")
    else:
        for file in copy.files:
            marker = f" {BINARY_MARKER}" if file.is_binary else ""
            lines.append(f"  {file.path} {file.change.value}{marker}")
            notice = file_notice(file)
            if notice is not None:
                lines.append(f"    {notice}")
            else:
                lines.extend(unified_text(file).split("\n"))
    truncation = copy_truncation_notice(copy)
    if truncation is not None:
        lines.append(f"  {truncation.label}{truncation.body}")
    return "\n".join(lines)


def diff_plain_text(report: DiffReport, snapshot: SessionSnapshot) -> str:
    """The one-string ``y`` recipe for an accepted Diff report.

    Blocks follow the screen's mount order and are joined by one blank line;
    only the copy heading and summary paths are snapshot-mapped, while per-file
    paths stay exactly as the report stores them.
    """
    if not report.found:
        return not_found_message(report)

    blocks: list[str] = []
    baseline = next((copy for copy in report.copies if copy.is_baseline), None)
    display = snapshot_path(snapshot, baseline.path) if baseline is not None else None
    blocks.append(
        f"{COPIES_LABEL} {len(report.copies)}\n"
        f"{BASELINE_LABEL} {baseline_text(baseline, display_path=display)}"
    )

    listing_needed = True
    if not report.has_differences:
        notice = no_differences_message(report)
        blocks.append(f"{notice.label}{notice.body}")
        listing_needed = needs_listing(report)

    if listing_needed:
        baseline_exists = report.baseline_path is not None
        for copy in report.copies:
            blocks.append(
                _copy_plain_text(copy, baseline_exists=baseline_exists, snapshot=snapshot)
            )
        truncation = report_truncation_notice(report)
        if truncation is not None:
            blocks.append(f"{truncation.label}{truncation.body}")

    if report.baseline_path is not None:
        blocks.append("\n".join(f"{NOTE_LABEL} {note}" for note in report.notes))
    return "\n\n".join(blocks)


class DiffScreen(Screen[None]):
    """Read-only unified diff between the copies that share one folder name."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "back", "Back", show=True),
        Binding("backspace", "back", "Back", show=False),
        Binding("J", "toggle_json", "JSON", show=True),
        Binding("s", "toggle_side_by_side", "Side-by-side", show=True),
        Binding("y", "copy", "Copy", show=True),
        Binding("q", "app.quit", "Quit", show=True),
        Binding("ctrl+c", "app.quit", "Quit", show=False, priority=True),
        Binding("r", "app.refresh", "Refresh", show=True),
    ]

    DEFAULT_CSS = """
    DiffScreen {
        layout: vertical;
        background: $background;
    }
    #diff-body {
        height: 1fr;
        padding: 0 2;
    }
    #diff-title {
        height: auto;
        color: $foreground;
    }
    #diff-status, #diff-error-details {
        height: auto;
        color: $muted;
    }
    #diff-status {
        background: $surface;
    }
    #copy-notice {
        display: none;
        height: auto;
        padding: 0 2;
        color: $secondary;
    }
    #diff-error-details {
        color: $error;
    }
    .diff-block {
        margin-bottom: 1;
    }
    #diff-content {
        width: 1fr;
        height: auto;
    }
    DiffScreen #diff-json {
        display: none;
    }
    DiffScreen.json-mode #diff-json {
        display: block;
    }
    DiffScreen.json-mode #diff-body {
        height: auto;
    }
    DiffScreen.json-mode #diff-title,
    DiffScreen.json-mode #diff-content,
    DiffScreen.json-mode #diff-error-details {
        display: none;
    }
    """

    def __init__(self, key: str) -> None:
        super().__init__()
        self._key = key
        self._captured_name: str | None = None
        self._report: DiffReport | None = None
        self._owned_request: ViewRequest | None = None
        self._generation: int | None = None
        self._mounting = False
        self._json_mode = False
        self._side_by_side = False
        self._json_previous_focus: Widget | None = None
        self._json_previous_scroll = 0
        self._copy_notice_timer: Timer | None = None
        self._rendered_context: tuple[object, ...] | None = None
        self._suspended = False
        self._help_focus: Widget | None = None
        self._help_generation: int | None = None
        self._help_body_scroll = 0
        self._help_json_scroll = 0

    # -- host integration ---------------------------------------------------

    @property
    def _host(self) -> _DiffHost:
        return cast(_DiffHost, self.app)

    def _controller_or_none(self) -> SessionController | None:
        return getattr(self._host, "controller", None)

    @property
    def opening_key(self) -> str:
        """The canonical installation key this screen was opened for."""
        return self._key

    @property
    def json_mode(self) -> bool:
        """True while the raw JSON view replaces the ordinary report."""
        return self._json_mode

    @property
    def side_by_side(self) -> bool:
        """True when the operator selected the two-column Diff view."""
        return self._side_by_side

    def _content_width(self) -> int:
        """Available content columns inside ``#diff-body``'s 2-cell padding."""
        return max(0, self.size.width - 4)

    @property
    def side_by_side_active(self) -> bool:
        """True when side-by-side is selected and the content area is wide enough."""
        return (
            self._side_by_side
            and not self._json_mode
            and self._content_width() >= SIDE_BY_SIDE_MIN_WIDTH
        )

    @property
    def report(self) -> DiffReport | None:
        """The report this screen currently owns, if any."""
        return self._report

    # -- lifecycle ----------------------------------------------------------

    def compose(self) -> ComposeResult:
        yield Header()
        # Every line of Diff metadata sits inside the report's own scroll area: a
        # valid but very long skill name or captured path must never be able to
        # push the report body (or the footer) off the screen. Scrolling reaches
        # the metadata above the report instead of hiding either of them.
        with VerticalScroll(id="diff-body"):
            yield Static("", id="diff-title", markup=False)
            yield Static("", id="diff-status", markup=False)
            yield Static("", id="diff-error-details", markup=False)
            yield Vertical(id="diff-content")
        yield Static("", id="copy-notice", markup=False)
        yield JsonView(id="diff-json")
        yield KeyBar()

    def on_mount(self) -> None:
        body = self._body_or_none()
        if body is not None:
            body.focus()
        self._mounting = True
        try:
            self.sync_from_controller()
        finally:
            self._mounting = False

    def on_screen_suspend(self) -> None:
        """A covering screen (Help) starts: suspend this screen's own work."""
        self._dismiss_copy_notice()
        self.suspend_help()

    def on_screen_resume(self) -> None:
        """The covering screen closed: reconcile once and restore the view."""
        self.resume_help()

    # -- Help overlay -------------------------------------------------------

    def help_context(self) -> HelpContext:
        """Describe whether this Diff is ordinary or raw JSON."""
        rows: list[HelpRow] = []
        notes: list[str] = []
        if self._json_mode:
            mode = "raw JSON view"
            focus = "JSON document"
            view = self._json_view_or_none()
            rows.extend(
                [
                    HelpRow(
                        "↑ ↓ / PageUp / PageDown / Home / End",
                        "Scroll the canonical diff JSON document.",
                    ),
                    HelpRow(
                        "y",
                        "Copy the displayed raw JSON document to the terminal clipboard."
                        if view is not None and view.shows_document
                        else "Copies nothing while this JSON view shows an explanation;"
                        " an accepted report is needed first.",
                    ),
                    HelpRow(
                        "J / Esc / Backspace",
                        "Return to the ordinary Diff. Esc and Backspace leave JSON"
                        " first, then the next Back returns to the origin screen.",
                    ),
                    HelpRow(
                        "r",
                        "Refresh the captured session; this document changes only when"
                        " a new capture is accepted.",
                    ),
                ]
            )
            notes.append("The diff report body and metadata are hidden while JSON is shown.")
        else:
            if self._side_by_side and self._content_width() >= SIDE_BY_SIDE_MIN_WIDTH:
                mode = "side-by-side diff"
            elif self._side_by_side:
                mode = "unified diff (side-by-side needs 100 available columns)"
            else:
                mode = "unified diff"
            focus = "report body"
            rows.extend(
                [
                    HelpRow(
                        "↑ ↓ / PageUp / PageDown / Home / End",
                        "Scroll the report metadata and diff.",
                    ),
                    HelpRow(
                        "J",
                        "Toggle the canonical diff --json report for this installation.",
                    ),
                    HelpRow(
                        "s",
                        "Toggle the side-by-side view; below 100 available columns"
                        " it shows one notice and the unified view.",
                    ),
                    HelpRow(
                        "y",
                        "Copy the whole report as plain text: the summary, every copy,"
                        " file notices, truncation totals and notes.",
                    ),
                    HelpRow(
                        "Esc / Backspace",
                        "Return to the screen that opened Diff (Home or Why). If JSON is"
                        " shown, leave JSON first.",
                    ),
                ]
            )
            if self._report is None and self._owned_request is not None:
                notes.append("The captured Diff report is still loading.")
            elif self._report is not None and not self._report.found:
                notes.append(
                    "The captured model found no eligible copies; its exact"
                    " not-found answer is shown and stays scrollable."
                )
        notes.append(clipboard.CLIPBOARD_LIMITATION)
        return HelpContext("Diff", mode, focus, tuple(rows), tuple(notes))

    def suspend_help(self) -> None:
        """Cancel only this screen's still-owned token and remember its view."""
        if self._suspended:
            return
        self._suspended = True
        controller = self._controller_or_none()
        snapshot = controller.current if controller is not None else None
        self._help_generation = snapshot.generation if snapshot is not None else None
        self._help_focus = self.app.focused
        body = self._body_or_none()
        self._help_body_scroll = int(body.scroll_offset.y) if body is not None else 0
        view = self._json_view_or_none()
        self._help_json_scroll = int(view.scroll_offset.y) if view is not None else 0
        self._cancel_owned_token()

    def resume_help(self) -> None:
        """Reconcile the revealed Diff once, then restore focus and scroll."""
        if not self.is_mounted:
            self._suspended = False
            return
        try:
            if self.app.screen is not self:
                return
        except Exception:  # pragma: no cover - only during teardown
            return
        self._suspended = False
        if self.sync_from_controller():
            return
        if not self.is_mounted:
            return
        controller = self._controller_or_none()
        if controller is None:
            return
        current = controller.current
        same_generation = self._help_generation == (
            current.generation if current is not None else None
        )
        if self._report is None:
            active = controller.active_requests.get("diff")
            if self._owned_request is not None and active != self._owned_request:
                self._owned_request = None
            if self._owned_request is None and not controller.is_failed:
                self._request_report()
        self._restore_help_view(same_generation)

    def _restore_help_view(self, same_generation: bool) -> None:
        target = self._help_focus
        if target is not None and target.can_focus and target.is_mounted and target.display:
            target.focus()
        else:
            body = self._body_or_none()
            if body is not None:
                body.focus()
        if not same_generation:
            return
        if self._json_mode:
            view = self._json_view_or_none()
            if view is not None and self._help_json_scroll:
                self.call_after_refresh(self._scroll_help_widget, view, self._help_json_scroll)
        elif self._help_body_scroll:
            body = self._body_or_none()
            if body is not None:
                self.call_after_refresh(self._scroll_help_widget, body, self._help_body_scroll)

    def _scroll_help_widget(self, widget: Widget, offset: int) -> None:
        if not self.is_mounted or self._suspended:
            return
        try:
            if self.app.screen is not self:
                return
        except Exception:  # pragma: no cover - only during teardown
            return
        widget.scroll_to(y=offset, animate=False)

    def _copy_text(self, text: str, message: str) -> None:
        """Emit one OSC 52 copy or show the decision's exact fallback notice."""
        decision = clipboard.copy_decision(text, os.environ)
        if decision is clipboard.CopyDecision.SENT:
            self.app.copy_to_clipboard(text)
            self._show_copy_notice(message)
        elif decision is clipboard.CopyDecision.BLOCKED:
            self._show_copy_notice("Clipboard not supported in this terminal")
        else:
            self._show_copy_notice("Too large to copy via terminal clipboard")

    def _show_copy_notice(self, message: str) -> None:
        """Replace any previous notice and restart its one-shot timer."""
        self._dismiss_copy_notice()
        with contextlib.suppress(NoMatches):
            notice = self.query_one("#copy-notice", Static)
            notice.update(message)
            notice.display = True
        self._copy_notice_timer = self.set_timer(
            clipboard.COPY_NOTICE_SECONDS, self._expire_copy_notice
        )

    def _expire_copy_notice(self) -> None:
        self._copy_notice_timer = None
        with contextlib.suppress(NoMatches):
            notice = self.query_one("#copy-notice", Static)
            notice.update("")
            notice.display = False

    def _dismiss_copy_notice(self) -> None:
        """Clear the notice and stop a pending timer, if any."""
        timer = self._copy_notice_timer
        self._copy_notice_timer = None
        if timer is not None:
            timer.stop()
        with contextlib.suppress(NoMatches):
            notice = self.query_one("#copy-notice", Static)
            notice.update("")
            notice.display = False

    def _focus_if_active(self, widget: Widget | None) -> None:
        """Complete a deferred focus only while this Diff is still active."""
        if widget is None or not self.is_mounted:
            return
        try:
            if self.app.screen is not self:
                return
        except Exception:  # pragma: no cover - only during teardown
            return
        if self._suspended or not widget.can_focus or not widget.is_mounted:
            return
        if not widget.display:
            return
        widget.focus()

    def on_unmount(self) -> None:
        self._dismiss_copy_notice()
        self._cancel_owned_token()

    def on_resize(self, event: events.Resize) -> None:
        """Re-evaluate side-by-side using the new available width, no recompute."""
        del event
        if self.is_mounted:
            self._render_body()

    # -- synchronization ----------------------------------------------------

    def sync_from_controller(self) -> bool:
        """Reconcile the screen with the controller's published session.

        Returns True when the screen asked the host to close it because its
        opening installation disappeared from a newly published capture.
        """
        if not self.is_mounted and not self._mounting:
            return False
        if self._suspended:
            return False
        controller = self._controller_or_none()
        if controller is None:
            return False
        snapshot = controller.current
        if snapshot is None:
            self._report = None
            self._update_display()
            return False

        if self._captured_name is None:
            self._captured_name = _entry_name(snapshot, self._key)

        if snapshot.generation != self._generation:
            current_keys = {canonical_key(entry) for entry in snapshot.index.entries}
            if self._key not in current_keys:
                # Pop this screen first; the origin is the only screen allowed to
                # report the removal, and it does that when it becomes active.
                self._host.close_diff(removal_notice=self._removal_notice())
                return True
            self._generation = snapshot.generation
            # Drop the previous generation's report (and its JSON text) before
            # anything asks for the new generation's report.
            self._owned_request = None
            self._report = None
            self._rendered_context = None
            self._update_display()
            self._request_report()
            return False

        self._update_display()
        return False

    def _removal_notice(self) -> str:
        """The plain removal message for this screen's opening installation."""
        name = self._captured_name
        if name and name != self._key:
            return f"Installation '{name}' ({self._key}) was removed during refresh."
        return f"Installation '{self._key}' was removed during refresh."

    # -- report ownership ---------------------------------------------------

    def _request_report(self) -> None:
        """Request the Diff report for the opening key, or keep the current token.

        This is the U4 sequence: cached report first, then a full owned-token
        comparison so a plain redraw never re-dispatches, then a true miss.
        """
        if self._suspended:
            return
        controller = self._controller_or_none()
        if controller is None or controller.current is None:
            return
        current_keys = {canonical_key(entry) for entry in controller.current.index.entries}
        if self._key not in current_keys:
            self._host.close_diff(removal_notice=self._removal_notice())
            return

        arguments = (self._key,)
        cached = controller.get_cached_report("diff", arguments)
        if isinstance(cached, DiffReport):
            self._report = cached
            self._owned_request = None
            self._update_display()
            return

        active = controller.active_requests.get("diff")
        if (
            self._owned_request is not None
            and active is not None
            and active == self._owned_request
            and active.arguments == arguments
            and active.generation == controller.current.generation
        ):
            return

        self._cancel_owned_token()
        result = self._host.request_report("diff", arguments)
        if isinstance(result, DiffReport):
            self._report = result
            self._owned_request = None
            self._update_display()
            return

        active_now = controller.active_requests.get("diff")
        if (
            active_now is not None
            and active_now.arguments == arguments
            and active_now.generation == controller.current.generation
        ):
            self._owned_request = active_now
            self._report = None
        self._update_display()

    def _cancel_owned_token(self) -> None:
        """Cancel this screen's own Diff request, and only if it still owns it."""
        owned = self._owned_request
        self._owned_request = None
        if owned is None:
            return
        controller = self._controller_or_none()
        if controller is None:
            return
        active = controller.active_requests.get("diff")
        if active is not None and active == owned:
            controller.invalidate_view("diff")

    def note_report_outcome(
        self,
        view: ViewName,
        request_id: int,
        generation: int,
        arguments: tuple[str, ...],
        *,
        accepted: bool,
        report: ReportValue | None = None,
        error: Exception | None = None,
    ) -> None:
        """Consume an accepted Diff result, or merely wake after a rejection."""
        if not self.is_mounted or self._suspended or view != "diff":
            return
        controller = self._controller_or_none()
        if controller is None:
            return
        owned = self._owned_request
        if owned is None:
            return
        identity_matches = (
            owned.request_id == request_id
            and owned.generation == generation
            and owned.view == view
            and owned.arguments == arguments
        )
        if identity_matches:
            if accepted:
                self._report = report if isinstance(report, DiffReport) else None
                self._owned_request = None
                self._update_display()
            else:
                active = controller.active_requests.get("diff")
                if active is None or active != owned:
                    self._owned_request = None
                self._update_display()
                self._request_report()
        elif not accepted:
            # Rejected data for someone else's token must never clear or mark
            # the newer owned token.
            pass

    # -- display ------------------------------------------------------------

    def _update_display(self) -> None:
        self._refresh_title()
        self._refresh_status()
        self._render_body()
        self._refresh_json()

    def _refresh_title(self) -> None:
        title = self.query_one("#diff-title", Static)
        controller = self._controller_or_none()
        snapshot = controller.current if controller is not None else None
        report = self._report
        if report is not None and report.found:
            name = report.skill_name
        else:
            name = self._captured_name or self._key
        installation = snapshot_path(snapshot, self._key) if snapshot is not None else self._key
        title.update(
            Content("\n").join(
                [
                    Content.styled(f"Diff: '{name}'", "bold"),
                    Content.styled(f"Installation: {installation}", "dim"),
                ]
            )
        )

    def _refresh_status(self) -> None:
        """Show the session state, keeping old content visible while a refresh runs."""
        controller = self._controller_or_none()
        status_widget = self.query_one("#diff-status", Static)
        error_widget = self.query_one("#diff-error-details", Static)
        if controller is None:
            status_widget.update(Content.from_text("No session captured.", markup=False))
            error_widget.update(Content.from_text("", markup=False))
            return
        status_widget.update(Content.from_text(session_explanation(controller), markup=False))
        details = (
            controller.last_error_details
            if controller.status == "error" and controller.last_error_details
            else ""
        )
        error_widget.update(Content.from_text(details, markup=False))

    def _placeholder_text(self) -> str:
        controller = self._controller_or_none()
        if controller is None:
            return _NO_REPORT_TEXT
        if controller.current is None:
            return session_explanation(controller)
        if self._owned_request is not None:
            return _LOADING_TEXT
        return _NO_REPORT_TEXT

    def _render_body(self) -> None:
        """Mount the report's summary, copies, truncation totals and notes."""
        container = self.query_one("#diff-content", Vertical)
        width = self._content_width()
        active_side_by_side = self.side_by_side_active
        context = (
            id(self._report) if self._report is not None else None,
            self._generation,
            self._placeholder_text() if self._report is None else "",
            self._side_by_side,
            active_side_by_side,
            width,
        )
        if self._rendered_context == context:
            return
        container.remove_children()
        report = self._report
        controller = self._controller_or_none()
        snapshot = controller.current if controller is not None else None

        if report is None or snapshot is None:
            container.mount(
                Static(
                    Content.from_text(self._placeholder_text(), markup=False),
                    markup=False,
                )
            )
            self._rendered_context = context
            return

        if not report.found:
            container.mount(
                Static(
                    Content.from_text(not_found_message(report), markup=False),
                    classes="diff-block diff-not-found",
                    markup=False,
                )
            )
            self._rendered_context = context
            return

        blocks: list[Static] = [
            Static(
                self._summary_content(report, snapshot),
                classes="diff-block diff-summary",
                markup=False,
            )
        ]
        if self._side_by_side and report.has_differences and width < SIDE_BY_SIDE_MIN_WIDTH:
            blocks.append(
                Static(
                    _notice_content(SIDE_BY_SIDE_FALLBACK_NOTICE),
                    classes="diff-block diff-notice",
                    markup=False,
                )
            )
        show_notes = report.baseline_path is not None
        listing_needed = True
        if not report.has_differences:
            blocks.append(
                Static(
                    _notice_content(no_differences_message(report)),
                    classes="diff-block diff-notice",
                    markup=False,
                )
            )
            listing_needed = needs_listing(report)

        if listing_needed:
            baseline_exists = report.baseline_path is not None
            for copy in report.copies:
                blocks.append(
                    Static(
                        self._copy_content(
                            copy,
                            baseline_exists=baseline_exists,
                            snapshot=snapshot,
                            side_by_side=active_side_by_side,
                            width=width,
                        ),
                        classes="diff-block diff-copy",
                        markup=False,
                    )
                )
            truncation = report_truncation_notice(report)
            if truncation is not None:
                blocks.append(
                    Static(
                        _notice_content(truncation),
                        classes="diff-block diff-truncated",
                        markup=False,
                    )
                )
        if show_notes:
            blocks.append(
                Static(
                    self._notes_content(report),
                    classes="diff-block diff-notes",
                    markup=False,
                )
            )
        container.mount(*blocks)
        self._rendered_context = context

    def _summary_content(self, report: DiffReport, snapshot: SessionSnapshot) -> Content:
        baseline = next((copy for copy in report.copies if copy.is_baseline), None)
        display = snapshot_path(snapshot, baseline.path) if baseline is not None else None
        lines = [
            Content.assemble(Content.styled(COPIES_LABEL, "bold"), f" {len(report.copies)}"),
            Content.assemble(
                Content.styled(BASELINE_LABEL, "bold"),
                " ",
                Content.from_text(baseline_text(baseline, display_path=display), markup=False),
            ),
        ]
        return _join_lines(lines)

    def _copy_content(
        self,
        copy: DiffCopy,
        *,
        baseline_exists: bool,
        snapshot: SessionSnapshot,
        side_by_side: bool = False,
        width: int = SIDE_BY_SIDE_MIN_WIDTH,
    ) -> Content:
        parts = copy_heading(
            copy,
            baseline_exists=baseline_exists,
            display_path=snapshot_path(snapshot, copy.path),
        )
        lines: list[Content] = [_heading_content(parts)]
        body = copy_body(copy, baseline_exists=baseline_exists)
        if body is not None:
            lines.append(Content.assemble("  ", Content.from_text(body, markup=False)))
        else:
            for file in copy.files:
                lines.extend(self._file_lines(file, side_by_side=side_by_side, width=width))
        truncation = copy_truncation_notice(copy)
        if truncation is not None:
            lines.append(_notice_content(truncation, indent="  "))
        return _join_lines(lines)

    def _file_lines(
        self,
        file: DiffFile,
        *,
        side_by_side: bool = False,
        width: int = SIDE_BY_SIDE_MIN_WIDTH,
    ) -> list[Content]:
        marker = f" {BINARY_MARKER}" if file.is_binary else ""
        lines = [
            Content.assemble(
                "  ",
                Content.styled(safe_display_text(file.path), "bold"),
                " ",
                Content.styled(file.change.value, "yellow"),
                marker,
            )
        ]
        notice = file_notice(file)
        if notice is not None:
            lines.append(Content.assemble("    ", Content.from_text(notice, markup=False)))
            return lines
        if side_by_side:
            lines.extend(_side_by_side_content(row) for row in side_by_side_file_lines(file, width))
            return lines
        lines.extend(_hunk_line(text) for text in unified_text(file).split("\n"))
        return lines

    def _notes_content(self, report: DiffReport) -> Content:
        lines = [
            Content.assemble(Content.styled(NOTE_LABEL, "yellow"), f" {note}")
            for note in report.notes
        ]
        return _join_lines(lines)

    # -- raw JSON -----------------------------------------------------------

    def _refresh_json(self) -> None:
        """Keep the raw view bound to this screen's accepted report."""
        view = self.query_one("#diff-json", JsonView)
        controller = self._controller_or_none()
        if controller is None or controller.current is None:
            view.show_explanation(self._placeholder_text())
            return
        cached = controller.get_cached_report("diff", (self._key,))
        if isinstance(cached, DiffReport):
            view.show_document(dumps(cached.to_dict()))
            return
        if self._report is not None and self._generation == controller.current.generation:
            view.show_document(dumps(self._report.to_dict()))
            return
        view.show_explanation(self._placeholder_text())

    def action_toggle_json(self) -> None:
        """Toggle between the unified diff and its canonical JSON document."""
        if self._suspended:
            return
        if self._json_mode:
            self.leave_json_mode()
        else:
            self.enter_json_mode()

    def enter_json_mode(self) -> None:
        """Show the JSON document, remembering the ordinary focus and scroll."""
        if self._suspended or self._json_mode:
            return
        body = self._body_or_none()
        self._json_previous_focus = self.app.focused
        self._json_previous_scroll = body.scroll_offset.y if body is not None else 0
        self._json_mode = True
        self.add_class("json-mode")
        if body is not None:
            # The collapsed metadata strip stays visible for the status line, but
            # it must not become a Tab stop between the reader and the JSON pane.
            body.can_focus = False
        self._refresh_json()
        view = self._json_view_or_none()
        if view is not None:
            # Focus lands after the stylesheet has hidden the ordinary report.
            # A cover that arrives first keeps this deferred callback from
            # stealing focus.
            self.call_after_refresh(self._focus_if_active, view)

    def _json_view_or_none(self) -> JsonView | None:
        try:
            return self.query_one("#diff-json", JsonView)
        except NoMatches:
            return None

    def leave_json_mode(self) -> None:
        """Return to the ordinary report, restoring a valid focus and scroll."""
        if not self._json_mode:
            return
        self._json_mode = False
        self.remove_class("json-mode")
        # A resize while JSON was open rendered the hidden ordinary body using
        # JSON-suppressed side-by-side state; reconcile it now that JSON closed.
        self._render_body()
        body = self._body_or_none()
        if body is not None:
            body.can_focus = True
        self._restore_ordinary_focus()
        if self._json_previous_scroll:
            self.call_after_refresh(self._restore_body_scroll, self._json_previous_scroll)

    def _restore_ordinary_focus(self) -> None:
        previous = self._json_previous_focus
        self._json_previous_focus = None
        if previous is not None and previous.can_focus and previous.is_mounted and previous.display:
            previous.focus()
            return
        body = self._body_or_none()
        if body is not None:
            body.focus()

    def _restore_body_scroll(self, offset: int) -> None:
        body = self._body_or_none()
        if body is not None:
            body.scroll_to(y=offset, animate=False)

    def _body_or_none(self) -> VerticalScroll | None:
        try:
            return self.query_one("#diff-body", VerticalScroll)
        except NoMatches:
            return None

    # -- actions ------------------------------------------------------------

    def action_toggle_side_by_side(self) -> None:
        """Toggle the side-by-side preference without recomputing the report."""
        if self._suspended or self._json_mode:
            return
        self._side_by_side = not self._side_by_side
        self._render_body()

    def action_copy(self) -> None:
        """Copy the JSON document or the report's exact plain-text recipe."""
        if self._suspended:
            return
        if self._json_mode:
            view = self._json_view_or_none()
            if view is not None and view.shows_document and view.document is not None:
                self._copy_text(view.document, "Copied JSON")
            else:
                self._show_copy_notice("Nothing to copy yet.")
            return
        controller = self._controller_or_none()
        snapshot = controller.current if controller is not None else None
        report = self._report
        if report is None or snapshot is None:
            self._show_copy_notice("Nothing to copy yet.")
            return
        self._copy_text(diff_plain_text(report, snapshot), "Copied diff")

    def action_back(self) -> None:
        """Leave JSON mode first, otherwise return to the origin screen."""
        if self._suspended:
            return
        if self._json_mode:
            self.leave_json_mode()
            return
        self._host.close_diff()

    def action_quit(self) -> None:
        """Quit the application with the controller's exit code."""
        controller = self._controller_or_none()
        code = controller.close() if controller is not None else int(ExitCode.OK)
        self.app.exit(code, return_code=code)

    def action_refresh(self) -> None:
        """Request a session refresh through the host app."""
        self._host.action_refresh()


__all__ = ["DiffScreen"]
