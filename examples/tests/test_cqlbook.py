"""Tests for CQLBook (`.cqlbook` notebooks): the file format, the kernel and the command line.

The Textual interface is exercised at the bottom and skipped when `textual` is not installed.
"""
import asyncio
import json

import pytest

from chemql.cqlbook import (
    CODE, EXTENSION, MARKDOWN, Cell, Kernel, Notebook, NotebookError, is_notebook_path, main, run_notebook,
    strip_ansi,
)


# --- file format ----------------------------------------------------------------------------------------------------------------------------
def test_round_trip_keeps_cells_and_outputs(tmp_path):
    notebook = Notebook(cells=[
        Cell(MARKDOWN, "# Title"),
        Cell(CODE, "let x = 2", execution_count=1, output="\x1b[32mok\x1b[0m"),
        Cell(CODE, "oops", execution_count=2, output="Error: boom", error=True),
    ])
    path = tmp_path / "a.cqlbook"
    notebook.save(str(path))
    loaded = Notebook.load(str(path))
    assert [(c.type, c.source) for c in loaded.cells] == [(MARKDOWN, "# Title"), (CODE, "let x = 2"), (CODE, "oops")]
    assert loaded.cells[1].execution_count == 1 and loaded.cells[1].output == "\x1b[32mok\x1b[0m"
    assert loaded.cells[2].error is True
    assert json.loads(path.read_text(encoding="utf-8"))["format"] == "cqlbook"


def test_markdown_cells_never_store_outputs():
    data = Cell(MARKDOWN, "text", execution_count=3, output="x").to_dict()
    assert data == {"type": "markdown", "source": "text"}


def test_source_may_be_a_list_of_lines():
    notebook = Notebook.loads(json.dumps({"cells": [{"type": "code", "source": ["a\n", "b"]}]}))
    assert notebook.cells[0].source == "a\nb"


def test_empty_file_and_empty_cells_give_one_blank_cell():
    assert len(Notebook.loads("").cells) == 1
    assert len(Notebook.loads('{"cells": []}').cells) == 1


@pytest.mark.parametrize("text", ["not json", "[]", '{"format": "other"}', '{"version": 99}',
                                  '{"cells": 5}', '{"cells": [3]}', '{"cells": [{"type": "x"}]}'])
def test_bad_files_raise_notebook_error(text):
    with pytest.raises(NotebookError):
        Notebook.loads(text)


def test_save_without_a_name_fails_and_leaves_no_temp_files(tmp_path):
    with pytest.raises(NotebookError):
        Notebook.new().save()
    Notebook.new().save(str(tmp_path / "b.cqlbook"))
    assert [p.name for p in tmp_path.iterdir()] == ["b.cqlbook"]


def test_export_script_turns_markdown_into_comments():
    notebook = Notebook(cells=[Cell(MARKDOWN, "Intro\n\nmore"), Cell(CODE, "let x = 1"), Cell(CODE, "  "), Cell(CODE, "x")])
    assert notebook.to_script() == "// Intro\n//\n// more\n\nlet x = 1\n\nx\n"


def test_extension_helper_and_ansi_stripping():
    assert is_notebook_path("Lab.CQLBOOK") and not is_notebook_path("lab.cql")
    assert EXTENSION == ".cqlbook"
    assert strip_ansi("\x1b[31mred\x1b[0m") == "red"


# --- kernel ---------------------------------------------------------------------------------------------------------------------------------
def test_kernel_keeps_state_between_cells_and_restarts():
    kernel = Kernel()
    try:
        assert kernel.run("let water_amount = 21").error is False
        result = kernel.run("water_amount + 1")
        assert "22" in strip_ansi(result.output) and result.count == 2
        kernel.restart()
        after = kernel.run("water_amount")
        assert after.error and after.count == 1
    finally:
        kernel.close()


def test_kernel_reports_errors_without_raising():
    kernel = Kernel()
    try:
        result = kernel.run("this_is_not_defined_anywhere + 1")
        assert result.error and strip_ansi(result.output).startswith("Error")
        assert kernel.run("1 + 1").error is False        # the session survives
    finally:
        kernel.close()


def test_kernel_runs_chemql_queries():
    kernel = Kernel()
    try:
        result = kernel.run('search elements symbol = "Fe" return name')
        assert not result.error and "Iron" in strip_ansi(result.output)
    finally:
        kernel.close()


def test_kernel_does_not_leak_into_the_next_kernel():
    first = Kernel()
    first.run("let leaked_value = 1")
    first.close()
    second = Kernel()
    try:
        assert second.run("leaked_value").error
    finally:
        second.close()


