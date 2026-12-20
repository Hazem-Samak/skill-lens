"""Read-only agent picker and captured pairwise comparison screen."""

from __future__ import annotations

import contextlib
import os
from typing import ClassVar, Literal, Protocol, cast

from textual import events
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.content import Content
from textual.css.query import NoMatches
from textual.screen import Screen
from textual.timer import Timer
from textual.widget import Widget
from textual.widgets import Button, DataTable, Header, Static

from skill_lens.core.compare import validate_compare_agents
from skill_lens.core.snapshot import snapshot_path
from skill_lens.core.snapshot_models import SessionSnapshot
from skill_lens.models import dumps
from skill_lens.models.compare import CompareReport
from skill_lens.presentation import COMPARE_EMPTY_TEXT, RELATION_LABEL, safe_display_text
from skill_lens.registry.loader import AgentDefinition
from skill_lens.tui import clipboard
from skill_lens.tui.help import HelpContext, HelpRow
from skill_lens.tui.json_view import JsonView, session_explanation
from skill_lens.tui.session import ReportValue, SessionController, ViewName, ViewRequest
from skill_lens.tui.theme import KeyBar

Pair = tuple[str, str]
_MIN_PATH_WIDTH = 10
_MIN_NAME_WIDTH = 12
_LOADING_TEXT = "Loading comparison…"
_NO_REPORT_TEXT = "No comparison report is available. Return to the picker and submit again."
_INTERNAL_ERROR_TEXT = "Error: Unexpected internal fault. Details in memory only."


class _CompareHost(Protocol):
    """The small application surface needed by Compare."""

    controller: SessionController

    def request_report(self, view: ViewName, arguments: tuple[str, ...]) -> ReportValue | None:
        """Return cached data or dispatch the existing report worker."""
        ...

    def close_compare(self, screen: CompareScreen) -> None:
        """Close this exact Compare screen instance and resume Home."""
        ...

    def _update_ui(self) -> None:
        """Refresh session status and then synchronize the active screen."""
        ...

    def action_refresh(self) -> None:
        """Request a session refresh."""
        ...


def _literal(text: str) -> Content:
    return Content.from_text(text, markup=False)


def _fit_cell(text: str, width: int) -> str:
    """Middle-truncate one cell so a table column never scrolls sideways."""
    if len(text) <= width:
        return text
    if width <= 1:
        return "…" if width else ""
    head = (width - 1) // 2
    tail = width - 1 - head
    return f"{text[:head]}…{text[-tail:]}"


def _name_by_id(agents: tuple[AgentDefinition, ...], agent_id: str | None) -> str | None:
    if agent_id is None:
        return None
    agent = next((item for item in agents if item.id == agent_id), None)
    return agent.name if agent is not None else None


