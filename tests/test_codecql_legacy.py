import io
import re

from chemql import codecql_legacy as codecql


def test_codecql_launches_editor_for_requested_file(monkeypatch):
    launched = {}

    class FakeEditor:
        def __init__(self, filename):
            launched["filename"] = filename

        def run(self):
            launched["ran"] = True

    monkeypatch.setattr(codecql, "Editor", FakeEditor)

    codecql.main(["script.cql"])

    assert launched == {"filename": "script.cql", "ran": True}


def test_codecql_uses_packaged_color_categories():
    assert codecql.HIGHLIGHT_STYLES["command"]
    assert codecql.UI_STYLES["status_background"]


def test_namespace_is_highlighted_and_auto_indented():
    editor = codecql.Editor(None)
    editor.lines = ["namespace chemistry"]
    editor.cursor_x = len(editor.lines[0])

    editor._insert_newline()

    assert editor.lines == ["namespace chemistry", "\t"]
    assert codecql._token_style("identifier", "namespace") == codecql.HIGHLIGHT_STYLES["keyword"]
    assert codecql._token_style("identifier", "endnamespace") == codecql.HIGHLIGHT_STYLES["keyword"]


def test_parameterized_function_headers_auto_indent_and_highlight_arguments():
    editor = codecql.Editor(None)
    editor.lines = ["func greet{name, age=10}"]
    editor.cursor_x = len(editor.lines[0])

    editor._insert_newline()

    assert editor.lines == ["func greet{name, age=10}", "\t"]
    assert codecql._token_style("identifier", "arguments", filename="script.cql")
    assert codecql._token_style("identifier", "kwarguments", filename="script.cql")


def test_endnamespace_newline_dedents():
    editor = codecql.Editor(None)
    editor.lines = ["\tendnamespace"]
    editor.cursor_x = len(editor.lines[0])

    editor._insert_newline()

    assert editor.lines == ["\tendnamespace", ""]


def test_ctrl_arrow_moves_by_word_and_shift_arrow_selects():
    editor = codecql.Editor(None)
    editor.lines = ["one two"]

    editor.handle_key("ctrl+arrow_right")
    assert (editor.cursor_x, editor.cursor_y) == (4, 0)

    editor.handle_key("shift+arrow_right")
    assert editor._selected_text() == "t"
    assert f"{codecql.SELECTION_BG}t" in editor._highlight_line(editor.lines[0], 0)


def test_terminal_arrow_modifiers_are_decoded():
    assert codecql._decode_escape_sequence(b"[1;5D") == "ctrl+arrow_left"
    assert codecql._decode_escape_sequence(b"[1;2C") == "shift+arrow_right"
    assert codecql._decode_escape_sequence(b"[1;3A") == "alt+arrow_up"
    assert codecql._decode_escape_sequence(b"[1;6B") == "ctrl+shift+arrow_down"


def test_ctrl_up_down_scroll_viewport_without_edge_trigger(monkeypatch):
    editor = codecql.Editor(None)
    editor.lines = [f"line {index}" for index in range(30)]
    editor.scroll_y = 10
    editor.cursor_y = 13
    editor.cursor_x = 2
    monkeypatch.setattr(codecql.os, "get_terminal_size", lambda: (80, 10))

    editor.handle_key("ctrl+arrow_up")
    assert editor.scroll_y == 9
    assert editor.cursor_y == 12
    assert editor.cursor_y - editor.scroll_y == 3

    editor.handle_key("ctrl+arrow_down")
    assert editor.scroll_y == 10
    assert editor.cursor_y == 13
    assert editor.cursor_y - editor.scroll_y == 3


def test_ctrl_scroll_clamps_at_document_ends(monkeypatch):
    editor = codecql.Editor(None)
    editor.lines = [f"line {index}" for index in range(30)]
    monkeypatch.setattr(codecql.os, "get_terminal_size", lambda: (80, 10))
    editor.scroll_y = 0
    editor.cursor_y = 0

    editor.handle_key("ctrl+arrow_up")
    assert editor.scroll_y == editor.cursor_y == 0

    editor.scroll_y = 22
    editor.cursor_y = 25
    editor.handle_key("ctrl+arrow_down")
    assert editor.scroll_y == 22
    assert editor.cursor_y == 25


