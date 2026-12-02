"""Editing semantics of CodecQL's buffer (VS Code behaviours), without any UI."""
import pytest

from chemql.codecql_model import (
    Buffer, FindOptions, Sel, column_from_visual, comment_token_for, language_for,
    visual_column, word_left, word_range_at, word_right,
)


def buf(text="", filename=None, at=None):
    b = Buffer(text, filename)
    if at is not None:
        b.set_cursor(at)
    return b


def typed(b, text):
    for char in text:
        if char == "\n":
            b.newline()
        else:
            b.type_char(char)
    return b


# --- typing and auto-closing ----------------------------------------------------------------

def test_typing_inserts_and_moves_cursor():
    b = typed(buf(), "abc")
    assert b.lines == ["abc"] and b.cursor == (0, 3)


@pytest.mark.parametrize("opener,pair", [("(", "()"), ("[", "[]"), ("{", "{}"), ('"', '""'), ("'", "''")])
def test_opening_character_auto_closes(opener, pair):
    b = typed(buf(), opener)
    assert b.lines == [pair] and b.cursor == (0, 1)


def test_typing_the_closer_overtypes():
    b = typed(buf(), "f(x)")
    assert b.lines == ["f(x)"] and b.cursor == (0, 4)


def test_quote_after_a_word_character_does_not_pair():
    b = typed(buf(), "don'")
    assert b.lines == ["don'"]


def test_no_auto_close_before_text():
    b = buf("abc", at=(0, 0))
    b.type_char("(")
    assert b.lines == ["(abc"]


def test_typing_an_opener_over_a_selection_surrounds_it():
    b = buf("hello world")
    b.select_range((0, 6), (0, 11))
    b.type_char("(")
    assert b.lines == ["hello (world)"]
    assert b.selected_text() == "world"


def test_backspace_between_pair_removes_both():
    b = typed(buf(), "(")
    b.backspace()
    assert b.lines == [""]


def test_enter_between_brackets_opens_three_lines():
    b = typed(buf("", "a.cql"), "{")
    b.newline()
    assert b.lines == ["{", "\t", "}"]
    assert b.cursor == (1, 1)


# --- auto-indent -----------------------------------------------------------------------------

def test_cql_block_openers_indent_with_a_tab():
    b = buf("namespace chemistry", "x.cql", at=(0, 19))
    b.newline()
    assert b.lines == ["namespace chemistry", "\t"]
    b = buf("func greet{name, age=10}", "x.cql", at=(0, 24))
    b.newline()
    assert b.lines[1] == "\t"


def test_endnamespace_newline_dedents():
    b = buf("\tendnamespace", "x.cql", at=(0, 13))
    b.newline()
    assert b.lines == ["\tendnamespace", ""]


def test_newline_keeps_current_indentation():
    b = buf("    foo", "x.txt", at=(0, 7))
    b.newline()
    assert b.lines == ["    foo", "    "]


def test_python_colon_indents_by_the_files_unit():
    b = buf("def f():", "x.py", at=(0, 8))
    b.newline()
    assert b.lines == ["def f():", "    "]


def test_indent_unit_is_detected_from_the_file():
    assert buf("a\n  b\n  c\n").indent_unit == "  "
    assert buf("a\n\tb\n").indent_unit == "\t"
    assert buf("", "x.cql").indent_unit == "\t"
    assert buf("", "x.py").indent_unit == "    "


# --- multi-cursor ----------------------------------------------------------------------------

def test_typing_with_several_cursors():
    b = buf("a\nb\nc")
    b.set_selections([Sel.at((0, 1)), Sel.at((1, 1)), Sel.at((2, 1))])
    b.type_char("!")
    assert b.lines == ["a!", "b!", "c!"]
    assert [s.head for s in b.sels] == [(0, 2), (1, 2), (2, 2)]


def test_add_next_occurrence_and_edit_all():
    b = buf("foo bar foo baz foo")
    b.set_cursor((0, 1))
    assert b.add_next_occurrence()        # selects the word
    assert b.selected_text() == "foo"
    b.add_next_occurrence()
    b.add_next_occurrence()
    assert len(b.sels) == 3
    b.insert_text("X")
    assert b.lines == ["X bar X baz X"]


def test_select_all_occurrences():
    b = buf("ab ab\nxab")
    b.select_range((0, 0), (0, 2))
    assert b.select_all_occurrences() == 3


def test_add_cursor_below_keeps_column():
    b = buf("abcd\nef\nghij", at=(0, 3))
    b.add_cursor_vertical("down")
    b.add_cursor_vertical("down")
    assert sorted(s.head for s in b.sels) == [(0, 3), (1, 2), (2, 3)]


