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
      "metadata": {"language": "chemql", "chemql_version": "1.10.4"},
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
import builtins
import json
import os
import queue
import re
import select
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
            os.makedirs(directory, exist_ok=True)       # saving into a folder that does not exist yet creates it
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


def resolve_notebook_path(path: str) -> str:
    """The file a name given on the command line or in a save prompt refers to.

    An existing path is used as is.  Otherwise `.cqlbook` is added when the name does not already end
    with it, so `cqlbook lab` opens `lab.cqlbook` if that exists and creates it if it does not.
    """
    if not path or os.path.exists(path) or is_notebook_path(path):
        return path
    return path + EXTENSION


def is_notebook_path(path: str) -> bool:
    return os.path.splitext(path or "")[1].casefold() == EXTENSION


# --- syntax highlighting --------------------------------------------------------------------------------------------------------------------------
# Colours for the REPL lexer's token classes.  Used if prompt_toolkit's style table cannot be read.
FALLBACK_TOKEN_STYLES = {
    "command": "ansicyan", "terminalcommand": "ansipurple", "comment": "#545454 bold underline",
    "source": "ansiblue", "key": "ansimagenta", "operator": "ansiyellow", "string": "ansigreen",
    "number": "ansimagenta", "control": "ansired", "python": "ansibrightcyan",
    "condition": "ansibrightyellow", "variable": "ansibrightgreen", "struct": "ansibrightblue bold",
    "record": "ansicyan bold", "enum": "ansimagenta bold", "function": "ansiyellow bold",
    "macro": "ansimagenta bold", "definition": "ansibrightmagenta", "interpolation": "italic",
    "mathcommand": "ansibrightcyan", "mathsymbol": "ansibrightmagenta", "mathenv": "ansibrightyellow bold",
    "mathfunction": "ansiyellow bold", "mathconstant": "ansibrightred", "mathkeyword": "ansicyan",
    "mathunknown": "ansired underline", "mathdollar": "#888888 bold", "delimiter": "#a0a0a0",
}

_ANSI_NAME = re.compile(r"(bg:)?ansi(bright)?([a-z]+)")
_HEX_SHORT = re.compile(r"(bg:)?#([0-9a-fA-F])([0-9a-fA-F])([0-9a-fA-F])")
_HEX_LONG = re.compile(r"(bg:)?#[0-9a-fA-F]{6}")
_ATTRIBUTES = {"bold", "italic", "underline", "reverse", "strike", "blink"}
_COLOUR_NAMES = {"black", "red", "green", "yellow", "blue", "magenta", "cyan", "white"}


def ansi_style_to_rich(spec: str) -> str:
    """Translate a prompt_toolkit style string ("ansicyan bold", "#545454") into a Rich one."""
    parts: list[str] = []
    for token in spec.split():
        if token in _ATTRIBUTES:
            parts.append(token)
            continue
        match = _ANSI_NAME.fullmatch(token)
        if match:
            background, bright, name = match.groups()
            if name == "default":
                continue
            if name == "purple":
                name = "magenta"
            elif name == "gray" or name == "grey":
                name, bright = "white", None
            if name not in _COLOUR_NAMES:
                continue
            colour = ("bright_" if bright else "") + name
            parts.append(("on " if background else "") + colour)
            continue
        short = _HEX_SHORT.fullmatch(token)
        if short:
            background, r, g, b = short.groups()
            parts.append(("on " if background else "") + f"#{r}{r}{g}{g}{b}{b}")
        elif _HEX_LONG.fullmatch(token):
            parts.append(("on " + token[3:]) if token.startswith("bg:") else token)
    return " ".join(parts)


def token_style_table() -> dict:
    """Token class -> Rich style string, taken from the REPL's own colour scheme when available."""
    table = {name: ansi_style_to_rich(spec) for name, spec in FALLBACK_TOKEN_STYLES.items()}
    try:
        from . import chemql_style
        for names, spec in getattr(chemql_style, "style_rules", []):
            for name in str(names).split():
                table[name.lstrip(".")] = ansi_style_to_rich(spec)
    except Exception:                                   # noqa: BLE001 - highlighting is cosmetic
        pass
    return table


def rich_style_for_fragment(style: str, table: dict) -> str:
    """Rich style for one lexer fragment such as "class:command" or "class:variable class:interpolation"."""
    parts = []
    for token in style.split():
        if token.startswith("class:"):
            found = table.get(token[6:], "")
        else:
            found = ansi_style_to_rich(token)
        if found:
            parts.append(found)
    return " ".join(parts)


