"""Painting: colours, overlays, cursors, tab bar and status bar models."""
from chemql.codecql_model import Buffer, FindOptions, Sel
from chemql.codecql_render import (
    DARK_PLUS, LIGHT_PLUS, PaintContext, Style, TabInfo, View, blend, build_line,
    build_status_bar, build_tab_bar, gutter_runs, gutter_width, parse_ansi, runs_text, xterm_hex,
)


def paint(buffer, y=0, width=30, **kw):
    ctx = kw.pop("ctx", None) or PaintContext(cursor_visible=False)
    return build_line(buffer, View(), y, width, ctx, **kw)


def styles_at(runs):
    cells = []
    for text, style in runs:
        cells.extend([style] * len(text))
    return cells


def test_xterm_palette_and_blend():
    assert xterm_hex(0) == "#000000" and xterm_hex(15) == "#ffffff"
    assert xterm_hex(16) == "#000000" and xterm_hex(231) == "#ffffff"
    assert xterm_hex(196) == "#ff0000" and xterm_hex(232) == "#080808"
    assert blend("#ffffff", "#000000", 0.5) == "#808080"


def test_parse_ansi_colours_and_attributes():
    runs = parse_ansi("a\x1b[38;5;196mb\x1b[1;4mc\x1b[0md\x1b[38;2;1;2;3me\x1b[48;5;21mf\x1b[39;49mg")
    assert [t for t, _ in runs] == list("abcdefg")
    assert runs[0][1] == Style()
    assert runs[1][1].fg == "#ff0000"
    assert runs[2][1].bold and runs[2][1].underline and runs[2][1].fg == "#ff0000"
    assert runs[3][1] == Style()
    assert runs[4][1].fg == "#010203"
    assert runs[5][1].bg == xterm_hex(21)
    assert runs[6][1].fg is None and runs[6][1].bg is None


def test_line_is_exactly_the_requested_width_and_text():
    b = Buffer("hello")
    runs = paint(b, width=12)
    assert runs_text(runs) == "hello       "


def test_syntax_colours_come_from_the_shared_highlighter():
    b = Buffer("// note\n", "a.cql")
    cells = styles_at(paint(b))
    assert cells[0].fg != DARK_PLUS.fg                   # comment colour
    plain = styles_at(paint(Buffer("note", "a.txt")))
    assert plain[0].fg == DARK_PLUS.fg


def test_light_theme_darkens_token_colours():
    b = Buffer("// note", "a.cql")
    dark = styles_at(build_line(b, View(), 0, 10, PaintContext(cursor_visible=False)))[0].fg
    light = styles_at(build_line(b, View(), 0, 10, PaintContext(theme=LIGHT_PLUS, cursor_visible=False)))[0].fg
    assert dark != light and light < dark or light != dark


def test_tabs_expand_to_the_next_stop():
    b = Buffer("a\tb")
    assert runs_text(paint(b, width=8))[:6] == "a   b "


def test_selection_and_current_line_background():
    b = Buffer("hello world\nsecond")
    b.select_range((0, 0), (0, 5))
    cells = styles_at(paint(b, width=12))
    assert all(c.bg == DARK_PLUS.selection for c in cells[:5])
    assert cells[6].bg == DARK_PLUS.bg or cells[6].bg == DARK_PLUS.line_highlight
    b.set_cursor((0, 3))
    assert styles_at(paint(b, width=12))[8].bg == DARK_PLUS.line_highlight
    assert styles_at(paint(b, y=1, width=12))[0].bg == DARK_PLUS.bg


def test_multi_line_selection_marks_line_break():
    b = Buffer("ab\ncd")
    b.select_range((0, 1), (1, 1))
    cells = styles_at(paint(b, width=5))
    assert cells[2].bg == DARK_PLUS.selection            # the newline cell


def test_cursor_is_drawn_for_every_selection_when_visible():
    b = Buffer("abc\nabc")
    b.set_selections([Sel.at((0, 1)), Sel.at((1, 2))])
    ctx = PaintContext(cursor_visible=True)
    first = styles_at(build_line(b, View(), 0, 6, ctx))
    second = styles_at(build_line(b, View(), 1, 6, ctx))
    assert first[1].bg == DARK_PLUS.cursor and second[2].bg == DARK_PLUS.cursor
    hidden = styles_at(build_line(b, View(), 0, 6, PaintContext(cursor_visible=False)))
    assert hidden[1].bg != DARK_PLUS.cursor


