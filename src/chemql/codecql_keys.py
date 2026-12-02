"""Key bindings and the command table for CodecQL (VS Code's defaults).

Everything here is plain Python: key names are normalised to one spelling, bindings map to
command ids, ``Ctrl+K`` chords are resolved by `KeyResolver`, and editing commands are applied
to a `Buffer` by `run_buffer_command`.  The Textual app owns commands that need the screen
(save, open, find box, panels ...).

Terminals cannot report every VS Code chord (``Ctrl+Shift+K``, ``Ctrl+Tab`` and
``Ctrl+Enter`` need the kitty keyboard protocol), so most commands also have an alias that
every terminal can send, and everything is reachable from the Command Palette (F1).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

from .codecql_model import Buffer

_MODIFIER_ORDER = ("ctrl", "alt", "shift", "meta")

_KEY_ALIASES = {
    "return": "enter", "esc": "escape", "page_up": "pageup", "page_down": "pagedown",
    "pgup": "pageup", "pgdn": "pagedown", "del": "delete", "ins": "insert",
    "slash": "/", "underscore": "_", "right_square_bracket": "]", "left_square_bracket": "[",
    "grave_accent": "`", "backtick": "`", "minus": "-", "plus": "+", "equals_sign": "=",
    "comma": ",", "full_stop": ".", "period": ".", "colon": ":", "semicolon": ";",
    "apostrophe": "'", "quotation_mark": '"', "backslash": "\\", "less_than_sign": "<",
    "greater_than_sign": ">", "question_mark": "?", "exclamation_mark": "!", "space": "space",
}


def normalize_key(key: str) -> str:
    """One canonical spelling: ``ctrl+shift+left``, modifiers in a fixed order."""
    key = (key or "").strip()
    if not key:
        return ""
    if key in ("+", "-"):
        return key
    pieces = key[:-2].split("+") + ["+"] if key.endswith("++") else key.split("+")
    base = pieces[-1]
    mods = set()
    for piece in pieces[:-1]:
        piece = piece.lower()
        piece = {"super": "meta", "cmd": "meta", "command": "meta", "option": "alt",
                 "control": "ctrl"}.get(piece, piece)
        if piece in _MODIFIER_ORDER:
            mods.add(piece)
    if len(base) == 1 and base.isupper():       # Shift+a is reported as "A"
        mods.add("shift")
    base = _KEY_ALIASES.get(base.lower(), base.lower())
    if base == "_" and "ctrl" in mods:           # Ctrl+/ reaches terminals as Ctrl+_
        base = "/"
    return "+".join([*[m for m in _MODIFIER_ORDER if m in mods], base])


# command id -> keys.  A key containing a space is a chord ("ctrl+k ctrl+c").
DEFAULT_KEYMAP: dict[str, list[str]] = {
    # cursor movement / selection
    "cursorLeft": ["left"], "cursorRight": ["right"], "cursorUp": ["up"], "cursorDown": ["down"],
    "cursorLeftSelect": ["shift+left"], "cursorRightSelect": ["shift+right"],
    "cursorUpSelect": ["shift+up"], "cursorDownSelect": ["shift+down"],
    "cursorWordLeft": ["ctrl+left", "alt+b"], "cursorWordRight": ["ctrl+right", "alt+f"],
    "cursorWordLeftSelect": ["ctrl+shift+left"], "cursorWordRightSelect": ["ctrl+shift+right"],
    "cursorHome": ["home"], "cursorEnd": ["end"],
    "cursorHomeSelect": ["shift+home"], "cursorEndSelect": ["shift+end"],
    "cursorTop": ["ctrl+home"], "cursorBottom": ["ctrl+end"],
    "cursorTopSelect": ["ctrl+shift+home"], "cursorBottomSelect": ["ctrl+shift+end"],
    "cursorPageUp": ["pageup"], "cursorPageDown": ["pagedown"],
    "cursorPageUpSelect": ["shift+pageup"], "cursorPageDownSelect": ["shift+pagedown"],
    "selectAll": ["ctrl+a"], "expandSelection": ["alt+shift+right"], "selectLine": ["ctrl+l"],
    "collapseSelection": ["escape"],
    # editing
    "newline": ["enter", "shift+enter"], "deleteLeft": ["backspace", "shift+backspace"],
    "deleteRight": ["delete"],
    "deleteWordLeft": ["ctrl+backspace", "alt+backspace"], "deleteWordRight": ["ctrl+delete", "alt+delete"],
    "deleteAllLeft": ["ctrl+shift+backspace"], "deleteAllRight": ["ctrl+shift+delete"],
    "undo": ["ctrl+z"], "redo": ["ctrl+y", "ctrl+shift+z"],
    "cut": ["ctrl+x", "shift+delete"], "copy": ["ctrl+c", "ctrl+insert"], "paste": ["ctrl+v", "shift+insert"],
    "indent": ["tab"], "outdent": ["shift+tab"], "indentLines": ["ctrl+]"], "outdentLines": ["ctrl+["],
    "commentLine": ["ctrl+/", "ctrl+k ctrl+c"], "uncommentLine": ["ctrl+k ctrl+u"],
    "insertLineAfter": ["ctrl+enter", "alt+enter"], "insertLineBefore": ["ctrl+shift+enter"],
    "moveLinesUp": ["alt+up"], "moveLinesDown": ["alt+down"],
    "copyLinesUp": ["alt+shift+up"], "copyLinesDown": ["alt+shift+down"],
    "deleteLines": ["ctrl+shift+k", "alt+k"],
    "addNextOccurrence": ["ctrl+d"], "selectAllOccurrences": ["ctrl+shift+l", "alt+shift+l"],
    "addCursorAbove": ["ctrl+alt+up"], "addCursorBelow": ["ctrl+alt+down"],
    "trimTrailingWhitespace": ["ctrl+k ctrl+x"],
    "joinLines": [], "sortLinesAscending": [], "sortLinesDescending": [],
    "toUpperCase": [], "toLowerCase": [], "duplicateSelection": [],
    "convertIndentToSpaces": [], "convertIndentToTabs": [],
    # view scrolling
    "scrollUp": ["ctrl+up"], "scrollDown": ["ctrl+down"],
    # files and tabs
    "save": ["ctrl+s"], "saveAs": ["ctrl+shift+s"], "saveAll": ["ctrl+k s"],
    "openFile": ["ctrl+o"], "newFile": ["ctrl+n"],
    "closeTab": ["ctrl+w", "ctrl+f4"], "closeAllTabs": ["ctrl+k ctrl+w"],
    "reopenClosedTab": ["ctrl+shift+t"], "revertFile": [],
    "nextTab": ["ctrl+pagedown", "ctrl+tab", "alt+."], "previousTab": ["ctrl+pageup", "ctrl+shift+tab", "alt+,"],
    **{f"tab{i}": [f"alt+{i}"] for i in range(1, 10)},
    "quit": ["ctrl+q"],
    # navigation
    "quickOpen": ["ctrl+p"], "commandPalette": ["f1", "ctrl+shift+p"], "gotoLine": ["ctrl+g"],
    # find
    "find": ["ctrl+f"], "replace": ["ctrl+h"], "findNext": ["f3"], "findPrevious": ["shift+f3"],
    # layout
    "toggleSidebar": ["ctrl+b"], "togglePanel": ["ctrl+j"], "focusExplorer": ["ctrl+shift+e"],
    "showProblems": ["ctrl+shift+m"], "showOutput": ["ctrl+shift+u"], "showTerminal": ["ctrl+`", "ctrl+t"],
    "toggleTheme": ["ctrl+k ctrl+t"], "toggleIndentGuides": [], "toggleWordHighlight": [],
    # hex viewer
    "reopenAsHex": [], "reopenAsText": [], "hexCopyText": [], "hexRow8": [], "hexRow16": [], "hexRow32": [],
    "showKeybindings": ["ctrl+k ctrl+s"],
    # running
    "run": ["f5", "ctrl+r"], "stopRun": ["shift+f5"], "openNotebook": ["ctrl+k ctrl+n"],
}

# titles for the Command Palette: id -> (category, title)
COMMAND_TITLES: dict[str, tuple[str, str]] = {
    "save": ("File", "Save"), "saveAs": ("File", "Save As..."), "saveAll": ("File", "Save All"),
    "openFile": ("File", "Open File..."), "newFile": ("File", "New Untitled File"),
    "closeTab": ("View", "Close Editor"), "closeAllTabs": ("View", "Close All Editors"),
    "reopenClosedTab": ("View", "Reopen Closed Editor"), "revertFile": ("File", "Revert File"),
    "quit": ("File", "Exit"), "nextTab": ("View", "Open Next Editor"),
    "previousTab": ("View", "Open Previous Editor"),
    "quickOpen": ("Go", "Go to File..."), "gotoLine": ("Go", "Go to Line/Column..."),
    "commandPalette": ("View", "Show All Commands"),
    "find": ("Edit", "Find"), "replace": ("Edit", "Replace"), "findNext": ("Edit", "Find Next"),
    "findPrevious": ("Edit", "Find Previous"),
    "undo": ("Edit", "Undo"), "redo": ("Edit", "Redo"), "cut": ("Edit", "Cut"),
    "copy": ("Edit", "Copy"), "paste": ("Edit", "Paste"), "selectAll": ("Selection", "Select All"),
    "expandSelection": ("Selection", "Expand Selection"), "selectLine": ("Selection", "Select Line"),
    "commentLine": ("Edit", "Toggle Line Comment"), "uncommentLine": ("Edit", "Remove Line Comment"),
    "indentLines": ("Edit", "Indent Line"), "outdentLines": ("Edit", "Outdent Line"),
    "moveLinesUp": ("Selection", "Move Line Up"), "moveLinesDown": ("Selection", "Move Line Down"),
    "copyLinesUp": ("Selection", "Copy Line Up"), "copyLinesDown": ("Selection", "Copy Line Down"),
    "deleteLines": ("Edit", "Delete Line"), "insertLineAfter": ("Edit", "Insert Line Below"),
    "insertLineBefore": ("Edit", "Insert Line Above"),
    "addNextOccurrence": ("Selection", "Add Selection To Next Find Match"),
    "selectAllOccurrences": ("Selection", "Select All Occurrences of Find Match"),
    "addCursorAbove": ("Selection", "Add Cursor Above"), "addCursorBelow": ("Selection", "Add Cursor Below"),
    "joinLines": ("Edit", "Join Lines"), "sortLinesAscending": ("Edit", "Sort Lines Ascending"),
    "sortLinesDescending": ("Edit", "Sort Lines Descending"), "toUpperCase": ("Edit", "Transform to Uppercase"),
    "toLowerCase": ("Edit", "Transform to Lowercase"), "duplicateSelection": ("Selection", "Duplicate Selection"),
    "trimTrailingWhitespace": ("Edit", "Trim Trailing Whitespace"),
    "convertIndentToSpaces": ("Edit", "Convert Indentation to Spaces"),
    "convertIndentToTabs": ("Edit", "Convert Indentation to Tabs"),
    "toggleSidebar": ("View", "Toggle Primary Side Bar Visibility"),
    "togglePanel": ("View", "Toggle Panel Visibility"), "focusExplorer": ("View", "Focus on Explorer"),
    "showProblems": ("View", "Problems"), "showOutput": ("View", "Output"),
    "showTerminal": ("View", "Terminal"), "toggleTheme": ("Preferences", "Toggle Light/Dark Theme"),
    "toggleIndentGuides": ("View", "Toggle Indent Guides"),
    "toggleWordHighlight": ("View", "Toggle Occurrence Highlighting"),
    "showKeybindings": ("Help", "Keyboard Shortcuts Reference"),
    "run": ("Run", "Run File"), "stopRun": ("Run", "Stop Running"),
    "openNotebook": ("Run", "Open as Notebook"),
    "reopenAsHex": ("Hex", "Reopen Editor in Hex Viewer"), "reopenAsText": ("Hex", "Reopen Editor as Text"),
    "hexCopyText": ("Hex", "Copy Selection as Text"),
    "hexRow8": ("Hex", "Show 8 Bytes per Row"), "hexRow16": ("Hex", "Show 16 Bytes per Row"),
    "hexRow32": ("Hex", "Show 32 Bytes per Row"),
}


@dataclass
class Resolution:
    """Result of feeding one key to the resolver."""
    command: Optional[str] = None
    pending: bool = False        # a chord prefix was typed; the next key completes it
    swallowed: bool = False      # a chord was started and this key did not complete it


class KeyResolver:
    """Maps normalised keys (and two-key chords) to command ids."""

    def __init__(self, keymap: Optional[dict[str, list[str]]] = None):
        self.keymap = {k: list(v) for k, v in (keymap or DEFAULT_KEYMAP).items()}
        self.singles: dict[str, str] = {}
        self.chords: dict[str, dict[str, str]] = {}
        self._pending: Optional[str] = None
        for command, keys in self.keymap.items():
            for key in keys:
                parts = [normalize_key(p) for p in key.split(" ")]
                if len(parts) == 1:
                    self.singles.setdefault(parts[0], command)
                elif len(parts) == 2:
                    self.chords.setdefault(parts[0], {})[parts[1]] = command

    def feed(self, key: str) -> Resolution:
        key = normalize_key(key)
        if self._pending:
            table = self.chords.get(self._pending, {})
            self._pending = None
            if key in table:
                return Resolution(command=table[key])
            if key == "escape":
                return Resolution(swallowed=True)
            # VS Code accepts the second key with or without Ctrl held: ctrl+k c == ctrl+k ctrl+c
            bare = key.split("+")[-1]
            for chord_key, command in table.items():
                if chord_key == f"ctrl+{bare}" and "ctrl" not in key:
                    return Resolution(command=command)
            return Resolution(swallowed=True)
        if key in self.chords and key not in self.singles:
            self._pending = key
            return Resolution(pending=True)
        command = self.singles.get(key)
        return Resolution(command=command)

    def reset(self) -> None:
        self._pending = None

    @property
    def pending_prefix(self) -> Optional[str]:
        return self._pending

    def keys_for(self, command: str) -> list[str]:
        return list(self.keymap.get(command, []))

    def describe(self, command: str) -> str:
        """The primary binding written the way VS Code shows it: ``Ctrl+Shift+K``."""
        keys = self.keys_for(command)
        if not keys:
            return ""
        return " ".join(_pretty(part) for part in keys[0].split(" "))


def _pretty(key: str) -> str:
    names = {"pageup": "PageUp", "pagedown": "PageDown", "escape": "Esc", "enter": "Enter",
             "backspace": "Backspace", "delete": "Delete", "insert": "Insert", "tab": "Tab",
             "left": "Left", "right": "Right", "up": "Up", "down": "Down", "home": "Home",
             "end": "End", "space": "Space"}
    out = []
    for part in normalize_key(key).split("+"):
        if part in names:
            out.append(names[part])
        elif part.startswith("f") and part[1:].isdigit():
            out.append(part.upper())
        else:
            out.append(part.capitalize() if len(part) > 1 else part.upper())
    return "+".join(out)


# --- editing commands applied to a Buffer ----------------------------------------------------------

def _move(direction, select=False, word=False):
    return lambda b, rows: b.move(direction, select=select, word=word)


BUFFER_COMMANDS: dict[str, Callable[[Buffer, int], None]] = {
    "cursorLeft": _move("left"), "cursorRight": _move("right"),
    "cursorUp": _move("up"), "cursorDown": _move("down"),
    "cursorLeftSelect": _move("left", True), "cursorRightSelect": _move("right", True),
    "cursorUpSelect": _move("up", True), "cursorDownSelect": _move("down", True),
    "cursorWordLeft": _move("left", False, True), "cursorWordRight": _move("right", False, True),
    "cursorWordLeftSelect": _move("left", True, True), "cursorWordRightSelect": _move("right", True, True),
    "cursorHome": lambda b, r: b.move_to_line_edge("home"),
    "cursorEnd": lambda b, r: b.move_to_line_edge("end"),
    "cursorHomeSelect": lambda b, r: b.move_to_line_edge("home", select=True),
    "cursorEndSelect": lambda b, r: b.move_to_line_edge("end", select=True),
    "cursorTop": lambda b, r: b.move_to_document_edge("start"),
    "cursorBottom": lambda b, r: b.move_to_document_edge("end"),
    "cursorTopSelect": lambda b, r: b.move_to_document_edge("start", select=True),
    "cursorBottomSelect": lambda b, r: b.move_to_document_edge("end", select=True),
    "cursorPageUp": lambda b, r: b.move_page("up", r),
    "cursorPageDown": lambda b, r: b.move_page("down", r),
    "cursorPageUpSelect": lambda b, r: b.move_page("up", r, select=True),
    "cursorPageDownSelect": lambda b, r: b.move_page("down", r, select=True),
    "selectAll": lambda b, r: b.select_all(),
    "expandSelection": lambda b, r: b.expand_selection(),
    "selectLine": lambda b, r: b.select_line(),
    "collapseSelection": lambda b, r: b.collapse(),
    "newline": lambda b, r: b.newline(),
    "deleteLeft": lambda b, r: b.backspace(),
    "deleteRight": lambda b, r: b.delete(),
    "deleteWordLeft": lambda b, r: b.delete_word(True),
    "deleteWordRight": lambda b, r: b.delete_word(False),
    "deleteAllLeft": lambda b, r: b.delete_to_line_start(),
    "deleteAllRight": lambda b, r: b.delete_to_line_end(),
    "undo": lambda b, r: b.undo(),
    "redo": lambda b, r: b.redo(),
    "indent": lambda b, r: b.indent(),
    "outdent": lambda b, r: b.outdent(),
    "indentLines": lambda b, r: b.indent_lines(),
    "outdentLines": lambda b, r: b.outdent(),
    "commentLine": lambda b, r: b.toggle_comment(),
    "uncommentLine": lambda b, r: b.toggle_comment(force=False),
    "insertLineAfter": lambda b, r: b.insert_line(below=True),
    "insertLineBefore": lambda b, r: b.insert_line(below=False),
    "moveLinesUp": lambda b, r: b.move_lines("up"),
    "moveLinesDown": lambda b, r: b.move_lines("down"),
    "copyLinesUp": lambda b, r: b.copy_lines("up"),
    "copyLinesDown": lambda b, r: b.copy_lines("down"),
    "deleteLines": lambda b, r: b.delete_lines(),
    "addNextOccurrence": lambda b, r: b.add_next_occurrence(),
    "selectAllOccurrences": lambda b, r: b.select_all_occurrences(),
    "addCursorAbove": lambda b, r: b.add_cursor_vertical("up"),
    "addCursorBelow": lambda b, r: b.add_cursor_vertical("down"),
    "trimTrailingWhitespace": lambda b, r: b.trim_trailing_whitespace(),
    "joinLines": lambda b, r: b.join_lines(),
    "sortLinesAscending": lambda b, r: b.sort_lines(),
    "sortLinesDescending": lambda b, r: b.sort_lines(descending=True),
    "toUpperCase": lambda b, r: b.transform_selection(str.upper),
    "toLowerCase": lambda b, r: b.transform_selection(str.lower),
    "duplicateSelection": lambda b, r: b.duplicate_selection(),
    "convertIndentToSpaces": lambda b, r: b.convert_indentation(to_tabs=False),
    "convertIndentToTabs": lambda b, r: b.convert_indentation(to_tabs=True),
}


def run_buffer_command(buffer: Buffer, command: str, page_rows: int = 20) -> bool:
    """Apply an editing command to the buffer; False if it is not an editing command."""
    handler = BUFFER_COMMANDS.get(command)
    if handler is None:
        return False
    handler(buffer, page_rows)
    return True