def chemql_line_fragments(text: str) -> list:
    """Lex `text` with ChemQL's REPL lexer: a list (one per line) of [(style, fragment), ...]."""
    from prompt_toolkit.document import Document
    from . import ChemqlLexer
    document = Document(text)
    get_line = ChemqlLexer().lex_document(document)
    return [list(get_line(number)) for number in range(document.line_count)]


# --- kernel ---------------------------------------------------------------------------------------------------------------------------------------
@dataclass
class ExecutionResult:
    count: int
    output: str             # ANSI text
    error: bool
    seconds: float


class _LiveBuffer(io.StringIO):
    """Collects a cell's output while it runs, so another thread can show it as it grows."""

    def __init__(self) -> None:
        super().__init__()
        self._guard = threading.Lock()
        self.stderr = _RedWriter(self)

    def write(self, text: str) -> int:
        with self._guard:
            return super().write(text)

    def snapshot(self) -> str:
        with self._guard:
            return self.getvalue()


class _RedWriter:
    """stderr for a cell: same buffer as stdout (so the order is kept), shown in red."""

    encoding = "utf-8"

    def __init__(self, buffer: _LiveBuffer) -> None:
        self._buffer = buffer

    def write(self, text: str) -> int:
        if text:
            self._buffer.write(f"\033[31m{text}\033[0m")
        return len(text)

    def flush(self) -> None:
        pass

    def isatty(self) -> bool:
        return False


class _Stdin:
    """What a running cell reads from: lines typed in the notebook while the cell runs.

    On POSIX it is backed by a pipe, so ChemQL's shell blocks (which forward `sys.stdin`'s file
    descriptor to the shell's terminal) can receive input too.  `interactive=False` is an empty
    stream: reads end at once with EOF, so a headless run can never hang waiting for input.
    """

    encoding = "utf-8"

    def __init__(self, interactive: bool) -> None:
        self.interactive = interactive
        self._buffer = b""
        self._closed = False
        self._interrupted = threading.Event()
        self._read_fd = self._write_fd = None
        self._queue: Optional[queue.Queue] = None
        if interactive:
            if os.name == "nt":
                self._queue = queue.Queue()
            else:
                self._read_fd, self._write_fd = os.pipe()

    # file-like surface
    def isatty(self) -> bool:
        return self._read_fd is not None

    def fileno(self) -> int:
        if self._read_fd is None:
            raise io.UnsupportedOperation("fileno")
        return self._read_fd

    def readable(self) -> bool:
        return True

    def writable(self) -> bool:
        return False

    def readline(self, size: int = -1) -> str:
        while True:
            newline = self._buffer.find(b"\n")
            if newline >= 0:
                line, self._buffer = self._buffer[:newline + 1], self._buffer[newline + 1:]
                return line.decode("utf-8", "replace")
            if self._interrupted.is_set():
                raise KeyboardInterrupt
            if self._closed or not self.interactive:
                rest, self._buffer = self._buffer, b""
                return rest.decode("utf-8", "replace")
            self._buffer += self._read_chunk(0.1)

    def read(self, size: int = -1) -> str:
        parts = []
        while True:
            line = self.readline()
            if not line:
                return "".join(parts)
            parts.append(line)

    def __iter__(self):
        return iter(self.readline, "")

    # feeding and shutting down
    def _read_chunk(self, timeout: float) -> bytes:
        if self._queue is not None:
            try:
                return self._queue.get(timeout=timeout)
            except queue.Empty:
                return b""
        try:
            ready, _, _ = select.select([self._read_fd], [], [], timeout)
            return os.read(self._read_fd, 4096) if ready else b""
        except (OSError, ValueError):
            self._closed = True
            return b""

    def feed(self, text: str) -> bool:
        if not self.interactive or self._closed:
            return False
        data = text.encode("utf-8")
        try:
            if self._queue is not None:
                self._queue.put(data)
            else:
                os.write(self._write_fd, data)
        except OSError:
            return False
        return True

    def interrupt(self) -> None:
        self._interrupted.set()

    def close(self) -> None:
        self._closed = True
        for name in ("_read_fd", "_write_fd"):
            descriptor = getattr(self, name)
            if descriptor is not None:
                with contextlib.suppress(OSError):
                    os.close(descriptor)
                setattr(self, name, None)


def _raise_in_thread(thread_id: int, exception) -> None:
    """Ask Python to raise `exception` in another thread (None cancels one still pending)."""
    import ctypes
    ctypes.pythonapi.PyThreadState_SetAsyncExc(
        ctypes.c_ulong(thread_id), ctypes.py_object(exception) if exception is not None else None)


