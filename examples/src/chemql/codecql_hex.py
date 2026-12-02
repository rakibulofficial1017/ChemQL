"""A read-only hex viewer for binary files, independent of any UI toolkit.

`HexBuffer` reads a file lazily (a multi-gigabyte file opens instantly), keeps a byte
cursor and selection, searches for text or hex patterns, and describes the byte under the
cursor (the "data inspector").  `build_hex_line` / `build_hex_header` paint rows as styled
runs for the Textual widget, and `byte_at` maps a mouse position back to a byte.

Row layout (16 bytes per row)::

    Offset(h)  00 01 02 03 04 05 06 07  08 09 0A 0B 0C 0D 0E 0F   Decoded Text
    00000000   7F 45 4C 46 02 01 01 00  00 00 00 00 00 00 00 00   .ELF............
"""
from __future__ import annotations

import os
import re
import struct
from dataclasses import replace
from typing import Optional

from .codecql_render import Run, Style, Theme, scrollbar_thumb

OFFSET_DIGITS = 8
HEX_START = OFFSET_DIGITS + 2
CHUNK = 1 << 16
BYTES_PER_ROW_CHOICES = (8, 16, 32)

BINARY_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".webp", ".tif", ".tiff", ".zip", ".gz", ".tgz",
    ".bz2", ".xz", ".7z", ".rar", ".tar", ".exe", ".dll", ".so", ".dylib", ".bin", ".dat", ".o", ".a",
    ".class", ".jar", ".pyc", ".pyd", ".whl", ".pdf", ".xls", ".xlsx", ".xlsm", ".doc", ".docx", ".ppt",
    ".pptx", ".sqlite", ".db", ".mp3", ".mp4", ".wav", ".ogg", ".flac", ".avi", ".mov", ".mkv", ".ttf",
    ".otf", ".woff", ".woff2", ".iso", ".img", ".pkl", ".npy", ".npz", ".parquet", ".h5",
}


# --- deciding what is binary ---------------------------------------------------------------------

def looks_binary(sample: bytes) -> bool:
    """A NUL byte, or a large share of control bytes, marks data as binary (like git does)."""
    if not sample:
        return False
    if b"\0" in sample:
        return True
    odd = sum(1 for byte in sample if byte < 9 or 14 <= byte < 32 and byte != 27)
    return odd / len(sample) > 0.30


def is_binary_file(path: str) -> bool:
    """True for files that should open in the hex viewer by default."""
    if os.path.splitext(path)[1].casefold() in BINARY_EXTENSIONS:
        return True
    try:
        with open(path, "rb") as handle:
            return looks_binary(handle.read(8000))
    except OSError:
        return False


# --- layout --------------------------------------------------------------------------------------------

def hex_col(index: int, per_row: int = 16) -> int:
    """First column of byte `index`'s two hex digits (an extra gap follows every 8 bytes)."""
    return HEX_START + index * 3 + index // 8


def ascii_start(per_row: int = 16) -> int:
    return hex_col(per_row - 1, per_row) + 2 + 3


def row_width(per_row: int = 16) -> int:
    return ascii_start(per_row) + per_row


def byte_at(x: int, row: int, size: int, per_row: int = 16) -> Optional[int]:
    """Offset of the byte under text column `x` of row `row`, or None (offset column, gaps, past EOF)."""
    index = None
    if x >= ascii_start(per_row):
        position = x - ascii_start(per_row)
        if position < per_row:
            index = position
    elif x >= HEX_START:
        for candidate in range(per_row):
            start = hex_col(candidate, per_row)
            if start <= x < start + 3 or (candidate % 8 == 7 and x == start + 3 and candidate < per_row - 1):
                index = candidate
                break
    if index is None:
        return None
    offset = row * per_row + index
    return offset if offset < size else None


def fit_bytes_per_row(width: int, preferred: int = 16) -> int:
    """The largest supported row length (up to `preferred`) that fits in `width` columns."""
    for choice in sorted((c for c in BYTES_PER_ROW_CHOICES if c <= preferred), reverse=True):
        if row_width(choice) <= width:
            return choice
    return BYTES_PER_ROW_CHOICES[0]