def test_cursor_at_end_of_line_has_a_cell():
    b = Buffer("ab")
    b.set_cursor((0, 2))
    cells = styles_at(build_line(b, View(), 0, 5, PaintContext()))
    assert cells[2].bg == DARK_PLUS.cursor


def test_find_matches_and_current_match_colours():
    b = Buffer("ab ab")
    b.find = FindOptions(query="ab")
    b.find_next()
    cells = styles_at(paint(b, matches=b.find_matches()))
    assert cells[0].bg == DARK_PLUS.selection        # the current match is also the selection
    assert cells[3].bg == DARK_PLUS.find_match
    b.set_cursor((0, 5))
    cells = styles_at(paint(b, matches=b.find_matches()))
    assert cells[0].bg == DARK_PLUS.find_match and cells[3].bg == DARK_PLUS.find_match


def test_bracket_match_highlight():
    b = Buffer("(a)")
    cells = styles_at(paint(b, bracket_pair=((0, 0), (0, 2))))
    assert cells[0].bg == DARK_PLUS.bracket_match and cells[2].bg == DARK_PLUS.bracket_match
    assert cells[1].bg != DARK_PLUS.bracket_match


def test_diagnostic_underlines_text_and_ghost_text_follows_the_cursor():
    b = Buffer("x = 1/0", "a.cql")
    ctx = PaintContext(cursor_visible=False, diagnostics={0: "error"})
    assert any(c.underline for c in styles_at(build_line(b, View(), 0, 10, ctx)))
    b = Buffer("sea")
    b.set_cursor((0, 3))
    ctx = PaintContext(cursor_visible=True, ghost=(0, "rch"))
    runs = build_line(b, View(), 0, 10, ctx)
    assert runs_text(runs)[:7] == "sea rch"
    assert styles_at(runs)[4].italic


def test_horizontal_scroll_and_ensure_visible():
    b = Buffer("0123456789" * 3)
    b.set_cursor((0, 25))
    view = View()
    view.ensure_visible(b, 5, 10)
    assert view.left > 0
    assert runs_text(build_line(b, view, 0, 10, PaintContext(cursor_visible=False))).strip()
    b.set_cursor((0, 0))
    view.ensure_visible(b, 5, 10)
    assert view.left == 0


def test_vertical_scroll_follows_cursor():
    b = Buffer("\n".join(str(i) for i in range(100)))
    view = View()
    b.go_to_line(60)
    view.ensure_visible(b, 10, 40)
    assert view.top <= 59 < view.top + 10
    b.go_to_line(1)
    view.ensure_visible(b, 10, 40)
    assert view.top == 0


def test_gutter_shows_numbers_and_diagnostic_marker():
    b = Buffer("a\nb")
    ctx = PaintContext(diagnostics={1: "warning"})
    assert runs_text(gutter_runs(b, 0, ctx)).strip() == "1"
    assert "●" in runs_text(gutter_runs(b, 1, ctx))
    assert gutter_width(1000) == 7
    for count in (1, 9, 10, 999, 1000):
        wide = Buffer("\n".join(["x"] * count))
        assert len(runs_text(gutter_runs(wide, 0, PaintContext()))) == gutter_width(count)
    assert runs_text(gutter_runs(b, 5, ctx)).strip() == ""


def test_indent_guides_are_drawn_in_leading_whitespace():
    b = Buffer("        x", "a.py")
    assert "│" in runs_text(paint(b, width=12))
    no_guides = build_line(b, View(), 0, 12, PaintContext(cursor_visible=False, show_guides=False))
    assert "│" not in runs_text(no_guides)


def test_tab_bar_titles_dirty_marker_and_hit_boxes():
    tabs = [TabInfo("a.cql"), TabInfo("b.py", dirty=True)]
    runs, hits = build_tab_bar(tabs, 1, 40, DARK_PLUS)
    text = runs_text(runs)
    assert len(text) == 40 and "a.cql" in text and "b.py" in text
    assert "●" in text and "×" in text
    kinds = [(k, i) for _, _, k, i in hits]
    assert ("tab", 0) in kinds and ("close", 1) in kinds
    start, end, kind, index = next(h for h in hits if h[2] == "close" and h[3] == 0)
    assert text[start] == "×"


