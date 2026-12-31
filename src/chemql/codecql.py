"""CodecQL: ChemQL's terminal code editor, built on Textual and modelled on VS Code.

    codecql [file ...]          open files (none: the Welcome screen)
    codecql --classic file      the basic raw-terminal editor (also used if Textual is missing)

The editor is split in four layers so most of it can be tested without a terminal:

* `codecql_model`   the text buffer: cursors, multi-cursor, undo, find/replace, line commands
* `codecql_keys`    VS Code's key bindings, chords and the command table
* `codecql_render`  painting: syntax colours, selections, themes, tab and status bars
* `codecql_tui`     the Textual widgets that tie those together

This module only parses the command line and picks the front end.  The helpers the old
editor exposed (highlighting, search-query parsing, clipboard) are re-exported for
compatibility; `Editor` (the basic editor) loads on demand.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from .codecql_text import (  # noqa: F401  (public helpers, re-exported)
    COLOR_STYLES, COMMANDS, HIGHLIGHT_STYLES, TOKEN_RE, UI_STYLES, _parse_search_query,
    _read_system_clipboard, _write_system_clipboard, apply_syntax_highlighting, compute_diagnostics,
    load_color_styles, load_highlighting_profiles, parse_highlight_style,
)

VERSION = "2.0.0"


def multiline_input_needs_more(text):
    from . import multiline_input_needs_more as helper
    return helper(text)


def __getattr__(name: str):
    """`codecql.Editor` is the classic editor; it is only imported when asked for."""
    if name == "Editor":
        from .codecql_legacy import Editor
        return Editor
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="codecql",
        description="Open and edit ChemQL source files in a VS Code-style terminal editor.",
    )
    parser.add_argument("-V", "--version", action="version", version=f"codecql {VERSION}")
    parser.add_argument("files", nargs="*", help="files to open")
    parser.add_argument("--main-highlighting", action="store_true",
                        help="Open CodecQL's main highlighting configuration")
    parser.add_argument("--local-highlighting", action="store_true",
                        help="Open the current directory's highlighting configuration")
    parser.add_argument("--classic", action="store_true",
                        help="Use the basic raw-terminal editor instead of the Textual one")
    parser.add_argument("--light", action="store_true", help="Start with the Light+ colour theme")
    return parser


def _textual_missing(error: ImportError) -> bool:
    return (getattr(error, "name", "") or "").split(".")[0] in ("textual", "rich")


def main(argv: list[str] | None = None) -> None:
    """Launch the editor for the requested files."""
    parser = build_parser()
    arguments = parser.parse_args(argv)
    if arguments.main_highlighting and arguments.local_highlighting:
        parser.error("Choose only one highlighting configuration")

    files = list(arguments.files)
    config = None
    if arguments.main_highlighting:
        config = os.path.join(os.path.dirname(os.path.abspath(__file__)), "highlighting.json")
    elif arguments.local_highlighting:
        config = os.path.join(os.getcwd(), "highlighting.json")
    if config:
        if not os.path.exists(config):
            with open(config, "w", encoding="utf-8") as handle:
                json.dump({}, handle, indent=4)
                handle.write("\n")
        files = [config, *files]

    if not arguments.classic:
        try:
            from . import codecql_tui
        except ImportError as error:
            if not _textual_missing(error):
                raise
            print("codecql: the Textual library is not installed, starting the basic editor.\n"
                  "         Install it for the full editor:  pip install textual", file=sys.stderr)
        else:
            codecql_tui.CodecqlApp(files=files, theme="Light+" if arguments.light else "Dark+").run()
            return

    if not files:
        parser.error("the basic editor needs a file name")
    from .codecql_legacy import Editor
    Editor(files[0]).run()


if __name__ == "__main__":
    main()