# --- parsing user input ------------------------------------------------------------------------------------

def parse_find_query(text: str) -> bytes:
    """Search text -> bytes. ``0x de ad be ef`` / ``hex: DEADBEEF`` are hex; anything else is text."""
    text = text.strip()
    if not text:
        raise ValueError("Type text to find, or hex bytes after 0x")
    lowered = text.lower()
    for prefix in ("0x", "hex:", "x:"):
        if lowered.startswith(prefix):
            digits = re.sub(r"[\s,_]|0x", "", lowered[len(prefix):].replace("0x", " "))
            if not digits or len(digits) % 2 or re.search(r"[^0-9a-f]", digits):
                raise ValueError("Hex search needs an even number of hex digits, e.g. 0x DE AD BE EF")
            return bytes.fromhex(digits)
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
        text = text[1:-1]
    return text.encode("utf-8")


def parse_offset(text: str, size: int) -> int:
    """``0x1F0``, ``1F0h``, ``$1F0`` (hex) or ``496`` (decimal) -> byte offset within the file."""
    raw = text.strip().lower().replace("_", "")
    if not raw:
        raise ValueError("Type an offset such as 0x1F0 or 496")
    try:
        if raw.startswith("0x"):
            value = int(raw[2:], 16)
        elif raw.startswith("$"):
            value = int(raw[1:], 16)
        elif raw.endswith("h") and re.fullmatch(r"[0-9a-f]+h", raw):
            value = int(raw[:-1], 16)
        else:
            value = int(raw, 10)
    except ValueError:
        raise ValueError(f"{text.strip()!r} is not an offset (use 0x1F0 for hex, 496 for decimal)") from None
    if value < 0 or (size and value >= size):
        raise ValueError(f"Offset {value} (0x{value:X}) is outside the file (0 - {max(size - 1, 0)})")
    return value


# --- the buffer ------------------------------------------------------------------------------------------------