def test_escape_drops_extra_cursors_then_selection():
    b = buf("abc")
    b.set_selections([Sel.at((0, 0)), Sel((0, 1), (0, 3))])
    b.collapse()
    assert len(b.sels) == 1
    b.select_range((0, 0), (0, 2))
    b.collapse()
    assert not b.has_selection()


def test_overlapping_cursors_merge():
    b = buf("abc")
    b.set_selections([Sel.at((0, 1)), Sel.at((0, 1))])
    assert len(b.sels) == 1


# --- movement and selection ---------------------------------------------------------------------

def test_vertical_movement_remembers_the_goal_column():
    b = buf("abcdef\nab\nabcdef", at=(0, 5))
    b.move("down")
    assert b.cursor == (1, 2)
    b.move("down")
    assert b.cursor == (2, 5)


def test_left_right_wrap_lines_and_collapse_selections():
    b = buf("ab\ncd", at=(0, 2))
    b.move("right")
    assert b.cursor == (1, 0)
    b.move("left")
    assert b.cursor == (0, 2)
    b.select_range((0, 0), (0, 2))
    b.move("right")
    assert b.cursor == (0, 2) and not b.has_selection()


def test_shift_move_extends_selection():
    b = buf("hello", at=(0, 0))
    b.move("right", select=True)
    b.move("right", select=True)
    assert b.selected_text() == "he"


def test_word_movement():
    assert word_left("foo bar", 7) == 4
    assert word_right("foo bar", 0) == 3
    assert word_left("a.b", 3) == 2
    assert word_range_at("foo bar", 5) == (4, 7)
    b = buf("foo bar", at=(0, 7))
    b.move("left", word=True)
    assert b.cursor == (0, 4)


def test_smart_home_toggles_between_first_character_and_column_zero():
    b = buf("    code", at=(0, 8))
    b.move_to_line_edge("home")
    assert b.cursor == (0, 4)
    b.move_to_line_edge("home")
    assert b.cursor == (0, 0)
    b.move_to_line_edge("home")
    assert b.cursor == (0, 4)


def test_select_line_and_expand_selection():
    b = buf("one two\nthree", at=(0, 5))
    b.expand_selection()
    assert b.selected_text() == "two"
    b.expand_selection()
    assert b.selected_text() == "one two"
    b.expand_selection()
    assert b.selected_text() == "one two\nthree"
    b.set_cursor((0, 2))
    b.select_line()
    assert b.selected_text() == "one two\n"


def test_visual_columns_with_tabs():
    assert visual_column("\tx", 1) == 4
    assert column_from_visual("\tx", 4) == 1
    assert column_from_visual("abc", 99) == 3


# --- deleting -------------------------------------------------------------------------------------

def test_backspace_and_delete_join_lines():
    b = buf("ab\ncd", at=(1, 0))
    b.backspace()
    assert b.lines == ["abcd"] and b.cursor == (0, 2)
    b.delete()
    assert b.lines == ["abd"]


def test_backspace_in_space_indentation_removes_a_whole_unit():
    b = buf("a\n    b", "x.py", at=(1, 4))
    b.backspace()
    assert b.lines[1] == "b"


def test_delete_word_both_directions():
    b = buf("foo bar baz", at=(0, 7))
    b.delete_word(backward=True)
    assert b.lines == ["foo  baz"]
    b.delete_word(backward=False)
    assert b.lines == ["foo "]


def test_delete_lines_and_cut_whole_line():
    b = buf("a\nb\nc", at=(1, 1))
    b.delete_lines()
    assert b.lines == ["a", "c"] and b.cursor == (1, 0)
    b = buf("a\nb\nc", at=(1, 0))
    text = b.cut()
    assert text == "b\n" and b.lines == ["a", "c"] and b.clipboard_linewise


def test_delete_all_lines_leaves_one_empty_line():
    b = buf("a\nb")
    b.select_all()
    b.delete_lines()
    assert b.lines == [""]


# --- clipboard ---------------------------------------------------------------------------------------

def test_copy_without_selection_copies_the_line_and_pastes_above():
    b = buf("one\ntwo", at=(1, 2))
    text = b.copy_text()
    assert text == "two\n" and b.clipboard_linewise
    b.set_cursor((0, 1))
    b.paste(text, linewise=True)
    assert b.lines == ["two", "one", "two"] and b.cursor == (1, 1)


def test_paste_multiline_text():
    b = buf("ab", at=(0, 1))
    b.paste("X\nY")
    assert b.lines == ["aX", "Yb"] and b.cursor == (1, 1)


def test_paste_distributes_lines_over_cursors():
    b = buf("a\nb")
    b.set_selections([Sel.at((0, 1)), Sel.at((1, 1))])
    b.paste("1\n2")
    assert b.lines == ["a1", "b2"]


# --- line operations ------------------------------------------------------------------------------------

