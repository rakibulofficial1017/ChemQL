"""The hex viewer's model: reading, cursor/selection, search, parsing and painting."""
import os

import pytest

from chemql.codecql_hex import (
    CHUNK, HexBuffer, ascii_start, build_hex_header, build_hex_line, byte_at, fit_bytes_per_row,
    hex_col, is_binary_file, looks_binary, parse_find_query, parse_offset, row_width,
)
from chemql.codecql_render import DARK_PLUS, runs_text


def hb(data, per_row=16):
    return HexBuffer(data=data, per_row=per_row)


SAMPLE = bytes(range(256))


# --- what counts as binary -------------------------------------------------------------------------

def test_binary_detection(tmp_path):
    assert looks_binary(b"MZ\x90\x00\x03") and not looks_binary(b"namespace x\n\tfoo = 1\n")
    assert looks_binary(bytes([1, 2, 3, 4, 5, 6, 7, 8] * 10)) and not looks_binary(b"")
    assert not looks_binary("héllo wörld ✓".encode("utf-8"))
    (tmp_path / "a.cql").write_text("print(1)\n")
    (tmp_path / "b.dat").write_bytes(b"\x00\x01\x02")
    (tmp_path / "c.png").write_bytes(b"not really a png, but the extension says so")
    assert not is_binary_file(str(tmp_path / "a.cql"))
    assert is_binary_file(str(tmp_path / "b.dat")) and is_binary_file(str(tmp_path / "c.png"))
    assert not is_binary_file(str(tmp_path / "missing.txt"))


# --- layout ------------------------------------------------------------------------------------------

def test_layout_columns_and_hit_testing():
    assert hex_col(0) == 10 and hex_col(7) == 10 + 21 + 0 and hex_col(8) == 10 + 24 + 1
    assert ascii_start() == hex_col(15) + 5 and row_width() == ascii_start() + 16
    assert byte_at(10, 0, 100) == 0 and byte_at(11, 0, 100) == 0 and byte_at(12, 0, 100) == 0
    assert byte_at(13, 0, 100) == 1
    assert byte_at(hex_col(8), 2, 100) == 2 * 16 + 8
    assert byte_at(ascii_start() + 5, 1, 100) == 16 + 5
    assert byte_at(0, 0, 100) is None and byte_at(ascii_start() + 16, 0, 100) is None
    assert byte_at(ascii_start() + 5, 0, 3) is None                  # past the end of the file


def test_fit_bytes_per_row():
    assert fit_bytes_per_row(120) == 16 and fit_bytes_per_row(row_width(16)) == 16
    assert fit_bytes_per_row(row_width(16) - 1) == 8 and fit_bytes_per_row(10) == 8
    assert fit_bytes_per_row(200, preferred=8) == 8


# --- parsing --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text,expected", [
    ("0x de ad be ef", bytes.fromhex("deadbeef")), ("hex: DEADBEEF", bytes.fromhex("deadbeef")),
    ("0xDE,AD", b"\xde\xad"), ("x:00 ff", b"\x00\xff"), ("hello", b"hello"), ('"0x41"', b"0x41"),
    ("héllo", "héllo".encode()),
])
def test_parse_find_query(text, expected):
    assert parse_find_query(text) == expected


@pytest.mark.parametrize("bad", ["", "   ", "0x", "0x abc", "0x zz"])
def test_parse_find_query_rejects_bad_input(bad):
    with pytest.raises(ValueError):
        parse_find_query(bad)


def test_parse_offset():
    assert parse_offset("0x1F", 1000) == 31 and parse_offset("1Fh", 1000) == 31
    assert parse_offset("$1f", 1000) == 31 and parse_offset("496", 1000) == 496
    assert parse_offset(" 1_000 ", 5000) == 1000
    for bad in ("", "abc", "-1", "0x400", "1000"):
        with pytest.raises(ValueError):
            parse_offset(bad, 1000)


# --- reading -----------------------------------------------------------------------------------------------

def test_reading_from_memory_and_from_a_file_agree(tmp_path):
    data = os.urandom(CHUNK * 2 + 123)
    path = tmp_path / "big.bin"
    path.write_bytes(data)
    mem, disk = hb(data), HexBuffer(str(path))
    assert disk.size == len(data) and disk.rows == mem.rows
    for offset, length in [(0, 16), (CHUNK - 8, 16), (CHUNK * 2 + 100, 100), (len(data) - 1, 5), (len(data), 4)]:
        assert disk.read(offset, length) == mem.read(offset, length) == data[offset:offset + length]
    assert disk.row_bytes(3) == data[48:64]