class CompareScreen(Screen[None]):
    """Pick two captured agent definitions and view their existing comparison."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("up", "cursor_up", "Up", show=False),
        Binding("down", "cursor_down", "Down", show=False),
        Binding("j", "cursor_down", "Down", show=False),
        Binding("k", "cursor_up", "Up", show=False),
        Binding("escape", "back", "Back", show=True),
        Binding("backspace", "back", "Back", show=False),
        Binding("J", "toggle_json", "JSON", show=True),
        Binding("y", "copy", "Copy", show=True),
        Binding("q", "app.quit", "Quit", show=True),
        Binding("ctrl+c", "app.quit", "Quit", show=False, priority=True),
        Binding("r", "app.refresh", "Refresh", show=True),
    ]

    DEFAULT_CSS = """
    CompareScreen {
        layout: vertical;
        background: $background;
    }
    #compare-title {
        height: 1;
        padding: 0 2;
        color: $muted;
        text-style: bold;
        text-align: center;
    }
    #compare-picker {
        height: 1fr;
        padding: 0 1;
    }
    #compare-columns {
        height: 1fr;
        layout: horizontal;
    }
    .compare-column {
        width: 1fr;
        height: 1fr;
    }
    #compare-column-b {
        border-left: solid $rule;
        padding-left: 1;
    }
    .compare-column-title {
        height: 1;
        padding: 0 1;
        background: $panel;
        color: $secondary;
        text-style: bold;
    }
    #compare-a-table, #compare-b-table {
        height: 1fr;
        border: round $rule;
        padding: 0 1;
    }
    #compare-selection, #compare-registry-message, #compare-input-error {
        height: auto;
        padding: 0 2;
    }
    #compare-selection {
        color: $muted;
    }
    #compare-registry-message, #compare-input-error {
        color: $warning;
    }
    #copy-notice {
        display: none;
        height: auto;
        padding: 0 2;
        color: $secondary;
    }
    #compare-submit {
        width: auto;
        min-width: 20;
        margin: 0 1;
    }
    #compare-result-scroll {
        height: 1fr;
        padding: 0 2;
        display: none;
    }
    #compare-result {
        height: auto;
    }
    #compare-placeholder, #compare-fallback, #compare-notes, #compare-table {
        display: none;
    }
    #compare-table {
        width: 1fr;
    }
    #compare-status, #compare-error-details {
        height: auto;
        padding: 0 2;
        color: $muted;
    }
    #compare-error-details {
        color: $error;
    }
    #compare-json {
        display: none;
    }
    CompareScreen.result-mode #compare-picker {
        display: none;
    }
    CompareScreen.result-mode #compare-result-scroll {
        display: block;
    }
    CompareScreen.json-mode #compare-json {
        display: block;
    }
    CompareScreen.json-mode #compare-picker,
    CompareScreen.json-mode #compare-result-scroll {
        display: none;
    }
    CompareScreen.narrow #compare-picker {
        overflow-y: auto;
    }
    CompareScreen.narrow #compare-columns {
        layout: vertical;
    }
    CompareScreen.narrow .compare-column {
        width: 1fr;
        height: 1fr;
    }
    CompareScreen.narrow #compare-a-table,
    CompareScreen.narrow #compare-b-table {
        border: none;
        padding: 0;
    }
    CompareScreen.narrow #compare-column-b {
        border-left: none;
        border-top: solid $rule;
        padding-left: 0;
        padding-top: 1;
    }
    """

    def __init__(self) -> None:
        super().__init__()
        self._mode: Literal["picker", "result"] = "picker"
        self._generation: int | None = None
        self._agents: tuple[AgentDefinition, ...] = ()
        self._selected_a: str | None = None
        self._selected_b: str | None = None
        self._highlight_a: str | None = None
        self._highlight_b: str | None = None
        self._input_error = ""
        self._submitted_pair: Pair | None = None
        self._owned_request: ViewRequest | None = None
        self._report: CompareReport | None = None
        self._report_state: Literal["idle", "loading", "ready", "error"] = "idle"
        self._report_generation: int | None = None
        self._report_pair: Pair | None = None
        self._report_error = ""
        self._syncing = False
        self._mounting = False
        self._json_mode = False
        self._json_previous_focus: Widget | None = None
        self._json_previous_scroll = 0
        self._copy_notice_timer: Timer | None = None
        self._rendered_context: tuple[object, ...] | None = None
        self._suspended = False
        self._help_focus: Widget | None = None
        self._help_generation: int | None = None
        self._help_result_scroll = 0
        self._help_picker_scroll = 0
        self._help_json_scroll = 0

    @property
    def _host(self) -> _CompareHost:
        return cast(_CompareHost, self.app)

    @property
    def mode(self) -> Literal["picker", "result"]:
        return self._mode

    @property
    def json_mode(self) -> bool:
        return self._json_mode

    @property
    def report(self) -> CompareReport | None:
        return self._report

    @property
    def selected_pair(self) -> Pair | None:
        if self._selected_a is None or self._selected_b is None:
            return None
        return (self._selected_a, self._selected_b)

    @property
    def owned_request(self) -> ViewRequest | None:
        return self._owned_request

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static("COMPARE AGENTS", id="compare-title", markup=False)
        with Vertical(id="compare-picker"):
            with Horizontal(id="compare-columns"):
                with Vertical(classes="compare-column", id="compare-column-a"):
                    yield Static("Agent A", classes="compare-column-title", markup=False)
                    yield DataTable(id="compare-a-table")
                with Vertical(classes="compare-column", id="compare-column-b"):
                    yield Static("Agent B", classes="compare-column-title", markup=False)
                    yield DataTable(id="compare-b-table")
            yield Static(
                "A: Choose an agent    B: Choose an agent", id="compare-selection", markup=False
            )
            yield Static("", id="compare-registry-message", markup=False)
            yield Static("", id="compare-input-error", markup=False)
            yield Button("Compare", id="compare-submit", variant="primary")
        with VerticalScroll(id="compare-result-scroll"), Vertical(id="compare-result"):
            yield Static("", id="compare-summary", classes="compare-summary", markup=False)
            yield Static("", id="compare-placeholder", classes="compare-empty", markup=False)
            yield Static("", id="compare-fallback", classes="compare-fallback", markup=False)
            yield DataTable(id="compare-table")
            yield Static("", id="compare-notes", classes="compare-notes", markup=False)
        yield JsonView(id="compare-json")
        yield Static("Initializing...", id="compare-status", markup=False)
        yield Static("", id="compare-error-details", markup=False)
        yield Static("", id="copy-notice", markup=False)
        yield KeyBar()

    def on_mount(self) -> None:
        for table_id in ("#compare-a-table", "#compare-b-table"):
            table = self.query_one(table_id, DataTable)
            table.cursor_type = "row"
            table.zebra_stripes = True
            table.cell_padding = 2
        result_table = self.query_one("#compare-table", DataTable)
        result_table.cursor_type = "none"
        result_table.show_cursor = False
        result_table.zebra_stripes = True
        result_table.cell_padding = 1
        result_table.can_focus = False
        self._apply_width(self.size.width)
        self._mounting = True
        try:
            self.sync_from_controller()
        finally:
            self._mounting = False
        if not self._json_mode:
            self._focus_side("a")
        self.call_after_refresh(self._host._update_ui)

    def on_resize(self, event: events.Resize) -> None:
        self._apply_width(event.size.width)
        # Column widths are computed from the live terminal width.  A resize
        # must rebuild the result table, not leave it clipped at the old size.
        self._refresh_result()

    def _apply_width(self, width: int) -> None:
        self.set_class(width < 80, "narrow")

    def on_unmount(self) -> None:
        self._dismiss_copy_notice()
        self._cancel_owned_token()

    def on_screen_suspend(self) -> None:
        """A covering screen (Help) starts: suspend this screen's own work."""
        self._dismiss_copy_notice()
        self.suspend_help()

    def on_screen_resume(self) -> None:
        """The covering screen closed: reconcile once and restore the view."""
        self.resume_help()

    # -- Help overlay -------------------------------------------------------

    def help_context(self) -> HelpContext:
        """Describe the actual picker, result or JSON mode and its key scope."""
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
                        "Scroll the canonical compare JSON document.",
                    ),
                    HelpRow(
                        "y",
                        "Copy the displayed raw JSON document to the terminal clipboard."
                        if view is not None and view.shows_document
                        else "Copies nothing while this JSON view shows an explanation;"
                        " an accepted comparison is needed first.",
                    ),
                    HelpRow(
                        "J / Esc / Backspace",
                        "Return to the comparison result. Esc and Backspace leave JSON"
                        " before the next Back returns to the picker.",
                    ),
                    HelpRow(
                        "r",
                        "Refresh the captured session; this document changes only when"
                        " a new capture is accepted.",
                    ),
                ]
            )
        elif self._mode == "result":
            mode = "comparison result"
            focus = "result pane"
            rows.extend(
                [
                    HelpRow(
                        "↑ ↓ / PageUp / PageDown / Home / End",
                        "Scroll the comparison result while its pane has focus.",
                    ),
                    HelpRow(
                        "J",
                        "Toggle the canonical compare --json report for the accepted ordered pair.",
                    ),
                    HelpRow(
                        "y",
                        "Copies nothing in ordinary result mode; press J, then y to copy"
                        " the comparison JSON.",
                    ),
                    HelpRow(
                        "Esc / Backspace",
                        "Return to the picker. If JSON is shown, leave JSON first; Back"
                        " does not close Compare from result mode.",
                    ),
                ]
            )
            notes.append(
                "Long skill names and paths may be shortened in the table;"
                " J shows the exact JSON report."
            )
        else:
            mode = "agent picker"
            focus = "picker columns"
            rows.extend(
                [
                    HelpRow(
                        "↑ ↓ / j k",
                        "Move within the focused agent column.",
                    ),
                    HelpRow(
                        "Enter",
                        "Choose the highlighted agent for A, then for B; choosing B"
                        " submits the pair when both choices are valid.",
                    ),
                    HelpRow(
                        "Esc / Backspace",
                        "Close Compare and return to Home.",
                    ),
                ]
            )
            rows.append(
                HelpRow(
                    "J",
                    "Unavailable in the picker; it applies only to result mode.",
                )
            )
            rows.append(
                HelpRow(
                    "y",
                    "Copies nothing in the picker; choose two agents and open a"
                    " comparison result first.",
                )
            )
            if self._host.controller.current is None:
                notes.append(
                    "No captured session is available; refresh to capture registry"
                    " definitions before comparing."
                )
            elif len(self._agents) < 2:
                notes.append(self._registry_shortfall())
            elif self._input_error:
                notes.append(self._input_error)
            else:
                notes.append(
                    "Detection is not comparison eligibility: every captured registry"
                    " definition can be chosen, even when it has no detected skills."
                )
        notes.append(clipboard.CLIPBOARD_LIMITATION)
        return HelpContext("Compare", mode, focus, tuple(rows), tuple(notes))

    def suspend_help(self) -> None:
        """Cancel only this screen's owned request and remember its exact view."""
        if self._suspended:
            return
        self._suspended = True
        controller = self._host.controller
        snapshot = controller.current
        self._help_generation = snapshot.generation if snapshot is not None else None
        self._help_focus = self.app.focused
        with contextlib.suppress(NoMatches):
            picker = self.query_one("#compare-picker", Vertical)
            self._help_picker_scroll = int(picker.scroll_offset.y)
        with contextlib.suppress(NoMatches):
            result = self.query_one("#compare-result-scroll", VerticalScroll)
            self._help_result_scroll = int(result.scroll_offset.y)
        view = self._json_view_or_none()
        self._help_json_scroll = int(view.scroll_offset.y) if view is not None else 0
        self._cancel_owned_token()

    def resume_help(self) -> None:
        """Reconcile the revealed Compare once, then restore focus and scroll."""
        if not self.is_mounted:
            self._suspended = False
            return
        try:
            if self.app.screen is not self:
                return
        except Exception:  # pragma: no cover - only during teardown
            return
        self._suspended = False
        self.sync_from_controller()
        if not self.is_mounted:
            return
        controller = self._host.controller
        current = controller.current
        same_generation = self._help_generation == (
            current.generation if current is not None else None
        )
        if self._mode == "result" and self._report is None and self._report_state == "loading":
            active = controller.active_requests.get("compare")
            if self._owned_request is not None and active != self._owned_request:
                self._owned_request = None
            if controller.is_failed:
                self._report_state = "error"
                self._report_error = _INTERNAL_ERROR_TEXT
                self._refresh_result()
                self._refresh_json()
            elif self._owned_request is None and self._submitted_pair is not None:
                self._request_pair(self._submitted_pair)
        self._restore_help_view(same_generation)

    def _restore_help_view(self, same_generation: bool) -> None:
        target = self._help_focus
        if target is not None and target.can_focus and target.is_mounted and target.display:
            target.focus()
        elif self._json_mode:
            view = self._json_view_or_none()
            if view is not None:
                view.focus()
        elif self._mode == "result":
            with contextlib.suppress(NoMatches):
                self.query_one("#compare-result-scroll", VerticalScroll).focus()
        else:
            self._focus_side("b" if self._selected_a is not None else "a")
        if not same_generation:
            return
        if self._json_mode:
            view = self._json_view_or_none()
            if view is not None and self._help_json_scroll:
                self.call_after_refresh(self._scroll_help_widget, view, self._help_json_scroll)
        elif self._mode == "result":
            with contextlib.suppress(NoMatches):
                result = self.query_one("#compare-result-scroll", VerticalScroll)
                if self._help_result_scroll:
                    self.call_after_refresh(
                        self._scroll_help_widget, result, self._help_result_scroll
                    )
        elif self._help_picker_scroll:
            with contextlib.suppress(NoMatches):
                picker = self.query_one("#compare-picker", Vertical)
                self.call_after_refresh(self._scroll_help_widget, picker, self._help_picker_scroll)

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
        """Complete a deferred focus only while this Compare is still active."""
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

    # -- snapshot reconciliation ------------------------------------------

    def sync_from_controller(self) -> None:
        """Update from the published registry and never reload live definitions."""
        if not self.is_mounted and not self._mounting:
            return
        if self._suspended:
            return
        controller = self._host.controller
        snapshot = controller.current
        if snapshot is not None and snapshot.generation != self._generation:
            self._on_generation(snapshot.registry, snapshot.generation)
        elif snapshot is None and self._generation is not None:
            self._on_generation((), None)
        self._refresh_picker()
        self._refresh_session_status()
        self._refresh_result()
        if self._json_mode:
            self._refresh_json()

    def _on_generation(
        self,
        registry: tuple[AgentDefinition, ...],
        generation: int | None,
    ) -> None:
        previous_pair = self._submitted_pair
        was_result = self._mode == "result"
        self._generation = generation
        self._agents = tuple(sorted(registry, key=lambda agent: agent.id))
        available = {agent.id for agent in self._agents}
        removed = [
            agent_id
            for agent_id in (self._selected_a, self._selected_b)
            if agent_id is not None and agent_id not in available
        ]
        self._selected_a = self._selected_a if self._selected_a in available else None
        self._selected_b = self._selected_b if self._selected_b in available else None
        if self._highlight_a not in available:
            self._highlight_a = self._agents[0].id if self._agents else None
        if self._highlight_b not in available:
            self._highlight_b = self._agents[0].id if self._agents else None

        # Publication already invalidated all controller requests and cache.
        # Drop every previous-generation reference before displaying new data.
        self._owned_request = None
        self._report = None
        self._report_state = "idle"
        self._report_generation = generation
        self._report_pair = None
        self._report_error = ""
        self._rendered_context = None
        # A new generation can never keep a document serialized from the old
        # report, even while the ordinary result view is currently visible.
        self._refresh_json()
        self._rebuild_tables()

        if removed:
            self._submitted_pair = None
            self._mode = "picker"
            missing = " and ".join(f"'{agent_id}'" for agent_id in removed)
            self._input_error = f"Agent {missing} was removed during refresh. Choose a replacement."
            self._set_mode_classes()
            if self._json_mode:
                self._leave_json_for_invalidation()
            self._focus_side("a" if self._selected_a is None else "b")
            return

        self._input_error = ""
        self._submitted_pair = previous_pair if was_result else None
        if self._submitted_pair is not None:
            if self._mode == "picker":
                self._mode = "result"
            self._request_pair(self._submitted_pair)
        else:
            self._mode = "picker"
            self._set_mode_classes()

    def _leave_json_for_invalidation(self) -> None:
        """Clear invalid raw report state and focus the picker in this transition."""
        view = self._json_view_or_none()
        if view is not None:
            view.show_explanation(
                self._input_error or "The selected agents changed during refresh."
            )
        self._json_mode = False
        self.remove_class("json-mode")
        self._restore_picker_focus()

    def _column_widths(self) -> dict[str, int]:
        """Explicit column widths so an agent name is never clipped mid-word."""
        widths = {"name": len("Agent"), "id": len("ID")}
        for agent in self._agents:
            widths["name"] = max(widths["name"], len(agent.name))
            widths["id"] = max(widths["id"], len(agent.id))
        return widths

    def _rebuild_tables(self) -> None:
        self._syncing = True
        try:
            for side, table_id, highlight in (
                ("a", "compare-a-table", self._highlight_a),
                ("b", "compare-b-table", self._highlight_b),
            ):
                table = self.query_one(f"#{table_id}", DataTable)
                table.clear(columns=True)
                table.add_column("Agent", width=self._column_widths()["name"], key="name")
                table.add_column("ID", width=self._column_widths()["id"], key="id")
                for agent in self._agents:
                    table.add_row(
                        _literal(agent.name),
                        _literal(agent.id),
                        height=2,
                        key=agent.id,
                    )
                chosen = highlight or (self._agents[0].id if self._agents else None)
                if chosen is not None:
                    row = next(
                        (i for i, agent in enumerate(self._agents) if agent.id == chosen),
                        0,
                    )
                    table.move_cursor(row=row, column=0, animate=False)
                if side == "a":
                    self._highlight_a = chosen
                else:
                    self._highlight_b = chosen
        finally:
            self._syncing = False

    # -- picker ------------------------------------------------------------

    def _registry_shortfall(self) -> str:
        if self._host.controller.current is None:
            return ""
        count = len(self._agents)
        if count >= 2:
            return ""
        names = ", ".join(f"{agent.name} ({agent.id})" for agent in self._agents)
        if not names:
            names = "none"
        needed = 2 - count
        noun = "definition" if needed == 1 else "definitions"
        if count == 0:
            available = "No known agent definitions are available"
        else:
            available = "Only one known agent definition is available"
        return f"{available}: {names}. Need {needed} more {noun} to compare."

    def _refresh_picker(self) -> None:
        try:
            selection = self.query_one("#compare-selection", Static)
            registry_note = self.query_one("#compare-registry-message", Static)
            input_error = self.query_one("#compare-input-error", Static)
            submit = self.query_one("#compare-submit", Button)
        except NoMatches:
            return
        selection_text = (
            f"A: {self._selection_text(self._selected_a)}    "
            f"B: {self._selection_text(self._selected_b)}"
        )
        selection.update(Content.from_text(selection_text, markup=False))
        shortfall = self._registry_shortfall()
        registry_note.update(Content.from_text(shortfall, markup=False))
        input_error.update(Content.from_text(self._input_error, markup=False))
        submit.disabled = self._host.controller.current is None or len(self._agents) < 2

    def _selection_text(self, agent_id: str | None) -> str:
        if agent_id is None:
            return "Choose an agent"
        name = _name_by_id(self._agents, agent_id)
        if name is None:
            return f"Unknown agent ({agent_id})"
        return f"{name} ({agent_id})"

    def _focus_side(self, side: Literal["a", "b"]) -> None:
        selector = "#compare-a-table" if side == "a" else "#compare-b-table"
        with contextlib.suppress(NoMatches):
            self.query_one(selector, DataTable).focus()

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if self._suspended or self._syncing or self._json_mode or self._mode != "picker":
            return
        table_id = event.data_table.id
        agent_id = str(event.row_key.value)
        if agent_id not in {agent.id for agent in self._agents}:
            return
        if table_id == "compare-a-table":
            self._highlight_a = agent_id
        elif table_id == "compare-b-table":
            self._highlight_b = agent_id

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if self._suspended or self._json_mode or self._mode != "picker":
            return
        table_id = event.data_table.id
        agent_id = str(event.row_key.value)
        if agent_id not in {agent.id for agent in self._agents}:
            return
        if table_id == "compare-a-table":
            self._selected_a = agent_id
            self._input_error = ""
            self._refresh_picker()
            self._focus_side("b")
        elif table_id == "compare-b-table":
            self._selected_b = agent_id
            self._input_error = ""
            self._refresh_picker()
            self._submit_selected()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "compare-submit" and not self._suspended and not self._json_mode:
            self._submit_selected()

    def _submit_selected(self) -> None:
        """Validate captured IDs and submit the pair without any live discovery."""
        if self._suspended or self._mode != "picker" or self._json_mode:
            return
        controller = self._host.controller
        snapshot = controller.current
        if snapshot is None:
            self._input_error = session_explanation(controller)
            self._refresh_picker()
            return
        if self._selected_a is None:
            self._input_error = "Choose an agent for A."
            self._focus_side("a")
            self._refresh_picker()
            return
        if self._selected_b is None:
            self._input_error = "Choose an agent for B."
            self._focus_side("b")
            self._refresh_picker()
            return
        registry = {agent.id: agent for agent in snapshot.registry}
        if self._selected_a not in registry or self._selected_b not in registry:
            try:
                validate_compare_agents(self._selected_a, self._selected_b, registry)
            except (KeyError, ValueError) as exc:
                self._input_error = str(exc.args[0])
            self._focus_side("a" if self._selected_a not in registry else "b")
            self._refresh_picker()
            return
        if self._selected_a == self._selected_b:
            self._input_error = "Pick two different agents."
            self._focus_side("b")
            self._refresh_picker()
            return
        pair = (self._selected_a, self._selected_b)
        self._input_error = ""
        # Clear old report and raw JSON before the new ordered pair is displayed.
        self._cancel_owned_token()
        self._report = None
        self._report_state = "idle"
        self._report_generation = snapshot.generation
        self._report_pair = pair
        self._report_error = ""
        self._submitted_pair = pair
        self._mode = "result"
        self._set_mode_classes()
        self._refresh_json()
        self._refresh_result()
        self._request_pair(pair)
        self.call_after_refresh(
            self._focus_if_active,
            self.query_one("#compare-result-scroll", VerticalScroll),
        )

    # -- report ownership --------------------------------------------------

    def _request_pair(self, pair: Pair) -> None:
        """Use the controller cache first, then retain one complete owned token."""
        if self._suspended:
            return
        controller = self._host.controller
        snapshot = controller.current
        if snapshot is None:
            return
        arguments = pair
        cached = controller.get_cached_report("compare", arguments)
        if isinstance(cached, CompareReport):
            self._cancel_owned_token()
            self._report = cached
            self._owned_request = None
            self._report_state = "ready"
            self._report_generation = snapshot.generation
            self._report_pair = pair
            self._report_error = ""
            self._refresh_result()
            self._refresh_json()
            return

        active = controller.active_requests.get("compare")
        if (
            self._owned_request is not None
            and active == self._owned_request
            and active.generation == snapshot.generation
            and active.arguments == arguments
            and self._report_state == "loading"
            and self._report_pair == pair
        ):
            return

        self._cancel_owned_token()
        self._report = None
        self._report_state = "loading"
        self._report_generation = snapshot.generation
        self._report_pair = pair
        self._report_error = ""
        self._refresh_result()
        self._refresh_json()
        result = self._host.request_report("compare", arguments)
        if isinstance(result, CompareReport):
            self._report = result
            self._report_state = "ready"
            self._owned_request = None
            self._refresh_result()
            self._refresh_json()
            return
        active_now = controller.active_requests.get("compare")
        if (
            active_now is not None
            and active_now.view == "compare"
            and active_now.generation == snapshot.generation
            and active_now.arguments == arguments
        ):
            self._owned_request = active_now
        else:
            self._owned_request = None
            self._report_state = "idle"
        self._refresh_result()
        self._refresh_json()

    def _cancel_owned_token(self) -> None:
        owned = self._owned_request
        self._owned_request = None
        if owned is None:
            return
        active = self._host.controller.active_requests.get("compare")
        if active == owned:
            self._host.controller.invalidate_view("compare")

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
        """Accept only the active screen's exact request for its current pair."""
        if not self.is_mounted or self._suspended or view != "compare":
            return
        owned = self._owned_request
        if owned is None:
            return
        if (
            owned.request_id != request_id
            or owned.generation != generation
            or owned.view != view
            or owned.arguments != arguments
            or self._submitted_pair != arguments
            or self._mode != "result"
        ):
            return
        if accepted and isinstance(report, CompareReport):
            self._report = report
            self._owned_request = None
            self._report_state = "ready"
            self._report_generation = generation
            self._report_pair = (arguments[0], arguments[1])
            self._report_error = ""
        elif accepted:
            self._report = None
            self._owned_request = None
            self._report_state = "error"
            self._report_generation = generation
            self._report_pair = (arguments[0], arguments[1])
            self._report_error = _INTERNAL_ERROR_TEXT
        else:
            active = self._host.controller.active_requests.get("compare")
            if active != owned:
                self._owned_request = None
                self._report_state = "idle"
                self._report_error = (
                    "The comparison request ended before a report was accepted. Submit again "
                    "to retry."
                )
        self._refresh_result()
        self._refresh_json()

    # -- result rendering / JSON ------------------------------------------

    def _set_mode_classes(self) -> None:
        self.set_class(self._mode == "result", "result-mode")
        self.set_class(self._json_mode, "json-mode")

    def _refresh_result(self) -> None:
        try:
            summary = self.query_one("#compare-summary", Static)
            placeholder = self.query_one("#compare-placeholder", Static)
            fallback = self.query_one("#compare-fallback", Static)
            table = self.query_one("#compare-table", DataTable)
            notes = self.query_one("#compare-notes", Static)
        except NoMatches:
            return
        pair = self._report_pair or self._submitted_pair
        context = (
            self._mode,
            self._generation,
            pair,
            id(self._report) if self._report is not None else None,
            self._report_state,
            self._report_error,
            self.size.width,
        )
        if context == self._rendered_context:
            return

        # The result widgets stay mounted for the screen's lifetime.  Updating
        # them in place avoids replacing a DataTable on resize, which is both
        # wasteful and can briefly duplicate the #compare-table id.
        summary.update(_literal(""))
        placeholder.update(_literal(""))
        placeholder.display = False
        fallback.update(_literal(""))
        fallback.display = False
        table.display = False
        notes.update(_literal(""))
        notes.display = False

        report = self._report
        snapshot = self._host.controller.current
        if self._mode != "result":
            self._rendered_context = context
            return
        if report is None or snapshot is None:
            if self._report_state == "loading":
                placeholder_text = _LOADING_TEXT
            elif self._report_state == "error":
                placeholder_text = self._report_error or _INTERNAL_ERROR_TEXT
            elif self._report_error:
                placeholder_text = self._report_error
            elif snapshot is None:
                placeholder_text = session_explanation(self._host.controller)
            else:
                placeholder_text = _NO_REPORT_TEXT
            placeholder.update(_literal(placeholder_text))
            placeholder.display = True
            self._rendered_context = context
            return

        summary.update(_literal(self._summary_text(report)))
        if not report.entries:
            if not report.notes:
                placeholder.update(_literal(COMPARE_EMPTY_TEXT))
                placeholder.display = True
        else:
            widths = self._column_widths_for_result(report, snapshot)
            if widths is None:
                # A four-column table cannot keep its headers visible at this
                # width.  Preserve every fact and the full paths instead of
                # producing a table whose labels are unreadable.
                fallback.update(self._fallback_content(report, snapshot))
                fallback.display = True
            else:
                self._populate_result_table(table, report, snapshot, widths)
                table.display = True
                # The table may have been hidden while its rows were added.
                # Force both the table and its screen to lay out now, otherwise
                # the first report can paint the summary with an empty body.
                table.refresh(layout=True)
                self.refresh(layout=True)
        if report.notes:
            note_lines = [
                Content.assemble(
                    Content.styled("Note: ", "yellow"),
                    _literal(safe_display_text(note)),
                )
                for note in report.notes
            ]
            notes.update(Content("\n").join(note_lines))
            notes.display = True
        self._rendered_context = context

    def _summary_text(self, report: CompareReport) -> str:
        counts = report.counts_by_relation()
        return "\n".join(
            [
                f"A: {safe_display_text(report.agent_a_name)} "
                f"({safe_display_text(report.agent_a)})",
                f"B: {safe_display_text(report.agent_b_name)} "
                f"({safe_display_text(report.agent_b)})",
                "  ".join(
                    [
                        f"Shared: {counts['shared']}",
                        f"Diverged: {counts['diverged']}",
                        f"A only: {counts['only_a']}",
                        f"B only: {counts['only_b']}",
                    ]
                ),
            ]
        )

    def _populate_result_table(
        self,
        table: DataTable[Content],
        report: CompareReport,
        snapshot: SessionSnapshot,
        widths: tuple[int, int, int, int],
    ) -> None:
        width_name, width_relation, width_path_a, width_path_b = widths
        table.clear(columns=True)
        table.add_column("Skill", width=width_name)
        table.add_column("Relation", width=width_relation)
        table.add_column("Path A", width=width_path_a)
        table.add_column("Path B", width=width_path_b)
        for entry in report.entries:
            label, style = RELATION_LABEL[entry.relation]
            path_a = snapshot_path(snapshot, entry.path_a) if entry.path_a else "-"
            path_b = snapshot_path(snapshot, entry.path_b) if entry.path_b else "-"
            table.add_row(
                _literal(safe_display_text(_fit_cell(entry.name, width_name))),
                Content.styled(label, style),
                _literal(safe_display_text(_fit_cell(path_a, width_path_a))),
                _literal(safe_display_text(_fit_cell(path_b, width_path_b))),
            )
        # The parent scroll owns vertical navigation.  Give the table an
        # explicit full height rather than relying on auto sizing while the
        # widget was hidden; otherwise its first layout can be zero.
        table.styles.height = table.row_count + 1
        table.styles.max_height = table.row_count + 1

    def _fallback_content(self, report: CompareReport, snapshot: SessionSnapshot) -> Content:
        """Show full paths when a four-column table cannot fit the terminal."""
        parts: list[Content | str] = [
            _literal("Terminal too narrow for the table; showing full paths."),
            "\n\n",
        ]
        for index, entry in enumerate(report.entries):
            if index:
                parts.append("\n\n")
            label, style = RELATION_LABEL[entry.relation]
            path_a = snapshot_path(snapshot, entry.path_a) if entry.path_a else "-"
            path_b = snapshot_path(snapshot, entry.path_b) if entry.path_b else "-"
            lines = [
                Content.assemble(
                    Content.styled("Skill: ", "bold"),
                    _literal(safe_display_text(entry.name)),
                ),
                Content.assemble(
                    Content.styled("Relation: ", "bold"),
                    Content.styled(label, style),
                ),
                Content.assemble(
                    Content.styled("Path A: ", "bold"),
                    _literal(safe_display_text(path_a)),
                ),
                Content.assemble(
                    Content.styled("Path B: ", "bold"),
                    _literal(safe_display_text(path_b)),
                ),
            ]
            parts.append(Content("\n").join(lines))
        return Content.assemble(*parts)

    def _column_widths_for_result(
        self, report: CompareReport, snapshot: SessionSnapshot
    ) -> tuple[int, int, int, int] | None:
        """Allocate table widths, or None when four readable columns cannot fit.

        ``#compare-result-scroll`` pads the result by two cells on each side,
        and each DataTable column spends two cells on cell padding.  The budget
        also reserves the vertical scrollbar and a small safety margin.  The
        table is intentionally not focusable, so every column it draws must fit
        the width; otherwise the reader has no way to reach a hidden column.
        """
        relation_width = max(
            len("Relation"), *(len(RELATION_LABEL[entry.relation][0]) for entry in report.entries)
        )
        name_needed = max(len("Skill"), *(len(entry.name) for entry in report.entries))
        path_a_needed = max(
            1,
            *(
                len(snapshot_path(snapshot, entry.path_a)) if entry.path_a else 1
                for entry in report.entries
            ),
        )
        path_b_needed = max(
            1,
            *(
                len(snapshot_path(snapshot, entry.path_b)) if entry.path_b else 1
                for entry in report.entries
            ),
        )
        # Reserve the result padding, the vertical scrollbar, the four columns'
        # cell padding, and a two-cell safety margin.
        budget = max(0, self.size.width - 6 - 8 - 2)
        available_name = budget - relation_width - 2 * _MIN_PATH_WIDTH
        if available_name < _MIN_NAME_WIDTH:
            return None

        # Identity comes first: give the skill name all the width it needs,
        # then split what remains between the paths.
        name_width = max(len("Skill"), min(name_needed, available_name))
        remaining = budget - name_width - relation_width
        extra = remaining - 2 * _MIN_PATH_WIDTH
        need_a = max(0, path_a_needed - _MIN_PATH_WIDTH)
        need_b = max(0, path_b_needed - _MIN_PATH_WIDTH)
        a_extra = extra * need_a // (need_a + need_b) if need_a + need_b else extra // 2
        path_a_width = _MIN_PATH_WIDTH + a_extra
        path_b_width = remaining - path_a_width
        return name_width, relation_width, path_a_width, path_b_width

    def _result_text(self) -> str:
        if self._report_state == "loading":
            return _LOADING_TEXT
        if self._report_state == "error":
            return self._report_error or _INTERNAL_ERROR_TEXT
        if self._report_error:
            return self._report_error
        if self._host.controller.current is None:
            return session_explanation(self._host.controller)
        return _NO_REPORT_TEXT

    def _refresh_json(self) -> None:
        view = self._json_view_or_none()
        if view is None:
            return
        if self._report is not None and self._report_state == "ready":
            view.show_document(dumps(self._report.to_dict()))
        else:
            view.show_explanation(self._result_text())

    def _json_view_or_none(self) -> JsonView | None:
        try:
            return self.query_one("#compare-json", JsonView)
        except NoMatches:
            return None

    def _refresh_session_status(self) -> None:
        try:
            status = self.query_one("#compare-status", Static)
            details = self.query_one("#compare-error-details", Static)
        except NoMatches:
            return
        controller = self._host.controller
        status.update(Content.from_text(session_explanation(controller), markup=False))
        error = controller.last_error_details if controller.status == "error" else ""
        details.update(Content.from_text(error or "", markup=False))

    def action_copy(self) -> None:
        """Copy JSON, or show the sub-mode-specific no-target notice."""
        if self._suspended:
            return
        if self._json_mode:
            view = self._json_view_or_none()
            if view is not None and view.shows_document and view.document is not None:
                self._copy_text(view.document, "Copied JSON")
            else:
                self._show_copy_notice("Nothing to copy yet.")
            return
        if self._mode == "picker":
            self._show_copy_notice("Nothing to copy in the picker. Choose two agents first.")
            return
        self._show_copy_notice("Nothing to copy here. Press J for JSON, then y.")

    def action_toggle_json(self) -> None:
        if self._suspended or self._mode != "result":
            return
        if self._json_mode:
            self.leave_json_mode()
        else:
            self.enter_json_mode()

    def enter_json_mode(self) -> None:
        if self._suspended or self._mode != "result" or self._json_mode:
            return
        picker = self.query_one("#compare-picker", Vertical)
        result = self.query_one("#compare-result-scroll", VerticalScroll)
        self._json_previous_focus = self.app.focused
        self._json_previous_scroll = result.scroll_offset.y
        picker.can_focus = False
        result.can_focus = False
        for table_id in ("#compare-a-table", "#compare-b-table"):
            self.query_one(table_id, DataTable).can_focus = False
        self.query_one("#compare-submit", Button).can_focus = False
        self._json_mode = True
        self._set_mode_classes()
        self._refresh_json()
        view = self._json_view_or_none()
        if view is not None:
            self.call_after_refresh(self._focus_if_active, view)

    def leave_json_mode(self) -> None:
        if not self._json_mode:
            return
        self._json_mode = False
        self._set_mode_classes()
        self._restore_picker_focus()
        result = self.query_one("#compare-result-scroll", VerticalScroll)
        offset = self._json_previous_scroll
        self._json_previous_scroll = 0
        if offset:
            self.call_after_refresh(lambda: result.scroll_to(y=offset, animate=False))

    def _restore_picker_focus(self) -> None:
        self.query_one("#compare-picker", Vertical).can_focus = True
        self.query_one("#compare-result-scroll", VerticalScroll).can_focus = True
        self.query_one("#compare-a-table", DataTable).can_focus = True
        self.query_one("#compare-b-table", DataTable).can_focus = True
        self.query_one("#compare-submit", Button).can_focus = True
        previous = self._json_previous_focus
        self._json_previous_focus = None
        if previous is not None and previous.is_mounted and previous.can_focus and previous.display:
            previous.focus()
        elif self._mode == "picker":
            self._focus_side("b" if self._selected_a is not None else "a")
        else:
            self.query_one("#compare-result-scroll", VerticalScroll).focus()

    # -- keyboard ----------------------------------------------------------

    def action_cursor_down(self) -> None:
        if self._suspended or self._json_mode or self._mode != "picker":
            return
        focused = self.app.focused
        if isinstance(focused, DataTable) and focused.id in {
            "compare-a-table",
            "compare-b-table",
        }:
            focused.action_cursor_down()

    def action_cursor_up(self) -> None:
        if self._suspended or self._json_mode or self._mode != "picker":
            return
        focused = self.app.focused
        if isinstance(focused, DataTable) and focused.id in {
            "compare-a-table",
            "compare-b-table",
        }:
            focused.action_cursor_up()

    def action_back(self) -> None:
        if self._suspended:
            return
        if self._json_mode:
            self.leave_json_mode()
        elif self._mode == "result":
            self._cancel_owned_token()
            self._mode = "picker"
            self._submitted_pair = None
            self._report = None
            self._report_state = "idle"
            self._report_generation = self._generation
            self._report_pair = None
            self._report_error = ""
            self._rendered_context = None
            self._set_mode_classes()
            self._refresh_result()
            self._refresh_json()
            self._refresh_picker()
            self._focus_side("b")
        else:
            self._host.close_compare(self)

    def action_refresh(self) -> None:
        self._host.action_refresh()


__all__ = ["CompareScreen"]
