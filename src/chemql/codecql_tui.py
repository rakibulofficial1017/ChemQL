"""CodecQL's Textual front end: a terminal editor that behaves like VS Code.

All editing behaviour lives in `codecql_model` (buffer), `codecql_keys` (key bindings and
commands) and `codecql_render` (painting); this module only wires those to Textual widgets:
the editor surface, tab bar, status bar, find/replace bar, file explorer, bottom panel,
Command Palette / Quick Open and the confirmation dialog.

Textual is imported here and nowhere else, so `chemql.codecql` stays importable (and falls
back to the basic editor) when Textual is not installed.
"""
from __future__ import annotations

import asyncio
import datetime
import functools
import inspect
import os
import re
import shlex
import subprocess
import sys
import time
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from rich.segment import Segment
from rich.style import Style as RichStyle
from rich.text import Text
from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.strip import Strip
from textual.widget import Widget
from textual.widgets import Button, DirectoryTree, Input, OptionList, RichLog, Static
from textual.widgets.option_list import Option

from . import codecql_gui_core as _core
from .codecql_hex import (
    HEX_START, HexBuffer, build_hex_header, build_hex_line, byte_at, fit_bytes_per_row, hex_scrollbar,
    is_binary_file, nearest_byte, parse_find_query, parse_offset,
)
from .codecql_keys import BUFFER_COMMANDS, COMMAND_TITLES, DEFAULT_KEYMAP, KeyResolver, run_buffer_command
from .codecql_model import Buffer, Sel, column_from_visual, language_for, visual_column, word_range_at
from .codecql_render import (
    DARK_PLUS, THEMES, PaintContext, TabInfo, Theme, View, build_line, build_status_bar,
    build_tab_bar, gutter_runs, gutter_width, horizontal_scrollbar, longest_visual_line,
    runs_text, scroll_from_track, vertical_scrollbar,
)
from .codecql_render import Style as CellStyle
from .codecql_text import (
    _read_system_clipboard, _write_system_clipboard, compute_diagnostics, load_highlighting_profiles,
)

# Run (F5) on files whose extension has no `run-command` in highlighting.json.
DEFAULT_RUN_COMMANDS = {".cqlbook": "chemql notebook $absoluteName --run --no-save"}

SKIP_DIRECTORIES = {".git", "__pycache__", "node_modules", ".venv", "venv", ".mypy_cache", ".pytest_cache"}


ERROR_LOG = Path.home() / ".codecql" / "error.log"


def log_internal_error(where: str, error: BaseException) -> str:
    """Append a traceback to ~/.codecql/error.log; return the log path ("" if it cannot be written)."""
    try:
        ERROR_LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(ERROR_LOG, "a", encoding="utf-8") as handle:
            handle.write(f"\n[{datetime.datetime.now().isoformat(timespec='seconds')}] in {where}\n")
            handle.write("".join(traceback.format_exception(type(error), error, error.__traceback__)))
        return str(ERROR_LOG)
    except OSError:
        return ""


def _report(owner, where: str, error: BaseException) -> None:
    app = owner if isinstance(owner, App) else getattr(owner, "app", None)
    reporter = getattr(app, "report_internal_error", None)
    if reporter is not None:
        reporter(where, error)
    else:
        log_internal_error(where, error)


def _guard(function, blank_on_error: bool = False):
    """Wrap an event handler so a bug in it is logged and shown, never taking the editor down."""
    if inspect.iscoroutinefunction(function):
        return function

    @functools.wraps(function)
    def wrapper(self, *args, **kwargs):
        try:
            return function(self, *args, **kwargs)
        except Exception as error:          # noqa: BLE001 - this is the safety net
            _report(self, function.__qualname__, error)
            if blank_on_error:
                width = max(1, getattr(getattr(self, "size", None), "width", 1))
                return Strip([Segment(" " * width)])
            return None
    return wrapper


_GUARD_EXTRA = {
    "run_command", "tick", "close_tab", "close_active_tab", "close_all", "open_path", "new_file", "activate",
    "save", "save_as", "save_all", "revert", "reopen_closed", "open_dialog", "request_quit", "quick_open",
    "command_palette", "show_keybindings", "goto_line", "open_find", "find_action", "find_jump_from_origin",
    "show_panel", "hide_panel", "toggle_panel", "toggle_sidebar", "toggle_theme", "run_file", "run_shell", "open_notebook",
    "type_text", "paste_text", "copy", "cut", "paste", "scroll_view", "refresh_problems", "touch",
    "status_clicked", "sync_view", "reopen_as", "hex_find", "hex_goto",
}


def _harden(cls):
    """Guard every handler, action and renderer of `cls` (see `_guard`)."""
    for name, attribute in list(vars(cls).items()):
        if not inspect.isfunction(attribute) or name.startswith("__") or name == "compose":
            continue
        if name == "render_line":
            setattr(cls, name, _guard(attribute, blank_on_error=True))
        elif name.startswith(("on_", "action_")) or name in _GUARD_EXTRA:
            setattr(cls, name, _guard(attribute))
    return cls


def _already_handled(event) -> bool:
    """True if one of our handlers has already acted on this event (it can be offered twice)."""
    return bool(getattr(event, "_codecql_handled", False))


def _mark_handled(event) -> None:
    try:
        event._codecql_handled = True
    except Exception:
        pass


def to_rich(style) -> RichStyle:
    """Convert a `codecql_render.Style` into a Rich style."""
    return RichStyle(
        color=style.fg, bgcolor=style.bg, bold=style.bold or None, dim=style.dim or None,
        italic=style.italic or None, underline=style.underline or None,
        strike=style.strike or None, reverse=style.reverse or None,
    )


def segments_for(runs) -> list[Segment]:
    return [Segment(text, to_rich(style)) for text, style in runs if text]


# --- documents ------------------------------------------------------------------------------------

class Document:
    """One open tab: a buffer plus its scroll position."""

    def __init__(self, buffer: Buffer, hex_buffer: Optional[HexBuffer] = None):
        self.buffer = buffer            # for a hex tab: an empty placeholder, never saved
        self.hex = hex_buffer           # set for binary files shown in the hex viewer
        self.hex_preferred = 16         # bytes per row the user asked for (narrow windows use fewer)
        self.view = View()
        self.seen = (-1, None)          # (buffer version, primary head) last scrolled into view
        self.untitled_number = 0

    @property
    def is_hex(self) -> bool:
        return self.hex is not None

    @property
    def path(self) -> Optional[str]:
        return self.buffer.filename

    @property
    def title(self) -> str:
        if self.buffer.filename:
            return os.path.basename(self.buffer.filename)
        return f"Untitled-{self.untitled_number}"


# --- the editor surface -----------------------------------------------------------------------------------