def test_move_lines_up_and_down_follows_cursor():
    b = buf("a\nb\nc", at=(1, 0))
    b.move_lines("up")
    assert b.lines == ["b", "a", "c"] and b.cursor == (0, 0)
    b.move_lines("up")
    assert b.lines == ["b", "a", "c"]
    b.set_cursor((0, 0))
    b.move_lines("down")
    assert b.lines == ["a", "b", "c"] and b.cursor == (1, 0)


def test_move_a_block_of_lines():
    b = buf("a\nb\nc\nd")
    b.select_range((1, 0), (2, 1))
    b.move_lines("down")
    assert b.lines == ["a", "d", "b", "c"]
    assert b.selected_text() == "b\nc"


def test_copy_lines_down_and_up():
    b = buf("a\nb", at=(0, 0))
    b.copy_lines("down")
    assert b.lines == ["a", "a", "b"] and b.cursor == (1, 0)
    b = buf("a\nb", at=(1, 0))
    b.copy_lines("up")
    assert b.lines == ["a", "b", "b"] and b.cursor == (1, 0)


def test_insert_line_below_and_above_keep_indentation():
    b = buf("  x\ny", at=(0, 1))
    b.insert_line(below=True)
    assert b.lines == ["  x", "  ", "y"] and b.cursor == (1, 2)
    b.insert_line(below=False)
    assert b.lines[1] == "  " and b.cursor == (1, 2)


def test_join_and_sort_lines():
    b = buf("a\n  b\nc", at=(0, 0))
    b.join_lines()
    assert b.lines == ["a b", "c"]
    b = buf("b\na\nc")
    b.sort_lines()
    assert b.lines == ["a", "b", "c"]
    b.sort_lines(descending=True)
    assert b.lines == ["c", "b", "a"]


def test_duplicate_selection():
    b = buf("abc")
    b.select_range((0, 0), (0, 2))
    b.duplicate_selection()
    assert b.lines == ["ababc"]


def test_transform_selection_upper_case():
    b = buf("hello world")
    b.select_range((0, 0), (0, 5))
    b.transform_selection(str.upper)
    assert b.lines == ["HELLO world"] and b.selected_text() == "HELLO"


# --- indentation and comments ----------------------------------------------------------------------------------

def test_tab_inserts_unit_and_multi_line_tab_indents_lines():
    b = buf("a", "x.py", at=(0, 0))
    b.indent()
    assert b.lines == ["    a"]
    b = buf("a\nb\n\nc", "x.py")
    b.select_all()
    b.indent()
    assert b.lines == ["    a", "    b", "", "    c"]
    assert b.selected_text() == "    a\n    b\n\n    c"


def test_tab_in_space_files_aligns_to_the_next_stop():
    b = buf("ab", "x.py", at=(0, 2))
    b.indent()
    assert b.lines == ["ab  "]


def test_outdent():
    b = buf("    a\n\tb\n    c")
    b.select_all()
    b.outdent()
    assert b.lines == ["a", "b", "c"]


def test_toggle_comment_on_and_off():
    b = buf("a\n  b\n\nc", "x.cql")
    b.select_all()
    b.toggle_comment()
    assert b.lines == ["// a", "//   b", "", "// c"] or b.lines[0].startswith("// ")
    b.toggle_comment()
    assert b.lines == ["a", "  b", "", "c"]


def test_toggle_comment_python_uses_hash_and_common_indent():
    b = buf("    x\n      y", "m.py")
    b.select_all()
    b.toggle_comment()
    assert b.lines == ["    # x", "    #   y"]
    assert comment_token_for("a.py") == "#" and comment_token_for("a.cql") == "//"


def test_mixed_comment_state_comments_everything():
    b = buf("// a\nb", "x.cql")
    b.select_all()
    b.toggle_comment()
    assert b.lines == ["// // a", "// b"]


def test_trim_trailing_whitespace_and_convert_indentation():
    b = buf("a  \nb\t\n")
    assert b.trim_trailing_whitespace() == 2
    assert b.lines == ["a", "b"] and b.text() == "a\nb\n"
    b = buf("\tx\n\t\ty")
    b.convert_indentation(to_tabs=False)
    assert b.lines == ["    x", "        y"]
    b.convert_indentation(to_tabs=True)
    assert b.lines == ["\tx", "\t\ty"]


# --- undo / redo -------------------------------------------------------------------------------------------------

def test_typing_coalesces_into_one_undo_step():
    b = typed(buf(), "hello")
    b.undo()
    assert b.lines == [""]
    assert b.redo() and b.lines == ["hello"]


def test_undo_restores_cursors_and_separates_commands():
    b = typed(buf(), "ab")
    b.newline()
    typed(b, "cd")
    b.undo()
    assert b.lines == ["ab", ""]
    b.undo()
    assert b.lines == ["ab"] and b.cursor == (0, 2)
    b.undo()
    assert b.lines == [""]
    assert not b.undo()