def test_run_notebook_fills_outputs_and_skips_markdown():
    notebook = Notebook(cells=[Cell(MARKDOWN, "hi"), Cell(CODE, "let a = 5"), Cell(CODE, "a * 2"), Cell(CODE, "")])
    kernel = run_notebook(notebook)
    kernel.close()
    assert notebook.cells[0].execution_count is None
    assert [c.execution_count for c in notebook.cells[1:]] == [1, 2, None]
    assert "10" in strip_ansi(notebook.cells[2].output)


# --- command line ---------------------------------------------------------------------------------------------------------------------------
def test_cli_run_writes_outputs_and_reports_failure(tmp_path, capsys):
    source = tmp_path / "in.cqlbook"
    Notebook(cells=[Cell(CODE, "let n = 4"), Cell(CODE, "n + 1")]).save(str(source))
    target = tmp_path / "out.cqlbook"
    assert main([str(source), "--run", "-o", str(target)]) == 0
    assert "5" in strip_ansi(Notebook.load(str(target)).cells[1].output)
    assert Notebook.load(str(source)).cells[1].output == ""        # input untouched with -o

    broken = tmp_path / "bad.cqlbook"
    Notebook(cells=[Cell(CODE, "undefined_name_here")]).save(str(broken))
    assert main([str(broken), "--run"]) == 1
    assert "error in In [1]" in capsys.readouterr().err


def test_cli_export_and_clear(tmp_path):
    book = tmp_path / "x.cqlbook"
    Notebook(cells=[Cell(CODE, "let a = 1", execution_count=1, output="done")]).save(str(book))
    script = tmp_path / "x.cql"
    assert main([str(book), "--export", str(script)]) == 0
    assert script.read_text(encoding="utf-8") == "let a = 1\n"
    assert main([str(book), "--clear"]) == 0
    assert Notebook.load(str(book)).cells[0].output == ""


def test_cli_rejects_bad_input(tmp_path, capsys):
    assert main([str(tmp_path / "missing.cqlbook"), "--run"]) == 1
    with pytest.raises(SystemExit):
        main(["--run"])
    with pytest.raises(SystemExit):
        main([str(tmp_path / "a.cqlbook"), "-o", "x"])


# --- interface (needs textual) --------------------------------------------------------------------------------------------------------------
def _tui():
    pytest.importorskip("textual")
    from chemql import cqlbook_tui
    return cqlbook_tui


def test_tui_runs_a_cell_and_saves_with_output(tmp_path):
    tui = _tui()
    path = tmp_path / "t.cqlbook"
    Notebook(cells=[Cell(CODE, "let k = 3\nk * 2")]).save(str(path))

    async def scenario():
        app = tui.CqlBook(str(path))
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            await pilot.press("ctrl+r")
            await pilot.pause()
            await pilot.pause()
            cell = app.query(tui.NotebookCell).first()
            assert cell.model.execution_count == 1 and "6" in strip_ansi(cell.model.output)
            assert app.dirty
            app.action_save()
            await pilot.pause()
            assert not app.dirty

    asyncio.run(scenario())
    assert "6" in strip_ansi(Notebook.load(str(path)).cells[0].output)


def test_tui_command_mode_insert_delete_undo_and_markdown(tmp_path):
    tui = _tui()

    async def scenario():
        app = tui.CqlBook(notebook=Notebook(cells=[Cell(CODE, "a")], path=str(tmp_path / "n.cqlbook")))
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            await pilot.press("escape", "b")
            await pilot.pause()
            assert len(app.query(tui.NotebookCell)) == 2
            await pilot.press("escape", "m")
            await pilot.pause()
            assert app.active_cell.is_markdown
            await pilot.press("escape", "d", "d")
            await pilot.pause()
            assert len(app.query(tui.NotebookCell)) == 1
            await pilot.press("z")
            await pilot.pause()
            assert len(app.query(tui.NotebookCell)) == 2

    asyncio.run(scenario())


def test_tui_unsaved_changes_guard_quit(tmp_path):
    tui = _tui()

    async def scenario():
        app = tui.CqlBook(notebook=Notebook(cells=[Cell(CODE, "")], path=str(tmp_path / "q.cqlbook")))
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            await pilot.press("x")
            await pilot.pause()
            assert app.dirty
            await pilot.press("ctrl+q")
            await pilot.pause()
            assert app.is_running              # first Ctrl+Q only warns
            await pilot.press("ctrl+q")

    asyncio.run(scenario())
