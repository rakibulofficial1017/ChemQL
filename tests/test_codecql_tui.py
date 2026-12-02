"""End-to-end checks of the Textual editor, driven by Textual's own test pilot.

These need the real `textual` package and are skipped without it; the editing, key-binding
and painting logic they exercise is covered without a terminal in test_codecql_model.py,
test_codecql_keys.py and test_codecql_render.py.
"""
import asyncio

import pytest

pytest.importorskip("textual")

from chemql.codecql_tui import CodeArea, CodecqlApp, ConfirmScreen, QuickPick, TabBar  # noqa: E402


def run(scenario):
    return asyncio.run(scenario())


def test_open_type_and_save(tmp_path):
    path = tmp_path / "a.cql"
    path.write_text("namespace x\n")

    async def scenario():
        app = CodecqlApp(files=[str(path)], root=str(tmp_path))
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            assert app.active_doc.title == "a.cql"
            await pilot.press("ctrl+end", "enter", "a", "b")
            assert app.active_doc.buffer.lines[-1].strip() == "ab"
            assert app.active_doc.buffer.lines[-1].startswith("\t")      # ChemQL auto-indent
            await pilot.press("ctrl+s")
            assert not app.active_doc.buffer.dirty
        assert path.read_text().splitlines()[-1].strip() == "ab"

    run(scenario)


def test_tabs_and_quick_switching(tmp_path):
    for name in ("one.cql", "two.cql", "three.cql"):
        (tmp_path / name).write_text(name)

    async def scenario():
        files = [str(tmp_path / n) for n in ("one.cql", "two.cql", "three.cql")]
        app = CodecqlApp(files=files, root=str(tmp_path))
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            assert app.active_doc.title == "three.cql"
            await pilot.press("alt+1")
            assert app.active_doc.title == "one.cql"
            await pilot.press("ctrl+pagedown")
            assert app.active_doc.title == "two.cql"
            await pilot.press("ctrl+w")
            assert [d.title for d in app.docs] == ["one.cql", "three.cql"]

    run(scenario)


def test_command_palette_and_quick_open_screens(tmp_path):
    (tmp_path / "target.cql").write_text("x")

    async def scenario():
        app = CodecqlApp(files=[], root=str(tmp_path))
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            await pilot.press("f1")
            await pilot.pause()
            assert isinstance(app.screen, QuickPick)
            await pilot.press("escape")
            await pilot.pause()
            assert not isinstance(app.screen, QuickPick)
            await pilot.press("ctrl+p", "t", "a", "r", "enter")
            await pilot.pause()
            assert app.active_doc is not None and app.active_doc.title == "target.cql"

    run(scenario)


def test_find_bar_and_closing_a_dirty_tab_asks(tmp_path):
    path = tmp_path / "f.cql"
    path.write_text("alpha beta alpha\n")

    async def scenario():
        app = CodecqlApp(files=[str(path)], root=str(tmp_path))
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            await pilot.press("ctrl+f", "a", "l", "p", "h", "a")
            await pilot.pause()
            assert app.find_visible
            assert app.active_doc.buffer.selected_text().lower() == "alpha"
            await pilot.press("escape")
            assert not app.find_visible
            assert isinstance(app.focused, CodeArea)
            await pilot.press("x")
            await pilot.press("ctrl+w")
            await pilot.pause()
            assert isinstance(app.screen, ConfirmScreen)
            await pilot.press("escape")                 # Cancel keeps the tab
            await pilot.pause()
            assert len(app.docs) == 1

    run(scenario)


def test_multi_cursor_and_line_commands(tmp_path):
    path = tmp_path / "m.py"
    path.write_text("foo foo\nbar\n")

    async def scenario():
        app = CodecqlApp(files=[str(path)], root=str(tmp_path))
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            await pilot.press("ctrl+home", "ctrl+d", "ctrl+d", "z")
            assert app.active_doc.buffer.lines[0] == "z z"
            await pilot.press("alt+down")
            assert app.active_doc.buffer.lines[1] == "z z"

    run(scenario)


def test_closing_a_tab_closes_only_that_tab(tmp_path):
    for name in "abcd":
        (tmp_path / f"{name}.txt").write_text(name)

    async def scenario():
        files = [str(tmp_path / f"{n}.txt") for n in "abcd"]
        app = CodecqlApp(files=files, root=str(tmp_path))
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            assert len(app.docs) == 4
            await pilot.press("ctrl+w")
            await pilot.pause()
            assert [d.title for d in app.docs] == ["a.txt", "b.txt", "c.txt"]
            await pilot.pause(0.3)
            await pilot.press("alt+1", "ctrl+w")
            await pilot.pause()
            assert [d.title for d in app.docs] == ["b.txt", "c.txt"]

    run(scenario)


