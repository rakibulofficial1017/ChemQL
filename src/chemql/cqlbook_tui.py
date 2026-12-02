"""CQLBook's terminal front end: a Jupyter-style notebook for ChemQL, built on Textual and Rich.

Cells are edited in place and run on a persistent ChemQL kernel (`cqlbook.Kernel`).  The
document model, the `.cqlbook` file format and the kernel live in `cqlbook`, which has no
Textual dependency; this module only draws them.

Keys follow Jupyter's two modes: **edit mode** (typing in a cell) and **command mode**
(Esc; the cell is selected and single keys act on it).  Press F1 for the full list.
"""
from __future__ import annotations

import os
import time
from typing import Optional

from rich.console import Group
from rich.markdown import Markdown
from rich.style import Style
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.events import Click
from textual.screen import ModalScreen
from textual.widgets import Button, Footer, Header, Input, Label, Static, TextArea

from .cqlbook import (
    CODE, EXTENSION, MARKDOWN, Cell, Kernel, Notebook, NotebookError, chemql_line_fragments,
    resolve_notebook_path, rich_style_for_fragment, token_style_table,
)

SHORTCUTS = (
    "Enter edit / Esc command | Shift+Enter run & advance | Ctrl+Enter run | Alt+Enter run & insert | "
    "A/B insert above/below | DD delete | Z undo delete | C/X/V copy/cut/paste | Shift+V paste above | "
    "M/Y Markdown/Code | Shift+M merge | O toggle output | L clear output | J/K or arrows select | "
    "II or Ctrl+C interrupt | 00 restart kernel | Ctrl+S save | Ctrl+E export .cql | F5 run all | "
    "F6 restart & run all | Ctrl+Q quit"
)


def _render_output(cell: Cell):
    """Rich renderable for a code cell's saved output (ANSI colours preserved)."""
    if not cell.output:
        return None
    text = Text.from_ansi(cell.output)
    if cell.error and not text.spans:
        text.stylize("red")
    return text