class HexBuffer:
    """Bytes of a file (or of an in-memory `data`), with a cursor, selection and search."""

    def __init__(self, path: Optional[str] = None, data: Optional[bytes] = None, per_row: int = 16):
        if path is None and data is None:
            raise ValueError("HexBuffer needs a path or data")
        self.path = path
        self._data = data
        self._cache: tuple[int, bytes] = (-1, b"")
        self.size = len(data) if data is not None else os.path.getsize(path)
        self.per_row = per_row
        self.cursor = 0
        self.anchor = 0
        self.top = 0
        self.last_query: Optional[bytes] = None
        self.query_text = ""

    # --- reading ---------------------------------------------------------------------------------
    def read(self, offset: int, length: int) -> bytes:
        """Up to `length` bytes starting at `offset` (fewer at the end of the file)."""
        offset = max(0, offset)
        length = max(0, min(length, self.size - offset))
        if length == 0:
            return b""
        if self._data is not None:
            return self._data[offset:offset + length]
        out = bytearray()
        while length > 0:
            block = offset // CHUNK * CHUNK
            if self._cache[0] != block:
                with open(self.path, "rb") as handle:
                    handle.seek(block)
                    self._cache = (block, handle.read(CHUNK))
            chunk = self._cache[1]
            piece = chunk[offset - block:offset - block + length]
            if not piece:
                break
            out += piece
            offset += len(piece)
            length -= len(piece)
        return bytes(out)

    def reload(self) -> None:
        """Pick up changes made to the file on disk."""
        if self.path:
            self.size = os.path.getsize(self.path)
            self._cache = (-1, b"")
            self.cursor = min(self.cursor, max(self.size - 1, 0))
            self.anchor = min(self.anchor, max(self.size - 1, 0))

    @property
    def rows(self) -> int:
        return max(1, -(-self.size // self.per_row))

    def row_bytes(self, row: int) -> bytes:
        return self.read(row * self.per_row, self.per_row)

    # --- cursor and selection --------------------------------------------------------------------------
    @property
    def last(self) -> int:
        return max(self.size - 1, 0)

    def set_cursor(self, offset: int, extend: bool = False) -> None:
        offset = min(max(offset, 0), self.last)
        self.cursor = offset
        if not extend:
            self.anchor = offset

    def select_range(self, start: int, end_inclusive: int) -> None:
        self.anchor = min(max(start, 0), self.last)
        self.cursor = min(max(end_inclusive, 0), self.last)

    def move(self, kind: str, select: bool = False, page_rows: int = 16) -> None:
        """left, right, up, down, pageup, pagedown, home, end (of the row), top, bottom."""
        row, column = divmod(self.cursor, self.per_row)
        target = {
            "left": self.cursor - 1, "right": self.cursor + 1,
            "up": self.cursor - self.per_row, "down": self.cursor + self.per_row,
            "pageup": self.cursor - page_rows * self.per_row,
            "pagedown": self.cursor + page_rows * self.per_row,
            "home": row * self.per_row, "end": row * self.per_row + self.per_row - 1,
            "top": 0, "bottom": self.last,
        }[kind]
        if kind in ("down", "pagedown") and target > self.last:
            target = self.last
        self.set_cursor(target, extend=select)

    def select_all(self) -> None:
        self.anchor, self.cursor = 0, self.last

    def has_selection(self) -> bool:
        return self.size > 0 and self.anchor != self.cursor

    def selection(self) -> tuple[int, int]:
        """(first, last) byte offsets selected, both included; one byte when nothing is selected."""
        return min(self.anchor, self.cursor), max(self.anchor, self.cursor)

    def selected_bytes(self, limit: int = 1 << 22) -> bytes:
        first, last = self.selection()
        return self.read(first, min(last - first + 1, limit)) if self.size else b""

    def copy_hex(self) -> str:
        return " ".join(f"{byte:02X}" for byte in self.selected_bytes())

    def copy_text(self) -> str:
        return "".join(chr(byte) if 32 <= byte < 127 else "." for byte in self.selected_bytes())

    def set_per_row(self, per_row: int) -> None:
        """Change the row length, keeping the cursor's row in view."""
        if per_row in BYTES_PER_ROW_CHOICES and per_row != self.per_row:
            self.per_row = per_row
            self.top = min(self.top, max(self.rows - 1, 0))

    def ensure_visible(self, visible_rows: int) -> None:
        row = self.cursor // self.per_row
        visible_rows = max(1, visible_rows)
        if row < self.top:
            self.top = row
        elif row >= self.top + visible_rows:
            self.top = row - visible_rows + 1
        self.top = max(0, min(self.top, max(self.rows - visible_rows, 0)))

    def scroll(self, rows: int, visible_rows: int) -> None:
        self.top = max(0, min(self.top + rows, max(self.rows - visible_rows, 0)))

    # --- search ----------------------------------------------------------------------------------------------
    def _scan_forward(self, pattern: bytes, begin: int, end: int) -> Optional[int]:
        """First occurrence lying entirely inside [begin, end), read a chunk at a time."""
        n = len(pattern)
        position = begin
        while end - position >= n:
            block = self.read(position, min(CHUNK + n - 1, end - position))
            hit = block.find(pattern)
            if hit != -1:
                return position + hit
            position += CHUNK
        return None

    def _scan_backward(self, pattern: bytes, begin: int, end: int) -> Optional[int]:
        """Last occurrence lying entirely inside [begin, end)."""
        n = len(pattern)
        stop = end
        while stop - begin >= n:
            low = max(begin, stop - CHUNK - (n - 1))
            hit = self.read(low, stop - low).rfind(pattern)
            if hit != -1:
                return low + hit
            if low == begin:
                break
            stop = low + n - 1
        return None

    def find(self, pattern: bytes, start: int = 0, backward: bool = False, wrap: bool = True) -> Optional[int]:
        """Offset of the next occurrence beginning at/after `start` (or the previous one
        beginning before `start`), wrapping around the file when `wrap` is set."""
        n = len(pattern)
        if not pattern or self.size < n:
            return None
        start = min(max(start, 0), self.size)
        if not backward:
            hit = self._scan_forward(pattern, start, self.size)
            if hit is None and wrap:
                hit = self._scan_forward(pattern, 0, min(self.size, start + n - 1))
            return hit
        hit = self._scan_backward(pattern, 0, min(self.size, start + n - 1))
        if hit is None and wrap:
            hit = self._scan_backward(pattern, start, self.size)
        return hit

    def find_next(self, backward: bool = False) -> Optional[int]:
        """Select the next (previous) match of the last query; None when there is none."""
        if not self.last_query:
            return None
        first, _last = self.selection()
        if backward:
            start = first
        else:
            start = first + 1 if self.has_selection() else self.cursor
        hit = self.find(self.last_query, start, backward=backward)
        if hit is None:
            return None
        self.select_range(hit, hit + len(self.last_query) - 1)
        if len(self.last_query) == 1:
            self.anchor = self.cursor = hit
        return hit

    # --- the data inspector ---------------------------------------------------------------------------------------
    def inspector(self, offset: Optional[int] = None) -> list[tuple[str, str]]:
        """Interpretations of the bytes at `offset` as numbers (little endian unless noted)."""
        offset = self.cursor if offset is None else offset
        data = self.read(offset, 8)
        if not data:
            return []
        out = [("u8", str(data[0])), ("i8", str(struct.unpack("b", data[:1])[0])),
               ("bin", f"{data[0]:08b}")]
        if len(data) >= 2:
            out += [("u16", str(struct.unpack("<H", data[:2])[0])), ("i16", str(struct.unpack("<h", data[:2])[0])),
                    ("u16be", str(struct.unpack(">H", data[:2])[0]))]
        if len(data) >= 4:
            out += [("u32", str(struct.unpack("<I", data[:4])[0])), ("i32", str(struct.unpack("<i", data[:4])[0])),
                    ("u32be", str(struct.unpack(">I", data[:4])[0])), ("f32", f"{struct.unpack('<f', data[:4])[0]:.6g}")]
        if len(data) >= 8:
            out += [("u64", str(struct.unpack("<Q", data[:8])[0])), ("f64", f"{struct.unpack('<d', data[:8])[0]:.10g}")]
        return out

    def describe(self) -> str:
        """One line for the status bar."""
        items = dict(self.inspector())
        if not items:
            return "empty file"
        parts = [f"u8 {items['u8']}", f"i8 {items['i8']}"]
        for key in ("u16", "u32"):
            if key in items:
                parts.append(f"{key} {items[key]}")
        return "  ".join(parts)


# --- painting ----------------------------------------------------------------------------------------------------------

def _byte_style(byte: int, theme: Theme) -> Style:
    if byte == 0:
        return Style(fg=theme.gutter_fg, dim=True)
    if 32 <= byte < 127:
        return Style(fg=theme.fg)
    if byte in (9, 10, 13):
        return Style(fg="#d7ba7d" if theme.dark else "#795e26")
    if byte >= 128:
        return Style(fg="#9cdcfe" if theme.dark else "#0451a5")
    return Style(fg="#ce9178" if theme.dark else "#a31515")


def build_hex_header(width: int, per_row: int, theme: Theme) -> list[Run]:
    cells = [" "] * max(width, row_width(per_row))
    for index, char in enumerate("Offset(h)"):
        cells[index] = char
    for index in range(per_row):
        start = hex_col(index, per_row)
        cells[start:start + 2] = list(f"{index:02X}")
    for index, char in enumerate("Decoded Text"):
        position = ascii_start(per_row) + index
        if position < len(cells):
            cells[position] = char
    return [("".join(cells)[:width].ljust(width), Style(fg=theme.gutter_fg, bg=theme.bg, bold=True))]


def build_hex_line(buffer: HexBuffer, row: int, width: int, theme: Theme, focused: bool = True,
                   cursor_visible: bool = True) -> list[Run]:
    """Styled runs for one row (offset | hex bytes | decoded text), exactly `width` cells wide."""
    per_row = buffer.per_row
    total = max(width, row_width(per_row))
    base = Style(fg=theme.fg, bg=theme.bg)
    if row * per_row >= buffer.size and not (row == 0 and buffer.size == 0):
        return [(" " * width, base)]
    data = buffer.row_bytes(row)
    cursor_row = buffer.cursor // per_row
    row_bg = theme.line_highlight if (row == cursor_row and focused) else theme.bg
    line_base = replace(base, bg=row_bg)
    cells: list[str] = [" "] * total
    styles: list[Style] = [line_base] * total

    def put(column: int, text: str, style: Style) -> None:
        for offset, char in enumerate(text):
            if column + offset < total:
                cells[column + offset] = char
                styles[column + offset] = style

    put(0, f"{row * per_row:0{OFFSET_DIGITS}X}", Style(fg=theme.gutter_active_fg if row == cursor_row else theme.gutter_fg,
                                                         bg=row_bg))
    first, last = buffer.selection()
    selected = buffer.has_selection()
    selection_bg = theme.selection if focused else theme.selection_inactive
    for index, byte in enumerate(data):
        offset = row * per_row + index
        style = replace(_byte_style(byte, theme), bg=row_bg)
        in_selection = selected and first <= offset <= last
        is_cursor = offset == buffer.cursor
        if in_selection:
            style = replace(style, bg=selection_bg)
        hex_style, ascii_style = style, style
        if is_cursor and focused and cursor_visible:
            hex_style = replace(style, fg=theme.bg, bg=theme.cursor)
            ascii_style = hex_style
        elif is_cursor and not in_selection:
            hex_style = replace(style, bg=theme.find_match)
            ascii_style = hex_style
        column = hex_col(index, per_row)
        put(column, f"{byte:02X}", hex_style)
        if in_selection and index + 1 < len(data) and offset + 1 <= last:        # continuous bar
            gap = column + 2
            styles[gap] = replace(styles[gap], bg=selection_bg)
            if index % 8 == 7:
                styles[gap + 1] = replace(styles[gap + 1], bg=selection_bg)
        put(ascii_start(per_row) + index, chr(byte) if 32 <= byte < 127 else "·", ascii_style)
    runs: list[Run] = []
    for char, style in list(zip(cells, styles))[:width]:
        if runs and runs[-1][1] == style:
            runs[-1] = (runs[-1][0] + char, style)
        else:
            runs.append((char, style))
    return runs


def nearest_byte(x: int, row: int, size: int, per_row: int = 16) -> int:
    """Like `byte_at`, but always returns a byte: used while dragging past the edges."""
    if size <= 0:
        return 0
    if x >= ascii_start(per_row):
        index = min(x - ascii_start(per_row), per_row - 1)
    else:
        index = 0
        for candidate in range(per_row):
            if x >= hex_col(candidate, per_row):
                index = candidate
    return min(max(row, 0) * per_row + max(index, 0), size - 1)


def hex_scrollbar(buffer: HexBuffer, rows: int, theme: Theme) -> list[Run]:
    """One cell per visible row: the slider, plus a tick at the cursor's row."""
    thumb = scrollbar_thumb(max(0, buffer.rows - rows), rows, buffer.top, rows)
    cursor_row = None
    if buffer.rows > rows:
        cursor_row = min(rows - 1, int((buffer.cursor // buffer.per_row) * rows / buffer.rows))
    cells: list[Run] = []
    for row in range(rows):
        in_thumb = thumb is not None and thumb[0] <= row < thumb[0] + thumb[1]
        bg = theme.scroll_thumb if in_thumb else theme.bg
        cells.append(("▐", Style(fg=theme.ruler_selection, bg=bg)) if row == cursor_row else (" ", Style(bg=bg)))
    return cells
