"""Editing model for CodecQL: a text buffer with VS Code-style editing semantics.

Nothing in here knows about terminals or Textual, so every behaviour (multi-cursor typing,
auto-closing brackets, move-line, toggle-comment, find/replace, undo grouping ...) can be
unit-tested directly.  The Textual front end (`codecql.py`) only translates key presses
into calls on `Buffer` and paints what the buffer reports.

Positions are ``(line, column)`` pairs counted in characters; both are zero-based.
"""
from __future__ import annotations

import itertools
import os
import re
from dataclasses import dataclass, replace
from typing import Callable, Iterable, Optional

from .codecql_text import AUTO_INDENT

Pos = tuple[int, int]

OPEN_TO_CLOSE = {"(": ")", "[": "]", "{": "}", "'": "'", '"': '"', "`": "`"}
CLOSERS = {close: open_ for open_, close in OPEN_TO_CLOSE.items() if open_ not in "'\"`"}
QUOTES = "'\"`"
BRACKET_PAIRS = {"(": ")", "[": "]", "{": "}"}
BRACKET_CLOSERS = {v: k for k, v in BRACKET_PAIRS.items()}
HISTORY_LIMIT = 1000
_UIDS = itertools.count(1)

_HASH_COMMENT = {".py", ".sh", ".bash", ".zsh", ".toml", ".yaml", ".yml", ".cfg", ".ini", ".txt",
                 ".conf", ".r", ".rb", ".pl", ".mk", ".dockerfile"}
LANGUAGES = {
    ".cql": "ChemQL", ".cqlbook": "ChemQL Notebook", ".py": "Python", ".json": "JSON", ".toml": "TOML", ".md": "Markdown",
    ".txt": "Plain Text", ".yaml": "YAML", ".yml": "YAML", ".sh": "Shell Script",
    ".js": "JavaScript", ".c": "C", ".h": "C", ".cpp": "C++", ".html": "HTML", ".css": "CSS",
}


def language_for(filename: Optional[str]) -> str:
    return LANGUAGES.get(os.path.splitext(filename or "")[1].casefold(), "Plain Text")


def comment_token_for(filename: Optional[str]) -> str:
    extension = os.path.splitext(filename or "")[1].casefold()
    return "#" if extension in _HASH_COMMENT else "//"


# --- selections -------------------------------------------------------------------------

@dataclass(frozen=True)
class Sel:
    """One selection; `head` is where the cursor is, `anchor` the other end."""
    anchor: Pos
    head: Pos
    goal: Optional[int] = None      # remembered visual column for up/down movement

    @property
    def start(self) -> Pos:
        return min(self.anchor, self.head)

    @property
    def end(self) -> Pos:
        return max(self.anchor, self.head)

    @property
    def empty(self) -> bool:
        return self.anchor == self.head

    @staticmethod
    def at(pos: Pos) -> "Sel":
        return Sel(pos, pos)


def visual_column(line: str, column: int, tab_size: int = 4) -> int:
    return len(line[:column].expandtabs(tab_size))


def column_from_visual(line: str, visual: int, tab_size: int = 4) -> int:
    """Character column whose visual column is closest to `visual` (tabs are wide)."""
    width = 0
    for index, char in enumerate(line):
        step = tab_size - (width % tab_size) if char == "\t" else 1
        if width + step > visual:
            return index + (1 if step > 1 and visual - width >= step / 2 else 0)
        width += step
    return len(line)


def _char_class(char: str) -> int:
    if char.isspace():
        return 0
    if char.isalnum() or char == "_":
        return 1
    return 2


def word_left(line: str, column: int) -> int:
    """Start of the word to the left of `column` on this line."""
    while column > 0 and line[column - 1].isspace():
        column -= 1
    if column == 0:
        return 0
    kind = _char_class(line[column - 1])
    while column > 0 and _char_class(line[column - 1]) == kind:
        column -= 1
    return column


def word_right(line: str, column: int) -> int:
    """End of the word to the right of `column` on this line."""
    length = len(line)
    while column < length and line[column].isspace():
        column += 1
    if column >= length:
        return length
    kind = _char_class(line[column])
    while column < length and _char_class(line[column]) == kind:
        column += 1
    return column


def word_range_at(line: str, column: int) -> tuple[int, int]:
    """The word touching `column` (or an empty range when there is none)."""
    if column < len(line) and _char_class(line[column]) == 1:
        probe = column
    elif column > 0 and _char_class(line[column - 1]) == 1:
        probe = column - 1
    else:
        return column, column
    start = probe
    while start > 0 and _char_class(line[start - 1]) == 1:
        start -= 1
    end = probe
    while end < len(line) and _char_class(line[end]) == 1:
        end += 1
    return start, end


# --- find ---------------------------------------------------------------------------------

@dataclass
class FindOptions:
    query: str = ""
    replacement: str = ""
    regex: bool = False
    case: bool = False
    word: bool = False

    def compile(self) -> Optional[re.Pattern]:
        """The search pattern, or None for an empty query. Raises re.error for a bad regex."""
        if not self.query:
            return None
        expression = self.query if self.regex else re.escape(self.query)
        if self.word:
            expression = rf"(?<!\w)(?:{expression})(?!\w)"
        return re.compile(expression, 0 if self.case else re.IGNORECASE)


# --- the buffer ----------------------------------------------------------------------------