class CodeArea(Widget):
    """Paints the active document and turns keys and the mouse into buffer operations."""

    can_focus = True
    DEFAULT_CSS = "CodeArea { height: 1fr; }"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.cursor_on = True
        self._dragging = False
        self._bar_drag: Optional[str] = None       # "v" / "h" while a scroll bar slider is dragged
        self._drag_anchor: Optional[tuple[int, int]] = None
        self._frame_key = None
        self._frame = (None, None, None, None)

    # --- life cycle -------------------------------------------------------------------------------
    def on_mount(self) -> None:
        self.set_interval(0.53, self._blink)

    def _blink(self) -> None:
        if self.has_focus:
            self.cursor_on = not self.cursor_on
            self.refresh()

    def wake_cursor(self) -> None:
        self.cursor_on = True

    def on_focus(self, event: events.Focus) -> None:
        self.wake_cursor()
        self.refresh()

    def on_blur(self, event: events.Blur) -> None:
        self.refresh()

    def on_resize(self, event: events.Resize) -> None:
        self.sync_view(force=True)

    # --- geometry ----------------------------------------------------------------------------------
    @property
    def doc(self) -> Optional[Document]:
        return self.app.active_doc

    def text_width(self) -> int:
        """Columns available for text: the widget minus the gutter and the scroll bar."""
        doc = self.doc
        gutter = gutter_width(len(doc.buffer.lines)) if doc else 0
        return max(1, self.size.width - gutter - 1)

    def needs_horizontal_bar(self) -> bool:
        doc = self.doc
        if doc is None:
            return False
        return self._longest(doc) > self.text_width()

    def _longest(self, doc: Document) -> int:
        key = (doc.buffer.uid, doc.buffer.version)
        if getattr(self, "_longest_key", None) != key:
            self._longest_key, self._longest_value = key, longest_visual_line(doc.buffer)
        return self._longest_value

    def text_rows(self) -> int:
        """Rows of text: the widget height, minus the horizontal scroll bar when shown."""
        return max(1, self.size.height - (1 if self.needs_horizontal_bar() else 0))

    def sync_view(self, force: bool = False) -> None:
        """Scroll so the cursor is visible, but only when the cursor or text just changed."""
        doc = self.doc
        if doc is None:
            self.refresh()
            return
        if doc.is_hex:
            hexb = doc.hex
            fit = fit_bytes_per_row(max(self.size.width - 1, 1), doc.hex_preferred)
            if fit != hexb.per_row:
                hexb.set_per_row(fit)
            marker = (hexb.cursor, hexb.per_row, self.size.height)
            if force or marker != doc.seen:
                hexb.ensure_visible(max(1, self.size.height - 1))
                doc.seen = marker
            self.refresh()
            return
        marker = (doc.buffer.version, doc.buffer.cursor)
        if force or marker != doc.seen:
            doc.view.ensure_visible(doc.buffer, self.text_rows(), self.text_width(), margin=0)
            doc.seen = marker
        self.refresh()

    def position_at(self, x: int, y: int) -> tuple[int, int]:
        """Buffer position under a widget-relative mouse coordinate."""
        doc = self.doc
        buffer = doc.buffer
        line = min(max(doc.view.top + y, 0), len(buffer.lines) - 1)
        visual = max(0, x - gutter_width(len(buffer.lines)) + doc.view.left)
        return line, column_from_visual(buffer.lines[line], visual, buffer.tab_size)

    # --- painting ----------------------------------------------------------------------------------
    def _frame_state(self, doc: Document):
        """Find matches, bracket pair, word highlight and ghost text: computed once per change."""
        buffer = doc.buffer
        key = (buffer.uid, buffer.version, buffer.cursor, buffer.find.query, buffer.find.regex,
               buffer.find.case, buffer.find.word, self.app.find_visible, self.app.options.word_highlight)
        if key == self._frame_key:
            return self._frame
        matches = None
        if self.app.find_visible and buffer.find.query:
            try:
                matches = buffer.find_matches()
            except re.error:
                matches = None
        bracket = None
        pair = buffer.matching_bracket()
        if pair:
            bracket = pair
        word = None
        if self.app.options.word_highlight and len(buffer.sels) == 1:
            sel = buffer.primary
            if sel.empty:
                word = buffer.word_at_cursor() or None
            elif sel.start[0] == sel.end[0]:
                text = buffer.text_between(sel.start, sel.end)
                word = text if text.strip() and re.fullmatch(r"\w+", text) else None
            if word and len(word) < 2:
                word = None
        ghost = self.app.ghost_text(doc)
        self._frame_key, self._frame = key, (matches, bracket, word, ghost)
        return self._frame

    def render_line(self, y: int) -> Strip:
        app = self.app
        theme = app.theme_obj
        doc = self.doc
        width = self.size.width
        if doc is None:
            return Strip(segments_for(self._welcome_runs(y, width, theme)))
        if doc.is_hex:
            return Strip(segments_for(self._hex_row(doc, y, width, theme)))
        buffer = doc.buffer
        matches, bracket, word, ghost = self._frame_state(doc)
        ctx = PaintContext(
            theme=theme, focused=self.has_focus, cursor_visible=self.cursor_on,
            profiles=app.profiles, diagnostics=app.diagnostics_for(doc),
            ghost=ghost, find_open=app.find_visible, show_guides=app.options.indent_guides,
        )
        gutter_cols = gutter_width(len(buffer.lines))
        rows = self.text_rows()
        if y >= rows:       # the bottom row is the horizontal scroll bar
            return Strip(segments_for(horizontal_scrollbar(self._longest(doc), doc.view, width,
                                                           gutter_cols, ctx)))
        line = doc.view.top + y
        gutter = gutter_runs(buffer, line, ctx)
        text_width = max(1, width - gutter_cols - 1)
        body = build_line(buffer, doc.view, line, text_width, ctx, word_highlight=word,
                          matches=matches, bracket_pair=bracket)
        bar = self._vertical_bar(doc, rows, ctx, matches)[y]
        return Strip(segments_for(gutter + body + [bar]))

    def _hex_row(self, doc: Document, y: int, width: int, theme: Theme):
        """Row `y` of the hex viewer: a column header, then offset | hex | decoded text."""
        hexb = doc.hex
        text_width = max(1, width - 1)
        if y == 0:
            return build_hex_header(text_width, hexb.per_row, theme) + [(" ", CellStyle(bg=theme.bg))]
        rows = max(1, self.size.height - 1)
        key = (hexb.top, rows, hexb.cursor, hexb.per_row, theme.name, hexb.size)
        if getattr(self, "_hex_bar_key", None) != key:
            self._hex_bar_key, self._hex_bar = key, hex_scrollbar(hexb, rows, theme)
        body = build_hex_line(hexb, hexb.top + y - 1, text_width, theme, focused=self.has_focus,
                              cursor_visible=self.cursor_on)
        return body + [self._hex_bar[min(y - 1, len(self._hex_bar) - 1)]]

    def _vertical_bar(self, doc: Document, rows: int, ctx: PaintContext, matches) -> list:
        """The scroll bar cells, rebuilt only when what they show changed."""
        buffer = doc.buffer
        key = (buffer.uid, buffer.version, doc.view.top, rows, len(buffer.sels), buffer.primary,
               ctx.theme.name, tuple(sorted(ctx.diagnostics.items())), len(matches or ()))
        if getattr(self, "_bar_key", None) != key:
            self._bar_key = key
            self._bar = vertical_scrollbar(buffer, doc.view, rows, ctx, matches)
        return self._bar

    def _welcome_runs(self, y: int, width: int, theme: Theme):
        from .codecql_render import Style
        lines = [
            ("CodecQL", True), ("ChemQL editing, evolved", False), ("", False),
            ("Show All Commands        " + self.app.resolver.describe("commandPalette"), False),
            ("Go to File               " + self.app.resolver.describe("quickOpen"), False),
            ("New File                 " + self.app.resolver.describe("newFile"), False),
            ("Open File                " + self.app.resolver.describe("openFile"), False),
            ("Toggle Side Bar          " + self.app.resolver.describe("toggleSidebar"), False),
            ("Keyboard Shortcuts       " + self.app.resolver.describe("showKeybindings"), False),
        ]
        top = max(0, (self.size.height - len(lines)) // 2)
        index = y - top
        text, bold = lines[index] if 0 <= index < len(lines) else ("", False)
        text = text.center(width)[:width] if bold or not text else text.ljust(width)
        if 0 <= index < len(lines) and not bold and text.strip():
            left = max(0, (width - 40) // 2)
            text = (" " * left + text.strip()).ljust(width)[:width]
        style = Style(fg=theme.fg if bold else theme.gutter_fg, bg=theme.bg, bold=bold)
        return [(text.ljust(width)[:width], style)]

    # --- keyboard ----------------------------------------------------------------------------------
    def on_key(self, event: events.Key) -> None:
        app = self.app
        if _already_handled(event):
            event.stop()
            return
        _mark_handled(event)
        if app.active_doc is None and event.key not in ("ctrl+n", "ctrl+o", "ctrl+p", "f1", "ctrl+q"):
            result = app.resolver.feed(event.key)
            if result.command:
                event.stop()
                event.prevent_default()
                app.run_command(result.command)
            return
        result = app.resolver.feed(event.key)
        if result.pending:
            event.stop()
            event.prevent_default()
            app.set_message("(Ctrl+K) was pressed. Waiting for second key of chord...")
            return
        if result.swallowed:
            event.stop()
            event.prevent_default()
            app.set_message("The key combination is not a command.")
            return
        if result.command:
            event.stop()
            event.prevent_default()
            self.wake_cursor()
            app.run_command(result.command)
            return
        character = event.character
        if character and event.is_printable:
            event.stop()
            event.prevent_default()
            self.wake_cursor()
            app.type_text(character)
            return
        if event.key == "space":
            event.stop()
            event.prevent_default()
            app.type_text(" ")

    def on_paste(self, event: events.Paste) -> None:
        event.stop()
        if self.app.active_doc is not None:
            self.app.paste_text(event.text)

    # --- mouse -------------------------------------------------------------------------------------
    def on_mouse_down(self, event: events.MouseDown) -> None:
        doc = self.doc
        if doc is None or event.button != 1:
            return
        self.focus()
        self.wake_cursor()
        if doc.is_hex:
            self._hex_mouse_down(doc, event)
            return
        if self._hit_scrollbar(event.x, event.y):
            self._bar_drag = "v" if event.y < self.text_rows() else "h"
            self.capture_mouse()
            self._drag_scrollbar(event.x, event.y)
            return
        pos = self.position_at(event.x, event.y)
        buffer = doc.buffer
        chain = getattr(event, "chain", 1)
        alt = getattr(event, "alt", False) or getattr(event, "meta", False)
        if chain >= 3:
            buffer.set_cursor(pos)
            buffer.select_line()
        elif chain == 2:
            line = buffer.lines[pos[0]]
            start, end = word_range_at(line, pos[1])
            buffer.select_range((pos[0], start), (pos[0], end))
        elif alt or event.ctrl:
            buffer.set_cursor(pos, add=True)
        elif event.shift:
            buffer.set_cursor(pos, extend=True)
        else:
            buffer.set_cursor(pos)
        self._dragging = chain == 1 and not (alt or event.ctrl)
        self._drag_anchor = buffer.primary.anchor
        if self._dragging:
            self.capture_mouse()
        self.sync_view()

    def _hex_mouse_down(self, doc: Document, event) -> None:
        hexb = doc.hex
        if event.x >= self.size.width - 1:                        # the scroll bar
            self._bar_drag = "v"
            self.capture_mouse()
            self._drag_scrollbar(event.x, event.y)
            return
        if event.y == 0:
            return
        row = hexb.top + event.y - 1
        offset = byte_at(event.x, row, hexb.size, hexb.per_row)
        if offset is None:
            return
        hexb.set_cursor(offset, extend=event.shift)
        self._dragging = True
        self.capture_mouse()
        self.sync_view()

    def _hit_scrollbar(self, x: int, y: int) -> bool:
        rows = self.text_rows()
        if y >= rows:
            return self.needs_horizontal_bar()
        return x >= self.size.width - 1 and len(self.doc.buffer.lines) > rows

    def _drag_scrollbar(self, x: int, y: int) -> None:
        """Move the view to where the slider is being dragged (the cursor does not move)."""
        doc = self.doc
        if doc.is_hex:
            rows = max(1, self.size.height - 1)
            hexb = doc.hex
            hexb.top = scroll_from_track(max(0, hexb.rows - rows), rows, rows, min(max(y - 1, 0), rows - 1))
            self.refresh()
            return
        rows = self.text_rows()
        if self._bar_drag == "v":
            total = len(doc.buffer.lines)
            doc.view.top = scroll_from_track(total - 1, rows, rows, min(max(y, 0), rows - 1))
        elif self._bar_drag == "h":
            text_width = self.text_width()
            gutter = gutter_width(len(doc.buffer.lines))
            span = max(0, self._longest(doc) - text_width + 1)
            doc.view.left = scroll_from_track(span, text_width, text_width,
                                              min(max(x - gutter, 0), text_width - 1))
        self.refresh()

    def on_mouse_move(self, event: events.MouseMove) -> None:
        doc = self.doc
        if self._bar_drag and doc is not None:
            self._drag_scrollbar(event.x, event.y)
            return
        if not self._dragging or doc is None:
            return
        if doc.is_hex:
            hexb = doc.hex
            row = min(max(hexb.top + event.y - 1, 0), hexb.rows - 1)
            hexb.set_cursor(nearest_byte(event.x, row, hexb.size, hexb.per_row), extend=True)
            self.refresh()
            return
        pos = self.position_at(event.x, event.y)
        doc.buffer.set_selections([*doc.buffer.sels[:-1], Sel(self._drag_anchor or pos, pos)],
                                  keep_history_group=True)
        # drag past an edge to scroll
        if event.y < 0:
            doc.view.scroll(doc.buffer, lines=-1)
        elif event.y >= self.text_rows():
            doc.view.scroll(doc.buffer, lines=1)
        self.refresh()

    def on_mouse_up(self, event: events.MouseUp) -> None:
        if self._dragging or self._bar_drag:
            self._dragging = False
            self._bar_drag = None
            self.release_mouse()

    def on_mouse_scroll_down(self, event: events.MouseScrollDown) -> None:
        self._scroll(3, shift=event.shift)
        event.stop()

    def on_mouse_scroll_up(self, event: events.MouseScrollUp) -> None:
        self._scroll(-3, shift=event.shift)
        event.stop()

    def _scroll(self, lines: int, shift: bool = False) -> None:
        doc = self.doc
        if doc is None:
            return
        if doc.is_hex:
            doc.hex.scroll(lines, max(1, self.size.height - 1))
        elif shift:
            doc.view.scroll(doc.buffer, columns=lines * 2)
        else:
            doc.view.scroll(doc.buffer, lines=lines)
        self.refresh()


# --- tab bar -------------------------------------------------------------------------------------------------

class TabBar(Widget):
    DEFAULT_CSS = "TabBar { height: 1; }"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._hits: list = []

    def render_line(self, y: int) -> Strip:
        app = self.app
        if y != 0:
            return Strip([])
        tabs = [TabInfo(doc.title, doc.buffer.dirty, doc.path) for doc in app.docs]
        runs, self._hits = build_tab_bar(tabs, app.active_index, self.size.width, app.theme_obj)
        return Strip(segments_for(runs))

    def on_click(self, event: events.Click) -> None:
        for start, end, kind, index in self._hits:
            if start <= event.x < end:
                if event.button == 2 or kind == "close":
                    self.app.close_tab(index, user_action=True)
                else:
                    self.app.activate(index)
                event.stop()
                return


# --- status bar ----------------------------------------------------------------------------------------------------

class StatusBar(Widget):
    DEFAULT_CSS = "StatusBar { height: 1; }"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._hits: list = []

    def render_line(self, y: int) -> Strip:
        app = self.app
        left, right = app.status_items()
        runs, self._hits = build_status_bar(left, right, self.size.width, app.theme_obj)
        return Strip(segments_for(runs))

    def on_click(self, event: events.Click) -> None:
        for start, end, item in self._hits:
            if start <= event.x < end:
                self.app.status_clicked(item)
                event.stop()
                return


class PanelHeader(Widget):
    """PROBLEMS  OUTPUT  TERMINAL strip above the bottom panel."""

    DEFAULT_CSS = "PanelHeader { height: 1; }"
    TABS = (("problems", "PROBLEMS"), ("output", "OUTPUT"), ("terminal", "TERMINAL"))

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._hits: list = []

    def render_line(self, y: int) -> Strip:
        from .codecql_render import Style
        app = self.app
        theme = app.theme_obj
        runs, position, hits = [], 0, []
        for key, label in self.TABS:
            active = key == app.panel_mode
            count = f" {app.problem_count}" if key == "problems" and app.problem_count else ""
            text = f" {label}{count} "
            style = Style(fg=theme.tab_active_fg if active else theme.tab_inactive_fg, bg=theme.panel_bg,
                          bold=active, underline=active)
            runs.append((text, style))
            hits.append((position, position + len(text), key))
            position += len(text) + 1
            runs.append((" ", Style(bg=theme.panel_bg)))
        self._hits = hits
        used = sum(len(t) for t, _ in runs)
        close = "×"
        runs.append((" " * max(0, self.size.width - used - 2), Style(bg=theme.panel_bg)))
        runs.append((close + " ", Style(fg=theme.tab_inactive_fg, bg=theme.panel_bg)))
        return Strip(segments_for(runs))

    def on_click(self, event: events.Click) -> None:
        for start, end, key in self._hits:
            if start <= event.x < end:
                self.app.show_panel(key)
                event.stop()
                return
        if event.x >= self.size.width - 3:
            self.app.hide_panel()
            event.stop()


class ToggleButton(Static):
    """A tiny clickable label that runs a find-bar action."""

    def __init__(self, label: str, action: str, **kwargs):
        super().__init__(label, **kwargs)
        self.find_action_name = action

    def on_click(self, event: events.Click) -> None:
        self.app.find_action(self.find_action_name)
        event.stop()


class FindBar(Vertical):
    """Find / Replace row(s) above the editor (Ctrl+F / Ctrl+H)."""

    DEFAULT_CSS = """
    FindBar { height: auto; display: none; padding: 0 1; }
    FindBar Horizontal { height: 1; }
    FindBar Input { width: 1fr; height: 1; border: none; padding: 0 1; }
    FindBar .fb-label { width: auto; padding: 0 1; }
    FindBar #find-count { width: 14; }
    FindBar .fb-toggle { width: 4; text-align: center; }
    """

    def compose(self) -> ComposeResult:
        with Horizontal(id="find-row"):
            yield Static("Find", classes="fb-label", id="find-label")
            yield Input(placeholder="Find", id="find-input")
            yield ToggleButton("Aa", "toggle_case", classes="fb-toggle", id="toggle-case")
            yield ToggleButton("ab", "toggle_word", classes="fb-toggle", id="toggle-word")
            yield ToggleButton(".*", "toggle_regex", classes="fb-toggle", id="toggle-regex")
            yield Static("0 of 0", classes="fb-label", id="find-count")
            yield ToggleButton("↑", "find_previous", classes="fb-toggle", id="find-prev")
            yield ToggleButton("↓", "find_next", classes="fb-toggle", id="find-next")
            yield ToggleButton("×", "close_find", classes="fb-toggle", id="find-close")
        with Horizontal(id="replace-row"):
            yield Static("Repl", classes="fb-label", id="replace-label")
            yield Input(placeholder="Replace", id="replace-input")
            yield ToggleButton("→1", "replace_one", classes="fb-toggle", id="replace-one")
            yield ToggleButton("→∗", "replace_all", classes="fb-toggle", id="replace-all")

    def on_key(self, event: events.Key) -> None:
        """Keys the inputs do not use: Esc closes, F3/Enter navigate, Alt+C/W/R toggle."""
        key = event.key
        handled = True
        if key == "escape":
            self.app.find_action("close_find")
        elif key in ("f3", "ctrl+g"):
            self.app.find_action("find_next")
        elif key == "shift+f3":
            self.app.find_action("find_previous")
        elif key == "alt+c":
            self.app.find_action("toggle_case")
        elif key == "alt+w":
            self.app.find_action("toggle_word")
        elif key == "alt+r":
            self.app.find_action("toggle_regex")
        elif key in ("ctrl+alt+enter",):
            self.app.find_action("replace_all")
        elif key == "shift+enter":
            self.app.find_action("find_previous")
        else:
            handled = False
        if handled:
            event.stop()
            event.prevent_default()


# --- modal dialogs ----------------------------------------------------------------------------------------------

class QuickPick(ModalScreen):
    """Command Palette / Quick Open: a filter box over a list. Dismisses with the chosen value."""

    DEFAULT_CSS = """
    QuickPick { align: center top; background: rgba(0, 0, 0, 0.35); }
    QuickPick #qp { width: 70%; max-width: 100; height: auto; max-height: 70%; margin-top: 2;
                    border: round $primary; padding: 0; }
    QuickPick Input { border: none; height: 1; padding: 0 1; }
    QuickPick OptionList { height: auto; max-height: 18; border: none; padding: 0; }
    """

    def __init__(self, items: list[tuple[str, str, str]], placeholder: str = "", initial: str = "",
                 theme: Theme = DARK_PLUS, limit: int = 200):
        super().__init__()
        self.items = items              # (label, value, hint)
        self.placeholder = placeholder
        self.initial = initial
        self.theme_obj = theme
        self.limit = limit
        self._shown: list[tuple[str, str, str]] = []

    def compose(self) -> ComposeResult:
        with Vertical(id="qp"):
            yield Input(value=self.initial, placeholder=self.placeholder, id="qp-input")
            yield OptionList(id="qp-list")

    def on_mount(self) -> None:
        box = self.query_one("#qp")
        box.styles.background = self.theme_obj.input_bg if self.theme_obj.dark else self.theme_obj.sidebar_bg
        self.query_one("#qp-input", Input).focus()
        self.refill(self.initial)

    def refill(self, query: str) -> None:
        from .codecql_model import fuzzy_score
        ranked = []
        for item in self.items:
            score = fuzzy_score(query, item[0])
            if score is not None:
                ranked.append((score, item))
        ranked.sort(key=lambda pair: -pair[0])
        self._shown = [item for _score, item in ranked[:self.limit]]
        options = self.query_one("#qp-list", OptionList)
        options.clear_options()
        for index, (label, _value, hint) in enumerate(self._shown):
            text = Text(label)
            if hint:
                text.append("   " + hint, style="dim")
            options.add_option(Option(text, id=str(index)))
        if self._shown:
            options.highlighted = 0

    def on_input_changed(self, event: Input.Changed) -> None:
        self.refill(event.value)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        options = self.query_one("#qp-list", OptionList)
        index = options.highlighted if options.highlighted is not None else (0 if self._shown else None)
        if index is None:
            self.dismiss(None)
        else:
            self.dismiss(self._shown[index][1])

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(self._shown[int(event.option.id)][1])
        event.stop()

    def on_key(self, event: events.Key) -> None:
        options = self.query_one("#qp-list", OptionList)
        if event.key == "escape":
            self.dismiss(None)
        elif event.key == "down":
            options.action_cursor_down()
        elif event.key == "up":
            options.action_cursor_up()
        elif event.key in ("pagedown", "pageup"):
            for _ in range(8):
                (options.action_cursor_down if event.key == "pagedown" else options.action_cursor_up)()
        else:
            return
        event.stop()
        event.prevent_default()


class PromptScreen(ModalScreen):
    """A one-line prompt (Go to Line, Save As, Open path ...). Dismisses with the text or None."""

    DEFAULT_CSS = """
    PromptScreen { align: center top; background: rgba(0, 0, 0, 0.35); }
    PromptScreen #prompt { width: 60%; max-width: 90; height: auto; margin-top: 2;
                           border: round $primary; padding: 0 1; }
    PromptScreen Input { border: none; height: 1; padding: 0; }
    """

    def __init__(self, title: str, value: str = "", placeholder: str = ""):
        super().__init__()
        self.title_text, self.value, self.placeholder = title, value, placeholder

    def compose(self) -> ComposeResult:
        with Vertical(id="prompt"):
            yield Static(self.title_text, id="prompt-title")
            yield Input(value=self.value, placeholder=self.placeholder, id="prompt-input")

    def on_mount(self) -> None:
        self.query_one("#prompt").styles.background = self.app.theme_obj.input_bg
        field = self.query_one("#prompt-input", Input)
        field.focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.dismiss(event.value)

    def on_key(self, event: events.Key) -> None:
        if event.key == "escape":
            self.dismiss(None)
            event.stop()


class ConfirmScreen(ModalScreen):
    """Save / Don't Save / Cancel, as VS Code asks before discarding changes."""

    DEFAULT_CSS = """
    ConfirmScreen { align: center middle; background: rgba(0, 0, 0, 0.45); }
    ConfirmScreen #confirm { width: 62; height: auto; border: round $primary; padding: 1 2; }
    ConfirmScreen #confirm-buttons { height: 3; margin-top: 1; align-horizontal: right; }
    ConfirmScreen Button { margin-left: 1; min-width: 14; }
    """
    BINDINGS = [
        Binding("s", "choose('save')", show=False), Binding("y", "choose('save')", show=False),
        Binding("d", "choose('discard')", show=False), Binding("n", "choose('discard')", show=False),
        Binding("escape", "choose('cancel')", show=False), Binding("c", "choose('cancel')", show=False),
    ]

    def __init__(self, message: str, save_label: str = "Save"):
        super().__init__()
        self.message, self.save_label = message, save_label

    def compose(self) -> ComposeResult:
        with Vertical(id="confirm"):
            yield Static(self.message)
            with Horizontal(id="confirm-buttons"):
                yield Button(self.save_label, id="save", variant="primary")
                yield Button("Don't Save", id="discard")
                yield Button("Cancel", id="cancel")

    def on_mount(self) -> None:
        self.query_one("#confirm").styles.background = self.app.theme_obj.input_bg
        self.query_one("#save", Button).focus()

    def action_choose(self, choice: str) -> None:
        self.dismiss(choice)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id)


# --- the application ---------------------------------------------------------------------------------------------------

@dataclass
class Options:
    word_highlight: bool = True
    indent_guides: bool = True


class CodecqlApp(App):
    """The CodecQL editor."""

    ENABLE_COMMAND_PALETTE = False
    TITLE = "CodecQL"
    CSS = """
    Screen { layout: vertical; }
    #body { height: 1fr; }
    #sidebar { width: 30; }
    #sidebar-title { height: 1; padding: 0 2; text-style: bold; }
    #tree { height: 1fr; }
    #main { width: 1fr; }
    #breadcrumb { height: 1; padding: 0 2; }
    #panel { height: 12; display: none; }
    #problems, #output { height: 1fr; border: none; padding: 0 1; }
    #shell { height: 1; border: none; padding: 0 1; display: none; }
    Input { border: none; }
    Input:focus { border: none; }
    DirectoryTree { background: transparent; }
    """
    BINDINGS = [
        Binding("ctrl+c", "copy_key", show=False, priority=True),
        Binding("ctrl+q", "quit_key", show=False, priority=True),
    ]

    def __init__(self, files: Optional[list[str]] = None, root: Optional[str] = None,
                 keymap: Optional[dict] = None, theme: str = "Dark+"):
        super().__init__()
        self.initial_files = list(files or [])
        self.root = os.path.abspath(root or (os.path.dirname(os.path.abspath(files[0])) if files else os.getcwd()))
        self.docs: list[Document] = []
        self.active_index = 0
        self.resolver = KeyResolver(keymap)
        self.profiles = load_highlighting_profiles()
        self.theme_obj: Theme = THEMES.get(theme, DARK_PLUS)
        self.options = Options()
        self.find_visible = False
        self.find_origin = (0, 0)
        self.panel_mode = "problems"
        self.problem_count = 0
        self.message = ""
        self._message_at = 0.0
        self._closed_tabs: list[str] = []
        self._untitled = 0
        self._proc: Optional[asyncio.subprocess.Process] = None
        self._diag: dict[int, tuple[int, dict]] = {}
        self._problem_state = (None, None)
        self._clip = ""
        self._clip_linewise = False
        self._last_close = 0.0
        self.errors: list[tuple[str, str]] = []
        self._problem_lines: list[int] = []
        self._ui = self._build_ui_commands()

    # --- never crash ---------------------------------------------------------------------------------
    def report_internal_error(self, where: str, error: BaseException) -> None:
        """An unexpected exception in a handler: log it and carry on instead of exiting."""
        path = log_internal_error(where, error)
        self.errors.append((where, f"{type(error).__name__}: {error}"))
        suffix = f" (details: {path})" if path else ""
        try:
            self.set_message(f"Internal error in {where.split('.')[-1]}: {error}{suffix}")
        except Exception:
            pass

    def push_screen(self, screen, callback=None, *args, **kwargs):
        """Like App.push_screen, but a bug in the callback cannot take the editor down."""
        if callback is not None:
            inner = callback

            def guarded(result):
                try:
                    return inner(result)
                except Exception as error:      # noqa: BLE001
                    self.report_internal_error(getattr(inner, "__qualname__", "dialog callback"), error)
            callback = guarded
        return super().push_screen(screen, callback, *args, **kwargs)

    # --- layout ------------------------------------------------------------------------------------
    def compose(self) -> ComposeResult:
        with Horizontal(id="body"):
            with Vertical(id="sidebar"):
                yield Static("EXPLORER", id="sidebar-title")
                yield DirectoryTree(self.root, id="tree")
            with Vertical(id="main"):
                yield TabBar(id="tabbar")
                yield Static("", id="breadcrumb")
                yield FindBar(id="findbar")
                yield CodeArea(id="editor")
                with Vertical(id="panel"):
                    yield PanelHeader(id="panel-header")
                    yield OptionList(id="problems")
                    yield RichLog(id="output", highlight=False, markup=False, wrap=False)
                    yield Input(placeholder="Type a command and press Enter", id="shell")
        yield StatusBar(id="statusbar")

    def on_mount(self) -> None:
        self.apply_theme()
        for path in self.initial_files:
            self.open_path(path)
        self.editor.focus()
        self.set_interval(0.4, self.tick)
        self.touch()

    @property
    def editor(self) -> CodeArea:
        return self.query_one("#editor", CodeArea)

    @property
    def active_doc(self) -> Optional[Document]:
        if not self.docs:
            return None
        self.active_index = min(max(self.active_index, 0), len(self.docs) - 1)
        return self.docs[self.active_index]

    def apply_theme(self) -> None:
        theme = self.theme_obj
        paint = {
            "#sidebar": theme.sidebar_bg, "#sidebar-title": theme.sidebar_bg, "#tree": theme.sidebar_bg,
            "#tabbar": theme.tab_bar_bg, "#breadcrumb": theme.bg, "#findbar": theme.sidebar_bg,
            "#editor": theme.bg, "#panel": theme.panel_bg, "#panel-header": theme.panel_bg,
            "#problems": theme.panel_bg, "#output": theme.panel_bg, "#shell": theme.input_bg,
            "#statusbar": theme.status_bg, "#main": theme.bg, "#body": theme.bg,
        }
        for selector, colour in paint.items():
            try:
                self.query_one(selector).styles.background = colour
            except Exception:
                pass
        for selector, colour in (("#sidebar-title", theme.sidebar_fg), ("#breadcrumb", theme.gutter_fg),
                                 ("#tree", theme.sidebar_fg), ("#problems", theme.fg), ("#output", theme.fg),
                                 ("#shell", theme.fg)):
            try:
                self.query_one(selector).styles.color = colour
            except Exception:
                pass
        for widget_id in ("find-input", "replace-input"):
            try:
                self.query_one(f"#{widget_id}").styles.background = theme.input_bg
            except Exception:
                pass
        self.screen.styles.background = theme.bg
        self.refresh()

    # --- command dispatch -------------------------------------------------------------------------------
    def _build_ui_commands(self) -> dict[str, Callable[[], None]]:
        commands: dict[str, Callable[[], None]] = {
            "save": self.save, "saveAs": self.save_as, "saveAll": self.save_all,
            "openFile": self.open_dialog, "newFile": self.new_file, "closeTab": self.close_active_tab,
            "closeAllTabs": self.close_all, "reopenClosedTab": self.reopen_closed, "revertFile": self.revert,
            "nextTab": lambda: self.activate(self.active_index + 1), "previousTab": lambda: self.activate(self.active_index - 1),
            "quit": self.request_quit, "quickOpen": self.quick_open, "commandPalette": self.command_palette,
            "gotoLine": self.goto_line, "find": lambda: self.open_find(False), "replace": lambda: self.open_find(True),
            "findNext": lambda: self.find_action("find_next"), "findPrevious": lambda: self.find_action("find_previous"),
            "toggleSidebar": self.toggle_sidebar, "togglePanel": self.toggle_panel,
            "focusExplorer": self.focus_explorer, "showProblems": lambda: self.show_panel("problems"),
            "showOutput": lambda: self.show_panel("output"), "showTerminal": lambda: self.show_panel("terminal"),
            "toggleTheme": self.toggle_theme, "toggleIndentGuides": self.toggle_guides,
            "toggleWordHighlight": self.toggle_word_highlight, "showKeybindings": self.show_keybindings,
            "reopenAsHex": lambda: self.reopen_as("hex"), "reopenAsText": lambda: self.reopen_as("text"),
            "hexCopyText": self.hex_copy_text, "hexRow8": lambda: self.hex_row(8),
            "hexRow16": lambda: self.hex_row(16), "hexRow32": lambda: self.hex_row(32),
            "run": self.run_file, "stopRun": self.stop_run, "openNotebook": self.open_notebook, "cut": self.cut, "copy": self.copy,
            "paste": self.paste, "scrollUp": lambda: self.scroll_view(-1), "scrollDown": lambda: self.scroll_view(1),
        }
        for number in range(1, 10):
            commands[f"tab{number}"] = (lambda n=number: self.activate(len(self.docs) - 1 if n == 9 else n - 1))
        return commands

    def run_command(self, name: str) -> None:
        """Run any command by id: a UI command, or an editing command on the active buffer."""
        doc = self.active_doc
        if doc is not None and doc.is_hex and self._run_hex_command(doc, name):
            self.touch()
            return
        if name in self._ui:
            if doc is None and name in ("cut", "copy", "paste", "closeTab", "save", "saveAs", "revertFile",
                                        "scrollUp", "scrollDown"):
                return
            self._ui[name]()
            self.touch()
            return
        if doc is None:
            return
        if name == "collapseSelection" and self.find_visible:
            self.find_action("close_find")
            return
        if name in ("indent", "cursorRight") and self._accept_ghost(doc, name):
            return
        if run_buffer_command(doc.buffer, name, max(1, self.editor.size.height - 1)):
            self.touch()

    def on_key(self, event: events.Key) -> None:
        """Global shortcuts while focus is outside the editor (find box, tree, panel)."""
        if isinstance(self.focused, CodeArea) or isinstance(self.screen, ModalScreen):
            return
        if _already_handled(event):
            return
        _mark_handled(event)
        result = self.resolver.feed(event.key)
        if result.pending or result.swallowed:
            event.stop()
            return
        if result.command and result.command in self._ui and result.command not in ("cut", "copy", "paste"):
            event.stop()
            event.prevent_default()
            self.run_command(result.command)

    def action_copy_key(self) -> None:
        focused = self.focused
        if isinstance(focused, Input):
            action = getattr(focused, "action_copy", None)
            if action:
                action()
            return
        self.run_command("copy")

    def action_quit_key(self) -> None:
        self.request_quit()

    def touch(self) -> None:
        """Something changed: scroll, repaint, refresh find count."""
        try:
            self.editor.sync_view()
            for selector in ("#tabbar", "#statusbar", "#panel-header"):
                self.query_one(selector).refresh()
            if self.find_visible:
                self.update_find_count()
        except Exception:
            pass

    def tick(self) -> None:
        """Periodic upkeep: diagnostics and the Problems list follow the text."""
        doc = self.active_doc
        if doc is None:
            return
        state = (doc.buffer.uid, doc.buffer.version)
        if state != self._problem_state:
            self._problem_state = state
            self.refresh_problems()
            self.query_one("#editor").refresh()
        self.query_one("#statusbar").refresh()
        self.query_one("#tabbar").refresh()
        self.query_one("#breadcrumb", Static).update(self._breadcrumb())

    def _breadcrumb(self) -> str:
        doc = self.active_doc
        if doc is None or not doc.path:
            return ""
        try:
            relative = os.path.relpath(os.path.abspath(doc.path), self.root)
        except ValueError:
            relative = doc.path
        return " › ".join(Path(relative).parts)

    # --- messages and status ----------------------------------------------------------------------------
    def set_message(self, text: str) -> None:
        self.message, self._message_at = text, time.monotonic()
        try:
            self.query_one("#statusbar").refresh()
        except Exception:
            pass

    def status_items(self):
        doc = self.active_doc
        errors, warnings = self.problem_counts()
        left = [("problems", f"⊗ {errors}  ⚠ {warnings}")]
        prefix = self.resolver.pending_prefix
        if prefix:
            shown = "(Ctrl+K) was pressed. Waiting for second key of chord..."
        else:
            shown = self.message if time.monotonic() - self._message_at < 6 else ""
        if shown:
            left.append(("message", shown))
        right = []
        if doc is not None and doc.is_hex:
            hexb = doc.hex
            position = f"Offset 0x{hexb.cursor:08X}"
            if hexb.has_selection():
                first, last = hexb.selection()
                position += f" ({last - first + 1:,} bytes selected)"
            right = [("pos", position), ("inspector", hexb.describe()),
                     ("size", f"{hexb.size:,} bytes"), ("lang", "Hex")]
        elif doc is not None:
            buffer = doc.buffer
            line, column = buffer.cursor
            visual = visual_column(buffer.lines[line], column, buffer.tab_size) + 1
            position = f"Ln {line + 1}, Col {visual}"
            summary = buffer.selection_summary()
            if summary:
                position += " " + summary
            if len(buffer.sels) > 1:
                position = f"{len(buffer.sels)} selections " + position if buffer.has_selection() \
                    else f"{len(buffer.sels)} cursors"
            right = [
                ("pos", position),
                ("indent", "Tab Size: " + str(buffer.tab_size) if buffer.indent_unit == "\t"
                 else f"Spaces: {len(buffer.indent_unit)}"),
                ("encoding", "UTF-8"),
                ("eol", "CRLF" if buffer.eol == "\r\n" else "LF"),
                ("lang", buffer.language),
            ]
        return left, right

    def status_clicked(self, item: str) -> None:
        doc = self.active_doc
        if item == "pos":
            self.goto_line()
        elif item == "lang" and doc is not None and doc.path:
            self.command_palette()
        elif item == "problems":
            self.show_panel("problems")
        elif item in ("inspector", "size", "encoding"):
            pass
        elif item == "eol" and doc and not doc.is_hex:
            doc.buffer.eol = "\n" if doc.buffer.eol == "\r\n" else "\r\n"
            doc.buffer.version += 1
            self.set_message("End of line sequence: " + ("CRLF" if doc.buffer.eol == "\r\n" else "LF"))
        elif item == "indent" and doc and not doc.is_hex:
            to_tabs = doc.buffer.indent_unit != "\t"
            doc.buffer.convert_indentation(to_tabs=to_tabs)
            self.set_message("Indentation converted to " + ("tabs" if to_tabs else "spaces"))
        elif item == "lang":
            self.command_palette()
        self.touch()

    # --- diagnostics / problems --------------------------------------------------------------------------------
    def _diagnostic_items(self, doc: Document):
        if doc.is_hex:
            return [], []
        errors = compute_diagnostics(doc.buffer.lines, doc.path, "error")
        warnings = compute_diagnostics(doc.buffer.lines, doc.path, "warning")
        return errors, warnings

    def diagnostics_for(self, doc: Document) -> dict:
        if doc.is_hex:
            return {}
        cached = self._diag.get(doc.buffer.uid)
        if cached and cached[0] == doc.buffer.version:
            return cached[1]
        errors, warnings = self._diagnostic_items(doc)
        by_line: dict[int, str] = {}
        for number, _severity, _message in warnings:
            by_line[number - 1] = "warning"
        for number, _severity, _message in errors:
            by_line[number - 1] = "error"
        self._diag[doc.buffer.uid] = (doc.buffer.version, by_line)
        return by_line

    def problem_counts(self) -> tuple[int, int]:
        doc = self.active_doc
        if doc is None:
            return 0, 0
        errors, warnings = self._diagnostic_items(doc)
        return len(errors), len(warnings)

    def refresh_problems(self) -> None:
        doc = self.active_doc
        options = self.query_one("#problems", OptionList)
        options.clear_options()
        if doc is None:
            self.problem_count = 0
            return
        errors, warnings = self._diagnostic_items(doc)
        items = sorted([*errors, *warnings], key=lambda item: item[0])
        self.problem_count = len(items)
        self._problem_lines = [number for number, _severity, _message in items]
        for index, (number, severity, message) in enumerate(items):
            icon = "⊗" if severity == "Error" else "⚠"
            colour = self.theme_obj.error if severity == "Error" else self.theme_obj.warning
            text = Text()
            text.append(icon + " ", style=colour)
            text.append(f"{message}  ")
            text.append(f"{doc.title} [Ln {number}]", style="dim")
            options.add_option(Option(text, id=str(index)))
        if not items:
            options.add_option(Option(Text("No problems have been detected in the workspace.", style="dim"),
                                      id="none", disabled=True))

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option_list.id != "problems" or event.option.id in (None, "none"):
            return
        doc = self.active_doc
        index = int(event.option.id)
        if doc and 0 <= index < len(self._problem_lines):
            doc.buffer.go_to_line(self._problem_lines[index])
            self.editor.focus()
            self.touch()

    # --- ghost-text suggestions ---------------------------------------------------------------------------------
    def ghost_text(self, doc: Document):
        if doc.is_hex:
            return None
        buffer = doc.buffer
        if len(buffer.sels) != 1 or not buffer.primary.empty or not self.editor.has_focus:
            return None
        line_index, column = buffer.cursor
        line = buffer.lines[line_index]
        if column != len(line):
            return None
        try:
            suffix = self.profiles.get_suggestion_suffix(
                doc.path or "", line, column, previous_lines=buffer.lines[:line_index])
        except (AttributeError, re.error):
            return None
        return (line_index, suffix) if suffix else None

    def _accept_ghost(self, doc: Document, command: str) -> bool:
        ghost = self.ghost_text(doc)
        if not ghost:
            return False
        doc.buffer.insert_text(ghost[1], kind="suggestion")
        self.touch()
        return True

    # --- editing helpers used by the editor widget -----------------------------------------------------------------------
    def type_text(self, text: str) -> None:
        doc = self.active_doc
        if doc is None:
            return
        if doc.is_hex:
            self.set_message("The hex viewer is read-only. Use 'Reopen Editor as Text' to edit this file.")
            return
        if len(text) == 1:
            doc.buffer.type_char(text)
        else:
            doc.buffer.insert_text(text, kind="paste")
        self.touch()

    def paste_text(self, text: str) -> None:
        doc = self.active_doc
        if doc is None:
            return
        if doc.is_hex:
            self.set_message("The hex viewer is read-only.")
            return
        doc.buffer.paste(text, linewise=self._clip_linewise and text == self._clip)
        self.touch()

    def _set_clipboard(self, text: str, linewise: bool) -> None:
        self._clip, self._clip_linewise = text, linewise
        try:
            if _write_system_clipboard(text):
                return
        except Exception:
            pass
        copier = getattr(self, "copy_to_clipboard", None)      # OSC 52 through the terminal
        if copier:
            try:
                copier(text)
            except Exception:
                pass

    def copy(self) -> None:
        doc = self.active_doc
        if doc is None:
            return
        text = doc.buffer.copy_text()
        self._set_clipboard(text, doc.buffer.clipboard_linewise)

    def cut(self) -> None:
        doc = self.active_doc
        if doc is None:
            return
        text = doc.buffer.cut()
        self._set_clipboard(text, doc.buffer.clipboard_linewise)

    def paste(self) -> None:
        text = None
        try:
            text = _read_system_clipboard()
        except Exception:
            text = None
        if text is None:
            text = self._clip
        if text:
            self.paste_text(text)

    def scroll_view(self, lines: int) -> None:
        doc = self.active_doc
        if doc:
            doc.view.scroll(doc.buffer, lines=lines)
            self.editor.refresh()

    # --- files and tabs ---------------------------------------------------------------------------------------------------------
    def open_path(self, path: str, activate: bool = True, mode: str = "auto") -> Optional[Document]:
        """Open a file in a tab. Binary files open in the hex viewer (mode "auto"); `mode`
        can force "hex" or "text"."""
        path = os.path.abspath(path)
        exists = os.path.exists(path)
        as_hex = exists and (mode == "hex" or (mode == "auto" and is_binary_file(path)))
        for index, doc in enumerate(self.docs):
            if doc.path and os.path.abspath(doc.path) == path and doc.is_hex == as_hex:
                if activate:
                    self.activate(index)
                return doc
        try:
            if as_hex:
                doc = Document(Buffer("", path), HexBuffer(path))
                if mode == "auto":
                    self.set_message("Binary file: opened in the hex viewer (read-only)")
            else:
                doc = Document(Buffer.from_file(path) if exists else Buffer("", path))
        except OSError as error:
            self.set_message(f"Cannot open {path}: {error}")
            return None
        self.docs.append(doc)
        if activate:
            self.active_index = len(self.docs) - 1
        self._after_tab_change()
        return doc

    def reopen_as(self, mode: str) -> None:
        """Show the active file in the hex viewer or as text (replacing its tab)."""
        doc = self.active_doc
        if doc is None or not doc.path or not os.path.exists(doc.path):
            self.set_message("Only a file that exists on disk can be reopened this way.")
            return
        if mode == "text" and not doc.is_hex:
            self.set_message("This file is already open as text.")
            return
        if mode == "hex" and doc.is_hex:
            self.set_message("This file is already open in the hex viewer.")
            return
        if mode == "hex" and doc.buffer.dirty:
            self.set_message("Save your changes first: the hex viewer shows the file on disk.")
            return
        index = self.active_index
        replacement = self.open_path(doc.path, mode=mode)
        if replacement is None or replacement is doc:
            return
        self.docs.remove(doc)
        self.docs.remove(replacement)
        self.docs.insert(min(index, len(self.docs)), replacement)
        self.active_index = self.docs.index(replacement)
        self._after_tab_change()

    def new_file(self) -> None:
        self._untitled += 1
        doc = Document(Buffer("", None))
        doc.untitled_number = self._untitled
        self.docs.append(doc)
        self.active_index = len(self.docs) - 1
        self._after_tab_change()

    def activate(self, index: int) -> None:
        if not self.docs:
            return
        self.active_index = index % len(self.docs)
        self._after_tab_change()

    def _after_tab_change(self) -> None:
        self._problem_state = (None, None)
        self.refresh_problems()
        doc = self.active_doc
        if doc is not None:
            self.sub_title = doc.title
        self.touch()
        try:
            self.editor.focus()
            self.editor.sync_view(force=True)
        except Exception:
            pass

    def save(self, then: Optional[Callable[[], None]] = None) -> None:
        doc = self.active_doc
        if doc is None:
            return
        if doc.is_hex:
            self.set_message("The hex viewer is read-only; the file was not changed.")
            return
        if not doc.path:
            self.save_as(then)
            return
        self._write(doc)
        if then:
            then()

    def _write(self, doc: Document) -> bool:
        if doc.is_hex:          # its buffer is an empty placeholder: saving would wipe the file
            self.set_message("The hex viewer is read-only; the file was not changed.")
            return False
        try:
            doc.buffer.save()
        except OSError as error:
            self.set_message(f"Failed to save {doc.title}: {error}")
            return False
        self.set_message(f"Saved {doc.path}")
        return True

    def save_as(self, then: Optional[Callable[[], None]] = None) -> None:
        doc = self.active_doc
        if doc is None:
            return
        if doc.is_hex:
            self.set_message("The hex viewer is read-only; use 'Reopen Editor as Text' first.")
            return

        def done(value: Optional[str]) -> None:
            if not value or not value.strip():
                return
            target = os.path.abspath(os.path.expanduser(value.strip()))
            try:
                doc.buffer.save(target)
            except OSError as error:
                self.set_message(f"Failed to save: {error}")
                return
            self.set_message(f"Saved {target}")
            self.touch()
            try:
                self.query_one("#tree", DirectoryTree).reload()
            except Exception:
                pass
            if then:
                then()

        self.push_screen(PromptScreen("Save As (file name)", doc.path or os.path.join(self.root, ""),
                                      "path/to/file.cql"), done)

    def save_all(self) -> None:
        saved = 0
        for doc in self.docs:
            if doc.buffer.dirty and doc.path and self._write(doc):
                saved += 1
        self.set_message(f"Saved {saved} file(s)")

    def revert(self) -> None:
        doc = self.active_doc
        if doc and doc.is_hex:
            doc.hex.reload()
            self.set_message(f"Reloaded {doc.title}")
            return
        if doc and doc.path and os.path.exists(doc.path):
            fresh = Buffer.from_file(doc.path)
            doc.buffer.set_text(fresh.text())
            self.set_message(f"Reverted {doc.title}")

    def close_active_tab(self) -> None:
        """Ctrl+W: close exactly the tab that is showing."""
        self.close_tab(self.active_index, user_action=True)

    def close_tab(self, index: int, force: bool = False, then: Optional[Callable[[], None]] = None,
                  user_action: bool = False) -> None:
        """Close one tab. A key press or click that reaches us twice must not close two."""
        if user_action:
            now = time.monotonic()
            if now - self._last_close < 0.2:
                return
            self._last_close = now
        if not 0 <= index < len(self.docs):
            return
        doc = self.docs[index]
        if doc.buffer.dirty and not force:
            def decided(choice: Optional[str]) -> None:
                if choice == "save":
                    self.active_index = index
                    if doc.path:
                        if self._write(doc):
                            self.close_tab(index, force=True, then=then)
                    else:
                        self.save_as(lambda: self.close_tab(index, force=True, then=then))
                elif choice == "discard":
                    self.close_tab(index, force=True, then=then)
            self.activate(index)
            self.push_screen(ConfirmScreen(f"Do you want to save the changes you made to {doc.title}?\n"
                                           "Your changes will be lost if you don't save them."), decided)
            return
        if doc.path:
            self._closed_tabs.append(doc.path)
        self._diag.pop(doc.buffer.uid, None)
        del self.docs[index]
        if self.active_index >= index and self.active_index > 0:
            self.active_index -= 1
        self._after_tab_change()
        if then:
            then()

    def close_all(self) -> None:
        if not self.docs:
            return
        self.close_tab(0, then=self.close_all if len(self.docs) > 0 else None)

    def reopen_closed(self) -> None:
        while self._closed_tabs:
            path = self._closed_tabs.pop()
            if os.path.exists(path):
                self.open_path(path)
                return
        self.set_message("No recently closed editor")

    def open_dialog(self) -> None:
        def done(value: Optional[str]) -> None:
            if value and value.strip():
                self.open_path(os.path.expanduser(value.strip()))
        self.push_screen(PromptScreen("Open File (path)", os.path.join(self.root, ""), "path/to/file"), done)

    def on_directory_tree_file_selected(self, event) -> None:
        self.open_path(str(event.path))

    def request_quit(self) -> None:
        dirty = [doc for doc in self.docs if doc.buffer.dirty]
        if not dirty:
            self.exit()
            return
        names = ", ".join(doc.title for doc in dirty[:4]) + ("..." if len(dirty) > 4 else "")

        def decided(choice: Optional[str]) -> None:
            if choice == "save":
                for doc in dirty:
                    if doc.path:
                        self._write(doc)
                still = [doc for doc in dirty if doc.buffer.dirty]
                if still:
                    self.set_message("Some files have no name; use Save As first.")
                    self.activate(self.docs.index(still[0]))
                else:
                    self.exit()
            elif choice == "discard":
                self.exit()
        self.push_screen(ConfirmScreen(f"Do you want to save the changes to {len(dirty)} file(s)?\n{names}",
                                       save_label="Save All"), decided)

    # --- hex viewer -----------------------------------------------------------------------------------------------
    _HEX_MOVES = {
        "cursorLeft": ("left", False), "cursorRight": ("right", False), "cursorUp": ("up", False),
        "cursorDown": ("down", False), "cursorLeftSelect": ("left", True), "cursorRightSelect": ("right", True),
        "cursorUpSelect": ("up", True), "cursorDownSelect": ("down", True),
        "cursorWordLeft": ("left", False), "cursorWordRight": ("right", False),
        "cursorWordLeftSelect": ("left", True), "cursorWordRightSelect": ("right", True),
        "cursorHome": ("home", False), "cursorEnd": ("end", False),
        "cursorHomeSelect": ("home", True), "cursorEndSelect": ("end", True),
        "cursorTop": ("top", False), "cursorBottom": ("bottom", False),
        "cursorTopSelect": ("top", True), "cursorBottomSelect": ("bottom", True),
        "cursorPageUp": ("pageup", False), "cursorPageDown": ("pagedown", False),
        "cursorPageUpSelect": ("pageup", True), "cursorPageDownSelect": ("pagedown", True),
    }
    _HEX_READ_ONLY_NOTE = "The hex viewer is read-only. Use 'Reopen Editor as Text' to edit this file."

    def _run_hex_command(self, doc: Document, name: str) -> bool:
        """Commands for a hex tab. True when handled here, False to fall through to the UI table."""
        hexb = doc.hex
        rows = max(1, self.editor.size.height - 1)
        if name in self._HEX_MOVES:
            kind, select = self._HEX_MOVES[name]
            hexb.move(kind, select=select, page_rows=max(1, rows - 1))
            return True
        if name == "selectAll":
            hexb.select_all()
        elif name == "collapseSelection":
            hexb.set_cursor(hexb.cursor)
        elif name == "copy":
            self._set_clipboard(hexb.copy_hex(), False)
            self.set_message(f"Copied {len(hexb.selected_bytes())} byte(s) as hex")
        elif name in ("find", "replace"):
            self.hex_find()
        elif name == "findNext":
            self.hex_find_next(False)
        elif name == "findPrevious":
            self.hex_find_next(True)
        elif name == "gotoLine":
            self.hex_goto()
        elif name == "scrollUp":
            hexb.scroll(-1, rows)
        elif name == "scrollDown":
            hexb.scroll(1, rows)
        elif name in ("cut", "paste") or (name in BUFFER_COMMANDS and name != "collapseSelection"):
            self.set_message(self._HEX_READ_ONLY_NOTE)
        else:
            return False
        return True

    def hex_copy_text(self) -> None:
        doc = self.active_doc
        if doc is not None and doc.is_hex:
            self._set_clipboard(doc.hex.copy_text(), False)
            self.set_message(f"Copied {len(doc.hex.selected_bytes())} byte(s) as text")

    def hex_row(self, per_row: int) -> None:
        doc = self.active_doc
        if doc is not None and doc.is_hex:
            doc.hex_preferred = per_row
            self.set_message(f"{per_row} bytes per row (fewer if the window is narrow)")
            self.editor.sync_view(force=True)

    def hex_find(self) -> None:
        doc = self.active_doc
        if doc is None or not doc.is_hex:
            return
        hexb = doc.hex

        def done(value: Optional[str]) -> None:
            if value is None or not value.strip():
                return
            try:
                hexb.last_query = parse_find_query(value)
            except ValueError as error:
                self.set_message(str(error))
                return
            hexb.query_text = value
            self.hex_find_next(False)

        self.push_screen(PromptScreen("Find in file (text, or hex such as 0x DE AD BE EF)",
                                      hexb.query_text, "text or 0x.. hex bytes"), done)

    def hex_find_next(self, backward: bool) -> None:
        doc = self.active_doc
        if doc is None or not doc.is_hex:
            return
        hexb = doc.hex
        if not hexb.last_query:
            self.hex_find()
            return
        hit = hexb.find_next(backward=backward)
        if hit is None:
            self.set_message("No results")
        else:
            self.set_message(f"Found at offset 0x{hit:X} ({hit:,})")
            self.editor.sync_view(force=True)

    def hex_goto(self) -> None:
        doc = self.active_doc
        if doc is None or not doc.is_hex:
            return
        hexb = doc.hex

        def done(value: Optional[str]) -> None:
            if value is None or not value.strip():
                return
            try:
                offset = parse_offset(value, hexb.size)
            except ValueError as error:
                self.set_message(str(error))
                return
            hexb.set_cursor(offset)
            self.editor.sync_view(force=True)

        self.push_screen(PromptScreen(f"Go to Offset (0x.. hex or decimal, 0 - {max(hexb.size - 1, 0)})",
                                      "", f"current: 0x{hexb.cursor:X}"), done)

    # --- quick open / palette / go to line -----------------------------------------------------------------------------------------------
    def workspace_files(self, limit: int = 5000) -> list[str]:
        found: list[str] = []
        for folder, directories, files in os.walk(self.root):
            directories[:] = sorted(d for d in directories if d not in SKIP_DIRECTORIES and not d.startswith("."))
            for name in sorted(files):
                if name.startswith(".") and name != ".gitignore":
                    continue
                found.append(os.path.relpath(os.path.join(folder, name), self.root))
                if len(found) >= limit:
                    return found
        return found

    def quick_open(self) -> None:
        open_paths = [os.path.relpath(os.path.abspath(d.path), self.root) for d in self.docs if d.path]
        files = open_paths + [f for f in self.workspace_files() if f not in open_paths]
        items = [(f, f, "recently opened" if f in open_paths else "") for f in files]

        def done(value: Optional[str]) -> None:
            if value:
                self.open_path(os.path.join(self.root, value))
        self.push_screen(QuickPick(items, "Search files by name", theme=self.theme_obj), done)

    def _command_items(self) -> list[tuple[str, str, str]]:
        items = []
        for command, (category, title) in COMMAND_TITLES.items():
            items.append((f"{category}: {title}", command, self.resolver.describe(command)))
        items.sort(key=lambda item: item[0])
        return items

    def command_palette(self) -> None:
        def done(value: Optional[str]) -> None:
            if value:
                self.call_after_refresh(self.run_command, value)
        self.push_screen(QuickPick(self._command_items(), "Type the name of a command to run.",
                                   theme=self.theme_obj), done)

    def show_keybindings(self) -> None:
        self.push_screen(QuickPick(self._command_items(), "Keyboard shortcuts (type to filter)",
                                   theme=self.theme_obj), lambda _value: None)

    def goto_line(self) -> None:
        doc = self.active_doc
        if doc is None:
            return
        if doc.is_hex:
            self.hex_goto()
            return

        def done(value: Optional[str]) -> None:
            if not value:
                return
            match = re.fullmatch(r"\s*:?(\d+)(?:[:,](\d+))?\s*", value)
            if not match:
                self.set_message("Type a line number, optionally followed by :column")
                return
            doc.buffer.go_to_line(int(match.group(1)), int(match.group(2) or 1))
            self.touch()
        line, column = doc.buffer.cursor
        self.push_screen(PromptScreen(f"Go to Line (1 - {len(doc.buffer.lines)})", "", f"current line: {line + 1}"), done)

    # --- find / replace ------------------------------------------------------------------------------------------------------------------------
    def open_find(self, replace: bool) -> None:
        doc = self.active_doc
        if doc is None:
            return
        if doc.is_hex:
            self.hex_find()
            return
        bar = self.query_one("#findbar", FindBar)
        bar.display = True
        self.find_visible = True
        self.query_one("#replace-row").display = replace
        field = self.query_one("#find-input", Input)
        buffer = doc.buffer
        seed = ""
        if buffer.has_selection() and buffer.primary.start[0] == buffer.primary.end[0]:
            seed = buffer.text_between(buffer.primary.start, buffer.primary.end)
        elif not buffer.find.query:
            seed = buffer.word_at_cursor()
        self.find_origin = buffer.primary.start
        if seed:
            field.value = seed
            buffer.find.query = seed
        field.focus()
        select_all = getattr(field, "action_select_all", None)
        if select_all:
            select_all()
        self.update_toggle_styles()
        self.update_find_count()
        self.editor.refresh()

    def update_toggle_styles(self) -> None:
        doc = self.active_doc
        if doc is None:
            return
        find = doc.buffer.find
        for widget_id, active in (("toggle-case", find.case), ("toggle-word", find.word), ("toggle-regex", find.regex)):
            widget = self.query_one(f"#{widget_id}")
            widget.styles.background = self.theme_obj.accent if active else self.theme_obj.input_bg
            widget.styles.color = "#ffffff" if active else self.theme_obj.fg

    def update_find_count(self) -> None:
        doc = self.active_doc
        if doc is None or not self.find_visible:
            return
        label = self.query_one("#find-count", Static)
        find = doc.buffer.find
        if not find.query:
            label.update("No results")
            return
        try:
            matches = doc.buffer.find_matches()
        except re.error:
            label.update("Invalid regex")
            return
        if not matches:
            label.update("No results")
            return
        sel = doc.buffer.primary
        current = next((i for i, m in enumerate(matches) if m == (sel.start, sel.end)), None)
        label.update(f"{current + 1} of {len(matches)}" if current is not None else f"? of {len(matches)}")

    def find_action(self, name: str) -> None:
        doc = self.active_doc
        if doc is None:
            return
        buffer = doc.buffer
        if name == "close_find":
            self.find_visible = False
            self.query_one("#findbar").display = False
            self.editor.focus()
            self.editor.refresh()
            return
        if name in ("toggle_case", "toggle_word", "toggle_regex"):
            attribute = {"toggle_case": "case", "toggle_word": "word", "toggle_regex": "regex"}[name]
            setattr(buffer.find, attribute, not getattr(buffer.find, attribute))
            self.update_toggle_styles()
            self.find_jump_from_origin()
            return
        if name in ("find_next", "find_previous") and doc.is_hex:
            self.hex_find_next(name == "find_previous")
            return
        if name in ("find_next", "find_previous"):
            try:
                found = buffer.find_next(backward=name == "find_previous")
            except re.error:
                self.set_message("Invalid regular expression")
                return
            if found is None:
                self.set_message("No results")
            self.touch()
            return
        if name in ("replace_one", "replace_all"):
            buffer.find.replacement = self.query_one("#replace-input", Input).value
            try:
                if name == "replace_one":
                    buffer.replace_current()
                else:
                    count = buffer.replace_all()
                    self.set_message(f"Replaced {count} occurrence(s)")
            except re.error:
                self.set_message("Invalid regular expression")
            self.touch()

    def find_jump_from_origin(self) -> None:
        doc = self.active_doc
        if doc is None:
            return
        try:
            if doc.buffer.find.query:
                doc.buffer.find_next(from_pos=self.find_origin)
        except re.error:
            pass
        self.touch()

    def on_input_changed(self, event: Input.Changed) -> None:
        doc = self.active_doc
        if doc is None:
            return
        if event.input.id == "find-input":
            doc.buffer.find.query = event.value
            self.find_jump_from_origin()
        elif event.input.id == "replace-input":
            doc.buffer.find.replacement = event.value

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "find-input":
            self.find_action("find_next")
        elif event.input.id == "replace-input":
            self.find_action("replace_one")
        elif event.input.id == "shell":
            command = event.value.strip()
            event.input.value = ""
            if command:
                self.run_shell(command)

    # --- panels and layout ---------------------------------------------------------------------------------------------------------------------
    def show_panel(self, mode: str) -> None:
        self.panel_mode = mode
        self.query_one("#panel").display = True
        self.query_one("#problems").display = mode == "problems"
        self.query_one("#output").display = mode in ("output", "terminal")
        self.query_one("#shell").display = mode == "terminal"
        if mode == "problems":
            self.refresh_problems()
        if mode == "terminal":
            self.query_one("#shell", Input).focus()
        self.query_one("#panel-header").refresh()

    def hide_panel(self) -> None:
        self.query_one("#panel").display = False
        self.editor.focus()

    def toggle_panel(self) -> None:
        if self.query_one("#panel").display:
            self.hide_panel()
        else:
            self.show_panel(self.panel_mode)

    def toggle_sidebar(self) -> None:
        sidebar = self.query_one("#sidebar")
        sidebar.display = not sidebar.display

    def focus_explorer(self) -> None:
        self.query_one("#sidebar").display = True
        self.query_one("#tree").focus()

    def toggle_theme(self) -> None:
        names = list(THEMES)
        self.theme_obj = THEMES[names[(names.index(self.theme_obj.name) + 1) % len(names)]]
        self.apply_theme()
        self.set_message(f"Color theme: {self.theme_obj.name}")

    def toggle_guides(self) -> None:
        self.options.indent_guides = not self.options.indent_guides
        self.editor.refresh()

    def toggle_word_highlight(self) -> None:
        self.options.word_highlight = not self.options.word_highlight
        self.editor.refresh()

    # --- running --------------------------------------------------------------------------------------------------------------------------------
    def run_file(self) -> None:
        doc = self.active_doc
        if doc is None:
            return
        if doc.is_hex:
            self.set_message("A binary file cannot be run from the editor.")
            return
        if not doc.path:
            self.set_message("Save the file before running it")
            self.save_as(self.run_file)
            return
        if doc.buffer.dirty:
            self.save()
            if doc.buffer.dirty:
                return
        template = (self.profiles.get_run_command(doc.path)
                    or DEFAULT_RUN_COMMANDS.get(os.path.splitext(doc.path)[1].casefold())
                    or "chemql -f $absoluteName")
        argv = _core.build_run_command(template, os.path.abspath(doc.path))
        self.show_panel("output")
        log = self.query_one("#output", RichLog)
        log.clear()
        log.write(Text("$ " + " ".join(shlex.quote(a) for a in argv), style="bold"))
        self.run_worker(self._run_process(argv, shell=False), exclusive=True, group="run")

    def open_notebook(self) -> None:
        """Open the active `.cqlbook` in the notebook interface; this editor resumes when it is closed."""
        doc = self.active_doc
        if doc is None or doc.is_hex:
            return
        if not doc.path or os.path.splitext(doc.path)[1].casefold() != ".cqlbook":
            self.set_message("Only .cqlbook files can be opened as a notebook")
            return
        if doc.buffer.dirty:
            self.save()
            if doc.buffer.dirty:
                return
        path = os.path.abspath(doc.path)
        before = os.path.getmtime(path) if os.path.exists(path) else None
        try:
            with self.suspend():
                subprocess.run([sys.executable, "-m", "chemql", "notebook", path], cwd=self.root, check=False)
        except Exception as error:                      # noqa: BLE001 - e.g. SuspendNotSupported
            self.set_message(f"Cannot open the notebook here: {error}")
            return
        if os.path.exists(path) and os.path.getmtime(path) != before:
            self.revert()                               # the notebook saved changes: show them

    def run_shell(self, command: str) -> None:
        log = self.query_one("#output", RichLog)
        log.write(Text("$ " + command, style="bold"))
        self.run_worker(self._run_process(command, shell=True), exclusive=True, group="run")

    async def _run_process(self, command, shell: bool) -> None:
        log = self.query_one("#output", RichLog)
        try:
            if shell:
                process = await asyncio.create_subprocess_shell(
                    command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, cwd=self.root)
            else:
                process = await asyncio.create_subprocess_exec(
                    *command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, cwd=self.root)
        except (OSError, ValueError) as error:
            log.write(Text(f"Could not start the command: {error}", style=self.theme_obj.error))
            return
        self._proc = process
        assert process.stdout is not None
        while True:
            line = await process.stdout.readline()
            if not line:
                break
            log.write(Text(line.decode("utf-8", errors="replace").rstrip("\r\n")))
        code = await process.wait()
        self._proc = None
        log.write(Text(f"[exited with code {code}]", style="dim"))

    def stop_run(self) -> None:
        if self._proc is not None:
            try:
                self._proc.terminate()
            except ProcessLookupError:
                pass
            self.set_message("Stopped")


def run(files: Optional[list[str]] = None, root: Optional[str] = None) -> None:
    CodecqlApp(files=files, root=root).run()


# A bug in any handler, action or renderer is logged and shown in the status bar; it must never
# close the editor (and with it every open tab).
for _widget_class in (CodeArea, TabBar, StatusBar, PanelHeader, ToggleButton, FindBar, QuickPick,
                      PromptScreen, ConfirmScreen, CodecqlApp):
    _harden(_widget_class)