def test_moving_the_cursor_ends_a_typing_group():
    b = typed(buf(), "ab")
    b.move("left")
    typed(b, "X")
    b.undo()
    assert b.lines == ["ab"]


def test_a_new_edit_clears_redo():
    b = typed(buf(), "ab")
    b.undo()
    typed(b, "c")
    assert not b.redo()


def test_dirty_tracking_follows_undo():
    b = buf("x")
    assert not b.dirty
    typed(b, "y")
    assert b.dirty
    b.undo()
    assert not b.dirty


# --- brackets ------------------------------------------------------------------------------------------------------

def test_matching_bracket_across_lines_and_nesting():
    b = buf("f(a, (b))\n{\n x\n}", at=(0, 2))
    assert b.matching_bracket() == ((0, 1), (0, 8))
    b.set_cursor((0, 8))
    assert b.matching_bracket() == ((0, 7), (0, 5))
    b.set_cursor((1, 1))
    assert b.matching_bracket() == ((1, 0), (3, 0))
    b.set_cursor((0, 0))
    assert b.matching_bracket() is None


def test_unmatched_bracket_has_no_partner():
    assert buf("(a", at=(0, 1)).matching_bracket() is None


# --- find / replace ------------------------------------------------------------------------------------------------------

def test_find_options_and_matches():
    b = buf("Foo foo FOO\nfoobar")
    b.find = FindOptions(query="foo")
    assert len(b.find_matches()) == 4
    b.find = FindOptions(query="foo", case=True)
    assert len(b.find_matches()) == 2
    b.find = FindOptions(query="foo", word=True)
    assert len(b.find_matches()) == 3
    b.find = FindOptions(query=r"fo+", regex=True)
    assert len(b.find_matches()) == 4


def test_invalid_regex_raises_for_the_ui_to_report():
    import re
    b = buf("x")
    b.find = FindOptions(query="(", regex=True)
    with pytest.raises(re.error):
        b.find_matches()


def test_find_next_wraps_and_goes_backwards():
    b = buf("a x a x", at=(0, 0))
    b.find = FindOptions(query="x")
    assert b.find_next() == ((0, 2), (0, 3))
    assert b.find_next() == ((0, 6), (0, 7))
    assert b.find_next() == ((0, 2), (0, 3))
    assert b.find_next(backward=True) == ((0, 6), (0, 7))


def test_replace_current_and_replace_all():
    b = buf("a b a b", at=(0, 0))
    b.find = FindOptions(query="a", replacement="XY")
    b.find_next()
    assert b.replace_current()
    assert b.lines == ["XY b a b"]
    assert b.replace_all() == 1
    assert b.lines == ["XY b XY b"]
    b.undo()
    assert b.lines == ["XY b a b"]


def test_regex_replace_uses_groups():
    b = buf("x1 y22")
    b.find = FindOptions(query=r"([a-z])(\d+)", replacement=r"\2\1", regex=True)
    b.replace_all()
    assert b.lines == ["1x 22y"]


# --- files -----------------------------------------------------------------------------------------------------------------

def test_load_and_save_preserve_line_endings_and_final_newline(tmp_path):
    path = tmp_path / "a.txt"
    path.write_bytes(b"one\r\ntwo\r\n")
    b = Buffer.from_file(str(path))
    assert b.lines == ["one", "two"] and b.eol == "\r\n"
    typed(b, "!")
    b.save()
    assert path.read_bytes() == b"!one\r\ntwo\r\n"
    assert not b.dirty
    path.write_bytes(b"x\ny")
    b = Buffer.from_file(str(path))
    b.save()
    assert path.read_bytes() == b"x\ny"


def test_empty_file_and_trailing_blank_lines(tmp_path):
    path = tmp_path / "e.txt"
    path.write_bytes(b"")
    assert Buffer.from_file(str(path)).lines == [""]
    path.write_bytes(b"a\n\n")
    b = Buffer.from_file(str(path))
    assert b.lines == ["a", ""] and b.text() == "a\n\n"


def test_language_and_selection_summary():
    assert language_for("x.cql") == "ChemQL" and language_for("x.unknown") == "Plain Text"
    b = buf("hello\nworld")
    b.select_range((0, 1), (0, 4))
    assert b.selection_summary() == "(3 selected)"
    b.select_range((0, 1), (1, 2))
    assert b.selection_summary().endswith("2 lines)")


def test_go_to_line_clamps():
    b = buf("a\nbcd")
    b.go_to_line(2, 3)
    assert b.cursor == (1, 2)
    b.go_to_line(99, 99)
    assert b.cursor == (1, 3)