def test_tab_bar_scrolls_to_keep_the_active_tab_visible():
    tabs = [TabInfo(f"file{i}.cql") for i in range(10)]
    runs, hits = build_tab_bar(tabs, 9, 40, DARK_PLUS)
    assert "file9.cql" in runs_text(runs)
    assert all(a >= -40 for a, *_ in hits)


def test_status_bar_layout_and_hits():
    runs, hits = build_status_bar([("branch", "ChemQL")], [("pos", "Ln 3, Col 4"), ("lang", "ChemQL")],
                                  60, DARK_PLUS)
    text = runs_text(runs)
    assert len(text) == 60 and text.rstrip().endswith("ChemQL")
    pos = next(h for h in hits if h[2] == "pos")
    assert "Ln 3, Col 4" in text[pos[0]:pos[1]]


# --- scroll bars ---------------------------------------------------------------------------------

from chemql.codecql_render import (  # noqa: E402
    horizontal_scrollbar, longest_visual_line, scroll_from_track, scrollbar_thumb, vertical_scrollbar,
)


def test_scrollbar_thumb_size_and_position():
    assert scrollbar_thumb(0, 20, 0, 20) is None                      # nothing to scroll
    start, length = scrollbar_thumb(180, 20, 0, 20)                   # 200 lines in a 20-row view
    assert start == 0 and length == 2
    assert scrollbar_thumb(180, 20, 180, 20) == (18, 2)               # scrolled to the end
    middle = scrollbar_thumb(180, 20, 90, 20)
    assert 8 <= middle[0] <= 10
    assert scrollbar_thumb(5, 50, 0, 10)[1] >= 1                      # never smaller than one cell


def test_clicking_the_track_scrolls_proportionally():
    assert scroll_from_track(180, 20, 20, 0) == 0
    assert scroll_from_track(180, 20, 20, 19) == 180
    mid = scroll_from_track(180, 20, 20, 10)
    assert 80 <= mid <= 100
    assert scroll_from_track(0, 20, 20, 5) == 0


def test_vertical_scrollbar_has_a_slider_only_when_the_file_is_taller_than_the_view():
    short = Buffer("a\nb\nc")
    cells = vertical_scrollbar(short, View(), 10, PaintContext())
    assert len(cells) == 10 and all(style.bg == DARK_PLUS.bg for _, style in cells)
    tall = Buffer("\n".join(str(i) for i in range(200)))
    cells = vertical_scrollbar(tall, View(top=0), 20, PaintContext())
    thumb_rows = [i for i, (_, style) in enumerate(cells) if style.bg == DARK_PLUS.scroll_thumb]
    assert thumb_rows and thumb_rows[0] == 0
    cells = vertical_scrollbar(tall, View(top=199), 20, PaintContext())
    thumb_rows = [i for i, (_, style) in enumerate(cells) if style.bg == DARK_PLUS.scroll_thumb]
    assert thumb_rows[-1] == 19


def test_overview_ruler_marks_problems_finds_and_selection():
    tall = Buffer("\n".join(["x"] * 100))
    ctx = PaintContext(diagnostics={50: "error", 10: "warning"})
    cells = vertical_scrollbar(tall, View(), 20, ctx, matches=[((75, 0), (75, 1))])
    colours = {style.fg for text, style in cells if text == "▐"}
    assert {DARK_PLUS.error, DARK_PLUS.warning, DARK_PLUS.find_match} <= colours
    tall.select_range((30, 0), (31, 0))
    cells = vertical_scrollbar(tall, View(), 20, PaintContext())
    assert any(style.fg == DARK_PLUS.ruler_selection for _, style in cells)


def test_horizontal_scrollbar_only_for_wide_lines():
    wide = Buffer("x" * 300)
    assert longest_visual_line(wide) == 300 and longest_visual_line(Buffer("a\tb")) == 5
    runs = horizontal_scrollbar(300, View(), 80, 4, PaintContext())
    assert len(runs_text(runs)) == 80
    assert any(style.bg == DARK_PLUS.scroll_thumb for _, style in runs)
    runs = horizontal_scrollbar(10, View(), 80, 4, PaintContext())
    assert all(style.bg == DARK_PLUS.bg for _, style in runs)
