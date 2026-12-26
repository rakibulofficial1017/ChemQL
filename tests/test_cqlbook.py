"""Tests for CQLBook (`.cqlbook` notebooks): the file format, the kernel and the command line.

The Textual interface is exercised at the bottom and skipped when `textual` is not installed.
"""
import asyncio
import json
import os
import shutil
import threading
import time

import pytest

import chemql
from chemql.cqlbook import (
    CODE, EXTENSION, MARKDOWN, Cell, Kernel, Notebook, NotebookError, ansi_style_to_rich, chemql_line_fragments,
    is_notebook_path, main, resolve_notebook_path, rich_style_for_fragment, run_notebook, strip_ansi, token_style_table,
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


def test_saving_a_notebook_that_does_not_exist_yet(tmp_path):
    target = tmp_path / "new folder" / "deeper" / "lab.cqlbook"
    notebook = Notebook.new(str(target))                # nothing on disk: neither the file nor its folders
    assert not target.parent.exists()
    notebook.save()
    assert Notebook.load(str(target)).cells[0].source == ""


def test_names_without_an_extension_get_one(tmp_path):
    assert resolve_notebook_path("lab") == "lab" + EXTENSION
    assert resolve_notebook_path("lab.cqlbook") == "lab.cqlbook"
    assert resolve_notebook_path("") == ""
    existing = tmp_path / "plain"
    existing.write_text("{}", encoding="utf-8")
    assert resolve_notebook_path(str(existing)) == str(existing)     # an existing file is never renamed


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


# --- version --------------------------------------------------------------------------------------------------------------------------------
def test_version_is_1_9_0():
    assert chemql.__version__ == "1.10.1"
    assert Notebook.new().metadata["chemql_version"] == "1.10.1"


# --- running cells in the background: live output, input, interrupt --------------------------------------------------------------------------
def _start(kernel, source):
    """Run a cell in a thread, like the notebook does; returns (thread, result-holder)."""
    holder = {}
    thread = threading.Thread(target=lambda: holder.update(result=kernel.run(source)), daemon=True)
    thread.start()
    return thread, holder


def _wait_for(condition, timeout=8.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return False


PYTHON_INPUT_CELL = "[[[\nname = input('Name: ')\nprint('Hello', name)\n]]]"
PYTHON_SPIN_CELL = "[[[\nimport time\nprint('started', flush=True)\nwhile True:\n    time.sleep(0.01)\n]]]"


def test_output_is_readable_while_the_cell_runs():
    kernel = Kernel()
    try:
        thread, holder = _start(kernel, PYTHON_SPIN_CELL)
        assert _wait_for(lambda: "started" in kernel.current_output())
        assert kernel.running
        kernel.interrupt()
        thread.join(8)
        assert not thread.is_alive() and not kernel.running
    finally:
        kernel.close()


def test_interrupt_stops_python_code_and_the_session_survives():
    kernel = Kernel()
    try:
        kernel.run("let kept = 7")
        thread, holder = _start(kernel, PYTHON_SPIN_CELL)
        assert _wait_for(lambda: "started" in kernel.current_output())
        assert kernel.interrupt() is True
        thread.join(8)
        result = holder["result"]
        assert result.error and "Interrupted" in strip_ansi(result.output)
        assert "7" in strip_ansi(kernel.run("kept").output)       # state is intact
        assert kernel.interrupt() is False                        # nothing is running now
    finally:
        kernel.close()


def test_input_reaches_a_waiting_cell():
    kernel = Kernel()
    try:
        thread, holder = _start(kernel, PYTHON_INPUT_CELL)
        assert _wait_for(lambda: "Name:" in kernel.current_output())
        assert kernel.send_input("Ada") is True
        thread.join(8)
        output = strip_ansi(holder["result"].output)
        assert not holder["result"].error and "Hello Ada" in output
        assert kernel.send_input("late") is False                 # nothing is waiting any more
    finally:
        kernel.close()


def test_headless_kernel_never_waits_for_input():
    kernel = Kernel(interactive=False)
    try:
        result = kernel.run(PYTHON_INPUT_CELL)
        assert result.error and "EOF" in strip_ansi(result.output)
    finally:
        kernel.close()


def test_kernel_restores_stdin_input_and_ansi_after_a_run():
    import builtins
    import sys
    before = (sys.stdin, builtins.input, chemql.NO_ANSI, chemql.run_shell_command)
    kernel = Kernel()
    try:
        kernel.run("1 + 1")
        thread, _ = _start(kernel, PYTHON_SPIN_CELL)
        assert _wait_for(lambda: kernel.running)
        kernel.interrupt()
        thread.join(8)
    finally:
        kernel.close()
    assert (sys.stdin, builtins.input, chemql.NO_ANSI, chemql.run_shell_command) == before


posix_shell = pytest.mark.skipif(os.name == "nt" or not shutil.which("bash"), reason="needs bash and a POSIX PTY")


@posix_shell
def test_shell_blocks_can_read_typed_input():
    kernel = Kernel()
    try:
        thread, holder = _start(kernel, "```\nread -p 'value: ' v; echo got:$v\n```")
        assert _wait_for(lambda: "value:" in kernel.current_output())
        assert kernel.send_input("42")
        thread.join(10)
        assert "got:42" in strip_ansi(holder["result"].output)
    finally:
        kernel.close()


@posix_shell
def test_interrupt_stops_a_shell_command():
    kernel = Kernel()
    try:
        thread, holder = _start(kernel, "```\necho begin; sleep 30\n```")
        assert _wait_for(lambda: "begin" in kernel.current_output())
        start = time.monotonic()
        kernel.interrupt()
        thread.join(10)
        assert not thread.is_alive() and time.monotonic() - start < 8
        assert holder["result"].error and "Interrupted" in strip_ansi(holder["result"].output)
        assert "ok" in strip_ansi(kernel.run("```\necho ok\n```").output)    # the shell still works
    finally:
        kernel.close()


# --- syntax highlighting --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("spec, expected", [
    ("ansicyan", "cyan"), ("ansibrightcyan", "bright_cyan"), ("ansiyellow bold", "yellow bold"),
    ("#545454 bold underline", "#545454 bold underline"), ("#f80", "#ff8800"), ("ansipurple", "magenta"),
    ("ansigray", "white"), ("ansibrightblack", "bright_black"), ("italic", "italic"),
    ("ansidefault", ""), ("bg:ansired", "on red"), ("nonsense", ""),
])
def test_prompt_toolkit_styles_become_rich_styles(spec, expected):
    assert ansi_style_to_rich(spec) == expected