def test_backspace_variants_have_distinct_delete_behavior():
    editor = codecql.Editor(None)
    editor.lines = ["one two"]
    editor.cursor_x = len(editor.lines[0])

    editor.handle_key("backspace")
    assert editor.lines == ["one tw"]

    editor.lines = ["one two"]
    editor.cursor_x = len(editor.lines[0])
    editor.handle_key("ctrl+backspace")
    assert editor.lines == ["one "]

    editor.lines = ["one two"]
    editor.cursor_x = len(editor.lines[0])
    editor.handle_key("alt+backspace")
    assert editor.lines == ["one "]

    editor.lines = ["one two"]
    editor.cursor_x = 4
    editor.handle_key("super+backspace")
    assert editor.lines == ["two"]

    editor.lines = ["one two"]
    editor.cursor_x = 0
    editor.handle_key("ctrl+delete")

    assert editor.lines == ["two"]
    assert editor.cursor_x == 0

    editor.handle_key("ctrl+backspace")

    assert editor.lines == ["two"]


def test_ctrl_delete_terminal_sequences_are_decoded():
    assert codecql._decode_escape_sequence(b"[3;5~") == "ctrl+delete"
    assert codecql._decode_escape_sequence(b"[27;5;127~") == "ctrl+backspace"
    assert codecql._decode_escape_sequence(b"[127;5u") == "ctrl+backspace"
    assert codecql._decode_escape_sequence(b"[127;9u") == "super+backspace"


def test_backspace_byte_uses_terminal_erase_setting():
    assert codecql._decode_backspace_byte(b"\x08", b"\x08") == "backspace"
    assert codecql._decode_backspace_byte(b"\x7f", b"\x08") == "ctrl+backspace"
    assert codecql._decode_backspace_byte(b"\x08", b"\x7f") == "ctrl+backspace"
    assert codecql._decode_backspace_byte(b"\x7f", b"\x7f") == "backspace"


def test_search_query_flags_select_regex_case_and_whole_word():
    assert [match.group() for match in codecql._parse_search_query("foo").finditer("FOO foo")] == [
        "FOO", "foo",
    ]
    assert [match.group() for match in codecql._parse_search_query("ri:foo.").finditer("FOO! foo.")] == [
        "FOO!", "foo.",
    ]
    assert [match.group() for match in codecql._parse_search_query("lwi:cat").finditer("cat scatter CAT")] == [
        "cat", "CAT",
    ]
    assert not list(codecql._parse_search_query("l:foo").finditer("FOO"))


def test_search_prompt_live_highlights_and_cycles_matches():
    editor = codecql.Editor(None)
    editor.lines = ["foo FOO", "food"]

    editor.handle_key("\x06")
    assert editor.search_active
    for char in "foo":
        editor.handle_key(char)

    assert editor.search_matches == [(0, 3), (4, 7), (8, 11)]
    assert "\x1b[43m" in editor._highlight_line(editor.lines[0], 0)
    editor.handle_key("\n")
    assert (editor.cursor_x, editor.cursor_y) == (0, 0)
    editor.handle_key("\n")
    assert (editor.cursor_x, editor.cursor_y) == (4, 0)
    editor.handle_key("\x1b")
    assert not editor.search_active
    assert editor.search_matches == []
    assert editor.current_search_match is None
    assert "\x1b[43m" not in editor._highlight_line(editor.lines[0], 0)


def test_invalid_search_regex_is_reported():
    editor = codecql.Editor(None)
    editor.handle_key("\x06")
    for char in "r:[":
        editor.handle_key(char)

    assert editor.search_error
    assert editor.search_matches == []
    assert editor._select_search_match() is None
    assert editor.message.startswith("Search error:")