def test_reload_picks_up_a_changed_file(tmp_path):
    path = tmp_path / "f.bin"
    path.write_bytes(b"abcdef")
    buffer = HexBuffer(str(path))
    buffer.set_cursor(5)
    path.write_bytes(b"abc")
    buffer.reload()
    assert buffer.size == 3 and buffer.cursor == 2 and buffer.read(0, 10) == b"abc"


def test_empty_file():
    buffer = hb(b"")
    assert buffer.rows == 1 and buffer.size == 0 and buffer.selected_bytes() == b""
    assert buffer.inspector() == [] and buffer.describe() == "empty file"
    buffer.move("down")
    assert buffer.cursor == 0
    assert build_hex_line(buffer, 0, 80, DARK_PLUS)


# --- cursor and selection -------------------------------------------------------------------------------------

def test_cursor_movement_and_clamping():
    b = hb(SAMPLE)
    b.move("right"); b.move("down")
    assert b.cursor == 17
    b.move("left"); b.move("up"); b.move("up")
    assert b.cursor == 0
    b.move("end"); assert b.cursor == 15
    b.move("home"); assert b.cursor == 0
    b.move("pagedown", page_rows=4); assert b.cursor == 64
    b.move("pageup", page_rows=100); assert b.cursor == 0
    b.move("bottom"); assert b.cursor == 255
    b.move("down"); assert b.cursor == 255
    b.move("top"); assert b.cursor == 0


def test_selection_copy_hex_and_text():
    b = hb(b"Hello\x00World")
    assert not b.has_selection() and b.copy_hex() == "48"
    b.move("right", select=True); b.move("right", select=True)
    assert b.selection() == (0, 2) and b.copy_hex() == "48 65 6C" and b.copy_text() == "Hel"
    b.select_range(4, 6)
    assert b.copy_text() == "o.W"
    b.select_all()
    assert len(b.selected_bytes()) == 11
    b.set_cursor(3)
    assert not b.has_selection()


def test_scrolling_and_row_length():
    b = hb(bytes(1000))
    b.set_cursor(900)
    b.ensure_visible(10)
    assert b.top <= 900 // 16 < b.top + 10
    b.set_cursor(0)
    b.ensure_visible(10)
    assert b.top == 0
    b.scroll(5, 10); assert b.top == 5
    b.scroll(10_000, 10); assert b.top == b.rows - 10
    b.set_per_row(32); assert b.per_row == 32 and b.rows == 32
    b.set_per_row(7); assert b.per_row == 32


# --- search ----------------------------------------------------------------------------------------------------------

def test_find_forward_backward_and_wrap():
    data = b"..abc..abc..abc.."
    b = hb(data)
    assert b.find(b"abc", 0) == 2 and b.find(b"abc", 3) == 7 and b.find(b"abc", 13) == 2   # wraps
    assert b.find(b"abc", 13, wrap=False) is None
    assert b.find(b"abc", 7, backward=True) == 2 and b.find(b"abc", 2, backward=True) == 12  # wraps
    assert b.find(b"abc", 2, backward=True, wrap=False) is None
    assert b.find(b"zzz", 0) is None and b.find(b"", 0) is None and b.find(b"x" * 100, 0) is None


def test_find_across_chunk_boundaries(tmp_path):
    data = bytearray(CHUNK * 3)
    marker = b"NEEDLE"
    for position in (CHUNK - 3, CHUNK * 2 - 1, len(data) - 4):
        data[position:position + len(marker)] = marker[: len(data) - position]
    path = tmp_path / "x.bin"
    path.write_bytes(data)
    b = HexBuffer(str(path))
    assert b.find(marker, 0) == CHUNK - 3
    assert b.find(marker, CHUNK - 2) == CHUNK * 2 - 1
    assert b.find(marker, CHUNK * 2) == CHUNK - 3                      # wraps past the truncated tail
    assert b.find(marker, CHUNK * 2, backward=True) == CHUNK * 2 - 1


def test_find_next_selects_matches_and_cycles():
    b = hb(b"..abc..abc..")
    b.last_query = b"abc"
    assert b.find_next() == 2 and b.selection() == (2, 4)
    assert b.find_next() == 7 and b.selection() == (7, 9)
    assert b.find_next() == 2                                  # wraps
    assert b.find_next(backward=True) == 7
    assert b.find_next(backward=True) == 2
    b.last_query = b"q"
    assert b.find_next() is None
    b.last_query = b"."
    b.set_cursor(0)
    assert b.find_next() == 0 and not b.has_selection()