class CqlEditor(TextArea):
    """A TextArea that colours ChemQL code with the same lexer (and colours) as the REPL."""

    _styles: dict = {}
    _parsed: dict = {}

    def __init__(self, *args, chemql_highlighting: bool = True, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.chemql_highlighting = chemql_highlighting
        self._lexed_text: Optional[str] = None
        self._lexed: list = []

    @classmethod
    def _rich_style(cls, spec: str) -> Optional[Style]:
        if not cls._styles:
            cls._styles = token_style_table()
        if spec not in cls._parsed:
            try:
                cls._parsed[spec] = Style.parse(spec) if spec else None
            except Exception:                           # noqa: BLE001 - an unknown colour is not worth a crash
                cls._parsed[spec] = None
        return cls._parsed[spec]

    def _fragments(self, line_index: int) -> list:
        text = self.text
        if text != self._lexed_text:
            self._lexed = chemql_line_fragments(text)
            self._lexed_text = text
        return self._lexed[line_index] if 0 <= line_index < len(self._lexed) else []

    def get_line(self, line_index: int) -> Text:
        line = super().get_line(line_index)
        if not self.chemql_highlighting:
            return line
        try:
            fragments = self._fragments(line_index)
            if sum(len(fragment) for _, fragment in fragments) != len(line.plain):
                return line                             # the lexer saw different text; show it plain
            position = 0
            for style, fragment in fragments:
                rich_style = self._rich_style(rich_style_for_fragment(style, self._styles or token_style_table()))
                if rich_style is not None and fragment:
                    line.stylize(rich_style, position, position + len(fragment))
                position += len(fragment)
        except Exception:                               # noqa: BLE001 - never break rendering over colours
            pass
        return line


def _markdown_language(editor: TextArea) -> Optional[str]:
    """Textual only knows Markdown when its tree-sitter extra is installed."""
    return "markdown" if "markdown" in getattr(editor, "available_languages", ()) else None


class CellOutput(Horizontal):
    """Output row mounted below a cell once it has something to show."""

    DEFAULT_CSS = """
    CellOutput {
        height: auto;
        width: 100%;
        padding-top: 1;
        margin-top: 1;
        border-top: dashed $primary-darken-3;
    }
    CellOutput .out-prompt {
        width: 10;
        height: auto;
        color: $success;
        text-style: bold;
    }
    CellOutput.error-output .out-prompt {
        color: $error;
    }
    CellOutput .out-body {
        width: 1fr;
        height: auto;
    }
    CellOutput.markdown-output {
        margin: 0;
        padding: 0;
        border: none;
    }
    CellOutput.markdown-output .out-prompt {
        display: none;
    }
    CellOutput.markdown-output .out-body {
        width: 1fr;
        padding: 0 1;
    }
    """

    def __init__(self, prompt_text: str, renderable) -> None:
        super().__init__()
        self.prompt_text = prompt_text
        self.renderable = renderable

    def compose(self) -> ComposeResult:
        yield Static(self.prompt_text, classes="out-prompt", id="out-prompt")
        yield Static(self.renderable, classes="out-body", id="output-content")

    def update_output(self, prompt_text: str, renderable) -> None:
        self.query_one("#out-prompt", Static).update(prompt_text)
        self.query_one("#output-content", Static).update(renderable)


class NotebookCell(Vertical):
    """A single code or Markdown cell: an editor, plus its rendered output."""

    can_focus = True

    DEFAULT_CSS = """
    NotebookCell {
        height: auto;
        margin: 1 2;
        padding: 1;
        border: round $primary-darken-2;
        background: $surface;
    }
    NotebookCell.active-cell {
        border: round $accent;
    }
    NotebookCell .cell-row {
        height: auto;
        width: 100%;
    }
    NotebookCell .prompt {
        width: 10;
        height: auto;
        color: $accent;
        text-style: bold;
        padding-top: 1;
    }
    NotebookCell .cell-mode {
        width: 12;
        height: 3;
        margin-right: 1;
    }
    NotebookCell TextArea {
        width: 1fr;
        border: none;
    }
    """

    def __init__(self, model: Optional[Cell] = None) -> None:
        super().__init__()
        self.model = model or Cell(CODE, "")
        self.is_rendered_markdown = False
        self._last_delete_key_at = 0.0
        self._last_restart_key_at = 0.0
        self._last_interrupt_key_at = 0.0

    # --- composition ------------------------------------------------------------------------------------------------------------------------
    @property
    def is_markdown(self) -> bool:
        return self.model.is_markdown

    @property
    def exec_count(self) -> Optional[int]:
        return self.model.execution_count

    def _input_prompt(self) -> str:
        if self.is_markdown:
            return "Md:"
        return f"In [{self.exec_count}]:" if self.exec_count is not None else "In [ ]:"

    def compose(self) -> ComposeResult:
        row = Horizontal(classes="cell-row", id="cell-input")
        with row:
            yield Button("Markdown" if self.is_markdown else "Code", classes="cell-mode", id="cell-mode")
            yield Static(self._input_prompt(), classes="prompt", id="in-prompt")
            editor = CqlEditor.code_editor(
                self.model.source,
                language=None,
                theme="monokai",
                id="editor",
            )
            editor.chemql_highlighting = not self.is_markdown
            if self.is_markdown:
                editor.language = _markdown_language(editor)
            editor.styles.border = ("none", "transparent")
            editor.styles.height = max(3, min(15, self.model.source.count("\n") + 1))
            yield editor
        if self.is_markdown and self.model.source.strip():
            # A saved Markdown cell opens rendered, like in Jupyter.
            self.is_rendered_markdown = True
            row.display = False
            output = CellOutput("", Markdown(self.model.source))
            output.add_class("markdown-output")
            yield output
        elif not self.is_markdown and self.model.output:
            output = CellOutput(self._output_prompt(), _render_output(self.model))
            output.set_class(self.model.error, "error-output")
            yield output

    def _output_prompt(self) -> str:
        return f"Out[{self.exec_count}]:" if self.exec_count is not None else ""

    # --- editing events ---------------------------------------------------------------------------------------------------------------------
    def on_text_area_changed(self, event: TextArea.Changed) -> None:
        editor = event.text_area
        if editor.id != "editor":
            return
        self.model.source = editor.text
        editor.styles.height = max(3, min(15, editor.text.count("\n") + 1))
        editor.refresh(layout=True)
        if isinstance(self.app, CqlBook):
            self.app.refresh_title()

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id != "cell-mode":
            return
        event.stop()
        await self.set_cell_type(not self.is_markdown)

    async def set_cell_type(self, is_markdown: bool) -> None:
        if is_markdown == self.is_markdown:
            return
        editor = self.query_one("#editor", CqlEditor)
        self.model.type = MARKDOWN if is_markdown else CODE
        self.model.clear_output()
        self.model.source = editor.text
        self.is_rendered_markdown = False
        editor.language = _markdown_language(editor) if is_markdown else None
        editor.chemql_highlighting = not is_markdown
        editor.refresh()
        self.query_one("#cell-mode", Button).label = "Markdown" if is_markdown else "Code"
        self.query_one("#in-prompt", Static).update(self._input_prompt())
        self.query_one("#cell-input").display = True
        for existing in list(self.query(CellOutput)):
            await existing.remove()
        if isinstance(self.app, CqlBook):
            self.app.refresh_title()

    async def enter_edit_mode(self) -> None:
        if self.is_rendered_markdown:
            for existing in list(self.query(CellOutput)):
                await existing.remove()
            self.is_rendered_markdown = False
        self.query_one("#cell-input").display = True
        if isinstance(self.app, CqlBook):
            self.app.command_mode = False
        self.query_one("#editor", CqlEditor).focus()

    async def on_key(self, event) -> None:
        app = self.app
        if not isinstance(app, CqlBook) or not app.command_mode:
            return

        key = event.key
        if key == "enter":
            await self.enter_edit_mode()
        elif key in ("up", "k"):
            app.select_adjacent_cell(-1)
        elif key in ("down", "j"):
            app.select_adjacent_cell(1)
        elif key == "a":
            await app.insert_cell_relative(-1, command_mode=True)
        elif key == "b":
            await app.insert_cell_relative(1, command_mode=True)
        elif key == "m":
            await self.set_cell_type(True)
        elif key == "y":
            await self.set_cell_type(False)
        elif key == "c":
            app.copy_active_cell()
        elif key == "x":
            app.copy_active_cell()
            await app.action_delete_cell()
        elif key == "v":
            await app.paste_cell(insert_above=False)
        elif key == "shift+v":
            await app.paste_cell(insert_above=True)
        elif key == "shift+m":
            await app.merge_with_next_cell()
        elif key == "o":
            self.toggle_output()
        elif key == "l":
            await self.clear_output()
        elif key == "z":
            await app.undo_delete_cell()
        elif key == "h":
            app.show_shortcuts()
        elif key == "d":
            now = time.monotonic()
            if now - self._last_delete_key_at < 0.8:
                self._last_delete_key_at = 0.0
                await app.action_delete_cell()
            else:
                self._last_delete_key_at = now
        elif key == "i":
            now = time.monotonic()
            if now - self._last_interrupt_key_at < 0.8:
                self._last_interrupt_key_at = 0.0
                app.action_interrupt()
            else:
                self._last_interrupt_key_at = now
        elif key == "0":
            now = time.monotonic()
            if now - self._last_restart_key_at < 0.8:
                self._last_restart_key_at = 0.0
                await app.restart_kernel()
            else:
                self._last_restart_key_at = now
        else:
            return

        event.stop()

    async def on_click(self, event: Click) -> None:
        app = self.app
        if not isinstance(app, CqlBook):
            return
        app.set_active_cell(self)
        if isinstance(event.widget, (TextArea, Button)):
            return
        app.command_mode = True
        self.focus()
        if self.is_rendered_markdown and event.chain >= 2:
            await self.enter_edit_mode()

    # --- output -----------------------------------------------------------------------------------------------------------------------------
    def toggle_output(self) -> None:
        outputs = self.query(CellOutput)
        if outputs:
            outputs.first().display = not outputs.first().display

    async def clear_output(self) -> None:
        if self.is_markdown:
            return
        self.model.clear_output()
        self.query_one("#in-prompt", Static).update(self._input_prompt())
        for existing in list(self.query(CellOutput)):
            await existing.remove()
        if isinstance(self.app, CqlBook):
            self.app.refresh_title()

    def show_running(self) -> None:
        self.query_one("#in-prompt", Static).update("In [*]:")

    async def show_live(self, output: str) -> None:
        """Show what a still-running cell has printed so far."""
        renderable = Text.from_ansi(output) if output else Text("")
        existing = self.query(CellOutput)
        if existing:
            existing.first().update_output("Out[*]:", renderable)
        else:
            await self.mount(CellOutput("Out[*]:", renderable))
        self.refresh(layout=True)

    async def set_output(self, count: Optional[int], output: str = "", error: bool = False) -> None:
        """Show a finished run (`count` given) or the rendered Markdown (`count` None)."""
        existing = self.query(CellOutput)
        if count is None:
            self.model.execution_count = None
            renderable = Markdown(self.model.source) if self.model.source.strip() else None
            prompt = ""
        else:
            self.model.execution_count = count
            self.model.output = output
            self.model.error = error
            renderable = _render_output(self.model)
            prompt = self._output_prompt()
        self.query_one("#in-prompt", Static).update(self._input_prompt())

        if renderable is not None:
            if existing:
                existing.first().update_output(prompt, renderable)
                shown = existing.first()
            else:
                shown = CellOutput(prompt, renderable)
                await self.mount(shown)
            shown.set_class(count is None, "markdown-output")
            shown.set_class(bool(error), "error-output")
            shown.display = True
            self.is_rendered_markdown = count is None
            self.query_one("#cell-input").display = count is not None
        else:
            for item in list(existing):
                await item.remove()
            self.is_rendered_markdown = False
            self.query_one("#cell-input").display = True
        self.refresh(layout=True)


class PromptScreen(ModalScreen[Optional[str]]):
    """A one-line modal prompt (used for the file name)."""

    DEFAULT_CSS = """
    PromptScreen {
        align: center middle;
    }
    PromptScreen > Vertical {
        width: 60;
        height: auto;
        padding: 1 2;
        border: round $accent;
        background: $surface;
    }
    """
    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, title: str, value: str = "") -> None:
        super().__init__()
        self._title = title
        self._value = value

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Label(self._title)
            yield Input(self._value, id="prompt-input")

    def on_mount(self) -> None:
        self.query_one(Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.dismiss(event.value.strip() or None)

    def action_cancel(self) -> None:
        self.dismiss(None)


class CqlBook(App):
    """A Jupyter-like terminal notebook for ChemQL (`.cqlbook` files)."""

    CSS = """
    Screen {
        background: $background;
    }
    #toolbar {
        height: 3;
        dock: top;
        padding: 0 2;
        background: $panel;
        align: left middle;
    }
    #toolbar Button {
        margin-right: 1;
    }
    #stdin-row {
        height: auto;
        padding: 0 2;
        background: $panel;
        display: none;
    }
    #stdin-row Label {
        width: auto;
        padding: 1 1 0 0;
        color: $warning;
        text-style: bold;
    }
    #stdin-row Input {
        width: 1fr;
    }
    """

    BINDINGS = [
        Binding("escape", "enter_command_mode", "Command Mode", priority=True),
        Binding("ctrl+enter", "run_cell", "Run Cell", priority=True),
        Binding("shift+enter", "run_and_advance", "Run & Advance", priority=True),
        Binding("alt+enter", "run_and_insert_below", "Run & Insert Below", priority=True),
        Binding("f1", "show_shortcuts", "Shortcuts"),
        Binding("f5", "run_all", "Run All"),
        Binding("f6", "restart_and_run_all", "Restart & Run All"),
        Binding("ctrl+r", "run_cell", "Run Cell", priority=True),
        Binding("ctrl+c", "interrupt", "Interrupt", priority=True),
        Binding("f4", "interrupt", "Interrupt"),
        Binding("ctrl+n", "add_cell", "Add Cell", priority=True),
        Binding("ctrl+d", "delete_cell", "Delete Cell", priority=True),
        Binding("ctrl+s", "save", "Save", priority=True),
        Binding("ctrl+e", "export_script", "Export .cql", priority=True),
        Binding("ctrl+q", "request_quit", "Quit", priority=True),
    ]

    def __init__(self, path: Optional[str] = None, notebook: Optional[Notebook] = None) -> None:
        super().__init__()
        is_new_file = False
        if notebook is None:
            path = resolve_notebook_path(path) if path else path
            if path and os.path.exists(path):
                notebook = Notebook.load(path)         # NotebookError propagates to the caller
            elif path:
                notebook = Notebook.new(os.path.abspath(path))
                is_new_file = True                      # the file appears on the first Ctrl+S
            else:
                notebook = Notebook.welcome()
        self.notebook = notebook
        self.kernel = Kernel()
        self.active_cell: Optional[NotebookCell] = None
        self.command_mode = False
        self.running = False
        self.cell_clipboard: Optional[Cell] = None
        self.last_deleted_cell: Optional[tuple[int, Cell]] = None
        # A notebook whose file does not exist yet counts as unsaved, so Ctrl+Q warns before discarding it.
        self._saved_snapshot = "" if is_new_file else self.notebook.dumps()
        self._quit_armed = False
        self._live_cell: Optional[NotebookCell] = None
        self._live_output = ""
        self._run_started = 0.0
        self._poller = None

    # --- layout -----------------------------------------------------------------------------------------------------------------------------
    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with Horizontal(id="toolbar"):
            yield Button("▶ Run (Ctrl+R)", id="btn-run", variant="success")
            yield Button("+ Add Cell (Ctrl+N)", id="btn-add", variant="primary")
            yield Button("✕ Delete (Ctrl+D)", id="btn-del", variant="error")
            yield Button("■ Stop (Ctrl+C)", id="btn-stop", variant="warning")
            yield Button("💾 Save (Ctrl+S)", id="btn-save")
        with VerticalScroll(id="notebook-container"):
            for cell in self.notebook.cells:
                yield NotebookCell(cell)
        with Horizontal(id="stdin-row"):
            yield Label("stdin ▸")
            yield Input(placeholder="Type a line for the running cell and press Enter (Esc: back to the notebook)",
                        id="stdin-input")
        yield Footer()

    def on_mount(self) -> None:
        self.sub_title = "ChemQL kernel"
        self._poller = self.set_interval(0.15, self._poll_output, pause=True)
        first_cell = self.query(NotebookCell).first()
        self.set_active_cell(first_cell)
        self.command_mode = first_cell.is_rendered_markdown
        (first_cell.focus() if self.command_mode else first_cell.query_one(TextArea).focus())
        self.refresh_title()

    def on_unmount(self) -> None:
        self.kernel.close()

    # --- document state ---------------------------------------------------------------------------------------------------------------------
    def collect(self) -> Notebook:
        """Sync the notebook model with the cells on screen (order, text and type)."""
        self.notebook.cells = [widget.model for widget in self.query(NotebookCell)]
        return self.notebook

    @property
    def dirty(self) -> bool:
        return self.collect().dumps() != self._saved_snapshot

    def refresh_title(self) -> None:
        name = os.path.basename(self.notebook.path) if self.notebook.path else "untitled" + EXTENSION
        self.title = f"{name}{' •' if self.dirty else ''} — CQLBook"

    # --- cell focus -------------------------------------------------------------------------------------------------------------------------
    def set_active_cell(self, cell: NotebookCell) -> None:
        if self.active_cell is not None:
            self.active_cell.remove_class("active-cell")
        self.active_cell = cell
        self.active_cell.add_class("active-cell")

    def on_descendant_focus(self, event) -> None:
        widget = event.widget
        while widget is not None:
            if isinstance(widget, NotebookCell):
                if widget.is_attached:
                    self.set_active_cell(widget)
                if isinstance(event.widget, (TextArea, Button)):
                    self.command_mode = False
                break
            widget = widget.parent

    def focus_cell(self, cell: NotebookCell, command_mode: bool) -> None:
        self.set_active_cell(cell)
        self.command_mode = command_mode
        if command_mode:
            cell.focus()
        else:
            cell.query_one(TextArea).focus()

    def select_adjacent_cell(self, offset: int) -> None:
        cells = list(self.query(NotebookCell))
        if not cells or self.active_cell is None:
            return
        index = cells.index(self.active_cell) + offset
        if not 0 <= index < len(cells):
            return
        self.set_active_cell(cells[index])
        self.command_mode = True
        cells[index].focus()
        cells[index].scroll_visible()

    # --- toolbar ----------------------------------------------------------------------------------------------------------------------------
    async def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-run":
            await self.action_run_cell()
        elif event.button.id == "btn-add":
            await self.action_add_cell()
        elif event.button.id == "btn-del":
            await self.action_delete_cell()
        elif event.button.id == "btn-stop":
            self.action_interrupt()
        elif event.button.id == "btn-save":
            self.action_save()

    # --- structure --------------------------------------------------------------------------------------------------------------------------
    async def action_add_cell(self) -> None:
        container = self.query_one("#notebook-container", VerticalScroll)
        new_cell = NotebookCell()
        await container.mount(new_cell)
        self.set_active_cell(new_cell)
        self.command_mode = False
        new_cell.query_one(TextArea).focus()
        new_cell.scroll_visible()
        self.refresh_title()

    async def action_delete_cell(self) -> None:
        cells = list(self.query(NotebookCell))
        if len(cells) <= 1:
            self.notify("Cannot delete the last remaining cell.", severity="warning")
            return
        if self.active_cell:
            cell = self.active_cell
            index = cells.index(cell)
            cell.model.source = cell.query_one("#editor", TextArea).text
            self.last_deleted_cell = (index, cell.model)
            remaining = cells[index + 1] if index + 1 < len(cells) else cells[index - 1]
            await cell.remove()
            self.set_active_cell(remaining)
            self.call_after_refresh(self.focus_cell, remaining, self.command_mode)
            self.refresh_title()

    async def insert_cell_relative(
        self,
        direction: int,
        *,
        model: Optional[Cell] = None,
        command_mode: bool,
    ) -> NotebookCell:
        cells = list(self.query(NotebookCell))
        container = self.query_one("#notebook-container", VerticalScroll)
        if self.active_cell is None:
            before = None
        else:
            cell_index = cells.index(self.active_cell)
            before_index = cell_index if direction < 0 else cell_index + 1
            before = cells[before_index] if before_index < len(cells) else None

        new_cell = NotebookCell(model)
        await container.mount(new_cell, before=before)
        self.set_active_cell(new_cell)
        self.command_mode = command_mode
        if command_mode:
            new_cell.focus()
        else:
            new_cell.query_one(TextArea).focus()
        new_cell.scroll_visible()
        self.refresh_title()
        return new_cell

    @staticmethod
    def _fresh_copy(cell: Cell) -> Cell:
        return Cell(cell.type, cell.source)

    def copy_active_cell(self) -> None:
        if self.active_cell is None:
            return
        self.active_cell.model.source = self.active_cell.query_one("#editor", TextArea).text
        self.cell_clipboard = self._fresh_copy(self.active_cell.model)

    async def paste_cell(self, *, insert_above: bool) -> None:
        if self.cell_clipboard is None:
            return
        await self.insert_cell_relative(
            -1 if insert_above else 1, model=self._fresh_copy(self.cell_clipboard), command_mode=True)

    async def undo_delete_cell(self) -> None:
        if self.last_deleted_cell is None:
            return
        index, model = self.last_deleted_cell
        cells = list(self.query(NotebookCell))
        before = cells[index] if index < len(cells) else None
        restored = NotebookCell(model)
        container = self.query_one("#notebook-container", VerticalScroll)
        await container.mount(restored, before=before)
        self.set_active_cell(restored)
        self.call_after_refresh(self.focus_cell, restored, True)
        restored.scroll_visible()
        self.last_deleted_cell = None
        self.refresh_title()

    async def merge_with_next_cell(self) -> None:
        cells = list(self.query(NotebookCell))
        if self.active_cell is None:
            return
        index = cells.index(self.active_cell)
        if index + 1 >= len(cells):
            return

        cell = self.active_cell
        next_cell = cells[index + 1]
        editor = cell.query_one("#editor", TextArea)
        next_editor = next_cell.query_one("#editor", TextArea)
        separator = "\n\n" if cell.is_markdown else "\n"
        merged_text = separator.join(
            part for part in (editor.text.rstrip(), next_editor.text.lstrip()) if part)
        await cell.enter_edit_mode()
        cell.model.clear_output()
        for existing in list(cell.query(CellOutput)):
            await existing.remove()
        editor.load_text(merged_text)
        cell.model.source = merged_text
        await next_cell.remove()
        self.call_after_refresh(self.focus_cell, cell, True)
        cell.scroll_visible()
        self.refresh_title()

    # --- help / modes -----------------------------------------------------------------------------------------------------------------------
    def show_shortcuts(self) -> None:
        self.notify(SHORTCUTS, title="Notebook shortcuts", timeout=12)

    def action_show_shortcuts(self) -> None:
        self.show_shortcuts()

    def action_enter_command_mode(self) -> None:
        if self.active_cell is None:
            return
        self.command_mode = True
        self.active_cell.focus()

    # --- kernel -----------------------------------------------------------------------------------------------------------------------------
    async def restart_kernel(self, notify: bool = True) -> None:
        if self.running:
            self.notify("Wait for the running cell to finish first.", severity="warning")
            return
        self.kernel.restart()
        for cell in self.query(NotebookCell):
            cell.model.execution_count = None
            if not cell.is_markdown:
                cell.query_one("#in-prompt", Static).update("In [ ]:")
        if notify:
            self.notify("Kernel restarted. Variables, functions and loaded packages were reset.")

    async def action_run_and_advance(self) -> None:
        cell = self.active_cell
        if cell is None:
            return
        await self.action_run_cell()
        cells = list(self.query(NotebookCell))
        if cell not in cells:
            return
        index = cells.index(cell)
        if index + 1 < len(cells):
            self.set_active_cell(cells[index + 1])
            self.command_mode = True
            cells[index + 1].focus()
            cells[index + 1].scroll_visible()
        else:
            await self.insert_cell_relative(1, command_mode=False)

    async def action_run_and_insert_below(self) -> None:
        if self.active_cell is None:
            return
        await self.action_run_cell()
        await self.insert_cell_relative(1, command_mode=False)

    async def action_run_cell(self) -> None:
        cell = self.active_cell
        if cell is None:
            return
        await self.run_cell(cell)
        self.command_mode = cell.is_rendered_markdown
        if cell.is_rendered_markdown:
            cell.focus()
        else:
            cell.query_one(TextArea).focus()
        cell.scroll_visible()

    async def run_cell(self, cell: NotebookCell) -> None:
        """Run one cell (Markdown cells are just rendered)."""
        editor = cell.query_one("#editor", CqlEditor)
        cell.model.source = editor.text
        if cell.is_markdown:
            await cell.set_output(None)
            self.refresh_title()
            return

        code = editor.text.strip()
        if not code:
            return
        if self.running:
            self.notify("Another cell is still running.", severity="warning")
            return

        self.running = True
        self._live_cell, self._live_output = cell, ""
        self._run_started = time.monotonic()
        cell.show_running()
        self._poller.resume()
        try:
            # The kernel runs in a worker thread so the interface stays responsive; the poller above
            # shows its output as it appears, and the stdin row lets you answer input() and shell prompts.
            result = await self.run_in_thread(self.kernel.run, code)
        finally:
            self.running = False
            self._poller.pause()
            self._live_cell = None
            self._hide_stdin_row()
            if self.focused is None or isinstance(self.focused, Input):
                self.focus_cell(cell, self.command_mode)
        await cell.set_output(result.count, result.output, result.error)
        self.refresh_title()

    async def _poll_output(self) -> None:
        cell = self._live_cell
        if cell is None or not self.running:
            return
        output = self.kernel.current_output()
        if output != self._live_output:
            self._live_output = output
            await cell.show_live(output)
        # A cell that is still busy after a moment may be waiting for typing: reveal the stdin row.
        row = self.query_one("#stdin-row")
        if not row.display and time.monotonic() - self._run_started > 0.4:
            row.display = True
            self.query_one("#stdin-input", Input).focus()

    def _hide_stdin_row(self) -> None:
        row = self.query_one("#stdin-row")
        if row.display:
            row.display = False
            self.query_one("#stdin-input", Input).value = ""

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id != "stdin-input":
            return
        event.stop()
        if self.kernel.send_input(event.value):
            event.input.value = ""
        else:
            self.notify("No cell is waiting for input.", severity="warning")

    def action_interrupt(self) -> None:
        if not self.running:
            copy = getattr(self.focused, "action_copy", None)      # Ctrl+C is also "copy" in an editor
            if isinstance(self.focused, TextArea) and copy is not None:
                copy()
            else:
                self.notify("Nothing is running. Ctrl+Q quits the notebook.")
            return
        self.kernel.interrupt()
        self.notify("Interrupt sent. If a shell command ignores it, interrupt again to stop it.",
                    severity="warning")

    async def run_in_thread(self, function, *args):
        import asyncio
        return await asyncio.to_thread(function, *args)

    async def action_run_all(self) -> None:
        if self.running:
            self.notify("Another cell is still running.", severity="warning")
            return
        for cell in list(self.query(NotebookCell)):
            await self.run_cell(cell)
            if not cell.is_markdown and cell.model.error:
                self.set_active_cell(cell)
                cell.scroll_visible()
                self.notify("Run all stopped at a cell that failed.", severity="error")
                return
        self.notify("All cells ran.")

    async def action_restart_and_run_all(self) -> None:
        if self.running:
            self.notify("Wait for the running cell to finish first.", severity="warning")
            return
        await self.restart_kernel(notify=False)
        await self.action_run_all()

    # --- files ------------------------------------------------------------------------------------------------------------------------------
    def action_save(self) -> None:
        notebook = self.collect()
        if notebook.path:
            self._write(notebook.path)
            return

        def chosen(answer: Optional[str]) -> None:
            if answer:
                self._write(resolve_notebook_path(answer) if not os.path.isdir(answer) else answer)

        self.push_screen(PromptScreen("Save notebook as:", "untitled" + EXTENSION), chosen)

    def _write(self, path: str) -> None:
        notebook = self.collect()
        try:
            written = notebook.save(path)
        except NotebookError as error:
            self.notify(str(error), title="Save failed", severity="error")
            return
        self._saved_snapshot = notebook.dumps()
        self._quit_armed = False
        self.refresh_title()
        self.notify(f"Saved {os.path.basename(written)}")

    def action_export_script(self) -> None:
        notebook = self.collect()
        base = os.path.splitext(notebook.path)[0] if notebook.path else "notebook"

        def chosen(answer: Optional[str]) -> None:
            if not answer:
                return
            try:
                with open(answer, "w", encoding="utf-8", newline="\n") as handle:
                    handle.write(notebook.to_script())
            except OSError as error:
                self.notify(f"Cannot write {answer}: {error.strerror or error}",
                            title="Export failed", severity="error")
                return
            self.notify(f"Exported to {answer}")

        self.push_screen(PromptScreen("Export code cells to:", base + ".cql"), chosen)

    def action_request_quit(self) -> None:
        if self.dirty and not self._quit_armed:
            self._quit_armed = True
            self.notify("Unsaved changes. Press Ctrl+S to save, or Ctrl+Q again to quit without saving.",
                        severity="warning", timeout=6)
            return
        self.exit()


def run(path: Optional[str] = None) -> None:
    CqlBook(path).run()