def test_copy_paste_and_bracketed_multiline_paste(monkeypatch):
    editor = codecql.Editor(None)
    editor.lines = ["one two"]
    copied = []
    monkeypatch.setattr(codecql, "_write_system_clipboard", lambda text: copied.append(text) or True)
    editor.cursor_x = 0
    editor.handle_key("shift+arrow_right")
    editor.handle_key("shift+arrow_right")
    editor.handle_key("\x03")
    assert copied == ["on"]
    assert editor.message == "Copied selection"
    editor.handle_key("arrow_end")
    editor.handle_key("\x16")
    assert editor.lines == ["one twoon"]

    editor.handle_key("paste:first\r\nsecond")
    assert editor.lines == ["one twoonfirst", "second"]


def test_ctrl_t_opens_split_terminal_without_changing_editor_buffer(monkeypatch):
    editor = codecql.Editor(None)
    editor.lines = ["unsaved editor text"]
    editor.cursor_x = 8
    launched = []
    monkeypatch.setattr(editor, "_run_split_terminal", lambda: launched.append(True))

    editor.handle_key("\x14")

    assert launched == [True]
    assert editor.lines == ["unsaved editor text"]
    assert editor.cursor_x == 8


def test_editor_draw_does_not_scroll_or_duplicate_footer(monkeypatch):
    editor = codecql.Editor(None)
    editor.lines = ["first line", "second line"]
    editor.message = ""
    output = io.StringIO()
    monkeypatch.setattr(codecql.os, "get_terminal_size", lambda: (120, 12))
    monkeypatch.setattr(codecql.sys, "stdout", output)

    editor.draw_screen()

    rendered = output.getvalue()
    screen = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", rendered)
    assert screen.startswith("1 first line")
    assert screen.count("Ctrl+S Save") == 1
    assert screen.count("\r\n") == 11
    assert rendered.endswith("\x1b[1;3H")


def test_editor_draw_reserves_rows_above_terminal_pane(monkeypatch):
    editor = codecql.Editor(None)
    editor.lines = ["first line", "second line"]
    editor.message = ""
    output = io.StringIO()
    monkeypatch.setattr(codecql.os, "get_terminal_size", lambda: (120, 12))
    monkeypatch.setattr(codecql.sys, "stdout", output)

    editor.draw_screen(terminal_height=4)

    rendered = output.getvalue()
    screen = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", rendered)
    assert screen.startswith("1 first line")
    assert "Ctrl+T Terminal" in screen
    assert screen.count("\r\n") == 7
    assert rendered.endswith("\x1b[1;3H")


# --- Regression tests for the Windows / macOS / selection-rendering bugs ---

def test_build_run_command_keeps_windows_paths_intact():
    """A Windows path must survive as one argv element with no stray quote
    characters. Previously it was quoted with shlex.quote (always POSIX
    style) and then shlex.split(..., posix=False) never stripped those
    quotes back off, so they ended up literally inside the path and the
    file could never be opened."""
    from chemql import codecql_gui_core as core

    path = r"C:\Users\User\AppData\Local\Temp\tmpzek0wj33.cql"
    argv = core.build_run_command("chemql -f $absoluteName", path)
    assert path in argv
    assert argv == ["chemql", "-f", path]
    for arg in argv:
        assert "'" not in arg and '"' not in arg


def test_build_run_command_keeps_spaces_in_path():
    from chemql import codecql_gui_core as core

    path = "/home/user/My Script.cql"
    argv = core.build_run_command("chemql -f $absoluteName", path)
    assert argv == ["chemql", "-f", path]


def test_windows_unmapped_extended_key_is_ignored_not_inserted(monkeypatch):
    """An unrecognized Windows extended-key byte must not be typed into the
    document as literal text. It previously fell back to a fabricated name
    like "arrow_a0", which has no "+" in it and so was inserted as text by
    the handler's printable-text fallback."""
    if not hasattr(codecql, "WINDOWS_KEYS"):
        return  # this get_key() variant only exists when os.name == 'nt'
    assert codecql.WINDOWS_KEYS.get(0xFE) is None  # still genuinely unmapped

    editor = codecql.Editor(None)
    editor.lines = [""]
    editor.handle_key("")  # what get_key() now returns for an unmapped code
    assert editor.lines == [""]