class Kernel:
    """A persistent ChemQL session: variables, functions and loaded packages survive between cells.

    ChemQL keeps its session in module globals, so there is one kernel per process.  `restart()`
    puts everything back to how it was when the kernel started (it uses ChemQL's own
    `_isolated_state()` snapshot), and `run` is serialised with a lock.

    While `run` is busy in one thread, another thread may:

    * `current_output()`  read what the cell has printed so far
    * `send_input(text)`  answer `input()`, `sys.stdin` reads and shell programs that wait for typing
    * `interrupt()`       stop the cell: a KeyboardInterrupt in Python code, Ctrl-C into a shell
                          command (a second call kills a shell command that ignores Ctrl-C)

    `interactive=False` (headless runs) gives cells an empty stdin, so `input()` fails with EOFError
    instead of waiting for someone to type.
    """

    _lock = threading.RLock()

    def __init__(self, interactive: bool = True) -> None:
        self.interactive = interactive
        self.count = 0
        self._stack: Optional[contextlib.ExitStack] = None
        self._state = threading.Lock()              # guards the fields below; never held while a cell runs
        self._thread_id: Optional[int] = None
        self._buffer: Optional[_LiveBuffer] = None
        self._stdin: Optional[_Stdin] = None
        self._in_shell = False
        self._stop_requested = False
        self._saved: Optional[tuple] = None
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

    # --- talking to a running cell ----------------------------------------------------------------------------------------------------------
    @property
    def running(self) -> bool:
        return self._thread_id is not None

    def current_output(self) -> str:
        """Everything the running (or last) cell has printed so far, ANSI sequences included."""
        buffer = self._buffer
        return buffer.snapshot() if buffer is not None else ""

    def send_input(self, text: str) -> bool:
        """Type a line into the running cell.  False if nothing is running or input is not available."""
        line = text.rstrip("\r\n") + "\n"
        with self._state:
            if self._thread_id is None or self._stdin is None or self._buffer is None:
                return False
            if not self._stdin.feed(line):
                return False
            self._buffer.write(line)                    # echo: the terminal echo of a real console
            return True

    def interrupt(self) -> bool:
        """Stop the running cell.  Returns False when nothing is running."""
        chemql = self._chemql()
        with self._state:
            if self._thread_id is None:
                return False
            if self._stdin is not None:
                self._stdin.interrupt()
            master_fd = getattr(chemql, "_shell_master_fd", None)
            if self._in_shell and master_fd is not None:
                if self._stop_requested:                # Ctrl-C did not end it: kill the shell
                    process = getattr(chemql, "_shell_process", None)
                    with contextlib.suppress(Exception):
                        if process is not None:
                            process.kill()
                else:
                    self._stop_requested = True
                    with contextlib.suppress(OSError):
                        os.write(master_fd, b"\x03")
                return True
            self._stop_requested = True
            _raise_in_thread(self._thread_id, KeyboardInterrupt)
            return True

    # --- execution --------------------------------------------------------------------------------------------------------------------------
    def run(self, source: str) -> ExecutionResult:
        """Run one cell.  Never raises: errors come back as red text with `error=True`."""
        with self._lock:
            chemql = self._chemql()
            self.count += 1
            count = self.count
            buffer = _LiveBuffer()
            stdin = _Stdin(self.interactive)
            failed = False
            start = time.perf_counter()
            with self._state:
                self._buffer, self._stdin = buffer, stdin
                self._in_shell = False
                self._stop_requested = False
                self._thread_id = threading.get_ident()
            try:
                self._install(chemql, stdin)
                with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer.stderr):
                    try:
                        chemql.process_lines(source.splitlines())
                    except KeyboardInterrupt:
                        failed = True
                        print("\033[31mInterrupted\033[0m")
                    except SystemExit:
                        pass                            # `exit` inside a cell must not close the notebook
                    except Exception as error:          # noqa: BLE001 - shown to the user, like the REPL
                        failed = True
                        print(f"\033[31m{_format_error(chemql, error)}\033[0m")
                plain_output = strip_ansi(buffer.snapshot())
                if re.search(r"(?m)^Error:\s*Unknown command\b", plain_output):
                    failed = True
            except KeyboardInterrupt:                   # an interrupt that landed outside the guarded block
                failed = True
                buffer.write("\033[31mInterrupted\033[0m")
            finally:
                for _ in range(3):                      # a late interrupt may hit the clean-up itself
                    try:
                        self._cleanup(chemql, stdin)
                        break
                    except KeyboardInterrupt:
                        failed = True
            return ExecutionResult(count, buffer.snapshot().rstrip("\n"), failed, time.perf_counter() - start)

    def _install(self, chemql, stdin: _Stdin) -> None:
        """Point ChemQL, `sys.stdin` and `input()` at this run (undone by `_cleanup`)."""
        original_shell = getattr(chemql, "run_shell_command", None)
        self._saved = (chemql.NO_ANSI, sys.stdin, builtins.input, original_shell)
        chemql._set_no_ansi(False)
        sys.stdin = stdin
        builtins.input = self._input
        if original_shell is not None:
            def run_shell_command(command, _original=original_shell):
                self._in_shell = True
                try:
                    result = _original(command)
                finally:
                    self._in_shell = False
                if self._stop_requested:                # the command was interrupted: end the whole cell
                    raise KeyboardInterrupt
                return result
            chemql.run_shell_command = run_shell_command

    def _cleanup(self, chemql, stdin: _Stdin) -> None:
        with self._state:
            thread_id, self._thread_id = self._thread_id, None
        if thread_id is not None:
            _raise_in_thread(thread_id, None)           # drop an interrupt that arrived too late
        saved, self._saved = self._saved, None
        if saved is not None:
            no_ansi, old_stdin, old_input, old_shell = saved
            chemql._set_no_ansi(no_ansi)
            sys.stdin = old_stdin
            builtins.input = old_input
            if old_shell is not None:
                chemql.run_shell_command = old_shell
        stdin.close()

    @staticmethod
    def _input(prompt: object = "") -> str:
        if prompt:
            sys.stdout.write(str(prompt))
        line = sys.stdin.readline()
        if line == "":
            raise EOFError("EOF when reading a line")
        return line.rstrip("\r\n")


