"""Key normalisation, VS Code default bindings, chords and buffer commands."""
import pytest

from chemql.codecql_keys import (
    BUFFER_COMMANDS, COMMAND_TITLES, DEFAULT_KEYMAP, KeyResolver, normalize_key, run_buffer_command,
)
from chemql.codecql_model import Buffer


@pytest.mark.parametrize("raw,expected", [
    ("ctrl+shift+left", "ctrl+shift+left"), ("shift+ctrl+left", "ctrl+shift+left"),
    ("Ctrl+Alt+Up", "ctrl+alt+up"), ("return", "enter"), ("ctrl+underscore", "ctrl+/"),
    ("ctrl+slash", "ctrl+/"), ("ctrl+right_square_bracket", "ctrl+]"), ("A", "shift+a"),
    ("ctrl+grave_accent", "ctrl+`"), ("page_down", "pagedown"), ("ctrl+page_up", "ctrl+pageup"),
    ("alt+1", "alt+1"), ("f5", "f5"), ("-", "-"), ("ctrl+-", "ctrl+-"), ("", ""),
])
def test_normalize_key(raw, expected):
    assert normalize_key(raw) == expected


def test_vs_code_defaults_resolve():
    r = KeyResolver()
    for key, command in [("ctrl+s", "save"), ("ctrl+shift+p", "commandPalette"), ("f1", "commandPalette"),
                         ("ctrl+p", "quickOpen"), ("ctrl+g", "gotoLine"), ("ctrl+f", "find"),
                         ("ctrl+h", "replace"), ("alt+up", "moveLinesUp"), ("alt+shift+down", "copyLinesDown"),
                         ("ctrl+d", "addNextOccurrence"), ("ctrl+shift+k", "deleteLines"),
                         ("ctrl+/", "commentLine"), ("ctrl+underscore", "commentLine"),
                         ("ctrl+b", "toggleSidebar"), ("ctrl+w", "closeTab"), ("tab", "indent"),
                         ("shift+tab", "outdent"), ("ctrl+z", "undo"), ("ctrl+y", "redo"),
                         ("alt+3", "tab3"), ("ctrl+pagedown", "nextTab"), ("escape", "collapseSelection")]:
        assert r.feed(key).command == command, key


def test_chords():
    r = KeyResolver()
    first = r.feed("ctrl+k")
    assert first.pending and first.command is None and r.pending_prefix == "ctrl+k"
    assert r.feed("ctrl+c").command == "commentLine"
    r.feed("ctrl+k")
    assert r.feed("c").command == "commentLine"          # Ctrl may be released for the second key
    r.feed("ctrl+k")
    assert r.feed("ctrl+u").command == "uncommentLine"
    r.feed("ctrl+k")
    assert r.feed("s").command == "saveAll"
    r.feed("ctrl+k")
    res = r.feed("z")
    assert res.swallowed and res.command is None
    assert r.pending_prefix is None
    r.feed("ctrl+k")
    assert r.feed("escape").swallowed
    assert r.feed("ctrl+s").command == "save"           # back to normal afterwards


def test_unbound_key_resolves_to_nothing():
    assert KeyResolver().feed("ctrl+shift+f12").command is None


def test_describe_shows_vs_code_spelling():
    r = KeyResolver()
    assert r.describe("deleteLines") == "Ctrl+Shift+K"
    assert r.describe("commentLine") == "Ctrl+/"
    assert r.describe("showKeybindings") == "Ctrl+K Ctrl+S"
    assert r.describe("run") == "F5"
    assert r.describe("joinLines") == ""


def test_user_keymap_override():
    r = KeyResolver({"save": ["ctrl+alt+s"]})
    assert r.feed("ctrl+alt+s").command == "save" and r.feed("ctrl+s").command is None


def test_every_command_that_has_a_title_or_key_is_known():
    for command in COMMAND_TITLES:
        assert command in DEFAULT_KEYMAP or command in BUFFER_COMMANDS, command
    for command, keys in DEFAULT_KEYMAP.items():
        for key in keys:
            for part in key.split(" "):
                assert normalize_key(part) == part, (command, key)


def test_no_two_commands_share_a_key():
    seen = {}
    for command, keys in DEFAULT_KEYMAP.items():
        for key in keys:
            assert key not in seen, f"{key} bound to {seen[key]} and {command}"
            seen[key] = command


def test_buffer_commands_edit_the_buffer():
    b = Buffer("a\nb\nc")
    assert run_buffer_command(b, "cursorDown")
    assert b.cursor == (1, 0)
    run_buffer_command(b, "moveLinesUp")
    assert b.lines == ["b", "a", "c"]
    run_buffer_command(b, "selectAll")
    run_buffer_command(b, "sortLinesDescending")
    assert b.lines == ["c", "b", "a"]
    run_buffer_command(b, "undo")
    assert b.lines == ["b", "a", "c"]
    assert not run_buffer_command(b, "save")


def test_page_commands_use_the_viewport_height():
    b = Buffer("\n".join(map(str, range(100))))
    run_buffer_command(b, "cursorPageDown", 10)
    assert b.cursor[0] == 10
    run_buffer_command(b, "cursorPageUpSelect", 4)
    assert b.cursor[0] == 6 and b.has_selection()


def test_comment_commands():
    b = Buffer("x = 1", "a.py")
    run_buffer_command(b, "commentLine")
    assert b.lines == ["# x = 1"]
    run_buffer_command(b, "uncommentLine")
    assert b.lines == ["x = 1"]
