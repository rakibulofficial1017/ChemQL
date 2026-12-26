"""CQLBook: the model behind ChemQL's notebooks (`.cqlbook` files).

This module has no terminal or Textual dependency, so it can be tested and reused on its own:

* `Cell` / `Notebook`   the document: an ordered list of code and Markdown cells
* `Notebook.load/save`  the `.cqlbook` file format (plain JSON, easy to diff and to hand-edit)
* `Kernel`              runs ChemQL source cell by cell in one persistent session

The terminal front end lives in `cqlbook_tui`.

File format (UTF-8 JSON)::

    {
      "format": "cqlbook",
      "version": 1,
      "metadata": {"language": "chemql", "chemql_version": "1.10.0"},
      "cells": [
        {"type": "markdown", "source": "# Title"},
        {"type": "code", "source": "search elements symbol = \\"Fe\\"",
         "execution_count": 1, "output": "Fe (Iron)", "error": false}
      ]
    }

`source` may also be written as a list of lines.  Outputs keep their ANSI colours so a saved
notebook looks the same when it is reopened.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from typing import Optional

EXTENSION = ".cqlbook"
FORMAT_NAME = "cqlbook"
FORMAT_VERSION = 1

CODE = "code"
MARKDOWN = "markdown"
CELL_TYPES = (CODE, MARKDOWN)

_ANSI_RE = re.compile(r"\x1B\][^\x07]*(?:\x07|\x1B\\)|\x1B(?:\[[0-?]*[ -/]*[@-~]|[@-_])")


class NotebookError(Exception):
    """A `.cqlbook` file could not be read or written."""


def strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", str(text))


# --- document -------------------------------------------------------------------------------------------------------------------------------------
@dataclass
class Cell:
    """One notebook cell.  Code cells carry the output of their last run."""

    type: str = CODE
    source: str = ""
    execution_count: Optional[int] = None
    output: str = ""            # stdout + stderr of the last run, ANSI sequences included
    error: bool = False         # the last run ended with an error

    def __post_init__(self) -> None:
        if self.type not in CELL_TYPES:
            raise NotebookError(f"unknown cell type {self.type!r}")

    @property
    def is_markdown(self) -> bool:
        return self.type == MARKDOWN

    def clear_output(self) -> None:
        self.execution_count = None
        self.output = ""
        self.error = False

    def to_dict(self, include_outputs: bool = True) -> dict:
        data: dict = {"type": self.type, "source": self.source}
        if self.type == CODE and include_outputs:
            if self.execution_count is not None:
                data["execution_count"] = self.execution_count
            if self.output:
                data["output"] = self.output
            if self.error:
                data["error"] = True
        return data

    @classmethod
    def from_dict(cls, data: object) -> "Cell":
        if not isinstance(data, dict):
            raise NotebookError("every cell must be a JSON object")
        kind = data.get("type", CODE)
        if kind == "md":
            kind = MARKDOWN
        source = data.get("source", "")
        if isinstance(source, list):
            source = "".join(str(part) for part in source)
        if not isinstance(source, str):
            raise NotebookError("a cell's `source` must be a string or a list of strings")
        count = data.get("execution_count")
        if not isinstance(count, int) or isinstance(count, bool):
            count = None
        output = data.get("output", "")
        if isinstance(output, list):
            output = "".join(str(part) for part in output)
        return cls(
            type=kind, source=source,
            execution_count=count if kind == CODE else None,
            output=output if (kind == CODE and isinstance(output, str)) else "",
            error=bool(data.get("error", False)) if kind == CODE else False,
        )


@dataclass
class Notebook:
    cells: list[Cell] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)
    path: Optional[str] = None

    # --- construction -----------------------------------------------------------------------------------------------------------------------
    @classmethod
    def new(cls, path: Optional[str] = None) -> "Notebook":
        return cls(cells=[Cell(CODE, "")], metadata=_default_metadata(), path=path)

    @classmethod
    def welcome(cls, path: Optional[str] = None) -> "Notebook":
        """The notebook a brand-new session opens with."""
        return cls(
            cells=[
                Cell(MARKDOWN, "# ChemQL notebook\n\nRun a cell with **Shift+Enter**. "
                               "Press **F1** for the shortcut list."),
                Cell(CODE, 'search elements symbol = "Fe" return name symbol number'),
                Cell(CODE, "balance H2 + O2 -> H2O"),
            ],
            metadata=_default_metadata(), path=path,
        )

    @classmethod
    def loads(cls, text: str, path: Optional[str] = None) -> "Notebook":
        if not text.strip():
            return cls.new(path)
        try:
            data = json.loads(text)
        except json.JSONDecodeError as error:
            raise NotebookError(f"not a valid {EXTENSION} file: {error}") from None
        if not isinstance(data, dict) or data.get("format", FORMAT_NAME) != FORMAT_NAME:
            raise NotebookError(f"not a {EXTENSION} notebook")
        version = data.get("version", FORMAT_VERSION)
        if not isinstance(version, int) or version > FORMAT_VERSION:
            raise NotebookError(
                f"this notebook uses format version {version}; this ChemQL understands up to {FORMAT_VERSION}")
        raw_cells = data.get("cells", [])
        if not isinstance(raw_cells, list):
            raise NotebookError("`cells` must be a list")
        metadata = data.get("metadata", {})
        notebook = cls(
            cells=[Cell.from_dict(item) for item in raw_cells],
            metadata=metadata if isinstance(metadata, dict) else {},
            path=path,
        )
        if not notebook.cells:
            notebook.cells.append(Cell(CODE, ""))
        return notebook

    @classmethod
    def load(cls, path: str) -> "Notebook":
        try:
            with open(path, "r", encoding="utf-8") as handle:
                text = handle.read()
        except OSError as error:
            raise NotebookError(f"cannot read {path}: {error.strerror or error}") from None
        return cls.loads(text, os.path.abspath(path))

    # --- serialisation ----------------------------------------------------------------------------------------------------------------------
    def dumps(self, include_outputs: bool = True) -> str:
        metadata = {**_default_metadata(), **self.metadata}
        data = {
            "format": FORMAT_NAME,
            "version": FORMAT_VERSION,
            "metadata": metadata,
            "cells": [cell.to_dict(include_outputs) for cell in self.cells],
        }
        return json.dumps(data, indent=2, ensure_ascii=False) + "\n"

    def save(self, path: Optional[str] = None, include_outputs: bool = True) -> str:
        """Write the notebook atomically (temp file + rename); returns the path written."""
        target = os.path.abspath(path or self.path or "")
        if not path and not self.path:
            raise NotebookError("this notebook has no file name yet")
        directory = os.path.dirname(target) or "."
        try:
            handle, temp_path = tempfile.mkstemp(prefix=".cqlbook-", suffix=".tmp", dir=directory)
            try:
                with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
                    stream.write(self.dumps(include_outputs))
                os.replace(temp_path, target)
            except BaseException:
                with contextlib.suppress(OSError):
                    os.unlink(temp_path)
                raise
        except OSError as error:
            raise NotebookError(f"cannot write {target}: {error.strerror or error}") from None
        self.path = target
        return target

    # --- export -----------------------------------------------------------------------------------------------------------------------------
    def to_script(self) -> str:
        """The code cells as one `.cql` script (Markdown cells become `//` comments)."""
        parts: list[str] = []
        for cell in self.cells:
            if cell.is_markdown:
                parts.append("\n".join(("// " + line).rstrip() for line in cell.source.splitlines()))
            elif cell.source.strip():
                parts.append(cell.source.rstrip())
        return "\n\n".join(parts) + "\n"


def _default_metadata() -> dict:
    try:
        from . import __version__
    except Exception:                                   # noqa: BLE001 - metadata is best effort
        __version__ = "unknown"
    return {"language": "chemql", "chemql_version": __version__}


def is_notebook_path(path: str) -> bool:
    return os.path.splitext(path or "")[1].casefold() == EXTENSION


# --- kernel ---------------------------------------------------------------------------------------------------------------------------------------
@dataclass
class ExecutionResult:
    count: int
    output: str             # ANSI text
    error: bool
    seconds: float


class Kernel:
    """A persistent ChemQL session: variables, functions and loaded packages survive between cells.

    ChemQL keeps its session in module globals, so there is one kernel per process.  `restart()`
    puts everything back to how it was when the kernel started (it uses ChemQL's own
    `_isolated_state()` snapshot), and `Kernel.run` is serialised with a lock.
    """

    _lock = threading.RLock()

    def __init__(self) -> None:
        self.count = 0
        self._stack: Optional[contextlib.ExitStack] = None
        self._open()

    # --- lifecycle --------------------------------------------------------------------------------------------------------------------------
    @staticmethod
    def _chemql():
        import chemql                                   # imported late: it pulls in pandas, prompt_toolkit...
        return chemql

    def _open(self) -> None:
        chemql = self._chemql()
        self._stack = contextlib.ExitStack()
        self._stack.enter_context(chemql._isolated_state())

    def restart(self) -> None:
        with self._lock:
            self.close()
            self.count = 0
            self._open()

    def close(self) -> None:
        if self._stack is not None:
            self._stack.close()
            self._stack = None

    # --- execution --------------------------------------------------------------------------------------------------------------------------
    def run(self, source: str) -> ExecutionResult:
        """Run one cell.  Never raises: errors come back as red text with `error=True`."""
        with self._lock:
            chemql = self._chemql()
            self.count += 1
            count = self.count
            out, err = io.StringIO(), io.StringIO()
            failed = False
            start = time.perf_counter()
            previous_ansi = chemql.NO_ANSI
            previous_stdin = sys.stdin
            chemql._set_no_ansi(False)
            sys.stdin = io.StringIO("")                 # a cell can never block waiting for the terminal
            try:
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    try:
                        chemql.process_lines(source.splitlines())
                    except KeyboardInterrupt:
                        failed = True
                        print("\033[31mInterrupted\033[0m")
                    except SystemExit:
                        pass                            # `exit` inside a cell must not close the notebook
                    except Exception as error:          # noqa: BLE001 - shown to the user, like the REPL
                        failed = True
                        message = _format_error(chemql, error)
                        print(f"\033[31m{message}\033[0m")
            finally:
                sys.stdin = previous_stdin
                chemql._set_no_ansi(previous_ansi)
            seconds = time.perf_counter() - start
            text = out.getvalue()
            stderr_text = err.getvalue()
            if stderr_text:
                text = (text.rstrip("\n") + "\n" if text else "") + f"\033[31m{stderr_text.rstrip(chr(10))}\033[0m"
            return ExecutionResult(count, text.rstrip("\n"), failed, seconds)


def _format_error(chemql, error: BaseException) -> str:
    builtin_error = getattr(chemql, "ChemQLBuiltinError", ())
    if builtin_error and isinstance(error, builtin_error):
        return f"Error: {type(error).__name__}: {error}"
    return f"Error: {error}"


def run_notebook(notebook: Notebook, kernel: Optional[Kernel] = None) -> Kernel:
    """Run every code cell of `notebook` top to bottom (headless); returns the kernel used."""
    kernel = kernel or Kernel()
    for cell in notebook.cells:
        if cell.is_markdown or not cell.source.strip():
            continue
        result = kernel.run(cell.source)
        cell.execution_count, cell.output, cell.error = result.count, result.output, result.error
    return kernel


# --- command line ---------------------------------------------------------------------------------------------------------------------------------
def build_parser():
    import argparse
    parser = argparse.ArgumentParser(
        prog="cqlbook",
        description="Open, run and export ChemQL notebooks (.cqlbook files).",
    )
    parser.add_argument("-V", "--version", action="version", version="cqlbook 1.0.0")
    parser.add_argument("file", nargs="?", help="notebook to open (created on first save if it does not exist)")
    parser.add_argument("--run", action="store_true",
                        help="run every cell without opening the interface and save the outputs")
    parser.add_argument("-o", "--output", metavar="FILE",
                        help="with --run: write the executed notebook here instead of overwriting the input")
    parser.add_argument("--export", metavar="FILE", help="write the code cells to a .cql script and exit")
    parser.add_argument("--clear", action="store_true", help="remove all saved outputs from the notebook and exit")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    arguments = parser.parse_args(argv)
    headless = arguments.run or arguments.export or arguments.clear
    if headless and not arguments.file:
        parser.error("--run, --export and --clear need a notebook file")
    if arguments.output and not arguments.run:
        parser.error("-o/--output only works with --run")

    if headless:
        try:
            notebook = Notebook.load(arguments.file)
            if arguments.export:
                with open(arguments.export, "w", encoding="utf-8", newline="\n") as handle:
                    handle.write(notebook.to_script())
            if arguments.clear:
                for cell in notebook.cells:
                    cell.clear_output()
                notebook.save()
            if arguments.run:
                kernel = run_notebook(notebook)
                kernel.close()
                notebook.save(arguments.output)
                for cell in notebook.cells:
                    if cell.error:
                        print(f"error in In [{cell.execution_count}]: {strip_ansi(cell.output)}", file=sys.stderr)
                        return 1
        except (NotebookError, OSError) as error:
            print(f"cqlbook: {error}", file=sys.stderr)
            return 1
        return 0

    try:
        from . import cqlbook_tui
    except ImportError as error:
        if (getattr(error, "name", "") or "").split(".")[0] not in ("textual", "rich"):
            raise
        print("cqlbook: the Textual library is required for the notebook interface.\n"
              "         Install it with:  pip install textual", file=sys.stderr)
        return 1
    try:
        app = cqlbook_tui.CqlBook(arguments.file)
    except NotebookError as error:
        print(f"cqlbook: {error}", file=sys.stderr)
        return 1
    app.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