def test_tab_close_button_closes_only_the_clicked_tab_and_refreshes_welcome(tmp_path, monkeypatch):
    for name in ("one.txt", "two.txt"):
        (tmp_path / name).write_text(name)

    async def scenario():
        app = CodecqlApp(files=[str(tmp_path / "one.txt")], root=str(tmp_path))
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            app.open_path(str(tmp_path / "two.txt"))
            await pilot.pause()
            tab_bar = app.query_one("#tabbar", TabBar)
            close_x = next(start for start, _end, kind, index in tab_bar._hits
                           if kind == "close" and index == 1)
            await pilot.click("#tabbar", offset=(close_x, 0))
            await pilot.pause(0.25)
            assert [doc.title for doc in app.docs] == ["one.txt"]
            assert app.is_running

            tab_bar = app.query_one("#tabbar", TabBar)
            close_x = next(start for start, _end, kind, index in tab_bar._hits
                           if kind == "close" and index == 0)
            refresh = app.editor.refresh
            refresh_calls = []
            monkeypatch.setattr(app.editor, "refresh", lambda *args, **kwargs: refresh_calls.append(None))
            await pilot.click("#tabbar", offset=(close_x, 0))
            await pilot.pause(0.25)

            assert app.docs == []
            assert app.is_running
            assert refresh_calls
            assert any("CodecQL" in str(app.editor.render_line(y))
                       for y in range(app.editor.size.height))
            monkeypatch.setattr(app.editor, "refresh", refresh)

    run(scenario)


def test_scroll_bar_is_painted_and_rows_fit_the_widget(tmp_path):
    path = tmp_path / "long.txt"
    path.write_text("\n".join(f"line {i}" for i in range(500)))

    async def scenario():
        app = CodecqlApp(files=[str(path)], root=str(tmp_path))
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            editor = app.editor
            for y in range(editor.size.height):
                assert editor.render_line(y).cell_length == editor.size.width
            top_cell = editor.render_line(0).render if False else None            # noqa: F841
            await pilot.press("ctrl+end")
            await pilot.pause()
            assert app.active_doc.view.top > 0                                    # scrolled with the cursor
            app.run_command("scrollUp")
            assert app.active_doc.buffer.cursor[0] == 499                         # view moved, cursor did not

    run(scenario)


def test_binary_files_open_in_the_hex_viewer_and_are_never_overwritten(tmp_path):
    blob = tmp_path / "data.bin"
    payload = bytes(range(256)) * 8 + b"NEEDLE"
    blob.write_bytes(payload)

    async def scenario():
        app = CodecqlApp(files=[str(blob)], root=str(tmp_path))
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            doc = app.active_doc
            assert doc.is_hex and doc.hex.size == len(payload)
            first = app.editor.render_line(1).text if False else None            # noqa: F841
            await pilot.press("right", "down", "shift+right")
            assert doc.hex.selection() == (17, 18)
            await pilot.press("x", "ctrl+s", "ctrl+x", "enter")                   # nothing may change the file
            await pilot.pause()
            assert blob.read_bytes() == payload
            await pilot.press("ctrl+g")
            await pilot.pause()
            await pilot.press("0", "x", "1", "0", "0", "enter")
            await pilot.pause()
            assert doc.hex.cursor == 0x100
        assert blob.read_bytes() == payload

    run(scenario)


def test_reopen_a_binary_file_as_text_and_back(tmp_path):
    blob = tmp_path / "x.dat"
    blob.write_bytes(b"\x00\x01text\x02")

    async def scenario():
        app = CodecqlApp(files=[str(blob)], root=str(tmp_path))
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            assert app.active_doc.is_hex
            app.run_command("reopenAsText")
            await pilot.pause()
            assert not app.active_doc.is_hex and len(app.docs) == 1
            app.run_command("reopenAsHex")
            await pilot.pause()
            assert app.active_doc.is_hex and len(app.docs) == 1

    run(scenario)


def test_an_internal_error_is_reported_and_the_editor_keeps_running(tmp_path, monkeypatch):
    import chemql.codecql_tui as tui
    monkeypatch.setattr(tui, "ERROR_LOG", tmp_path / "logs" / "error.log")
    (tmp_path / "a.txt").write_text("a")
    (tmp_path / "b.txt").write_text("b")

    async def scenario():
        app = CodecqlApp(files=[str(tmp_path / "a.txt"), str(tmp_path / "b.txt")], root=str(tmp_path))
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()

            def boom():
                raise RuntimeError("kaboom")
            app._ui["copy"] = boom
            await pilot.press("ctrl+c")
            await pilot.pause()
            assert app.errors and "kaboom" in app.errors[-1][1]
            assert len(app.docs) == 2                       # nothing was closed
            await pilot.press("ctrl+w")
            await pilot.pause()
            assert len(app.docs) == 1                       # and the editor still works
        assert "RuntimeError: kaboom" in (tmp_path / "logs" / "error.log").read_text()

    run(scenario)
