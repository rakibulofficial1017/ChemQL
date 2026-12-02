"""Painting for the CodecQL editor, independent of any UI toolkit.

`build_line` turns one buffer line into a list of ``(text, Style)`` runs: syntax colours (from
the same highlighter the rest of ChemQL uses), the current-line highlight, selections, find
matches, bracket matching, diagnostics, ghost-text suggestions, indent guides and cursors.
The Textual widget only converts those runs into its own segment type.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from functools import lru_cache
from typing import Optional

from .codecql_model import Buffer, Sel, visual_column


@dataclass(frozen=True)
class Style:
    fg: Optional[str] = None
    bg: Optional[str] = None
    bold: bool = False
    dim: bool = False
    italic: bool = False
    underline: bool = False
    strike: bool = False
    reverse: bool = False


Run = tuple[str, Style]


# --- colours ---------------------------------------------------------------------------------

_BASIC = [
    "#000000", "#cd3131", "#0dbc79", "#e5e510", "#2472c8", "#bc3fbc", "#11a8cd", "#e5e5e5",
    "#666666", "#f14c4c", "#23d18b", "#f5f543", "#3b8eea", "#d670d6", "#29b8db", "#ffffff",
]


@lru_cache(maxsize=None)
def xterm_hex(index: int) -> str:
    """The #rrggbb of an xterm 256-colour palette entry."""
    if index < 16:
        return _BASIC[index]
    if index < 232:
        index -= 16
        levels = (0, 95, 135, 175, 215, 255)
        return "#%02x%02x%02x" % (levels[index // 36], levels[index // 6 % 6], levels[index % 6])
    gray = 8 + (index - 232) * 10
    return "#%02x%02x%02x" % (gray, gray, gray)


def blend(foreground: str, background: str, amount: float) -> str:
    """`foreground` over `background` at the given opacity."""
    f = [int(foreground[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(background[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(round(x * amount + y * (1 - amount)) for x, y in zip(f, b))


_SGR = re.compile(r"\x1b\[([0-9;]*)m")


def parse_ansi(text: str) -> list[Run]:
    """Split ANSI-coloured text (what CodecQL's highlighter emits) into styled runs."""
    runs: list[Run] = []
    style = Style()
    position = 0
    for match in _SGR.finditer(text):
        if match.start() > position:
            runs.append((text[position:match.start()], style))
        position = match.end()
        codes = [int(c) if c else 0 for c in match.group(1).split(";")] or [0]
        i = 0
        while i < len(codes):
            code = codes[i]
            if code == 0:
                style = Style()
            elif code == 1:
                style = replace(style, bold=True)
            elif code == 2:
                style = replace(style, dim=True)
            elif code == 3:
                style = replace(style, italic=True)
            elif code == 4:
                style = replace(style, underline=True)
            elif code == 7:
                style = replace(style, reverse=True)
            elif code == 9:
                style = replace(style, strike=True)
            elif code in (22, 23, 24, 27, 29):
                field_name = {22: "bold", 23: "italic", 24: "underline", 27: "reverse", 29: "strike"}[code]
                style = replace(style, **{field_name: False})
                if code == 22:
                    style = replace(style, dim=False)
            elif 30 <= code <= 37:
                style = replace(style, fg=_BASIC[code - 30])
            elif 90 <= code <= 97:
                style = replace(style, fg=_BASIC[code - 90 + 8])
            elif 40 <= code <= 47:
                style = replace(style, bg=_BASIC[code - 40])
            elif 100 <= code <= 107:
                style = replace(style, bg=_BASIC[code - 100 + 8])
            elif code in (38, 48) and i + 1 < len(codes):
                target = "fg" if code == 38 else "bg"
                if codes[i + 1] == 5 and i + 2 < len(codes):
                    style = replace(style, **{target: xterm_hex(min(codes[i + 2], 255))})
                    i += 2
                elif codes[i + 1] == 2 and i + 4 < len(codes):
                    r, g, b = codes[i + 2:i + 5]
                    style = replace(style, **{target: "#%02x%02x%02x" % (r & 255, g & 255, b & 255)})
                    i += 4
            elif code == 39:
                style = replace(style, fg=None)
            elif code == 49:
                style = replace(style, bg=None)
            i += 1
    if position < len(text):
        runs.append((text[position:], style))
    return runs


# --- themes ----------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Theme:
    name: str
    dark: bool
    bg: str
    fg: str
    gutter_fg: str
    gutter_active_fg: str
    line_highlight: str
    selection: str
    selection_inactive: str
    cursor: str
    find_match: str
    find_current: str
    word_highlight: str
    bracket_match: str
    indent_guide: str
    indent_guide_active: str
    ghost: str
    error: str
    warning: str
    tab_bar_bg: str
    tab_active_bg: str
    tab_inactive_bg: str
    tab_active_fg: str
    tab_inactive_fg: str
    tab_accent: str
    sidebar_bg: str
    sidebar_fg: str
    panel_bg: str
    border: str
    status_bg: str
    status_fg: str
    input_bg: str
    accent: str
    scroll_thumb: str = "#424242"
    scroll_thumb_hover: str = "#4f4f4f"
    ruler_selection: str = "#a0a0a0"


DARK_PLUS = Theme(
    name="Dark+", dark=True, bg="#1e1e1e", fg="#d4d4d4", gutter_fg="#858585",
    gutter_active_fg="#c6c6c6", line_highlight="#282828", selection="#264f78",
    selection_inactive="#3a3d41", cursor="#aeafad", find_match="#515c6a", find_current="#9e6a03",
    word_highlight="#343a41", bracket_match="#0d5f56", indent_guide="#404040",
    indent_guide_active="#707070", ghost="#6b6b6b", error="#f14c4c", warning="#cca700",
    tab_bar_bg="#252526", tab_active_bg="#1e1e1e", tab_inactive_bg="#2d2d2d",
    tab_active_fg="#ffffff", tab_inactive_fg="#8c8c8c", tab_accent="#007acc",
    sidebar_bg="#252526", sidebar_fg="#cccccc", panel_bg="#1e1e1e", border="#3c3c3c",
    status_bg="#007acc", status_fg="#ffffff", input_bg="#3c3c3c", accent="#0e639c",
    scroll_thumb="#4a4a4a", scroll_thumb_hover="#5a5a5a", ruler_selection="#a0a0a0",
)

LIGHT_PLUS = Theme(
    name="Light+", dark=False, bg="#ffffff", fg="#000000", gutter_fg="#237893",
    gutter_active_fg="#0b216f", line_highlight="#f5f5f5", selection="#add6ff",
    selection_inactive="#e5ebf1", cursor="#000000", find_match="#a8ac94", find_current="#f2c36b",
    word_highlight="#e8eaed", bracket_match="#b9e0cf", indent_guide="#d3d3d3",
    indent_guide_active="#939393", ghost="#a0a0a0", error="#e51400", warning="#bf8803",
    tab_bar_bg="#f3f3f3", tab_active_bg="#ffffff", tab_inactive_bg="#ececec",
    tab_active_fg="#333333", tab_inactive_fg="#6e6e6e", tab_accent="#005fb8",
    sidebar_bg="#f3f3f3", sidebar_fg="#3b3b3b", panel_bg="#ffffff", border="#cecece",
    status_bg="#007acc", status_fg="#ffffff", input_bg="#ffffff", accent="#007acc",
    scroll_thumb="#c4c4c4", scroll_thumb_hover="#a8a8a8", ruler_selection="#707070",
)

THEMES = {"Dark+": DARK_PLUS, "Light+": LIGHT_PLUS}


def adapt_color(color: Optional[str], theme: Theme) -> Optional[str]:
    """Token colours come from colors.json (made for dark terminals); darken them on Light+."""
    if color is None or theme.dark:
        return color
    return blend(color, "#000000", 0.62)


# --- syntax colours per character -----------------------------------------------------------------

_HIGHLIGHT_CACHE: dict[tuple, tuple[Style, ...]] = {}


def syntax_styles(text: str, filename: Optional[str], profiles, theme: Theme) -> tuple[Style, ...]:
    """One Style per character of `text`, from CodecQL's own ANSI highlighter."""
    key = (text, filename, theme.name)
    cached = _HIGHLIGHT_CACHE.get(key)
    if cached is not None:
        return cached
    from .codecql_text import apply_syntax_highlighting
    try:
        ansi = apply_syntax_highlighting(text, filename, profiles)
    except Exception:                  # a broken user profile must never break painting
        ansi = text
    styles: list[Style] = []
    for chunk, style in parse_ansi(ansi):
        styles.extend([replace(style, fg=adapt_color(style.fg, theme))] * len(chunk))
    if len(styles) != len(text):       # defensive: fall back to unstyled
        styles = [Style()] * len(text)
    result = tuple(styles)
    if len(_HIGHLIGHT_CACHE) > 6000:
        _HIGHLIGHT_CACHE.clear()
    _HIGHLIGHT_CACHE[key] = result
    return result


# --- view state ---------------------------------------------------------------------------------------

@dataclass
class View:
    """Scroll position of one editor tab (kept per tab so switching restores it)."""
    top: int = 0          # first visible line
    left: int = 0         # first visible visual column

    def ensure_visible(self, buffer: Buffer, height: int, width: int, margin: int = 0) -> None:
        line, column = buffer.cursor
        visual = visual_column(buffer.lines[line], column, buffer.tab_size)
        height, width = max(1, height), max(1, width)
        if line < self.top + margin:
            self.top = max(0, line - margin)
        elif line >= self.top + height - margin:
            self.top = min(len(buffer.lines) - 1, line - height + 1 + margin)
        if visual < self.left:
            self.left = visual
        elif visual >= self.left + width - 1:
            self.left = visual - width + 2
        self.clamp(buffer, height)

    def clamp(self, buffer: Buffer, height: int) -> None:
        self.top = max(0, min(self.top, len(buffer.lines) - 1))
        self.left = max(0, self.left)

    def scroll(self, buffer: Buffer, lines: int = 0, columns: int = 0) -> None:
        self.top = max(0, min(self.top + lines, len(buffer.lines) - 1))
        self.left = max(0, self.left + columns)


def gutter_width(line_count: int) -> int:
    return len(str(max(line_count, 1))) + 3        # marker + digits + padding


@dataclass
class PaintContext:
    """Everything besides the buffer that changes how a line is painted."""
    theme: Theme = DARK_PLUS
    focused: bool = True
    cursor_visible: bool = True
    profiles: object = None
    diagnostics: dict = field(default_factory=dict)      # line index -> "error" | "warning"
    ghost: Optional[tuple[int, str]] = None              # (line, suggested suffix)
    find_open: bool = False
    show_guides: bool = True


def gutter_runs(buffer: Buffer, y: int, ctx: PaintContext) -> list[Run]:
    theme = ctx.theme
    width = gutter_width(len(buffer.lines))
    if y >= len(buffer.lines):
        return [(" " * width, Style(bg=theme.bg))]
    active = any(s.head[0] == y for s in buffer.sels)
    marker = " "
    marker_fg = theme.gutter_fg
    severity = ctx.diagnostics.get(y)
    if severity:
        marker, marker_fg = "●", theme.error if severity == "error" else theme.warning
    number = str(y + 1).rjust(width - 3) + " "
    bg = theme.bg
    return [(marker, Style(fg=marker_fg, bg=bg)),
            (number, Style(fg=theme.gutter_active_fg if active else theme.gutter_fg, bg=bg)),
            (" ", Style(bg=bg))]


def _expand(text: str, tab_size: int) -> tuple[list[tuple[str, int]], list[int]]:
    """Expanded cells (char, source column) and the visual column where each source col starts."""
    cells: list[tuple[str, int]] = []
    starts: list[int] = []
    for index, char in enumerate(text):
        starts.append(len(cells))
        if char == "\t":
            step = tab_size - (len(cells) % tab_size)
            cells.extend((" ", index) for _ in range(step))
        else:
            cells.append((char, index))
    starts.append(len(cells))
    return cells, starts


def build_line(buffer: Buffer, view: View, y: int, width: int, ctx: PaintContext,
               word_highlight: Optional[str] = None,
               matches: Optional[list] = None,
               bracket_pair: Optional[tuple] = None) -> list[Run]:
    """Runs for the text area of buffer line `y` (exactly `width` cells wide)."""
    theme = ctx.theme
    if y >= len(buffer.lines):
        return [(" " * width, Style(bg=theme.bg))]
    text = buffer.lines[y]
    tab = buffer.tab_size
    cells, starts = _expand(text, tab)
    syntax = syntax_styles(text, buffer.filename, ctx.profiles, theme) if text else ()

    is_cursor_line = any(s.head[0] == y and s.empty for s in buffer.sels)
    line_bg = theme.line_highlight if is_cursor_line and ctx.focused else theme.bg
    # per-cell style: [fg, bg, bold, dim, italic, underline, strike]
    base = Style(fg=theme.fg, bg=line_bg)
    styles: list[Style] = []
    for char, src in cells:
        s = syntax[src] if src < len(syntax) else Style()
        styles.append(replace(base, fg=s.fg or theme.fg, bold=s.bold, dim=s.dim, italic=s.italic,
                              underline=s.underline, strike=s.strike))
    # a final cell for the end-of-line cursor / selected line break
    cells.append((" ", len(text)))
    styles.append(base)

    def paint(start_col: int, end_col: int, **changes) -> None:
        a, b = starts[min(start_col, len(text))], starts[min(end_col, len(text))]
        for i in range(a, min(b, len(styles))):
            styles[i] = replace(styles[i], **changes)

    # indent guides
    if ctx.show_guides:
        lead = len(text) - len(text.lstrip(" \t")) if text.strip() else None
        if lead:
            unit = len(buffer.indent_unit) if buffer.indent_unit != "\t" else tab
            for stop in range(0, starts[lead], max(unit, 1)):
                if stop < len(cells) - 1 and cells[stop][0] == " ":
                    styles[stop] = replace(styles[stop], fg=theme.indent_guide)
                    cells[stop] = ("│", cells[stop][1])

    # same-word highlight
    if word_highlight:
        for found in re.finditer(r"(?<!\w)" + re.escape(word_highlight) + r"(?!\w)", text):
            paint(found.start(), found.end(), bg=theme.word_highlight)

    # find matches
    if matches:
        current = (buffer.primary.start, buffer.primary.end)
        for start, end in matches:
            if start[0] == y:
                paint(start[1], end[1], bg=theme.find_current if (start, end) == current else theme.find_match)

    # bracket matching
    if bracket_pair:
        for line, column in bracket_pair:
            if line == y:
                paint(column, column + 1, bg=theme.bracket_match, bold=True)

    # selections
    selection_bg = theme.selection if ctx.focused else theme.selection_inactive
    for sel in buffer.sels:
        if sel.empty or not (sel.start[0] <= y <= sel.end[0]):
            continue
        start_col = sel.start[1] if y == sel.start[0] else 0
        end_col = sel.end[1] if y == sel.end[0] else len(text)
        paint(start_col, end_col, bg=selection_bg)
        if y < sel.end[0]:                       # the line break itself is selected
            styles[-1] = replace(styles[-1], bg=selection_bg)

    # diagnostics squiggle (whole line, underlined)
    severity = ctx.diagnostics.get(y)
    if severity:
        for i in range(starts[len(text) - len(text.lstrip())] if text.strip() else 0, len(styles) - 1):
            styles[i] = replace(styles[i], underline=True)

    # ghost text (inline suggestion)
    if ctx.ghost and ctx.ghost[0] == y and ctx.ghost[1]:
        tail = starts[len(text)] + 1          # the cell at the end of the line is the cursor's
        for offset, char in enumerate(ctx.ghost[1]):
            index = tail + offset
            if index < len(cells):
                cells[index] = (char, len(text))
                styles[index] = replace(styles[index], fg=theme.ghost, italic=True)
            else:
                cells.append((char, len(text)))
                styles.append(replace(base, fg=theme.ghost, italic=True))
    # cursors
    if ctx.focused and ctx.cursor_visible:
        for sel in buffer.sels:
            if sel.head[0] == y:
                index = starts[min(sel.head[1], len(text))]
                if index >= len(cells):
                    cells.append((" ", len(text)))
                    styles.append(base)
                styles[index] = replace(styles[index], fg=theme.bg, bg=theme.cursor, underline=False)

    # crop to the viewport and pad
    visible = list(zip(cells, styles))[view.left:view.left + width]
    runs: list[Run] = []
    for (char, _src), style in visible:
        if runs and runs[-1][1] == style:
            runs[-1] = (runs[-1][0] + char, style)
        else:
            runs.append((char, style))
    shown = len(visible)
    if shown < width:
        pad = Style(bg=line_bg, fg=theme.fg)
        runs.append((" " * (width - shown), pad))
    return runs


def runs_text(runs: list[Run]) -> str:
    return "".join(text for text, _ in runs)


# --- scroll bars ---------------------------------------------------------------------------------------

def scrollbar_thumb(max_scroll: int, visible: int, position: int, track: int) -> Optional[tuple[int, int]]:
    """(start, length) of the slider in a track of `track` cells, or None if nothing scrolls."""
    if max_scroll <= 0 or track <= 0:
        return None
    length = max(1, min(track, round(track * visible / (max_scroll + visible))))
    room = track - length
    start = round(min(max(position, 0), max_scroll) / max_scroll * room) if room > 0 else 0
    return start, length


def scroll_from_track(max_scroll: int, visible: int, track: int, cell: int) -> int:
    """Scroll position for a click/drag at `cell` of the track (the slider centres on it)."""
    thumb = scrollbar_thumb(max_scroll, visible, 0, track)
    if thumb is None:
        return 0
    length = thumb[1]
    room = track - length
    if room <= 0:
        return 0
    fraction = (cell - length / 2) / room
    return round(min(max(fraction, 0.0), 1.0) * max_scroll)


def vertical_scrollbar(buffer: Buffer, view: View, height: int, ctx: PaintContext,
                       matches: Optional[list] = None) -> list[Run]:
    """One cell per row: the slider plus overview-ruler ticks for problems, finds and selections."""
    theme = ctx.theme
    track = [Style(bg=theme.bg)] * height
    ticks: dict[int, str] = {}
    total = max(len(buffer.lines), 1)

    def row_of(line: int) -> int:
        return min(height - 1, int(line * height / total))

    for line, severity in ctx.diagnostics.items():
        ticks[row_of(line)] = theme.error if severity == "error" else theme.warning
    for start, _end in (matches or [])[:3000]:
        ticks.setdefault(row_of(start[0]), theme.find_match)
    for sel in buffer.sels:
        if not sel.empty:
            for line in (sel.start[0], sel.end[0]):
                ticks.setdefault(row_of(line), theme.ruler_selection)
    thumb = scrollbar_thumb(total - 1, height, view.top, height) if total > height else None
    cells: list[Run] = []
    for row in range(height):
        in_thumb = thumb is not None and thumb[0] <= row < thumb[0] + thumb[1]
        if row in ticks:
            cells.append(("▐", Style(fg=ticks[row], bg=theme.scroll_thumb if in_thumb else theme.bg)))
        else:
            cells.append((" ", Style(bg=theme.scroll_thumb if in_thumb else theme.bg)))
    return cells


def horizontal_scrollbar(longest: int, view: View, width: int, gutter: int, ctx: PaintContext) -> list[Run]:
    """The bottom scroll bar (one row) when some line is wider than the text area."""
    theme = ctx.theme
    text_width = max(1, width - gutter - 1)
    thumb = scrollbar_thumb(max(0, longest - text_width + 1), text_width, view.left, text_width)
    blank = Style(bg=theme.bg)
    if thumb is None:
        return [(" " * width, blank)]
    start, length = thumb
    return [(" " * gutter, blank), (" " * start, blank),
            (" " * length, Style(bg=theme.scroll_thumb)),
            (" " * max(0, text_width - start - length), blank), (" ", blank)]


def longest_visual_line(buffer: Buffer) -> int:
    tab = buffer.tab_size
    return max((len(line.expandtabs(tab)) for line in buffer.lines), default=0)


# --- tab bar and status bar models ------------------------------------------------------------------------

@dataclass
class TabInfo:
    title: str
    dirty: bool = False
    path: Optional[str] = None


def build_tab_bar(tabs: list[TabInfo], active: int, width: int, theme: Theme,
                  scroll_to_active: bool = True) -> tuple[list[Run], list[tuple[int, int, str, int]]]:
    """Runs for the tab bar and hit boxes (start, end, "tab"|"close", index) for clicks."""
    cells: list[Run] = []
    hits: list[tuple[int, int, str, int]] = []
    position = 0
    spans = []
    for index, tab in enumerate(tabs):
        is_active = index == active
        bg = theme.tab_active_bg if is_active else theme.tab_inactive_bg
        fg = theme.tab_active_fg if is_active else theme.tab_inactive_fg
        label = f" {tab.title} "
        marker = "●" if tab.dirty else "×"
        marker_style = Style(fg=theme.fg if tab.dirty else fg, bg=bg)
        body = Style(fg=fg, bg=bg, italic=False, bold=False)
        sep = Style(fg=theme.border, bg=theme.tab_bar_bg)
        start = position
        cells.append((label, body))
        close_start = start + len(label)
        cells.append((marker + " ", marker_style))
        end = close_start + 2
        cells.append(("│", sep))
        hits.append((start, close_start, "tab", index))
        hits.append((close_start, end, "close", index))
        spans.append((start, end + 1))
        position = end + 1
    # scroll horizontally so the active tab is visible
    offset = 0
    if scroll_to_active and tabs and position > width:
        a_start, a_end = spans[active]
        if a_end > width:
            offset = a_end - width
    flat = []
    for text, style in cells:
        flat.extend((c, style) for c in text)
    flat = flat[offset:offset + width]
    runs: list[Run] = []
    for char, style in flat:
        if runs and runs[-1][1] == style:
            runs[-1] = (runs[-1][0] + char, style)
        else:
            runs.append((char, style))
    if len(flat) < width:
        runs.append((" " * (width - len(flat)), Style(bg=theme.tab_bar_bg)))
    hits = [(a - offset, b - offset, kind, i) for a, b, kind, i in hits if b - offset > 0 and a - offset < width]
    return runs, hits


def build_status_bar(items_left: list[tuple[str, str]], items_right: list[tuple[str, str]],
                     width: int, theme: Theme) -> tuple[list[Run], list[tuple[int, int, str]]]:
    """Status bar runs and click boxes. Items are (id, text); right items are right-aligned."""
    style = Style(fg=theme.status_fg, bg=theme.status_bg)
    left_text = "".join(f" {text} " for _id, text in items_left)
    right_text = "".join(f" {text} " for _id, text in items_right)
    gap = max(1, width - len(left_text) - len(right_text))
    text = (left_text + " " * gap + right_text)[:width].ljust(width)
    hits, position = [], 0
    for item_id, label in items_left:
        hits.append((position, position + len(label) + 2, item_id))
        position += len(label) + 2
    position = len(left_text) + gap
    for item_id, label in items_right:
        hits.append((position, position + len(label) + 2, item_id))
        position += len(label) + 2
    return [(text, style)], hits