def test_windows_alt_arrow_up_down_are_now_mapped():
    """0x98/0xA0 (Alt+Up / Alt+Down) were missing from WINDOWS_KEYS, so they
    fell through to the same fabricated "arrow_98" / "arrow_a0" bug above."""
    if not hasattr(codecql, "WINDOWS_KEYS"):
        return
    assert codecql.WINDOWS_KEYS[0x98] == "alt+arrow_up"
    assert codecql.WINDOWS_KEYS[0xA0] == "alt+arrow_down"
    # And they must not do anything destructive when dispatched, since
    # nothing in handle_key binds this combination.
    editor = codecql.Editor(None)
    editor.lines = ["abc"]
    editor.handle_key("alt+arrow_up")
    editor.handle_key("alt+arrow_down")
    assert editor.lines == ["abc"]


def test_macos_option_arrow_moves_by_word():
    """macOS Terminal.app/iTerm2 send plain ESC b / ESC f for Option+Left /
    Option+Right by default, not an xterm CSI sequence. These used to decode
    as the generic "alt+b" / "alt+f", which nothing handles, so Option+Arrow
    did nothing at all."""
    editor = codecql.Editor(None)
    editor.lines = ["one two three"]
    editor.cursor_x = len(editor.lines[0])

    editor.handle_key("alt+arrow_left")
    assert (editor.cursor_x, editor.cursor_y) == (8, 0)  # start of "three"

    editor.handle_key("alt+arrow_right")
    assert (editor.cursor_x, editor.cursor_y) == (13, 0)


def test_cmd_arrow_follows_macos_line_and_document_conventions():
    """Cmd+Left/Right go to the start/end of the line; Cmd+Up/Down go to the
    start/end of the whole document. (Cmd is decoded as the "super"
    modifier.) Shift still extends the selection."""
    editor = codecql.Editor(None)
    editor.lines = ["first line", "second line", "third line"]
    editor.cursor_y = 1
    editor.cursor_x = 3

    editor.handle_key("super+arrow_left")
    assert (editor.cursor_x, editor.cursor_y) == (0, 1)

    editor.handle_key("super+arrow_right")
    assert (editor.cursor_x, editor.cursor_y) == (len("second line"), 1)

    editor.handle_key("super+arrow_down")
    assert (editor.cursor_x, editor.cursor_y) == (len("third line"), 2)

    editor.handle_key("super+arrow_up")
    assert (editor.cursor_x, editor.cursor_y) == (0, 0)

    # Shift+Cmd+Down selects from the start to the very end of the document.
    editor.handle_key("shift+super+arrow_down")
    assert editor._selected_text() == "\n".join(editor.lines)


def test_selection_highlight_uses_background_color_not_reverse_video():
    """Reverse video (\\x1b[7m) for the selection overlay is double-cancelled
    by some terminals' own block-cursor rendering wherever the live cursor
    sits on a selected cell (always true for the near edge of a backward
    selection, e.g. after Ctrl+Shift+Left), making that one character look
    unselected even though it is correctly included in the copied text. An
    explicit background color does not have that self-cancelling property."""
    editor = codecql.Editor(None)
    editor.lines = ["one two"]
    editor.cursor_x = len(editor.lines[0])

    editor.handle_key("ctrl+shift+arrow_left")  # select "two" backward
    assert editor._selected_text() == "two"

    rendered = editor._highlight_line(editor.lines[0], 0)
    assert "\x1b[7m" not in rendered
    assert codecql.SELECTION_BG in rendered
    # The character the live cursor now sits on (the 't' of "two", the start
    # of a backward selection) must still carry the highlight.
    assert f"{codecql.SELECTION_BG}t" in rendered