def test_fragment_styles_use_the_repl_colour_table():
    table = token_style_table()
    assert rich_style_for_fragment("class:command", table) == table["command"] != ""
    assert rich_style_for_fragment("class:variable class:interpolation", table).endswith("italic")
    assert rich_style_for_fragment("", table) == ""
    assert rich_style_for_fragment("class:no-such-class", table) == ""


def test_chemql_lexer_fragments_cover_every_character():
    text = 'search elements symbol = "Fe" // note\nlet x = 3\n'
    lines = chemql_line_fragments(text)
    assert ["".join(fragment for _, fragment in line) for line in lines] == text.split("\n")
    first = dict((fragment, style) for fragment, style in (item[::-1] for item in lines[0]))
    assert "class:command" in first["search"] and "class:string" in first['"Fe"']


# --- codecql knows .cqlbook -----------------------------------------------------------------------------------------------------------------
def test_codecql_labels_and_runs_notebooks():
    from chemql.codecql_keys import COMMAND_TITLES, DEFAULT_KEYMAP
    from chemql.codecql_model import language_for
    assert language_for("lab.cqlbook") == "ChemQL Notebook"
    assert "openNotebook" in COMMAND_TITLES and DEFAULT_KEYMAP["openNotebook"]
    config = json.loads((__import__("pathlib").Path(chemql.__file__).parent / "highlighting.json").read_text("utf-8"))
    assert config[".cqlbook"]["run-command"] == "chemql notebook $absoluteName --run --no-save"


def test_cli_no_save_prints_outputs_and_leaves_the_file(tmp_path, capsys):
    path = tmp_path / "p.cqlbook"
    Notebook(cells=[Cell(CODE, "let q = 6"), Cell(CODE, "q * 7")]).save(str(path))
    before = path.read_text(encoding="utf-8")
    assert main([str(path), "--run", "--no-save"]) == 0
    printed = capsys.readouterr().out
    assert "In [2]:" in printed and "42" in printed
    assert path.read_text(encoding="utf-8") == before
    with pytest.raises(SystemExit):
        main([str(path), "--run", "--no-save", "-o", str(tmp_path / "x")])
    with pytest.raises(SystemExit):
        main([str(path), "--no-save"])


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


def test_tui_editor_colours_chemql_and_codecql_runs_notebooks():
    tui = _tui()
    from chemql.codecql_tui import DEFAULT_RUN_COMMANDS

    async def scenario():
        app = tui.CqlBook(notebook=Notebook(cells=[Cell(CODE, "search elements")], path=None))
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            editor = app.query_one("#editor", tui.CqlEditor)
            line = editor.get_line(0)
            assert line.plain == "search elements"
            assert any(span.style for span in line.spans)          # `search` is a command: it got a colour

    asyncio.run(scenario())
    assert DEFAULT_RUN_COMMANDS[".cqlbook"].endswith("--run --no-save")


def test_tui_stop_button_and_stdin_row_exist(tmp_path):
    tui = _tui()

    async def scenario():
        app = tui.CqlBook(notebook=Notebook(cells=[Cell(CODE, PYTHON_INPUT_CELL)], path=None))
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            assert app.query_one("#btn-stop") is not None
            await pilot.press("ctrl+r")                             # starts the cell; it waits for input
            assert await _async_wait(lambda: "Name:" in app.kernel.current_output())
            await pilot.pause(0.7)                                  # the stdin row appears after a moment
            assert app.query_one("#stdin-row").display
            app.query_one("#stdin-input").value = "Ada"
            await pilot.press("enter")
            assert await _async_wait(lambda: not app.running)
            assert "Hello Ada" in strip_ansi(app.query(tui.NotebookCell).first().model.output)
            assert not app.query_one("#stdin-row").display

    asyncio.run(scenario())


async def _async_wait(condition, timeout=8.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        await asyncio.sleep(0.05)
    return False


def test_tui_new_notebook_file_is_unsaved_until_ctrl_s(tmp_path):
    tui = _tui()
    target = tmp_path / "fresh"                         # no extension, no file

    async def scenario():
        app = tui.CqlBook(str(target))
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            assert app.notebook.path == str(target) + EXTENSION and app.dirty
            await pilot.press("ctrl+s")
            await pilot.pause()
            assert not app.dirty

    asyncio.run(scenario())
    assert (tmp_path / "fresh.cqlbook").exists()