class Buffer:
    """The text of one open file plus cursors, undo history and find state."""

    def __init__(self, text: str = "", filename: Optional[str] = None):
        self.filename = filename
        self.uid = next(_UIDS)          # unique for the life of the process (id() can be reused)
        self.tab_size = 4
        self.eol = "\n"
        self.final_newline = False
        self.lines: list[str] = [""]
        self.sels: list[Sel] = [Sel.at((0, 0))]
        self.version = 0
        self.find = FindOptions()
        self.clipboard_linewise = False
        self._undo: list[tuple] = []
        self._redo: list[tuple] = []
        self._last_kind: Optional[str] = None
        self._saved: tuple[str, ...] = ("",)
        self._dirty_cache: tuple[int, bool] = (-1, False)
        self._matches_cache: Optional[tuple] = None
        self.set_text(text)
        self.indent_unit = self.detect_indent()

    # --- loading / saving -----------------------------------------------------------------
    @classmethod
    def from_file(cls, path: str) -> "Buffer":
        with open(path, "rb") as handle:
            raw = handle.read()
        text = raw.decode("utf-8", errors="replace")
        return cls(text, path)

    def set_text(self, text: str) -> None:
        self.eol = "\r\n" if "\r\n" in text else "\n"
        normalized = text.replace("\r\n", "\n").replace("\r", "\n")
        self.final_newline = normalized.endswith("\n")
        body = normalized[:-1] if self.final_newline else normalized
        self.lines = body.split("\n") if body or not self.final_newline else [""]
        if not self.lines:
            self.lines = [""]
        self.sels = [Sel.at((0, 0))]
        self._saved = tuple(self.lines)
        self._undo.clear()
        self._redo.clear()
        self._last_kind = None
        self.version += 1

    def text(self) -> str:
        body = self.eol.join(self.lines)
        return body + (self.eol if self.final_newline else "")

    def save(self, path: Optional[str] = None) -> str:
        path = path or self.filename
        if not path:
            raise ValueError("no file name")
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(self.text())
        self.filename = path
        self._saved = tuple(self.lines)
        self._dirty_cache = (-1, False)
        return path

    @property
    def dirty(self) -> bool:
        if self._dirty_cache[0] != self.version:
            self._dirty_cache = (self.version, tuple(self.lines) != self._saved)
        return self._dirty_cache[1]

    @property
    def language(self) -> str:
        return language_for(self.filename)

    def detect_indent(self) -> str:
        """The file's own indentation if it has any, else tabs for ChemQL and 4 spaces."""
        counts: dict[int, int] = {}
        tabs = 0
        for line in self.lines[:2000]:
            if line.startswith("\t"):
                tabs += 1
            elif line.startswith("  ") and line.strip():
                width = len(line) - len(line.lstrip(" "))
                if width >= 2:
                    counts[width] = counts.get(width, 0) + 1
        if tabs and tabs >= sum(counts.values()):
            return "\t"
        if counts:
            smallest = min(counts, key=lambda w: (w not in (2, 4, 8), w))
            return " " * (smallest if smallest in (2, 4, 8) else 4)
        return "\t" if os.path.splitext(self.filename or "")[1].casefold() == ".cql" else "    "

    # --- basic accessors ---------------------------------------------------------------------
    @property
    def primary(self) -> Sel:
        return self.sels[-1]

    @property
    def cursor(self) -> Pos:
        return self.primary.head

    def line_count(self) -> int:
        return len(self.lines)

    def clamp(self, pos: Pos) -> Pos:
        line = min(max(pos[0], 0), len(self.lines) - 1)
        return line, min(max(pos[1], 0), len(self.lines[line]))

    def text_between(self, start: Pos, end: Pos) -> str:
        if start[0] == end[0]:
            return self.lines[start[0]][start[1]:end[1]]
        parts = [self.lines[start[0]][start[1]:]]
        parts.extend(self.lines[start[0] + 1:end[0]])
        parts.append(self.lines[end[0]][:end[1]])
        return "\n".join(parts)

    def selected_text(self) -> str:
        return "\n".join(self.text_between(s.start, s.end) for s in self.sels if not s.empty)

    def has_selection(self) -> bool:
        return any(not s.empty for s in self.sels)

    def set_selections(self, sels: Iterable[Sel], *, keep_history_group: bool = False) -> None:
        sels = list(sels) or [Sel.at((0, 0))]
        self.sels = self._normalize(sels)
        if not keep_history_group:
            self._last_kind = None

    def set_cursor(self, pos: Pos, *, extend: bool = False, add: bool = False) -> None:
        pos = self.clamp(pos)
        if add:
            self.set_selections([*self.sels, Sel.at(pos)])
        elif extend:
            self.set_selections([*self.sels[:-1], Sel(self.primary.anchor, pos)])
        else:
            self.set_selections([Sel.at(pos)])

    def select_range(self, start: Pos, end: Pos) -> None:
        self.set_selections([Sel(self.clamp(start), self.clamp(end))])

    def collapse(self) -> None:
        """Escape: drop extra cursors, then drop the selection."""
        if len(self.sels) > 1:
            self.set_selections([Sel.at(self.primary.head)])
        elif self.has_selection():
            self.set_selections([Sel.at(self.primary.head)])

    def _normalize(self, sels: list[Sel]) -> list[Sel]:
        """Sort, clamp and merge overlapping selections; the last-added stays primary."""
        primary = sels[-1]
        ordered = sorted((replace(s, anchor=self.clamp(s.anchor), head=self.clamp(s.head))
                          for s in sels), key=lambda s: (s.start, s.end))
        merged: list[Sel] = []
        for sel in ordered:
            if merged:
                last = merged[-1]
                touching = sel.start < last.end or (sel.start == last.end and (sel.empty or last.empty))
                if touching:
                    start, end = last.start, max(last.end, sel.end)
                    forward = last.anchor <= last.head if not last.empty else sel.anchor <= sel.head
                    merged[-1] = Sel(start, end) if forward else Sel(end, start)
                    continue
            merged.append(sel)
        # keep the primary selection last
        primary_index = next((i for i, s in enumerate(merged)
                              if s.start <= primary.head <= s.end), len(merged) - 1)
        merged.append(merged.pop(primary_index))
        return merged

    # --- history -----------------------------------------------------------------------------
    def _snapshot(self) -> tuple:
        return tuple(self.lines), tuple(self.sels), self.final_newline

    def _checkpoint(self, kind: str, coalesce: bool = False) -> None:
        """Start a new undo step unless this edit continues the previous one."""
        if coalesce and kind == self._last_kind and self._undo:
            self._redo.clear()
            return
        self._undo.append(self._snapshot())
        if len(self._undo) > HISTORY_LIMIT:
            del self._undo[0]
        self._redo.clear()
        self._last_kind = kind

    def break_history(self) -> None:
        self._last_kind = None

    def undo(self) -> bool:
        if not self._undo:
            return False
        self._redo.append(self._snapshot())
        self._restore(self._undo.pop())
        return True

    def redo(self) -> bool:
        if not self._redo:
            return False
        self._undo.append(self._snapshot())
        self._restore(self._redo.pop())
        return True

    def _restore(self, snapshot: tuple) -> None:
        lines, sels, self.final_newline = snapshot
        self.lines = list(lines)
        self.sels = list(sels)
        self._last_kind = None
        self.version += 1

    # --- the one primitive every edit goes through ----------------------------------------
    def _offsets(self) -> list[int]:
        starts, total = [], 0
        for line in self.lines:
            starts.append(total)
            total += len(line) + 1
        return starts

    def _apply(self, edits: list[tuple], keep: Optional[list[tuple[Pos, Pos]]] = None) -> None:
        """Apply non-overlapping edits; each is (start, end, text[, anchor_offset, head_offset]).

        Afterwards each cursor sits after its inserted text, unless the edit says where
        (offsets into the inserted text), or `keep` gives (anchor, head) pairs in the old
        document that are carried across the edits instead.
        """
        starts = self._offsets()
        text = "\n".join(self.lines)
        ranged = sorted(((starts[e[0][0]] + e[0][1], starts[e[1][0]] + e[1][1], e[2],
                          e[3] if len(e) > 3 else None, e[4] if len(e) > 4 else None) for e in edits),
                        key=lambda item: (item[0], item[1]))
        pieces, cursor, delta = [], 0, 0
        shifts = []        # (old start, old end, new start, new length, anchor offset, head offset)
        for begin, finish, new, anchor_off, head_off in ranged:
            pieces.append(text[cursor:begin])
            shifts.append((begin, finish, begin + delta, len(new), anchor_off, head_off))
            pieces.append(new)
            cursor = finish
            delta += len(new) - (finish - begin)
        pieces.append(text[cursor:])
        new_lines = "".join(pieces).split("\n")

        new_starts, total = [], 0
        for line in new_lines:
            new_starts.append(total)
            total += len(line) + 1

        def to_pos(offset: int) -> Pos:
            low, high = 0, len(new_starts) - 1
            while low < high:
                mid = (low + high + 1) // 2
                if new_starts[mid] <= offset:
                    low = mid
                else:
                    high = mid - 1
            return low, offset - new_starts[low]

        def carry(offset: int, before: bool = False) -> int:
            running = 0
            for old_start, old_end, new_start, length, _a, _h in shifts:
                if offset < old_start or (before and offset == old_start == old_end):
                    break
                if old_start < offset < old_end:
                    return new_start + length
                if offset == old_start and old_end > old_start:
                    return new_start
                running = new_start + length - old_end
            return offset + running

        if keep is not None:
            new_sels = []
            for anchor, head in keep:
                a_off, h_off = starts[anchor[0]] + anchor[1], starts[head[0]] + head[1]
                if a_off == h_off:
                    new_sels.append(Sel.at(to_pos(carry(a_off))))
                else:        # the start of a selection stays before text inserted at its edge
                    low, high = sorted((a_off, h_off))
                    forward = a_off < h_off
                    new_low, new_high = to_pos(carry(low, before=True)), to_pos(carry(high))
                    new_sels.append(Sel(new_low, new_high) if forward else Sel(new_high, new_low))
        else:
            new_sels = []
            for _s, _e, new_start, length, anchor_off, head_off in shifts:
                head = new_start + (length if head_off is None else head_off)
                anchor = head if anchor_off is None else new_start + anchor_off
                new_sels.append(Sel(to_pos(anchor), to_pos(head)))
        self.lines = new_lines
        self.version += 1
        if new_sels:
            self.sels = self._normalize(new_sels)

    # --- typing -------------------------------------------------------------------------------
    def insert_text(self, text: str, *, kind: str = "insert", distribute: bool = False) -> None:
        """Replace every selection with `text` (or, when `distribute`, with its own line)."""
        pieces = text.split("\n")
        if distribute and len(pieces) == len(self.sels) and len(pieces) > 1:
            texts = pieces
        else:
            texts = [text] * len(self.sels)
        # fast path: one empty cursor, no newline: edit the line in place
        if len(self.sels) == 1 and self.sels[0].empty and "\n" not in text:
            self._checkpoint(kind, coalesce=kind == "type")
            line, column = self.sels[0].head
            self.lines[line] = self.lines[line][:column] + text + self.lines[line][column:]
            self.sels = [Sel.at((line, column + len(text)))]
            self.version += 1
            return
        self._checkpoint(kind, coalesce=kind == "type" and "\n" not in text)
        self._apply([(s.start, s.end, t) for s, t in zip(self.sels, texts)])

    def type_char(self, char: str) -> None:
        """Type one character with auto-closing brackets/quotes, overtype and surround."""
        if len(char) != 1:
            self.insert_text(char, kind="type")
            return
        if char in OPEN_TO_CLOSE and self.has_selection():
            self._surround(char)
            return
        if all(s.empty for s in self.sels) and (char in OPEN_TO_CLOSE or char in CLOSERS):
            if self._typed_pair_or_overtype(char):
                return
        self.insert_text(char, kind="type")

    def _typed_pair_or_overtype(self, char: str) -> bool:
        decisions = []
        for sel in self.sels:
            line, column = sel.head
            text = self.lines[line]
            after = text[column:column + 1]
            before = text[column - 1:column] if column else ""
            if (char in CLOSERS or char in QUOTES) and after == char:
                decisions.append("overtype")
            elif char in OPEN_TO_CLOSE:
                if char in QUOTES and (before.isalnum() or before == "_" or before == char):
                    decisions.append("plain")
                elif after == "" or after.isspace() or after in ")]}>,;:.":
                    decisions.append("pair")
                else:
                    decisions.append("plain")
            else:
                decisions.append("plain")
        if len(set(decisions)) != 1 or decisions[0] == "plain":
            return False
        self._checkpoint("type", coalesce=decisions[0] == "overtype")
        if decisions[0] == "overtype":
            self.sels = [Sel.at((s.head[0], s.head[1] + 1)) for s in self.sels]
            self.version += 1
            return True
        close = OPEN_TO_CLOSE[char]
        self._apply([(s.start, s.end, char + close, 1, 1) for s in self.sels])
        return True

    def _surround(self, opener: str) -> None:
        """Typing a bracket or quote over a selection wraps it (the selection is kept)."""
        closer = OPEN_TO_CLOSE[opener]
        self._checkpoint("surround")
        edits = []
        for sel in self.sels:
            inner = self.text_between(sel.start, sel.end)
            edits.append((sel.start, sel.end, opener + inner + closer, 1, 1 + len(inner)))
        self._apply(edits)

    def newline(self) -> None:
        """Enter: auto-indent, and open up `{|}` into three lines."""
        self._checkpoint("newline")
        edits = []
        for sel in self.sels:
            line, column = sel.start
            left = self.lines[line][:column]
            right = self.lines[sel.end[0]][sel.end[1]:]
            indent = re.match(r"[ \t]*", left).group()
            stripped = left.rstrip()
            extra = self.indent_unit if (stripped.endswith(tuple("([{")) or self._opens_block(stripped)) else ""
            if stripped.strip().casefold() == "endnamespace":
                indent = self._outdent_text(indent)
            between = bool(right[:1]) and stripped[-1:] in BRACKET_PAIRS and \
                BRACKET_PAIRS[stripped[-1]] == right[0]
            if between:
                text = "\n" + indent + extra + "\n" + indent
                caret = 1 + len(indent) + len(extra)
                edits.append((sel.start, sel.end, text, caret, caret))
            else:
                edits.append((sel.start, sel.end, "\n" + indent + extra))
        self._apply(edits)

    def _opens_block(self, stripped_left: str) -> bool:
        extension = os.path.splitext(self.filename or "")[1].casefold()
        if extension == ".cql":
            return bool(AUTO_INDENT.match(stripped_left))
        if extension in (".py",):
            return stripped_left.endswith(":")
        return False

    def _outdent_text(self, indent: str) -> str:
        if indent.endswith("\t"):
            return indent[:-1]
        if indent.endswith(self.indent_unit) and self.indent_unit.strip() == "":
            return indent[:-len(self.indent_unit)]
        return indent

    def backspace(self) -> None:
        self._delete(backward=True)

    def delete(self) -> None:
        self._delete(backward=False)

    def _delete(self, backward: bool) -> None:
        if len(self.sels) == 1 and self.sels[0].empty:
            line, column = self.sels[0].head
            text = self.lines[line]
            unit_stop = (self.indent_unit.strip() == "" and len(self.indent_unit) > 1
                         and text[:column].strip(" ") == "" and column > 0)
            if backward and column > 0 and not self._pair_at(line, column) and not unit_stop:
                self._checkpoint("backspace", coalesce=True)
                self.lines[line] = text[:column - 1] + text[column:]
                self.sels = [Sel.at((line, column - 1))]
                self.version += 1
                return
            if not backward and column < len(text):
                self._checkpoint("delete-forward", coalesce=True)
                self.lines[line] = text[:column] + text[column + 1:]
                self.version += 1
                return
        self._checkpoint("delete")
        edits = []
        for sel in self.sels:
            if not sel.empty:
                edits.append((sel.start, sel.end, ""))
                continue
            line, column = sel.head
            text = self.lines[line]
            if backward:
                if column > 0:
                    if self._pair_at(line, column):
                        edits.append(((line, column - 1), (line, column + 1), ""))
                    elif (self.indent_unit.strip() == "" and len(self.indent_unit) > 1
                          and text[:column].strip(" ") == ""):
                        step = column % len(self.indent_unit) or len(self.indent_unit)
                        edits.append(((line, column - step), (line, column), ""))
                    else:
                        edits.append(((line, column - 1), (line, column), ""))
                elif line > 0:
                    edits.append(((line - 1, len(self.lines[line - 1])), (line, 0), ""))
            elif column < len(text):
                edits.append(((line, column), (line, column + 1), ""))
            elif line < len(self.lines) - 1:
                edits.append(((line, column), (line + 1, 0), ""))
        if not edits:
            self._undo.pop()
            return
        self._apply(edits)

    def _pair_at(self, line: int, column: int) -> bool:
        """True when the cursor sits between an auto-closed pair, as in ( | )."""
        text = self.lines[line]
        return 0 < column < len(text) and OPEN_TO_CLOSE.get(text[column - 1]) == text[column]

    def delete_word(self, backward: bool) -> None:
        self._checkpoint("delete-word")
        edits = []
        for sel in self.sels:
            if not sel.empty:
                edits.append((sel.start, sel.end, ""))
                continue
            line, column = sel.head
            text = self.lines[line]
            if backward:
                if column == 0:
                    if line > 0:
                        edits.append(((line - 1, len(self.lines[line - 1])), (line, 0), ""))
                else:
                    edits.append(((line, word_left(text, column)), (line, column), ""))
            else:
                if column >= len(text):
                    if line < len(self.lines) - 1:
                        edits.append(((line, column), (line + 1, 0), ""))
                else:
                    edits.append(((line, column), (line, word_right(text, column)), ""))
        if edits:
            self._apply(edits)
        else:
            self._undo.pop()

    def delete_to_line_start(self) -> None:
        self._checkpoint("delete-line-part")
        self._apply([(s.start, s.end, "") if not s.empty else ((s.head[0], 0), s.head, "")
                     for s in self.sels])

    def delete_to_line_end(self) -> None:
        self._checkpoint("delete-line-part")
        self._apply([(s.start, s.end, "") if not s.empty
                     else (s.head, (s.head[0], len(self.lines[s.head[0]])), "") for s in self.sels])

    # --- movement ----------------------------------------------------------------------------
    def move(self, direction: str, *, select: bool = False, word: bool = False) -> None:
        """left / right / up / down (word=True moves by words horizontally)."""
        new = []
        for sel in self.sels:
            line, column = sel.head
            goal = sel.goal
            if direction in ("left", "right"):
                goal = None
                if not select and not sel.empty and not word:
                    target = sel.start if direction == "left" else sel.end
                elif direction == "left":
                    if word:
                        target = (line, word_left(self.lines[line], column)) if column else \
                            ((line - 1, len(self.lines[line - 1])) if line else (0, 0))
                    elif column > 0:
                        target = (line, column - 1)
                    else:
                        target = (line - 1, len(self.lines[line - 1])) if line else (0, 0)
                else:
                    if word:
                        text = self.lines[line]
                        target = (line, word_right(text, column)) if column < len(text) else \
                            ((line + 1, 0) if line < len(self.lines) - 1 else (line, column))
                    elif column < len(self.lines[line]):
                        target = (line, column + 1)
                    else:
                        target = (line + 1, 0) if line < len(self.lines) - 1 else (line, column)
            else:
                if not select and not sel.empty:
                    base = sel.start if direction == "up" else sel.end
                    line, column = base
                visual = goal if goal is not None else visual_column(self.lines[line], column, self.tab_size)
                goal = visual
                step = -1 if direction == "up" else 1
                new_line = line + step
                if new_line < 0:
                    target, goal = (0, 0), None
                elif new_line >= len(self.lines):
                    target, goal = (len(self.lines) - 1, len(self.lines[-1])), None
                else:
                    target = (new_line, column_from_visual(self.lines[new_line], visual, self.tab_size))
            new.append(Sel(sel.anchor if select else target, target, goal))
        self.set_selections(new)

    def move_to_line_edge(self, edge: str, *, select: bool = False) -> None:
        """Home (smart: first non-blank, then column 0) / End."""
        new = []
        for sel in self.sels:
            line, column = sel.head
            text = self.lines[line]
            if edge == "home":
                first = len(text) - len(text.lstrip())
                target = (line, 0 if (column == first and first) else first)
            else:
                target = (line, len(text))
            new.append(Sel(sel.anchor if select else target, target))
        self.set_selections(new)

    def move_to_document_edge(self, edge: str, *, select: bool = False) -> None:
        target = (0, 0) if edge == "start" else (len(self.lines) - 1, len(self.lines[-1]))
        anchor = self.primary.anchor if select else target
        self.set_selections([Sel(anchor, target)])

    def move_page(self, direction: str, rows: int, *, select: bool = False) -> None:
        for _ in range(max(1, rows)):
            self.move(direction, select=select)

    def select_all(self) -> None:
        self.set_selections([Sel((0, 0), (len(self.lines) - 1, len(self.lines[-1])))])

    def select_line(self) -> None:
        new = []
        for sel in self.sels:
            first, last = sel.start[0], sel.end[0]
            if sel.end[1] == 0 and last > first:
                last -= 1
            end = (last + 1, 0) if last + 1 < len(self.lines) else (last, len(self.lines[last]))
            new.append(Sel((first, 0), end))
        self.set_selections(new)

    def expand_selection(self) -> None:
        sel = self.primary
        line = self.lines[sel.head[0]]
        if sel.empty:
            start, end = word_range_at(line, sel.head[1])
            if start != end:
                self.set_selections([Sel((sel.head[0], start), (sel.head[0], end))])
                return
        if sel.start[0] == sel.end[0] and (sel.start[1], sel.end[1]) != (0, len(line)):
            self.set_selections([Sel((sel.head[0], 0), (sel.head[0], len(line)))])
        else:
            self.select_all()

    # --- multi-cursor ------------------------------------------------------------------------
    def add_next_occurrence(self) -> bool:
        primary = self.primary
        if primary.empty:
            line = self.lines[primary.head[0]]
            start, end = word_range_at(line, primary.head[1])
            if start == end:
                return False
            self.set_selections([*self.sels[:-1], Sel((primary.head[0], start), (primary.head[0], end))])
            return True
        needle = self.text_between(primary.start, primary.end)
        if "\n" in needle:
            return False
        taken = {(s.start, s.end) for s in self.sels}
        line_index, column = primary.end
        for offset in range(len(self.lines) + 1):
            index = (line_index + offset) % len(self.lines)
            text = self.lines[index]
            begin = column if offset == 0 else 0
            found = text.find(needle, begin)
            while found != -1:
                span = ((index, found), (index, found + len(needle)))
                if span not in taken:
                    self.set_selections([*self.sels, Sel(*span)])
                    return True
                found = text.find(needle, found + 1)
        return False

    def select_all_occurrences(self) -> int:
        primary = self.primary
        if primary.empty:
            start, end = word_range_at(self.lines[primary.head[0]], primary.head[1])
            if start == end:
                return 0
            needle = self.lines[primary.head[0]][start:end]
        else:
            needle = self.text_between(primary.start, primary.end)
        if not needle or "\n" in needle:
            return 0
        found = []
        for index, text in enumerate(self.lines):
            position = text.find(needle)
            while position != -1:
                found.append(Sel((index, position), (index, position + len(needle))))
                position = text.find(needle, position + len(needle))
        if found:
            self.set_selections(found)
        return len(found)

    def add_cursor_vertical(self, direction: str) -> None:
        """Ctrl+Alt+Up/Down: add a cursor above the top one / below the bottom one."""
        edge = min(self.sels, key=lambda s: s.head) if direction == "up" else max(self.sels, key=lambda s: s.head)
        line, column = edge.head
        visual = edge.goal if edge.goal is not None else visual_column(self.lines[line], column, self.tab_size)
        new_line = line + (-1 if direction == "up" else 1)
        if 0 <= new_line < len(self.lines):
            new_column = column_from_visual(self.lines[new_line], visual, self.tab_size)
            self.set_selections([*self.sels, Sel((new_line, new_column), (new_line, new_column), visual)])

    # --- clipboard ----------------------------------------------------------------------------
    def copy_text(self) -> str:
        """Text for the clipboard: the selection, or (VS Code) the whole current line."""
        if self.has_selection():
            self.clipboard_linewise = False
            return self.selected_text()
        self.clipboard_linewise = True
        lines = sorted({s.head[0] for s in self.sels})
        return "\n".join(self.lines[i] for i in lines) + "\n"

    def cut(self) -> str:
        text = self.copy_text()
        if self.clipboard_linewise:
            self.delete_lines()
        else:
            self._checkpoint("cut")
            self._apply([(s.start, s.end, "") for s in self.sels if not s.empty])
        return text

    def paste(self, text: str, linewise: bool = False) -> None:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        if linewise and not self.has_selection() and text.endswith("\n"):
            self._checkpoint("paste")
            body = text[:-1]
            edits, keep = [], []
            for sel in self.sels:
                edits.append(((sel.head[0], 0), (sel.head[0], 0), body + "\n"))
                keep.append((sel.head, sel.head))
            self._apply(edits, keep=keep)
            return
        self.insert_text(text, kind="paste", distribute=True)

    # --- line commands -------------------------------------------------------------------------
    def _touched_blocks(self) -> list[tuple[int, int]]:
        """Disjoint (first, last) line ranges covered by the selections."""
        blocks: list[list[int]] = []
        for sel in self.sels:
            first, last = sel.start[0], sel.end[0]
            if last > first and sel.end[1] == 0:
                last -= 1
            if blocks and first <= blocks[-1][1] + 0:
                blocks[-1][1] = max(blocks[-1][1], last)
            else:
                blocks.append([first, last])
        return [(a, b) for a, b in blocks]

    def delete_lines(self) -> None:
        self._checkpoint("delete-line")
        blocks = self._touched_blocks()
        total = len(self.lines)
        new_lines, cursor_lines = [], []
        kept = []
        removed = 0
        block_iter = iter(blocks)
        current = next(block_iter, None)
        for index, line in enumerate(self.lines):
            while current is not None and index > current[1]:
                current = next(block_iter, None)
            if current is not None and current[0] <= index <= current[1]:
                if index == current[0]:
                    cursor_lines.append(len(kept))
                continue
            kept.append(line)
        if not kept:
            kept = [""]
        self.lines = kept
        self.version += 1
        self.sels = self._normalize([Sel.at((min(i, len(kept) - 1), 0)) for i in cursor_lines]) \
            or [Sel.at((0, 0))]

    def insert_line(self, below: bool) -> None:
        self._checkpoint("insert-line")
        lines = sorted({s.head[0] for s in self.sels}, reverse=True)
        cursors = []
        for line in lines:
            text = self.lines[line]
            indent = re.match(r"[ \t]*", text).group()
            if below and (self._opens_block(text.rstrip()) or text.rstrip().endswith(tuple("([{"))):
                indent += self.indent_unit
            position = line + 1 if below else line
            self.lines.insert(position, indent)
            cursors = [(c[0] + 1, c[1]) if c[0] >= position else c for c in cursors]
            cursors.append((position, len(indent)))
        self.version += 1
        self.sels = self._normalize([Sel.at(c) for c in cursors])

    def _move_blocks(self, direction: str) -> None:
        blocks = self._touched_blocks()
        step = -1 if direction == "up" else 1
        order = blocks if direction == "up" else list(reversed(blocks))
        moved = False
        for first, last in order:
            if direction == "up" and first == 0:
                continue
            if direction == "down" and last >= len(self.lines) - 1:
                continue
            if not moved:
                self._checkpoint("move-line")
                moved = True
            block = self.lines[first:last + 1]
            neighbour = self.lines[first - 1] if direction == "up" else self.lines[last + 1]
            if direction == "up":
                self.lines[first - 1:last + 1] = block + [neighbour]
            else:
                self.lines[first:last + 2] = [neighbour] + block
            self.sels = [Sel((s.anchor[0] + step, s.anchor[1]), (s.head[0] + step, s.head[1]), s.goal)
                         if first <= s.start[0] <= last else s for s in self.sels]
        if moved:
            self.version += 1
            self.sels = self._normalize(self.sels)

    def move_lines(self, direction: str) -> None:
        self._move_blocks(direction)

    def copy_lines(self, direction: str) -> None:
        """Shift+Alt+Up/Down: duplicate the touched lines above or below."""
        blocks = self._touched_blocks()
        if not blocks:
            return
        self._checkpoint("copy-line")
        sels = list(self.sels)

        def shifted(sel: Sel, count: int) -> Sel:
            return Sel((sel.anchor[0] + count, sel.anchor[1]), (sel.head[0] + count, sel.head[1]), sel.goal)

        for first, last in reversed(blocks):
            block = self.lines[first:last + 1]
            count = len(block)
            if direction == "up":
                self.lines[first:first] = list(block)
                sels = [shifted(s, count) if s.start[0] > last else s for s in sels]
            else:
                self.lines[last + 1:last + 1] = list(block)
                sels = [shifted(s, count) if s.start[0] >= first else s for s in sels]
        self.version += 1
        self.sels = self._normalize(sels)

    def duplicate_selection(self) -> None:
        self._checkpoint("duplicate")
        edits, keep = [], []
        for sel in self.sels:
            if sel.empty:
                continue
            text = self.text_between(sel.start, sel.end)
            edits.append((sel.end, sel.end, text))
        if not edits:
            self.copy_lines("down")
            return
        self._apply(edits)

    def join_lines(self) -> None:
        self._checkpoint("join-lines")
        edits = []
        for first, last in self._touched_blocks():
            last = max(last, first + 1) if first < len(self.lines) - 1 else last
            for index in range(first, min(last, len(self.lines) - 1)):
                following = self.lines[index + 1]
                edits.append(((index, len(self.lines[index])),
                              (index + 1, len(following) - len(following.lstrip())), " "
                              if following.strip() and self.lines[index].strip() else ""))
        if edits:
            self._apply(edits)
        else:
            self._undo.pop()

    def sort_lines(self, descending: bool = False) -> None:
        blocks = self._touched_blocks()
        if len(blocks) == 1 and blocks[0][0] == blocks[0][1]:
            blocks = [(0, len(self.lines) - 1)]
        self._checkpoint("sort-lines")
        for first, last in blocks:
            self.lines[first:last + 1] = sorted(self.lines[first:last + 1], reverse=descending)
        self.version += 1

    def transform_selection(self, function: Callable[[str], str]) -> None:
        self._checkpoint("transform")
        edits = []
        for sel in self.sels:
            if sel.empty:
                start, end = word_range_at(self.lines[sel.head[0]], sel.head[1])
                if start == end:
                    continue
                edits.append(((sel.head[0], start), (sel.head[0], end), function(self.lines[sel.head[0]][start:end])))
            else:
                edits.append((sel.start, sel.end, function(self.text_between(sel.start, sel.end))))
        if edits:
            self._apply(edits, keep=[(s.anchor, s.head) for s in self.sels])
        else:
            self._undo.pop()

    # --- indentation -----------------------------------------------------------------------------
    def indent(self) -> None:
        """Tab: indent every touched line (multi-line selection) or insert one indent unit."""
        multi_line = any(s.start[0] != s.end[0] for s in self.sels)
        if not multi_line:
            if self.indent_unit == "\t":
                self.insert_text("\t", kind="type")
            else:
                unit = len(self.indent_unit)
                edits_text = []
                for sel in self.sels:
                    column = visual_column(self.lines[sel.start[0]], sel.start[1], self.tab_size)
                    edits_text.append(" " * (unit - column % unit))
                self._checkpoint("indent")
                self._apply([(s.start, s.end, t) for s, t in zip(self.sels, edits_text)])
            return
        self._indent_lines(self.indent_unit)

    def _indent_lines(self, unit: str) -> None:
        self._checkpoint("indent")
        edits = []
        for first, last in self._touched_blocks():
            for index in range(first, last + 1):
                if self.lines[index].strip():
                    edits.append(((index, 0), (index, 0), unit))
        keep = [(s.anchor, s.head) for s in self.sels]
        if edits:
            self._apply(edits, keep=keep)
        else:
            self._undo.pop()

    def indent_lines(self) -> None:
        self._indent_lines(self.indent_unit)

    def outdent(self) -> None:
        self._checkpoint("outdent")
        edits = []
        for first, last in self._touched_blocks():
            for index in range(first, last + 1):
                text = self.lines[index]
                if text.startswith("\t"):
                    edits.append(((index, 0), (index, 1), ""))
                else:
                    width = min(len(self.indent_unit) if self.indent_unit != "\t" else self.tab_size,
                                len(text) - len(text.lstrip(" ")))
                    if width:
                        edits.append(((index, 0), (index, width), ""))
        keep = [(s.anchor, s.head) for s in self.sels]
        if edits:
            self._apply(edits, keep=keep)
        else:
            self._undo.pop()

    def toggle_comment(self, token: Optional[str] = None, force: Optional[bool] = None) -> None:
        """Ctrl+/ : comment every touched line, or uncomment them if all are commented."""
        token = token or comment_token_for(self.filename)
        indexes = [i for first, last in self._touched_blocks() for i in range(first, last + 1)]
        content = [i for i in indexes if self.lines[i].strip()]
        if not content:
            return
        all_commented = all(self.lines[i].lstrip().startswith(token) for i in content)
        uncomment = all_commented if force is None else not force
        self._checkpoint("comment")
        edits = []
        if uncomment:
            for index in content:
                text = self.lines[index]
                start = len(text) - len(text.lstrip())
                end = start + len(token) + (1 if text[start + len(token):start + len(token) + 1] == " " else 0)
                edits.append(((index, start), (index, end), ""))
        else:
            column = min(len(self.lines[i]) - len(self.lines[i].lstrip()) for i in content)
            for index in content:
                edits.append(((index, column), (index, column), token + " "))
        self._apply(edits, keep=[(s.anchor, s.head) for s in self.sels])

    def trim_trailing_whitespace(self) -> int:
        edits = [((i, len(line.rstrip())), (i, len(line)), "") for i, line in enumerate(self.lines)
                 if line != line.rstrip()]
        if edits:
            self._checkpoint("trim")
            self._apply(edits, keep=[(s.anchor, s.head) for s in self.sels])
        return len(edits)

    def convert_indentation(self, to_tabs: bool) -> None:
        self._checkpoint("convert-indent")
        width = len(self.indent_unit) if self.indent_unit != "\t" else self.tab_size
        for index, line in enumerate(self.lines):
            lead = re.match(r"[ \t]*", line).group()
            if not lead:
                continue
            columns = len(lead.expandtabs(width))
            new = "\t" * (columns // width) + " " * (columns % width) if to_tabs else " " * columns
            self.lines[index] = new + line[len(lead):]
        self.indent_unit = "\t" if to_tabs else " " * width
        self.sels = self._normalize([Sel(self.clamp(s.anchor), self.clamp(s.head)) for s in self.sels])
        self.version += 1

    # --- brackets ----------------------------------------------------------------------------------
    def matching_bracket(self, pos: Optional[Pos] = None) -> Optional[tuple[Pos, Pos]]:
        """The bracket pair touching `pos` (default: the primary cursor), if matched."""
        line, column = pos or self.cursor
        text = self.lines[line]
        for index in (column - 1, column):
            if 0 <= index < len(text) and text[index] in BRACKET_PAIRS | BRACKET_CLOSERS:
                partner = self._find_partner(line, index)
                if partner:
                    return (line, index), partner
        return None

    def _find_partner(self, line: int, column: int) -> Optional[Pos]:
        char = self.lines[line][column]
        forward = char in BRACKET_PAIRS
        other = BRACKET_PAIRS[char] if forward else BRACKET_CLOSERS[char]
        depth, budget = 0, 20000
        index, col = line, column
        while 0 <= index < len(self.lines):
            text = self.lines[index]
            rng = range(col, len(text)) if forward else range(col, -1, -1)
            for position in rng:
                budget -= 1
                if budget < 0:
                    return None
                current = text[position]
                if current == char:
                    depth += 1
                elif current == other:
                    depth -= 1
                    if depth == 0:
                        return index, position
            index += 1 if forward else -1
            if 0 <= index < len(self.lines):
                col = 0 if forward else len(self.lines[index]) - 1
        return None

    # --- find / replace ------------------------------------------------------------------------------
    def find_matches(self) -> list[tuple[Pos, Pos]]:
        key = (self.version, self.find.query, self.find.regex, self.find.case, self.find.word)
        if self._matches_cache and self._matches_cache[0] == key:
            return self._matches_cache[1]
        pattern = self.find.compile()           # may raise re.error: callers report it
        found: list[tuple[Pos, Pos]] = []
        if pattern is not None:
            for index, line in enumerate(self.lines):
                for match in pattern.finditer(line):
                    if match.end() > match.start():
                        found.append(((index, match.start()), (index, match.end())))
        self._matches_cache = (key, found)
        return found

    def find_next(self, backward: bool = False, from_pos: Optional[Pos] = None) -> Optional[tuple[Pos, Pos]]:
        matches = self.find_matches()
        if not matches:
            return None
        origin = from_pos or (self.primary.start if backward else self.primary.end)
        if backward:
            chosen = next((m for m in reversed(matches) if m[0] < origin), matches[-1])
        else:
            chosen = next((m for m in matches if m[0] >= origin), matches[0])
        self.select_range(*chosen)
        return chosen

    def replace_current(self) -> bool:
        """Replace the selected match (if the selection is one) and move to the next."""
        sel = self.primary
        current = next((m for m in self.find_matches() if m == (sel.start, sel.end)), None)
        if current is None:
            self.find_next()
            return False
        self._checkpoint("replace")
        self._apply([(current[0], current[1], self._expand(current))])
        self.find_next()
        return True

    def _expand(self, span: tuple[Pos, Pos]) -> str:
        replacement = self.find.replacement
        if not self.find.regex:
            return replacement
        pattern = self.find.compile()
        line = self.lines[span[0][0]]
        match = pattern.search(line, span[0][1]) if pattern else None
        if match and match.start() == span[0][1]:
            try:
                return match.expand(replacement)
            except (re.error, IndexError):
                return replacement
        return replacement

    def replace_all(self) -> int:
        matches = self.find_matches()
        if not matches:
            return 0
        self._checkpoint("replace-all")
        self._apply([(s, e, self._expand((s, e))) for s, e in matches])
        return len(matches)

    # --- misc ----------------------------------------------------------------------------------------
    def go_to_line(self, number: int, column: int = 1) -> None:
        line = min(max(number - 1, 0), len(self.lines) - 1)
        self.set_cursor((line, min(max(column - 1, 0), len(self.lines[line]))))

    def word_at_cursor(self) -> str:
        line, column = self.cursor
        start, end = word_range_at(self.lines[line], column)
        return self.lines[line][start:end]

    def selection_summary(self) -> str:
        chars = sum(len(self.text_between(s.start, s.end)) for s in self.sels if not s.empty)
        if not chars:
            return ""
        lines = sum(s.end[0] - s.start[0] + 1 for s in self.sels if not s.empty)
        return f"({chars} selected)" if lines == 1 else f"({chars} selected, {lines} lines)"


def fuzzy_score(query: str, text: str) -> Optional[int]:
    """Subsequence match score for Quick Open / the palette (higher is better; None = no match)."""
    if not query:
        return 0
    q, t = query.lower(), text.lower()
    score, position, previous = 0, 0, -2
    for char in q:
        found = t.find(char, position)
        if found == -1:
            return None
        if found == previous + 1:
            score += 8                                  # consecutive characters
        if found == 0 or t[found - 1] in " /\\._-:":
            score += 6                                  # start of a word / path segment
        score += 1
        previous, position = found, found + 1
    if t.endswith(q) or os.path.basename(t).startswith(q):
        score += 10
    return score - len(t) // 20