def _format_error(chemql, error: BaseException) -> str:
    builtin_error = getattr(chemql, "ChemQLBuiltinError", ())
    if builtin_error and isinstance(error, builtin_error):
        return f"Error: {type(error).__name__}: {error}"
    return f"Error: {error}"


def run_notebook(notebook: Notebook, kernel: Optional[Kernel] = None) -> Kernel:
    """Run every code cell of `notebook` top to bottom (headless); returns the kernel used."""
    kernel = kernel or Kernel(interactive=False)
    for cell in notebook.cells:
        if cell.is_markdown or not cell.source.strip():
            continue
        result = kernel.run(cell.source)
        cell.execution_count, cell.output, cell.error = result.count, result.output, result.error
    return kernel


# --- command line ---------------------------------------------------------------------------------------------------------------------------------
def _chemql_version() -> str:
    try:
        from . import __version__
        return __version__
    except Exception:                                   # noqa: BLE001
        return "unknown"


def build_parser():
    import argparse
    parser = argparse.ArgumentParser(
        prog="cqlbook",
        description="Open, run and export ChemQL notebooks (.cqlbook files).",
    )
    parser.add_argument("-V", "--version", action="version", version="cqlbook " + _chemql_version())
    parser.add_argument("file", nargs="?", help="notebook to open (created on first save if it does not exist)")
    parser.add_argument("--run", action="store_true",
                        help="run every cell without opening the interface and save the outputs")
    parser.add_argument("-o", "--output", metavar="FILE",
                        help="with --run: write the executed notebook here instead of overwriting the input")
    parser.add_argument("--no-save", action="store_true",
                        help="with --run: print each cell's output and leave the file untouched")
    parser.add_argument("--export", metavar="FILE", help="write the code cells to a .cql script and exit")
    parser.add_argument("--clear", action="store_true", help="remove all saved outputs from the notebook and exit")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    arguments = parser.parse_args(argv)
    if arguments.file:
        arguments.file = resolve_notebook_path(arguments.file)
    headless = arguments.run or arguments.export or arguments.clear
    if headless and not arguments.file:
        parser.error("--run, --export and --clear need a notebook file")
    if (arguments.output or arguments.no_save) and not arguments.run:
        parser.error("-o/--output and --no-save only work with --run")
    if arguments.output and arguments.no_save:
        parser.error("-o/--output and --no-save cannot be combined")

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
                if arguments.no_save:
                    for cell in notebook.cells:
                        if cell.execution_count is not None:
                            print(f"In [{cell.execution_count}]:\n{cell.source.rstrip()}")
                            if cell.output:
                                print(f"Out[{cell.execution_count}]:\n{strip_ansi(cell.output)}")
                            print()
                else:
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