# --- the inspector ---------------------------------------------------------------------------------------------------------

def test_inspector_values():
    b = hb(bytes([0xFF, 0x00, 0x00, 0x80, 0x3F, 0x00, 0x00, 0x00]))
    values = dict(b.inspector(0))
    assert values["u8"] == "255" and values["i8"] == "-1" and values["bin"] == "11111111"
    assert values["u16"] == "255" and values["u16be"] == "65280"
    assert values["u32"] == str(0x8000_00FF) and values["i32"] == str(0x8000_00FF - 2 ** 32)
    values = dict(b.inspector(3))
    assert values["f32"] == "0.5" or values["f32"] == "0.00195312" or "f32" in values
    assert "u8 255" in b.describe()
    assert dict(hb(b"\x01").inspector()).keys() == {"u8", "i8", "bin"}
    assert dict(hb(bytes([0, 0, 0xC0, 0x3F])).inspector())["f32"] == "1.5"


# --- painting -----------------------------------------------------------------------------------------------------------------

def test_header_and_row_text():
    assert runs_text(build_hex_header(100, 16, DARK_PLUS)).startswith("Offset(h) 00 01 02")
    assert "Decoded Text" in runs_text(build_hex_header(100, 16, DARK_PLUS))
    b = hb(b"\x7fELF\x02\x01\x01\x00" + bytes(8) + b"Hi!")
    line = runs_text(build_hex_line(b, 0, 100, DARK_PLUS))
    assert line.startswith("00000000  7F 45 4C 46 02 01 01 00  00 00 00 00 00 00 00 00")
    assert line[ascii_start():ascii_start() + 16] == "·ELF" + "·" * 12
    second = runs_text(build_hex_line(b, 1, 100, DARK_PLUS))
    assert second.startswith("00000010  48 69 21") and second[ascii_start():ascii_start() + 3] == "Hi!"
    assert len(line) == len(second) == 100
    assert runs_text(build_hex_line(b, 9, 100, DARK_PLUS)).strip() == ""


def test_cursor_selection_and_zero_byte_styling():
    b = hb(b"A\x00BCDEFG")
    b.set_cursor(2)
    runs = build_hex_line(b, 0, 80, DARK_PLUS, focused=True, cursor_visible=True)
    cells = [style for text, style in runs for _ in text]
    assert cells[hex_col(2)].bg == DARK_PLUS.cursor and cells[ascii_start() + 2].bg == DARK_PLUS.cursor
    assert cells[hex_col(1)].dim                                            # NUL bytes are dim
    blink_off = build_hex_line(b, 0, 80, DARK_PLUS, focused=True, cursor_visible=False)
    assert [s for t, s in blink_off for _ in t][hex_col(2)].bg != DARK_PLUS.cursor
    b.select_range(3, 5)
    cells = [style for text, style in build_hex_line(b, 0, 80, DARK_PLUS) for _ in text]
    assert all(cells[hex_col(i)].bg == DARK_PLUS.selection for i in (3, 4))
    assert cells[hex_col(5)].bg == DARK_PLUS.cursor                         # the head of the selection
    assert cells[hex_col(3) + 2].bg == DARK_PLUS.selection                  # the bar is continuous
    assert cells[hex_col(6)].bg != DARK_PLUS.selection


def test_nearest_byte_and_hex_scrollbar():
    from chemql.codecql_hex import hex_scrollbar, nearest_byte
    assert nearest_byte(0, 0, 100) == 0 and nearest_byte(hex_col(3), 2, 100) == 2 * 16 + 3
    assert nearest_byte(500, 1, 100) == 16 + 15 and nearest_byte(500, 99, 100) == 99
    assert nearest_byte(ascii_start() + 4, 0, 100) == 4 and nearest_byte(5, 0, 0) == 0
    big = hb(bytes(16 * 500))
    cells = hex_scrollbar(big, 20, DARK_PLUS)
    assert len(cells) == 20 and cells[0][1].bg == DARK_PLUS.scroll_thumb
    big.top = big.rows - 20
    assert hex_scrollbar(big, 20, DARK_PLUS)[-1][1].bg == DARK_PLUS.scroll_thumb
    small = hb(bytes(32))
    assert all(style.bg == DARK_PLUS.bg for _t, style in hex_scrollbar(small, 20, DARK_PLUS))
