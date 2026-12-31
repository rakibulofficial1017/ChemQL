import argparse
import ast
import hashlib
import atexit
import builtins
import contextlib
from enum import Enum, auto
from fractions import Fraction
from functools import reduce
import inspect
import io
import importlib
import json
import keyword
import math
from math import gcd
import os
import operator
from pathlib import Path
from prompt_toolkit import PromptSession
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.keys import Keys
from prompt_toolkit.document import Document
from prompt_toolkit.lexers import Lexer
from prompt_toolkit.styles import Style
from prompt_toolkit.completion import Completer, Completion
from prompt_toolkit.history import FileHistory
import queue
import re
import shlex
import shutil
import tarfile
import tempfile
import textwrap
from typing import Any
import subprocess
import sys
import select
import time
import threading
import uuid
import urllib.parse
import urllib.request
import urllib.error

from . import algebra as _algebra
from .algebra import syntax as _algebra_syntax
from .formatter import format_source, lint_source
from .safety import (
    SANDBOX_BLOCKED_MODULES, SEVERITIES as _SCAN_SEVERITIES, sandbox_violations, scan_archive, scan_path,
)
from .quantity import (
    Quantity, Unit, UnitError, UncertainValue, quantity as _make_quantity, parse_quantity, rewrite_quantities,
    known_units, unit_dimension_name, all_known_unit_symbols, known_units as _known_unit_symbols,
)
from .data_analysis import Spreadsheet, Vector
from .data_analysis.visualization import (
    AreaChart,
    AreaChartGUI,
    BarChart,
    BarChartGUI,
    BoxPlot,
    BoxPlotGUI,
    BoxStats,
    CandlestickChart,
    CandlestickChartGUI,
    HeatMap,
    HeatMapGUI,
    Histogram,
    HistogramGUI,
    LineChart,
    LineChartGUI,
    PieChart,
    PieChartGUI,
    ScatterPlot,
    ScatterPlotGUI,
    describe,
)

__all__ = [
    "ChemQLError",
    "Element",
    "Molecule",
    "Reaction",
    "ReturnTable",
    "Unknown",
    "balance_stoichiometry",
    "execute_query",
    "execute_query_text",
]

__version__ = "1.10.4"

# Persistent preprocessor/function state for the current ChemQL session.
DEFINITIONS = {}
FUNCTIONS = {}
MACROS = {}
EXECUTION_HISTORY = []
_DEFINITION_NAME = r"[A-Za-z_][A-Za-z0-9_]*"
_FUNCTION_NAME = (
    _DEFINITION_NAME
    + r"(?:::" + _DEFINITION_NAME + r")*(?:\." + _DEFINITION_NAME + r")?"
)
_FUNCTION_HEADER_PATTERN = (
    r"(?:(?:(?:public|private)\s+)?(?:static\s+func|func\s+static|func)\s+)"
    + _FUNCTION_NAME
    + r"(?:\{.*\})?"
)
_NO_RETURN = object()
NO_ANSI = True
SUPPRESS_WARNINGS = False
_IN_REPL = False

def _expand_definitions(line):
    """Replace @NAME literally, including inside strings, using current definitions."""
    if not DEFINITIONS:
        return line
    pattern = re.compile(r"@(" + _DEFINITION_NAME + r")")

    def expand(source, expanding):
        def replace(match):
            name = match.group(1)
            value = DEFINITIONS.get(name)
            if value is None or name in expanding:
                return match.group(0)
            return expand(value, expanding | {name})

        return pattern.sub(replace, source)

    return expand(line, set())

def _split_function_arguments(source):
    """Split comma-separated arguments while respecting nested delimiters and strings."""
    args, start = [], 0
    quote = None
    escaped = False
    round_depth = square_depth = curly_depth = double_curly_depth = 0
    i = 0
    while i < len(source):
        ch = source[i]
        if quote is not None:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
        elif ch == "$" and not double_curly_depth and not source.startswith("${", i):
            # $\frac{3}{4}$, $a, b$ : LaTeX math is one argument, whatever it contains
            end = source.find("$", i + 1)
            if end > 0:
                i = end + 1
                continue
        elif source.startswith("{{", i):
            double_curly_depth += 1
            i += 2
            continue
        elif source.startswith("}}", i) and double_curly_depth:
            double_curly_depth -= 1
            i += 2
            continue
        elif not double_curly_depth:
            if ch == "(": round_depth += 1
            elif ch == ")": round_depth = max(0, round_depth - 1)
            elif ch == "[": square_depth += 1
            elif ch == "]": square_depth = max(0, square_depth - 1)
            elif ch == "{": curly_depth += 1
            elif ch == "}": curly_depth = max(0, curly_depth - 1)
            elif ch == "," and not (round_depth or square_depth or curly_depth):
                args.append(source[start:i].strip())
                start = i + 1
        i += 1
    tail = source[start:].strip()
    if tail or source.strip():
        args.append(tail)
    return args


def _split_risk_sections(body_lines):
    """Split the lines of one risk block into its risk / fix / cleanup sections.

    `fix` and `cleanup` only separate sections of *this* block: the ones that belong to a
    nested risk ... endrisk stay inside whichever section the nested block is written in.
    """
    sections = {"risk": [], "fix": [], "cleanup": []}
    section, depth = "risk", 0
    for line in body_lines:
        marker = line.strip().casefold()
        if marker == "risk":
            depth += 1
        elif marker == "endrisk":
            depth = max(0, depth - 1)
        elif depth == 0 and marker in ("fix", "cleanup"):
            section = marker
            continue
        sections[section].append(line)
    return sections


def _macro_body_lines(name, arguments):
    """The lines of macro `name` with \\1, \\2 ... replaced by the arguments."""
    lines = []
    for macro_line in MACROS[name]:
        expanded = macro_line
        for arg_index, arg in enumerate(arguments, start=1):
            expanded = re.sub(
                r"\\" + str(arg_index) + r"(?!\d)",
                lambda _match, value=arg: value,
                expanded,
            )
        lines.append(_expand_definitions(expanded))
    return lines


def _find_macro_call(text, start=0):
    """(begin, end, name, argument text) of the first @macro{...} in `text`, or None."""
    for match in re.finditer(r"@(" + _DEFINITION_NAME + r")\s*\{", text[start:]):
        name = match.group(1)
        if name not in MACROS:
            continue
        begin, open_at = start + match.start(), start + match.end() - 1
        depth, i = 0, open_at
        while i < len(text):
            if text[i] == "$" and not text.startswith("${", i):
                end = text.find("$", i + 1)
                if end > 0:
                    i = end + 1
                    continue
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
                if depth == 0:
                    return begin, i + 1, name, text[open_at + 1:i]
            i += 1
    return None


def _expand_inline_macros(text, depth=0):
    """Replace @macro{args} written inside a line of maths by the macro's one-line body.

    `algebra let v = @half{$\\frac{3}{4}$}` with `define half{}` / `\\1 / 2` gives
    `algebra let v = $\\frac{3}{4}$ / 2`.
    """
    if depth > 20:
        raise ChemQLError("macros expand into each other too deeply")
    found = _find_macro_call(text)
    while found:
        begin, end, name, argument_text = found
        body = [line.strip() for line in _macro_body_lines(name, _split_function_arguments(argument_text))
                if line.strip()]
        if len(body) != 1:
            raise ChemQLError(
                f"@{name} has {len(body)} lines; only one-line macros can be used inside maths")
        replacement = _expand_inline_macros(body[0], depth + 1)
        text = text[:begin] + replacement + text[end:]
        found = _find_macro_call(text, begin + len(replacement))
    return text


def _split_keyword_argument(source):
    match = re.fullmatch(r"\s*([A-Za-z_]\w*)\s*=(?!=)\s*(.*?)\s*", source)
    if not match:
        return None, source.strip()
    return match.group(1), match.group(2)


def _evaluate_call_arguments(arguments):
    positional, keywords, all_values = [], {}, []
    keyword_started = False
    for argument in arguments:
        keyword, expression = _split_keyword_argument(argument)
        if keyword is None:
            if keyword_started:
                raise TypeError("Positional arguments cannot follow keyword arguments.")
            value = evaluate_python(expression)
            positional.append(value)
        else:
            keyword_started = True
            if keyword in keywords:
                raise TypeError(f"Got multiple values for keyword argument {keyword!r}.")
            value = evaluate_python(expression)
            keywords[keyword] = value
        all_values.append(value)
    return positional, keywords, all_values


def _parse_function_parameters(source):
    parameters = []
    seen_names = set()
    has_default = False
    for declaration in _split_function_arguments(source):
        match = re.fullmatch(
            r"\s*([A-Za-z_]\w*)\s*(?:(\?)|=(.*))?\s*",
            declaration,
            re.DOTALL,
        )
        if not match:
            raise SyntaxError(f"Invalid function parameter: {declaration!r}")
        name, optional, default = match.groups()
        if keyword.iskeyword(name):
            raise SyntaxError(f"Function parameter cannot be a Python keyword: {name!r}")
        if name in seen_names:
            raise SyntaxError(f"Duplicate function parameter: {name!r}")
        if optional or default is not None:
            has_default = True
            default = "None" if optional else default.strip()
            if not default:
                raise SyntaxError(f"Missing default value for parameter {name!r}")
        elif has_default:
            raise SyntaxError(
                f"Required parameter {name!r} cannot follow a defaulted parameter."
            )
        parameters.append(
            {"name": name, "default": default, "has_default": has_default}
        )
        seen_names.add(name)
    return parameters
def is_block_header(line):
    """Return True only for actual ChemQL block headers."""
    if not (line.startswith("[") and line.endswith("]")):
        return False

    code = line[1:-1].strip()

    return (
        code.startswith("if ")
        or code.startswith("for ")
        or code.startswith("while ")
    )

class ChemQLBuiltinError(Exception):
    """Base class for errors raised by ChemQL's native built-ins."""

class TooFewArguments(ChemQLBuiltinError):
    pass

class TooManyArguments(ChemQLBuiltinError):
    pass

class InvalidArgumentType(ChemQLBuiltinError):
    pass

class InvalidArgumentValue(ChemQLBuiltinError):
    pass

class FileReadError(ChemQLBuiltinError):
    pass

class FileWriteError(ChemQLBuiltinError):
    pass


def _builtin_sum(*values):
    if len(values) == 1:
        return sum(values[0])
    return sum(values)


def _builtin_type(value):
    """Return a readable ChemQL type name."""
    if value is None: return "NoneType"
    if isinstance(value, bool): return "bool"
    if isinstance(value, int): return "int"
    if isinstance(value, float): return "float"
    if isinstance(value, str): return "str"
    if isinstance(value, list): return "list"
    if isinstance(value, tuple): return "tuple"
    if isinstance(value, dict): return "dict"
    return type(value).__name__


def _builtin_read_text(path, encoding="utf-8"):
    try:
        return Path(os.fspath(path)).read_text(encoding=encoding)
    except (OSError, UnicodeError, TypeError, ValueError) as exc:
        raise FileReadError(f"Cannot read text file {path!r}: {exc}") from exc


def _builtin_read_lines(path, encoding="utf-8"):
    return _builtin_read_text(path, encoding).splitlines()


def _builtin_print_image(path, width=1, color=True):
    try:
        from PIL import Image
    except ImportError as exc:
        raise ChemQLBuiltinError("print_image requires Pillow") from exc

    try:
        with Image.open(os.fspath(path)) as source:
            width = max(1, int(width))
            height = max(1, round(source.height * width / max(1, source.width) * 0.5))
            image = source.convert("RGB").resize((width, height * 2), Image.Resampling.LANCZOS)
    except (OSError, TypeError, ValueError) as exc:
        raise FileReadError(f"Cannot read image file {path!r}: {exc}") from exc

    lines = []
    for y in range(0, image.height, 2):
        line = []
        for x in range(image.width):
            top = image.getpixel((x, y))
            bottom = image.getpixel((x, min(y + 1, image.height - 1)))
            if color:
                tr, tg, tb = top
                br, bg, bb = bottom
                line.append(f"\033[38;2;{tr};{tg};{tb}m\033[48;2;{br};{bg};{bb}m▀\033[0m")
            else:
                line.append("▀" if sum(top) + sum(bottom) >= 384 else " ")
        lines.append("".join(line))
    print("\n".join(lines))
    return None


def _builtin_read_json(path, encoding="utf-8"):
    try:
        with open(os.fspath(path), "r", encoding=encoding) as stream:
            return json.load(stream)
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
        raise FileReadError(f"Cannot read JSON file {path!r}: {exc}") from exc


def _builtin_read_csv(path, delimiter=",", encoding="utf-8", headers=True):
    import csv
    if not isinstance(delimiter, str) or len(delimiter) != 1:
        raise InvalidArgumentValue("read_csv delimiter must be a single character")
    if not isinstance(headers, bool):
        raise InvalidArgumentType("read_csv headers must be a boolean")
    try:
        with open(os.fspath(path), "r", newline="", encoding=encoding) as stream:
            if headers:
                return list(csv.DictReader(stream, delimiter=delimiter))
            return list(csv.reader(stream, delimiter=delimiter))
    except (OSError, UnicodeError, csv.Error, TypeError, ValueError) as exc:
        raise FileReadError(f"Cannot read CSV file {path!r}: {exc}") from exc


def _builtin_element(symbol, field="symbol"):
    if not isinstance(symbol, str):
        raise InvalidArgumentType("element expects an element symbol as its first argument")
    found = next((item for item in ELEMENTS if str(item.symbol).casefold() == symbol.casefold()), None)
    if found is None:
        raise InvalidArgumentValue(f"Unknown element symbol {symbol!r}")
    if not isinstance(field, str):
        raise InvalidArgumentType("element field must be a string")
    if not hasattr(found, field) or field.startswith("_"):
        raise InvalidArgumentValue(f"Unknown element field {field!r}")
    return getattr(found, field)


def _builtin_count_atoms(formula, symbol):
    if not isinstance(formula, str) or not isinstance(symbol, str):
        raise InvalidArgumentType("count_atoms expects a formula string and an element symbol")
    try:
        return _formula_counts(formula).get(symbol, 0)
    except ValueError as exc:
        raise InvalidArgumentValue(str(exc)) from exc


def _builtin_molar_mass(formula):
    if not isinstance(formula, str):
        raise InvalidArgumentType("molar_mass expects a chemical formula string")
    try:
        counts = _formula_counts(formula)
    except ValueError as exc:
        raise InvalidArgumentValue(str(exc)) from exc
    masses = {str(item.symbol): item.atomic_mass for item in ELEMENTS}
    total = 0.0
    for symbol, count in counts.items():
        try:
            mass = float(masses[symbol])
        except (KeyError, TypeError, ValueError):
            raise InvalidArgumentValue(f"No atomic mass is available for element {symbol!r}")
        total += mass * count
    return total


def _builtin_empirical_formula(formula):
    if not isinstance(formula, str):
        raise InvalidArgumentType("empirical_formula expects a chemical formula string")
    try:
        counts = _formula_counts(formula)
    except ValueError as exc:
        raise InvalidArgumentValue(str(exc)) from exc
    divisor = reduce(gcd, counts.values())
    return "".join(symbol + (str(count // divisor) if count // divisor != 1 else "")
                   for symbol, count in counts.items())


def _builtin_write_csv(path, rows, delimiter=",", encoding="utf-8"):
    import csv
    if not isinstance(delimiter, str) or len(delimiter) != 1:
        raise InvalidArgumentValue("write_csv delimiter must be a single character")
    try:
        with open(os.fspath(path), "w", newline="", encoding=encoding) as stream:
            if not isinstance(rows, (list, tuple)):
                raise InvalidArgumentType("write_csv rows must be a list")
            if rows and isinstance(rows[0], dict):
                fieldnames = list(rows[0].keys())
                writer = csv.DictWriter(stream, fieldnames=fieldnames, delimiter=delimiter)
                writer.writeheader()
                writer.writerows(rows)
            else:
                writer = csv.writer(stream, delimiter=delimiter)
                writer.writerows(rows)
        return True
    except ChemQLBuiltinError:
        raise
    except (OSError, UnicodeError, csv.Error, TypeError, ValueError) as exc:
        raise FileWriteError(f"Cannot write CSV file {path!r}: {exc}") from exc


def _builtin_file_exists(path):
    try:
        return Path(os.fspath(path)).is_file()
    except (TypeError, ValueError):
        raise InvalidArgumentType("file_exists expects a path string")


def _builtin_list_files(path=".", pattern="*"):
    try:
        return sorted(str(p) for p in Path(os.fspath(path)).glob(str(pattern)))
    except (OSError, TypeError, ValueError) as exc:
        raise InvalidArgumentValue(f"Cannot list files: {exc}") from exc


def _builtin_write_text(path, content, encoding="utf-8"):
    try:
        Path(os.fspath(path)).write_text(str(content), encoding=encoding)
        return True
    except (OSError, UnicodeError, TypeError, ValueError) as exc:
        raise FileWriteError(f"Cannot write text file {path!r}: {exc}") from exc


def _builtin_write_json(path, value, encoding="utf-8", indent=2):
    try:
        with open(os.fspath(path), "w", encoding=encoding) as stream:
            json.dump(value, stream, ensure_ascii=False, indent=indent)
        return True
    except (OSError, UnicodeError, TypeError, ValueError) as exc:
        raise FileWriteError(f"Cannot write JSON file {path!r}: {exc}") from exc


def draw_bar_chart(data, category_labels=None):
    return str(BarChart(data, category_labels, colors=(not NO_ANSI)))


def draw_line_chart(data, category_labels=None):
    return str(LineChart(data, category_labels, colors=(not NO_ANSI)))


def draw_area_chart(data, category_labels=None):
    return str(AreaChart(data, category_labels,colors=(not NO_ANSI)))


def draw_pie_chart(data, category_labels=None):
    return str(PieChart(data, category_labels, colors=(not NO_ANSI)))


def draw_scatter_plot(points):
    return str(ScatterPlot(points, colors=(not NO_ANSI)))


def draw_histogram(data):
    return str(Histogram(data, colors=(not NO_ANSI)))


def _box_plot_groups(data):
    if isinstance(data, list) and data and not isinstance(data[0], list):
        data = [data]
    return data


def draw_box_plot(data):
    data = _box_plot_groups(data)
    return str(BoxPlot(data, colors=(not NO_ANSI)))


def draw_heat_map(data, row_labels=None, column_labels=None):
    return str(HeatMap(data, row_labels, column_labels, colors=(not NO_ANSI)))


def draw_candlestick_chart(data, category_labels=None):
    return str(CandlestickChart(data, category_labels, colors=(not NO_ANSI)))


def show_bar_chart(data, category_labels=None, theme="light", colors=True):
    BarChartGUI(data, category_labels, theme=theme, colors=colors).run()


def show_line_chart(data, category_labels=None, theme="light", colors=True):
    LineChartGUI(data, category_labels, theme=theme, colors=colors).run()


def show_area_chart(data, category_labels=None, theme="light", colors=True):
    AreaChartGUI(data, category_labels, theme=theme, colors=colors).run()


def show_pie_chart(data, category_labels=None, theme="light", colors=True):
    PieChartGUI(data, category_labels, theme=theme, colors=colors).run()


def show_scatter_plot(points, point_labels=None, theme="light", colors=True):
    ScatterPlotGUI(points, point_labels, theme=theme, colors=colors).run()


def show_histogram(data, theme="light", colors=True):
    HistogramGUI(data, theme=theme, colors=colors).run()


def show_box_plot(data, category_labels=None, theme="light"):
    BoxPlotGUI(_box_plot_groups(data), category_labels, theme=theme).run()


def show_heat_map(data, row_labels=None, column_labels=None, theme="light"):
    HeatMapGUI(data, row_labels, column_labels, theme=theme).run()


def show_candlestick_chart(data, category_labels=None, theme="light"):
    CandlestickChartGUI(data, category_labels, theme=theme).run()


def run_spreadsheet_gui(source=None, theme="light"):
    from .data_analysis.visualization.main import run_spreadsheet_gui as open_dashboard

    return open_dashboard(source, theme)


# ── 3-D visualizations ──────────────────────────────────────────────────────

def scatter3d(points, title="3D Scatter"):
    """Open an interactive 3-D scatter plot in the browser.
    ``points`` is a list of [x, y, z] triples."""
    _sandbox_require("scatter3d")
    from .data_analysis.visualization.plot3d import scatter3d as _s3d
    _s3d(points, title=str(title))


def line3d(points_or_series, title="3D Line"):
    """Open an interactive 3-D line chart in the browser.
    Pass a list of [x, y, z] triples, or a dict of {name: [[x,y,z], ...]}."""
    _sandbox_require("line3d")
    from .data_analysis.visualization.plot3d import line3d as _l3d
    _l3d(points_or_series, title=str(title))


def surface3d(z_matrix, title="3D Surface"):
    """Open an interactive 3-D surface plot in the browser.
    ``z_matrix[row][col]`` is the height at that grid cell."""
    _sandbox_require("surface3d")
    from .data_analysis.visualization.plot3d import surface3d as _sf3d
    _sf3d(z_matrix, title=str(title))


def bar3d(z_matrix, title="3D Bar Chart", bar_width=0.7):
    """Open an interactive 3-D bar chart in the browser.
    ``z_matrix[row][col]`` is the bar height at that grid position."""
    _sandbox_require("bar3d")
    from .data_analysis.visualization.plot3d import bar3d as _b3d
    _b3d(z_matrix, title=str(title), bar_width=float(bar_width))


# name: (callable, minimum positional arguments, maximum positional arguments)
# Built-ins are native Python-backed operations; user-defined ChemQL functions
# retain precedence when a name is defined in FUNCTIONS.
BUILTIN_FUNCTIONS = {
    "abs": (abs, 1, 1),
    "round": (round, 1, 2),
    "min": (min, 1, None),
    "max": (max, 1, None),
    "sum": (_builtin_sum, 1, None),
    "len": (len, 1, 1),
    "type": (_builtin_type, 1, 1),
    "str": (str, 1, 1),
    "int": (int, 1, 2),
    "float": (float, 1, 1),
    "bool": (bool, 1, 1),
    "upper": (lambda value: str(value).upper(), 1, 1),
    "lower": (lambda value: str(value).lower(), 1, 1),
    "contains": (lambda container, item: item in container, 2, 2),
    "replace": (lambda value, old, new: str(value).replace(str(old), str(new)), 3, 3),
    "split": (lambda value, separator=None: str(value).split(separator), 1, 2),
    "join": (lambda separator, values: str(separator).join(str(v) for v in values), 2, 2),
    "first": (lambda values: next(iter(values)), 1, 1),
    "last": (lambda values: list(values)[-1], 1, 1),
    "unique": (lambda *values: list(dict.fromkeys(values[0] if len(values) == 1 and isinstance(values[0], (list, tuple, str)) else values)), 1, None),
    "sort": (lambda values: sorted(values), 1, 1),
    "reversed": (lambda values: list(reversed(values)), 1, 1),
    "read_text": (_builtin_read_text, 1, 2),
    "read_lines": (_builtin_read_lines, 1, 2),
    "print_image": (_builtin_print_image, 1, 3),
    "read_json": (_builtin_read_json, 1, 2),
    "read_csv": (_builtin_read_csv, 1, 4),
    "file_exists": (_builtin_file_exists, 1, 1),
    "quantity": (lambda value, unit=None: _make_quantity(value, unit), 1, 2),
    "uncertain": (lambda value, uncertainty: UncertainValue(value, uncertainty), 2, 2),
    "to": (lambda value, unit: _builtin_to(value, unit), 2, 2),
    "magnitude": (lambda value, unit=None: _builtin_magnitude(value, unit), 1, 2),
    "unit_of": (lambda value: _builtin_unit_of(value), 1, 1),
    "dimension": (lambda value: _builtin_dimension(value), 1, 1),
    "element": (_builtin_element, 1, 2),
    "molecule": (lambda value: _builtin_molecule(value), 1, 1),
    "reaction": (lambda equation: _builtin_reaction(equation), 1, 1),
    "count_atoms": (_builtin_count_atoms, 2, 2),
    "molar_mass": (_builtin_molar_mass, 1, 1),
    "empirical_formula": (_builtin_empirical_formula, 1, 1),
    "write_csv": (_builtin_write_csv, 2, 4),
    "list_files": (_builtin_list_files, 0, 2),
    "write_text": (_builtin_write_text, 2, 3),
    "write_json": (_builtin_write_json, 2, 4),
    "draw_bar_chart": (draw_bar_chart, 1, 2),
    "draw_line_chart": (draw_line_chart, 1, 2),
    "draw_area_chart": (draw_area_chart, 1, 2),
    "draw_pie_chart": (draw_pie_chart, 1, 2),
    "draw_scatter_plot": (draw_scatter_plot, 1, 1),
    "draw_histogram": (draw_histogram, 1, 1),
    "draw_box_plot": (draw_box_plot, 1, 1),
    "draw_heat_map": (draw_heat_map, 1, 3),
    "draw_candlestick_chart": (draw_candlestick_chart, 1, 2),
    "show_bar_chart": (show_bar_chart, 1, 3),
    "show_line_chart": (show_line_chart, 1, 3),
    "show_area_chart": (show_area_chart, 1, 3),
    "show_pie_chart": (show_pie_chart, 1, 3),
    "show_scatter_plot": (show_scatter_plot, 1, 3),
    "show_histogram": (show_histogram, 1, 2),
    "show_box_plot": (show_box_plot, 1, 3),
    "show_heat_map": (show_heat_map, 1, 4),
    "show_candlestick_chart": (show_candlestick_chart, 1, 3),
    "run_spreadsheet_gui": (run_spreadsheet_gui, 0, 2),
    "scatter3d": (scatter3d, 1, 2),
    "line3d": (line3d, 1, 2),
    "surface3d": (surface3d, 1, 2),
    "bar3d": (bar3d, 1, 3),
    "sym_eval": (_algebra.sym_eval, 1, 2),
    "sym_diff": (_algebra.sym_diff, 1, 3),
    "sym_integrate": (_algebra.sym_integrate, 1, 4),
    "sym_limit": (_algebra.sym_limit, 1, 4),
    "sym_series": (_algebra.sym_series, 1, 4),
    "sym_partial_fractions": (_algebra.sym_partial_fractions, 1, 2),
    "sym_solve": (_algebra.sym_solve, 1, None),
    "sym_factor": (_algebra.sym_factor, 1, 2),
    "sym_table": (_algebra.sym_table, 4, 5),
    "sym_let": (_algebra.sym_let, 2, 2),
    "sym_define": (_algebra.sym_define, 2, 2),
    "sym_set": (_algebra.sym_set, 2, 2),
    "sym_vars": (_algebra.sym_vars, 0, 0),
    "sym_reset": (_algebra.sym_reset, 0, 0),
    "help": (lambda *args: None, 0, 1),
}


# User-facing documentation for built-ins. Keep examples in ChemQL syntax.
_BUILTIN_HELP = {
    "help": ("Help", "help{topic?}", "Show the help index or detailed documentation for a built-in, syntax topic, error signal, or file/chemistry category.", ['help', 'help{read_csv}', 'help{errors}']),
    "abs": ("Numbers", "abs{number}", "Return the absolute value.", ['abs{-15}  # 15']),
    "round": ("Numbers", "round{number, digits?}", "Round a number to the requested number of decimal places.", ['round{3.14159, 2}  # 3.14']),
    "min": ("Numbers", "min{value, ...}", "Return the smallest supplied value.", ['min{4, 2, 9}  # 2']),
    "max": ("Numbers", "max{value, ...}", "Return the largest supplied value.", ['max{4, 2, 9}  # 9']),
    "sum": ("Numbers", "sum{value, ...}", "Add numeric values or sum an iterable.", ['sum{1, 2, 3, 4}  # 10']),
    "len": ("Core", "len{value}", "Return the number of items in a string or collection.", ['len{"Hello world"}  # 11']),
    "type": ("Core", "type{value}", "Return a readable ChemQL/Python type name.", ['type{42}']),
    "str": ("Conversion", "str{value}", "Convert a value to text.", ['str{42}  # "42"']),
    "int": ("Conversion", "int{value, base?}", "Convert a value to an integer.", ['int{"101", 2}  # 5']),
    "float": ("Conversion", "float{value}", "Convert a value to a floating-point number.", ['float{"3.5"}']),
    "bool": ("Conversion", "bool{value}", "Convert a value to a Boolean.", ['bool{0}  # False']),
    "upper": ("Strings", "upper{text}", "Return text converted to uppercase.", ['upper{"chemql"}  # CHEMQL']),
    "lower": ("Strings", "lower{text}", "Return text converted to lowercase.", ['lower{"CHEMQL"}  # chemql']),
    "contains": ("Strings / Collections", "contains{container, item}", "Return whether a string or collection contains an item.", ['contains{"ChemQL", "QL"}  # True']),
    "replace": ("Strings", "replace{text, old, new}", "Replace every occurrence of one substring with another.", ['replace{"H2O", "2", "4"}  # H4O']),
    "split": ("Strings", "split{text, separator?}", "Split text into a list of pieces.", ['split{"red,green,blue", ","}']),
    "join": ("Strings", "join{separator, values}", "Join an iterable of values into a string.", ['join{",", ["a", "b", "c"]}']),
    "first": ("Collections", "first{values}", "Return the first item of an iterable.", ['first{[10, 20, 30]}  # 10']),
    "last": ("Collections", "last{values}", "Return the last item of an iterable.", ['last{[10, 20, 30]}  # 30']),
    "unique": ("Collections", "unique{values...}", "Return unique values while preserving their first-seen order.", ['unique{1, 2, 2, 3}  # [1, 2, 3]']),
    "sort": ("Collections", "sort{values}", "Return a sorted list.", ['sort{[3, 1, 2]}  # [1, 2, 3]']),
    "reversed": ("Collections", "reversed{values}", "Return the values in reverse order as a list.", ['reversed{[1, 2, 3]}  # [3, 2, 1]']),
    "read_text": ("Files", "read_text{path, encoding?}", "Read an entire text file. Defaults to UTF-8.", ['let text = read_text{"notes.txt"}']),
    "read_lines": ("Files", "read_lines{path, encoding?}", "Read a text file into a list of lines.", ['let lines = read_lines{"notes.txt"}']),
    "write_text": ("Files", "write_text{path, content, encoding?}", "Write text to a file. Returns true on success.", ['write_text{"output.txt", "Hello ChemQL!"}']),
    "read_csv": ("Files / Data", "read_csv{path, delimiter?, encoding?, header?}", "Read a CSV file. By default, the first row is treated as column names and rows are returned as dictionaries. Set header to false for row lists.", ['let rows = read_csv{"data.csv"}', 'let rows = read_csv{"data.csv", ";", "utf-8", false}']),
    "write_csv": ("Files / Data", "write_csv{path, rows, delimiter?, encoding?}", "Write rows to a CSV file.", ['write_csv{"output.csv", rows}']),
    "read_json": ("Files / Data", "read_json{path, encoding?}", "Read JSON from a file into ChemQL dictionaries/lists/scalars.", ['let data = read_json{"data.json"}']),
    "write_json": ("Files / Data", "write_json{path, value, encoding?, indent?}", "Write a value as JSON. Indentation defaults to 2 spaces.", ['write_json{"output.json", data}']),
    "file_exists": ("Files", "file_exists{path}", "Return true if a file or path exists.", ['file_exists{"data.csv"}']),
    "list_files": ("Files", "list_files{directory?, pattern?}", "List files in a directory, optionally matching a glob pattern.", ['list_files{".", "*.csv"}']),
    "draw_bar_chart": ("Data Analysis", "draw_bar_chart{values, labels?}", "Render a terminal bar chart. For chart options, use BarChart in an embedded Python block.", ['draw_bar_chart{[3, 5, 2], ["A", "B", "C"]}']),
    "draw_line_chart": ("Data Analysis", "draw_line_chart{values, labels?}", "Render a terminal line chart.", ['draw_line_chart{[3, 5, 2], ["Mon", "Tue", "Wed"]}']),
    "draw_area_chart": ("Data Analysis", "draw_area_chart{values, labels?}", "Render a terminal area chart.", ['draw_area_chart{[3, 5, 2], ["Mon", "Tue", "Wed"]}']),
    "draw_pie_chart": ("Data Analysis", "draw_pie_chart{values, labels?}", "Render a terminal pie chart.", ['draw_pie_chart{[3, 5, 2], ["A", "B", "C"]}']),
    "draw_scatter_plot": ("Data Analysis", "draw_scatter_plot{points}", "Render a terminal scatter plot from (x, y) pairs.", ['draw_scatter_plot{[(1, 2), (2, 4), (3, 3)]}']),
    "draw_histogram": ("Data Analysis", "draw_histogram{values}", "Render a terminal histogram.", ['draw_histogram{[1, 2, 2, 3, 3, 4]}']),
    "draw_box_plot": ("Data Analysis", "draw_box_plot{values}", "Render a terminal box plot.", ['draw_box_plot{[1, 2, 2, 3, 8]}']),
    "draw_heat_map": ("Data Analysis", "draw_heat_map{matrix, row_labels?, column_labels?}", "Render a terminal heat map.", ['draw_heat_map{[[1, 2], [3, 4]], ["North", "South"], ["Q1", "Q2"]}']),
    "draw_candlestick_chart": ("Data Analysis", "draw_candlestick_chart{ohlc, labels?}", "Render a terminal OHLC candlestick chart.", ['draw_candlestick_chart{[(10, 13, 9, 12)], ["Mon"]}']),
    "show_bar_chart": ("Data Analysis", "show_bar_chart{values, labels?, theme?}", "Open an interactive bar chart window.", ['show_bar_chart{[3, 5, 2], ["A", "B", "C"]}']),
    "show_line_chart": ("Data Analysis", "show_line_chart{values, labels?, theme?}", "Open an interactive line chart window.", ['show_line_chart{[3, 5, 2], ["Mon", "Tue", "Wed"], "dark"}']),
    "show_area_chart": ("Data Analysis", "show_area_chart{values, labels?, theme?}", "Open an interactive area chart window.", ['show_area_chart{[3, 5, 2], ["Mon", "Tue", "Wed"]}']),
    "show_pie_chart": ("Data Analysis", "show_pie_chart{values, labels?, theme?}", "Open an interactive pie chart window.", ['show_pie_chart{[3, 5, 2], ["A", "B", "C"]}']),
    "show_scatter_plot": ("Data Analysis", "show_scatter_plot{points, labels?, theme?}", "Open an interactive scatter plot window.", ['show_scatter_plot{[(1, 2), (2, 4), (3, 3)]}']),
    "show_histogram": ("Data Analysis", "show_histogram{values, theme?}", "Open an interactive histogram window.", ['show_histogram{[1, 2, 2, 3, 3, 4]}']),
    "show_box_plot": ("Data Analysis", "show_box_plot{values, labels?, theme?}", "Open an interactive box plot window.", ['show_box_plot{[1, 2, 2, 3, 8]}']),
    "show_heat_map": ("Data Analysis", "show_heat_map{matrix, row_labels?, column_labels?, theme?}", "Open an interactive heat map window.", ['show_heat_map{[[1, 2], [3, 4]], ["N", "S"], ["Q1", "Q2"]}']),
    "show_candlestick_chart": ("Data Analysis", "show_candlestick_chart{ohlc, labels?, theme?}", "Open an interactive OHLC candlestick window.", ['show_candlestick_chart{[(10, 13, 9, 12)], ["Mon"]}']),
    "run_spreadsheet_gui": ("Data Analysis", "run_spreadsheet_gui{spreadsheet?, theme?}", "Open the spreadsheet visualization dashboard for a Spreadsheet or DataFrame.", ['run_spreadsheet_gui{sheet}']),
    "scatter3d": ("3D Visualization", "scatter3d{points, title?}", "Open an interactive 3-D scatter plot in the browser. points is a list of [x,y,z] triples. Drag to rotate, scroll to zoom, right-drag to pan. Points are coloured by height using a blue-to-red scale.", ['scatter3d{[[0,0,0],[1,2,1],[2,1,3]], title="My 3D Scatter"}']),
    "line3d": ("3D Visualization", "line3d{points_or_series, title?}", "Open an interactive 3-D line chart. Pass a list of [x,y,z] triples for one curve, or a dict {name: [[x,y,z],...]} for multiple named series.", ['line3d{[[0,0,0],[1,1,1],[2,0,2]]}']),
    "surface3d": ("3D Visualization", "surface3d{z_matrix, title?}", "Open an interactive 3-D surface plot. z_matrix[row][col] is the height. The surface is shaded using a colour scale; a semi-transparent wireframe overlay shows the grid.", ['surface3d{[[0,1,0],[1,2,1],[0,1,0]]}']),
    "bar3d": ("3D Visualization", "bar3d{z_matrix, title?, bar_width?}", "Open an interactive 3-D bar chart. z_matrix[row][col] is the bar height at that grid position. Bars are coloured by height.", ['bar3d{[[1,2,3],[4,5,6],[7,8,9]]}']),
    "quantity": ("Units", "quantity{value, unit?}", "Make a quantity from a number and a unit, or from text such as \"5 mol/L\". You can also write quantities directly: 5 mol, 25 °C, 1.5 atm.", ['quantity{5, "mol"}', 'quantity{"9.81 m/s^2"}']),
    "uncertain": ("Units / Measurements", "uncertain{value, uncertainty}", "Create a value with an independent standard uncertainty. The ± and +/- literals are shorthand when both numbers share a unit.", ['let mass = 10.42 ± 0.03 g', 'let mass = 10.42 +/- 0.03 g', 'let exact = uncertain{10.42, 0.03}']),
    "to": ("Units", "to{quantity, unit}", "Convert a quantity to another unit of the same kind. Incompatible units raise an error.", ['to{1 atm, "kPa"}  # 101.325 kPa', 'to{25 °C, "K"}  # 298.15 K']),
    "magnitude": ("Units", "magnitude{quantity, unit?}", "The plain number of a quantity, optionally after converting to a unit. Use it to pass a quantity to functions that expect numbers.", ['magnitude{2 mol/L, "mmol/L"}  # 2000']),
    "unit_of": ("Units", "unit_of{quantity}", "The unit of a quantity as text.", ['unit_of{9.81 m/s^2}  # m/s^2']),
    "dimension": ("Units", "dimension{quantity}", "The kind of quantity: length, mass, pressure, concentration, and so on.", ['dimension{1 atm}  # pressure']),
    "sym_eval": ("Algebra", "sym_eval{expression, values?}", "Simplify a symbolic expression, or evaluate it when a dictionary of values is given. Expressions are text and may use LaTeX.", ['sym_eval{"(x^2 - 1)/(x - 1)"}  # x + 1', 'sym_eval{"x^2 + y", {"x": 3, "y": 1}}  # 10']),
    "sym_diff": ("Algebra", "sym_diff{expression, variable?, order?}", "Symbolic derivative with respect to a variable (default x).", ['sym_diff{"x^3 + 2x", "x"}  # 3x^2 + 2', 'sym_diff{"x^4", "x", 2}  # 12x^2']),
    "sym_integrate": ("Algebra", "sym_integrate{expression, variable?, lower?, upper?}", "Indefinite integral, or a definite integral when both bounds are given.", ['sym_integrate{"x^2", "x"}', 'sym_integrate{"x^2", "x", 0, 3}  # 9']),
    "sym_limit": ("Algebra", "sym_limit{expression, variable?, target?, direction?}", "Evaluate a two-sided or one-sided limit. Quotients with removable 0/0 forms use symbolic L'Hopital differentiation.", ['sym_limit{"sin(x)/x", "x", 0}  # 1', 'sym_limit{"1/x", "x", 0, "right"}  # infinity']),
    "sym_series": ("Algebra", "sym_series{expression, variable?, center?, order?}", "Return the Taylor polynomial through the requested order (maximum 20).", ['sym_series{"e^x", "x", 0, 4}  # 1 + x + 0.5x^2 + (1/6)x^3 + (1/24)x^4']),
    "sym_partial_fractions": ("Algebra", "sym_partial_fractions{expression, variable?}", "Decompose a univariate rational function with supported rational linear factors or one irreducible quadratic.", ['sym_partial_fractions{"1/(x^2-1)", "x"}']),
    "sym_solve": ("Algebra", "sym_solve{equation, ...}", "Solve one equation or a system of equations. Returns a dictionary of variable -> solutions.", ['sym_solve{"x^2 - 4 = 0"}', 'sym_solve{"x + y = 3", "x - y = 1"}']),
    "sym_factor": ("Algebra", "sym_factor{expression, variable?}", "Factor a polynomial over the rationals.", ['sym_factor{"x^3 - x", "x"}  # x(x - 1)(x + 1)']),
    "sym_table": ("Algebra", "sym_table{expression, variable, start, stop, step?}", "Table of values of an expression.", ['sym_table{"x^2", "x", 0, 3}']),
    "sym_let": ("Algebra", "sym_let{name, expression}", "Bind a symbolic variable. Later symbolic expressions use it.", ['sym_let{"a", "2x + 1"}']),
    "sym_define": ("Algebra", "sym_define{signature, body}", "Define a symbolic function.", ['sym_define{"f(x)", "x^2 + 1"}', 'sym_eval{"f(3)"}  # 10']),
    "sym_set": ("Algebra", "sym_set{setting, value}", "Set the symbolic precision (15-5000 digits) or mode (default, standard, decimal).", ['sym_set{"precision", 30}', 'sym_set{"mode", "decimal"}']),
    "sym_vars": ("Algebra", "sym_vars{}", "List symbolic variables, functions and matrices.", ['sym_vars{}']),
    "sym_reset": ("Algebra", "sym_reset{}", "Forget every symbolic variable, function and matrix.", ['sym_reset{}']),
    "element": ("Chemistry", "element{symbol, field?}", "Look up a periodic-table element, optionally returning one field.", ['element{"Na", "atomic_mass"}']),
    "molecule": ("Chemistry", "molecule{name_or_formula}", "Look up a bundled molecule record by name or formula.", ['let water = molecule{"H2O"}', 'water.molecular_weight']),
    "reaction": ("Chemistry", "reaction{equation}", "Create a balanced Reaction value from a formula equation such as H2 + O2 -> H2O.", ['let combustion = reaction{"CH4 + O2 -> CO2 + H2O"}', 'combustion.atom_balance']),
    "count_atoms": ("Chemistry", "count_atoms{formula, element_symbol}", "Count atoms of an element in a chemical formula.", ['count_atoms{"H2SO4", "O"}  # 4']),
    "molar_mass": ("Chemistry", "molar_mass{formula}", "Calculate the molar mass of a chemical formula.", ['molar_mass{"H2O"}']),
    "empirical_formula": ("Chemistry", "empirical_formula{formula}", "Calculate the empirical formula from a molecular formula.", ['empirical_formula{"C6H12O6"}  # CH2O']),
}

_HELP_TOPICS = {
    "fn": ("Function Values — fn{params -> body}", [
        "fn{x -> x * 2} creates a function value. Store it, pass it, or call it immediately.",
        "fn{x -> x * 2}{5}                # 10  — immediate call",
        "let double = fn{x -> x * 2}",
        "double{5}                         # 10",
        "fn{a, b -> a + b}{3, 4}           # 7  — multiple parameters",
        "fn{a -> fn{b -> a + b}}{1}{2}     # 3  — curried: chain argument groups",
        "fn{name -> \"Hello \"name}{\"Alice\"}  # Hello Alice  — string juxtaposition",
        "\"Hi \"who                           # Hi Bob  — works with let variables too",
        "fn{-> 42}{}                        # 42  — zero-argument function",
        "Using an unknown name as a lambda header shows a suggestion: greet{x -> ...} hints `fn{x -> ...}`.",
        "Higher-order: fp::map{fn{x -> x*x}, [1,2,3]} | fp::filter{fn{x -> x>2}, ...}",
        "Compose: let f = fp::compose{fn{x -> x+1}, fn{x -> x*2}} then f{3}  # 7",
        "With algebra: let slope = fn{f -> sym_diff{f, \"x\"}} then slope{\"x^3\"}  # 3x^2",
    ]),
    "lambdas": ("Function Values — fn{params -> body}", [
        "Alias for `fn`. See help{fn} for full documentation.",
    ]),
    "functional_programming": ("Functional Programming", [
        "Load the fp package: load fp",
        "fp::map, fp::filter, fp::reject, fp::reduce, fp::scan, fp::flat_map",
        "fp::zip_with, fp::zip_into, fp::apply_map",
        "fp::group_by, fp::count_by, fp::partition, fp::find, fp::find_index",
        "fp::sort_by, fp::min_by, fp::max_by",
        "fp::all, fp::any, fp::none, fp::take_while, fp::drop_while",
        "fp::iterate, fp::pipe, fp::compose, fp::memoize",
        "fp::flip, fp::constantly, fp::identity, fp::apply, fp::juxt, fp::each",
        "See help{fp} for details on every function.",
        "Related packages: iter (iteration), predicates (filter builders), pipeline (named steps).",
    ]),
    "set_theory": ("Set Theory in the Algebra Engine", [
        "Use inside `algebra` / `sym` commands.  See help{algebra_sets} for the full reference.",
        "algebra 3 \\in \\mathbb{Z}             # True",
        "algebra 0.5 \\in \\mathbb{Z}           # False",
        "algebra \\pi \\in \\mathbb{R}           # True",
        "algebra 7 \\in \\mathbb{P}             # True  (prime numbers)",
        "algebra 2 \\in \\{1,2,3\\}             # True  (explicit set)",
        "algebra \\{1,2,3\\} \\cup \\{3,4,5\\}    # {1, 2, 3, 4, 5}",
        "algebra \\{1,2,3\\} \\cap \\{2,3,4\\}    # {2, 3}",
        "algebra \\{1,2,3\\} \\setminus \\{2\\}   # {1, 3}",
        "algebra \\{1,2\\} \\subset \\{1,2,3\\}   # True",
        "algebra \\forall x \\in \\{1,2,3\\}: x > 0  # True",
        "algebra \\exists x \\in \\{1,4,9\\}: x > 5  # True",
        "algebra \\forall x \\in \\{1,2,3,4,5\\}: x > 0 \\land x < 10  # True (\\land/\\lor/\\neg combine conditions)",
        "algebra solve \\begin{cases} x+y=3 \\\\ x-y=1 \\end{cases}  # x = 2, y = 1",
        "Supported sets: \\mathbb{N} \\mathbb{Z} \\mathbb{Z+} \\mathbb{Z-} \\mathbb{Q} \\mathbb{R} \\mathbb{C} \\mathbb{P}",
        "Supported ops:  \\in \\notin \\cup \\cap \\setminus \\triangle \\subset \\subseteq \\supset \\supseteq",
    ]),
    "sets": ("Set Theory in the Algebra Engine", [
        "Alias for set_theory.  See help{set_theory} or help{algebra_sets}.",
    ]),
    "3d": ("3-D Visualization", [
        "scatter3d{points, title?}  — interactive 3-D scatter  (points = [[x,y,z], ...])",
        "line3d{points_or_series, title?} — 3-D polyline or multiple named series",
        "surface3d{z_matrix, title?} — 3-D surface from a 2-D grid of heights",
        "bar3d{z_matrix, title?, bar_width?} — 3-D bar chart from a 2-D grid of heights",
        "All charts open in your browser. Drag to rotate, scroll to zoom, right-drag to pan.",
        "Colour scale: blue (low) → cyan → green → yellow → red (high).",
        "Example: scatter3d{[[0,0,0],[1,1,1],[2,0,2]]}",
        "Example: surface3d{[[i*j for j in range(5)] for i in range(5)]}",
        "See help{3d_visualization} for more.",
    ]),
    "syntax": ("ChemQL Syntax", ["Function calls use braces: `name{arg1, arg2}`.", "Quote text containing spaces: `upper{\"hello world\"}`.", "Separate arguments with commas, not spaces.", "Python statements/expressions can be embedded in `[ ... ]`.", "Multiline Python uses `[[[ ... ]]]`; embedded queries use `{{ ... }}`.", "Enums use `enum Name [from Base]`, member declarations, and `endenum`; omitted values are generated automatically.", "Structs and records may use `from Base`; structs inherit from structs, records, or Python classes, while records inherit only from records.", "Definitions are defined like `define MAX 9` and used like `@MAX * 2`, which returns 18", "Macros are defined like define Macro{} with the body text under it and ended by `enddefine` and called like @Macro{}"]),
    "errors": ("ChemQL Error Signals", ["SyntaxError — the input could not be parsed as valid syntax.", "TooFewArguments — a function received fewer arguments than required.", "TooManyArguments — a function received more arguments than allowed.", "InvalidArgumentType — an argument has an unsupported type.", "InvalidArgumentValue — an argument's value is invalid.", "FileReadError — reading a file failed.", "FileWriteError — writing a file failed.", "NameError — a name or function is unknown.", "PermissionError — a private namespace function was called externally."]),
    "files": ("File Functions", ["read_text{path, encoding?}", "read_lines{path, encoding?}", "read_csv{path, delimiter?, encoding?, header?}", "read_json{path, encoding?}", "write_text{path, content, encoding?}", "write_csv{path, rows, delimiter?, encoding?}", "write_json{path, value, encoding?, indent?}", "file_exists{path}", "list_files{directory?, pattern?}"]),
    "algebra": ("Symbolic Algebra", [
        "Command: `algebra <maths>` (alias `sym`). The text after it is read as maths, not as ChemQL.",
        "algebra let a = 3 | algebra f(x) = x^2 + a | algebra f(2)",
        "algebra diff x: x^3 + 2x | algebra diff x 2: x^4 | algebra integrate x from 0 to 3: x^2",
        "algebra solve x^2 - 4 = 0 | algebra solve x + y = 3; x - y = 1 | algebra factor x: x^3 - x",
        "algebra limit x to 0: sin(x)/x | algebra series x around 0 order 5: e^x",
        "algebra eval x=2, y=3: x*y | algebra table x=0..5 step 1: x^2 | algebra plot x from -5 to 5: sin(x)",
        "algebra let A = \\begin{matrix}1 & 2 \\\\ 3 & 4\\end{matrix} | algebra det(A) | algebra inv(A)",
        "algebra set precision 50 | algebra set mode standard | algebra vars | algebra reset | algebra help",
        "Functions: sym_eval, sym_diff, sym_integrate, sym_limit, sym_series, sym_partial_fractions, sym_solve, sym_factor, sym_table, sym_let, sym_define, sym_set, sym_vars, sym_reset.",
        "Example: sym_diff{\"x^3 + 2x\", \"x\"}  # 3x^2 + 2",
        "Example: let slope = fn{f -> sym_diff{f, \"x\"}}  then  slope{\"x^2\"}  # 2x",
        "Symbolic variables are separate from ChemQL `let` variables. Use `${...}` in a string to pass a ChemQL value in: \"x^2 + ${n}\".",
    ]),
    "chemistry": ("Chemistry Functions", ["molar_mass{formula}", "count_atoms{formula, element_symbol}", "empirical_formula{formula}", "element{symbol, field?}", "molecule{name_or_formula}", "reaction{equation}", "uncertain{value, uncertainty}", "predict <coefficient><molecule> ..."]),
    "predict": ("Reaction prediction", [
        "predict <coefficient><molecule> ... searches stored reactions first.",
        "Offline rules cover combustion, hydrogen-halogen synthesis, selected decompositions and neutralizations, carbonate/ammonium gas evolution, zinc displacement of copper, calcium oxide hydration, and bromine addition to ethene.",
        "Stored reaction coefficients may be supplied at any common scale.",
        "Predictions are candidates, not guarantees; rule-based results include source and assumptions.",
        "Rules do not predict kinetics, limiting reagents, reaction conditions, selectivity, or yield.",
    ]),
    "data_analysis": ("Data Analysis Tools", [
        "── Terminal charts (draw_* return a text string) ──────────────────────",
        "draw_bar_chart{values, labels?}",
        "draw_line_chart{values, labels?}",
        "draw_area_chart{values, labels?}",
        "draw_pie_chart{values, labels?}",
        "draw_scatter_plot{points}",
        "draw_histogram{values}",
        "draw_box_plot{values}",
        "draw_heat_map{matrix, row_labels?, column_labels?}",
        "draw_candlestick_chart{ohlc, labels?}",
        "── Interactive browser charts (show_* open in a window) ───────────────",
        "show_bar_chart{values, labels?, theme?}",
        "show_line_chart{values, labels?, theme?}",
        "show_area_chart{values, labels?, theme?}",
        "show_pie_chart{values, labels?, theme?}",
        "show_scatter_plot{points, labels?, theme?}",
        "show_histogram{values, theme?}",
        "show_box_plot{values, labels?, theme?}",
        "show_heat_map{matrix, row_labels?, column_labels?, theme?}",
        "show_candlestick_chart{ohlc, labels?, theme?}",
        "run_spreadsheet_gui{spreadsheet?, theme?}",
        "── 3-D interactive charts (open in the browser with three.js) ─────────",
        "scatter3d{points, title?}       — 3-D scatter plot  (points = [[x,y,z], ...])",
        "line3d{points_or_series, title?}— 3-D polyline or multi-series lines",
        "surface3d{z_matrix, title?}     — 3-D surface from a grid of heights",
        "bar3d{z_matrix, title?, bar_width?} — 3-D bar chart from a grid of heights",
        "Controls: drag to rotate · scroll to zoom · right-drag to pan",
        "── Spreadsheets ───────────────────────────────────────────────────────",
        "Spreadsheet, Vector, and every chart class are available inside Python code blocks.",
        "Example: let sheet = Spreadsheet{3, 2}",
    ]),
}

_STDLIB_HELP = {
    "math": (
        "Mathematical constants and numeric functions.",
        [
            "PI, E, TAU — Common mathematical constants.",
            "sqrt{number}, cbrt{number}, abs{number}, floor{number}, ceil{number}, factorial{integer}",
            "gcd{integer, ...}, lcm{integer, ...}, hypot{number, ...}, pow{x, y}",
            "sin{radians}, cos{radians}, tan{radians}, asin{x}, acos{x}, atan{x}, atan2{y, x}",
            "log{x}, log10{x}, log2{x}, exp{x}, degrees{radians}, radians{degrees}",
            "isfinite{x}, isinf{x}, isnan{x}, isclose{x, y}",
            "Example: math::sqrt{81}  # 9.0",
        ],
    ),
    "math::statistics": (
        "Descriptive statistics for numeric data.",
        [
            "mean{values...}, median{values...}, median_low{values...}, median_high{values...}",
            "mode{values...}, multimode{values...}, quantiles{values...}",
            "variance{values...}, stdev{values...}, pvariance{values...}, pstdev{values...}",
            "harmonic_mean{values...}, geometric_mean{values...}",
            "Example: math::statistics::mean{2, 4, 6}  # 4",
        ],
    ),
    "text": (
        "String transformations, searching, splitting, and regular expressions.",
        [
            "upper{text}, lower{text}, title{text}, capitalize{text}, casefold{text}",
            "strip{text, chars?}, lstrip{text}, rstrip{text}, reverse{text}",
            "startswith{text, prefix}, endswith{text, suffix}, replace{text, old, new}",
            "split{text, separator?}, join{separator, values...}, count{text, substring}, find{text, substring}",
            "isalpha{text}, isdigit{text}, isalnum{text}, isspace{text}",
            "regex_search{pattern, text}, regex_findall{pattern, text}, regex_replace{pattern, replacement, text}",
            'Example: text::upper{"hello"}  # HELLO',
        ],
    ),
    "collections": (
        "Collection helpers for sequences and iterables.",
        [
            "unique{values...}, flatten{groups...}, zip{values...}, pairwise{values...}",
            "frequencies{values...}, group_count{values...}, product{numbers...}",
            "sorted{values...}, reversed{values...}",
            'Example: collections::frequencies{"red", "blue", "red"}',
        ],
    ),
    "datetime": (
        "Date and time values, ISO parsing, timestamps, and date arithmetic.",
        [
            "today{}, now{}, utcnow{}",
            "date{year, month, day}, time{hour, minute?, second?, microsecond?}",
            "timestamp{iso_datetime}, from_timestamp{seconds}, weekday{iso_date}",
            "date_add_days{iso_date, days}, date_difference_days{date1, date2}",
            'Example: datetime::date_add_days{"2026-10-20", 7}',
        ],
    ),
    "json": (
        "JSON serialization, parsing, and decoded value type inspection.",
        [
            "dumps{value}, dumps_pretty{value}, loads{json_text}, json_type{json_text}",
            'Example: json::loads{"{\\"formula\\": \\"H2O\\"}"}',
        ],
    ),
    "random": (
        "Pseudo-random values and sequence sampling using Python's random module.",
        [
            "seed{value}, random{}, randint{minimum, maximum}, randrange{stop} or randrange{start, stop, step}",
            "choice{values}, sample{values, count}, shuffle{values}, uniform{minimum, maximum}",
            "Use seed{value} when repeatable pseudo-random output is required.",
            "Example: random::randint{1, 6}",
        ],
    ),
    "decimal": (
        "Base-10 decimal arithmetic, useful when decimal rounding matters.",
        [
            "create{value}, add{x, y}, subtract{x, y}, multiply{x, y}, divide{x, y}",
            "quantize{value, quantum}, to_string{value}",
            'Pass decimal values as strings for exact input, e.g. decimal::add{"0.1", "0.2"}.',
        ],
    ),
    "fractions": (
        "Rational arithmetic using reduced fractions.",
        [
            "create{value} or create{numerator, denominator}",
            "add{x, y}, subtract{x, y}, multiply{x, y}, divide{x, y}",
            "numerator{value}, denominator{value}, to_float{value}",
            "Example: fractions::create{1, 3}",
        ],
    ),
    "pathlib": (
        "Path inspection and UTF-8 text file operations using pathlib.",
        [
            "name{path}, stem{path}, suffix{path}, parent{path}, join{path, part...}",
            "exists{path}, is_file{path}, is_dir{path}",
            "read_text{path, encoding?}, write_text{path, content, encoding?}",
            "File reads and writes operate with the current process permissions.",
        ],
    ),
    "constants": (
        "Physical and chemical constants in SI units unless noted.",
        [
            "AVOGADRO, GAS_CONSTANT, GAS_CONSTANT_ATM, BOLTZMANN, PLANCK, SPEED_OF_LIGHT, ... — physical constants; 23 constants.",
            "Example: constants::AVOGADRO  # 6.02214076e+23",
        ],
    ),
    "quantities": (
        "Constants and calculations that use quantities with units (5 mol, 25 °C, 1 atm).",
        [
            "R, R_ATM, N_A, K_B, H_PLANCK, C_LIGHT, ... — 12 constants.",
            "ideal_gas_pressure{moles, temperature, volume} — Pressure of an ideal gas from n, T and V (result in kPa).",
            "ideal_gas_volume{moles, temperature, pressure} — Volume of an ideal gas from n, T and P (result in L).",
            "ideal_gas_moles{pressure, volume, temperature} — Amount of an ideal gas from P, V and T (result in mol).",
            "ideal_gas_temperature{pressure, volume, moles} — Temperature of an ideal gas from P, V and n (result in K).",
            "molarity{moles, volume} — Concentration in mol/L.",
            "moles_from_mass{mass, molar_mass} — Amount in mol from a mass and a molar mass (for example 18.015 g/mol).",
            "mass_from_moles{moles, molar_mass} — Mass in g from an amount and a molar mass (for example 18.015 g/mol).",
            "dilution_volume{stock_concentration, target_concentration, target_volume} — Stock volume needed for a dilution (C1 V1 = C2 V2), in mL.",
            "density{mass, volume} — Density in g/mL.",
            "heat_energy{mass, specific_heat, temperature_change} — Heat q = m c dT in J; the temperature change may be in K, °C or °F (as a difference).",
            "photon_energy{wavelength} — Energy of a photon from its wavelength (result in J).",
            "photon_wavelength{energy} — Wavelength of a photon from its energy (result in nm).",
            "kinetic_energy{mass, speed} — Kinetic energy 1/2 m v^2 in J.",
            "half_life_remaining{initial, half_life, elapsed} — Amount left after some time (half_life and elapsed need time units).",
            "reaction_rate{concentration_change, time_change} — Average rate of change in mol/(L*s).",
            "Example: quantities::ideal_gas_pressure{1 mol, 273.15 K, 22.414 L}  # about 101.3 kPa",
        ],
    ),
    "3d_visualization": (
        "Interactive 3-D charts rendered with three.js in your browser. No extra dependencies — only the standard library is used server-side.",
        [
            "scatter3d{points, title?} — 3-D scatter plot.  points = [[x,y,z], ...]",
            "line3d{points_or_series, title?} — 3-D polyline or multiple named series ({name: [[x,y,z],...]}).",
            "surface3d{z_matrix, title?} — 3-D surface.  z_matrix[row][col] = height.",
            "bar3d{z_matrix, title?, bar_width?} — 3-D bar chart.  z_matrix[row][col] = bar height.",
            "Controls: left-drag to rotate · scroll to zoom · right-drag to pan.",
            "Colour scale runs blue (low) → cyan → green → yellow → red (high).",
            "An AxesHelper and grid are always shown; each axis is 1 unit long.",
            "Example: scatter3d{[[0,0,0],[1,2,1],[2,1,3]]}",
            "Example: surface3d{[[i*j for j in range(5)] for i in range(5)]}",
            "Example: line3d{{'sin': [[x/10, math.sin(x/10), 0] for x in range(63)]}}",
        ],
    ),
    "algebra_sets": (
        "Set theory and membership testing inside `algebra` / `sym` commands.",
        [
            "\\\\in  / \\\\notin — membership test: `algebra 3 \\\\in \\\\mathbb{Z}` → True",
            "\\\\mathbb{N}  — natural numbers (non-negative integers)",
            "\\\\mathbb{Z}  — integers (including negatives)",
            "\\\\mathbb{Z+} / \\\\mathbb{Z-} — positive / negative integers",
            "\\\\mathbb{Q}  — rational numbers (heuristic: exact fractions and recognisable decimals)",
            "\\\\mathbb{R}  — real numbers (any finite float)",
            "\\\\mathbb{C}  — complex numbers (always True for a real input)",
            "\\\\mathbb{P}  — prime numbers",
            "Explicit sets: `algebra 2 \\\\in \\\\{1,2,3\\\\}` → True",
            "\\\\cup  — union: `algebra \\\\{1,2,3\\\\} \\\\cup \\\\{3,4,5\\\\}` → {1, 2, 3, 4, 5}",
            "\\\\cap  — intersection: `algebra \\\\{1,2,3\\\\} \\\\cap \\\\{2,3,4\\\\}` → {2, 3}",
            "\\\\setminus — difference: `algebra \\\\{1,2,3\\\\} \\\\setminus \\\\{2\\\\}` → {1, 3}",
            "\\\\triangle / \\\\symdiff — symmetric difference",
            "\\\\subset / \\\\subseteq / \\\\supset / \\\\supseteq — subset / superset tests",
            "\\\\forall x \\\\in S: cond — universal quantifier over an explicit set",
            "\\\\exists x \\\\in S: cond — existential quantifier over an explicit set",
            "Combine conditions with \\\\land (and), \\\\lor (or), \\\\neg (not); \\\\wedge/\\\\vee are aliases.",
            "Example: algebra \\\\forall x \\\\in \\\\{1,2,3\\\\}: x > 0",
            "Example: algebra \\\\exists x \\\\in \\\\{1,4,9,16\\\\}: x > 10",
            "Example: algebra \\\\forall x \\\\in \\\\{1,2,3,4,5\\\\}: x > 0 \\\\land x < 10",
            "Example: algebra \\\\exists x \\\\in \\\\{1,2,3\\\\}: x < 0 \\\\lor x > 2",
            "\\\\begin{cases} ... \\\\end{cases} with no `&` column solves a system: solve "
            "\\\\begin{cases} x+y=3 \\\\\\\\ x-y=1 \\\\end{cases}",
        ],
    ),
    "units": (
        "Unit conversion between common scientific units.",
        [
            "convert{value, source, target} — Convert a value between units, e.g. convert{1, \"atm\", \"kPa\"}.",
            "units{} — List supported units grouped by quantity.",
            "celsius_to_kelvin{value} — Convert degrees Celsius to kelvin.",
            "kelvin_to_celsius{value} — Convert kelvin to degrees Celsius.",
            "celsius_to_fahrenheit{value} — Convert degrees Celsius to degrees Fahrenheit.",
            "fahrenheit_to_celsius{value} — Convert degrees Fahrenheit to degrees Celsius.",
            "Example: units::convert{1, \"atm\", \"kPa\"}  # 101.325",
        ],
    ),
    "chem": (
        "Chemistry calculations: gases, pH, solutions, stoichiometry, thermodynamics, kinetics.",
        [
            "ideal_gas_pressure{moles, temperature_k, volume_l} — Pressure in atm from n (mol), T (K), V (L).",
            "ideal_gas_volume{moles, temperature_k, pressure_atm} — Volume in litres from n (mol), T (K), P (atm).",
            "ideal_gas_moles{pressure_atm, volume_l, temperature_k} — Moles from P (atm), V (L), T (K).",
            "ideal_gas_temperature{pressure_atm, volume_l, moles} — Temperature in kelvin from P (atm), V (L), n (mol).",
            "combined_gas_law{p1, v1, t1, p2?, v2?, t2?} — Solve P1 V1 / T1 = P2 V2 / T2 for the one value left out (None).",
            "ph{hydronium_molar} — pH from [H+] in mol/L.",
            "poh{hydroxide_molar} — pOH from [OH-] in mol/L.",
            "h_from_ph{ph_value} — [H+] in mol/L from pH.",
            "oh_from_ph{ph_value} — [OH-] in mol/L from pH at 25 C.",
            "ph_weak_acid{concentration, ka} — pH of a weak acid solution (exact quadratic solution).",
            "ph_weak_base{concentration, kb} — pH of a weak base solution at 25 C (exact quadratic solution).",
            "henderson_hasselbalch{pka, base_molar, acid_molar} — Buffer pH = pKa + log10([A-]/[HA]).",
            "molarity{moles, volume_l} — Concentration in mol/L.",
            "moles_from_molarity{concentration, volume_l} — Moles of solute from concentration (mol/L) and volume (L).",
            "dilution_volume{c1, c2, v2} — Stock volume V1 needed to make volume V2 at concentration C2 (C1 V1 = C2 V2).",
            "dilution_concentration{c1, v1, v2} — Final concentration C2 after diluting volume V1 at C1 to volume V2.",
            "moles_from_mass{mass_g, molar_mass_g_mol} — Moles from mass (g) and molar mass (g/mol).",
            "mass_from_moles{moles, molar_mass_g_mol} — Mass (g) from moles and molar mass (g/mol).",
            "particles_from_moles{moles} — Number of particles in a number of moles.",
            "moles_from_particles{particles} — Moles from a number of particles.",
            "percent_yield{actual, theoretical} — Percent yield = actual / theoretical * 100.",
            "percent_error{measured, accepted} — Percent error relative to an accepted value.",
            "density{mass, volume} — Density = mass / volume.",
            "limiting_reagent{moles_a, coefficient_a, moles_b, coefficient_b} — Return 'a' or 'b' for the limiting reagent ('both' if exactly balanced).",
            "heat_energy{mass_g, specific_heat, delta_t} — q = m c dT in joules (specific heat in J/(g K)).",
            "gibbs_free_energy{delta_h, temperature_k, delta_s} — Delta G = Delta H - T Delta S (consistent units, e.g. J/mol and J/(mol K)).",
            "equilibrium_constant{delta_g_j_mol, temperature_k?} — K = exp(-Delta G / R T) with Delta G in J/mol.",
            "nernst_potential{standard_potential, electrons, reaction_quotient, temperature_k?} — Cell potential E = E0 - (R T / n F) ln Q, in volts.",
            "half_life_remaining{initial, half_life, elapsed} — Amount left after a time, given the half-life (same time units).",
            "half_life_from_rate{rate_constant} — Half-life of a first-order process, ln 2 / k.",
            "arrhenius_rate{pre_exponential, activation_energy_j_mol, temperature_k} — Rate constant k = A exp(-Ea / R T).",
            "Example: chem::ph{0.001}  # 3.0",
        ],
    ),
    "chem::formula": (
        "Parse chemical formulas, compute masses, and balance equations.",
        [
            "parse_formula{formula} — Count atoms per element, e.g. Ca(OH)2 gives {Ca: 1, O: 2, H: 2}.",
            "atomic_mass{symbol} — Standard atomic weight of an element symbol, in g/mol.",
            "atomic_number{symbol} — Atomic number of an element symbol.",
            "symbol_from_number{number} — Element symbol for an atomic number (1-118).",
            "formula_mass{formula} — Molar mass of a formula in g/mol, e.g. CuSO4.5H2O.",
            "atom_total{formula} — Total number of atoms in one formula unit.",
            "percent_composition{formula} — Mass percent of each element in a formula.",
            "hill_formula{formula} — Rewrite a formula in Hill order (C, H, then alphabetical).",
            "mass_to_moles{mass_g, formula} — Moles in a given mass (g) of a substance.",
            "moles_to_mass{moles, formula} — Mass (g) of a given number of moles.",
            "molecular_formula{empirical, molar_mass} — Molecular formula from an empirical formula and the measured molar mass.",
            "balance_equation{equation} — Balance a chemical equation, e.g. H2 + O2 -> H2O gives 2 H2 + O2 -> 2 H2O.",
            "is_balanced{equation} — True if the atoms on both sides of an equation (with coefficients) match.",
            "Example: chem::formula::balance_equation{\"H2 + O2 -> H2O\"}  # 2 H2 + O2 -> 2 H2O",
        ],
    ),
    "chem::thermo": (
        "Thermochemistry from equations: standard enthalpies, entropies and Gibbs energies (298.15 K), Hess's law, bond energies.",
        [
            "species_list{} — Every species with data, written with its state, e.g. H2O(l).",
            "species{name} — Enthalpy of formation (kJ/mol), entropy (J/(mol K)) and Gibbs energy of formation (kJ/mol) for a species.",
            "reaction_enthalpy{equation} — Standard reaction enthalpy in kJ from formation enthalpies.",
            "reaction_entropy{equation} — Standard reaction entropy in J/K.",
            "reaction_gibbs_formation{equation} — Standard Gibbs energy of reaction in kJ, summed from formation values (298.15 K).",
            "reaction_gibbs{equation, temperature_k?} — Gibbs energy in kJ at a temperature, from dG = dH - T dS (dH and dS taken as constant).",
            "equilibrium_constant{equation, temperature_k?} — Equilibrium constant K = exp(-dG / (R T)) for an equation at a temperature.",
            "crossover_temperature{equation} — Temperature (K) at which dG changes sign, dH / dS; None if it never does.",
            "is_spontaneous{equation, temperature_k?} — True if dG is negative at the temperature.",
            "hess_law{steps} — Add up step enthalpies: each step is [enthalpy, multiplier] (use -1 to reverse a step).",
            "bond_energy{bond} — Average bond enthalpy in kJ/mol for a bond such as C-H, C=O, N#N.",
            "enthalpy_from_bonds{bonds_broken, bonds_formed} — Reaction enthalpy (kJ) = bonds broken - bonds formed; each list holds bonds like \"C-H\" or [count, \"C-H\"].",
            "known_bonds{} — Bonds with energy data.",
            "coffee_cup_enthalpy{total_mass_g, temperature_change_k, moles, specific_heat?} — Enthalpy change per mole (kJ/mol) from a coffee-cup calorimeter: -m c dT / n.",
            "bomb_calorimeter_enthalpy{heat_capacity_kj_per_k, temperature_change_k, moles} — Energy released per mole (kJ/mol, negative for combustion): -C dT / n.",
            "enthalpy_at_temperature{delta_h_kj, delta_cp_j_per_k, t_reference, t_target} — Kirchhoff's law with a constant heat-capacity change: dH(T) = dH + dCp (T - Tref).",
            "clausius_clapeyron{pressure_1, temperature_1, enthalpy_vaporization_kj, temperature_2} — Vapour pressure at temperature_2 given one known point and the enthalpy of vaporisation (kJ/mol).",
            "boiling_point_at{pressure_target, boiling_point_1, pressure_1, enthalpy_vaporization_kj} — Boiling point (K) at another pressure, from the Clausius-Clapeyron equation.",
            "van_t_hoff{k_1, temperature_1, enthalpy_kj, temperature_2} — Equilibrium constant at temperature_2 from K at temperature_1 and the reaction enthalpy (kJ).",
            "entropy_of_phase_change{enthalpy_kj, temperature_k} — Entropy change J/(mol K) = dH / T for a phase change at its transition temperature.",
            "carnot_efficiency{t_hot, t_cold} — Maximum efficiency of a heat engine between two temperatures (kelvin).",
            "Example: chem::thermo::reaction_enthalpy{\"CH4(g) + 2 O2(g) -> CO2(g) + 2 H2O(l)\"}  # about -890 kJ",
        ],
    ),
    "chem::equilibrium": (
        "Chemical equilibrium and acid-base chemistry: ICE tables, solubility, buffers, titration curves, polyprotic acids.",
        [
            "reaction_quotient{products, reactants} — Q from [concentration, coefficient] pairs: product of products^coeff over reactants^coeff.",
            "kp_from_kc{kc, delta_n, temperature_k} — Kp = Kc (R T)^dn, with R in L atm/(mol K).",
            "kc_from_kp{kp, delta_n, temperature_k} — Kc = Kp (R T)^-dn, with R in L atm/(mol K).",
            "ice_equilibrium{reactants, products, k} — Solve an ICE table: reactants and products are [initial, coefficient] lists; returns extent x and the equilibrium values.",
            "molar_solubility{ksp, cation_count?, anion_count?} — Molar solubility s of a salt with Ksp = (a s)^a (b s)^b.",
            "ksp_from_solubility{solubility, cation_count?, anion_count?} — Ksp from molar solubility s: (a s)^a (b s)^b.",
            "solubility_common_ion{ksp, common_concentration, cation_count?, anion_count?, common_is_cation?} — Molar solubility when the solution already contains the salt's cation (or anion).",
            "precipitates{ksp, cation_concentration, anion_concentration, cation_count?, anion_count?} — True if the ion product exceeds Ksp, so a precipitate forms.",
            "pka_from_ka{ka} — pKa = -log10(Ka).",
            "ka_from_pka{pka} — Ka = 10^-pKa.",
            "speciation_fractions{ph, kas} — Fractions of a polyprotic acid in each form (fully protonated first) at a pH.",
            "ph_polyprotic{concentration, kas} — Exact pH of a solution of a (poly)protic acid from the charge balance.",
            "ph_salt_of_weak_acid{concentration, ka} — pH of a solution of the sodium salt of a weak acid (conjugate base hydrolysis).",
            "buffer_ph{pka, acid_moles, base_moles, strong_acid_moles?, strong_base_moles?} — pH of a buffer after adding strong acid or base (all amounts in moles; volume cancels).",
            "buffer_capacity{acid_concentration, base_concentration} — Buffer capacity (mol/L per pH unit) = 2.303 C Ka [H+] / (Ka + [H+])^2 at the buffer's own pH.",
            "ph_strong_mixture{acid_moles, base_moles, total_volume_l} — Exact pH after mixing a strong acid and a strong base (moles) into a total volume (L).",
            "titration_strong{acid_concentration, acid_volume_ml, base_concentration, base_volumes_ml} — Strong acid titrated with strong base: [volume added (mL), pH] for each volume.",
            "titration_weak_acid{acid_concentration, acid_volume_ml, ka, base_concentration, base_volumes_ml} — Weak acid titrated with strong base: [volume added (mL), pH] for each volume (exact charge balance).",
            "equivalence_volume{analyte_concentration, analyte_volume_ml, titrant_concentration, ratio?} — Titrant volume (mL) needed to reach equivalence; ratio is moles of titrant per mole of analyte.",
            "ionic_strength{concentrations, charges} — Ionic strength 1/2 sum(c z^2).",
            "activity_coefficient{charge, strength} — Activity coefficient from the Davies equation (good up to about 0.5 M); strength is the ionic strength.",
            "Example: chem::equilibrium::ice_equilibrium{[[1.0, 1]], [[0, 2]], 0.0046}  # N2O4 <-> 2 NO2",
        ],
    ),
    "chem::redox": (
        "Redox chemistry: balance ionic equations, oxidation numbers, standard potentials, cell voltage, electrolysis.",
        [
            "parse_species{token} — Return (element counts, charge) for a species such as Fe^3+, MnO4^-, Ca(OH)2 or e^-.",
            "solve{left, right, extras} — Find integer coefficients (left, right, extras) satisfying every element and the charge.",
            "balance_ionic{equation} — Balance an equation with ions: every element and the charge must match, e.g. MnO4^- + Fe^2+ + H^+ -> Mn^2+ + Fe^3+ + H2O.",
            "balance_redox{equation, medium?} — Balance a redox equation, adding H2O and H^+ (acidic) or H2O and OH^- (basic) as needed.",
            "oxidation_numbers{species} — Oxidation number of each element in a species, e.g. MnO4^- gives {Mn: 7, O: -2}.",
            "standard_potential{couple} — Standard reduction potential (V) of an Ox/Red couple such as Cu^2+/Cu or Ag+/Ag.",
            "list_couples{} — Couples with data, from strongest oxidising agent to strongest reducing agent.",
            "cell_potential{cathode, anode} — Standard cell potential E(cell) = E(cathode) - E(anode); give couples such as Cu^2+/Cu or numbers in volts.",
            "is_spontaneous_cell{cathode, anode} — True if the galvanic cell has a positive standard potential.",
            "cell_delta_g{electrons, e_cell} — Gibbs energy change in kJ/mol: -n F E.",
            "cell_equilibrium_constant{electrons, e_cell, temperature_k?} — Equilibrium constant K = exp(n F E / R T).",
            "cell_potential_from_k{electrons, k, temperature_k?} — Standard potential from an equilibrium constant: E = R T ln K / (n F).",
            "moles_of_electrons{current_amps, time_s} — Moles of electrons passed by a current over a time.",
            "electrolysis_mass{current_amps, time_s, molar_mass, electrons} — Mass (g) deposited or consumed: I t M / (n F).",
            "electrolysis_time{mass_g, current_amps, molar_mass, electrons} — Time (s) needed to deposit a mass at a given current.",
            "Example: chem::redox::balance_ionic{\"MnO4^- + Fe^2+ + H^+ -> Mn^2+ + Fe^3+ + H2O\"}",
        ],
    ),
    "chem::isotopes": (
        "Isotope masses and mass-spectrometry patterns computed from a molecular formula.",
        [
            "monoisotopic_mass{formula} — Mass using the most abundant isotope of every element.",
            "average_mass{formula} — Mass using the natural isotope mixture of every element.",
            "isotope_pattern{formula, minimum_percent?} — Peaks [mass, relative intensity %] from the isotope distribution, base peak = 100.",
            "nominal_pattern{formula, minimum_percent?} — Low-resolution pattern [integer mass, relative intensity %], base peak = 100.",
            "m_plus_n{formula, n?} — Intensity of the M+n peak relative to the monoisotopic (M) peak, as a percentage.",
            "isotope_table{symbol} — Isotopes of an element as [mass, abundance %].",
            "supported_elements{} — Elements that have isotope data.",
            "Example: chem::isotopes::nominal_pattern{\"Br2\"}  # [[158, 51.4], [160, 100.0], [162, 48.6]]",
        ],
    ),
    "chem::electrons": (
        "Electron configurations, orbital diagrams, valence electrons, unpaired electrons, and periodic position.",
        [
            "fill{electrons, atomic_number?} — Occupancy of each subshell (n, l) for a number of electrons.",
            "electron_configuration{element, charge?} — Full configuration in order of shell, e.g. Fe gives 1s2 2s2 2p6 3s2 3p6 3d6 4s2; charge is the ion charge.",
            "noble_gas_configuration{element, charge?} — Shorthand configuration, e.g. [Ar] 3d6 4s2.",
            "unpaired_electrons{element, charge?} — Number of unpaired electrons (Hund's rule within each subshell).",
            "is_paramagnetic{element, charge?} — True if the atom or ion has unpaired electrons.",
            "group_number{z} — Group 1-18 by atomic number; None for the f-block (La-Lu, Ac-Lr).",
            "block{element} — s, p, d or f block of an element.",
            "period{element} — Period (row) of an element.",
            "group{element} — Group number 1-18 (None for the lanthanides and actinides).",
            "period_group_block{element} — Period, group and block of an element as a dictionary.",
            "valence_electrons{element} — Valence electrons: outer s and p electrons for main-group elements, the group number for transition metals.",
            "orbital_diagram{element, charge?} — Text orbital-box diagram, one line per subshell, e.g. 2p: [↑↓][↑ ][↑ ].",
            "shell_capacity{n} — Maximum electrons in shell n (2 n^2).",
            "subshell_capacity{l} — Maximum electrons in a subshell with angular momentum l (0 = s, 1 = p, 2 = d, 3 = f).",
            "quantum_numbers{n, l} — Allowed (m_l, m_s) combinations for a subshell, as [m_l, spin] pairs.",
            "Example: chem::electrons::electron_configuration{\"Fe\"}  # 1s2 2s2 2p6 3s2 3p6 3d6 4s2",
        ],
    ),
    "chem::lab": (
        "Lab calculations: dilutions, uncertainty propagation, calibration curves, Beer-Lambert, concentration conversions.",
        [
            "dilution_plan{stock_concentration, target_concentration, final_volume} — Volumes of stock and diluent for a dilution (same volume unit in and out).",
            "serial_dilution{stock_concentration, dilution_factor, steps} — Concentration after each step of a serial dilution.",
            "serial_dilution_volumes{dilution_factor, final_volume} — Volume to transfer and diluent to add at each step of a serial dilution.",
            "propagate_sum{items} — Sum or difference of [value, uncertainty] pairs: returns [result, uncertainty] (add the values, signs allowed).",
            "propagate_product{items} — Product or quotient of [value, uncertainty, exponent] triples (exponent defaults to 1; use -1 to divide).",
            "propagate_power{value, uncertainty, exponent} — Uncertainty of value ** exponent: returns [result, uncertainty].",
            "propagate_log10{value, uncertainty} — Uncertainty of log10(value): returns [result, uncertainty].",
            "propagate{expression, variables, uncertainties} — General error propagation: value and uncertainty of an expression from variable values and uncertainties.",
            "calibration_curve{concentrations, responses} — Least-squares calibration line: slope, intercept, r_squared, their standard errors, and the residual standard deviation.",
            "concentration_from_response{response, slope, intercept?} — Concentration read from a calibration line.",
            "concentration_uncertainty{response, concentrations, responses, replicates?} — Unknown concentration and its standard uncertainty from a calibration set: returns [x0, s_x0].",
            "detection_limit{concentrations, responses} — Limit of detection 3.3 s / slope from a calibration set.",
            "quantitation_limit{concentrations, responses} — Limit of quantitation 10 s / slope from a calibration set.",
            "standard_addition{added_concentrations, signals} — Standard-addition method: unknown concentration is the x-intercept magnitude of signal vs added concentration.",
            "absorbance_from_transmittance{transmittance} — A = -log10(T), with T as a fraction between 0 and 1.",
            "transmittance_from_absorbance{absorbance} — T = 10^-A as a fraction.",
            "beer_lambert_absorbance{epsilon, path_length_cm, concentration} — A = epsilon l c, with epsilon in L/(mol cm) and c in mol/L.",
            "beer_lambert_concentration{absorbance, epsilon, path_length_cm} — c = A / (epsilon l) in mol/L.",
            "titration_concentration{titrant_volume_ml, titrant_concentration, analyte_volume_ml, ratio?} — Analyte concentration from a titration; ratio is moles of analyte per mole of titrant.",
            "molarity_from_percent{percent_w_w, density_g_ml, molar_mass} — Molarity of a stock solution from % w/w, density (g/mL) and molar mass (g/mol).",
            "percent_from_molarity{molarity, density_g_ml, molar_mass} — % w/w of a solution from molarity, density (g/mL) and molar mass (g/mol).",
            "ppm_to_molarity{ppm, molar_mass} — mg/L (ppm in water) to mol/L.",
            "molarity_to_ppm{molarity, molar_mass} — mol/L to mg/L (ppm in water).",
            "molality{moles_solute, solvent_mass_kg} — mol of solute per kg of solvent.",
            "mole_fractions{moles} — Mole fraction of each component from a list of amounts.",
            "percent_recovery{measured, expected} — Recovery = measured / expected * 100.",
            "relative_standard_deviation{values} — RSD (coefficient of variation) in percent, using the sample standard deviation.",
            "Example: chem::lab::dilution_plan{12.0, 0.1, 250}  # mL of stock and diluent for 250 mL of 0.1 M",
        ],
    ),
    "chem::compounds": (
        "A small offline database of common compounds: look up names, formulas and CAS numbers.",
        [
            "lookup_all{query} — Every compound whose name, alias, formula or CAS number equals the query (ignoring case).",
            "lookup{query} — The compound matching a name, alias, formula or CAS number, or None.",
            "search{fragment} — Compounds whose name or alias contains the text.",
            "formula_of{name} — Molecular formula for a compound name, or None.",
            "names_of{formula} — Names of all compounds with a formula (isomers share one).",
            "cas_of{name} — CAS Registry Number for a compound name, or None.",
            "name_from_cas{cas} — Compound name for a CAS Registry Number, or None.",
            "is_known{query} — True if the query matches a compound in the database.",
            "compound_count{} — How many compounds the database holds.",
            "all_names{} — Every compound name, alphabetically.",
            "Example: chem::compounds::lookup{\"aspirin\"}  # {\"name\": \"Aspirin\", \"formula\": \"C9H8O4\", \"cas\": \"50-78-2\", ...}",
        ],
    ),
    "math::numbers": (
        "Number theory, combinatorics, base conversion, and small numeric helpers.",
        [
            "is_prime{n} — True if n is a prime number.",
            "primes_up_to{n} — All primes <= n (sieve of Eratosthenes).",
            "next_prime{n} — Smallest prime strictly greater than n.",
            "prime_factors{n} — Prime factors of n with multiplicity.",
            "divisors{n} — All positive divisors of n in ascending order.",
            "is_perfect{n} — True if n equals the sum of its proper divisors.",
            "is_perfect_square{n} — True if n is a perfect square.",
            "fibonacci{n} — The n-th Fibonacci number (F0 = 0, F1 = 1).",
            "fibonacci_sequence{count} — The first `count` Fibonacci numbers.",
            "binomial{n, k} — Binomial coefficient: ways to choose k of n.",
            "permutations_count{n, k?} — Number of ordered arrangements of k out of n (k defaults to n).",
            "digits{n, base?} — Digits of a non-negative integer, most significant first.",
            "digit_sum{n, base?} — Sum of the digits of n.",
            "collatz_steps{n} — Steps for the Collatz sequence of n to reach 1.",
            "mod_pow{base, exponent, modulus} — base ** exponent mod modulus.",
            "mod_inverse{value, modulus} — Modular multiplicative inverse of value mod modulus.",
            "to_base{n, base} — Write an integer in base 2-36 as text.",
            "from_base{text, base} — Parse text written in base 2-36 into an integer.",
            "to_roman{n} — Convert 1-3999 to Roman numerals.",
            "from_roman{text} — Convert Roman numerals to an integer.",
            "is_even{n} — True if the integer n is even.",
            "is_odd{n} — True if the integer n is odd.",
            "sign{x} — -1, 0, or 1 according to the sign of x.",
            "clamp{x, low, high} — Limit x to the range [low, high].",
            "lerp{start, end, t} — Linear interpolation: start + (end - start) * t.",
            "round_to{x, step} — Round x to the nearest multiple of step.",
            "Example: math::numbers::prime_factors{360}  # [2, 2, 2, 3, 3, 5]",
        ],
    ),
    "math::linalg": (
        "Vectors and matrices as plain lists, e.g. [1, 2, 3] and [[1, 2], [3, 4]].",
        [
            "dot{a, b} — Dot product of two vectors.",
            "cross{a, b} — Cross product of two 3-D vectors.",
            "norm{v} — Euclidean length of a vector.",
            "vector_add{a, b} — Element-wise sum of two vectors.",
            "vector_subtract{a, b} — Element-wise difference a - b.",
            "vector_scale{v, factor} — Multiply every element of a vector by a number.",
            "unit_vector{v} — Scale a vector to length 1.",
            "angle_between{a, b} — Angle between two vectors in radians.",
            "distance{a, b} — Euclidean distance between two points.",
            "identity{n} — The n x n identity matrix.",
            "transpose{m} — Swap the rows and columns of a matrix.",
            "matrix_add{a, b} — Element-wise sum of two matrices.",
            "matrix_scale{m, factor} — Multiply every element of a matrix by a number.",
            "matrix_multiply{a, b} — Matrix product a x b.",
            "trace{m} — Sum of the diagonal of a square matrix.",
            "determinant{m} — Determinant of a square matrix.",
            "inverse{m} — Inverse of a square matrix.",
            "solve{a, b} — Solve the linear system a x = b for x.",
            "Example: math::linalg::matrix_multiply{[[1, 2], [3, 4]], [[0, 1], [1, 0]]}  # [[2, 1], [4, 3]]",
        ],
    ),
    "math::data": (
        "Data analysis helpers. Functions take a list of numbers, e.g. [1, 2, 3].",
        [
            "value_range{values} — Largest value minus smallest value.",
            "percentile{values, percent} — The p-th percentile (0-100) using linear interpolation.",
            "iqr{values} — Interquartile range (75th minus 25th percentile).",
            "outliers{values} — Values beyond 1.5 x IQR from the quartiles.",
            "weighted_mean{values, weights} — Mean of values using the given weights.",
            "rms{values} — Root mean square.",
            "covariance{xs, ys} — Sample covariance of two equally long lists.",
            "correlation{xs, ys} — Pearson correlation coefficient of two equally long lists.",
            "zscores{values} — Standard scores (value - mean) / sample standard deviation.",
            "normalize{values} — Rescale values to the range 0-1 (min-max).",
            "cumulative_sum{values} — Running totals.",
            "moving_average{values, window} — Simple moving average over a window of the given size.",
            "differences{values} — Differences between consecutive values.",
            "linear_regression{xs, ys} — Least-squares line through points: returns slope, intercept, r_squared.",
            "histogram_counts{values, bins} — Count values in equal-width bins between the minimum and maximum.",
            "Example: math::data::linear_regression{[1, 2, 3], [2, 4, 6]}",
        ],
    ),
    "math::probability": (
        "Probability distributions and Bayes' rule.",
        [
            "normal_pdf{x, mean?, sd?} — Normal probability density at x.",
            "normal_cdf{x, mean?, sd?} — Probability that a normal variable is at most x.",
            "normal_inverse{p, mean?, sd?} — The x where the normal cumulative probability equals p.",
            "normal_between{low, high, mean?, sd?} — Probability that a normal variable falls between low and high.",
            "binomial_pmf{k, n, p} — Probability of exactly k successes in n trials.",
            "binomial_cdf{k, n, p} — Probability of at most k successes in n trials.",
            "poisson_pmf{k, rate} — Probability of exactly k events when the average is rate.",
            "poisson_cdf{k, rate} — Probability of at most k events when the average is rate.",
            "geometric_pmf{k, p} — Probability that the first success happens on trial k (k = 1, 2, ...).",
            "exponential_pdf{x, rate} — Exponential probability density.",
            "exponential_cdf{x, rate} — Probability that an exponential variable is at most x.",
            "uniform_cdf{x, low, high} — Probability that a uniform variable on [low, high] is at most x.",
            "expected_value{values, probabilities} — Probability-weighted average of values.",
            "variance_discrete{values, probabilities} — Variance of a discrete distribution.",
            "entropy{probabilities, base?} — Shannon entropy of a probability distribution.",
            "bayes{prior, true_positive_rate, false_positive_rate} — P(condition | positive test) from the prior and the test's error rates.",
            "birthday_probability{people, days?} — Probability that at least two of `people` share a birthday.",
            "Example: math::probability::normal_cdf{1.96}  # 0.975",
        ],
    ),
    "math::calculus": (
        "Numeric calculus on expressions written as text such as \"x**2 + 1\", and polynomial helpers.",
        [
            "evaluate{expression, x} — Evaluate an expression in x at a value.",
            "table{expression, start, stop, count} — [x, f(x)] pairs at `count` evenly spaced points.",
            "derivative_at{expression, x, step?} — Numeric derivative at a point (five-point formula).",
            "second_derivative_at{expression, x, step?} — Numeric second derivative at a point.",
            "integrate{expression, start, stop, intervals?} — Definite integral by Simpson's rule.",
            "find_root{expression, low, high, tolerance?} — A root between low and high found by bisection (needs a sign change).",
            "newton_root{expression, guess, tolerance?, max_steps?} — A root found by Newton's method from a starting guess.",
            "minimize{expression, low, high, tolerance?} — x in [low, high] that minimises the expression (golden-section search).",
            "poly_eval{coefficients, x} — Evaluate a polynomial; coefficients run from the highest power down.",
            "poly_derivative{coefficients} — Derivative of a polynomial (highest power first).",
            "poly_integral{coefficients, constant?} — Antiderivative of a polynomial (highest power first).",
            "poly_add{first_poly, second_poly} — Sum of two polynomials.",
            "poly_multiply{first_poly, second_poly} — Product of two polynomials.",
            "quadratic_roots{a, b, c} — Roots of a x^2 + b x + c (complex numbers when there are no real roots).",
            "poly_roots{coefficients} — All roots of a polynomial (real roots as numbers, others complex).",
            "Example: math::calculus::integrate{\"x**2\", 0, 3}  # 9.0",
        ],
    ),
    "math::inference": (
        "Statistical inference: t distribution, confidence intervals, t tests, chi-square tests.",
        [
            "t_cdf{x, df} — Probability that a Student t variable is at most x.",
            "t_pdf{x, df} — Student t probability density at x.",
            "t_critical{confidence, df} — Two-sided critical t value, e.g. 0.95 with df = 10 gives 2.228.",
            "standard_error{values} — Standard error of the mean.",
            "confidence_interval{values, confidence?} — Confidence interval for the mean: mean, lower, upper, margin.",
            "t_test_one_sample{values, hypothesized_mean} — One-sample t test against a hypothesised mean: t, df, p_value (two-sided).",
            "t_test_paired{first_values, second_values} — Paired t test on the differences: t, df, p_value (two-sided).",
            "t_test_welch{first_values, second_values} — Welch two-sample t test (unequal variances): t, df, p_value (two-sided).",
            "cohens_d{first_values, second_values} — Effect size: difference of means in pooled standard deviations.",
            "z_score{value, mean, sd} — How many standard deviations a value is from the mean.",
            "chi_square_p{statistic, df} — Upper-tail probability of a chi-square statistic.",
            "chi_square_test{observed, expected} — Chi-square goodness-of-fit test: statistic, df, p_value.",
            "sample_size_mean{sd, margin, confidence?} — Sample size needed to estimate a mean within a margin of error.",
            "Example: math::inference::confidence_interval{[9.8, 10.1, 10.0, 9.9, 10.2]}",
        ],
    ),
    "optimize": (
        "Curve fitting and optimisation: polynomial and exponential fits, nonlinear model fitting, Nelder-Mead, interpolation.",
        [
            "polyfit{xs, ys, degree} — Least-squares polynomial: coefficients (highest power first) and r_squared.",
            "linear_fit{xs, ys} — Straight line y = slope x + intercept with r_squared.",
            "exp_fit{xs, ys} — Fit y = a exp(b x) by linearising with a logarithm (all y must be positive).",
            "power_fit{xs, ys} — Fit y = a x^b by linearising with logarithms (all x and y must be positive).",
            "log_fit{xs, ys} — Fit y = a + b ln(x) (all x must be positive).",
            "nelder_mead{expression, start, tolerance?, max_iterations?} — Minimise an expression of named variables, e.g. (1-x)^2 + 100*(y-x^2)^2 starting from {\"x\": -1, \"y\": 1}.",
            "fit_model{expression, start, xs, ys, max_iterations?} — Fit a model in x with named parameters to data, e.g. \"a*exp(-k*x)\" with start {\"a\": 1, \"k\": 0.1}; returns parameters and r_squared.",
            "gradient_descent{expression, start, learning_rate?, steps?} — Minimise an expression of named variables by following the numeric gradient downhill.",
            "interpolate{xs, ys, x} — Linear interpolation at x (xs must be increasing; x must lie within their range).",
            "lagrange{xs, ys, x} — Polynomial through all the points, evaluated at x.",
            "Example: optimize::fit_model{\"a * exp(-k * x)\", {\"a\": 1, \"k\": 0.1}, xs, ys}  # fit first-order decay",
        ],
    ),
    "spectra": (
        "Signal and spectrum processing: FFT, smoothing, peak finding, integration, baselines.",
        [
            "fft{values} — Discrete Fourier transform as a list of complex numbers.",
            "ifft{spectrum} — Inverse Fourier transform (complex results; real part is the signal for real series).",
            "fft_magnitudes{values} — Amplitude at each frequency bin up to the Nyquist frequency (scaled so a sine of amplitude A gives A).",
            "frequencies{count, sample_rate} — Frequencies (Hz) of the bins returned by fft_magnitudes for `count` samples.",
            "dominant_frequency{values, sample_rate} — The frequency (Hz) with the largest amplitude, ignoring the constant (0 Hz) component.",
            "power_spectrum{values} — Squared amplitude at each frequency bin.",
            "smooth_moving{values, window} — Centered moving average; windows shrink at the edges so the output has the same length.",
            "smooth_savgol{values, window, order} — Savitzky-Golay smoothing: fit a polynomial in a sliding window (edges use polynomial fits of the end windows).",
            "find_peaks{values, min_height?, min_distance?} — Indices of local maxima, optionally above a height and at least min_distance apart (taller peaks win).",
            "trapezoid{xs, ys} — Area under a curve by the trapezoid rule.",
            "cumulative_trapezoid{xs, ys} — Running area under a curve (starts at 0).",
            "derivative{xs, ys} — Slope at each point (second-order accurate inside, even on uneven spacing; one-sided at the ends).",
            "baseline_linear{xs, ys} — Subtract the straight line between the first and last points.",
            "resample{values, count} — Linearly resample a list of values to a new length.",
            "normalize_peak{values} — Scale so the largest value is 1.",
            "peak_width{xs, ys, peak_index} — Full width at half maximum of a peak (linear interpolation at the half-height crossings).",
            "peak_area{xs, ys, peak_index, half_width_points} — Area of a peak, integrating +/- half_width_points either side of its maximum.",
            "Example: spectra::find_peaks{[0, 2, 1, 3, 0]}  # [1, 3]",
        ],
    ),
    "ml": (
        "Small machine-learning toolkit in plain Python: k-means, k-NN, linear and logistic regression, PCA, metrics.",
        [
            "standardize_columns{X} — Rescale every column to mean 0 and standard deviation 1: returns the new rows, the means and the standard deviations.",
            "train_test_split{X, y, test_fraction?, seed?} — Shuffle and split rows and labels into training and test sets.",
            "linear_regression_multi{X, y, ridge?} — Ordinary least squares with an intercept: coefficients (one per column), intercept and r_squared.",
            "linear_predict{coefficients, intercept, X} — Predictions of a fitted linear model for every row of X.",
            "kmeans{points, k, seed?, iterations?} — k-means clustering with k-means++ starting points: returns centroids, labels, inertia and the iterations used.",
            "knn_classify{train_points, train_labels, query, k?} — Predict the label of a point from its k nearest training points (majority vote).",
            "knn_regress{train_points, train_values, query, k?} — Predict a number as the mean of the k nearest training values.",
            "logistic_fit{X, y, rate?, iterations?, l2?} — Binary logistic regression by gradient descent (y holds 0 or 1; standardise columns first for best results).",
            "logistic_probability{weights, bias, X} — Probability of class 1 for every row of X.",
            "logistic_predict{weights, bias, X, threshold?} — Predicted class (0 or 1) for every row of X.",
            "pca{X, components?} — Principal component analysis: components (loadings), explained variance and ratio, column means, and projected rows.",
            "confusion_matrix{actual, predicted} — Counts of each (actual, predicted) pair: the sorted labels and a matrix with actual classes as rows.",
            "accuracy{actual, predicted} — Fraction of predictions that match.",
            "precision_recall_f1{actual, predicted, positive_label?} — Precision, recall and F1 for one class.",
            "r2_score{actual, predicted} — Coefficient of determination.",
            "mean_squared_error{actual, predicted} — Average squared difference.",
            "mean_absolute_error{actual, predicted} — Average absolute difference.",
            "Example: ml::kmeans{points, 3, 42}  # cluster 2-D points into 3 groups",
        ],
    ),
    "fp": (
        "Functional programming: map, filter, reduce, compose, pipe, memoize, and more. Requires fn{...}.",
        [
            "map{f, values} — Apply f to every item: fp::map{fn{x -> x*2}, [1,2,3]}  # [2, 4, 6]",
            "filter{f, values} — Keep items where f is true: fp::filter{fn{x -> x>2}, [1,2,3,4]}  # [3, 4]",
            "reject{f, values} — Drop items where f is true (inverse of filter).",
            "reduce{f, values, initial?} — Fold items left to right: fp::reduce{fn{a,b -> a+b}, [1,2,3,4]}  # 10",
            "scan{f, values, initial?} — Like reduce but returns every running accumulator.",
            "flat_map{f, values} — Apply f (which returns a list) to every item and flatten one level.",
            "zip_with{f, left, right} — Combine two lists element-by-element with f.",
            "zip_into{f, lists} — Transpose a list-of-lists and apply f(*row) to each row.",
            "apply_map{f, rows} — Call f(*row) for every sub-list in rows.",
            "group_by{f, values} — Dict from str(f(item)) to the list of items that gave it.",
            "count_by{f, values} — Dict from str(f(item)) to how many items gave it.",
            "find{f, values, default?} — First item where f is true, or default.",
            "find_index{f, values} — Index of the first item where f is true, or -1.",
            "partition{f, values} — [matching, not_matching] split into two lists.",
            "sort_by{f, values, descending?} — Sort by the result of f.",
            "min_by{f, values} — Item with the smallest f result.",
            "max_by{f, values} — Item with the largest f result.",
            "all{f, values} — True when f is true for every item.",
            "any{f, values} — True when f is true for at least one item.",
            "none{f, values} — True when f is true for no item.",
            "take_while{f, values} — Items from the start while f stays true.",
            "drop_while{f, values} — Items after the leading run where f is true.",
            "iterate{f, seed, count} — [seed, f(seed), f(f(seed)), ...] for count steps.",
            "pipe{value, functions} — Send value through each function in turn.",
            "compose{f, g} — One function that applies g then f.",
            "memoize{f} — A cached version of f (one-argument functions).",
            "flip{f} — A version of f with its first two arguments swapped.",
            "constantly{value} — A function that always returns value, ignoring its arguments.",
            "identity{value} — Returns value unchanged.",
            "apply{f, args} — Call f(*args): fp::apply{fn{a,b -> a+b}, [3,4]}  # 7",
            "juxt{functions, value} — Apply every function in the list to value and collect the results.",
            "each{f, values} — Call f on every item for side effects; returns None.",
            "Example: fp::pipe{3, [fn{x -> x+1}, fn{x -> x*2}]}  # 8",
            "Example: let slope = fp::compose{fn{y -> y}, fn{expr -> sym_diff{expr, \"x\"}}}",
        ],
    ),
    "iter": (
        "Lazy-style iteration: generate sequences, reshape lists, run-length coding, and more. Requires fn{...}.",
        [
            "generate{f, seed, count} — [seed, f(seed), f(f(seed)), ...] collecting count values.",
            "generate_while{f, seed, predicate} — Like generate but stops when predicate(value) is false.",
            "unfold{f, seed, count} — f(state) returns [value, next_state] or None to stop early.",
            "tabulate{f, count, start?} — [f(start), f(start+1), ..., f(start+count-1)].",
            "cycle{values, count} — Repeat the list until count items are collected.",
            "enumerate_list{values, start?} — [[0,v0],[1,v1],...] with optional start index.",
            "zip_map{keys, values} — Pair two lists into a dict.",
            "window_map{f, values, size} — Apply f to each sliding window of size items.",
            "sliding_reduce{f, values, window} — Reduce each sliding window to a single value.",
            "batch_map{f, values, size} — Cut into chunks and apply f to each chunk.",
            "run_length{values} — [[value, count], ...] run-length encoding.",
            "run_length_decode{runs} — Inverse of run_length.",
            "apply_n{f, value, n} — Apply f to value n times.",
            "chain{lists} — Concatenate a list of lists into one flat list.",
            "distinct_by{f, values} — Keep the first item for each distinct f(item).",
            "split_by{f, values} — Split at items where f is true (delimiters dropped).",
            "tee{f, values} — Call f on each item for side effects; return values unchanged.",
            "indexed_filter{f, values} — [[index, value], ...] where f(index, value) is true.",
            "expand{f, values} — Replace items with f(item) if it returns a list, else keep as-is.",
            "Example: iter::generate{fn{x -> x*2}, 1, 6}  # [1, 2, 4, 8, 16, 32]",
            "Example: iter::window_map{fn{w -> w[0]+w[1]}, [1,2,3,4], 2}  # [3, 5, 7]",
        ],
    ),
    "predicates": (
        "Composable predicate builders. Every function returns a function suitable for fp::filter, fp::all, etc. Requires fn{...}.",
        [
            "equals{expected} — True when value == expected.",
            "not_equals{expected} — True when value != expected.",
            "greater_than{threshold} / greater_or_equal{threshold} — Numeric comparison.",
            "less_than{threshold} / less_or_equal{threshold} — Numeric comparison.",
            "between{low, high} — True when low <= value <= high.",
            "is_in{collection} / not_in{collection} — Membership test.",
            "has_prefix{prefix} / has_suffix{suffix} — String starts/ends with.",
            "contains{substring} — True when substring is in str(value).",
            "matches{pattern} — True when the full string matches the regex pattern.",
            "is_type{type_name} — True when type(value).__name__ == type_name.",
            "is_none{} / is_not_none{} — None check (call with no arguments).",
            "is_truthy{} / is_falsy{} — Bool conversion.",
            "has_key{key} — True when value is a dict containing key.",
            "length_equals{n} / length_at_least{n} / length_at_most{n} — Length tests.",
            "key_satisfies{key, predicate} — True when predicate(d[key]) is true for a dict d.",
            "not_pred{f} — Negate a predicate.",
            "and_pred{f, g} — True when both predicates are true.",
            "or_pred{f, g} — True when at least one predicate is true.",
            "all_pred{predicates} — True when every predicate in the list is true.",
            "any_pred{predicates} — True when at least one predicate in the list is true.",
            "Example: fp::filter{predicates::between{2, 4}, [1,2,3,4,5]}  # [2, 3, 4]",
            "Example: fp::filter{predicates::and_pred{predicates::greater_than{0}, predicates::less_than{10}}, data}",
        ],
    ),
    "pipeline": (
        "Build and run named multi-step data-transformation pipelines. Requires fn{...}.",
        [
            "step{name, f} — A single named pipeline step: [name, function].",
            "run{steps, data} — Run a pipeline and return the final result.",
            "run_traced{steps, data} — Run and return {result, trace} where trace lists each step's output.",
            "run_each{steps, data_list} — Run the same pipeline on every item in data_list.",
            "run_parallel{pipelines, data} — Run several pipelines on the same data; collect results.",
            "run_conditional{condition, if_true_steps, if_false_steps, data} — Branch on condition(data).",
            "run_while{condition, steps, data, max_iterations?} — Repeat while condition(data) is true.",
            "run_until{condition, steps, data, max_iterations?} — Repeat until condition(data) is true.",
            "append_step{steps, name, f} — New pipeline with one more step at the end.",
            "prepend_step{steps, name, f} — New pipeline with one more step at the front.",
            "concat_pipelines{a, b} — Join two pipelines into one.",
            "step_names{steps} — List the names of steps in order.",
            "Example: let clean = pipeline::step{\"strip\", fn{s -> s.strip()}}",
            "Example: pipeline::run{[clean, upper], \"  hello  \"}  # \"HELLO\"",
        ],
    ),
    "state": (
        "Thread-safe mutable atoms and key-value stores with optional validators and change watchers. Requires fn{...}.",
        [
            "atom{initial, validator?} — Create a mutable container. validator is called on every new value.",
            "deref{atom} — Read the current value of an atom.",
            "swap{atom, f} — Replace the value with f(current), return the new value.",
            "reset_atom{atom, value} — Replace the value unconditionally, return the new value.",
            "watch{atom_or_store, handler} — Call handler(old, new) on every change. Returns handler.",
            "unwatch{atom_or_store, handler} — Remove a previously added watcher.",
            "store{initial?} — Create a key-value store, optionally pre-populated from a dict variable.",
            "store_get{store, key, default?} — Get a value by key.",
            "store_set{store, key, value} — Set a value and return it.",
            "store_update{store, mapping} — Merge a dict into the store.",
            "store_delete{store, key} — Remove a key; returns True if it existed.",
            "store_all{store} — Snapshot of the whole store as a dict.",
            "computed{f, atoms} — Call f(*[deref(a) for a in atoms]); recompute each time.",
            "Example: let c = state::atom{0}  then  state::swap{c, fn{x -> x+1}}",
            "Note: pass initial store data via a variable — let d = {...} then state::store{d}.",
        ],
    ),
    "events": (
        "In-process publish/subscribe event bus. Requires fn{...}.",
        [
            "subscribe{event, handler} — Register handler for an event. Returns the handler.",
            "once{event, handler} — Like subscribe but fires only the first time.",
            "unsubscribe{event, handler?} — Remove one handler, or all handlers if handler is omitted.",
            "publish{event, data?} — Fire an event. Returns {delivered, errors}.",
            "publish_many{events} — Fire several events; each is [event] or [event, data].",
            "subscribers{event} — Number of handlers currently registered for an event.",
            "log{limit?} — The most recent limit events that have been fired (default 100).",
            "clear_log{} — Clear the event log.",
            "reset{} — Remove all handlers and clear the log.",
            "Example: events::subscribe{\"data\", fn{d -> state::reset_atom{last, d}}}",
            "Example: events::publish{\"data\", 42}",
        ],
    ),
    "async": (
        "Concurrent execution with threads: parallel map, race, timeout, and timing. Requires fn{...}.",
        [
            "parallel_map{f, values, workers?} — Apply f to every item using a thread pool.",
            "parallel_filter{f, values, workers?} — Keep items where f is true, evaluated in parallel.",
            "parallel_all{f, values, workers?} — True when f is true for every item, in parallel.",
            "parallel_any{f, values, workers?} — True when f is true for any item, in parallel.",
            "parallel_map_indexed{f, values, workers?} — Apply f(index, value) in parallel.",
            "run_all{functions} — Run zero-argument functions concurrently, collect all results.",
            "race{functions, timeout?} — Return the result of whichever function finishes first.",
            "with_timeout{f, timeout} — Call f() and raise TimeoutError if it exceeds timeout seconds.",
            "timed{f} — Call f() and return [result, elapsed_seconds].",
            "Example: async::parallel_map{fn{x -> x*2}, [1,2,3,4]}  # [2, 4, 6, 8]",
            "Example: async::run_all{[fn{-> fetch_a{}}, fn{-> fetch_b{}}]}",
            "Note: run_all and race take zero-argument functions — fn{-> expr}, not values.",
        ],
    ),
    "functional": (
        "Higher-order helpers that take functions: fn{x -> x * 2} or a function reference fn{math::numbers::is_prime}.",
        [
            "transform{values, function} — Apply a function to every item: transform{[1, 2], fn{x -> x * 10}} gives [10, 20].",
            "select{values, predicate} — Keep the items for which the function is true.",
            "reject{values, predicate} — Drop the items for which the function is true.",
            "fold{values, function, initial?} — Combine items one by one: fold{[1, 2, 3], fn{a, b -> a + b}} gives 6.",
            "scan{values, function, initial} — Like fold but returns every running result, starting with the initial value.",
            "each{values, function} — Call a function on every item for its side effects; returns how many items were visited.",
            "sort_by{values, key_function, descending?} — Sort items by the result of a function.",
            "max_by{values, key_function} — The item with the largest function result.",
            "min_by{values, key_function} — The item with the smallest function result.",
            "sum_by{values, function} — Sum of a function applied to every item.",
            "group_by{values, key_function} — Dictionary from each function result to the list of items that gave it.",
            "index_by{values, key_function} — Dictionary from each function result to the (last) item that gave it.",
            "partition_by{values, predicate} — Split into [matching, not matching].",
            "unique_by{values, key_function} — Keep the first item for each distinct function result.",
            "find_first{values, predicate, default?} — The first item for which the function is true, or default.",
            "find_index{values, predicate} — Index of the first item for which the function is true, or -1.",
            "any_match{values, predicate} — True if the function is true for at least one item.",
            "all_match{values, predicate} — True if the function is true for every item.",
            "none_match{values, predicate} — True if the function is true for no item.",
            "count_if{values, predicate} — How many items the function is true for.",
            "take_while{values, predicate} — Items from the start while the function stays true.",
            "drop_while{values, predicate} — Everything after the leading items for which the function is true.",
            "flat_map{values, function} — Apply a function that returns lists and join the results.",
            "zip_with{first_values, second_values, function} — Combine two lists item by item with a function of two arguments.",
            "times{count, function} — Call a function with 0, 1, ... count - 1 and collect the results.",
            "iterate{function, start, count} — Start, f(start), f(f(start)), ... for `count` values.",
            "apply_n{function, start, count} — Apply a function to a value `count` times.",
            "pipe{start, functions...} — Send a value through functions in order: pipe{3, fn{x -> x + 1}, fn{x -> x * 2}} gives 8.",
            "compose{functions...} — One function that applies the given functions from right to left.",
            "memoize{function} — A version of a one-argument function that remembers earlier results.",
            "Example: functional::select{[1, 2, 3, 4], fn{x -> x % 2 == 0}}  # [2, 4]",
        ],
    ),
    "sequences": (
        "Slicing, chunking, searching, and combinatorics for lists.",
        [
            "first{values, default?} — First item, or default when empty.",
            "last{values, default?} — Last item, or default when empty.",
            "nth{values, index, default?} — Item at index (negative counts from the end), or default.",
            "take{values, n} — First n items.",
            "drop{values, n} — Everything after the first n items.",
            "take_last{values, n} — Last n items.",
            "chunk{values, size} — Split into consecutive pieces of at most `size` items.",
            "window{values, size} — Sliding windows of exactly `size` items.",
            "rotate{values, steps} — Rotate left by steps (negative rotates right).",
            "interleave{left, right} — Alternate items from two lists; leftovers are appended.",
            "flatten_deep{values} — Flatten nested lists to any depth.",
            "repeat{value, count} — A list holding `value` repeated `count` times.",
            "index_of{values, item} — Index of the first match, or -1.",
            "indices_of{values, item} — Every index where item occurs.",
            "min_index{values} — Index of the smallest item.",
            "max_index{values} — Index of the largest item.",
            "range_list{start, stop, step?} — Numbers from start up to (not including) stop.",
            "linspace{start, stop, count} — `count` evenly spaced numbers from start to stop, inclusive.",
            "combinations{values, size} — All unordered selections of `size` items.",
            "permutations{values, size?} — All ordered arrangements of `size` items (default: all of them).",
            "cartesian{left, right} — Every [a, b] pair from two lists.",
            "dedupe{values} — Remove duplicates but keep the original order.",
            "split_at{values, index} — Split a list in two at an index.",
            "Example: sequences::chunk{[1, 2, 3, 4, 5], 2}  # [[1, 2], [3, 4], [5]]",
        ],
    ),
    "sets": (
        "Set operations on lists. Order of first appearance is kept and duplicates are removed.",
        [
            "unique_of{values} — Remove duplicates, keeping order.",
            "union{lists...} — Items that appear in any list.",
            "intersection{lists...} — Items that appear in every list.",
            "difference{first_values, second_values} — Items in the first list but not the second.",
            "symmetric_difference{first_values, second_values} — Items in exactly one of the two lists.",
            "is_subset{candidate, whole} — True if every item of candidate is in whole.",
            "is_superset{whole, candidate} — True if whole contains every item of candidate.",
            "is_disjoint{first_values, second_values} — True if the lists share no items.",
            "jaccard{first_values, second_values} — Overlap between two lists: shared items divided by all items (0 to 1).",
            "powerset{values} — Every subset of a list (up to 16 items).",
            "contains_all{values, items...} — True if the list contains every given item.",
            "Example: sets::intersection{[1, 2, 3], [2, 3, 4]}  # [2, 3]",
        ],
    ),
    "maps": (
        "Dictionary helpers: merge, invert, pick, nested get/set, flatten.",
        [
            "keys{mapping} — List of keys.",
            "values{mapping} — List of values.",
            "pairs{mapping} — List of [key, value] pairs.",
            "from_pairs{entries} — Dictionary from a list of [key, value] pairs.",
            "size{mapping} — Number of entries.",
            "has_key{mapping, key} — True if the key exists.",
            "get_or{mapping, key, default?} — Value for key, or default if missing.",
            "merge{mappings...} — Combine dictionaries; later ones win.",
            "invert{mapping} — Swap keys and values.",
            "pick{mapping, names...} — A copy with only the given keys.",
            "omit{mapping, names...} — A copy without the given keys.",
            "sort_by_key{mapping, descending?} — A copy ordered by key.",
            "sort_by_value{mapping, descending?} — A copy ordered by value.",
            "deep_get{mapping, path, default?} — Read a nested value using a dotted path such as 'a.b.0'.",
            "deep_set{mapping, path, value} — A copy with a nested value set by dotted path (missing levels are created).",
            "flatten_keys{mapping, separator?} — Turn nested dictionaries into one level with joined keys.",
            "unflatten_keys{mapping, separator?} — Undo flatten_keys: split keys on the separator into nested dictionaries.",
            "count_values{items} — Dictionary of how many times each item appears in a list.",
            "Example: maps::deep_get{config, \"db.port\"}  # config is a dictionary like {\"db\": {\"port\": 5432}}",
        ],
    ),
    "tables": (
        "Work with tables stored as lists of dictionaries (rows), e.g. from read_csv.",
        [
            "parse_csv{text, delimiter?} — Parse CSV text (with a header row) into a list of dictionaries.",
            "to_csv{rows, delimiter?} — Turn rows into CSV text with a header line.",
            "columns{rows} — Column names in order of first appearance.",
            "column{rows, name} — All values in one column.",
            "select{rows, names...} — Keep only the named columns.",
            "where{rows, name, value} — Rows where a column equals a value.",
            "sort_rows{rows, name, descending?} — Sort rows by a column.",
            "group_by{rows, name} — Group rows into a dictionary keyed by a column's values.",
            "unique_values{rows, name} — Distinct values in a column, in order of appearance.",
            "add_column{rows, name, values} — Return new rows with an extra column filled from a list.",
            "to_matrix{rows, names...} — Rows as lists of values (for the named columns, or all columns).",
            "Example: tables::sort_rows{rows, \"mass\", True}",
        ],
    ),
    "sql": (
        "SQLite made simple: connect, declare tables in one call, then insert, find, update and delete without writing SQL.",
        [
            "connect{path?, database?, wal?, foreign_keys?} — Open (or create) a database file and name the connection; set wal to True for write-ahead logging.",
            "close{database?} — Close a connection; returns True if it was open.",
            "close_all{} — Close every open connection; returns how many were closed.",
            "connections{} — Names of the open connections.",
            "is_connected{database?} — True if a connection with this name is open.",
            "init_schema{schema, database?} — Create missing tables, add missing columns and indexes in one call; replaces a hand-written init_db.",
            "run{statement, params?, database?} — Run INSERT, UPDATE, DELETE or other SQL; returns changes and last_id.",
            "run_many{statement, rows, database?} — Run one statement for many parameter sets, atomically; returns total changes.",
            "script{statement, database?} — Run several SQL statements separated by semicolons.",
            "query{statement, params?, database?} — Run a SELECT; returns a list of dictionaries, one per row.",
            "query_one{statement, params?, database?} — Run a SELECT; returns the first row as a dictionary, or None.",
            "scalar{statement, params?, database?} — Run a SELECT; returns the first column of the first row, or None.",
            "insert{table_name, row, database?} — Insert a dictionary as a row; returns the new row id.",
            "insert_many{table_name, rows, database?} — Insert a list of dictionaries atomically; returns how many rows were added.",
            "upsert{table_name, row, key, database?} — Insert a row, or update it if the key column(s) already exist (they need a UNIQUE or PRIMARY KEY).",
            "find{table_name, where?, order_by?, limit?, offset?, database?} — Rows of a table as dictionaries, filtered by a where dictionary.",
            "find_one{table_name, where?, order_by?, database?} — The first matching row as a dictionary, or None.",
            "get{table_name, key_value, key_column?, database?} — The row whose key column (default id) equals a value, or None.",
            "update{table_name, changes, where, database?} — Change matching rows; returns how many changed. Pass \"*\" as where to change every row.",
            "delete{table_name, where, database?} — Delete matching rows; returns how many were removed. Pass \"*\" as where to delete every row.",
            "count{table_name, where?, database?} — Number of matching rows.",
            "exists{table_name, where?, database?} — True if at least one row matches.",
            "tables{database?} — Names of the tables in the database.",
            "table_exists{table_name, database?} — True if the table exists.",
            "columns{table_name, database?} — Column details: name, type, not_null, default and primary_key.",
            "drop_table{table_name, database?} — Delete a table; returns True if it existed.",
            "clear_table{table_name, database?} — Remove every row from a table; returns how many were removed.",
            "begin{database?} — Start a transaction; changes are kept only after commit.",
            "commit{database?} — Save the open transaction; returns False if none was open.",
            "rollback{database?} — Undo the open transaction; returns False if none was open.",
            "pragma{pragma_name, pragma_value?, database?} — Read or set a SQLite pragma such as foreign_keys or user_version.",
            "backup{destination, database?} — Copy the database to a file; returns the destination path.",
            "vacuum{database?} — Rebuild the file to reclaim unused space.",
            "dump{database?} — The whole database as SQL text.",
            "schema_text{database?} — The CREATE statements for every table and index.",
            "export_csv{table_name, where?, database?} — A table's rows as CSV text with a header line.",
            "import_csv{table_name, csv_text, database?} — Insert the rows of CSV text (with a header line); returns how many were added.",
            "Example: sql::connect{\"app.db\"}; sql::init_schema{schema}; sql::insert{\"users\", user}; sql::find{\"users\", where}",
        ],
    ),
    "graphs": (
        "Graph algorithms. A graph is a dictionary of node: neighbours, e.g. {\"a\": [\"b\"]}, or with weights {\"a\": {\"b\": 2}}.",
        [
            "edges_to_graph{edges, directed?} — Build a graph from [from, to] or [from, to, weight] edges.",
            "nodes{graph} — All nodes of a graph.",
            "edge_count{graph, directed?} — Number of edges (set directed to false to count each two-way link once).",
            "neighbors{graph, node} — Nodes reachable from a node in one step.",
            "degree{graph, node} — Number of edges leaving a node.",
            "bfs{graph, start} — Nodes in breadth-first order from a start node.",
            "dfs{graph, start} — Nodes in depth-first order from a start node.",
            "shortest_path{graph, start, goal} — Fewest-step path from start to goal, or None.",
            "dijkstra{graph, start, goal} — Cheapest weighted path: returns distance and path, or None if unreachable.",
            "topological_sort{graph} — Order nodes so every edge points forward (error if there is a cycle).",
            "has_cycle{graph} — True if a directed graph contains a cycle.",
            "connected_components{graph} — Groups of nodes that are linked to each other (edges treated as two-way).",
            "is_connected{graph} — True if all nodes belong to one connected group.",
            "Example: graphs::shortest_path{g, \"a\", \"c\"}  # g = {\"a\": [\"b\"], \"b\": [\"c\"], \"c\": []} gives [\"a\", \"b\", \"c\"]",
        ],
    ),
    "text::utils": (
        "Padding, case conversion, slugs, wrapping, and similarity for text.",
        [
            "pad_left{text, width, fill?} — Pad on the left to a minimum width.",
            "pad_right{text, width, fill?} — Pad on the right to a minimum width.",
            "center{text, width, fill?} — Centre within a minimum width.",
            "truncate{text, length, suffix?} — Shorten to at most `length` characters, ending with suffix when cut.",
            "words{text} — Split into words (letters and digits).",
            "word_count{text} — Number of words.",
            "lines{text} — Split into lines without line endings.",
            "snake_case{text} — hello_world",
            "kebab_case{text} — hello-world",
            "camel_case{text} — helloWorld",
            "pascal_case{text} — HelloWorld",
            "slugify{text} — URL-friendly lowercase text with hyphens.",
            "is_palindrome{text} — True if text reads the same backwards, ignoring case, spaces and punctuation.",
            "is_numeric{text} — True if text can be read as a number.",
            "levenshtein{first, second} — Edit distance: fewest single-character changes turning one text into the other.",
            "similarity{first, second} — Similarity from 0 (different) to 1 (identical).",
            "wrap{text, width} — Wrap text into a list of lines of at most `width` characters.",
            "indent{text, prefix?} — Add a prefix to the start of every non-empty line.",
            "dedent{text} — Remove common leading whitespace from every line.",
            "remove_prefix{text, prefix} — Remove a prefix if present.",
            "remove_suffix{text, suffix} — Remove a suffix if present.",
            "repeat_text{text, count} — Repeat text `count` times.",
            "contains_any{text, parts...} — True if text contains any of the given pieces.",
            "Example: text::utils::snake_case{\"Hello World\"}  # hello_world",
        ],
    ),
    "templates": (
        "Fill text templates: $name placeholders replaced from a dictionary. In ChemQL source write $${name} for the braced form, because a plain ${...} in a string is ChemQL's own interpolation.",
        [
            "render{template, values} — Replace every placeholder; a missing value is an error.",
            "render_safe{template, values} — Replace the placeholders that have values and leave the others untouched.",
            "placeholders{template} — Names of the placeholders in a template, in order of first appearance.",
            "render_each{template, items, separator?} — Render a template once per dictionary in a list and join the results.",
            "render_row{template, row} — Render a template using a list's items as $1, $2, ... (1-based).",
            "Example: templates::render{\"Hello $name!\", values}  # values = {\"name\": \"Ada\"}",
        ],
    ),
    "regex": (
        "Regular-expression matching, extraction, splitting, and replacing.",
        [
            "is_valid{pattern} — True if the pattern is a valid regular expression.",
            "is_match{pattern, text, flags?} — True if the pattern matches anywhere in the text.",
            "full_match{pattern, text, flags?} — True if the pattern matches the whole text.",
            "search{pattern, text, flags?} — The first matching piece of text, or None.",
            "first_index{pattern, text, flags?} — Position of the first match, or -1.",
            "find_all{pattern, text, flags?} — Every non-overlapping match as text.",
            "count_matches{pattern, text, flags?} — How many non-overlapping matches there are.",
            "groups{pattern, text, flags?} — The capture groups of the first match, or None.",
            "named_groups{pattern, text, flags?} — Named capture groups of the first match as a dictionary, or None.",
            "find_all_groups{pattern, text, flags?} — Capture groups of every match, one list per match.",
            "split_by{pattern, text, flags?} — Split text wherever the pattern matches.",
            "replace_all{pattern, replacement, text, flags?} — Replace every match (use \\1 or \\g<name> in the replacement for groups).",
            "replace_first{pattern, replacement, text, flags?} — Replace only the first match.",
            "escape_text{text} — Escape special characters so text matches literally.",
            "extract_numbers{text} — Every number in the text (integers, decimals, exponents) as numbers.",
            "Example: regex::find_all{\"[0-9]+\", \"a1 b22 c333\"}  # [\"1\", \"22\", \"333\"]",
        ],
    ),
    "diff": (
        "Compare texts: unified diffs, line and word changes, similarity.",
        [
            "unified{old_text, new_text, old_name?, new_name?, context?} — A unified diff (as used by patch and git) between two texts.",
            "line_changes{old_text, new_text} — List of {op, old, new} blocks: equal, replace, delete or insert, in order.",
            "summary{old_text, new_text} — How many lines were added, removed and left unchanged.",
            "word_changes{old_text, new_text} — Word-level changes as [op, text] pairs where op is equal, delete or insert.",
            "similarity{old_text, new_text} — Similarity from 0 to 1 based on matching characters.",
            "is_identical{old_text, new_text} — True if the texts have the same lines (ignoring line-ending style).",
            "close_matches{word, candidates, count?, cutoff?} — The candidates most similar to a word (for 'did you mean' suggestions).",
            "Example: diff::summary{\"a\\nb\", \"a\\nc\"}  # {\"added\": 1, \"removed\": 1, \"unchanged\": 1}",
        ],
    ),
    "validate": (
        "Check whether text looks like an email, URL, IP address, UUID, date, CAS number, and more.",
        [
            "is_email{text} — True for a plausible email address.",
            "is_url{text} — True for an http, https, or ftp URL with a host.",
            "is_ipv4{text} — True for a dotted IPv4 address.",
            "is_ipv6{text} — True for an IPv6 address.",
            "is_uuid{text} — True for a UUID such as 123e4567-e89b-12d3-a456-426614174000.",
            "is_hex_color{text} — True for #rgb or #rrggbb.",
            "is_integer_text{text} — True if text is a whole number such as -12.",
            "is_float_text{text} — True if text can be read as a decimal number.",
            "is_iso_date{text} — True for a real calendar date written YYYY-MM-DD.",
            "is_iso_datetime{text} — True for an ISO 8601 date and time such as 2026-10-24T11:57:14.",
            "is_json{text} — True if text is valid JSON.",
            "is_identifier{text} — True if text is a valid variable name.",
            "is_ascii{text} — True if every character is plain ASCII.",
            "luhn_valid{text} — True if a card or ID number passes the Luhn checksum.",
            "is_isbn{text} — True for a valid ISBN-10 or ISBN-13.",
            "is_cas_number{text} — True for a valid CAS Registry Number such as 7732-18-5 (water).",
            "is_in_range{value, low, high} — True if low <= value <= high.",
            "Example: validate::is_email{\"ada@example.com\"}  # True",
        ],
    ),
    "fmt": (
        "Number and table formatting, significant figures, and number words.",
        [
            "thousands{number, decimals?} — Group digits with commas, e.g. 1,234,567.89.",
            "fixed{number, decimals?} — Fixed number of decimal places.",
            "scientific{number, digits?} — Scientific notation with the given number of significant digits.",
            "percent{fraction, decimals?} — A fraction written as a percentage: 0.256 gives 25.6%.",
            "ordinal{number} — 1st, 2nd, 3rd, 4th, ...",
            "human_bytes{count, decimals?} — Sizes such as 1.5 MB (powers of 1000).",
            "si_format{number, unit?, digits?} — Write with an SI prefix, e.g. 0.0000123 gives 12.3 u.",
            "sig_figs{number, figures} — Round a number to a number of significant figures.",
            "sig_figs_text{number, figures} — Round to significant figures as text, keeping trailing zeros (e.g. 2.50).",
            "count_sig_figs{text} — Count significant figures in text such as 0.00120 (3); trailing zeros of whole numbers do not count.",
            "plural{count, singular, plural_form?} — Pick singular or plural: 1 mole, 2 moles.",
            "bar{value, maximum, width?} — A text progress bar such as [#####-----] 50%.",
            "to_words{number} — An integer in English words: 1234 gives one thousand two hundred thirty-four.",
            "table{rows, headers?} — Draw a text table from a list of rows (lists), with optional headers.",
            "Example: fmt::sig_figs_text{0.00123456, 3}  # 0.00123",
        ],
    ),
    "encoding": (
        "Base64, hex, URL, HTML, and character-code encoding of text (UTF-8).",
        [
            "base64_encode{text} — Encode text as Base64.",
            "base64_decode{text} — Decode Base64 into text.",
            "base64url_encode{text} — Encode text as URL-safe Base64 (no padding).",
            "base64url_decode{text} — Decode URL-safe Base64 (padding optional).",
            "hex_encode{text} — Encode text as hexadecimal.",
            "hex_decode{text} — Decode hexadecimal into text.",
            "url_encode{text} — Percent-encode text for use in a URL.",
            "url_decode{text} — Decode percent-encoded text.",
            "html_escape{text} — Escape & < > and quotes for HTML.",
            "html_unescape{text} — Turn HTML entities back into characters.",
            "char_codes{text} — Unicode code points of every character.",
            "from_char_codes{codes} — Build text from Unicode code points.",
            "Example: encoding::base64_encode{\"hello\"}  # aGVsbG8=",
        ],
    ),
    "hashing": (
        "Checksums, message digests, HMAC, and random identifiers.",
        [
            "md5{text} — MD5 hex digest (not for security).",
            "sha1{text} — SHA-1 hex digest (not for security).",
            "sha256{text} — SHA-256 hex digest.",
            "sha512{text} — SHA-512 hex digest.",
            "blake2b{text} — BLAKE2b hex digest.",
            "hmac_sha256{key, text} — HMAC-SHA256 hex digest of text using a secret key.",
            "crc32{text} — CRC-32 checksum as an integer.",
            "file_sha256{path} — SHA-256 hex digest of a file's contents.",
            "uuid4{} — A random UUID.",
            "token_hex{nbytes?} — Cryptographically secure random hex text of `nbytes` bytes.",
            "Example: hashing::sha256{\"abc\"}",
        ],
    ),
    "ciphers": (
        "Classic ciphers for puzzles and teaching (not secure).",
        [
            "caesar{text, shift} — Shift every letter forward by `shift` places.",
            "caesar_decode{text, shift} — Undo a Caesar shift.",
            "rot13{text} — ROT13 (applying it twice gives the original).",
            "atbash{text} — Swap each letter with its mirror (a-z, b-y, ...).",
            "vigenere{text, key} — Encrypt with a repeating keyword.",
            "vigenere_decode{text, key} — Decrypt text made with vigenere.",
            "morse_encode{text} — Text to Morse code (letters separated by spaces, words by ' / ').",
            "morse_decode{text} — Morse code back to text.",
            "rail_fence{text, rails} — Zig-zag transposition cipher with the given number of rails.",
            "rail_fence_decode{text, rails} — Undo rail_fence.",
            "Example: ciphers::caesar{\"Hello\", 3}  # Khoor",
        ],
    ),
    "colors": (
        "Colour conversion and contrast. Colours are hex text like #ff8800 or [r, g, b] lists (0-255).",
        [
            "hex_to_rgb{color} — Convert hex text or a colour name to [r, g, b].",
            "rgb_to_hex{rgb} — Convert [r, g, b] (0-255) to hex text.",
            "rgb_to_hsl{color} — Convert a colour to [hue 0-360, saturation 0-100, lightness 0-100].",
            "hsl_to_rgb{hue, saturation, lightness} — Convert hue (0-360), saturation and lightness (0-100) to [r, g, b].",
            "rgb_to_hsv{color} — Convert a colour to [hue 0-360, saturation 0-100, value 0-100].",
            "blend{first_color, second_color, amount?} — Mix two colours; amount 0 gives the first, 1 the second.",
            "lighten{color, amount} — Move a colour towards white by amount (0-1).",
            "darken{color, amount} — Move a colour towards black by amount (0-1).",
            "complement{color} — The colour with its hue rotated by 180 degrees.",
            "luminance{color} — Relative luminance (WCAG), 0 for black to 1 for white.",
            "contrast_ratio{first_color, second_color} — WCAG contrast ratio between two colours (1 to 21).",
            "is_light{color} — True if black text would be more readable on this colour than white.",
            "Example: colors::rgb_to_hex{[255, 136, 0]}  # #ff8800",
        ],
    ),
    "toml": (
        "Read and write TOML configuration text.",
        [
            "parse{toml_text} — Parse TOML text into dictionaries, lists and values.",
            "is_valid{toml_text} — True if the text is valid TOML.",
            "dumps{data} — Write a dictionary as TOML text (tables for nested dictionaries, [[arrays]] for lists of dictionaries).",
            "Example: toml::parse{\"name = \\\"demo\\\"\\nversion = 2\"}  # {\"name\": \"demo\", \"version\": 2}",
        ],
    ),
    "xmldoc": (
        "Parse, search and write XML. A node is a dictionary: {tag, attrs, text, children}.",
        [
            "parse{xml_text} — Parse XML text into a nested node dictionary.",
            "is_valid{xml_text} — True if the text is well-formed XML without DTDs.",
            "find_all{source, path} — Every node matching a path such as item or a/b/c (use .// for any depth); source is XML text or a node.",
            "find{source, path} — The first node matching a path, or None.",
            "text_of{source, path} — Text of the first node matching a path, or None.",
            "attribute{node, name, default?} — An attribute of a node dictionary.",
            "to_xml{node, pretty?} — Write a node dictionary as XML text.",
            "escape_text{value} — Escape & < > for use inside XML text.",
            "tags{source} — Every distinct tag name in a document.",
            "Example: xmldoc::text_of{\"<a><b>hi</b></a>\", \"b\"}  # hi",
        ],
    ),
    "geometry": (
        "Areas, volumes, distances, and polygon helpers (angles in degrees).",
        [
            "circle_area{radius} — Area of a circle.",
            "circle_circumference{radius} — Circumference of a circle.",
            "sphere_volume{radius} — Volume of a sphere.",
            "sphere_area{radius} — Surface area of a sphere.",
            "cylinder_volume{radius, height} — Volume of a cylinder.",
            "cylinder_area{radius, height} — Total surface area of a cylinder.",
            "cone_volume{radius, height} — Volume of a cone.",
            "triangle_area{base, height} — Area of a triangle from base and height.",
            "triangle_area_sides{a, b, c} — Area of a triangle from its three side lengths (Heron's formula).",
            "triangle_angles{a, b, c} — The three angles (degrees) opposite sides a, b, c.",
            "regular_polygon_area{sides, length} — Area of a regular polygon with the given number of sides and side length.",
            "distance{p, q} — Distance between two points of any equal dimension.",
            "midpoint{p, q} — Midpoint between two points.",
            "slope{p, q} — Slope of the line through two [x, y] points.",
            "rotate_point{point, degrees_angle, center?} — Rotate an [x, y] point counter-clockwise about a centre (default origin).",
            "polygon_area{points} — Area of a polygon from its vertices (shoelace formula).",
            "polygon_perimeter{points} — Perimeter of a polygon from its vertices.",
            "centroid{points} — Average position of a set of [x, y] points.",
            "bounding_box{points} — [min_x, min_y, max_x, max_y] around a set of points.",
            "point_in_polygon{point, polygon} — True if a point lies inside a polygon (ray casting).",
            "convex_hull{points} — Vertices of the convex hull in counter-clockwise order.",
            "line_intersection{p1, p2, p3, p4} — Intersection of line p1-p2 with line p3-p4, or None if parallel.",
            "Example: geometry::polygon_area{[[0, 0], [4, 0], [4, 3]]}  # 6.0",
        ],
    ),
    "physics": (
        "Physics formulas in SI units: motion, energy, waves, light, electricity, and orbits.",
        [
            "velocity_after{initial_velocity, acceleration, time} — Final velocity v = v0 + a t.",
            "distance_traveled{initial_velocity, acceleration, time} — Distance s = v0 t + a t^2 / 2.",
            "kinetic_energy{mass, velocity} — Kinetic energy 1/2 m v^2 in joules.",
            "potential_energy{mass, height, gravity?} — Gravitational potential energy m g h in joules.",
            "momentum{mass, velocity} — Momentum m v.",
            "force{mass, acceleration} — Force F = m a in newtons.",
            "work{applied_force, distance, angle_degrees?} — Work done by a force over a distance at an angle (degrees).",
            "power{energy_joules, time} — Power = work / time in watts.",
            "gravitational_force{mass_one, mass_two, distance} — Newton's law of gravitation in newtons.",
            "escape_velocity{mass, radius} — Escape velocity from a body of given mass (kg) and radius (m).",
            "orbital_period{central_mass, orbit_radius} — Period (s) of a circular orbit around a mass.",
            "projectile_range{speed, angle_degrees, gravity?} — Horizontal range on level ground (no air resistance).",
            "projectile_max_height{speed, angle_degrees, gravity?} — Peak height reached (no air resistance).",
            "projectile_flight_time{speed, angle_degrees, gravity?} — Time in the air on level ground (no air resistance).",
            "free_fall_time{height, gravity?} — Time to fall from rest through a height.",
            "pendulum_period{length, gravity?} — Period of a simple pendulum for small swings.",
            "spring_energy{spring_constant, stretch} — Energy stored in a spring, 1/2 k x^2.",
            "wave_speed{frequency, wavelength} — Wave speed = frequency x wavelength.",
            "frequency_from_wavelength{wavelength} — Frequency (Hz) of light with the given wavelength (m).",
            "wavelength_from_frequency{frequency} — Wavelength (m) of light with the given frequency (Hz).",
            "photon_energy{frequency} — Photon energy E = h f in joules.",
            "photon_energy_from_wavelength{wavelength} — Photon energy E = h c / wavelength in joules.",
            "de_broglie_wavelength{mass, velocity} — de Broglie wavelength h / (m v) in metres.",
            "rydberg_wavelength{lower_level, upper_level, charge?} — Wavelength (m) of a hydrogen-like transition between two energy levels.",
            "ohms_law_voltage{current, resistance} — Voltage V = I R.",
            "electric_power{voltage, current} — Electric power P = V I in watts.",
            "resistors_series{resistances...} — Total resistance of resistors in series.",
            "resistors_parallel{resistances...} — Total resistance of resistors in parallel.",
            "doppler_frequency{source_frequency, source_speed, observer_speed?, medium_speed?} — Observed frequency; positive speeds mean source and observer move toward each other.",
            "mass_energy{mass} — Rest energy E = m c^2 in joules.",
            "Example: physics::photon_energy_from_wavelength{500e-9}  # joules",
        ],
    ),
    "finance": (
        "Interest, loans, present value, and investment calculations. Rates are fractions (0.05 = 5%).",
        [
            "simple_interest{principal, rate, years} — Interest earned with no compounding.",
            "compound_interest{principal, rate, years, periods_per_year?} — Final amount with interest compounded periods_per_year times a year.",
            "continuous_compound{principal, rate, years} — Final amount with continuous compounding.",
            "future_value{present, rate, years} — Value after growing at a yearly rate.",
            "present_value{future, rate, years} — Today's value of an amount received in the future.",
            "loan_payment{principal, annual_rate, years, payments_per_year?} — Regular payment that repays a loan.",
            "loan_schedule{principal, annual_rate, years, payments_per_year?} — Each payment's split into interest and principal, with the remaining balance.",
            "annuity_future_value{payment, rate, periods} — Value of equal payments made at the end of each period.",
            "npv{rate, cash_flows} — Net present value; the first cash flow happens now.",
            "irr{cash_flows} — Internal rate of return of a series of cash flows.",
            "cagr{start_value, end_value, years} — Compound annual growth rate.",
            "percent_change{old, new} — Percent change from old to new.",
            "rule_of_72{rate_percent} — Approximate years to double at a yearly rate given in percent.",
            "break_even_units{fixed_costs, price, variable_cost} — Units that must be sold to cover fixed costs.",
            "apr_to_apy{apr, periods_per_year?} — Effective annual rate from a nominal rate.",
            "Example: finance::loan_payment{200000, 0.06, 30}  # monthly payment",
        ],
    ),
    "bits": (
        "Bitwise operations and binary conversion on integers.",
        [
            "to_binary{n, width?} — Binary text of a non-negative integer, zero-padded to width.",
            "from_binary{text} — Integer from binary text such as 1011.",
            "popcount{n} — Number of 1 bits.",
            "bit_length{n} — Number of bits needed to write n.",
            "get_bit{n, index} — The bit (0 or 1) at a position, counting from the right starting at 0.",
            "set_bit{n, index} — n with the bit at index set to 1.",
            "clear_bit{n, index} — n with the bit at index set to 0.",
            "toggle_bit{n, index} — n with the bit at index flipped.",
            "bit_and{a, b} — Bitwise AND.",
            "bit_or{a, b} — Bitwise OR.",
            "bit_xor{a, b} — Bitwise XOR.",
            "bit_not{n, width} — Bitwise NOT within a fixed width.",
            "shift_left{n, count} — Shift left by count bits.",
            "shift_right{n, count} — Shift right by count bits.",
            "rotate_left{n, count, width} — Rotate bits left within a fixed width.",
            "rotate_right{n, count, width} — Rotate bits right within a fixed width.",
            "reverse_bits{n, width} — Reverse the order of the bits within a fixed width.",
            "is_power_of_two{n} — True if n is 1, 2, 4, 8, ...",
            "next_power_of_two{n} — Smallest power of two that is at least n.",
            "parity{n} — 1 if the number of 1 bits is odd, else 0.",
            "gray_code{n} — Gray-code value of n.",
            "from_gray_code{n} — Integer from its Gray-code value.",
            "Example: bits::popcount{255}  # 8",
        ],
    ),
    "dates": (
        "Calendar helpers on ISO dates (YYYY-MM-DD): leap years, weekdays, business days, Easter.",
        [
            "is_leap_year{year} — True if the year is a leap year.",
            "days_in_month{year, month} — Number of days in a month.",
            "day_of_year{date_text} — Day number within the year (1-366).",
            "week_number{date_text} — ISO week number (1-53).",
            "quarter{date_text} — Calendar quarter (1-4).",
            "weekday_name{date_text} — Name of the weekday, e.g. Saturday.",
            "month_name{month} — Name of a month (1-12).",
            "is_weekend{date_text} — True for Saturday or Sunday.",
            "add_months{date_text, months} — Add (or subtract) months, clamping to the end of shorter months.",
            "add_years{date_text, years} — Add (or subtract) years; 29 February moves to 28 February in other years.",
            "start_of_month{date_text} — First day of the month.",
            "end_of_month{date_text} — Last day of the month.",
            "days_between{first_date, second_date} — Days from the first date to the second (negative if earlier).",
            "business_days_between{first_date, second_date} — Monday-Friday days from the first date up to, not including, the second.",
            "add_business_days{date_text, days} — Move forward (or back) by weekdays, skipping weekends.",
            "age_years{birth_date, on_date?} — Whole years between a birth date and another date (default: today).",
            "date_range{start_date, end_date, step_days?} — Dates from start to end inclusive, every step_days.",
            "format_date{date_text, pattern} — Format a date with strftime codes, e.g. %d %B %Y.",
            "parse_date{text, pattern} — Read a date written with strftime codes and return it as an ISO date.",
            "easter{year} — Date of Easter Sunday (Gregorian calendar).",
            "unix_to_iso{seconds} — UTC date and time (ISO text) from Unix seconds.",
            "iso_to_unix{iso_datetime} — Unix seconds from an ISO date or date-time (read as UTC).",
            "Example: dates::easter{2026}  # 2026-04-05",
        ],
    ),
    "timing": (
        "Clocks, sleeping, and human-readable durations.",
        [
            "now_seconds{} — Seconds since the Unix epoch (wall clock).",
            "monotonic{} — A clock that never goes backwards, for measuring intervals.",
            "perf_counter{} — High-resolution timer for measuring short intervals.",
            "sleep{seconds} — Pause for a number of seconds (at most 3600).",
            "format_duration{seconds} — Write seconds as text such as 1h 02m 05s.",
            "parse_duration{text} — Read text such as 1h30m, 90s or 2d into seconds.",
            "Example: timing::format_duration{3725}  # 1h 02m 05s",
        ],
    ),
    "sampling": (
        "Random sampling helpers. Pass an integer seed to get repeatable results.",
        [
            "roll_dice{notation, seed?} — Roll dice written like 3d6+2 and return the total.",
            "coin_flip{seed?} — heads or tails.",
            "weighted_choice{values, weights, seed?} — Pick one item with the given relative weights.",
            "normal{mean?, sd?, seed?} — A random number from a normal distribution.",
            "random_ints{count, low, high, seed?} — A list of random integers between low and high inclusive.",
            "shuffled{values, seed?} — A shuffled copy of a list.",
            "random_string{length?, alphabet?, seed?} — Random text from letters and digits (or your own alphabet).",
            "random_hex_color{seed?} — A random colour such as #3fa9c2.",
            "bootstrap_resample{values, seed?} — A same-size sample drawn with replacement.",
            "bootstrap_mean_interval{values, confidence?, resamples?, seed?} — Bootstrap confidence interval for the mean: lower, upper.",
            "Example: sampling::roll_dice{\"3d6+2\", 42}",
        ],
    ),
    "sysinfo": (
        "Read-only information about the computer and environment.",
        [
            "env{name, default?} — Value of an environment variable, or default.",
            "cwd{} — The current working directory.",
            "home{} — The user's home directory.",
            "platform{} — Operating system name such as linux, darwin, or win32.",
            "os_name{} — Operating system description, e.g. Linux 6.5.",
            "machine{} — CPU architecture such as x86_64 or arm64.",
            "cpu_count{} — Number of logical processors.",
            "hostname{} — The computer's network name.",
            "username{} — The current user's login name.",
            "python_version{} — Version of the Python interpreter running ChemQL.",
            "Example: sysinfo::platform{}",
        ],
    ),
}


def _read_package_manifest_file(manifest_path):
    """Read a package manifest, supporting the formats accepted by the builder."""
    manifest_path = Path(manifest_path)
    if manifest_path.name == "cqlpackage.json":
        with manifest_path.open("r", encoding="utf-8") as stream:
            data = json.load(stream)
    else:
        try:
            import tomllib
        except ImportError:
            try:
                import tomli as tomllib # type: ignore
            except ImportError as exc:
                raise RuntimeError("TOML package manifests require Python 3.11+ or the 'tomli' package.") from exc
        with manifest_path.open("rb") as stream:
            data = tomllib.load(stream)
    return data if isinstance(data, dict) else {}


def _package_manifest_candidates(package_name):
    """Yield likely manifest paths for a local or installed package, newest first."""
    candidates = []
    cwd = Path.cwd()
    # Running from inside the package project.
    for filename in ("cqlpackage.json", "cqlpackage.toml"):
        candidates.append(cwd / filename)
    # Running from the parent directory of a package project.
    for filename in ("cqlpackage.json", "cqlpackage.toml"):
        candidates.append(cwd / package_name / filename)
    for root in _installed_package_roots():
        package_root = root / package_name
        if not package_root.is_dir():
            continue
        version_dirs = sorted(
            (item for item in package_root.iterdir() if item.is_dir()),
            key=lambda item: _version_sort_key(item.name), reverse=True,
        )
        for version_dir in version_dirs:
            for filename in ("cqlpackage.json", "cqlpackage.toml"):
                candidates.append(version_dir / filename)
    seen = set()
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            resolved = candidate
        if resolved in seen:
            continue
        seen.add(resolved)
        if candidate.is_file():
            yield candidate


def _package_manifest(package_name):
    """Return (manifest path, parsed manifest) for a local/installed package."""
    for candidate in _package_manifest_candidates(package_name):
        try:
            data = _read_package_manifest_file(candidate)
        except (OSError, ValueError, json.JSONDecodeError):
            continue
        if str(data.get("name", "")).casefold() == package_name.casefold():
            return candidate, data
    return None, None


def _render_help_markdown(markdown_text):
    """Render Markdown with Rich when available, returning printable terminal text."""
    try:
        from rich.console import Console
        from rich.markdown import Markdown
    except ImportError:
        return markdown_text
    output = io.StringIO()
    console = Console(
        file=output,
        force_terminal=not NO_ANSI,
        color_system=None if NO_ANSI else "auto",
        no_color=NO_ANSI,
        width=100,
    )
    console.print(Markdown(markdown_text))
    return output.getvalue().rstrip("\n")


def _package_help_text(topic):
    """Resolve help{Package} and help{Package::member} from installed manifests."""
    package_name, separator, member_name = str(topic).partition("::")
    manifest_path, manifest = _package_manifest(package_name)
    if manifest is None:
        return None

    individual = manifest.get("help-individual", {})
    if not isinstance(individual, dict):
        individual = {}
    if separator:
        # Accept the exact manifest key, and a case-insensitive match.
        matched_key = next((key for key in individual if str(key).casefold() == member_name.casefold()), None)
        if matched_key is not None:
            return f"{package_name} — {matched_key}\n\n{individual[matched_key]}"
        return None

    help_value = manifest.get("help", "")
    sections = [f"{manifest.get('name', package_name)} — {manifest.get('description', 'ChemQL package help')}"]
    if isinstance(help_value, str) and help_value.strip():
        # A Markdown filename is loaded relative to the manifest. Non-file values
        # are displayed literally as the package's help text.
        help_path = Path(help_value).expanduser()
        if help_path.suffix.casefold() == ".md" and not help_path.is_absolute():
            candidate = manifest_path.parent / help_path # type: ignore
            if candidate.is_file():
                try:
                    help_content = candidate.read_text(encoding="utf-8")
                except OSError as exc:
                    help_content = f"Could not read help file {candidate.name}: {exc}"
                sections.append(_render_help_markdown(help_content))
            else:
                sections.append(f"Help Markdown file not found: {help_value}")
        elif help_path.suffix.casefold() == ".md" and help_path.is_absolute() and help_path.is_file():
            sections.append(_render_help_markdown(help_path.read_text(encoding="utf-8")))
        else:
            sections.append(help_value)

    if individual:
        sections.append("Individual help")
        for key, value in individual.items():
            sections.append(f"{key}:\n{value}")
    return "\n\n".join(section for section in sections if section is not None and str(section).strip())


def _help_text(topic=None):
    if topic is None or not str(topic).strip():
        names = sorted(_BUILTIN_HELP)
        categories = {}
        for name in names:
            category = _BUILTIN_HELP[name][0]
            categories.setdefault(category, []).append(name)
        lines = [f"ChemQL {__version__} help", "", "Usage: help{topic} or help topic", "Use help{function_name} for details, or help{syntax}, help{errors}, help{files}, help{chemistry}, help{data_analysis}, help{stdlib}.", ""]
        for category, items in categories.items():
            lines.append(f"{category}: " + ", ".join(items))
        lines += ["", "User-defined functions:"]
        lines += [f"  {name}{{...}}" for name in sorted(FUNCTIONS)] or ["  (none defined in this session)"]
        lines += ["", "Packages: load package_name; then use package_name::function{...}."]
        lines += ["Standard library: " + ", ".join(_STDLIB_HELP)]
        return "\n".join(lines)

    key = str(topic).strip().strip("`\"'")
    if key == "stdlib":
        return "\n".join([
            "ChemQL Standard Library",
            "Load a package with `load package_name`, then call `package_name::function{...}`.",
            "Get module details with `help{module}` and function details with `help{module::function}`.",
            "",
            *[f"{name} — {details[0]}" for name, details in _STDLIB_HELP.items()],
        ])
    resolved_key = _resolve_package_qualified_name(key)
    if resolved_key in _STDLIB_HELP:
        description, entries = _STDLIB_HELP[resolved_key]
        return "\n".join([
            f"{resolved_key} — Standard library",
            description,
            f"Load with: load {resolved_key}",
            "Functions and constants:",
            *[f"  {entry}" for entry in entries],
        ])
    if key in _BUILTIN_HELP:
        category, signature, description, examples = _BUILTIN_HELP[key]
        return "\n".join([f"{key} — {category}", f"Signature: {signature}", description, "", "Examples:", *[f"  {line}" for line in examples]])
    if key in _HELP_TOPICS:
        title, lines = _HELP_TOPICS[key]
        return "\n".join([title, *[f"  {line}" for line in lines]])
    package_help = _package_help_text(key)
    if package_help is not None:
        return package_help
    if key in FUNCTIONS:
        return f"User-defined ChemQL function: {key}{{...}}\nDefined in the current session. Use `view`/`dump` where appropriate to inspect program state."
    if "::" in key:
        package, _, member = resolved_key.rpartition("::")
        if package in _STDLIB_HELP:
            _, entries = _STDLIB_HELP[package]
            match = next((entry for entry in entries if entry.split("{", 1)[0].endswith(member)), None)
            if match:
                return f"{package}::{member} — Standard library\n{match}"
        if resolved_key in FUNCTIONS:
            return f"ChemQL package function: {key}{{...}}\nCanonical name: {resolved_key}"
        return f"Package/member help is not registered for `{key}`.\nTry `load {package}` and inspect the package namespace, or use `help{{{package}}}` if documented."
    return f"No help available for `{key}`. Try `help` to list built-ins, `help{{stdlib}}` for standard-library packages, or `help{{syntax}}`, `help{{errors}}`, `help{{files}}`, and `help{{chemistry}}`."


def _call_builtin(name, arguments):
    entry = BUILTIN_FUNCTIONS.get(name)
    if entry is None:
        raise NameError((f"Unknown ChemQL built-in `{name}`" if NO_ANSI else f"Unknown ChemQL built-in \033[1m{name}\033[22m"))
    function, minimum, maximum = entry
    if name in _SANDBOX_BLOCKED_BUILTIN_FUNCTIONS:
        _sandbox_require(f"`{name}{{}}`")
    count = len(arguments)
    if count < minimum:
        raise TooFewArguments((f"Too few arguments for `{name}`: expected at least {minimum}, got {count}" if NO_ANSI else f"Too few arguments for \033[1m{name}\033[22m: expected at least {minimum}, got {count}"))
    if maximum is not None and count > maximum:
        raise TooManyArguments((f"Too many arguments for `{name}`: expected at most {maximum}, got {count}" if NO_ANSI else f"Too many arguments for \033[1m{name}\033[22m: expected at most {maximum}, got {count}"))
    if name == "help":
        if len(arguments) > 1:
            raise TooManyArguments(("Too many arguments for `help`: expected at most 1, got " + str(len(arguments)) if NO_ANSI else "Too many arguments for \033[1mhelp\033[22m: expected at most 1, got " + str(len(arguments))))
        topic = arguments[0].strip() if arguments else None
        if topic is not None and len(topic) >= 2 and topic[0] in ("\"", "'") and topic[-1] == topic[0]:
            try:
                topic = ast.literal_eval(topic)
            except (ValueError, SyntaxError):
                topic = topic[1:-1]
        return _help_text(topic)
    values = [evaluate_python(arg) for arg in arguments]
    try:
        return function(*values)
    except ChemQLBuiltinError:
        raise
    except TypeError as exc:
        raise InvalidArgumentType((f"Invalid argument type for `{name}`: {exc}" if NO_ANSI else f"Invalid argument type for \033[1m{name}\033[22m: {exc}")) from exc
    except ValueError as exc:
        raise InvalidArgumentValue((f"Invalid argument value for `{name}`: {exc}" if NO_ANSI else f"Invalid argument value for \033[1m{name}\033[22m: {exc}")) from exc
    except IndexError as exc:
        raise InvalidArgumentValue((f"Invalid argument value for `{name}`: {exc}" if NO_ANSI else f"Invalid argument value for \033[1m{name}\033[22m: {exc}")) from exc


class _KeywordArguments(dict):
    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError as error:
            raise AttributeError(name) from error


def _call_function_with_values(name, positional, keywords):
    temporary_names = []
    raw_arguments = []
    try:
        for value in positional:
            temporary_name = "__chemql_call_arg_" + uuid.uuid4().hex
            python_globals[temporary_name] = value
            temporary_names.append(temporary_name)
            raw_arguments.append(temporary_name)
        for keyword_name, value in keywords.items():
            temporary_name = "__chemql_call_arg_" + uuid.uuid4().hex
            python_globals[temporary_name] = value
            temporary_names.append(temporary_name)
            raw_arguments.append(f"{keyword_name}={temporary_name}")
        return _call_function(name, raw_arguments)
    finally:
        for temporary_name in temporary_names:
            python_globals.pop(temporary_name, None)


def _call_function(name, arguments):
    """Call a ChemQL function, including let assignments and block syntax."""
    global _CURRENT_NAMESPACE
    if name not in FUNCTIONS:
        raise NameError((f"Unknown ChemQL function `{name}`" if NO_ANSI else f"Unknown ChemQL function \033[1m{name}\033[22m"))

    definition = FUNCTIONS[name]
    positional_values, keyword_values, all_values = _evaluate_call_arguments(arguments)
    parameters = definition.get("parameters", [])
    if definition.get("parameters_defined", False):
        if len(positional_values) > len(parameters):
            raise TypeError(
                f"{name}() takes at most {len(parameters)} positional argument(s), "
                f"but {len(positional_values)} were given."
            )
        bound_values = dict(zip(
            (parameter["name"] for parameter in parameters),
            positional_values,
        ))
        parameter_names = {parameter["name"] for parameter in parameters}
        for parameter_name, value in keyword_values.items():
            if parameter_name not in parameter_names:
                raise TypeError(
                    f"{name}() got an unexpected keyword argument {parameter_name!r}."
                )
            if parameter_name in bound_values:
                raise TypeError(
                    f"{name}() got multiple values for argument {parameter_name!r}."
                )
            bound_values[parameter_name] = value
        values = []
        for parameter in parameters:
            parameter_name = parameter["name"]
            if parameter_name in bound_values:
                value = bound_values[parameter_name]
            elif parameter["has_default"]:
                value = evaluate_python(parameter["default"])
            else:
                raise TypeError(
                    f"{name}() is missing required argument {parameter_name!r}."
                )
            values.append(value)
    else:
        values = all_values

    # While a namespace function runs, its private members are available to it
    # and to other functions in the same namespace, but not to external callers.
    previous_namespace = _CURRENT_NAMESPACE
    if "::" in name:
        _CURRENT_NAMESPACE = NAMESPACES.get(name.rsplit("::", 1)[0], previous_namespace)

    saved_globals = python_globals.copy()
    saved_chemql_variables = CHEMQL_VARIABLES.copy()

    # Namespace members shadow same-named globals only while a function in
    # that namespace executes. Never leak namespace variables into the caller's
    # global scope, and preserve private-member access for internal functions.
    active_namespace = _CURRENT_NAMESPACE
    if active_namespace is not None:
        for member_name in active_namespace._chemql_public: # type: ignore
            if member_name in active_namespace.__dict__:
                python_globals[member_name] = active_namespace.__dict__[member_name]
        python_globals.update(active_namespace._chemql_private) # type: ignore

    # Expose arguments through temporary names rather than repr().  ChemQL
    # structs display as `Fruit{...}`, which is not valid Python syntax; using
    # names also preserves object identity and supports lists/dicts/custom types.
    python_globals["arguments"] = list(values)
    python_globals["kwarguments"] = _KeywordArguments(keyword_values)

    def missing_function_argument(index):
        raise IndexError(f"Function argument \\{index} is not available.")

    python_globals["__chemql_missing_function_argument"] = missing_function_argument

    parameter_names = []
    for value in values:
        parameter_name = "__chemql_func_arg_" + uuid.uuid4().hex
        python_globals[parameter_name] = value
        parameter_names.append(parameter_name)
    if definition.get("parameters_defined", False):
        for parameter, value in zip(parameters, values):
            parameter_name = parameter["name"]
            python_globals[parameter_name] = value
            CHEMQL_VARIABLES.add(parameter_name)

    def substitute_parameters(source):
        """Replace positional parameters while preserving string semantics."""
        result = []
        quote = None
        f_string = False
        escaped = False
        index = 0

        while index < len(source):
            character = source[index]

            if quote is None:
                # Positional parameters are valid in ordinary expressions too,
                # not only inside quoted strings. Replace them with temporary
                # variable names so their original Python types are preserved.
                if character == "\\":
                    match = re.match(r"\\(\d+)", source[index:])
                    if match:
                        argument_index = int(match.group(1))
                        if 0 < argument_index <= len(parameter_names):
                            result.append(parameter_names[argument_index - 1])
                        else:
                            result.append(
                                f"__chemql_missing_function_argument({argument_index})"
                            )
                        index += len(match.group(0))
                        continue
                    result.append(character)
                    index += 1
                    continue
                if character in ("'", '"'):
                    delimiter = character
                    if source[index:index + 3] == character * 3:
                        delimiter = character * 3
                    quote = delimiter
                    f_string = (
                        index > 0
                        and source[index - 1] in "fF"
                        and (
                            index < 2
                            or not (source[index - 2].isalnum() or source[index - 2] == "_")
                        )
                    )
                    result.append(character)
                    if len(delimiter) == 3:
                        result.extend(character for _ in range(2))
                        index += 3
                    else:
                        index += 1
                    continue
                result.append(character)
                index += 1
                continue

            if escaped:
                result.append(character)
                escaped = False
                index += 1
                continue

            if character == "\\":
                match = re.match(r"\\(\d+)", source[index:])
                if match:
                    argument_index = int(match.group(1))
                    if 0 < argument_index <= len(parameter_names):
                        parameter_name = parameter_names[argument_index - 1]
                        if f_string:
                            result.append("{" + parameter_name + "}")
                        else:
                            result.append(
                                repr(str(values[argument_index - 1]))[1:-1]
                            )
                        index += len(match.group(0))
                        continue
                result.append(character)
                escaped = True
                index += 1
                continue

            if source.startswith(quote, index):
                result.extend(quote)
                index += len(quote)
                quote = None
                f_string = False
                continue

            result.append(character)
            index += 1

        return "".join(result)

    def normalize_let_line(source):
        """Translate let name = expression into a Python assignment."""
        match = re.fullmatch(
            r"\s*let\s+([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\s*=\s*(.*?)\s*",
            source,
        )

        if not match:
            return source

        variable, expression = match.groups()
        expression = substitute_parameters(expression)
        expression = _expand_definitions(expression)

        # Translate simple ChemQL [variable] expressions into (variable).
        expression = re.sub(
            r"\[\s*([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\s*\]",
            r"(\1)",
            expression,
        )

        return f"[{variable} = {expression}]"

    def execute_function_lines(lines):
        """Execute function statements and propagate return values."""
        i = 0

        while i < len(lines):
            line = remove_comments(lines[i]).strip()

            if not line:
                i += 1
                continue

            # Structured error handling is available inside functions too.
            if line.casefold() == "risk":
                end_risk = i + 1
                risk_depth = 1
                while end_risk < len(lines):
                    token = lines[end_risk].strip().casefold()
                    if token == "risk": risk_depth += 1
                    elif token == "endrisk":
                        risk_depth -= 1
                        if risk_depth == 0: break
                    end_risk += 1
                if end_risk >= len(lines):
                    raise SyntaxError((f"Missing `endrisk` in function `{name}`" if NO_ANSI else f"Missing \033[1mendrisk\033[22m in function \033[1m{name}\033[22m"))
                sections = _split_risk_sections(lines[i + 1:end_risk])
                try:
                    result = execute_function_lines(sections["risk"])
                    if result is not _NO_RETURN:
                        return result
                    python_globals["error"] = None
                except Exception as exc:
                    python_globals["error"] = (
                        exc.error_type
                        if isinstance(exc, ChemQLSignal)
                        else "ChemQLError"
                        if isinstance(exc, ChemQLError)
                        else type(exc).__name__
                    )
                    if sections["fix"]:
                        result = execute_function_lines(sections["fix"])
                        if result is not _NO_RETURN:
                            return result
                    elif not isinstance(exc, ChemQLSignal):
                        raise
                finally:
                    # Cleanup is for side effects; it must not override a return
                    # from the risk/fix section (and returning from finally is unsafe).
                    if sections["cleanup"]:
                        execute_function_lines(sections["cleanup"])
                i = end_risk + 1
                continue

            assert_match = re.fullmatch(r"assert\s+(.+)", line, re.IGNORECASE | re.DOTALL)
            if assert_match:
                _run_assertion(assert_match.group(1))
                i += 1
                continue

            signal_match = re.fullmatch(r"signal\s+(.+)", line, re.IGNORECASE)
            if signal_match:
                raise ChemQLSignal(evaluate_python(signal_match.group(1)))
            warn_match = re.fullmatch(r"warn\s+(.+)", line, re.IGNORECASE)
            if warn_match:
                warning = evaluate_python(warn_match.group(1))
                python_globals["warnings"] = warning

                if not SUPPRESS_WARNINGS:
                    message = f"Warning: {warning}"
                    print(message if NO_ANSI else f"\033[33m{message}\033[0m")

                i += 1
                continue
            # Multiline Python block.
            if line == "[[[":
                block = []
                i += 1

                while i < len(lines) and lines[i].strip() != "]]]":
                    source_line = substitute_parameters(lines[i])
                    source_line = _expand_definitions(source_line)
                    block.append(source_line)
                    i += 1

                if i >= len(lines):
                    raise SyntaxError(
                        (f"Missing `]]]` in function `{name}`" if NO_ANSI else f"Missing \033[1m]]]\033[22m in function \033[1m{name}\033[22m")
                    )

                evaluate_python("\n".join(block))
                i += 1
                continue

            # Recognize block headers generically, while excluding
            # closing and branch markers from being treated as headers.
            # generic_header = re.match(
            #     r"^\[\s*(?!endblock\b|else\b|elif\b)"
            #     r"[A-Za-z_]\w*\b.*\]\s*$",
            #     line,
            # )

            # Resolve positional placeholders BEFORE parsing the header.
            # Otherwise `[if \1 <= 1]` is rejected as non-Python syntax before
            # `\1` can be replaced with the actual argument.
            resolved_line = line
            if line.startswith("[") and line.endswith("]"):
                resolved_line = "[" + _expand_definitions(
                    substitute_parameters(line[1:-1].strip())
                ) + "]"

            if is_block_header(resolved_line):
                # Nested block discovery must see substituted headers too,
                # or a nested `[if \1 ...]` won't increase the block depth.
                resolved_lines = [substitute_parameters(source_line) for source_line in lines]
                end = find_endblock(resolved_lines, i + 1)

                block_body = [
                    normalize_let_line(substitute_parameters(source_line))
                    for source_line in lines[i + 1:end]
                ]

                code = resolved_line[1:-1].strip()

                # Function parameters must also be substituted in block
                # headers, e.g. [for i in range(2, \1 + 1)].
                resolved_header = (
                    "["
                    + _expand_definitions(substitute_parameters(code))
                    + "]"
                )

                if code.startswith("for "):
                    execute_for_block(resolved_header, block_body)

                elif code.startswith("while "):
                    execute_while_block(resolved_header, block_body)

                elif code.startswith("if "):
                    # Expand parameters and definitions before evaluating.
                    condition = code[3:].strip()
                    condition = substitute_parameters(condition)
                    condition = _expand_definitions(condition)

                    # Find the `else` belonging to this `if`, not an `else`
                    # nested inside one of its child blocks. Without tracking
                    # nesting, the false branch of an inner `if` can be
                    # mistaken for the outer `if`'s `else`.
                    else_index = None
                    nested_depth = 0
                    for j, source_line in enumerate(block_body):
                        token = source_line.strip()
                        if is_block_header(token):
                            nested_depth += 1
                            continue
                        if token in {"[endblock]", "[endif]", "[endfor]", "[endwhile]"}:
                            if nested_depth:
                                nested_depth -= 1
                            continue
                        if token == "[else]" and nested_depth == 0:
                            else_index = j
                            break

                    if evaluate_python(condition):
                        selected_body = (
                            block_body
                            if else_index is None
                            else block_body[:else_index]
                        )
                    else:
                        selected_body = (
                            []
                            if else_index is None
                            else block_body[else_index + 1:]
                        )

                    # Execute only the selected branch. A return exits
                    # this function immediately.
                    result = execute_function_lines(selected_body)

                    if result is not _NO_RETURN:
                        return result

                else:
                    raise SyntaxError(
                        (f"Unsupported function block `{code}`" if NO_ANSI else f"Unsupported function block \033[1m{code}\033[22m")
                    )

                i = end + 1
                continue

            if line == "[endblock]":
                raise SyntaxError(
                    (f"Unexpected `[endblock]` in function `{name}`" if NO_ANSI else f"Unexpected \033[1m[endblock]\033[22m in function \033[1m{name}\033[22m")
                )

            # Handle return statements inside the function.
            if re.match(r"^return\b", line):
                expression = re.sub(r"^return\b", "", line, count=1).strip()

                if expression.startswith("[") and expression.endswith("]"):
                    expression = expression[1:-1].strip()

                expression = substitute_parameters(expression)
                expression = _expand_definitions(expression)

                return evaluate_python(expression) if expression else None

            normalized = normalize_let_line(line)

            if normalized != line:
                evaluate_python(normalized[1:-1])
            elif line.startswith("[") and line.endswith("]"):
                expression = line[1:-1].strip()
                expression = substitute_parameters(expression)
                expression = _expand_definitions(expression)
                evaluate_python(expression)
            else:
                expression = substitute_parameters(line)
                expression = _expand_definitions(expression)
                evaluate_python(expression)

            i += 1

        return _NO_RETURN

    try:
        result = execute_function_lines(definition["body"])
        return None if result is _NO_RETURN else result

    finally:
        # Restore the caller's namespaces.
        python_globals.clear()
        python_globals.update(saved_globals)

        CHEMQL_VARIABLES.clear()
        CHEMQL_VARIABLES.update(saved_chemql_variables)

        _CURRENT_NAMESPACE = previous_namespace

def _resolve_package_qualified_name(name):
    """Resolve an explicit package alias at the start of a qualified name."""
    if "::" not in name:
        return name
    bindings = globals().get("CHEMQL_PACKAGE_BINDINGS", {})
    parts = name.split("::")
    for prefix_length in range(len(parts) - 1, 0, -1):
        prefix = "::".join(parts[:prefix_length])
        canonical = bindings.get(prefix)
        if canonical:
            return "::".join([canonical, *parts[prefix_length:]])
    return name


def _namespace_function_is_callable(name):
    """Return whether a namespaced function is public or called internally."""
    name = _resolve_package_qualified_name(name)
    if "::" not in name:
        return True
    namespace_name, member_name = name.rsplit("::", 1)
    namespace = NAMESPACES.get(namespace_name)
    if namespace is None:
        return True  # Preserve the normal unknown-function error path.
    if member_name in namespace._chemql_public:
        return True
    return _CURRENT_NAMESPACE is not None and _CURRENT_NAMESPACE._chemql_name == namespace_name # type: ignore

_STASHED_VALUE_NAMES = []


def _stash_value(value):
    """Keep an object that has no text form (a function, a quantity) under a temporary global name."""
    name = "__chemql_value_" + uuid.uuid4().hex[:12]
    python_globals[name] = value
    _STASHED_VALUE_NAMES.append(name)
    while len(_STASHED_VALUE_NAMES) > 256:
        python_globals.pop(_STASHED_VALUE_NAMES.pop(0), None)
    return name


def _call_result_text(value):
    """Text that stands for a call's result when it is substituted into an expression."""
    if value is None:
        return "None"
    if isinstance(value, bool):
        return "True" if value else "False"
    if isinstance(value, str):
        return repr(value)
    if isinstance(value, (int, float)):
        return repr(value)
    if callable(value) or isinstance(value, Quantity):
        return _stash_value(value)
    # Recurse into containers so embedded callables and opaque objects survive.
    if isinstance(value, (list, tuple)):
        inner = ", ".join(_call_result_text(item) for item in value)
        return "[" + inner + "]" if isinstance(value, list) else "(" + inner + ("," if len(value) == 1 else "") + ")"
    if isinstance(value, dict):
        pairs = ", ".join(_call_result_text(k) + ": " + _call_result_text(v) for k, v in value.items())
        return "{" + pairs + "}"
    # Anything else (custom objects, atoms, stores, etc.) that has no clean text form.
    return _stash_value(value)


def _expand_function_calls(text):
    """Expand function calls of the form name{arg1, arg2} in query text."""
    # This pass is only for top-level query expressions, not arbitrary strings.
    # The scanner preserves quoted strings and resolves innermost calls first.
    if "fn{" in text:
        text = _rewrite_function_literals(text)
    for _ in range(100):
        changed = False
        quote = None
        escaped = False
        i = 0
        while i < len(text):
            ch = text[i]
            if quote is not None:
                if escaped: escaped = False
                elif ch == "\\": escaped = True
                elif ch == quote: quote = None
                i += 1
                continue
            if ch in ("'", '"'):
                quote = ch; i += 1; continue
            if ch.isalpha() or ch == "_":
                method_match = re.match(r"([A-Za-z_][A-Za-z0-9_]*)\{", text[i:])
                if method_match and i and text[i - 1] == ".":
                    owner_end = i - 1
                    depth = 0
                    owner_start = owner_end - 1
                    while owner_start >= 0:
                        owner_char = text[owner_start]
                        if owner_char == ")":
                            depth += 1
                        elif owner_char == "(":
                            depth -= 1
                        elif depth == 0 and owner_char in " \t\r\n,+-*/%=<>!&|":
                            break
                        owner_start -= 1
                    owner_start += 1
                    opening = i + method_match.end() - 1
                    end = find_matching(text, opening, "{", "}")
                    owner = evaluate_python(text[owner_start:owner_end])
                    callable_attribute = getattr(owner, method_match.group(1))
                    if not callable(callable_attribute):
                        raise ChemQLError(f"`{method_match.group(1)}` is not callable")
                    positional_values, keyword_values, _ = _evaluate_call_arguments(
                        _split_function_arguments(text[opening + 1:end])
                    )
                    value = callable_attribute(
                        *positional_values, **keyword_values
                    )
                    replacement = _call_result_text(value)
                    text = text[:owner_start] + replacement + text[end + 1:]
                    changed = True
                    break
            if i and re.match(r"[A-Za-z0-9_.:]", text[i - 1]):
                i += 1
                continue
            match = re.match(r"([A-Za-z_][A-Za-z0-9_]*(?:::[A-Za-z_][A-Za-z0-9_]*)*(?:\.[A-Za-z_][A-Za-z0-9_]*)?)\{", text[i:])
            if match:
                name = match.group(1)
                resolved_name = _resolve_package_qualified_name(name)

                # Resolve unqualified function calls against the active namespace.
                # This allows namespace functions to call themselves and other
                # functions in the same namespace without repeating the prefix.
                if "::" not in resolved_name and _CURRENT_NAMESPACE is not None:
                    local_name = f"{_CURRENT_NAMESPACE._chemql_name}::{resolved_name}" # type: ignore

                    if local_name in FUNCTIONS:
                        resolved_name = local_name
                # Enforce explicit package loading BEFORE checking FUNCTIONS.
                # Otherwise a function registered while internally initializing
                # a package bypasses the qualified-access restriction below.
                if "::" in resolved_name:
                    package_name = resolved_name.rsplit("::", 1)[0]
                    root_package = package_name.split("::", 1)[0]

                    explicitly_loaded_packages = globals().get(
                        "CHEMQL_EXPLICITLY_LOADED_PACKAGES", set()
                    )
                    loaded_package_sources = globals().get(
                        "CHEMQL_PACKAGE_SOURCE_LOADED", set()
                    )

                    is_package_namespace = (
                        package_name in loaded_package_sources
                        or root_package in loaded_package_sources
                    )

                    inside_own_namespace = (
                        _CURRENT_NAMESPACE is not None
                        and _CURRENT_NAMESPACE._chemql_name == package_name # pyright: ignore[reportAttributeAccessIssue]
                    )

                    if (
                        is_package_namespace
                        and not inside_own_namespace
                        and package_name not in explicitly_loaded_packages
                        and root_package not in explicitly_loaded_packages
                    ):
                        raise ChemQLError(
                            f"Unknown function `{name}`"
                            if NO_ANSI else
                            f"Unknown function \033[1m{name}\033[22m"
                        )
                
                opening = i + match.end() - 1
                end = find_matching(text, opening, "{", "}")
                args = _split_function_arguments(text[opening + 1:end])
                if resolved_name in FUNCTIONS:
                    if not _namespace_function_is_callable(resolved_name):
                        raise PermissionError((f"Function `{name}` is private" if NO_ANSI else f"Function \033[1m{name}\033[22m is private"))
                    value = _call_function(resolved_name, args)
                elif "::" not in resolved_name and resolved_name in BUILTIN_FUNCTIONS:
                    value = _call_builtin(resolved_name, args)
                elif (
                    "::" not in resolved_name
                    and resolved_name in CHEMQL_VARIABLES
                    and callable(python_globals.get(resolved_name))
                ):
                    # `load member from package` binds the actual public member
                    # in the global scope. Imported function wrappers therefore
                    # need to be callable through the same `name{args}` syntax
                    # as registered ChemQL functions.
                    imported_callable = python_globals[resolved_name]
                    positional_values, keyword_values, _ = _evaluate_call_arguments(args)
                    value = imported_callable(
                        *positional_values, **keyword_values
                    )
                elif (
                    "::" not in resolved_name
                    and _CURRENT_NAMESPACE is not None
                    and isinstance(
                        _CURRENT_NAMESPACE.__dict__.get(resolved_name,
                            _CURRENT_NAMESPACE._chemql_private.get(resolved_name)),
                        type,
                    )
                ):
                    # Types declared in the active namespace can be used by
                    # their short name inside that namespace, without exposing
                    # private types as global Python names.
                    namespace_type = _CURRENT_NAMESPACE.__dict__.get(
                        resolved_name,
                        _CURRENT_NAMESPACE._chemql_private.get(resolved_name),
                    )
                    temporary_name = "__chemql_namespace_type_" + uuid.uuid4().hex
                    python_globals[temporary_name] = namespace_type
                    replacement = f"{temporary_name}({text[opening + 1:end]})"
                    text = text[:i] + replacement + text[end + 1:]
                    changed = True
                    break
                elif "::" in resolved_name and resolved_name.rsplit("::", 1)[0] in NAMESPACES:
                    # User namespaces expose public types as qualified
                    # constructors. Private types remain available only from
                    # code executing in their declaring namespace.
                    namespace_name, member_name = resolved_name.rsplit("::", 1)
                    namespace = NAMESPACES[namespace_name]
                    is_internal = (
                        _CURRENT_NAMESPACE is not None
                        and _CURRENT_NAMESPACE._chemql_name == namespace_name
                    )
                    namespace_type = namespace.__dict__.get(
                        member_name,
                        namespace._chemql_private.get(member_name),
                    )
                    if not isinstance(namespace_type, type):
                        raise ChemQLError(
                            f"Unknown function `{name}`" if NO_ANSI else
                            f"Unknown function \033[1m{name}\033[22m"
                        )
                    if member_name not in namespace._chemql_public and not is_internal:
                        raise PermissionError(
                            f"Type `{name}` is private" if NO_ANSI else
                            f"Type \033[1m{name}\033[22m is private"
                        )
                    package_sources = globals().get("CHEMQL_PACKAGE_SOURCE_LOADED", set())
                    explicit_packages = globals().get("CHEMQL_EXPLICITLY_LOADED_PACKAGES", set())
                    is_package_namespace = (
                        namespace_name in package_sources
                        or namespace_name.split("::", 1)[0] in package_sources
                    )
                    is_explicitly_loaded = (
                        namespace_name in explicit_packages
                        or namespace_name.split("::", 1)[0] in explicit_packages
                    )
                    if is_package_namespace and not is_explicitly_loaded and not is_internal:
                        raise ChemQLError(
                            f"Unknown function `{name}`" if NO_ANSI else
                            f"Unknown function \033[1m{name}\033[22m"
                        )
                    temporary_name = "__chemql_namespace_type_" + uuid.uuid4().hex
                    python_globals[temporary_name] = namespace_type
                    replacement = f"{temporary_name}({text[opening + 1:end]})"
                    text = text[:i] + replacement + text[end + 1:]
                    changed = True
                    break
                elif "::" in resolved_name:
                    # A qualified call is permitted only after the user has
                    # explicitly loaded its package (possibly under an alias).
                    # `_ensure_package_namespace()` is also used internally by
                    # `load MEMBER from package`; that internal initialization
                    # must not make every member of the package accessible.
                    package_name = resolved_name.rsplit("::", 1)[0]
                    root_package = package_name.split("::", 1)[0]
                    explicitly_loaded_packages = globals().get(
                        "CHEMQL_EXPLICITLY_LOADED_PACKAGES", set()
                    )
                    # Explicit imports are tracked separately from package bindings:
                    # internal package initialization and incidental bindings must not
                    # expose sibling members through qualified calls.
                    explicitly_loaded = (
                        package_name in explicitly_loaded_packages
                        or root_package in explicitly_loaded_packages
                    )
                    if explicitly_loaded:
                        try:
                            _ensure_package_namespace(package_name)
                        except (ImportError, OSError, ValueError):
                            pass
                    if explicitly_loaded and resolved_name in FUNCTIONS:
                        if not _namespace_function_is_callable(resolved_name):
                            raise PermissionError((f"Function `{name}` is private" if NO_ANSI else f"Function \033[1m{name}\033[22m is private"))
                        value = _call_function(resolved_name, args)
                    else:
                        raise ChemQLError((f"Unknown function `{name}`" if NO_ANSI else f"Unknown function \033[1m{name}\033[22m"))
                elif (
                    "::" not in resolved_name
                    and isinstance(python_globals.get(resolved_name), type)
                ):
                    replacement = (
                        f"{resolved_name}({text[opening + 1:end]})"
                    )
                    text = text[:i] + replacement + text[end + 1:]
                    changed = True
                    break
                elif "." in resolved_name:
                    # Resolve an instance/class attribute as a ChemQL brace-call.
                    owner_expression, attribute_name = resolved_name.rsplit(".", 1)
                    owner = evaluate_python(owner_expression)
                    callable_attribute = getattr(owner, attribute_name)
                    if not callable(callable_attribute):
                        raise ChemQLError(f"`{name}` is not callable")
                    values = [evaluate_python(arg) for arg in args]
                    value = callable_attribute(*values)
                else:
                    message = f"Unknown function `{name}`" if NO_ANSI else f"Unknown function \033[1m{name}\033[22m"
                    if _find_top_level_arrow(text[opening + 1:end]) >= 0:
                        # `greet{name -> ...}` looks like a lambda; lambdas are written with `fn`.
                        message += f". Did you mean `fn{{{text[opening + 1:end]}}}` or `let {name} = fn{{{text[opening + 1:end]}}}`?"
                    raise ChemQLError(message)
                replacement = _call_result_text(value)
                text = text[:i] + replacement + text[end + 1:]
                changed = True
                break
            i += 1
        if not changed:
            return text
    raise SyntaxError("Function expansion exceeded 100 levels (possible recursion)")


_shell_process = None
_shell_master_fd = None
_shell_prompt_ready = False
_shell_output_streamed = False
_shell_output_queue = None
_shell_reader_thread = None
_shell_script_path = None
_shell_prompt = f"__CHEMQL_PROMPT_{uuid.uuid4().hex}__"

def get_shell():
    """Return the persistent OS shell process for the current platform."""
    global _shell_process, _shell_master_fd, _shell_prompt_ready
    global _shell_output_queue, _shell_reader_thread, _shell_script_path

    if _shell_process is not None and _shell_process.poll() is None:
        return _shell_process

    # Clean up any stale shell/PTY left by an interrupted command.
    close_shell()

    if os.name == "nt":
        # PowerShell reads its program from a file, leaving stdin available for
        # the command/marker protocol and commands such as Read-Host.
        import tempfile

        setup = r'''$ErrorActionPreference = 'Continue'
[Console]::InputEncoding = New-Object System.Text.UTF8Encoding($false)
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$OutputEncoding = New-Object System.Text.UTF8Encoding($false)
[Console]::Out.WriteLine('__CHEMQL_READY__')
[Console]::Out.Flush()

while ($true) {
    # One physical input line per request avoids command/marker line desync.
    $request = [Console]::In.ReadLine()
    if ($null -eq $request) { break }

    $separatorIndex = $request.IndexOf('|')
    if ($separatorIndex -le 0) {
        [Console]::Out.WriteLine('CHEMQL_PROTOCOL_ERROR: malformed request')
        [Console]::Out.Flush()
        continue
    }

    $marker = $request.Substring(0, $separatorIndex)
    $encodedCommand = $request.Substring($separatorIndex + 1)

    try {
        $commandText = [System.Text.Encoding]::UTF8.GetString(
            [System.Convert]::FromBase64String($encodedCommand)
        )
        [Console]::Out.Flush()
        if ([string]::IsNullOrWhiteSpace($commandText)) {
            [Console]::Out.WriteLine('ChemQL received an empty PowerShell command.')
        }
        else {
            # Invoke-Expression runs in this persistent script scope, preserving
            # PowerShell variables between ChemQL requests. Format pipeline
            # output explicitly for each request; otherwise PowerShell's default
            # formatting subsystem can defer table output until the next request,
            # making commands such as Get-Location appear blank or duplicated.
            $result = Invoke-Expression -Command $commandText

            if ($null -ne $result) {
                $formattedOutput = $result | Out-String -Width 120
                [Console]::Out.Write($formattedOutput)
            }
        }
    }
    catch {
        [Console]::Out.WriteLine($_.ToString())
    }
    finally {
        [Console]::Out.WriteLine($marker)
        [Console]::Out.Flush()
    }
}
''' # I have no idea what this is, this is code I wrote today at 4:00AM but it somehow works
    # reminder to future self to not touch this
        fd, _shell_script_path = tempfile.mkstemp(prefix="chemql_shell_", suffix=".ps1")
        try:
            with os.fdopen(fd, "w", encoding="ascii", newline="\n") as script_file:
                script_file.write(setup)
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            try:
                os.unlink(_shell_script_path)
            except OSError:
                pass
            _shell_script_path = None
            raise

        _shell_process = subprocess.Popen(
            ["powershell.exe", "-NoLogo", "-NoProfile",
             "-ExecutionPolicy", "Bypass", "-File", _shell_script_path],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )

        output_queue = queue.Queue()
        _shell_output_queue = output_queue
        process = _shell_process

        def read_output():
            try:
                while True:
                    line = process.stdout.readline()  # type: ignore
                    if not line:
                        break
                    output_queue.put(line)
            except (OSError, ValueError):
                pass
            finally:
                output_queue.put(None)

        _shell_reader_thread = threading.Thread(target=read_output, daemon=True)
        _shell_reader_thread.start()

        # Wait briefly for the PowerShell script to confirm it started. This
        # prevents the first request from racing process startup and diagnoses
        # startup failures instead of hanging later while waiting for a marker.
        ready_text = ""
        ready_deadline = time.monotonic() + 5
        while "__CHEMQL_READY__" not in ready_text:
            remaining = ready_deadline - time.monotonic()
            if remaining <= 0:
                startup_output = ready_text.replace("\\r\\n", "\\n").strip()
                close_shell()
                raise RuntimeError(
                    "PowerShell request loop did not start within 5 seconds."
                    + (f" Output: {startup_output}" if startup_output else "")
                )
            try:
                character = output_queue.get(timeout=min(0.1, remaining))
            except queue.Empty:
                if _shell_process.poll() is not None:
                    raise RuntimeError(
                        "PowerShell exited during startup with code "
                        f"{_shell_process.returncode}."
                    )
                continue
            if character is None:
                raise RuntimeError("PowerShell closed its output during startup.")
            ready_text += character
        ready_pos = ready_text.find("__CHEMQL_READY__")
        # Any text before the readiness token is startup diagnostics. It is
        # not command output and should not leak into the first request.
        startup_extra = ready_text[:ready_pos]
        if startup_extra.strip():
            # Preserve startup diagnostics for the next request to display.
            for char in startup_extra:
                output_queue.put(char)

        # Windows PowerShell uses the explicit command/marker protocol above.
        # Do not run the POSIX PTY prompt handshake below: it waits for a shell
        # prompt that this non-interactive PowerShell script intentionally has
        # disabled, causing get_shell() to hang before the first command.
        return _shell_process

    else:
        # Leave the existing POSIX implementation unchanged.
        import fcntl
        import pty
        import termios

        master_fd, slave_fd = pty.openpty()
        attrs = termios.tcgetattr(slave_fd)
        attrs[3] &= ~termios.ECHO
        termios.tcsetattr(slave_fd, termios.TCSANOW, attrs)

        def attach_controlling_terminal():
            fcntl.ioctl(slave_fd, termios.TIOCSCTTY, 0)

        try:
            _shell_process = subprocess.Popen(
                ["bash", "--noprofile", "--norc"],
                stdin=slave_fd, stdout=slave_fd, stderr=slave_fd,
                close_fds=True, start_new_session=True,
                preexec_fn=attach_controlling_terminal,
                env={**os.environ, "PS1": _shell_prompt, "PS2": ""},
            )
            _shell_master_fd = master_fd
            _shell_prompt_ready = False
        except Exception:
            os.close(master_fd)
            raise
        finally:
            os.close(slave_fd)

    return _shell_process

def _run_shell_command_posix(command, marker=None):
    """Run a command through the persistent PTY and forward keyboard input.

    A unique shell prompt marks command completion. Unlike appending an `echo`
    marker to stdin, this does not accidentally feed that marker to commands
    such as `read -p` that consume keyboard input.
    """
    global _shell_prompt_ready, _shell_output_streamed
    _shell_output_streamed = False
    shell = get_shell()
    master_fd = _shell_master_fd
    if master_fd is None:
        return "Shell error: pseudo-terminal was not initialized."

    prompt_bytes = _shell_prompt.encode()

    def wait_for_prompt(forward_keyboard=False):
        global _shell_output_streamed
        collected = bytearray()
        streamed_pos = 0
        stdin_fd = None
        try:
            if forward_keyboard and sys.stdin is not None and sys.stdin.isatty():
                stdin_fd = sys.stdin.fileno()
        except (AttributeError, OSError, ValueError):
            stdin_fd = None

        while True:
            readers = [master_fd]
            if stdin_fd is not None:
                readers.append(stdin_fd) #type:ignore
            try:
                ready, _, _ = select.select(readers, [], [])
            except KeyboardInterrupt:
                # ChemQL owns the user's terminal, so forward Ctrl-C into the
                # child PTY to interrupt its foreground command.
                try:
                    os.write(master_fd, b"\x03")
                except OSError:
                    pass
                continue

            if stdin_fd is not None and stdin_fd in ready:
                try:
                    typed = os.read(stdin_fd, 4096)
                except OSError:
                    typed = b""
                if typed:
                    try:
                        os.write(master_fd, typed)
                    except OSError:
                        stdin_fd = None
                else:
                    stdin_fd = None

            if master_fd in ready:
                try:
                    chunk = os.read(master_fd, 4096)
                except OSError:
                    chunk = b""
                if not chunk:
                    return None
                collected.extend(chunk)
                prompt_pos = collected.find(prompt_bytes)
                if forward_keyboard:
                    # Stream command output immediately so prompts such as
                    # `read -p` are visible while the command waits for input.
                    # Hold back only a suffix that might be the start of PS1.
                    safe_end = prompt_pos if prompt_pos >= 0 else len(collected)
                    if prompt_pos < 0:
                        max_overlap = min(len(prompt_bytes) - 1, len(collected))
                        overlap = 0
                        for size in range(max_overlap, 0, -1):
                            if collected.endswith(prompt_bytes[:size]):
                                overlap = size
                                break
                        safe_end -= overlap
                    if safe_end > streamed_pos:
                        visible = bytes(collected[streamed_pos:safe_end])
                        try:
                            sys.stdout.write(visible.decode(errors="replace"))
                            sys.stdout.flush()
                            _shell_output_streamed = True
                        except (OSError, UnicodeError):
                            pass
                        streamed_pos = safe_end
                if prompt_pos >= 0:
                    before = bytes(collected[:prompt_pos])
                    # Strip terminal CRs while preserving meaningful output.
                    return before.decode(errors="replace").replace("\r\n", "\n").rstrip("\r\n ")

    # Bash emits a prompt immediately on startup. Consume it before submitting
    # the first command; after each command the same prompt signals completion.
    if not _shell_prompt_ready:
        initial = wait_for_prompt(forward_keyboard=False)
        if initial is None:
            close_shell()
            return "Shell session terminated."
        _shell_prompt_ready = True

    try:
        # Send a fenced block as ONE shell input command. Feeding raw newlines
        # to an interactive Bash PTY lets Bash emit PS1 after the first physical
        # line, so wait_for_prompt() can return early while later lines remain
        # queued and execute out of sync with the next ChemQL command. Quoting
        # the complete script keeps its newlines inside one `eval` command;
        # eval still runs in the persistent shell, so `cd` and shell variables
        # remain effective for later commands.
        shell_input = "eval " + shlex.quote(command)
        os.write(master_fd, (shell_input + "\n").encode())
        result = wait_for_prompt(forward_keyboard=True)
        if result is None:
            close_shell()
            return "Shell session terminated."
        return result
    except (BrokenPipeError, OSError) as exc:
        close_shell()
        return f"Shell error: {exc}"

def _run_shell_command_windows(command):
    """Execute one command in the persistent PowerShell request loop."""
    import base64
    import msvcrt
    import uuid

    shell = get_shell()
    output_queue = _shell_output_queue
    if output_queue is None:
        return "Shell error: PowerShell output reader was not initialized."
    if shell.stdin is None:
        return "Shell error: PowerShell stdin is unavailable."

    marker = f"__CHEMQL_DONE_{uuid.uuid4().hex}__"
    encoded_command = base64.b64encode(command.encode("utf-8")).decode("ascii")
    timeout_seconds=120
    def wait_for_marker(timeout_seconds=120):
        """Collect output while streaming prompts so interactive commands remain usable."""
        global _shell_output_streamed

        collected = ""
        streamed_pos = 0
        started = time.monotonic()
        try:
            stdin_is_tty = sys.stdin is not None and sys.stdin.isatty()
        except (AttributeError, OSError, ValueError):
            stdin_is_tty = False
        pending_input = ""

        def stream_until(end):
            nonlocal streamed_pos
            global _shell_output_streamed
            if not stdin_is_tty or end <= streamed_pos:
                return
            visible = collected[streamed_pos:end]
            if visible:
                try:
                    sys.stdout.write(visible)
                    sys.stdout.flush()
                    _shell_output_streamed = True
                except (OSError, UnicodeError):
                    pass
                streamed_pos = end

        while True:
            if time.monotonic() - started > timeout_seconds:
                return (None, collected, True)

            if stdin_is_tty:
                try:
                    while msvcrt.kbhit():  # type: ignore
                        key = msvcrt.getwch()  # type: ignore
                        if key in ("\x00", "\xe0"):
                            if msvcrt.kbhit():  # type: ignore
                                msvcrt.getwch()  # type: ignore
                        elif key in ("\r", "\n"):
                            shell.stdin.write(pending_input + "\n")  # type: ignore  # text mode normalizes newlines on Windows
                            shell.stdin.flush()  # type: ignore
                            sys.stdout.write("\n")
                            sys.stdout.flush()
                            pending_input = ""
                        elif key == "\b":
                            if pending_input:
                                pending_input = pending_input[:-1]
                                sys.stdout.write("\b \b")
                                sys.stdout.flush()
                        elif key == "\x03":
                            close_shell()
                            return (None, collected, False)
                        elif key >= " " and key != "\x7f": # I have no idea what I did but it workd
                            pending_input += key
                            sys.stdout.write(key)
                            sys.stdout.flush()
                except (OSError, ValueError):
                    stdin_is_tty = False

            try:
                chunk = output_queue.get(timeout=0.04)
            except queue.Empty:
                if shell.poll() is not None:
                    return (None, collected, False)
                continue

            if chunk is None:
                return (None, collected, False)

            collected += chunk
            marker_pos = collected.find(marker)
            if marker_pos >= 0:
                stream_until(marker_pos)
                visible = collected[:marker_pos]
                return (
                    visible.replace("\r\n", "\n").rstrip("\r\n "),
                    collected,
                    False,
                )

            # Hold back a suffix that could be the beginning of the completion
            # marker, so protocol text is never accidentally printed.
            overlap = min(len(marker) - 1, len(collected))
            while overlap and not collected.endswith(marker[:overlap]):
                overlap -= 1
            stream_until(len(collected) - overlap)

    try:
        shell.stdin.write(marker + "|" + encoded_command + "\n")  # text mode normalizes newlines on Windows
        shell.stdin.flush()
        result, collected, timed_out = wait_for_marker()
        if timed_out:
            close_shell()
            debug = collected.replace("\r\n", "\n").rstrip()
            detail = f"PowerShell did not return its completion marker within {timeout_seconds} seconds."
            if debug:
                detail += f"\nOutput received before timeout:\n{debug}"
            else:
                detail += "\nNo output was received. The PowerShell request loop may not have started or may not be reading stdin."
            return detail
        if result is None:
            close_shell()
            return "Shell session terminated before PowerShell returned its completion marker."
        return result
    except (BrokenPipeError, OSError, ValueError) as exc:
        close_shell()
        return f"Shell error: {exc}"
 
def run_shell_command(command):
    global _shell_output_streamed
    _sandbox_require("running shell commands")

    command = (
        command.replace("\r\n", "\n")
        .replace("\r", "\n")
        .rstrip("\n")
    )

    try:
        if os.name == "nt":
            stripped = command.strip()

            if stripped.casefold() in {
                "powershell",
                "powershell.exe",
                "pwsh",
                "pwsh.exe",
            }:
                return (
                    "ChemQL already uses PowerShell on Windows; "
                    "run the command directly instead of starting "
                    "a nested shell."
                )

            # Clear the terminal without sending Clear-Host to PowerShell.
            if stripped.casefold() in {
                "clear",
                "cls",
                "clear-host",
            }:
                os.system("cls")
                return ""

            _shell_output_streamed = False
            return _run_shell_command_windows(command)

        # POSIX behavior remains unchanged.
        return _run_shell_command_posix(command)

    except KeyboardInterrupt:
        close_shell()
        return "Shell command interrupted. Shell session was reset."

def close_shell():
    """Clean up the persistent shell and its pseudo-terminal on exit."""
    global _shell_process, _shell_master_fd, _shell_prompt_ready
    global _shell_output_queue, _shell_reader_thread, _shell_script_path

    if _shell_process is not None:
        if _shell_process.poll() is None:
            try:
                _shell_process.terminate()
                _shell_process.wait(timeout=2)
            except (subprocess.TimeoutExpired, OSError):
                try:
                    _shell_process.kill()
                    _shell_process.wait(timeout=2)
                except (subprocess.TimeoutExpired, OSError):
                    pass
        _shell_process = None

    if _shell_master_fd is not None:
        try:
            os.close(_shell_master_fd)
        except OSError:
            pass
        _shell_master_fd = None
    _shell_prompt_ready = False
    _shell_output_queue = None
    _shell_reader_thread = None

    if _shell_script_path is not None:
        try:
            os.unlink(_shell_script_path)
        except OSError:
            pass
        _shell_script_path = None


atexit.register(close_shell)

class Unknown:
    """Represents a Chemql query result that cannot be resolved to a known object."""

    __slots__ = ("value",)

    def __init__(self, value=None):
        self.value = value

    def __str__(self):
        return str(self.value) if self.value is not None else "Unknown"

    def __repr__(self):
        return repr(self.value) if self.value is not None else "Unknown"


class ChemQLError(Exception):
    def __init__(self, message, position=None, length=1):
        super().__init__(message)
        self.position = position
        self.length = length


class ChemQLAssertionError(ChemQLError):
    """Raised by a failing `assert` statement."""


class _ChemQLUnknownCommand(ChemQLError):
    pass


_CHEMQL_RISK_DEPTH = 0


def format_error(message, text=None, position=None, length=1):
    if _CHEMQL_RISK_DEPTH:
        raise ChemQLError(message, position, length)

    output = ""
    if _IN_REPL and (text is not None) and (position is not None) and (not NO_ANSI):
        output += f"\033[1;31m{' ' * (position+4)}{'^' * max(1, length)}\n\033[0m"
    output += f"Error: {message}" if NO_ANSI else f"\033[31mError: {message}\033[0m"


    return output


def token_positions(text):
    positions = []
    i = 0
    while i < len(text):
        while i < len(text) and text[i].isspace():
            i += 1
        if i >= len(text):
            break

        start = i
        quote = None
        escaped = False
        while i < len(text):
            char = text[i]
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif quote:
                if char == quote:
                    quote = None
            elif char in ("\'", '"'):
                quote = char
            elif char.isspace():
                break
            i += 1
        positions.append((start, max(1, i - start)))
    return positions


def error_position(positions, index):
    if 0 <= index < len(positions):
        return positions[index]
    return (None, 1)
from prompt_toolkit.shortcuts import choice

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"

with (DATA_DIR / "PeriodicTableJSON.json").open("r", encoding="utf-8") as f:
    elements = json.load(f)
with (DATA_DIR / "Molecules.json").open("r", encoding="utf-8") as f:
    molecules = json.load(f)
with (DATA_DIR / "Reactions.json").open("r", encoding="utf-8") as f:
    reactions = json.load(f)
with (DATA_DIR / "MoleculeBonds.json").open("r", encoding="utf-8") as f:
    moleculeBonds = json.load(f)
with (DATA_DIR / "BondEnergies.json").open("r", encoding="utf-8") as f:
    bondEnergies = json.load(f)

operators = {"has", "like", "like!", "likep", "=", "!=", ">", "<", ">=", "<="}

queryOperations = {"sort", "limit", "count"}

def like_match(value, pattern, case_sensitive=False):
    regex = ""
    i = 0

    while i < len(pattern):
        char = pattern[i]

        if char == "\\":
            i += 1

            if i >= len(pattern):
                raise ValueError(
                    "Escape character at end of pattern"
                )

            regex += re.escape(pattern[i])

        elif char == "*":
            regex += ".*"

        elif char == "%":
            regex += "[0-9]*"

        elif char == "&":
            regex += "[A-Za-z]*"

        elif char == "_":
            regex += "."

        elif char == "#":
            regex += "[0-9]"

        elif char == "?":
            regex += "[A-Za-z]"

        else:
            regex += re.escape(char)

        i += 1

    flags = 0 if case_sensitive else re.IGNORECASE

    return re.fullmatch(regex, value, flags) is not None


def normal_round(num, p=0):
    num1 = num / 10**p
    numint = math.floor(num1)
    numfloat = num - numint
    if numfloat >= 0.5:
        return -(-numint - 1) * 10**p
    return numint * 10 ** p



class Element:
    __slots__ = ("name", "appearance", "atomic_mass", "boil", "category", "density", "discovered_by", "melt", "molar_heat", "named_by", "number", "period", "group", "phase", "source", "bohr_model_image", "bohr_model_3d", "spectral_img", "summary", "symbol", "xpos", "ypos", "wxpos", "wypos", "shells", "electron_configuration", "electron_configuration_semantic", "electron_affinity", "electronegativity_pauling", "ionization_energies", "cpk_hex", "image", "block")

    def __init__(
        self,
        name,
        appearance,
        atomic_mass,
        boil,
        category,
        density,
        discovered_by,
        melt,
        molar_heat,
        named_by,
        number,
        period,
        group,
        phase,
        source,
        bohr_model_image,
        bohr_model_3d,
        spectral_img,
        summary,
        symbol,
        xpos,
        ypos,
        wxpos,
        wypos,
        shells,
        electron_configuration,
        electron_configuration_semantic,
        electron_affinity,
        electronegativity_pauling,
        ionization_energies,
        cpk_hex,
        image,
        block,
    ):
        self.name = name
        self.appearance = appearance
        self.atomic_mass = atomic_mass
        self.boil = boil
        self.category = category
        self.density = density
        self.discovered_by = discovered_by
        self.melt = melt
        self.molar_heat = molar_heat
        self.named_by = named_by
        self.number = number
        self.period = period
        self.group = group
        self.phase = phase
        self.source = source
        self.bohr_model_image = bohr_model_image
        self.bohr_model_3d = bohr_model_3d
        self.spectral_img = spectral_img
        self.summary = summary
        self.symbol = symbol
        self.xpos = xpos
        self.ypos = ypos
        self.wxpos = wxpos
        self.wypos = wypos
        self.shells = shells
        self.electron_configuration = electron_configuration
        self.electron_configuration_semantic = electron_configuration_semantic
        self.electron_affinity = electron_affinity
        self.electronegativity_pauling = electronegativity_pauling
        self.ionization_energies = ionization_energies
        self.cpk_hex = cpk_hex
        self.image = image
        self.block = block

    def __getitem__(self, key):
        return getattr(self, key)

    def __str__(self):
        if self.cpk_hex:
            r = int(self.cpk_hex[0:2], 16)
            g = int(self.cpk_hex[2:4], 16)
            b = int(self.cpk_hex[4:6], 16)
        else:
            r = g = b = 255

        return (
            f"\033[38;2;{r};{g};{b}m"
            f" ______________\n"
            f"|     {self.number:^3}      |\n"
            f"|              |\n"
            f"|     {self.symbol:^3}      |\n"
            f"|              |\n"
            f"|     {normal_round(self.atomic_mass):^3}      |\n"
            f"|______________|"
            f"\033[0m\n"
        )
    def __repr__(self):
        return f"{self.name}"

elementKeys = ("name", "appearance", "atomic_mass", "boil", "category", "density", "discovered_by", "melt", "molar_heat", "named_by", "number", "period", "group", "phase", "source", "bohr_model_image", "bohr_model_3d", "spectral_img", "summary", "symbol", "xpos", "ypos", "wxpos", "wypos", "shells", "electron_configuration", "electron_configuration_semantic", "electron_affinity", "electronegativity_pauling", "ionization_energies", "cpk-hex", "image", "block")

ELEMENTS = [Element(*(item[key] if item[key] is not None else "" for key in elementKeys)) for item in elements["elements"]]

# No longer need the JSON structure.

ELEMENTS.pop()

class Molecule:
    __slots__ = ("name", "formula", "elements", "molecular_weight", "iupac_name", "smiles", "cid", "melting_point","boiling_point", "density", "state", "bonds", "total_bond_energy")
    def __init__(self, name, formula, elements, molecular_weight, iupac_name, smiles, cid, melting_point, boiling_point, density, state):
        self.name = name
        self.formula = formula
        self.elements = elements
        self.molecular_weight = molecular_weight
        self.iupac_name = iupac_name
        self.smiles = smiles
        self.cid = cid
        self.melting_point = melting_point
        self.boiling_point = boiling_point
        self.density = density
        self.state = state
        self.bonds = moleculeBonds.get(name, {}).get("bonds", [])
        self.total_bond_energy = sum(
            bond.get("count", 0) * bondEnergies[
                f"{'-'.join(sorted(bond['elements']))}-{bond['type']}"
            ]["energy"]
            for bond in self.bonds
        )
    def __getitem__(self, key):
        return getattr(self, key)
    def __str__(self):
        return f"{self.formula.translate(str.maketrans('0123456789', '₀₁₂₃₄₅₆₇₈₉'))} ({self.name})"

    def __repr__(self):
        return self.name

moleculeKeys = ("name", "formula", "elements", "molecular_weight", "iupac_name", "smiles", "cid", "melting_point", "boiling_point", "density", "state", "bonds", "total_bond_energy")

PUBCHEM_BASE_URL = "https://pubchem.ncbi.nlm.nih.gov/rest/pug"
PUBCHEM_VIEW_URL = "https://pubchem.ncbi.nlm.nih.gov/rest/pug_view"
PUBCHEM_SERVICE_ERROR = False


def _normalize_molecule_value(value):
    """Strip surrounding quotes and whitespace from a molecule lookup."""
    if value is None:
        return ""

    text = str(value).strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {'"', "'"}:
        text = text[1:-1].strip()

    return text


def _fetch_url_text(url, timeout=15, retries=2):
    """Fetch a raw text response from a URL, retrying transient failures."""
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "ChemQL/1.0 (+https://example.invalid)",
            "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
        },
    )

    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read().decode("utf-8", errors="replace")
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError):
            if attempt < retries:
                time.sleep(0.5 * (attempt + 1))
                continue
            return ""

    return ""


def _get_json(url, timeout=10, retries=3):
    """Fetch JSON from a URL with retries for transient server errors."""
    global PUBCHEM_SERVICE_ERROR

    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "ChemQL/1.0 (+https://example.invalid)",
            "Accept": "application/json",
        },
    )

    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                data = json.load(response)
                PUBCHEM_SERVICE_ERROR = False
                return data

        except urllib.error.HTTPError as exc:
            if exc.code in (500, 502, 503, 504):
                PUBCHEM_SERVICE_ERROR = True
                if attempt < retries:
                    time.sleep(0.5 * (attempt + 1))
                    continue
                return None
            PUBCHEM_SERVICE_ERROR = False
            return None

        except (
            urllib.error.URLError,
            json.JSONDecodeError,
            TimeoutError,
            OSError,
            ValueError,
        ):
            PUBCHEM_SERVICE_ERROR = True
            if attempt < retries:
                time.sleep(0.5 * (attempt + 1))
                continue
            return None


def _find_local_molecule(value):
    """Return a built-in molecule when the network lookup is unavailable."""
    if value is None:
        return None

    target = _normalize_molecule_value(value)
    if not target:
        return None

    normalized = target.lower()

    for molecule in MOLECULES:
        if molecule.name.lower() == normalized:
            return molecule
        if molecule.formula.lower() == normalized:
            return molecule
        if molecule.iupac_name and molecule.iupac_name.lower() == normalized:
            return molecule

    for molecule in MOLECULES:
        if molecule.name.lower().startswith(normalized):
            return molecule
        if molecule.formula.lower().startswith(normalized):
            return molecule
        if molecule.iupac_name and molecule.iupac_name.lower().startswith(normalized):
            return molecule

    return None


CHEMSPIDER_BASE_URL = "https://api.rsc.org/compounds/v1"


def _chemspider_request(method, endpoint, payload=None, timeout=12):
    """Call the authenticated ChemSpider Compound API; return decoded JSON or None."""
    api_key = os.getenv("CHEMSPIDER_API_KEY", "").strip()
    if not api_key:
        return None

    url = f"{CHEMSPIDER_BASE_URL}/{endpoint.lstrip('/')}"
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {
        "apikey": api_key,
        "Accept": "application/json",
        "User-Agent": "ChemQL",
    }
    if body is not None:
        headers["Content-Type"] = "application/json"

    request = urllib.request.Request(
        url, data=body, headers=headers, method=method.upper()
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw.strip() else {}
    except (
        urllib.error.HTTPError,
        urllib.error.URLError,
        TimeoutError,
        OSError,
        json.JSONDecodeError,
        ValueError,
    ):
        return None


def _chemspider_record_ids(target):
    """Search ChemSpider by name and wait briefly for the asynchronous query."""
    submitted = _chemspider_request("POST", "filter/name", {"name": target})
    if not isinstance(submitted, dict):
        return []

    query_id = submitted.get("queryId") or submitted.get("query_id")
    if not query_id:
        ids = submitted.get("recordIds") or submitted.get("results") or []
        return ids if isinstance(ids, list) else []

    for attempt in range(10):
        status_data = _chemspider_request("GET", f"filter/{query_id}/status")
        if not isinstance(status_data, dict):
            return []
        status = str(status_data.get("status", "")).casefold()
        if status in {"complete", "completed", "finished"}:
            break
        if status in {"failed", "error", "cancelled", "canceled"}:
            return []
        time.sleep(0.4 + attempt * 0.1)
    else:
        return []

    results = _chemspider_request("GET", f"filter/{query_id}/results")
    if isinstance(results, list):
        return results
    if isinstance(results, dict):
        ids = results.get("recordIds") or results.get("results") or results.get("ids")
        return ids if isinstance(ids, list) else []
    return []


def _fetch_chemspider_molecule(value):
    """Fetch a ChemSpider compound and normalize it to ChemQL's Molecule model.

    Requires CHEMSPIDER_API_KEY in the environment. Returns None when the key
    is absent, the API fails, or no suitable record is returned.
    """
    target = _normalize_molecule_value(value)
    if not target or not os.getenv("CHEMSPIDER_API_KEY", "").strip():
        return None

    record_ids = _chemspider_record_ids(target)
    if not record_ids:
        return None

    record_id = record_ids[0]
    if isinstance(record_id, dict):
        record_id = record_id.get("recordId") or record_id.get("id") or record_id.get("csid")
    if record_id is None:
        return None

    details = _chemspider_request("GET", f"records/{record_id}/details")
    if not isinstance(details, dict):
        return None

    def pick(*names, default=None):
        for name in names:
            candidate = details.get(name)
            if candidate is not None and candidate != "":
                return candidate
        return default

    name = pick("commonName", "common_name", "name", default=target)
    formula = pick("molecularFormula", "molecular_formula", "formula", default="")
    weight = pick("molecularWeight", "molecular_weight", "averageMass", default=0)
    smiles = pick("smiles", "SMILES", "canonicalSmiles", default="")
    iupac_name = pick("iupacName", "iupac_name", "systematicName", default="")
    try:
        weight = float(weight or 0)
    except (TypeError, ValueError):
        weight = 0.0

    return Molecule(
        name=str(name),
        formula=str(formula or ""),
        elements=[],
        molecular_weight=weight,
        iupac_name=str(iupac_name or ""),
        smiles=str(smiles or ""),
        cid=None,
        melting_point=None,
        boiling_point=None,
        density=None,
        state=None,
    )

def _fetch_nist_molecule(value):
    """Try NIST WebBook as a fallback chemistry source."""
    target = _normalize_molecule_value(value)
    if not target:
        return None

    encoded = urllib.parse.quote(target)
    url = f"https://webbook.nist.gov/cgi/cbook.cgi?Name={encoded}&Units=SI"
    html = _fetch_url_text(url)
    if not html:
        return None

    formula_match = re.search(r"Formula\s*[:<]?[\s\n]*([A-Z][a-z]?(?:\d+)?(?:[A-Z][a-z]?(?:\d+)?)*)", html, re.I)
    weight_match = re.search(r"Molecular weight\s*[:<]?[\s\n]*([0-9]+(?:\.[0-9]+)?)", html, re.I)

    if not formula_match:
        return None

    formula = formula_match.group(1).strip()
    molecular_weight = float(weight_match.group(1)) if weight_match else 0.0

    return Molecule(
        name=target,
        formula=formula,
        elements=[],
        molecular_weight=molecular_weight,
        iupac_name="",
        smiles="",
        cid=None,
        melting_point=None,
        boiling_point=None,
        density=None,
        state=None,
    )


def fetch_external_molecule(value):
    """Try public chemistry sources once the local JSON does not contain the molecule."""
    target = _normalize_molecule_value(value)
    if not target:
        return None

    # PubChem is the first external source because it is the most complete.
    cid = _find_cid(target)
    if cid is None:
        chemspider_molecule = _fetch_chemspider_molecule(target)
        if chemspider_molecule is not None:
            return chemspider_molecule
        return _fetch_nist_molecule(target)

    properties = _get_basic_properties(cid)
    if properties is None:
        chemspider_molecule = _fetch_chemspider_molecule(target)
        if chemspider_molecule is not None:
            return chemspider_molecule
        return _fetch_nist_molecule(target)

    view_data = _get_view_data(cid)
    melting_point = _get_first_temperature(view_data, "Melting Point") if view_data else None
    boiling_point = _get_first_temperature(view_data, "Boiling Point") if view_data else None
    density = _get_first_density(view_data) if view_data else None
    state = _determine_state(melting_point, boiling_point, temperature=25.0) if melting_point is not None and boiling_point is not None else None

    return Molecule(
        name=target,
        formula=properties.get("MolecularFormula", ""),
        elements=[],
        molecular_weight=properties.get("MolecularWeight", 0),
        iupac_name=properties.get("IUPACName", ""),
        smiles=properties.get("SMILES", ""),
        cid=properties.get("CID", cid),
        melting_point=melting_point,
        boiling_point=boiling_point,
        density=density,
        state=state,
    )


def _find_cid(value):
    """
    Find a PubChem CID.

    Tries the input as:
    1. Chemical name
    2. Molecular formula
    """

    if value is None:
        return None

    encoded_value = urllib.parse.quote(str(value), safe="")

    # ---------------------------------------------------------
    # Try chemical name
    # ---------------------------------------------------------
    url = (
        f"{PUBCHEM_BASE_URL}/compound/name/"
        f"{encoded_value}/cids/JSON"
    )

    data = _get_json(url)

    if data:
        identifier_list = data.get("IdentifierList", {})
        cids = identifier_list.get("CID", [])
        if cids:
            return cids[0]

    # ---------------------------------------------------------
    # Try molecular formula
    # ---------------------------------------------------------
    url = (
        f"{PUBCHEM_BASE_URL}/compound/fastformula/"
        f"{encoded_value}/cids/JSON"
    )

    data = _get_json(url)

    if data:
        identifier_list = data.get("IdentifierList", {})
        cids = identifier_list.get("CID", [])
        if cids:
            return cids[0]

    return None


def _get_basic_properties(cid):
    """Get basic molecular properties from PubChem."""

    url = (
        f"{PUBCHEM_BASE_URL}/compound/cid/{cid}/property/"
        "MolecularFormula,MolecularWeight,IUPACName,SMILES/JSON"
    )

    data = _get_json(url)

    if not data:
        return None

    try:
        return data["PropertyTable"]["Properties"][0]

    except (KeyError, IndexError, TypeError):
        return None


def _get_view_data(cid):
    """
    Get the complete PUG-View record.

    PUG-View contains experimental properties such as:
    - Melting Point
    - Boiling Point
    - Density
    """

    url = (
        f"{PUBCHEM_VIEW_URL}/data/compound/{cid}/JSON"
    )

    return _get_json(url)


def _walk_sections(obj):
    """Recursively find PubChem PUG-View sections."""

    if isinstance(obj, dict):

        if "TOCHeading" in obj:
            yield obj

        for value in obj.values():
            yield from _walk_sections(value)

    elif isinstance(obj, list):

        for item in obj:
            yield from _walk_sections(item)


def _find_section(data, heading):
    """Find a PUG-View section by heading."""

    if not data:
        return None

    for section in _walk_sections(data):

        if section.get("TOCHeading", "").lower() == heading.lower():
            return section

    return None


def _extract_text(value):
    """
    Convert PubChem's nested Value structure into text.
    """

    if value is None:
        return ""

    if isinstance(value, str):
        return value

    if isinstance(value, (int, float)):
        return str(value)

    if isinstance(value, list):
        return " ".join(
            text
            for item in value
            if (text := _extract_text(item))
        )

    if isinstance(value, dict):

        # Common PubChem formats
        for key in (
            "StringWithMarkup",
            "String",
            "StringValue",
        ):
            if key in value:
                text = _extract_text(value[key])

                if text:
                    return text

        for key in (
            "Number",
            "FloatValue",
        ):
            if key in value:
                return str(value[key])

        # Fallback
        return " ".join(
            text
            for item in value.values()
            if (text := _extract_text(item))
        )

    return ""


def _get_section_values(data, heading):
    """
    Get the text values reported in a PubChem section.
    """

    section = _find_section(data, heading)

    if not section:
        return []

    values = []

    for information in section.get("Information", []):

        if not isinstance(information, dict):
            continue

        value = information.get("Value")

        text = _extract_text(value)

        if text:
            values.append(text.strip())

    return values


def _parse_temperature(text):
    """
    Convert a temperature string into Celsius.

    Examples:
        "78 °C"       -> 78.0
        "78-80 °C"    -> 79.0
        "172 °F"      -> 77.777...
        "351 K"       -> 77.85

    Returns None if no temperature can be extracted.
    """

    if not text:
        return None

    # ---------------------------------------------------------
    # Find numbers
    # ---------------------------------------------------------
    numbers = re.findall(
        r"[-+]?\d+(?:\.\d+)?",
        text
    )

    if not numbers:
        return None

    values = [float(number) for number in numbers]

    # If it's a range, use the average
    value = sum(values[:2]) / min(len(values), 2)

    text_lower = text.lower()

    # ---------------------------------------------------------
    # Convert to Celsius
    # ---------------------------------------------------------
    if "°f" in text_lower or "deg f" in text_lower:
        return (value - 32) * 5 / 9

    if re.search(r"\bk\b", text_lower):
        return value - 273.15

    # Default / expected unit
    return value


def _parse_density(text):
    """
    Convert density to g/cm^3.

    Examples:
        "1.05 g/mL"  -> 1.05
        "1.05 g/cm3" -> 1.05
        "1050 kg/m3" -> 1.05
        "1.05 g/cm³" -> 1.05
    """

    if not text:
        return None

    match = re.search(
        r"[-+]?\d+(?:\.\d+)?",
        text
    )

    if not match:
        return None

    value = float(match.group(0))
    text_lower = text.lower()

    # ---------------------------------------------------------
    # Convert to g/cm^3
    # ---------------------------------------------------------

    if "kg/m3" in text_lower or "kg/m³" in text_lower:
        return value / 1000

    if "mg/ml" in text_lower:
        return value / 1000

    # g/mL and g/cm3 are numerically equivalent
    if "g/ml" in text_lower:
        return value

    if "g/cm3" in text_lower or "g/cm³" in text_lower:
        return value

    # If PubChem didn't provide a recognizable unit,
    # assume g/cm3 because that is the unit used by this app.
    return value


def _get_first_temperature(data, heading):
    """Get the first reported temperature in Celsius."""

    values = _get_section_values(data, heading)

    for value in values:

        temperature = _parse_temperature(value)

        if temperature is not None:
            return temperature

    return None


def _get_first_density(data):
    """Get the first reported density in g/cm3."""

    values = _get_section_values(data, "Density")

    for value in values:

        density = _parse_density(value)

        if density is not None:
            return density

    return None


def _determine_state(
    melting_point,
    boiling_point,
    temperature=25.0,
):
    """
    Determine physical state at 25 °C.

    Assumes approximately 1 atm pressure.
    """

    if melting_point is None or boiling_point is None:
        return None

    if temperature < melting_point:
        return "solid"

    if temperature >= boiling_point:
        return "gas"

    return "liquid"


def fetch_pubchem_molecule(value):
    """
    Look up a molecule locally, then using PubChem and fallback sources.

    `value` can be:
        - chemical name: "water"
        - molecular formula: "H2O"

    Returns:
        Molecule instance
        or None if the molecule cannot be found.
    """

    local_match = _find_local_molecule(value)
    if local_match is not None:
        return local_match

    # ---------------------------------------------------------
    # Search external chemistry sources when not in the local dataset.
    # ---------------------------------------------------------
    external_match = fetch_external_molecule(value)
    return external_match



MOLECULES = [Molecule(item["name"], item["formula"], item["elements"], item["molecular_weight"], item["iupac_name"] or "", item["smiles"] or "", item["cid"], item["melting_point"], item["boiling_point"], item["density"], item["state"]) for item in molecules]

MOLECULES_BY_FORMULA = {molecule.formula: molecule for molecule in MOLECULES}

def molecule_bond_energy(formula):
    molecule = MOLECULES_BY_FORMULA.get(formula)
    return molecule.total_bond_energy if molecule is not None else 0



class Reaction:
    __slots__ = ("id", "name", "equation", "reaction_type", "reversible", "reactants", "products", "conditions", "notes", "source")
    def __init__(self, id_, name, reaction_type, reversible, reactants, products, conditions, notes, source="", equation=None):
        self.id = id_
        self.name = name
        self.reaction_type = reaction_type
        self.reversible = reversible
        self.reactants = reactants
        self.products = products
        self.conditions = conditions
        self.notes = notes
        self.source = source

        # Remote databases often provide a curated equation that should be preserved
        # verbatim rather than reconstructed from the local participant schema.
        if equation is not None:
            self.equation = str(equation)
        else:
            subscript_digits = str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉")
            reactant_text = " + ".join(
                f"{item['stoichiometric_coefficient']} {item['molecule'].translate(subscript_digits)}"
                for item in reactants
            )
            product_text = " + ".join(
                f"{item['stoichiometric_coefficient']} {item['molecule'].translate(subscript_digits)}"
                for item in products
            )
            arrow = " ⇌ " if self.reversible is True else " → " if self.reversible is False else " = "
            self.equation = f"{reactant_text}{arrow}{product_text}"

            if reversible is not None:
                reactant_energy = sum(
                    molecule_bond_energy(item["molecule"]) * item["stoichiometric_coefficient"]
                    for item in reactants
                )
                product_energy = sum(
                    molecule_bond_energy(item["molecule"]) * item["stoichiometric_coefficient"]
                    for item in products
                )
                total_energy = reactant_energy - product_energy
                self.equation += f"\tΔH={total_energy}kJ/mol"
            if self.conditions:
                self.equation += "\nConditions:\n"
                for i in self.conditions:
                    self.equation += f"\t{i}: {self.conditions[i]}\n"
    def __str__(self):
        return self.equation
    def __repr__(self):
        return self.name

    @property
    def atom_balance(self):
        """Net atom counts (products minus reactants) for formula-based participants."""
        balance = {}
        for sign, participants in ((-1, self.reactants), (1, self.products)):
            for item in participants:
                for symbol, count in _formula_counts(item["molecule"]).items():
                    balance[symbol] = balance.get(symbol, 0) + sign * count * item["stoichiometric_coefficient"]
        return {symbol: count for symbol, count in balance.items() if count}


REACTIONS = [Reaction(item["id"], item["name"], item["reaction_type"], item["reversible"], item["reactants"], item["products"], item["conditions"], item["notes"], item.get("source", "")) for item in reactions]


def find_molecule(value):
    """Find a built-in molecule by name, formula, or IUPAC name."""
    return _find_local_molecule(value)


def find_reaction(value, external=True):
    """Find a local reaction first, then optionally query Rhea and Chempirical."""
    target = str(value).strip()
    folded = target.casefold()
    if not folded:
        return None
    for reaction in REACTIONS:
        if str(reaction.id).casefold() == folded:
            return reaction
    local = next((r for r in REACTIONS if folded in r.name.casefold() or folded in r.equation.casefold()), None)
    if local is not None or not external:
        return local
    # External sources are strictly a fallback: the bundled Reactions.json remains
    # the first source and all existing offline searches continue to work.
    for lookup in (_fetch_chempirical_reaction, _fetch_rhea_reaction):
        try:
            found = lookup(target)
        except Exception:
            found = None
        if found is not None:
            return found
    return None


REACTION_API_TIMEOUT = 8
RHEA_API_URL = "https://www.rhea-db.org/rhea/"
CHEMPIRICAL_API_URL = "https://chempirical.com/api/reactions"


def _reaction_api_json(url, timeout=REACTION_API_TIMEOUT):
    """Fetch a JSON API response; failures are non-fatal for optional lookups."""
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": f"ChemQL/{__version__} (reaction lookup; contact: chemql-user)",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8", errors="replace"))
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None


def _reaction_api_text(url, timeout=REACTION_API_TIMEOUT):
    """Fetch plain-text (TSV) data from Rhea."""
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": f"ChemQL/{__version__} (reaction lookup; contact: chemql-user)",
            "Accept": "text/tab-separated-values,text/plain,*/*",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read().decode("utf-8", errors="replace")
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError):
        return ""


def _remote_reaction(reaction_id, name, equation, reaction_type, source, notes="", conditions=None, reversible=None, reactants=None, products=None):
    """Adapt a remote reaction into ChemQL's Reaction type with participant data."""
    if not name and not equation:
        return None
    reactants = reactants if isinstance(reactants, list) else []
    products = products if isinstance(products, list) else []
    if reversible is None and equation:
        reversible = "⇌" in equation or "<=>" in equation or "<->" in equation
    return Reaction(
        str(reaction_id or f"{source}:unknown"),
        str(name or reaction_id or "External reaction"),
        str(reaction_type or "Unknown"),
        reversible,
        reactants,
        products,
        conditions if isinstance(conditions, dict) else {},
        str(notes or ""),
        str(source),
        equation=str(equation or "Equation unavailable"),
    )


def _chempirical_participant(item):
    """Convert a Chempirical participant to ChemQL's participant shape."""
    if not isinstance(item, dict):
        return None
    molecule = item.get("formula") or item.get("chemical_formula") or item.get("name") or item.get("molecule")
    if not molecule:
        return None
    coefficient = item.get("stoichiometry", item.get("coefficient", item.get("equivalents", 1)))
    try:
        coefficient = float(coefficient)
        if coefficient.is_integer():
            coefficient = int(coefficient)
    except (TypeError, ValueError):
        coefficient = 1
    return {"molecule": str(molecule), "stoichiometric_coefficient": coefficient}


def _fetch_chempirical_reaction(value):
    """Search Chempirical, requiring a relevant, reaction-like result."""
    url = CHEMPIRICAL_API_URL + "?" + urllib.parse.urlencode({"q": value, "limit": 10, "offset": 0})
    data = _reaction_api_json(url)
    if not isinstance(data, dict):
        return None
    results = data.get("results", [])
    if not isinstance(results, list) or not results:
        return None
    target = str(value).strip().casefold()

    # Never accept the API's first result blindly. Require the query to match a
    # meaningful reaction field, then prefer exact name/slug matches.
    candidates = [item for item in results if isinstance(item, dict)]
    def fields(item):
        return [str(item.get(key, "")).casefold() for key in ("name", "slug", "equation", "summary", "reaction_type")]
    relevant = [item for item in candidates if any(target in field for field in fields(item) if field)]
    if not relevant:
        return None
    row = next((item for item in relevant if target in {
        str(item.get("name", "")).casefold(), str(item.get("slug", "")).casefold()
    }), relevant[0])
    slug = row.get("slug")
    detail = _reaction_api_json(CHEMPIRICAL_API_URL + "/" + urllib.parse.quote(str(slug), safe="")) if slug else None
    record = detail if isinstance(detail, dict) else row
    participants = record.get("participants", [])
    if not isinstance(participants, list):
        participants = []
    reactants = []
    products = []
    for participant in participants:
        if not isinstance(participant, dict):
            continue
        role = str(participant.get("role", "")).casefold()
        converted = _chempirical_participant(participant)
        if converted is None:
            continue
        if role in {"reactant", "reagent", "substrate"}:
            reactants.append(converted)
        elif role in {"product", "products"}:
            products.append(converted)

    equation = str(record.get("equation") or row.get("equation") or "").strip()
    if not equation and reactants and products:
        def term(item):
            coeff = item["stoichiometric_coefficient"]
            return (f"{coeff} " if coeff != 1 else "") + item["molecule"]
        equation = " + ".join(term(item) for item in reactants) + " → " + " + ".join(term(item) for item in products)
    # Some API responses provide a display equation but omit structured
    # participants. Parse the equation as a fallback so the object is useful.
    if equation and (not reactants or not products):
        parsed_reactants, parsed_products = _parse_remote_equation(equation)
        if not reactants:
            reactants = parsed_reactants
        if not products:
            products = parsed_products

    # An external hit must actually describe a reaction. Reject records that
    # only have a product/name (which caused outputs like "→ (S)-1-Phenylpropanol").
    has_both_sides = bool(reactants and products)
    if not has_both_sides and equation:
        arrow = next((a for a in ("⇌", "<=>", "<->", "→", "->", "=") if a in equation), None)
        if arrow:
            left, right = equation.split(arrow, 1)
            has_both_sides = bool(left.strip() and right.strip())
    if not has_both_sides:
        return None

    conditions = record.get("conditions", {})
    if isinstance(conditions, list):
        conditions = {f"condition_{i + 1}": item for i, item in enumerate(conditions)}
    notes = record.get("summary", row.get("summary", ""))
    source = record.get("source", row.get("source", "Chempirical"))
    if isinstance(source, dict):
        source = source.get("name") or source.get("label") or "Chempirical"
    return _remote_reaction(
        record.get("slug") or row.get("slug"), record.get("name") or row.get("name"),
        equation, record.get("reaction_type") or row.get("reaction_type"),
        "Chempirical: " + str(source or "Chempirical"), notes, conditions,
        reactants=reactants, products=products,
    )


def _parse_remote_equation(equation):
    """Best-effort participant extraction from a plain-text chemical equation."""
    if not equation:
        return [], []
    arrow = next((a for a in ("⇌", "<=>", "<->", "→", "->", "=", "⇄") if a in equation), None)
    if not arrow:
        return [], []
    left, right = equation.split(arrow, 1)
    def parse_side(side):
        output = []
        for raw_term in re.split(r"\s+\+\s+", side.strip()):
            term = raw_term.strip()
            if not term:
                continue
            match = re.match(r"^([0-9]+(?:\.[0-9]+)?)\s+(.+)$", term)
            if match:
                coefficient, molecule = match.groups()
                number = float(coefficient)
                if number.is_integer():
                    number = int(number)
            else:
                number, molecule = 1, term
            output.append({"molecule": molecule.strip(), "stoichiometric_coefficient": number})
        return output
    return parse_side(left), parse_side(right)


def _fetch_rhea_reaction(value):
    """Search Rhea's TSV REST endpoint and only accept a relevant result."""
    target = value.strip()
    if target.casefold().startswith("rhea:"):
        query = "rhea-id:" + target.split(":", 1)[1]
    else:
        # Rhea supports fielded queries; a general query is useful for equation or
        # participant-name searches and keeps all query escaping in urlencode.
        query = target
    params = urllib.parse.urlencode({
        "query": query,
        "columns": "rhea-id,equation,chebi,ec",
        "format": "tsv",
        "limit": 5,
    })
    text = _reaction_api_text(RHEA_API_URL + "?" + params)
    lines = [line for line in text.splitlines() if line.strip()]
    if len(lines) < 2:
        return None
    headers = lines[0].split("\t")
    rows = [dict(zip(headers, line.split("\t"))) for line in lines[1:]]
    target_folded = target.casefold()
    row = next((item for item in rows if item.get("rhea-id", "").casefold() == target_folded), None)
    if row is None:
        row = next((item for item in rows if any(
            target_folded in item.get(field, "").casefold()
            for field in ("equation", "chebi", "ec")
        )), None)
    if row is None:
        return None
    reaction_id = row.get("rhea-id", "")
    ec = row.get("ec", "")
    chebi = row.get("chebi", "")
    notes = ""
    if ec:
        notes += "EC: " + ec
    if chebi:
        notes += ("; " if notes else "") + "Participants: " + chebi
    equation = row.get("equation", "")
    reactants, products = _parse_remote_equation(equation)
    if not reactants or not products:
        return None
    return _remote_reaction(
        reaction_id, reaction_id, equation, "Biochemical", "Rhea", notes,
        reactants=reactants, products=products,
    )


def search_reactions(**criteria):
    """Search reactions by fields; string criteria are case-insensitive substrings."""
    unknown = set(criteria) - set(reactionKeys)
    if unknown:
        raise ValueError("Unknown reaction field(s): " + ", ".join(sorted(unknown)))
    result = []
    for reaction in REACTIONS:
        if all((str(expected).casefold() in str(getattr(reaction, key)).casefold())
               if isinstance(expected, str) and isinstance(getattr(reaction, key), str)
               else getattr(reaction, key) == expected for key, expected in criteria.items()):
            result.append(reaction)
    return result

reactionKeys = ("id", "name", "equation", "reaction_type", "reversible", "reactants", "products", "conditions", "notes", "source")
del elements
del reactions
del molecules


def _formula_counts(formula):
    if not isinstance(formula, str) or not formula:
        raise ValueError("Chemical formulas must be non-empty strings")
    symbols = {element.symbol for element in ELEMENTS}

    def parse_group(index, nested=False):
        counts = {}
        while index < len(formula):
            char = formula[index]
            if char == ")":
                if not nested:
                    raise ValueError((f"Unmatched closing parenthesis in formula `{formula}`" if NO_ANSI else f"Unmatched closing parenthesis in formula \033[1m{formula}\033[22m"))
                return counts, index
            if char == "(":
                group, index = parse_group(index + 1, True)
                if index >= len(formula) or formula[index] != ")":
                    raise ValueError((f"Unclosed parenthesis in formula `{formula}`" if NO_ANSI else f"Unclosed parenthesis in formula \033[1m{formula}\033[22m"))
                index += 1
                match = re.match(r"\d+", formula[index:])
                multiplier = int(match.group()) if match else 1
                if multiplier <= 0:
                    raise ValueError((f"Invalid atom count in formula `{formula}`" if NO_ANSI else f"Invalid atom count in formula \033[1m{formula}\033[22m"))
                if match:
                    index += len(match.group())
                for symbol, amount in group.items():
                    counts[symbol] = counts.get(symbol, 0) + amount * multiplier
                continue
            if not char.isupper():
                raise ValueError((f"Invalid chemical formula `{formula}`" if NO_ANSI else f"Invalid chemical formula \033[1m{formula}\033[22m"))
            end = index + 1
            if end < len(formula) and formula[end].islower():
                end += 1
            symbol = formula[index:end]
            if symbol not in symbols:
                raise ValueError((f"Unknown element `{symbol}` in formula `{formula}`" if NO_ANSI else f"Unknown element `{symbol}` in formula \033[1m{formula}\033[22m"))
            index = end
            match = re.match(r"\d+", formula[index:])
            amount = int(match.group()) if match else 1
            if amount <= 0:
                raise ValueError((f"Invalid atom count in formula `{formula}`" if NO_ANSI else f"Invalid atom count in formula \033[1m{formula}\033[22m"))
            if match:
                index += len(match.group())
            counts[symbol] = counts.get(symbol, 0) + amount
        if nested:
            raise ValueError((f"Unclosed parenthesis in formula `{formula}`" if NO_ANSI else f"Unclosed parenthesis in formula \033[1m{formula}\033[22m"))
        return counts, index

    counts, end = parse_group(0)
    if end != len(formula) or not counts:
        raise ValueError((f"Invalid chemical formula `{formula}`" if NO_ANSI else f"Invalid chemical formula \033[1m{formula}\033[22m"))
    return counts


def _stoichiometric_species(side):
    if isinstance(side, str):
        species = [item.strip() for item in side.split("+")]
    else:
        species = [str(item).strip() for item in side]
    if not species or any(not item for item in species):
        raise ValueError("Both sides of a reaction must contain molecules")
    return species


def balance_stoichiometry(reactants, products, reversible=None):
    """Balance a reaction and return it as a :class:`Reaction`."""
    reactant_formulas = _stoichiometric_species(reactants)
    product_formulas = _stoichiometric_species(products)
    formulas = reactant_formulas + product_formulas
    formulas_by_element = [_formula_counts(formula) for formula in formulas]
    elements = list(dict.fromkeys(
        element for counts in formulas_by_element for element in counts
    ))
    matrix = [
        [
            Fraction(counts.get(element, 0) * (1 if index < len(reactant_formulas) else -1))
            for index, counts in enumerate(formulas_by_element)
        ]
        for element in elements
    ]

    pivot_columns = []
    pivot_row = 0
    for column in range(len(formulas)):
        selected = next(
            (row for row in range(pivot_row, len(matrix)) if matrix[row][column]),
            None,
        )
        if selected is None:
            continue
        matrix[pivot_row], matrix[selected] = matrix[selected], matrix[pivot_row]
        divisor = matrix[pivot_row][column]
        matrix[pivot_row] = [value / divisor for value in matrix[pivot_row]]
        for row in range(len(matrix)):
            if row == pivot_row or not matrix[row][column]:
                continue
            factor = matrix[row][column]
            matrix[row] = [
                value - factor * pivot
                for value, pivot in zip(matrix[row], matrix[pivot_row])
            ]
        pivot_columns.append(column)
        pivot_row += 1
        if pivot_row == len(matrix):
            break

    free_columns = [
        column for column in range(len(formulas)) if column not in pivot_columns
    ]
    if len(free_columns) != 1:
        raise ValueError("Reaction does not have a unique stoichiometric balance")
    coefficients = [Fraction(0) for _ in formulas]
    free_column = free_columns[0]
    coefficients[free_column] = Fraction(1)
    for row, column in enumerate(pivot_columns):
        coefficients[column] = -matrix[row][free_column]
    if all(value < 0 for value in coefficients):
        coefficients = [-value for value in coefficients]
    if any(value <= 0 for value in coefficients):
        raise ValueError("Reaction cannot be balanced with positive coefficients")

    denominator = 1
    for coefficient in coefficients:
        denominator = denominator * coefficient.denominator // gcd(
            denominator, coefficient.denominator
        )
    integer_coefficients = [
        int(coefficient * denominator) for coefficient in coefficients
    ]
    common_divisor = reduce(gcd, integer_coefficients)
    integer_coefficients = [value // common_divisor for value in integer_coefficients]
    participants = [
        {
            "molecule": formula,
            "stoichiometric_coefficient": coefficient,
        }
        for formula, coefficient in zip(formulas, integer_coefficients)
    ]
    split_at = len(reactant_formulas)
    return Reaction(
        "BALANCED",
        "Balanced reaction",
        "balanced",
        reversible,
        participants[:split_at],
        participants[split_at:],
        {},
        "",
    )


def _builtin_molecule(value):
    molecule = find_molecule(value)
    if molecule is None:
        raise ValueError(f"No bundled molecule matches {value!r}.")
    return molecule


def _builtin_reaction(equation):
    if not isinstance(equation, str):
        raise ValueError("reaction{equation} expects text.")
    match = re.fullmatch(r"\s*(.*?)\s*(<->|⇌|->|→|=)\s*(.*?)\s*", equation)
    if not match or not match.group(1) or not match.group(3):
        raise ValueError("Reaction equation needs two non-empty sides separated by ->, <->, or =.")

    def species(side):
        parts = [part.strip() for part in side.split("+")]
        if any(not part for part in parts):
            raise ValueError("Reaction equation contains an empty species.")
        formulas = []
        for part in parts:
            coefficient = re.match(r"^\d+\s*(.+)$", part)
            formulas.append(coefficient.group(1) if coefficient else part)
        return formulas

    arrow = match.group(2)
    reversible = True if arrow in {"<->", "⇌"} else False if arrow in {"->", "→"} else None
    return balance_stoichiometry(species(match.group(1)), species(match.group(3)), reversible)


def _execute_balance_command(text):
    text = text.split("//", 1)[0].rstrip()
    command = re.match(r"\s*balance\s+", text, re.IGNORECASE)
    if command is None:
        raise ValueError("Usage: balance <reactants> ->|<-> <products>")
    equation = text[command.end():]
    arrows = list(re.finditer(r"<->|->", equation))
    if len(arrows) != 1:
        raise ValueError("Usage: balance <reactants> ->|<-> <products>")
    arrow = arrows[0]
    reactants = equation[:arrow.start()].strip()
    products = equation[arrow.end():].strip()
    if not reactants or not products:
        raise ValueError("Usage: balance <reactants> ->|<-> <products>")
    reversible = arrow.group() == "<->"
    return balance_stoichiometry(reactants, products, reversible)



def queryElement(key, func, value, *params):
    if key not in elementKeys:
        return f"There is no key `{key}`"

    for element in ELEMENTS:
        if getattr(element[key], func)(value, *params):
            return element

    return f"Turns out no element has a {key} of {value}"


def queryElementLast(key, func, value, *params):
    if key not in elementKeys:
        raise KeyError((f"There is no key `{key}`" if NO_ANSI else f"There is no key \033[1m{key}\033[22m"))

    for element in reversed(ELEMENTS):
        if getattr(element[key], func)(value, *params):
            return element

    return f"Turns out no element has a {key} of {value}"


def queryElementAll(key, func, value, *params):
    if key not in elementKeys:
        raise KeyError((f"There is no key `{key}`" if NO_ANSI else f"There is no key \033[1m{key}\033[22m"))

    found = False

    for element in ELEMENTS:
        if getattr(element[key], func)(value, *params):
            found = True
            yield element

    if not found:
        return

class ReturnTable(dict):
    """Dictionary result that prints as a table in the REPL."""

    def __str__(self):
        return format_return_table(self)


def format_return_table(data):
    if not data:
        return ""

    columns = list(data.keys())
    rows = []
    row_count = max((len(data[column]) for column in columns), default=0)

    for i in range(row_count):
        rows.append([str(data[column][i]) if i < len(data[column]) else "" for column in columns])

    widths = [max(len(str(column)), *(len(row[index]) for row in rows)) for index, column in enumerate(columns)]

    terminal_width = shutil.get_terminal_size(fallback=(80, 24)).columns
    table_width = sum(widths) + 2 * (len(columns) - 1)
    if table_width > terminal_width:
        lines = []
        for row_index, row in enumerate(rows):
            if row_index:
                lines.append("")
            for column, value in zip(columns, row):
                prefix = f"{str(column).upper()}: "
                wrapped = textwrap.wrap(
                    value,
                    width=max(1, terminal_width - len(prefix)),
                    break_long_words=True,
                    break_on_hyphens=False,
                ) or [""]
                lines.append(prefix + wrapped[0])
                lines.extend(" " * len(prefix) + line for line in wrapped[1:])
        return "\n".join(lines)

    header = "  ".join(
        str(column).upper().ljust(widths[index])
        for index, column in enumerate(columns)
    ).rstrip()

    separator = ''.join("─" * i for i  in widths) + "──" *(len(data.keys()) - 1)

    body = ["  ".join(row[index].ljust(widths[index]) for index in range(len(columns))).rstrip() for row in rows]

    return "\n".join([header, separator, *body])


def project_results(results, attributes):
    """Return one column as a 1D list, or multiple columns as a dict of 1D lists."""

    if len(attributes) == 1:
        return [getattr(item, attributes[0]) for item in results]

    return ReturnTable({attribute: [getattr(item, attribute) for item in results] for attribute in attributes})


def sort_results(results, key, descending=False):
    try:
        return sorted(
            results,
            key=lambda item: getattr(item, key),
            reverse=descending
        )
    except (TypeError, AttributeError):
        raise ValueError((f"Cannot sort by `{key}`" if NO_ANSI else f"Cannot sort by \033[1m{key}\033[22m"))

def apply_query_operations(results, tokens, keys, positions=None):
    i = 0

    while i < len(tokens):
        token = tokens[i]

        # sort
        if token == "sort":
            if i + 1 >= len(tokens):
                raise ChemQLError(("Expected a key after `sort`" if NO_ANSI else "Expected a key after \033[1msort\033[22m"), *(error_position(positions, i) if positions else (None, 1))) #type:ignore

            key = tokens[i + 1]

            if key not in keys:
                pos, length = error_position(positions, i + 1) if positions else (None, 1)
                raise ChemQLError((f"There is no key `{key}`" if NO_ANSI else f"There is no key \033[1m{key}\033[22m"), pos, length)

            descending = False

            if i + 2 < len(tokens):
                direction = tokens[i + 2].lower()

                if direction == "asc":
                    i += 1

                elif direction == "desc":
                    descending = True
                    i += 1

            try:
                results = sort_results(
                    results,
                    key,
                    descending
                )
            except ValueError as e:
                pos, length = error_position(positions, i + 1) if positions else (None, 1)
                raise ChemQLError(str(e), pos, length) from e

            i += 2

        # limit
        elif token == "limit":
            if i + 1 >= len(tokens):
                raise ChemQLError(("Expected a number after `limit`" if NO_ANSI else "Expected a number after \033[1mlimit\033[22m"), *(error_position(positions, i) if positions else (None, 1)))#type:ignore

            try:
                amount = int(tokens[i + 1])
            except ValueError:
                pos, length = error_position(positions, i + 1) if positions else (None, 1)
                raise ChemQLError(("`limit` requires an integer" if NO_ANSI else "\033[1mlimit\033[22m requires an integer"), pos, length)

            if amount < 0:
                pos, length = error_position(positions, i + 1) if positions else (None, 1)
                raise ChemQLError(("`limit` cannot be negative" if NO_ANSI else "\033[1mlimit\033[22m cannot be negative"), pos, length)

            results = results[:amount] # type: ignore

            i += 2

        # count
        elif token == "count":
            if i + 1 < len(tokens):
                pos, length = error_position(positions, i) if positions else (None, 1)
                raise ChemQLError(("`count` must be the final query operation" if NO_ANSI else "\033[1mcount\033[22m must be the final query operation"), pos, length)

            results = len(results) # type: ignore
            i += 1

        else:
            pos, length = error_position(positions, i) if positions else (None, 1)
            raise ChemQLError((f"Unknown query operation `{token}`" if NO_ANSI else f"Unknown query operation \033[1m{token}\033[22m"), pos, length)

    return results


functionMap = {"=": "__eq__", "!=": "__ne__", ">": "__gt__", "<": "__lt__", ">=": "__ge__", "<=": "__le__"}


def convert_value(value, sample):
    """Convert a query value to the type of the element value."""

    if isinstance(sample, bool):

        if value.lower() == "true":
            return True

        if value.lower() == "false":
            return False

        raise ValueError((f"`{value}` is not a boolean" if NO_ANSI else f"\033[1m{value}\033[22m is not a boolean"))

    if isinstance(sample, (int, float)):

        try:
            number = float(value)

            if number.is_integer():
                return int(number)

            return number

        except ValueError:
            raise ValueError((f"`{value}` is not a number" if NO_ANSI else f"\033[1m{value}\033[22m is not a number"))

    return value


def tokenize_query(arguments):
    """Convert tokens into a form suitable for parsing."""

    return arguments


def parse_condition(tokens, index, source, keys, positions=None):
    if index + 2 >= len(tokens):
        raise ChemQLError("Incomplete condition", *(error_position(positions, index) if positions else (None, 1)))#type:ignore

    key = tokens[index]
    operator = tokens[index + 1]
    negated = operator.casefold() == "not"
    if negated:
        if index + 3 >= len(tokens):
            raise ChemQLError(("Expected an operator and value after `not`" if NO_ANSI else "Expected an operator and value after \033[1mnot\033[22m"), *(error_position(positions, index + 1) if positions else (None, 1)))  # type: ignore
        operator = tokens[index + 2]
        value = tokens[index + 3]
        consumed = index + 4
    else:
        value = tokens[index + 2]
        consumed = index + 3

    if key not in keys:
        pos, length = error_position(positions, index) if positions else (None, 1)
        raise ChemQLError((f"There is no key `{key}`" if NO_ANSI else f"There is no key \033[1m{key}\033[22m"), pos, length)

    if operator in {"like", "like!", "likep"}:
        pattern = value
        if operator == "likep":
            try:
                compiled_pattern = re.compile(pattern)
            except re.error as exc:
                pos, length = error_position(positions, index + 2) if positions else (None, 1)
                raise ChemQLError(f"Invalid regex: {exc}", pos, length) from exc

            def regex_condition(item):
                actual = getattr(item, key)
                return isinstance(actual, str) and compiled_pattern.search(actual) is not None

            return (lambda item, fn=regex_condition: not fn(item)) if negated else regex_condition, consumed
        case_sensitive = operator == "like!"

        def like_condition(item):
            actual = getattr(item, key)

            if not isinstance(actual, str):
                return False

            return like_match(
                actual,
                pattern,
                case_sensitive
            )

        return (lambda item, fn=like_condition: not fn(item)) if negated else like_condition, consumed

    if operator == "has":
        def contains_nested(actual, expected, field_name=None):
            """Search nested values, matching chemical molecule IDs exactly.

            A molecule field must use equality rather than substring matching:
            ``O2`` is not a reactant just because the formula ``CO2`` contains
            those characters. Other descriptive strings may use substring
            matching, preserving the general-purpose behavior of ``has``.
            """
            if isinstance(actual, str):
                if isinstance(field_name, str) and field_name.casefold() == "molecule":
                    return actual.casefold() == expected.casefold()
                return expected.casefold() in actual.casefold()

            if isinstance(actual, dict):
                for nested_key, nested_value in actual.items():
                    if contains_nested(nested_value, expected, nested_key):
                        return True
                return any(
                    isinstance(nested_key, str)
                    and nested_key.casefold() == expected.casefold()
                    for nested_key in actual.keys()
                )

            if isinstance(actual, (list, tuple, set, frozenset)):
                return any(
                    contains_nested(value_item, expected, field_name)
                    for value_item in actual
                )

            if actual is None:
                return False

            return str(actual).casefold() == expected.casefold()

        def has_condition(item):
            actual = getattr(item, key)
            return contains_nested(actual, value)

        return (lambda item, fn=has_condition: not fn(item)) if negated else has_condition, consumed

    if operator not in functionMap:
        pos, length = error_position(positions, index + 1) if positions else (None, 1)
        raise ChemQLError((f"Unknown operator `{operator}`" if NO_ANSI else f"Unknown operator \033[1m{operator}\033[22m"), pos, length)

    sample = getattr(source[0], key)

    try:
        value = convert_value(value, sample)
    except ValueError as e:
        pos, length = error_position(positions, index + 2) if positions else (None, 1)
        raise ChemQLError(str(e), pos, length) from e

    function = functionMap[operator]

    def comparison_condition(item):
        try:
            return getattr(
                getattr(item, key),
                function
            )(value)
        except (TypeError, AttributeError):
            return False

    return (lambda item, fn=comparison_condition: not fn(item)) if negated else comparison_condition, consumed

def parse_primary(tokens, index, source, keys, positions=None):
    if index >= len(tokens):
        raise ChemQLError("Expected condition", *(error_position(positions, index) if positions else (None, 1)))#type:ignore

    if tokens[index].casefold() == "not":
        expression, next_index = parse_primary(tokens, index + 1, source, keys, positions)
        return (lambda item, fn=expression: not fn(item)), next_index

    if tokens[index] == "(":
        expression, index = parse_or(
            tokens,
            index + 1,
            source,
            keys,
            positions
        )

        if index >= len(tokens) or tokens[index] != ")":
            pos = positions[index][0] if positions and index < len(positions) else None
            raise ChemQLError(("Missing `)`" if NO_ANSI else "Missing \033[1m)\033[22m"), pos)

        return expression, index + 1

    return parse_condition(
        tokens,
        index,
        source,
        keys,
        positions
    )


def parse_and(tokens, index, source, keys, positions=None):
    left, index = parse_primary(
        tokens,
        index,
        source,
        keys,
        positions
    )

    while index < len(tokens) and tokens[index] == "and":
        right, index = parse_primary(
            tokens,
            index + 1,
            source,
            keys,
            positions
        )

        previous = left

        left = lambda item, a=previous, b=right: (
            a(item) and b(item)
        )

    return left, index


def parse_or(tokens, index, source, keys, positions=None):
    left, index = parse_and(
        tokens,
        index,
        source,
        keys,
        positions
    )

    while index < len(tokens) and tokens[index] == "or":
        right, index = parse_and(
            tokens,
            index + 1,
            source,
            keys,
            positions
        )

        previous = left

        left = lambda item, a=previous, b=right: (
            a(item) or b(item)
        )

    return left, index


def parse_query(tokens, source, keys, positions=None):
    if not tokens:
        raise ChemQLError("No conditions specified", *(error_position(positions, 0) if positions else (None, 1)))#type:ignore

    # Allow a query to operate on the entire source when it begins
    # with a query operation, e.g. `search molecules count`.
    if tokens[0] in queryOperations:
        return (lambda item: True), 0

    condition, index = parse_or(
        tokens,
        0,
        source,
        keys,
        positions
    )

    # Conditions end when a query operation begins.
    if index < len(tokens) and tokens[index] not in queryOperations:
        pos, length = error_position(positions, index) if positions else (None, 1)
        raise ChemQLError(
            (f"Unexpected `{tokens[index]}`" if NO_ANSI else f"Unexpected \033[1m{tokens[index]}\033[22m"), pos, length
        )

    return condition, index



SOURCES = {"elements": (ELEMENTS, elementKeys), "molecules": (MOLECULES, moleculeKeys), "reactions": (REACTIONS, reactionKeys)}


def get_source(source):
    return SOURCES.get(source)

current_source = None

REACTION_TEMPERATURE_TOLERANCE_K = 5.0
REACTION_PRESSURE_TOLERANCE = 0.05
reaction_state = {
    "temperature_k": None,
    "pressure_pa": None,
    "catalysts": [],
}

# Python variables persist for the whole session.
python_globals = {
    "__builtins__": __builtins__,
    "math": math,
    "error": None,
    "warnings": None,
    "_": None,
    "Spreadsheet": Spreadsheet,
    "Vector": Vector,
    "AreaChart": AreaChart,
    "AreaChartGUI": AreaChartGUI,
    "BarChart": BarChart,
    "BarChartGUI": BarChartGUI,
    "BoxPlot": BoxPlot,
    "BoxPlotGUI": BoxPlotGUI,
    "BoxStats": BoxStats,
    "CandlestickChart": CandlestickChart,
    "CandlestickChartGUI": CandlestickChartGUI,
    "HeatMap": HeatMap,
    "HeatMapGUI": HeatMapGUI,
    "Histogram": Histogram,
    "HistogramGUI": HistogramGUI,
    "LineChart": LineChart,
    "LineChartGUI": LineChartGUI,
    "PieChart": PieChart,
    "PieChartGUI": PieChartGUI,
    "ScatterPlot": ScatterPlot,
    "ScatterPlotGUI": ScatterPlotGUI,
    "describe": describe,
    "draw_bar_chart": draw_bar_chart,
    "draw_line_chart": draw_line_chart,
    "draw_area_chart": draw_area_chart,
    "draw_pie_chart": draw_pie_chart,
    "draw_scatter_plot": draw_scatter_plot,
    "draw_histogram": draw_histogram,
    "draw_box_plot": draw_box_plot,
    "draw_heat_map": draw_heat_map,
    "draw_candlestick_chart": draw_candlestick_chart,
    "show_bar_chart": show_bar_chart,
    "show_line_chart": show_line_chart,
    "show_area_chart": show_area_chart,
    "show_pie_chart": show_pie_chart,
    "show_scatter_plot": show_scatter_plot,
    "show_histogram": show_histogram,
    "show_box_plot": show_box_plot,
    "show_heat_map": show_heat_map,
    "show_candlestick_chart": show_candlestick_chart,
    "scatter3d": scatter3d,
    "line3d": line3d,
    "surface3d": surface3d,
    "bar3d": bar3d,
    "run_spreadsheet_gui": run_spreadsheet_gui,
}
STRUCTS = {}
RECORDS = {}
ENUMS = {}


# ---------------------------------------------------------------------------
# Quantities (5 mol), function values (fn{x -> x * 2}) and ${...} interpolation
# ---------------------------------------------------------------------------

_FUNCTION_NAME_PATTERN = re.compile(r"[A-Za-z_]\w*(?:::[A-Za-z_]\w*)*")
_LAMBDA_FRAMES = []  # parameter bindings of the lambdas that are running right now


def _chemql_is_variable(name):
    return name in CHEMQL_VARIABLES or name in python_globals


class ChemQLFunctionValue:
    """Base class for values created with fn{...}."""


class ChemQLLambda(ChemQLFunctionValue):
    """fn{x, y -> x + y}: a function whose body is a ChemQL expression.

    The body is evaluated each time the function is called, so it may use
    ChemQL calls, quantities, and other lambdas.  Variables of an enclosing
    lambda are captured when the lambda is created.
    """

    def __init__(self, parameters, body, namespace=None):
        self.parameters = tuple(parameters)
        self.body = body
        self.namespace = namespace
        captured = {}
        for frame in _LAMBDA_FRAMES:
            captured.update(frame)
        self.captured = {name: value for name, value in captured.items()
                         if re.search(r"(?<![\w.])" + re.escape(name) + r"(?!\w)", body)}

    def __call__(self, *arguments):
        global _CURRENT_NAMESPACE
        if len(arguments) != len(self.parameters):
            raise TypeError(f"{self!r} takes {len(self.parameters)} argument(s) but {len(arguments)} were given")
        bindings = dict(self.captured)
        bindings.update(zip(self.parameters, arguments))
        missing = object()
        previous_values = {name: python_globals.get(name, missing) for name in bindings}
        previous_namespace = _CURRENT_NAMESPACE
        saved_variables = CHEMQL_VARIABLES.copy()
        if self.namespace is not None:
            _CURRENT_NAMESPACE = self.namespace
        python_globals.update(bindings)
        CHEMQL_VARIABLES.update(bindings)
        _LAMBDA_FRAMES.append(bindings)
        try:
            return _evaluate_header_expression(self.body)
        finally:
            _LAMBDA_FRAMES.pop()
            _CURRENT_NAMESPACE = previous_namespace
            CHEMQL_VARIABLES.clear()
            CHEMQL_VARIABLES.update(saved_variables)
            for name, old_value in previous_values.items():
                if old_value is missing:
                    python_globals.pop(name, None)
                else:
                    python_globals[name] = old_value

    def __repr__(self):
        return "fn{" + ", ".join(self.parameters) + " -> " + self.body + "}"


class ChemQLFunctionRef(ChemQLFunctionValue):
    """fn{name}: a reference to a named ChemQL function or built-in."""

    def __init__(self, name):
        self.name = name

    def __call__(self, *arguments, **keywords):
        resolved = _resolve_package_qualified_name(self.name)
        if "::" not in resolved and _CURRENT_NAMESPACE is not None:
            local = f"{_CURRENT_NAMESPACE._chemql_name}::{resolved}"  # type: ignore
            if local in FUNCTIONS:
                resolved = local
        if resolved in FUNCTIONS:
            if not _namespace_function_is_callable(resolved):
                raise PermissionError(f"Function `{self.name}` is private")
            return _call_function_with_values(resolved, arguments, keywords)
        if "::" not in resolved and resolved in BUILTIN_FUNCTIONS:
            function, minimum, maximum = BUILTIN_FUNCTIONS[resolved]
            if resolved in _SANDBOX_BLOCKED_BUILTIN_FUNCTIONS:
                _sandbox_require(f"`{resolved}{{}}`")
            if len(arguments) < minimum or (maximum is not None and len(arguments) > maximum):
                raise TypeError(f"`{self.name}` cannot take {len(arguments)} argument(s)")
            return function(*arguments)
        target = python_globals.get(resolved)
        if "::" not in resolved and callable(target):
            return target(*arguments, **keywords)
        raise ChemQLError(f"Unknown function `{self.name}` in fn{{{self.name}}}")

    def __repr__(self):
        return "fn{" + self.name + "}"


def _protected_literal(text):
    """repr(text) with `::` split across adjacent literals so ChemQL's `::` -> `.` rewrite cannot alter it."""
    literal = repr(text)
    quote = literal[0]
    return literal.replace("::", quote + " " + quote + "::")


def _make_lambda(parameters, body):
    return ChemQLLambda(parameters, body, _CURRENT_NAMESPACE)


def _chemql_format_value(value, spec=""):
    return format(value, spec) if spec else str(value)


python_globals.update({
    "Quantity": Quantity,
    "Unit": Unit,
    "UnitError": UnitError,
    "known_units": known_units,
    "unit_dimension_name": unit_dimension_name,
    "all_known_unit_symbols": all_known_unit_symbols,
    "__chemql_q": _make_quantity,
    "__chemql_uncertain": UncertainValue,
    "__chemql_math": lambda text: _chemql_math(text),
    "__chemql_fn": _make_lambda,
    "__chemql_fnref": ChemQLFunctionRef,
    "__chemql_fmt": _chemql_format_value,
})


# --- sandbox mode ---------------------------------------------------------------
# `chemql --sandbox` applies a strict allow-list to untrusted code: only a small set of
# Python modules, no eval/exec/open, no dunder attributes, no shell or file built-ins,
# and no file/network standard-library modules.  The bundled stdlib is trusted.  This is
# defense in depth for running unfamiliar scripts, not a security boundary.

SANDBOX_ENABLED = False
_STDLIB_ROOT = Path(__file__).resolve().parent / "stdlib"
_SANDBOX_BLOCKED_BUILTIN_FUNCTIONS = {
    "read_text", "read_json", "read_csv", "read_lines", "print_image", "write_text", "write_json", "write_csv",
    "list_files", "file_exists", "run_spreadsheet_gui",
}


def _enable_sandbox():
    global SANDBOX_ENABLED
    SANDBOX_ENABLED = True


def _sandbox_trusted():
    namespace = _CURRENT_NAMESPACE
    return bool(namespace is not None and namespace.__dict__.get("_chemql_trusted"))


def _sandbox_require(feature):
    if SANDBOX_ENABLED and not _sandbox_trusted():
        raise PermissionError(f"Sandbox: {feature} is not allowed")


def _sandbox_check_tree(tree):
    if not SANDBOX_ENABLED or _sandbox_trusted():
        return
    problems = sandbox_violations(tree)
    if problems:
        raise PermissionError("Sandbox: " + "; ".join(problems))


python_globals["__chemql_sandboxed"] = lambda: SANDBOX_ENABLED


# --- assert / test blocks ----------------------------------------------------

_TEST_MODE = False
TEST_RESULTS = []
_ISOLATED_CONTAINERS = (
    "python_globals", "CHEMQL_VARIABLES", "FUNCTIONS", "DEFINITIONS", "STRUCTS", "RECORDS", "ENUMS",
    "NAMESPACES", "CHEMQL_PACKAGE_BINDINGS", "CHEMQL_EXPLICITLY_LOADED_PACKAGES", "CHEMQL_PACKAGE_SOURCE_LOADED",
    "MACROS", "reaction_state",
)


@contextlib.contextmanager
def _isolated_state():
    """Run code, then restore ChemQL's variables, functions and loaded packages."""
    snapshots = {}
    for name in _ISOLATED_CONTAINERS:
        container = globals().get(name)
        if isinstance(container, (dict, set, list)):
            snapshots[name] = (container, container.copy())
    algebra_state = _algebra.snapshot()
    try:
        yield
    finally:
        _algebra.restore(algebra_state)
        for container, saved in snapshots.values():
            if isinstance(container, dict):
                container.clear()
                container.update(saved)
            elif isinstance(container, set):
                container.clear()
                container.update(saved)
            else:
                container[:] = saved


def _unwrap_exception(exc):
    """The original error behind the `Line N:` wrappers that process_lines adds."""
    line_number = None
    while isinstance(exc, RuntimeError) and exc.__cause__ is not None and str(exc).startswith("Line "):
        match = re.match(r"Line (\d+):", str(exc))
        if match and line_number is None:
            line_number = int(match.group(1))
        exc = exc.__cause__
    return exc, line_number


def _values_close(a, b, tolerance=1e-9):
    if isinstance(a, Quantity) or isinstance(b, Quantity):
        if not (isinstance(a, Quantity) and isinstance(b, Quantity)) or a.unit.dims != b.unit.dims:
            return False
        return math.isclose(a.si(), b.si(), rel_tol=tolerance, abs_tol=1e-12)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(_values_close(x, y, tolerance) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_values_close(a[k], b[k], tolerance) for k in a)
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool):
        return math.isclose(a, b, rel_tol=tolerance, abs_tol=1e-12)
    return a == b


def _split_comparison(expression):
    """Split `a == b` at its top-level comparison operator; returns (left, operator, right) or None."""
    depth = 0
    quote = None
    i = 0
    while i < len(expression):
        ch = expression[i]
        if quote is not None:
            if ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif depth == 0:
            for operator_text in ("==", "!=", "<=", ">=", "<", ">"):
                if expression.startswith(operator_text, i):
                    return expression[:i].strip(), operator_text, expression[i + len(operator_text):].strip()
        i += 1
    return None


def _run_assertion(text):
    """Execute the part of an `assert` statement after the keyword."""
    text = text.strip()
    fails = re.fullmatch(r"fails\s+(.+)", text, re.IGNORECASE | re.DOTALL)
    if fails:
        try:
            result = process_inline(fails.group(1))
        except Exception:
            return
        # Unknown commands are reported as returned text rather than raised.
        if isinstance(result, str) and re.match(r"\s*Error:", strip_ansi(result)):
            return
        raise ChemQLAssertionError(f"Expected an error from: {fails.group(1).strip()}")
    close = re.fullmatch(r"close\s+(.+)", text, re.IGNORECASE | re.DOTALL)
    if close:
        arguments = _split_function_arguments(close.group(1))
        if len(arguments) not in (2, 3):
            raise SyntaxError("Use: assert close value, expected[, tolerance]")
        values = [evaluate_python(argument) for argument in arguments]
        tolerance = values[2] if len(values) == 3 else 1e-9
        if not _values_close(values[0], values[1], tolerance):
            raise ChemQLAssertionError(
                f"Values are not close: {values[0]!r} vs {values[1]!r} (tolerance {tolerance})")
        return
    arguments = _split_function_arguments(text)
    if not arguments or len(arguments) > 2:
        raise SyntaxError('Use: assert condition  or  assert condition, "message"')
    condition = arguments[0]
    if evaluate_python(condition):
        return
    message = str(evaluate_python(arguments[1])) if len(arguments) == 2 else f"Assertion failed: {condition.strip()}"
    comparison = _split_comparison(condition)
    if comparison and len(arguments) == 1:
        try:
            left, operator_text, right = comparison
            message += f"  (left: {evaluate_python(left)!r}, right: {evaluate_python(right)!r})"
        except Exception:
            pass
    raise ChemQLAssertionError(message)


def _run_test_block(name, body):
    """Run one `test` block in isolation and record the result."""
    started = time.perf_counter()
    status, message, line = "pass", "", None
    with _isolated_state():
        try:
            process_lines(body)
        except Exception as exc:
            inner, line = _unwrap_exception(exc)
            status = "fail" if isinstance(inner, ChemQLAssertionError) else "error"
            message = str(inner) if status == "fail" else f"{type(inner).__name__}: {inner}"
    TEST_RESULTS.append({
        "name": name, "status": status, "message": message, "line": line,
        "seconds": time.perf_counter() - started,
    })


def _find_top_level_arrow(text):
    depth = 0
    quote = None
    escaped = False
    for index, ch in enumerate(text):
        if quote is not None:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
            continue
        if ch in ("'", '"'):
            quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif depth == 0 and text.startswith("->", index):
            return index
    return -1


def _rewrite_function_literals(code):
    """Rewrite fn{x -> body} and fn{name} into function values."""
    if "fn{" not in code:
        return code
    out = []
    i = 0
    quote = None
    escaped = False
    n = len(code)
    while i < n:
        ch = code[i]
        if quote is not None:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            out.append(ch)
            i += 1
            continue
        if code.startswith("fn{", i) and (i == 0 or not re.match(r"[A-Za-z0-9_.:]", code[i - 1])):
            opening = i + 2
            end = find_matching(code, opening, "{", "}")
            inner = code[opening + 1:end]
            arrow = _find_top_level_arrow(inner)
            if arrow >= 0:
                parameters = [p.strip() for p in inner[:arrow].split(",") if p.strip()]
                body = inner[arrow + 2:].strip()
                for parameter in parameters:
                    if not parameter.isidentifier() or keyword.iskeyword(parameter):
                        raise SyntaxError(f"Invalid parameter `{parameter}` in fn{{...}}")
                if not body:
                    raise SyntaxError("fn{...} needs an expression after ->")
                piece = f"__chemql_fn({tuple(parameters)!r}, {_protected_literal(body)})"
            else:
                name = inner.strip()
                if not _FUNCTION_NAME_PATTERN.fullmatch(name):
                    raise SyntaxError("Write fn{name} for a function reference or fn{x -> expression} for a lambda")
                piece = f"__chemql_fnref({_protected_literal(name)})"
            i = end + 1
            # fn{x -> body}{args} calls the function value right where it is written.
            # Several argument groups chain, so curried functions read naturally:
            # fn{a -> fn{b -> a + b}}{1}{2}.
            while i < n and code[i] == "{" and not code.startswith("{{", i):
                call_end = find_matching(code, i, "{", "}")
                piece = f"({piece})({_rewrite_function_literals(code[i + 1:call_end])})"
                i = call_end + 1
            out.append(piece)
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _split_interpolation_spec(expression):
    """Split `x:.2f` into (`x`, `.2f`) when the colon is a top-level format separator."""
    depth = 0
    quote = None
    for index, ch in enumerate(expression):
        if quote is not None:
            if ch == quote:
                quote = None
            continue
        if ch in ("'", '"'):
            quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == ":" and depth == 0:
            if expression[index + 1:index + 2] == ":" or expression[index - 1:index] == ":":
                continue
            spec = expression[index + 1:]
            if re.fullmatch(r"[<>=^+\- #0-9,_.a-zA-Z%]*", spec):
                return expression[:index], spec
    return expression, ""


def _escaped_literal(quote, text):
    """A string literal for `text` in which a literal `${` is split so it is not interpolated twice."""
    return quote + text.replace("${", "$" + quote + " " + quote + "{") + quote


def _interpolate_literal(quote, body):
    if "${" not in body:
        return quote + body + quote
    pieces = []
    literal = []
    i = 0
    n = len(body)
    while i < n:
        if body.startswith("$${", i):
            literal.append("${")
            i += 3
            continue
        if body.startswith("${", i):
            depth, j, inner_quote = 1, i + 2, None
            while j < n and depth:
                c = body[j]
                if inner_quote is not None:
                    if c == inner_quote:
                        inner_quote = None
                elif c in ("'", '"'):
                    inner_quote = c
                elif c == "{":
                    depth += 1
                elif c == "}":
                    depth -= 1
                j += 1
            if depth:
                raise SyntaxError("Missing `}` in ${...} inside a string")
            expression, spec = _split_interpolation_spec(body[i + 2:j - 1])
            expression = _rewrite_inline_math(expression.strip())
            if literal:
                pieces.append(_escaped_literal(quote, "".join(literal)))
                literal = []
            if not expression.strip():
                raise SyntaxError("Empty ${} inside a string")
            pieces.append(f"__chemql_fmt({expression.strip()}" + (f", {spec!r})" if spec else ")"))
            i = j
            continue
        literal.append(body[i])
        i += 1
    if literal:
        pieces.append(_escaped_literal(quote, "".join(literal)))
    return "(" + " + ".join(pieces or [quote + quote]) + ")"


class MathText(str):
    """A symbolic result of $...$ (x^2 + 1, a matrix, a piecewise value ...), kept as text."""

    def __repr__(self):
        return str(self)


def _chemql_math(text):
    """Evaluate the maths inside $...$ with the algebra engine and return a Python value.

    Numbers come back as int / float / complex (so 3/4 is 0.75 and can be used in any
    calculation); anything that still has variables, and matrices, come back as MathText.
    Variables are shared with the `algebra` command, so `algebra let a = 2` then `$a^2$` is 4.
    """
    try:
        value = _algebra.run_value(text)
    except _algebra.AlgebraError as error:
        raise ChemQLError(str(error)) from None
    return _math_to_python(value)


def _math_to_python(value):
    engine, helper = _algebra.engine, _algebra.helper
    if value is None or isinstance(value, (bool, int, float, complex)):
        return value
    if isinstance(value, (helper.Expression, helper.Quotient)):
        if not engine._free_names(value):
            number = value.evaluate()
            if isinstance(number, complex) and number.imag != 0:
                return number
            number = number.real if isinstance(number, complex) else number
            number = float(number)
            return int(number) if number.is_integer() and abs(number) < 1e15 else number
        return MathText(str(value))
    if isinstance(value, helper.Matrix):
        return [[(int(v) if float(v).is_integer() else float(v)) for v in row] for row in value.matrix]
    if isinstance(value, (engine.SymbolicMatrix, engine.IdentityMatrix)):
        return MathText(engine._show_matrix(value))
    return MathText(engine._format_result(value))


def _rewrite_inline_math(code):
    """Turn each $...$ outside strings and comments into a call that evaluates the maths.

    `let v = $\\frac{3}{4}$` becomes `let v = __chemql_math("\\\\frac{3}{4}")`. `${...}` is
    string interpolation and is left alone, as is anything inside quotes.
    """
    if "$" not in code:
        return code
    out, i, n = [], 0, len(code)
    while i < n:
        ch = code[i]
        if ch in ("'", '"'):
            if code.startswith(ch * 3, i):
                close = code.find(ch * 3, i + 3)
                close = n if close < 0 else close + 3
            else:
                close, escaped = i + 1, False
                while close < n:
                    c = code[close]
                    if escaped:
                        escaped = False
                    elif c == "\\":
                        escaped = True
                    elif c == ch:
                        break
                    close += 1
                close = min(close + 1, n)
            out.append(code[i:close])
            i = close
            continue
        if ch == "#":
            end = code.find("\n", i)
            end = n if end < 0 else end
            out.append(code[i:end])
            i = end
            continue
        if ch == "$" and not code.startswith("${", i):
            delimiter = "$$" if code.startswith("$$", i) else "$"
            close = code.find(delimiter, i + len(delimiter))
            if close > 0:
                inner = code[i + len(delimiter):close].strip()
                out.append(f"__chemql_math({inner!r})")
                i = close + len(delimiter)
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def _rewrite_string_interpolation(code):
    """Rewrite "pH = ${chem::ph{h}}" into string concatenation."""
    if "${" not in code:
        return code
    out = []
    i = 0
    n = len(code)
    while i < n:
        ch = code[i]
        if ch in ("'", '"'):
            if code.startswith(ch * 3, i):
                close = code.find(ch * 3, i + 3)
                close = n if close < 0 else close + 3
                out.append(code[i:close])
                i = close
                continue
            j, escaped = i + 1, False
            while j < n:
                c = code[j]
                if escaped:
                    escaped = False
                elif c == "\\":
                    escaped = True
                elif c == ch:
                    break
                j += 1
            else:
                out.append(code[i:])
                break
            out.append(_interpolate_literal(ch, code[i + 1:j]))
            i = j + 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _as_quantity(value):
    if isinstance(value, Quantity):
        return value
    if isinstance(value, str):
        converted = parse_quantity(value)
        if isinstance(converted, Quantity):
            return converted
    raise UnitError(f"Expected a quantity such as 5 mol, got {value!r}")


def _builtin_to(value, unit):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return _make_quantity(value, unit)
    return _as_quantity(value).to(unit)


def _builtin_magnitude(value, unit=None):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    quantity_value = _as_quantity(value)
    return quantity_value.value if unit is None else quantity_value.value_in(unit)


def _builtin_unit_of(value):
    return str(_as_quantity(value).unit)


def _builtin_dimension(value):
    return _as_quantity(value).dimension


class ChemQLSignal(Exception):
    """A user-raised, recoverable ChemQL error."""
    def __init__(self, error_type):
        self.error_type = str(error_type)
        super().__init__(self.error_type)

CHEMQL_VARIABLES = set()

class ChemQLNamespace:
    """A namespace exposing only explicitly public members as attributes."""
    def __init__(self, name, parent=None):
        self.__dict__["_chemql_name"] = name
        self.__dict__["_chemql_parent"] = parent
        self.__dict__["_chemql_public"] = set()
        self.__dict__["_chemql_private"] = {}

    def _set_member(self, name, value, public=False):
        # Redefining a public member as private must revoke the old public binding.
        self.__dict__.pop(name, None)
        self.__dict__["_chemql_public"].discard(name)
        self.__dict__["_chemql_private"].pop(name, None)
        if public:
            self.__dict__[name] = value
            self.__dict__["_chemql_public"].add(name)
        else:
            self.__dict__["_chemql_private"][name] = value
            # Private names are available to code executing in the namespace,
            # but are deliberately not exposed through namespace.member.
    # Tells Pylance that any dynamic attribute access returns Any
    def __getattr__(self, name: str) -> Any:
        try:
            return self.__dict__[name]
        except KeyError:
            raise AttributeError(
                (
                    f"Attribute `{name}` is set to private in `{self.__dict__["_chemql_name"]}`"
                    if name in self.__dict__["_chemql_private"] else
                    f"`{self.__dict__["_chemql_name"]}` has no attribute `{name}`"
                ) if NO_ANSI else 
                (
                    f"Attribute \033[1m{name}\033[22m is set to private in \033[1m{self.__dict__["_chemql_name"]}\033[22m"
                    if name in self.__dict__["_chemql_private"] else
                    f"\033[1m{self.__dict__["_chemql_name"]}\033[22m has no attribute \033[1m{name}\033[22m"
                )
            )

NAMESPACES = {}
_CURRENT_NAMESPACE = None
_CURRENT_VISIBILITY = "private"

def _chemql_value(expression):
    """Resolve a native ChemQL variable, otherwise evaluate a query expression."""
    expression = expression.strip()
    if re.fullmatch(_DEFINITION_NAME, expression) and expression in CHEMQL_VARIABLES:
        return python_globals[expression]
    return execute_query_block(expression)


def find_matching(text, start, opening, closing):
    """Find the matching closing delimiter, allowing nested delimiters."""
    depth = 1
    i = start + len(opening)
    quote = None
    escaped = False

    while i < len(text):
        char = text[i]

        if quote is not None:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = None
            i += 1
            continue

        if char in ("'", '"'):
            quote = char
            i += 1
            continue

        if text.startswith(opening, i):
            depth += 1
            i += len(opening)
            continue

        if text.startswith(closing, i):
            depth -= 1
            if depth == 0:
                return i
            i += len(closing)
            continue

        i += 1

    raise SyntaxError((f"Missing `{closing}`" if NO_ANSI else f"Missing \033[1m{closing}\033[22m"))


def interpolate_query(text):
    """Evaluate [Python] expressions inside a query."""
    result = []
    i = 0
    quote = None
    escaped = False

    while i < len(text):
        if quote is not None:
            char = text[i]
            result.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = None
            i += 1
            continue

        if text[i] in ("'", '"'):
            quote = text[i]
            result.append(text[i])
            i += 1
            continue

        if text[i] == "[":
            end = find_matching(text, i, "[", "]")
            code = text[i + 1:end]
            value = evaluate_python(code)

            if isinstance(value, str):
                result.append(shlex.quote(value))
            elif value is None:
                result.append("None")
            else:
                result.append(shlex.quote(str(value)))

            i = end + 1
            continue

        result.append(text[i])
        i += 1

    return "".join(result)

def interpolate_python_queries(code):
    rewritten = []
    query_values = {}
    query_index = 0
    i = 0

    while i < len(code):
        if code.startswith("{{", i):
            end = find_matching(code, i, "{{", "}}")
            query = code[i + 2:end].strip()

            value = _chemql_value(query)

            name = f"__chemql_query_{query_index}"
            query_index += 1

            query_values[name] = value
            rewritten.append(name)

            i = end + 2
            continue

        rewritten.append(code[i])
        i += 1

    python_globals.update(query_values)
    return "".join(rewritten)

def _space_query_operators(text):
    """Separate comparison operators and parentheses outside quoted strings."""
    out, quote, escaped = [], None, False
    i = 0
    while i < len(text):
        ch = text[i]
        if quote:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            out.append(ch)
            i += 1
            continue
                # Preserve the compound operator "like!" as a single token.
        if text[i:i + 5].casefold() == "like!":
            before_ok = (
                i == 0 or not (
                    text[i - 1].isalnum() or text[i - 1] == "_"
                )
            )
            end = i + 5
            after_ok = (
                end == len(text) or not (
                    text[end].isalnum() or text[end] == "_"
                )
            )

            if before_ok and after_ok:
                out.extend((" ", text[i:end], " "))
                i = end
                continue
        if ch in "()":
            out.extend((" ", ch, " "))
            i += 1
            continue
        if ch in "<>!=" and i + 1 < len(text) and text[i + 1] == "=":
            out.extend((" ", ch + "=", " "))
            i += 2
            continue
        if ch in "<>!=":
            out.extend((" ", ch, " "))
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _split_set_operations(text):
    """Split top-level union/intersection outside quotes and parentheses, left-to-right."""
    parts, ops, start, depth = [], [], 0, 0
    quote, escaped = None, False
    words = re.finditer(r"\b(union|intersection)\b", text, re.IGNORECASE)
    for match in words:
        i = match.start()
        quote = None
        escaped = False
        depth = 0
        j = 0
        while j < i:
            ch = text[j]
            if quote:
                if escaped: escaped = False
                elif ch == "\\": escaped = True
                elif ch == quote: quote = None
            elif ch in ("'", '"'): quote = ch
            elif ch == "(": depth += 1
            elif ch == ")": depth -= 1
            j += 1
        if quote is None and depth == 0:
            parts.append(text[start:i].strip())
            ops.append(match.group(1).casefold())
            start = match.end()
    if not ops:
        return None
    parts.append(text[start:].strip())
    if any(not part for part in parts):
        raise ChemQLError("Missing query around union/intersection")
    return parts, ops


def _as_result_list(result):
    if result is None or result == "No matching item":
        return []
    return result if isinstance(result, list) else [result]


def _execute_query_language_text(text):
    """Execute query-language text without REPL command dispatch."""
    text = text.strip()
    text = _expand_function_calls(text)
    set_expression = _split_set_operations(text)
    if set_expression:
        parts, ops = set_expression
        result = _as_result_list(_execute_query_language_text(parts[0]))
        for operator, part in zip(ops, parts[1:]):
            right = _as_result_list(_execute_query_language_text(part))
            def identity(item):
                if hasattr(item, "id"): return ("id", getattr(item, "id"))
                if hasattr(item, "number"): return ("number", getattr(item, "number"))
                if hasattr(item, "cid") and getattr(item, "cid") is not None: return ("cid", getattr(item, "cid"))
                return (type(item).__name__, repr(item))
            right_map = {identity(item): item for item in right}
            if operator == "union":
                seen = {identity(item) for item in result}
                result.extend(item for item in right if identity(item) not in seen and not seen.add(identity(item)))
            else:
                result = [item for item in result if identity(item) in right_map]
        return result

    text = interpolate_query(text)
    # Keep formula-group parentheses intact for chemistry command arguments
    # such as Al(OH)3; ordinary queries still need parentheses tokenized apart.
    if not re.match(r"^(?:predict|react)\b", text, re.IGNORECASE):
        text = _space_query_operators(text)
    positions = token_positions(text)

    try:
        arguments = shlex.split(text)
    except ValueError as e:
        raise ChemQLError(f"Query syntax error: {e}")

    try:
        return execute(arguments, text, positions)
    except ChemQLError as e:
        if e.position is None:
            raise
        raise


def execute_query_text(text):
    """Execute one complete ChemQL REPL line and return its result."""
    return process_inline(text)


def execute_query(query: str) -> str | Molecule | Element | Reaction | list | None | Unknown:
    """Execute a Chemql query through the public programmatic API."""
    result = _execute_query_language_text(query)

    if isinstance(result, (str, Molecule, Element, Reaction, Unknown)):
        return result

    # Keep the public API total for result types that have not yet been
    # given a dedicated return type (for example lists, ReturnTable, and
    # integer counts).
    return Unknown(result)


def execute_query_block(text):
    # Hybrid code needs the raw query result, so it intentionally bypasses
    # the public Unknown wrapper.
    return _execute_query_language_text(text)


def _run_python_in_active_namespace(compiled, mode):
    """Run compiled Python with the active ChemQL namespace's members visible.

    Namespace members are temporarily overlaid on the shared Python globals so
    private helpers (for example ``_gui_add_button``) resolve inside functions
    belonging to their package, without permanently leaking those names into the
    caller's Python/ChemQL global scope.
    """
    namespace = _CURRENT_NAMESPACE
    if namespace is None:
        if mode == "eval":
            return eval(compiled, python_globals)
        exec(compiled, python_globals)
        return None

    members = {}
    members.update(namespace._chemql_private) # type: ignore
    for member_name in namespace._chemql_public: # type: ignore
        if member_name in namespace.__dict__:
            members[member_name] = namespace.__dict__[member_name]

    missing = object()
    previous = {name: python_globals.get(name, missing) for name in members}
    python_globals.update(members)
    try:
        if mode == "eval":
            return eval(compiled, python_globals)
        exec(compiled, python_globals)
        return None
    finally:
        for name, old_value in previous.items():
            if old_value is missing:
                python_globals.pop(name, None)
            else:
                python_globals[name] = old_value


class _ChemQLStringAddition(ast.NodeTransformer):
    """Make mixed string concatenation readable in ChemQL expressions."""
    @staticmethod
    def _is_string_expression(node):
        if isinstance(node, ast.Constant):
            return isinstance(node.value, str)
        if isinstance(node, ast.JoinedStr):
            return True
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "str"
        ):
            return True
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            return (
                _ChemQLStringAddition._is_string_expression(node.left)
                or _ChemQLStringAddition._is_string_expression(node.right)
            )
        return False

    def visit_BinOp(self, node):
        self.generic_visit(node)
        if isinstance(node.op, ast.Add) and (
            self._is_string_expression(node.left)
            or self._is_string_expression(node.right)
        ):
            node.left = ast.Call(func=ast.Name(id="str", ctx=ast.Load()), args=[node.left], keywords=[])
            node.right = ast.Call(func=ast.Name(id="str", ctx=ast.Load()), args=[node.right], keywords=[])
        return node


def _normalize_constructor_arguments(source):
    """Allow positional constructor arguments after keyword arguments."""
    arguments = _split_function_arguments(source)
    positional, keywords = [], []
    for argument in arguments:
        if not argument:
            continue
        if re.match(r"^[A-Za-z_]\w*\s*=(?!=)", argument):
            keywords.append(argument)
        else:
            positional.append(argument)
    return ", ".join(positional + keywords)


def evaluate_python(code):
    """Evaluate Python, with {{ query }} expressions available inside it.

    If the Python is an expression, its value is returned.
    Otherwise it is executed and None is returned.
    """
    code = _rewrite_inline_math(code.strip())
    # "text"name.attr  ->  "text" + str(name.attr). Whole string literals are
    # consumed first so quote pairs are never matched from their middle (which
    # used to corrupt dictionaries such as {"a.b": 1, "a.c": 2}).
    # A plain name works the same way: "Hello "name  ->  "Hello " + str(name).
    # Keywords (`in`, `if`, `and` ...) and names that start a call are left alone.
    code = re.sub(
        r'(#[^\n]*)'
        r'|("(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\')'
        r'((?:this|[A-Za-z_]\w*)(?:\.[A-Za-z_]\w*)+'
        r'|(?!(?:%s)\b)[A-Za-z_]\w*(?![\w{(\[.:]))?' % "|".join(sorted(keyword.kwlist)),
        lambda match: (
            match.group(1) if match.group(1) is not None else
            match.group(2) + " + str(" + match.group(3) + ")"
            if match.group(3) else match.group(2)
        ),
        code,
    )
    code = _rewrite_string_interpolation(code)
    code = _rewrite_function_literals(code)
    code = rewrite_quantities(code, _chemql_is_variable)
    query_values = {}
    rewritten = []
    i = 0
    query_index = 0

    while i < len(code):
        if code.startswith("{{", i):
            end = find_matching(code, i, "{{", "}}")
            query = code[i + 2:end].strip()
            query = _expand_function_calls(query)
            value = _chemql_value(query)

            name = f"__chemql_query_{query_index}"
            query_index += 1
            query_values[name] = value
            rewritten.append(name)
            i = end + 2
            continue

        rewritten.append(code[i])
        i += 1

    rewritten = "".join(rewritten)
    for type_name in (*STRUCTS.keys(), *RECORDS.keys()):
        rewritten = re.sub(
            r"\b" + re.escape(type_name) + r"\s*\{([^{}]*)\}",
            lambda m, n=type_name: n + "(" + _normalize_constructor_arguments(m.group(1)) + ")",
            rewritten,
        )
    rewritten = _expand_function_calls(rewritten)
    # ChemQL uses :: for namespace qualification; Python uses attribute dots.
    rewritten = re.sub(r"\b([A-Za-z_]\w*(?:::[A-Za-z_]\w*)+)",
                       lambda m: m.group(1).replace("::", "."), rewritten)

    python_globals.update(query_values)

    try:
        tree = ast.parse(rewritten, mode="eval")
        tree = _ChemQLStringAddition().visit(tree)
        ast.fix_missing_locations(tree)
        _sandbox_check_tree(tree)
    except SyntaxError:
        module = ast.parse(rewritten, mode="exec")
        module = _ChemQLStringAddition().visit(module)
        ast.fix_missing_locations(module)
        _sandbox_check_tree(module)

        for node in ast.walk(module):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                if node.id.isidentifier() and not node.id.startswith("__chemql_"):
                    CHEMQL_VARIABLES.add(node.id)

        return _run_python_in_active_namespace(
            compile(module, "<embedded-python>", "exec"), "exec"
        )

    result = _run_python_in_active_namespace(
        compile(tree, "<embedded-python>", "eval"), "eval"
    )

    python_globals["_"] = result
    return result


def _mask_chemql_calls(code):
    """Replace ChemQL calls such as `ns::name{...}` with a plain identifier.

    Block headers are checked with Python's parser, which cannot read
    `name{...}`. Quoted text is left untouched.
    """
    out = []
    i = 0
    quote = None
    escaped = False
    while i < len(code):
        ch = code[i]
        if quote is not None:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            out.append(ch)
            i += 1
            continue
        if (ch.isalpha() or ch == "_") and (i == 0 or not re.match(r"[A-Za-z0-9_:]", code[i - 1])):
            word = re.match(r"[A-Za-z0-9_]+", code[i:]).group(0)
            call = re.match(r"[A-Za-z_]\w*(?:(?:::|\.)[A-Za-z_]\w*)*\{", code[i:])
            if call and not keyword.iskeyword(word):
                opening = i + call.end() - 1
                try:
                    end = find_matching(code, opening, "{", "}")
                except Exception:
                    end = None
                if end is not None and end > opening:
                    out.append("__chemql_call")
                    i = end + 1
                    continue
            out.append(word)
            i += len(word)
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def is_python_block_header(text):
    """Recognize [for ...], [if ...], etc. without requiring a colon."""
    text = text.strip()

    if not (text.startswith("[") and text.endswith("]")):
        return False

    code = text[1:-1].strip()

    # Function placeholders such as \1 are substituted only when the function
    # is called. Replace them with harmless identifiers for block detection so
    # they cannot make a real `if`/`for`/`while` header look like an expression.
    code = re.sub(r"\\\d+", "__chemql_arg", code)

    # Replace {{...}} queries with valid Python variable names.
    while "{{" in code:
        start = code.index("{{")
        end = find_matching(code, start, "{{", "}}")
        code = code[:start] + "__chemql_query_placeholder" + code[end + 2:]

    # Quantities (5 mol), fn{...}, ${...} and name{...} calls are not Python;
    # rewrite or mask them so the header can be checked with Python's parser.
    code = _rewrite_inline_math(code)
    code = _rewrite_string_interpolation(code)
    code = _rewrite_function_literals(code)
    code = rewrite_quantities(code, _chemql_is_variable)
    code = _mask_chemql_calls(code)

    try:
        tree = ast.parse(code + ":\n    pass", mode="exec")
    except SyntaxError:
        return False

    return bool(tree.body) and isinstance(
        tree.body[0],
        (
            ast.For,
            ast.While,
            ast.If,
            ast.With,
            ast.Try,
            ast.FunctionDef,
            ast.AsyncFunctionDef,
            ast.ClassDef,
        )
    )


def find_endblock(lines, start):
    """Find the matching terminator, including headers with \\N placeholders."""
    depth = 1
    for i in range(start, len(lines)):
        stripped = lines[i].strip().casefold()

        # Typed terminators and the normalized generic terminator close the
        # current block. Older source forms may still contain typed closers.
        if stripped in {"[endblock]", "endfor", "endwhile", "endif", "[endfor]", "[endwhile]", "[endif]"}:
            depth -= 1
            if depth == 0:
                return i
            continue

        if stripped in {"[else]"} or stripped.startswith("[elif "):
            continue

        # Detect structural headers by keyword, not by parsing their complete
        # expression. At this stage \\1 may still be unresolved or may
        # expand to a ChemQL struct representation that is not Python syntax.
        if re.match(r"^\[\s*(?:if|for|while)\b", stripped):
            depth += 1
    raise SyntaxError(("Missing block terminator (`endblock`, `endfor`, `endwhile`, or `endif`)" if NO_ANSI else "Missing block terminator (\033[1mendblock\033[22m, \033[1mendfor\033[22m, \033[1mendwhile\033[22m, or \033[1mendif\033[22m)"))


def remove_comments(line):
    in_quote = None
    escaped = False

    for i in range(len(line) - 1):
        char = line[i]

        if escaped:
            escaped = False
            continue

        if char == "\\" and in_quote:
            escaped = True
            continue

        if char in ('"', "'"):
            if in_quote is None:
                in_quote = char
            elif in_quote == char:
                in_quote = None
            continue

        if line[i:i + 2] == "//" and in_quote is None:
            return line[:i].rstrip()

    return line


class ChemQLBreak(Exception):
    pass
class ChemQLContinue(Exception):
    pass


def _evaluate_header_expression(code):
    """Evaluate a block-header expression, expanding ChemQL calls and queries.

    The REPL's `_` (last result) is not changed by the header.
    """
    missing = object()
    previous = python_globals.get("_", missing)
    try:
        return evaluate_python(code)
    finally:
        if previous is missing:
            python_globals.pop("_", None)
        else:
            python_globals["_"] = previous


def execute_for_block(header, body):
    code = header[1:-1].strip()

    split = re.fullmatch(r"for\s+(.+?)\s+in\s+(.+)", code, re.DOTALL)
    if split is None:
        raise SyntaxError(("Expected a `for` block" if NO_ANSI else "Expected a \033[1mfor\033[22m block"))
    target_code, iterable_code = split.groups()

    tree = ast.parse("for " + target_code + " in __chemql_for_iterable:\n    pass", mode="exec")
    node = tree.body[0]

    if not isinstance(node, ast.For):
        raise SyntaxError(("Expected a `for` block" if NO_ANSI else "Expected a \033[1mfor\033[22m block"))

    iterable = _evaluate_header_expression(iterable_code)

    if not hasattr(iterable, "__iter__"):
        iterable = (iterable,)

    for value in iterable:
        temp_name = "__chemql_for_value"
        python_globals[temp_name] = value

        assignment = ast.Assign(
            targets=[node.target],
            value=ast.Name(
                id=temp_name,
                ctx=ast.Load()
            )
        )

        module = ast.Module(
            body=[assignment],
            type_ignores=[]
        )

        ast.fix_missing_locations(module)

        exec(
            compile(
                module,
                "<embedded-python>",
                "exec"
            ),
            python_globals
        )

        try:
            process_lines(body)

        except ChemQLContinue:
            continue

        except ChemQLBreak:
            break


def execute_while_block(header, body):
    code = header[1:-1].strip()

    split = re.fullmatch(r"while\s+(.+)", code, re.DOTALL)
    if split is None:
        raise SyntaxError(("Expected a `while` block" if NO_ANSI else "Expected a \033[1mwhile\033[22m block"))
    condition_code = split.group(1)

    while _evaluate_header_expression(condition_code):
        try:
            process_lines(body)

        except ChemQLContinue:
            continue

        except ChemQLBreak:
            break


def execute_if_block(header, body):
    """
    Execute an if/elif/else chain.

    The body contains the entire block, including any
    [elif ...] and [else] clauses.
    """

    sections = []

    current_header = header
    current_body = []

    depth = 0

    for line in body:
        stripped = line.strip()

        if is_python_block_header(stripped):
            depth += 1

        elif stripped == "[endblock]":
            depth -= 1

        # Only recognize elif/else belonging to THIS if.
        if depth == 0 and (
            stripped.startswith("[elif ")
            or stripped == "[else]"
        ):
            sections.append(
                (current_header, current_body)
            )

            current_header = stripped
            current_body = []

        else:
            current_body.append(line)

    sections.append(
        (current_header, current_body)
    )

    for section_header, section_body in sections:
        code = _expand_definitions(section_header[1:-1].strip())

        if code.startswith("if "):
            condition = code[3:].strip()

        elif code.startswith("elif "):
            condition = code[5:].strip()

        elif code == "else":
            process_lines(section_body)
            return

        else:
            raise SyntaxError(
                (f"Invalid conditional `{code}`" if NO_ANSI else f"Invalid conditional \033[1m{code}\033[22m")
            )

        if evaluate_python(condition):
            process_lines(section_body)
            return

def split_commands(text):
    """Split top-level semicolons, respecting quotes and nested syntax."""
    commands = []
    start = 0
    i = 0
    square = 0
    curly = 0
    quote = None
    escaped = False
    backtick = False

    while i < len(text):
        char = text[i]

        if backtick:
            if char == "`" and not escaped:
                backtick = False
            if char == "\\" and not escaped:
                escaped = True
            else:
                escaped = False
            i += 1
            continue

        if quote is not None:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = None
            i += 1
            continue

        if char in ("'", '"'):
            quote = char
        elif char == "`":
            backtick = True
        elif text.startswith("{{", i):
            curly += 1
            i += 2
            continue
        elif text.startswith("}}", i) and curly:
            curly -= 1
            i += 2
            continue
        elif char == "[":
            square += 1
        elif char == "]" and square:
            square -= 1
        elif char == ";" and square == 0 and curly == 0:
            commands.append(text[start:i])
            start = i + 1

        i += 1

    commands.append(text[start:])
    return commands


def _record_execution(query, result, success):
    EXECUTION_HISTORY.append({
        "query": str(query),
        "result": str(result) if result is not None else "",
        "success": bool(success),
    })


def _dump_history(command):
    """Implement: dump [all|good|bad] [queries|results] FILE."""
    try:
        parts = shlex.split(command)
    except ValueError as exc:
        raise ChemQLError(f"Invalid dump command: {exc}") from exc

    if len(parts) == 2:
        category, mode, filename = "all", "both", parts[1]
    elif len(parts) == 4:
        _, category, mode, filename = parts
        if category not in {"all", "good", "bad"} or mode not in {
            "queries", "results"
        }:
            raise ChemQLError(
                "Usage: dump [all|good|bad] [queries|results] FILE"
            )
    elif len(parts) == 3 and parts[1] in {"all", "good", "bad"}:
        _, category, filename = parts
        mode = "both"
    else:
        raise ChemQLError(
            "Usage: dump [all|good|bad] [queries|results] FILE"
        )

    records = EXECUTION_HISTORY

    if category == "good":
        records = [r for r in records if r.get("success") is True]
    elif category == "bad":
        records = [r for r in records if r.get("success") is False]

    if mode == "queries":
        lines = [str(r["query"]) for r in records]
        content = "\n".join(lines)
    elif mode == "results":
        lines = [str(r["result"]) for r in records]
        content = "\n".join(lines)
    else:
        content = "\n\n".join(
            f"QUERY:\n{r['query']}\nRESULT:\n{r['result']}"
            for r in records
        )

    content = strip_ansi(content)
    if content:
        content += "\n"

    Path(filename).write_text(content, encoding="utf-8")
    return f"Dumped {len(records)} execution record(s) to {filename}"


def strip_ansi(text):
    """Remove common ANSI CSI, OSC, and single-character escape sequences."""
    text = re.sub(r"\x1B\][^\x07]*(?:\x07|\x1B\\)", "", str(text))
    return re.sub(r"\x1B(?:\[[0-?]*[ -/]*[@-~]|[@-_])", "", text)


_ALGEBRA_USAGE = (
    "Usage: algebra <maths>      e.g.  algebra diff x: x^3   |   algebra solve x^2 - 4 = 0\n"
    "See `help{algebra}` for everything the algebra command accepts."
)


def _algebra_name_is_taken(text):
    """True when `sym`/`algebra` is a ChemQL variable or function being used as one."""
    text = text.strip()
    word = re.match(r"\w+", text).group(0)
    if word not in CHEMQL_VARIABLES and word not in FUNCTIONS:
        return False
    rest = text[len(word):].lstrip()
    # `sym + 1`, `sym[0]`, `sym = 2` are expressions on the variable, `sym diff x: x` is the command.
    return not rest or rest[0] in "+-*/%=<>!&|^,.([{)]}:"


def _run_algebra_command(source):
    """Run text of the `algebra` command and return what it prints."""
    if not source:
        return _ALGEBRA_USAGE
    try:
        return _algebra.run(source)
    except _algebra.AlgebraError as exc:
        raise ChemQLError(str(exc)) from exc


def _algebra_plot_guard():
    _sandbox_require("`algebra plot`")


_algebra.set_plot_guard(_algebra_plot_guard)


def process_inline(text):
    """Process one complete line of the chemql language."""
    stripped = text.strip()

    if not stripped:
        return

    # A standalone quoted string is a Python literal, not a ChemQL command.
    # Check only complete literals so quotes inside queries remain untouched.
    if "${" not in stripped:
        try:
            literal_value = ast.literal_eval(stripped)
        except (SyntaxError, ValueError, TypeError):
            pass
        else:
            if isinstance(literal_value, str):
                return literal_value

    # `algebra ...` / `sym ...` hand the rest of the line to the symbolic engine untouched,
    # so LaTeX such as \\frac{x}{y} is not mistaken for ChemQL calls.
    algebra_source = _algebra.match_command(stripped)
    if algebra_source is not None and not _algebra_name_is_taken(stripped):
        if "@" in algebra_source:
            algebra_source = _expand_inline_macros(algebra_source)
        return _run_algebra_command(algebra_source)

    # `let v = @someMacro{$\\frac{3}{4}$}` runs the macro and keeps the value of its last line.
    macro_let = re.fullmatch(r"let\s+([A-Za-z_]\w*)\s*=\s*(@[A-Za-z_]\w*\s*\{.*\})", stripped, re.DOTALL)
    if macro_let:
        found = _find_macro_call(macro_let.group(2))
        if found and found[0] == 0 and found[1] == len(macro_let.group(2)):
            _, _, macro_name, argument_text = found
            lines = [line for line in _macro_body_lines(macro_name, _split_function_arguments(argument_text))
                     if line.strip()]
            if not lines:
                raise ChemQLError(f"@{macro_name} is empty")
            if len(lines) > 1:
                process_lines(lines[:-1])
            value = process_inline(lines[-1])
            temporary = "__chemql_macro_value"
            python_globals[temporary] = value
            try:
                return process_inline(f"let {macro_let.group(1)} = {temporary}")
            finally:
                python_globals.pop(temporary, None)

    # $...$ is inline maths: it evaluates through the algebra engine.
    if "$" in stripped:
        stripped = _rewrite_inline_math(stripped)

    # fn{x -> ...} values and ${...} string interpolation are expressions.
    if "fn{" in stripped or "${" in stripped:
        stripped = _rewrite_function_literals(_rewrite_string_interpolation(stripped))

    # Native dynamically typed variables: `let name = expression`.
    let_match = re.fullmatch(r"let\s+((?:[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)(?:::[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)?)\s*=\s*(.+)", stripped, re.DOTALL)
    if let_match:
        name, expression = let_match.groups()
        value = evaluate_python(expression)
        if _CURRENT_NAMESPACE is not None and "." not in name:
            qualified = _CURRENT_NAMESPACE._chemql_name + "::" + name # type: ignore
            _CURRENT_NAMESPACE._set_member(name, value, _CURRENT_VISIBILITY == "public")
            # Keep a compatibility alias, but do not overwrite a same-named
            # variable in the caller's global scope. Namespace-qualified access
            # resolves through the namespace object, not this alias.
            python_globals[qualified.replace("::", "__")] = value
        elif "::" in name:
            evaluate_python(name + " = (" + expression + ")")
        elif "." in name:
            evaluate_python(name + " = (" + expression + ")")
        else:
            python_globals[name] = value
            CHEMQL_VARIABLES.add(name)
        return None

    if stripped.casefold() == "variables":
        if not CHEMQL_VARIABLES:
            return "No variables."
        return "\n".join(f"{name} = {python_globals.get(name)!r}" for name in sorted(CHEMQL_VARIABLES) if name in python_globals)

    unset_match = re.fullmatch(r"unset\s+([A-Za-z_][A-Za-z0-9_]*)", stripped, re.IGNORECASE)
    if unset_match:
        name = unset_match.group(1)
        CHEMQL_VARIABLES.discard(name)
        python_globals.pop(name, None)
        return None

    # A bare native variable is an expression that prints its value in the REPL.
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", stripped) and stripped in CHEMQL_VARIABLES:
        return evaluate_python(stripped)

    # Attribute reads on ChemQL variables (e.g. `apple.price`).
    if re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+", stripped):
        root = stripped.split(".", 1)[0]
        if root in CHEMQL_VARIABLES:
            return evaluate_python(stripped)

    # History dump command.
    if stripped.casefold().startswith("dump "):
        return _dump_history(stripped)

    # A bare struct/record constructor is an expression, not a ChemQL query.
    # `let fruit = Fruit{...}` already reaches evaluate_python through the let
    # handler above; this handles the same constructor when entered by itself.
    type_call = re.fullmatch(
        r"([A-Za-z_][A-Za-z0-9_]*)\s*\{(.*)\}", stripped, re.DOTALL
    )
    if type_call and type_call.group(1) in (*STRUCTS.keys(), *RECORDS.keys()):
        return evaluate_python(stripped)

    # A standalone user-defined function call returns its value directly.
    function_call = re.match(
        r"([A-Za-z_][A-Za-z0-9_]*(?:::[A-Za-z_][A-Za-z0-9_]*)*)\s*\{",
        stripped,
    )
    if function_call:
        opening = function_call.end() - 1
        closing = find_matching(stripped, opening, "{", "}")
        if not stripped[closing + 1:].strip():
            function_name = _resolve_package_qualified_name(function_call.group(1))
            arguments = _split_function_arguments(stripped[opening + 1:closing])
            if function_name in FUNCTIONS:
                return _call_function(function_name, arguments)
            if "::" not in function_name and function_name in BUILTIN_FUNCTIONS:
                return _call_builtin(function_name, arguments)

    # [ ... ] is Python.
    if stripped.startswith("["):
        end = find_matching(stripped, 0, "[", "]")
        if not stripped[end + 1:].strip():
            return evaluate_python(stripped[1:end])

    # {{ ... }} is a query expression.
    if stripped.startswith("{{"):
        end = find_matching(stripped, 0, "{{", "}}")
        if not stripped[end + 2:].strip():
            return execute_query_block(stripped[2:end].strip())

    # Backtick-wrapped commands use the persistent Bash session.
    if len(stripped) >= 2 and stripped.startswith("`") and stripped.endswith("`"):
        command = stripped[1:-1]
        return run_shell_command(command)


    # Native variables can participate in ordinary Python expressions without
    # square brackets (for example `q+w`). Try Python expression parsing before
    # the query parser whenever the line references a known ChemQL variable.
    # This handles compact operators as well as spaced expressions.
    known_expression_names = CHEMQL_VARIABLES | {"_"} | {
        name for name in python_globals
        if isinstance(name, str) and name.isidentifier() and not name.startswith("__")
    }
    references_variable = any(
        re.search(r"\b" + re.escape(name) + r"\b", stripped)
        for name in known_expression_names
    )
    if references_variable:
        try:
            ast.parse(stripped, mode="eval")
        except SyntaxError:
            pass
        else:
            try:
                return evaluate_python(stripped)
            except (SyntaxError, NameError):
                pass

    # Function calls can compose into ordinary Python expressions, e.g.
    # `int{1} + int{1}`. Expand them before deciding whether this is a query;
    # otherwise the query parser sees the resulting `1 + 1` as a command.
    if re.search(
        r"(?<![A-Za-z0-9_.:])[A-Za-z_][A-Za-z0-9_]*(?:::[A-Za-z_][A-Za-z0-9_]*)*(?:\.[A-Za-z_][A-Za-z0-9_]*)?\s*\{",
        stripped,
    ):
        expanded = _expand_function_calls(stripped)
        try:
            ast.parse(expanded, mode="eval")
        except SyntaxError:
            stripped = expanded
        else:
            return evaluate_python(expanded)

    # Try ChemQL first. If the parser specifically reports an unknown command,
    # treat the input as a possible Python expression. Only Python SyntaxError
    # or NameError falls back to the original ChemQL error; other Python errors
    # (e.g. TypeError) are meaningful and should remain visible.
    try:
        result = _execute_query_language_text(stripped)
    except _ChemQLUnknownCommand as error:
        try:
            return evaluate_python(stripped)
        except (SyntaxError, NameError):
            raise error

    plain_result = strip_ansi(result) if isinstance(result, str) else ""
    # The query engine formats unknown-command failures as text (including a
    # caret line), so detect the diagnostic independently of any leading ANSI
    # styling or extra whitespace.
    if isinstance(result, str) and re.search(
        r"Error:\s*Unknown command\b", plain_result
    ):
        try:
            return evaluate_python(stripped)
        except (SyntaxError, NameError):
            # If Python also rejects it, preserve ChemQL's more useful error.
            return result
    return result


def join_continuations(lines):
    """Join lines ending in \\ with the following line."""
    joined = []
    buffer = None

    for line in lines:
        if buffer is None:
            buffer = line
        else:
            buffer += line

        if buffer.endswith("\\"):
            buffer = buffer[:-1] + " "
            continue

        joined.append(buffer)
        buffer = None

    if buffer is not None:
        joined.append(buffer)

    return joined


def _find_unquoted_marker(text, marker, start=0):
    """Find a marker outside single- and double-quoted strings."""
    quote = None
    escaped = False
    i = start
    while i <= len(text) - len(marker):
        char = text[i]
        if quote is not None:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = None
            i += 1
            continue
        if char in ("'", '"'):
            quote = char
            i += 1
            continue
        if text.startswith(marker, i):
            return i
        i += 1
    return -1


# Canonical ChemQL package names and user-defined aliases are deliberately
# tracked separately. An alias must never replace a canonical package binding.
CHEMQL_PACKAGE_BINDINGS = {}
# Tracks packages explicitly imported by the user. Internal namespace initialization
# for `load MEMBER from package` must not grant qualified-call access.
CHEMQL_EXPLICITLY_LOADED_PACKAGES = set()
CHEMQL_PACKAGE_SOURCE_LOADED = set()


def _package_relative_path(package_name):
    """Convert a canonical `a::b` package name to a relative source path."""
    parts = package_name.split("::")
    if not parts or any(not re.fullmatch(r"[A-Za-z_]\w*", part) for part in parts):
        raise ImportError((f"Invalid ChemQL package name: `{package_name}`" if NO_ANSI else f"Invalid ChemQL package name: \033[1m{package_name}\033[22m"))
    return Path(*parts[:-1], parts[-1] + ".cql")


def _installed_package_roots():
    configured = os.environ.get("CHEMQL_PACKAGE_DIR")
    return [Path(configured).expanduser()] if configured else [Path.home() / ".chemql" / "packages"]


def _version_sort_key(version):
    parts = re.findall(r"\d+|[A-Za-z]+", str(version))
    return tuple((0, int(part)) if part.isdigit() else (1, part.casefold()) for part in parts)


def _find_cql_package_file(package_name):
    """Find local, installed, then bundled standard-library ChemQL source."""
    relative = _package_relative_path(package_name)
    local_path = Path.cwd() / relative
    if local_path.is_file():
        return local_path

    package_parts = package_name.split("::")
    package_root_name = package_parts[0]
    package_relative = Path(*package_parts[:-1], package_parts[-1] + ".cql")
    for root in _installed_package_roots():
        package_root = root / package_root_name
        if not package_root.is_dir():
            continue
        versions = sorted(
            (p for p in package_root.iterdir() if p.is_dir()),
            key=lambda p: _version_sort_key(p.name),
            reverse=True,
        )
        for version_dir in versions:
            if len(package_parts) == 1:
                # The manifest's `main` field is the package entry point; it need
                # not be named exactly PackageName.cql.
                for manifest_name in ("cqlpackage.json", "cqlpackage.toml"):
                    manifest_path = version_dir / manifest_name
                    if not manifest_path.is_file():
                        continue
                    try:
                        manifest_data = _read_package_manifest_file(manifest_path)
                        main_value = manifest_data.get("main")
                        if isinstance(main_value, str) and main_value.strip():
                            main_path = Path(main_value)
                            if not main_path.is_absolute() and ".." not in main_path.parts:
                                candidate = version_dir / main_path
                                if candidate.is_file():
                                    return candidate
                    except (OSError, ValueError, RuntimeError, json.JSONDecodeError):
                        pass
            candidate = version_dir / package_relative
            if candidate.is_file():
                return candidate

    stdlib_path = Path(__file__).resolve().parent / "stdlib" / relative
    return stdlib_path if stdlib_path.is_file() else None


def _ensure_package_namespace(package_name, allow_namespace_only=False):
    """Load a canonical ChemQL package and return its namespace object."""
    if not re.fullmatch(r"[A-Za-z_]\w*(?:::[A-Za-z_]\w*)*", package_name):
        raise ImportError((f"Invalid ChemQL package name: `{package_name}`" if NO_ANSI else f"Invalid ChemQL package name: \033[1m{package_name}\033[22m"))
    cached = NAMESPACES.get(package_name)
    if cached is not None and package_name in CHEMQL_PACKAGE_SOURCE_LOADED:
        return cached
    if package_name.split("::")[0] in SANDBOX_BLOCKED_MODULES:
        _sandbox_require(f"loading the `{package_name.split('::')[0]}` package")

    parent_name, separator, leaf_name = package_name.rpartition("::")
    path = _find_cql_package_file(package_name)
    if path is None and not allow_namespace_only:
        raise ImportError(
            (f"Cannot find ChemQL package `{package_name}`. Searched the current "
             f"directory and ChemQL's bundled `stdlib` directory for .cql files."
             if NO_ANSI else
             f"Cannot find ChemQL package \033[1m{package_name}\033[22m. Searched the current "
             f"directory and ChemQL's bundled \033[1mstdlib\033[22m directory for .cql files.")
        )
    parent = _ensure_package_namespace(parent_name, allow_namespace_only=True) if separator else None

    namespace = NAMESPACES.get(package_name)
    if namespace is None:
        namespace = ChemQLNamespace(package_name, parent)
        NAMESPACES[package_name] = namespace
    if parent is not None:
        # The canonical path must remain traversable (math::statistics).
        parent._set_member(leaf_name, namespace, True)
    if path is not None:
        # Code shipped in ChemQL's own stdlib folder is trusted in sandbox mode.
        try:
            namespace.__dict__["_chemql_trusted"] = _STDLIB_ROOT in Path(path).resolve().parents
        except OSError:
            namespace.__dict__["_chemql_trusted"] = False

    if path is not None and CHEMQL_PACKAGE_BINDINGS.get(package_name) != package_name:
        source_lines = path.read_text(encoding="utf-8").splitlines()
        old_namespace, old_visibility = _CURRENT_NAMESPACE, _CURRENT_VISIBILITY
        # A package's Python blocks execute in the shared Python globals. Keep
        # a snapshot so names created by any supported Python syntax (single-line
        # blocks, multiline blocks, imports, assignments, defs, and classes) can
        # be attached to the package namespace after its source has executed.
        globals_before_package = python_globals.copy()
        try:
            globals()["_CURRENT_NAMESPACE"] = namespace
            globals()["_CURRENT_VISIBILITY"] = "private"
            process_lines(source_lines)

            # Capture Python names introduced or replaced by this package. Do
            # not overwrite explicit ChemQL members, and do not capture runtime
            # internals or temporary values used by embedded-query expansion.
            existing_members = (
                set(namespace._chemql_public) # type: ignore
                | set(namespace._chemql_private) # type: ignore
            )
            ignored_prefixes = ("__chemql_",)
            for member_name, member_value in list(python_globals.items()):
                if member_name.startswith(ignored_prefixes):
                    continue
                if member_name in {"__builtins__", "math", "error"}:
                    continue
                if member_name not in globals_before_package or globals_before_package.get(member_name) is not member_value:
                    if member_name not in existing_members:
                        namespace._set_member(member_name, member_value, False)
        except Exception:
            # Do not mark a partially executed package as successfully loaded.
            NAMESPACES.pop(package_name, None)
            if parent is not None:
                parent._set_member(leaf_name, namespace, False)
            raise
        finally:
            globals()["_CURRENT_NAMESPACE"] = old_namespace
            globals()["_CURRENT_VISIBILITY"] = old_visibility
        CHEMQL_PACKAGE_SOURCE_LOADED.add(package_name)

    # Merely resolving a package namespace must not count as a user-visible
    # package import. `_execute_load_statement` records bindings explicitly.
    return namespace


def _execute_load_statement(statement):
    """Load a package, optionally alias it or import one public member."""
    from_match = re.fullmatch(
        r"load\s+([A-Za-z_]\w*)\s+from\s+([A-Za-z_]\w*(?:::[A-Za-z_]\w*)*)(?:\s+as\s+([A-Za-z_]\w*))?",
        statement,
    )
    if from_match:
        member_name, package_name, alias = from_match.groups()
        binding_name = alias or member_name
        namespace = _ensure_package_namespace(package_name)
        if member_name not in namespace._chemql_public:
            raise ImportError(f"Package `{package_name}` has no public member `{member_name}`")
        value = getattr(namespace, member_name)
        # Bind only the requested member, under either its original name or
        # the explicit alias. Loading the source is necessary to resolve it,
        # but does not create a package-name binding in the user's globals.
        if binding_name in CHEMQL_PACKAGE_BINDINGS:
            raise ImportError(f"Name `{binding_name}` is already bound as a package name; cannot import `{member_name}` from `{package_name}`.")
        if binding_name in CHEMQL_VARIABLES:
            raise ImportError(f"Name `{binding_name}` is already defined; cannot import `{member_name}` from `{package_name}`.")
        python_globals[binding_name] = value
        CHEMQL_VARIABLES.add(binding_name)
        return True

    match = re.fullmatch(
        r"load\s+([A-Za-z_]\w*(?:::[A-Za-z_]\w*)*)(?:\s+as\s+([A-Za-z_]\w*))?",
        statement,
    )
    if not match:
        if statement.startswith("load"):
            raise SyntaxError(("Expected `load package`, `load package as alias`, or `load MEMBER from package [as alias]`" if NO_ANSI else "Expected \033[1mload package\033[22m, \033[1mload package as alias\033[22m, or \033[1mload MEMBER from package [as alias]\033[22m"))
        return False

    package_name, alias = match.groups()

    # Detect binding conflicts before executing package source, so a failed
    # load cannot run code or partially initialize the conflicting package.
    if alias:
        existing = CHEMQL_PACKAGE_BINDINGS.get(alias)
        if existing is not None and existing != package_name:
            raise ImportError(
                (f"Package name `{alias}` is already bound to `{existing}`; "
                 f"cannot also bind it to `{package_name}`. Use a different alias, "
                 f"for example `load {package_name} as {alias}_pkg`."
                 if NO_ANSI else
                 f"Package name \033[1m{alias}\033[22m is already bound to \033[1m{existing}\033[22m; "
                 f"cannot also bind it to \033[1m{package_name}\033[22m. Use a different alias, "
                 f"for example \033[1mload {package_name} as {alias}_pkg\033[22m.")
            )
        if alias in CHEMQL_VARIABLES and alias not in CHEMQL_PACKAGE_BINDINGS:
            raise ImportError(
                (f"Name `{alias}` is already defined and cannot be used as a package alias. "
                 f"Choose another alias."
                 if NO_ANSI else
                 f"Name \033[1m{alias}\033[22m is already defined and cannot be used as a package alias. "
                 f"Choose another alias.")
            )
    elif "::" not in package_name:
        existing = CHEMQL_PACKAGE_BINDINGS.get(package_name)
        if existing is not None and existing != package_name:
            raise ImportError(
                (f"Name `{package_name}` is already bound to `{existing}`. "
                 f"Use an explicit alias to load `{package_name}` under another name."
                 if NO_ANSI else
                 f"Name \033[1m{package_name}\033[22m is already bound to \033[1m{existing}\033[22m. "
                 f"Use an explicit alias to load \033[1m{package_name}\033[22m under another name.")
            )
        if package_name in CHEMQL_VARIABLES and package_name not in CHEMQL_PACKAGE_BINDINGS:
            raise ImportError((f"Name `{package_name}` is already defined; cannot bind package to it." if NO_ANSI else f"Name \033[1m{package_name}\033[22m is already defined; cannot bind package to it."))

    namespace = _ensure_package_namespace(package_name)

    # A nested package's canonical path needs its root namespace bound, but
    # this does not create an alias for the nested package's final component.
    if "::" in package_name:
        root_name = package_name.split("::", 1)[0]
        root_namespace = NAMESPACES[root_name]
        root_binding = CHEMQL_PACKAGE_BINDINGS.get(root_name)
        if root_binding is not None and root_binding != root_name:
            raise ImportError(
                (f"Canonical namespace `{root_name}` is already bound to `{root_binding}`; "
                 f"cannot expose `{package_name}` through its canonical path."
                 if NO_ANSI else
                 f"Canonical namespace \033[1m{root_name}\033[22m is already bound to \033[1m{root_binding}\033[22m; "
                 f"cannot expose \033[1m{package_name}\033[22m through its canonical path.")
            )
        if root_name in CHEMQL_VARIABLES and root_name not in CHEMQL_PACKAGE_BINDINGS:
            raise ImportError((f"Name `{root_name}` is already defined; cannot expose `{package_name}`." if NO_ANSI else f"Name \033[1m{root_name}\033[22m is already defined; cannot expose \033[1m{package_name}\033[22m."))
        CHEMQL_PACKAGE_BINDINGS[root_name] = root_name
        python_globals[root_name] = root_namespace
        CHEMQL_VARIABLES.add(root_name)

    if alias:
        existing = CHEMQL_PACKAGE_BINDINGS.get(alias)
        if existing is not None and existing != package_name:
            raise ImportError(
                (f"Package name `{alias}` is already bound to `{existing}`; "
                 f"cannot also bind it to `{package_name}`. Use a different alias, "
                 f"for example `load {package_name} as {alias}_pkg`."
                 if NO_ANSI else
                 f"Package name \033[1m{alias}\033[22m is already bound to \033[1m{existing}\033[22m; "
                 f"cannot also bind it to \033[1m{package_name}\033[22m. Use a different alias, "
                 f"for example \033[1mload {package_name} as {alias}_pkg\033[22m.")
            )
        # Avoid silently overwriting a non-package ChemQL variable either.
        if alias in CHEMQL_VARIABLES and alias not in CHEMQL_PACKAGE_BINDINGS:
            raise ImportError(
                (f"Name `{alias}` is already defined and cannot be used as a package alias. "
                 f"Choose another alias."
                 if NO_ANSI else
                 f"Name \033[1m{alias}\033[22m is already defined and cannot be used as a package alias. "
                 f"Choose another alias.")
            )
        CHEMQL_PACKAGE_BINDINGS[alias] = package_name
        python_globals[alias] = namespace
        CHEMQL_VARIABLES.add(alias)
    else:
        # A canonical top-level package binds its own short name. Nested
        # packages do not acquire an implicit short-name alias. When a nested
        # package is loaded, its root namespace (e.g. `math`) is available so
        # the full canonical path can be traversed.
        if "::" not in package_name:
            existing = CHEMQL_PACKAGE_BINDINGS.get(package_name)
            if existing is not None and existing != package_name:
                raise ImportError(
                    (f"Name `{package_name}` is already bound to `{existing}`. "
                     f"Use an explicit alias to load `{package_name}` under another name."
                     if NO_ANSI else
                     f"Name \033[1m{package_name}\033[22m is already bound to \033[1m{existing}\033[22m. "
                     f"Use an explicit alias to load \033[1m{package_name}\033[22m under another name.")
                )
            if package_name in CHEMQL_VARIABLES and package_name not in CHEMQL_PACKAGE_BINDINGS:
                raise ImportError((f"Name `{package_name}` is already defined; cannot bind package to it." if NO_ANSI else f"Name \033[1m{package_name}\033[22m is already defined; cannot bind package to it."))
            CHEMQL_PACKAGE_BINDINGS[package_name] = package_name
            python_globals[package_name] = namespace
            CHEMQL_VARIABLES.add(package_name)

    # Only `load package [as alias]` reaches this point. Member imports return
    # earlier, so they never grant qualified access to sibling package members.
    CHEMQL_EXPLICITLY_LOADED_PACKAGES.add(package_name)
    return True


_INLINE_BLOCK_SINGLE_WORDS = {
    "else", "risk", "fix", "cleanup", "endrisk", "endfor", "endwhile",
    "endif", "endfunc", "endstruct", "endrecord", "endenum",
    "endnamespace", "enddefine", "endtest",
}
_INLINE_SHELL_OPENERS = {"```", "```bash", "```sh", "```cmd", "```terminal"}


def _is_block_segment(segment):
    """Return True if a `;`-separated segment is block structure (header or terminator)."""
    s = segment.strip()
    if not s:
        return False
    if re.match(r"^\[\s*(?:for|while|if|elif|else|endblock|endfor|endwhile|endif)\b", s, re.IGNORECASE):
        return True
    if re.match(r"^(?:for|while|if|elif)\s+\S", s, re.IGNORECASE):
        return True
    if re.fullmatch(r"test\s+(?:\"[^\"]*\"|'[^']*'|[A-Za-z_][\w\- ]*)", s, re.IGNORECASE):
        return True
    if s.casefold() in _INLINE_BLOCK_SINGLE_WORDS:
        return True
    if re.match(r"^(?:func|struct|record|enum|namespace|static|public|private)\s", s, re.IGNORECASE):
        return True
    if re.fullmatch(r"define\s+[A-Za-z_]\w*\s*\{\s*\}", s, re.IGNORECASE):
        return True
    return False


def expand_inline_blocks(lines):
    """Split `a; b; c` lines into separate lines when they contain block syntax.

    This lets any block be written on one line, for example
    `for i in range(10); i; endfor`. Lines inside [[[ ]]] and ``` blocks,
    lines using /// comments, and plain `a; b` statements are left unchanged.
    """
    expanded = []
    in_python = False
    in_shell = False
    for line in lines:
        stripped = line.strip()
        if in_python:
            expanded.append(line)
            if stripped == "]]]":
                in_python = False
            continue
        if in_shell:
            expanded.append(line)
            if stripped == "```":
                in_shell = False
            continue
        if stripped == "[[[":
            in_python = True
            expanded.append(line)
            continue
        if stripped in _INLINE_SHELL_OPENERS:
            in_shell = True
            expanded.append(line)
            continue
        if (";" not in line and "//" not in line) or "///" in line:
            expanded.append(line)
            continue
        if re.fullmatch(r"define\s+[A-Za-z_]\w*\s+.+", stripped) and not stripped.endswith("{}"):
            expanded.append(line)  # literal definition: the value may contain `;`
            continue
        code = remove_comments(line)
        segments = [part.strip() for part in split_commands(code)]
        if not any(_is_block_segment(part) for part in segments):
            expanded.append(line)
            continue
        expanded.extend(part for part in segments if part)
    return expanded


def process_lines(lines):
    """Process ChemQL source, including multiline Python, terminal, and comments."""
    global _CURRENT_NAMESPACE, _CURRENT_VISIBILITY
    lines = expand_inline_blocks(join_continuations(list(lines)))
    # Natural headers (for/if/while) and typed terminators are accepted in v1.3.
    normalized_lines = []
    in_python_block = False
    for source_line in lines:
        stripped_source = source_line.strip()
        if stripped_source == "[[[":
            in_python_block = True
            normalized_lines.append(source_line)
            continue
        if stripped_source == "]]]":
            in_python_block = False
            normalized_lines.append(source_line)
            continue
        if not in_python_block:
            if re.match(r"^(for|while|if)\s+.+$", stripped_source) and not stripped_source.startswith("["):
                # Existing block parser supplies the trailing colon to Python's AST.
                source_line = "[" + stripped_source + "]"
            elif re.match(r"^elif\s+.+$", stripped_source, re.IGNORECASE):
                # Normalize branch markers so execute_if_block() can recognize
                # them as part of the current conditional chain.
                source_line = "[" + stripped_source + "]"
            elif stripped_source.casefold() == "else":
                source_line = "[else]"
            elif stripped_source.casefold() in {"endfor", "endwhile", "endif"}:
                source_line = "[endblock]"
        normalized_lines.append(source_line)
    lines = normalized_lines
    i = 0

    while i < len(lines):
        raw_line = lines[i]
        stripped = raw_line.strip()

        if not stripped:
            i += 1
            continue

        # Namespace blocks can be nested. Visibility defaults to private.
        namespace_match = re.fullmatch(r"namespace\s+([A-Za-z_]\w*)", stripped, re.IGNORECASE)
        if namespace_match:
            ns_name = namespace_match.group(1)
            end = i + 1
            depth = 1
            while end < len(lines):
                candidate = lines[end].strip()
                if re.fullmatch(r"(?:(?:public|private)\s+)?namespace\s+[A-Za-z_]\w*", candidate, re.IGNORECASE):
                    depth += 1
                elif candidate.casefold() == "endnamespace":
                    depth -= 1
                    if depth == 0:
                        break
                end += 1
            if end >= len(lines):
                raise SyntaxError((f"Missing `endnamespace` for namespace `{ns_name}`" if NO_ANSI else f"Missing \033[1mendnamespace\033[22m for namespace \033[1m{ns_name}\033[22m"))
            parent = _CURRENT_NAMESPACE
            full_name = (parent._chemql_name + "::" + ns_name) if parent else ns_name # type: ignore
            ns = NAMESPACES.get(full_name)
            if ns is None:
                ns = ChemQLNamespace(full_name, parent)
                NAMESPACES[full_name] = ns
            if parent is not None:
                parent._set_member(ns_name, ns, _CURRENT_VISIBILITY == "public")
            else:
                python_globals[ns_name] = ns
                CHEMQL_VARIABLES.add(ns_name)
            old_ns, old_visibility = _CURRENT_NAMESPACE, _CURRENT_VISIBILITY
            _CURRENT_NAMESPACE, _CURRENT_VISIBILITY = ns, "private"
            try:
                process_lines(lines[i + 1:end])
            finally:
                _CURRENT_NAMESPACE, _CURRENT_VISIBILITY = old_ns, old_visibility
            i = end + 1
            continue
        if stripped.casefold() == "endnamespace":
            raise SyntaxError(("Unexpected `endnamespace`" if NO_ANSI else "Unexpected \033[1mendnamespace\033[22m"))
        visibility_match = re.match(r"^(public|private)\s+(.+)$", stripped, re.IGNORECASE)
        if visibility_match:
            visibility, declaration = visibility_match.groups()
            old_visibility = _CURRENT_VISIBILITY
            _CURRENT_VISIBILITY = visibility.casefold()
            try:
                # Visibility prefixes may precede block declarations, so pass the
                # complete declaration (including its body) to the normal parser.
                block_end = i
                if re.match(r"^(?:(?:static\s+func|func\s+static|func)\s+)", declaration, re.IGNORECASE):
                    block_end = i + 1
                    while block_end < len(lines) and lines[block_end].strip().casefold() != "endfunc":
                        block_end += 1
                    if block_end >= len(lines):
                        raise SyntaxError(("Missing `endfunc` after visibility declaration" if NO_ANSI else "Missing \033[1mendfunc\033[22m after visibility declaration"))
                elif re.match(r"^namespace\s+", declaration, re.IGNORECASE):
                    depth = 1
                    block_end = i + 1
                    while block_end < len(lines):
                        item = lines[block_end].strip()
                        if re.match(r"^(?:(?:public|private)\s+)?namespace\s+", item, re.IGNORECASE):
                            depth += 1
                        elif item.casefold() == "endnamespace":
                            depth -= 1
                            if depth == 0:
                                break
                        block_end += 1
                    if block_end >= len(lines):
                        raise SyntaxError(("Missing `endnamespace` after visibility declaration" if NO_ANSI else "Missing \033[1mendnamespace\033[22m after visibility declaration"))
                elif re.match(r"^(struct|record|enum)\s+[A-Za-z_]\w*(?:\s+from\s+(?:\[[^\]]+\]|[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*))?\s*$", declaration, re.IGNORECASE):
                    kind = re.match(r"^(struct|record|enum)", declaration, re.IGNORECASE).group(1).casefold() # type:ignore
                    terminator = {"struct": "endstruct", "record": "endrecord", "enum": "endenum"}[kind]
                    block_end = i + 1
                    while block_end < len(lines) and lines[block_end].strip().casefold() != terminator:
                        block_end += 1
                    if block_end >= len(lines):
                        raise SyntaxError((f"Missing `{terminator}` after visibility declaration" if NO_ANSI else f"Missing \033[1m{terminator}\033[22m after visibility declaration"))
                process_lines([declaration] + lines[i + 1:block_end + 1])
            finally:
                _CURRENT_VISIBILITY = old_visibility
            i = block_end + 1
            continue

        enum_match = re.fullmatch(
            r"enum\s+([A-Za-z_]\w*)(?:\s+from\s+([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*))?",
            stripped,
            re.IGNORECASE,
        )
        if enum_match:
            type_name, base_name = enum_match.groups()
            end = i + 1
            while end < len(lines) and lines[end].strip().casefold() != "endenum":
                end += 1
            if end >= len(lines):
                raise SyntaxError((f"Missing `endenum` for enum `{type_name}`" if NO_ANSI else f"Missing \033[1mendenum\033[22m for enum \033[1m{type_name}\033[22m"))
            members = []
            member_names = set()
            parent = None
            if base_name:
                base_reference = base_name.strip()
                if "." in base_reference:
                    parent = evaluate_python(base_reference)
                else:
                    local_base_key = (
                        f"{_CURRENT_NAMESPACE._chemql_name}::{base_reference}"
                        if _CURRENT_NAMESPACE is not None else base_reference
                    )
                    parent = (
                        ENUMS.get(local_base_key)
                        or ENUMS.get(base_reference)
                        or python_globals.get(base_reference)
                    )
                if not isinstance(parent, type) or not issubclass(parent, Enum):
                    raise SyntaxError((f"Unknown base enum `{base_reference}` for enum `{type_name}`" if NO_ANSI else f"Unknown base enum \033[1m{base_reference}\033[22m for enum \033[1m{type_name}\033[22m"))
                for member in parent:
                    members.append((member.name, member.value))
                    member_names.add(member.name)
            for member_line in lines[i + 1:end]:
                member_line = remove_comments(member_line).strip()
                if not member_line:
                    continue
                member_match = re.fullmatch(r"([A-Za-z_]\w*)(?:\s*=\s*(.+))?", member_line)
                if not member_match:
                    raise SyntaxError(f"Invalid enum member declaration: {member_line}")
                member_name, value_expression = member_match.groups()
                if member_name in member_names:
                    raise SyntaxError((f"Duplicate enum member `{member_name}` in {type_name}" if NO_ANSI else f"Duplicate enum member \033[1m{member_name}\033[22m in {type_name}"))
                member_names.add(member_name)
                value = auto() if value_expression is None else evaluate_python(_expand_definitions(value_expression))
                members.append((member_name, value))
            if not members:
                raise SyntaxError((f"Enum `{type_name}` must declare members" if NO_ANSI else f"Enum \033[1m{type_name}\033[22m must declare members"))
            generated = Enum(type_name, members, module=__name__)

            type_key = (
                f"{_CURRENT_NAMESPACE._chemql_name}::{type_name}"
                if _CURRENT_NAMESPACE is not None else type_name
            )

            ENUMS[type_key] = generated

            if _CURRENT_NAMESPACE is not None:
                _CURRENT_NAMESPACE._set_member(
                    type_name,
                    generated,
                    _CURRENT_VISIBILITY == "public"
                )
            else:
                python_globals[type_name] = generated
            i = end + 1
            continue

        type_match = re.fullmatch(
            r"(struct|record)\s+([A-Za-z_]\w*)(?:\s+from\s+(\[[^\]]+\]|[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*))?",
            stripped,
            re.IGNORECASE,
        )
        if type_match:
            kind, type_name, base_name = type_match.group(1).casefold(), type_match.group(2), type_match.group(3)
            terminator = "endstruct" if kind == "struct" else "endrecord"
            end = i + 1
            while end < len(lines) and lines[end].strip().casefold() != terminator:
                end += 1
            if end >= len(lines):
                raise SyntaxError((f"Missing `{terminator}` for {kind} `{type_name}`" if NO_ANSI else f"Missing \033[1m{terminator}\033[22m for {kind} \033[1m{type_name}\033[22m"))
            parent = None
            base_fields, base_required, defaults = [], [], {}
            base_init_parameters = []
            tuple_fields = ()
            if base_name:
                base_reference = base_name.strip()
                if base_reference.startswith("[") and base_reference.endswith("]"):
                    parent = evaluate_python(base_reference[1:-1].strip())
                elif "." in base_reference:
                    parent = evaluate_python(base_reference)
                if kind == "record":
                    if parent not in RECORDS.values():
                        local_base_key = (
                            f"{_CURRENT_NAMESPACE._chemql_name}::{base_reference}"
                            if _CURRENT_NAMESPACE is not None else base_reference
                        )
                        parent = RECORDS.get(local_base_key) or RECORDS.get(base_reference)
                    if parent is None:
                        raise SyntaxError((f"Record `{type_name}` can only inherit from another record" if NO_ANSI else f"Record \033[1m{type_name}\033[22m can only inherit from another record"))
                else:
                    local_base_key = (
                        f"{_CURRENT_NAMESPACE._chemql_name}::{base_reference}"
                        if _CURRENT_NAMESPACE is not None else base_reference
                    )
                    parent = (
                        parent
                        or STRUCTS.get(local_base_key)
                        or RECORDS.get(local_base_key)
                        or STRUCTS.get(base_reference)
                        or RECORDS.get(base_reference)
                        or python_globals.get(base_reference)
                        or getattr(builtins, base_reference, None)
                    )
                    if not isinstance(parent, type):
                        raise SyntaxError((f"Unknown base class `{base_reference}` for struct `{type_name}`" if NO_ANSI else f"Unknown base class \033[1m{base_reference}\033[22m for struct \033[1m{type_name}\033[22m"))
                    if issubclass(parent, Enum):
                        raise SyntaxError((f"Struct `{type_name}` cannot inherit from an enum" if NO_ANSI else f"Struct \033[1m{type_name}\033[22m cannot inherit from an enum"))
                if hasattr(parent, "_chemql_fields"):
                    base_fields = list(parent._chemql_fields)
                    base_required = list(parent._chemql_required)
                    defaults.update(parent._chemql_defaults)
                    tuple_fields = tuple(getattr(parent, "_chemql_tuple_fields", ()))
                elif kind == "struct":
                    try:
                        parameters = list(inspect.signature(parent.__init__).parameters.values())[1:]
                    except (TypeError, ValueError) as exc:
                        raise SyntaxError((f"Cannot inspect constructor for base class `{base_name}`" if NO_ANSI else f"Cannot inspect constructor for base class \033[1m{base_name}\033[22m")) from exc
                    for parameter in parameters:
                        if parameter.kind not in (
                            inspect.Parameter.POSITIONAL_ONLY,
                            inspect.Parameter.POSITIONAL_OR_KEYWORD,
                            inspect.Parameter.KEYWORD_ONLY,
                        ):
                            continue
                        if not parameter.name.isidentifier():
                            continue
                        base_fields.append(parameter.name)
                        if parameter.default is inspect.Parameter.empty:
                            base_required.append(parameter.name)
                        else:
                            defaults[parameter.name] = parameter.default
                        base_init_parameters.append(parameter)
                if base_fields:
                    tuple_fields = tuple(getattr(parent, "_chemql_tuple_fields", ()))

            required_fields, optional_fields = [], []
            declared_fields, overridden_fields = [], []
            for field_line in lines[i + 1:end]:
                field_line = remove_comments(field_line).strip()
                if not field_line:
                    continue
                required_match = re.fullmatch(r"(?:required\s+([A-Za-z_]\w*)|([A-Za-z_]\w*)!)", field_line, re.IGNORECASE)
                if required_match:
                    if kind != "struct":
                        raise SyntaxError(("`required` fields are supported only in structs" if NO_ANSI else "\033[1mrequired\033[22m fields are supported only in structs"))
                    field = required_match.group(1) if required_match.group(1) is not None else required_match.group(2)
                    default = None
                    is_required = True
                else:
                    match = re.fullmatch(r"([A-Za-z_]\w*)(?:\s*=\s*(.+))?", field_line)
                    if not match:
                        raise SyntaxError(f"Invalid {kind} field declaration: {field_line}")
                    field, default = match.groups()
                    is_required = False
                if field in required_fields or field in optional_fields or field in overridden_fields:
                    raise SyntaxError((f"Duplicate field `{field}` in {type_name}" if NO_ANSI else f"Duplicate field \033[1m{field}\033[22m in {type_name}"))
                if field in base_fields:
                    overridden_fields.append(field)
                    if is_required or default is None:
                        defaults.pop(field, None)
                    else:
                        defaults[field] = evaluate_python(_expand_definitions(default))
                    if is_required:
                        required_fields.append(field)
                else:
                    declared_fields.append(field)
                    if is_required:
                        required_fields.append(field)
                    else:
                        optional_fields.append(field)
                        if default is not None:
                            defaults[field] = evaluate_python(_expand_definitions(default))
            declared_fields = required_fields + optional_fields if kind == "struct" else optional_fields
            fields = base_fields + declared_fields
            if not fields and parent is None:
                raise SyntaxError((f"{kind.title()} `{type_name}` must declare fields" if NO_ANSI else f"{kind.title()} \033[1m{type_name}\033[22m must declare fields"))
            if kind == "struct":
                all_required = [field for field in base_required if field not in overridden_fields] + required_fields
                own_fields = tuple(overridden_fields + declared_fields)
                native_constructor_base = parent in (
                    int, float, complex, str, bytes, tuple, frozenset,
                ) if parent is not None else False

                def make_struct(
                    class_name, base_class, field_names, required_names,
                    field_defaults, declared_names, inherited_names,
                    init_parameters, inherited_tuple_fields, base_is_record,
                    native_constructor,
                ):
                    def bind_fields(*args, **kwargs):
                        if len(args) > len(field_names):
                            raise TypeError(f"{class_name} expected at most {len(field_names)} positional arguments")
                        values = dict(zip(field_names, args))
                        overlap = values.keys() & kwargs.keys()
                        if overlap:
                            raise TypeError((f"Multiple values for field `{next(iter(overlap))}`" if NO_ANSI else f"Multiple values for field \033[1m{next(iter(overlap))}\033[22m"))
                        values.update(kwargs)
                        extra = values.keys() - set(field_names)
                        if extra:
                            raise TypeError(f"Unexpected field(s): {', '.join(sorted(extra))}")
                        missing = [name for name in required_names if name not in values]
                        if missing:
                            raise TypeError(f"{class_name} missing required field(s): {', '.join(missing)}")
                        return {field: values.get(field, field_defaults.get(field)) for field in field_names}

                    def struct_init(self, *args, **kwargs):
                        if native_constructor and not field_names:
                            return
                        values = bind_fields(*args, **kwargs)
                        if base_class is not None:
                            if hasattr(base_class, "_chemql_fields"):
                                if not base_is_record:
                                    base_class.__init__(self, **{field: values[field] for field in inherited_names})
                            elif native_constructor:
                                pass
                            elif init_parameters:
                                positional = [
                                    values[param.name]
                                    for param in init_parameters
                                    if param.kind is inspect.Parameter.POSITIONAL_ONLY
                                ]
                                keywords = {
                                    param.name: values[param.name]
                                    for param in init_parameters
                                    if param.kind in (
                                        inspect.Parameter.POSITIONAL_OR_KEYWORD,
                                        inspect.Parameter.KEYWORD_ONLY,
                                    )
                                }
                                base_class.__init__(self, *positional, **keywords)
                            else:
                                base_class.__init__(self)
                        for field_name in declared_names:
                            setattr(self, field_name, values[field_name])

                    def struct_repr(self):
                        return class_name + "{ " + ", ".join(
                            f"{field}={getattr(self, field)!r}" for field in field_names
                        ) + " }"

                    def struct_eq(self, other):
                        return type(other) is type(self) and all(
                            getattr(self, field) == getattr(other, field) for field in field_names
                        )

                    attrs = {
                        "__init__": struct_init,
                        "_chemql_fields": tuple(field_names),
                        "_chemql_required": tuple(required_names),
                        "_chemql_defaults": dict(field_defaults),
                        "_chemql_tuple_fields": inherited_tuple_fields,
                    }
                    if not (native_constructor and not field_names):
                        attrs["__repr__"] = struct_repr
                        attrs["__str__"] = struct_repr
                        attrs["__eq__"] = struct_eq
                    if inherited_tuple_fields:
                        def struct_new(cls, *args, **kwargs):
                            values = bind_fields(*args, **kwargs)
                            return tuple.__new__(cls, tuple(values[field] for field in inherited_tuple_fields))
                        attrs["__new__"] = struct_new
                    elif native_constructor and not field_names:
                        def struct_new(cls, *args, **kwargs):
                            return base_class.__new__(cls, *args, **kwargs)
                        attrs["__new__"] = struct_new
                    else:
                        attrs["__slots__"] = tuple(declared_names)
                    return type(class_name, (base_class,) if base_class is not None else (), attrs)

                generated = make_struct(
                    type_name, parent, fields, all_required, defaults, own_fields,
                    base_fields, base_init_parameters, tuple_fields,
                    parent in RECORDS.values() if parent is not None else False,
                    native_constructor_base,
                )
                type_key = (
                    f"{_CURRENT_NAMESPACE._chemql_name}::{type_name}"
                    if _CURRENT_NAMESPACE is not None else type_name
                )
                STRUCTS[type_key] = generated
                if _CURRENT_NAMESPACE is not None:
                    _CURRENT_NAMESPACE._set_member(
                        type_name, generated, _CURRENT_VISIBILITY == "public"
                    )
            else:
                from collections import namedtuple
                first_default = next((n for n, f in enumerate(fields) if f in defaults), len(fields))
                if parent is None and any(f not in defaults for f in fields[first_default:]):
                    raise SyntaxError((f"Record `{type_name}` fields with defaults must be trailing fields" if NO_ANSI else f"Record \033[1m{type_name}\033[22m fields with defaults must be trailing fields"))
                if parent is None:
                    base_record = namedtuple(type_name + "Base", fields, defaults=[defaults[f] for f in fields[first_default:]])
                else:
                    base_record = parent

                def make_record(record_name, record_base, field_names, field_defaults, derived):
                    def _record_repr(self):
                        return record_name + " -> " + ", ".join(f"{field}: {getattr(self, field)}" for field in field_names)
                    def _record_new(cls, *args, **kwargs):
                        if len(args) > len(field_names):
                            raise TypeError(f"{record_name} expected at most {len(field_names)} positional arguments")
                        values = dict(zip(field_names, args))
                        overlap = values.keys() & kwargs.keys()
                        if overlap:
                            raise TypeError((f"Multiple values for field `{next(iter(overlap))}`" if NO_ANSI else f"Multiple values for field \033[1m{next(iter(overlap))}\033[22m"))
                        values.update(kwargs)
                        extra = values.keys() - set(field_names)
                        if extra:
                            raise TypeError(f"Unexpected field(s): {', '.join(sorted(extra))}")
                        missing = [field for field in field_names if field not in values and field not in field_defaults]
                        if missing:
                            raise TypeError(f"{record_name} missing required field(s): {', '.join(missing)}")
                        values = {field: values.get(field, field_defaults.get(field)) for field in field_names}
                        return tuple.__new__(cls, tuple(values[field] for field in field_names))
                    def _binary_method(operation, reverse=False):
                        def method(self, other):
                            if type(other) is type(self):
                                values = [operation(getattr(other, field), getattr(self, field)) if reverse else operation(getattr(self, field), getattr(other, field)) for field in field_names]
                            elif isinstance(other, (int, float, complex)):
                                values = [operation(other, getattr(self, field)) if reverse else operation(getattr(self, field), other) for field in field_names]
                            else:
                                return NotImplemented
                            return type(self)(*values)
                        return method
                    attrs = {
                        "__slots__": (), "__module__": __name__, "__str__": _record_repr,
                        "__repr__": _record_repr,
                        "__add__": _binary_method(operator.add), "__radd__": _binary_method(operator.add, True),
                        "__sub__": _binary_method(operator.sub), "__rsub__": _binary_method(operator.sub, True),
                        "__mul__": _binary_method(operator.mul), "__rmul__": _binary_method(operator.mul, True),
                        "__truediv__": _binary_method(operator.truediv), "__rtruediv__": _binary_method(operator.truediv, True),
                        "__floordiv__": _binary_method(operator.floordiv), "__rfloordiv__": _binary_method(operator.floordiv, True),
                        "__mod__": _binary_method(operator.mod), "__rmod__": _binary_method(operator.mod, True),
                        "__pow__": _binary_method(operator.pow), "__rpow__": _binary_method(operator.pow, True),
                        "__neg__": lambda self: type(self)(*(-getattr(self, f) for f in field_names)),
                        "__pos__": lambda self: type(self)(*(+getattr(self, f) for f in field_names)),
                        "__abs__": lambda self: type(self)(*(abs(getattr(self, f)) for f in field_names)),
                    }
                    # Use the same argument validation for root and derived
                    # records. The namedtuple base otherwise raises a generic
                    # missing-positional-argument error instead of ChemQL's
                    # field-aware missing-required-field message.
                    attrs["__new__"] = _record_new
                    if derived:
                        attrs["_fields"] = tuple(field_names)
                        attrs["__match_args__"] = tuple(field_names)
                        attrs["_field_defaults"] = dict(field_defaults)
                        attrs["__slots__"] = ()
                        for index, field in enumerate(field_names):
                            if field not in getattr(record_base, "_fields", ()):
                                attrs[field] = property(lambda self, idx=index: self[idx])
                    return type(record_name, (record_base,), attrs)
                generated = make_record(type_name, base_record, fields, defaults, parent is not None)
                type_key = (
                    f"{_CURRENT_NAMESPACE._chemql_name}::{type_name}"
                    if _CURRENT_NAMESPACE is not None else type_name
                )
                RECORDS[type_key] = generated
                if _CURRENT_NAMESPACE is not None:
                    _CURRENT_NAMESPACE._set_member(
                        type_name, generated, _CURRENT_VISIBILITY == "public"
                    )
            generated._chemql_fields = tuple(fields)
            generated._chemql_required = tuple(base_required + required_fields) if kind == "struct" else ()
            generated._chemql_defaults = dict(defaults)
            generated._chemql_tuple_fields = tuple_fields if kind == "struct" else tuple(fields)
            python_globals[type_name] = generated
            i = end + 1
            continue

        test_header = re.fullmatch(r"test\s+(\"[^\"]*\"|'[^']*'|[A-Za-z_][\w\- ]*)", stripped, re.IGNORECASE)
        if test_header:
            end = i + 1
            while end < len(lines) and lines[end].strip().casefold() != "endtest":
                end += 1
            if end >= len(lines):
                raise SyntaxError("Missing `endtest`" if NO_ANSI else "Missing \033[1mendtest\033[22m")
            if _TEST_MODE:
                _run_test_block(test_header.group(1).strip("\"'"), lines[i + 1:end])
            i = end + 1
            continue

        assert_match = re.fullmatch(r"assert\s+(.+)", stripped, re.IGNORECASE | re.DOTALL)
        if assert_match:
            _run_assertion(assert_match.group(1))
            i += 1
            continue

        if stripped.casefold() == "risk":
            end = i + 1
            nesting = 1
            while end < len(lines):
                token = lines[end].strip().casefold()
                if token == "risk": nesting += 1
                elif token == "endrisk":
                    nesting -= 1
                    if nesting == 0: break
                end += 1
            if end >= len(lines):
                raise SyntaxError(("Missing `endrisk`" if NO_ANSI else "Missing \033[1mendrisk\033[22m"))
            sections = _split_risk_sections(lines[i + 1:end])
            global _CHEMQL_RISK_DEPTH
            _CHEMQL_RISK_DEPTH += 1
            try:
                try:
                    process_lines(sections["risk"])
                    python_globals["error"] = None
                except Exception as exc:
                    python_globals["error"] = (
                        exc.error_type
                        if isinstance(exc, ChemQLSignal)
                        else "ChemQLError"
                        if isinstance(exc, ChemQLError)
                        else type(exc).__name__
                    )
                    if sections["fix"]:
                        process_lines(sections["fix"])
                    elif not isinstance(exc, ChemQLSignal):
                        raise
            finally:
                try:
                    if sections["cleanup"]:
                        process_lines(sections["cleanup"])
                finally:
                    _CHEMQL_RISK_DEPTH = max(0, _CHEMQL_RISK_DEPTH - 1)
            i = end + 1
            continue

        signal_match = re.fullmatch(r"signal\s+(.+)", stripped, re.IGNORECASE)
        if signal_match:
            raise ChemQLSignal(evaluate_python(signal_match.group(1)))
        warn_match = re.fullmatch(r"warn\s+(.+)", stripped, re.IGNORECASE)
        if warn_match:
            warning = evaluate_python(warn_match.group(1))
            python_globals["warnings"] = warning

            if not SUPPRESS_WARNINGS:
                message = f"Warning on line {i + 1}: {warning}"
                print(message if NO_ANSI else f"\033[33m{message}\033[0m")

            i += 1
            continue

        # Definitions are processed in source order and affect only later lines.
        define_match = re.fullmatch(r"define\s+(" + _DEFINITION_NAME + r")\s+(.+)", stripped)
        if define_match and not stripped.endswith("{}"):
            DEFINITIONS[define_match.group(1)] = define_match.group(2)
            i += 1
            continue

        remove_definition = re.fullmatch(r"remove\s+definition\s+@?(" + _DEFINITION_NAME + r")", stripped, re.IGNORECASE)
        if remove_definition:
            DEFINITIONS.pop(remove_definition.group(1), None)
            i += 1
            continue
        remove_macro = re.fullmatch(r"remove\s+macro\s+@?(" + _DEFINITION_NAME + ")", stripped, re.IGNORECASE)
        if remove_macro:
            MACROS.pop(remove_macro.group(1), None)
            i += 1
            continue

        if stripped.casefold() == "definitions":
            if DEFINITIONS:
                for name, value in DEFINITIONS.items():
                    print(f"@{name} = {value}")
            else:
                print("No definitions.")
            i += 1
            continue
        if stripped.casefold() == "macros":
            if MACROS:
                for name, value in MACROS.items():
                    print(f"@{name} = {value}")
            else:
                print("No macros.")
            i += 1
            continue

        # Function definitions use `func NAME ... endfunc`.
        static_function = False
        function_source = stripped
        if re.match(r"^static\s+func\s+", function_source, re.IGNORECASE):
            static_function = True
            function_source = re.sub(r"^static\s+func\s+", "func ", function_source, count=1, flags=re.IGNORECASE)
        elif re.match(r"^func\s+static\s+", function_source, re.IGNORECASE):
            static_function = True
            function_source = re.sub(r"^func\s+static\s+", "func ", function_source, count=1, flags=re.IGNORECASE)
        function_match = re.fullmatch(
            r"func\s+(" + _FUNCTION_NAME + r")"
            r"(?:\{(.*)\})?",
            function_source,
            re.IGNORECASE,
        )
        if function_match:
            name = function_match.group(1)
            parameters_defined = function_match.group(2) is not None
            parameters = _parse_function_parameters(function_match.group(2) or "")
            if _CURRENT_NAMESPACE is not None and "::" not in name and "." not in name:
                name = _CURRENT_NAMESPACE._chemql_name + "::" + name # type: ignore
            end = i + 1
            while end < len(lines) and lines[end].strip().casefold() != "endfunc":
                end += 1
            if end >= len(lines):
                raise SyntaxError((f"Missing `endfunc` for function `{name}`" if NO_ANSI else f"Missing `endfunc` for function \033[1m{name}\033[22m"))
            FUNCTIONS[name] = {
                "body": [_expand_definitions(source_line) for source_line in lines[i + 1:end]],
                "static": static_function,
                "parameters": parameters,
                "parameters_defined": parameters_defined,
            }
            if _CURRENT_NAMESPACE is not None and "::" in name and "." not in name:
                member_name = name.rsplit("::", 1)[-1]
                def _namespace_function(*args, _function_name=name, **kwargs):
                    return _call_function_with_values(
                        _function_name, args, kwargs
                    )
                _CURRENT_NAMESPACE._set_member(member_name, _namespace_function, _CURRENT_VISIBILITY == "public")
            if "." in name:
                owner_name, method_name = name.split(".", 1)
                owner = STRUCTS.get(owner_name)
                if owner is None:
                    raise NameError((f"Cannot define method `{name}`: struct `{owner_name}` does not exist" if NO_ANSI else f"Cannot define method `{name}`: struct \033[1m{owner_name}\033[22m does not exist"))
                def _make_struct_method(function_name):
                    def _method(instance, *args, **kwargs):
                        had_this = "this" in python_globals
                        old_this = python_globals.get("this")
                        python_globals["this"] = instance
                        try:
                            return _call_function_with_values(
                                function_name, args, kwargs
                            )
                        finally:
                            if had_this:
                                python_globals["this"] = old_this
                            else:
                                python_globals.pop("this", None)
                    return _method
                method_callable = _make_struct_method(name)
                if static_function:
                    def _make_static_method(function_name):
                        def _static_method(*args):
                            temporary_names = []
                            try:
                                for arg in args:
                                    temp_name = "__chemql_static_arg_" + uuid.uuid4().hex
                                    python_globals[temp_name] = arg
                                    temporary_names.append(temp_name)
                                return _call_function(function_name, temporary_names)
                            finally:
                                for temp_name in temporary_names:
                                    python_globals.pop(temp_name, None)
                        return staticmethod(_static_method)
                    method_callable = _make_static_method(name)
                setattr(owner, method_name, method_callable)
            i = end + 1
            continue

        # `define NAME{}` introduces a source-generating macro.
        macro_match = re.fullmatch(r"define\s+(" + _DEFINITION_NAME + r")\s*\{\s*\}", stripped)
        if macro_match:
            name = macro_match.group(1)
            end = i + 1
            while end < len(lines) and lines[end].strip().casefold() != "enddefine":
                end += 1
            if end >= len(lines):
                raise SyntaxError((f"Missing `enddefine` for macro `{name}`" if NO_ANSI else f"Missing `enddefine` for macro \033[1m{name}\033[22m"))
            MACROS[name] = [_expand_definitions(source_line) for source_line in lines[i + 1:end]]
            i = end + 1
            continue

        # Multiline comments can start/end within a line, but markers inside
        # quoted strings are ordinary text. Keep any code surrounding a comment.
        comment_start = _find_unquoted_marker(raw_line, "///")
        if comment_start >= 0:
            prefix = raw_line[:comment_start]
            same_line_end = _find_unquoted_marker(raw_line, "///", comment_start + 3)
            if same_line_end >= 0:
                suffix = raw_line[same_line_end + 3:]
                lines[i] = prefix + suffix
                if not lines[i].strip():
                    i += 1
                    continue
                raw_line = lines[i]
                stripped = raw_line.strip()
            else:
                close_line = i + 1
                close_pos = -1
                while close_line < len(lines):
                    close_pos = _find_unquoted_marker(lines[close_line], "///")
                    if close_pos >= 0:
                        break
                    close_line += 1
                if close_line >= len(lines):
                    raise SyntaxError(("Missing closing `///` for multiline comment" if NO_ANSI else "Missing closing \033[1m///\033[22m for multiline comment"))
                suffix = lines[close_line][close_pos + 3:]
                lines[i] = prefix
                del lines[i + 1:close_line + 1]
                if suffix.strip():
                    lines.insert(i + 1, suffix)
                if not prefix.strip():
                    if suffix.strip():
                        i += 1
                    else:
                        continue
                else:
                    raw_line = prefix
                    stripped = prefix.strip()

        # Multiline Python block. Closing delimiter must be alone on a line;
        # this avoids mistaking valid expressions such as [[4]]] for a close.
        if stripped == "[[[":
            body = []
            i += 1
            while i < len(lines) and lines[i].strip() != "]]]":
                body.append(lines[i])
                i += 1
            if i >= len(lines):
                raise SyntaxError(("Missing closing `]]]` for Python block" if NO_ANSI else "Missing closing \033[1m]]]\033[22m for Python block"))
            body = [_expand_definitions(source_line) for source_line in body]
            code = "\n".join(body)
            captured = io.StringIO()
            try:
                with contextlib.redirect_stdout(captured):
                    value = evaluate_python(code)

                # Python names declared inside a package's Python block must
                # also belong to that package's private namespace. Otherwise
                # a ChemQL function such as `GUI::addButton` cannot resolve
                # `_gui_add_button` when it executes in the package context.
                if _CURRENT_NAMESPACE is not None:
                    try:
                        python_module = ast.parse(code, mode="exec")
                        declared_names = set()

                        def collect_target_names(target):
                            if isinstance(target, ast.Name):
                                declared_names.add(target.id)
                            elif isinstance(target, (ast.Tuple, ast.List)):
                                for element in target.elts:
                                    collect_target_names(element)

                        for node in python_module.body:
                            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                                declared_names.add(node.name)
                            elif isinstance(node, ast.Import):
                                for alias in node.names:
                                    declared_names.add(alias.asname or alias.name.split(".")[0])
                            elif isinstance(node, ast.ImportFrom):
                                for alias in node.names:
                                    if alias.name != "*":
                                        declared_names.add(alias.asname or alias.name)
                            elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                                for target in targets:
                                    collect_target_names(target)

                        for declared_name in declared_names:
                            if declared_name in python_globals:
                                _CURRENT_NAMESPACE._set_member(
                                    declared_name,
                                    python_globals[declared_name],
                                    _CURRENT_VISIBILITY == "public",
                                )
                    except (SyntaxError, AttributeError):
                        # The Python block already executed successfully; name
                        # capture is best-effort and must not mask its result.
                        pass

                output = captured.getvalue()
                if value is not None:
                    output += str(value)
                if output:
                    output = strip_ansi(output) if NO_ANSI else output
                    print(output, end="" if output.endswith("\n") else "\n")
                _record_execution("[[[\n" + code + "\n]]]", output, True)
            except Exception as exc:
                message = f"\033[31mError on line {i + 1}: {exc}\033[0m"
                _record_execution("[[[\n" + code + "\n]]]", message, False)
                raise RuntimeError(f"Line {i + 1}: {exc}") from exc
            i += 1
            continue

        # Multiline terminal block, sent as one script to the persistent shell.
        if stripped in {"```", "```bash", "```sh", "```cmd", "```terminal"}:
            body = []
            i += 1
            while i < len(lines) and lines[i].strip() != "```":
                body.append(lines[i])
                i += 1
            if i >= len(lines):
                raise SyntaxError(("Missing closing ``` for terminal block" if NO_ANSI else "Missing closing \033[1m```\033[22m for terminal block"))
            body = [_expand_definitions(source_line) for source_line in body]
            command = "\n".join(body)
            result = run_shell_command(command)
            result = strip_ansi(result) if NO_ANSI else result
            # POSIX PTY commands stream output live. Never print their returned
            # capture a second time; Windows pipe mode still needs normal printing.
            if result and not _shell_output_streamed:
                print(result)
            _record_execution("```\n" + command + "\n```", result, not result.startswith("Shell error:"))
            globals()["_shell_output_streamed"] = False
            i += 1
            continue

        top_level_statement = remove_comments(_expand_definitions(raw_line)).strip()
        # ChemQL package loading is separate from Python imports.
        load_statement = top_level_statement
        if load_statement == "load" or load_statement.startswith("load "):
            try:
                if _execute_load_statement(load_statement):
                    _record_execution(load_statement, "", True)
                    i += 1
                    continue
            except Exception as exc:
                message = f"\033[31mError on line {i + 1}: {exc}\033[0m"
                _record_execution(load_statement, message, False)
                raise RuntimeError(f"Line {i + 1}: {exc}") from exc

        # Literal definitions are intentionally expanded inside strings too.
        # Directives themselves were handled above, so updates are not retroactive.
        raw_line = _expand_definitions(raw_line)
        line = remove_comments(raw_line).strip()
        if not line:
            i += 1
            continue

        if line == "[endblock]":
            raise SyntaxError(("Unexpected `[endblock]`" if NO_ANSI else "Unexpected \033[1m[endblock]\033[22m"))

        # Existing Python control-flow blocks.
        if is_python_block_header(line):
            end = find_endblock(lines, i + 1)
            body = lines[i + 1:end]
            code = line[1:-1].strip()
            if code.startswith("for "):
                execute_for_block(line, body)
            elif code.startswith("while "):
                execute_while_block(line, body)
            elif code.startswith("if "):
                execute_if_block(line, body)
            else:
                raise SyntaxError((f"Unsupported block `{code}`" if NO_ANSI else f"Unsupported block \033[1m{code}\033[22m"))
            i = end + 1
            continue

        if line == "[break]" or line == "break":
            raise ChemQLBreak()
        if line == "[continue]" or line == "continue" or line == "skip":
            raise ChemQLContinue()
        if line == "view":
            view_periodic_table()
            i += 1
            continue

        algebra_line = _algebra.match_command(line)
        if algebra_line is not None and not _algebra_name_is_taken(line):
            commands = [line]
        else:
            commands = split_commands(line)

        for command in commands:
            command = command.strip()
            if not command:
                continue
            try:
                macro_call = re.fullmatch(r"@(" + _DEFINITION_NAME + r")\s*\{(.*)\}", command, re.DOTALL)
                if macro_call and macro_call.group(1) in MACROS:
                    macro_name = macro_call.group(1)
                    macro_args = _split_function_arguments(macro_call.group(2))
                    expanded_lines = _macro_body_lines(macro_name, macro_args)
                    process_lines(expanded_lines)
                    result = None
                elif command.casefold().startswith("dump "):
                    result = _dump_history(command)
                else:
                    result = process_inline(command)

                rendered = "" if result is None else str(result)
                if result is not None:
                    if NO_ANSI:
                        rendered = strip_ansi(rendered)
                    # PTY-backed backtick commands already stream their output.
                    # Don't echo their captured return value a second time.
                    is_streamed_shell = (
                        os.name != "nt"
                        and len(command) >= 2
                        and command.startswith("`")
                        and command.endswith("`")
                    )
                    if not is_streamed_shell and not _shell_output_streamed:
                        print(rendered)
                # Some commands return formatted errors instead of raising exceptions.
                plain_result = strip_ansi(rendered).lstrip()
                success = not plain_result.startswith("Error:")

                _record_execution(command, rendered, success)
                globals()["_shell_output_streamed"] = False
            except Exception as exc:
                if _CHEMQL_RISK_DEPTH:
                    raise
                message = f"\033[31mError on line {i + 1}: {exc}\033[0m"
                _record_execution(command, message, False)
                raise RuntimeError(f"Line {i + 1}: {exc}") from exc

        i += 1


def normalize_catalysts(values):
    catalysts = []
    seen = set()

    for value in values:
        catalyst = value.strip()
        normalized = catalyst.casefold()
        if catalyst and normalized not in seen:
            catalysts.append(catalyst)
            seen.add(normalized)

    return catalysts


def parse_temperature_setting(value):
    normalized = value.strip().casefold()
    if normalized == "standard":
        return 273.15
    if normalized == "room":
        return 298.15

    match = re.fullmatch(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*(?:°\s*)?(celsius|fahrenheit|kelvin|degc|degf|degk|c|f|k)", normalized)
    if not match:
        raise ValueError(("Temperature must use C, F, or K, or be `standard` or `room`" if NO_ANSI else "Temperature must use C, F, or K, or be \033[1mstandard\033[22m or \033[1mroom\033[22m"))

    temperature = float(match.group(1))
    unit = match.group(2)
    unit = {"celsius": "c", "degc": "c", "fahrenheit": "f", "degf": "f", "kelvin": "k", "degk": "k", "K":"k", "C":"c", "F": "f","k":"k", "c":"c", "f": "f"}[unit]
    if unit == "f":
        temperature = (temperature - 32) * 5 / 9 + 273.15
    elif unit == "c":
        temperature += 273.15

    if temperature < 0:
        raise ValueError("Temperature cannot be below absolute zero")

    return temperature


def parse_pressure_setting(value):
    normalized = value.strip().casefold()
    if normalized == "standard":
        return 100000.0
    if normalized == "room":
        return 101325.0

    match = re.fullmatch(r"([+]?(?:\d+(?:\.\d*)?|\.\d+))\s*(.*?)", normalized)
    if not match:
        raise ValueError("Pressure must be a non-negative value with Pa, N/m^2, bar, or atm units")

    pressure = float(match.group(1))
    unit = re.sub(r"\s+", "", match.group(2)).replace("²", "^2")
    unit_scales = {
        "pa": 1.0, "pascal": 1.0, "pascals": 1.0,
        "kpa": 1_000.0, "mpa": 1_000_000.0,
        "hpa": 100.0, "mbar": 100.0,
        "n/m^2": 1.0, "n/m2": 1.0, "nm^-2": 1.0, "n·m^-2": 1.0,
        "bar": 100_000.0, "mbar": 100.0,
        "atm": 101_325.0, "torr": 101_325.0 / 760, "mmhg": 101_325.0 / 760,
        "psi": 6894.757293168, "kpsi": 6_894_757.293168,
    }
    if unit not in unit_scales:
        raise ValueError("Unsupported pressure unit. Try Pa, kPa, MPa, hPa, bar, atm, torr, mmHg, or psi")

    return pressure * unit_scales[unit]


def _reaction_formula(value):
    normalized = value.casefold()
    for molecule in MOLECULES:
        if molecule.formula.casefold() == normalized:
            return molecule.formula
        if molecule.name.casefold() == normalized or molecule.iupac_name.casefold() == normalized:
            return molecule.formula
    return value


_PREDICTION_CATIONS = (
    ("NH4", 1), ("Li", 1), ("Na", 1), ("K", 1), ("Ag", 1),
    ("Mg", 2), ("Ca", 2), ("Sr", 2), ("Ba", 2), ("Zn", 2), ("Cu", 2),
    ("Fe", 2), ("Hg", 2), ("Pb", 2), ("Al", 3),
)
_PREDICTION_ANIONS = (
    ("NO3", -1), ("SO4", -2), ("CO3", -2), ("PO4", -3),
    ("OH", -1), ("Cl", -1), ("Br", -1), ("I", -1),
)


def _ionic_formula(cation, cation_charge, anion, anion_charge):
    divisor = math.gcd(cation_charge, abs(anion_charge))
    cation_count = abs(anion_charge) // divisor
    anion_count = cation_charge // divisor

    def format_ion(formula, count):
        if count == 1:
            return formula
        if len(_formula_counts(formula)) > 1:
            return f"({formula}){count}"
        return f"{formula}{count}"

    return format_ion(cation, cation_count) + format_ion(anion, anion_count)


def _parse_prediction_salt(formula):
    for cation, cation_charge in _PREDICTION_CATIONS:
        for anion, anion_charge in _PREDICTION_ANIONS:
            if _ionic_formula(
                cation, cation_charge, anion, anion_charge
            ).casefold() == formula.casefold():
                return cation, cation_charge, anion, anion_charge
    return None


def _prediction_salt_solubility(cation, anion):
    if anion == "NO3" or cation in {"Li", "Na", "K", "NH4"}:
        return True
    if anion in {"Cl", "Br", "I"}:
        return cation not in {"Ag", "Pb", "Hg"}
    if anion == "SO4":
        return cation not in {"Ba", "Sr", "Pb", "Ca", "Ag"}
    if anion in {"CO3", "PO4"}:
        return False
    return None


def _rule_prediction(rule_reactants, products, reaction_type, name, assumption):
    try:
        balanced = balance_stoichiometry(rule_reactants, products, reversible=False)
    except ValueError as exc:
        return f"Could not balance predicted products: {exc}"
    candidate = Reaction(
        f"rule-{reaction_type}-{name.lower().replace(' ', '-')}",
        f"{name} (rule-based)",
        reaction_type,
        False,
        balanced.reactants,
        balanced.products,
        {"assumption": assumption},
        assumption + " The equation is a candidate and does not predict rate, yield, or conditions.",
        "ChemQL rule-based predictor",
        equation=balanced.equation.split("\t", 1)[0],
    )
    return ReturnTable({
        "name": [candidate.name],
        "equation": [str(candidate)],
        "source": [candidate.source],
        "notes": [candidate.notes],
    })


def parse_reactants(values):
    counts = {}
    index = 0

    while index < len(values):
        value = values[index]
        if value == "+":
            if index == 0 or index == len(values) - 1 or values[index - 1] == "+" or values[index + 1] == "+":
                raise ValueError("Expected a molecule on both sides of `+`")
            index += 1
            continue
        coefficient = 1

        if value.isdigit():
            coefficient = int(value)
            index += 1
            if index >= len(values):
                raise ValueError("Expected a molecule after its coefficient")
            value = values[index]
        else:
            match = re.match(r"^(\d+)(?=[A-Za-z])", value)
            if match:
                coefficient = int(match.group(1))
                value = value[match.end():]

        if coefficient <= 0 or not value:
            raise ValueError("Reactant coefficients must be positive integers")

        formula = _reaction_formula(value)
        key = formula.casefold()
        counts[key] = counts.get(key, 0) + coefficient
        index += 1

    if not counts:
        raise ValueError("Usage: react <coefficient><molecule> ...")

    return counts


def _reaction_side_counts(participants):
    counts = {}
    for participant in participants:
        formula = participant["molecule"]
        key = formula.casefold()
        counts[key] = counts.get(key, 0) + participant["stoichiometric_coefficient"]
    return counts


def _normalized_stoichiometry(counts):
    divisor = math.gcd(*counts.values()) if counts else 1
    return {formula: coefficient // divisor for formula, coefficient in counts.items()}


def _reaction_conditions_match(reaction):
    conditions = reaction.conditions
    temperature = conditions.get("temperature_k")
    current_temperature = reaction_state["temperature_k"]
    if temperature is not None and current_temperature is not None:
        if abs(current_temperature - temperature) > REACTION_TEMPERATURE_TOLERANCE_K:
            return False

    pressure = conditions.get("pressure_pa")
    current_pressure = reaction_state["pressure_pa"]
    if pressure is not None and current_pressure is not None:
        tolerance = abs(pressure) * REACTION_PRESSURE_TOLERANCE
        if abs(current_pressure - pressure) > tolerance:
            return False

    if not reaction_state["catalysts"]:
        return True
    required_catalysts = {
        item.casefold() for item in conditions.get("catalysts", [])
    }
    available_catalysts = {
        item.casefold() for item in reaction_state["catalysts"]
    }
    return required_catalysts.issubset(available_catalysts)


def _resolve_reaction_product(participant):
    formula = participant["molecule"]
    for molecule in MOLECULES:
        if molecule.formula.casefold() == formula.casefold():
            return molecule

    name = participant.get("name", formula)
    result = fetch_pubchem_molecule(name)
    if result is None:
        result = fetch_pubchem_molecule(formula)
    return result


def react(values):
    try:
        reactants = parse_reactants(values)
    except ValueError as exc:
        return str(exc)

    matches = []
    for reaction in REACTIONS:
        if not _reaction_conditions_match(reaction):
            continue

        forward = _reaction_side_counts(reaction.reactants)
        if reactants == forward:
            matches.append((reaction, reaction.products))
            continue

        if reaction.reversible is True and reactants == _reaction_side_counts(reaction.products):
            matches.append((reaction, reaction.reactants))

    if not matches:
        return "No reaction matches those reactants and the current temperature, pressure, and catalysts"

    if len(matches) > 1:
        names = ", ".join(f"{reaction.name} ({reaction.id})" for reaction, _ in matches[:5])
        return f"Multiple reactions match: {names}"

    reaction, products = matches[0]
    resolved = []
    for product in products:
        molecule = _resolve_reaction_product(product)
        if molecule is None:
            label = product.get("name", product["molecule"])
            return (f"Could not resolve product molecule `{label}` for reaction `{reaction.id}`" if NO_ANSI else f"Could not resolve product molecule \033[1m{label}\033[22m for reaction \033[1m{reaction.id}\033[22m")
        resolved.append((molecule, product["stoichiometric_coefficient"], product.get("phase")))

    if len(resolved) == 1:
        return resolved[0][0]

    return ReturnTable({
        "molecule": [item[0] for item in resolved],
        "stoichiometric_coefficient": [item[1] for item in resolved],
        "phase": [item[2] or "" for item in resolved],
    })


def predict_reaction(values):
    """Suggest stored reactions or apply a small set of explicit reaction rules."""
    if not values:
        return "Usage: predict <coefficient><molecule> ..."
    try:
        reactants = parse_reactants(values)
    except ValueError as exc:
        return str(exc)

    matches = []
    for reaction in REACTIONS:
        if _normalized_stoichiometry(reactants) == _normalized_stoichiometry(
            _reaction_side_counts(reaction.reactants)
        ):
            matches.append(reaction)
        elif reaction.reversible is True and _normalized_stoichiometry(
            reactants
        ) == _normalized_stoichiometry(_reaction_side_counts(reaction.products)):
            matches.append(reaction)
    if matches:
        return ReturnTable({
            "name": [reaction.name for reaction in matches],
            "equation": [str(reaction) for reaction in matches],
            "source": [reaction.source for reaction in matches],
            "notes": [reaction.notes for reaction in matches],
        })

    formulas = {}
    for value in values:
        if value == "+" or value.isdigit():
            continue
        formula = re.sub(r"^\d+(?=[A-Za-z])", "", value)
        formula = _reaction_formula(formula)
        formulas[formula.casefold()] = formula

    acids = {
        "hcl": ("Cl", 1, "hydrochloric acid"),
        "hbr": ("Br", 1, "hydrobromic acid"),
        "hno3": ("NO3", 1, "nitric acid"),
        "h2so4": ("SO4", 2, "sulfuric acid"),
    }
    if len(formulas) == 2:
        for formula in formulas.values():
            salt = _parse_prediction_salt(formula)
            if salt is None or salt[2] != "CO3":
                continue
            acid = next(
                (acids[item] for item in formulas if item in acids),
                None,
            )
            if acid is None:
                continue
            cation, cation_charge, _, _ = salt
            anion, anion_charge, acid_name = acid
            product_salt = _ionic_formula(
                cation, cation_charge, anion, -anion_charge
            )
            return _rule_prediction(
                list(formulas.values()),
                [product_salt, "CO2", "H2O"],
                "gas-evolution",
                f"Carbonate and {acid_name}",
                "Assumes acidification of carbonate releases carbon dioxide.",
            )

    if len(formulas) == 2:
        for metal, charge in (
            ("Li", 1), ("K", 1), ("Na", 1), ("Ca", 2), ("Mg", 2),
            ("Al", 3), ("Zn", 2), ("Fe", 2), ("Sn", 2), ("Pb", 2),
        ):
            acid = next(
                (item for item in formulas if item in {"hcl", "h2so4"}),
                None,
            )
            if acid is None or metal.casefold() not in formulas:
                continue
            anion, anion_charge, acid_name = acids[acid]
            salt = _ionic_formula(metal, charge, anion, -anion_charge)
            return _rule_prediction(
                [formulas[metal.casefold()], formulas[acid]],
                [salt, "H2"],
                "single-displacement",
                f"{metal} and {acid_name}",
                "Assumes a sufficiently active metal reacts with a dilute, non-oxidizing acid.",
            )

    if len(formulas) == 2:
        salts = [(_parse_prediction_salt(formula), formula) for formula in formulas.values()]
        if all(
            salt is not None and salt[2] != "OH"
            for salt, _ in salts
        ):
            (cation_a, charge_a, anion_a, anion_charge_a), _ = salts[0]
            (cation_b, charge_b, anion_b, anion_charge_b), _ = salts[1]
            if cation_a != cation_b and anion_a != anion_b:
                product_a = _ionic_formula(
                    cation_a, charge_a, anion_b, anion_charge_b
                )
                product_b = _ionic_formula(
                    cation_b, charge_b, anion_a, anion_charge_a
                )
                parsed_a = _parse_prediction_salt(product_a)
                parsed_b = _parse_prediction_salt(product_b)
                soluble_a = _prediction_salt_solubility(parsed_a[0], parsed_a[2])
                soluble_b = _prediction_salt_solubility(parsed_b[0], parsed_b[2])
                if soluble_a is False or soluble_b is False:
                    return _rule_prediction(
                        list(formulas.values()),
                        [product_a, product_b],
                        "double-displacement",
                        "Precipitation reaction",
                        "Assumes aqueous solutions; an insoluble salt forms a precipitate.",
                    )
                if soluble_a is True and soluble_b is True:
                    return "No net reaction: all possible products remain soluble."

    if len(formulas) == 2:
        for hydrocarbon in formulas.values():
            try:
                composition = _formula_counts(hydrocarbon)
            except ValueError:
                continue
            carbon_count = composition.get("C", 0)
            if (
                carbon_count < 2
                or composition.get("H") != 2 * carbon_count
                or set(composition) != {"C", "H"}
            ):
                continue
            halogen = next(
                (
                    formula for formula in formulas.values()
                    if formula.casefold() in {"f2", "cl2", "br2", "i2"}
                ),
                None,
            )
            if halogen is None:
                continue
            halogen_element = halogen[:-1]
            product_counts = dict(composition)
            product_counts[halogen_element] = 2
            product = (
                f"C{product_counts['C']}H{product_counts['H']}"
                f"{halogen_element}2"
            )
            return _rule_prediction(
                [hydrocarbon, halogen],
                [product],
                "addition",
                "Halogen addition to an alkene",
                "Assumes the CnH2n hydrocarbon is an alkene and halogen adds across its double bond.",
            )

    rule_specs = [
        ({"h2o2"}, ["H2O2"], ["H2O", "O2"], "decomposition",
         "Hydrogen peroxide decomposition", "Assumes thermal or catalytic decomposition."),
        ({"caco3"}, ["CaCO3"], ["CaO", "CO2"], "decomposition",
         "Calcium carbonate decomposition", "Assumes strong heating of calcium carbonate."),
        ({"nahco3"}, ["NaHCO3"], ["Na2CO3", "CO2", "H2O"], "decomposition",
         "Sodium bicarbonate decomposition", "Assumes thermal decomposition."),
        ({"kclo3"}, ["KClO3"], ["KCl", "O2"], "decomposition",
         "Potassium chlorate decomposition", "Assumes thermal decomposition, typically with a catalyst."),
        ({"hcl", "naoh"}, ["HCl", "NaOH"], ["NaCl", "H2O"], "neutralization",
         "Hydrochloric acid and sodium hydroxide neutralization",
         "Assumes complete acid-base neutralization."),
        ({"hcl", "koh"}, ["HCl", "KOH"], ["KCl", "H2O"], "neutralization",
         "Hydrochloric acid and potassium hydroxide neutralization",
         "Assumes complete acid-base neutralization."),
        ({"hno3", "naoh"}, ["HNO3", "NaOH"], ["NaNO3", "H2O"], "neutralization",
         "Nitric acid and sodium hydroxide neutralization",
         "Assumes complete acid-base neutralization."),
        ({"hno3", "koh"}, ["HNO3", "KOH"], ["KNO3", "H2O"], "neutralization",
         "Nitric acid and potassium hydroxide neutralization",
         "Assumes complete acid-base neutralization."),
        ({"h2so4", "naoh"}, ["H2SO4", "NaOH"], ["Na2SO4", "H2O"], "neutralization",
         "Sulfuric acid and sodium hydroxide neutralization",
         "Assumes complete acid-base neutralization."),
        ({"h2so4", "koh"}, ["H2SO4", "KOH"], ["K2SO4", "H2O"], "neutralization",
         "Sulfuric acid and potassium hydroxide neutralization",
         "Assumes complete acid-base neutralization."),
        ({"h3po4", "naoh"}, ["H3PO4", "NaOH"], ["Na3PO4", "H2O"], "neutralization",
         "Phosphoric acid and sodium hydroxide neutralization",
         "Assumes complete neutralization to the normal phosphate salt."),
        ({"h2so4", "al(oh)3"}, ["H2SO4", "Al(OH)3"], ["Al2(SO4)3", "H2O"],
         "neutralization", "Sulfuric acid and aluminum hydroxide neutralization",
         "Assumes complete acid-base neutralization."),
        ({"na2co3", "hcl"}, ["Na2CO3", "HCl"], ["NaCl", "CO2", "H2O"],
         "gas-evolution", "Carbonate and hydrochloric acid",
         "Assumes acidification of carbonate releases carbon dioxide."),
        ({"nh4cl", "naoh"}, ["NH4Cl", "NaOH"], ["NaCl", "NH3", "H2O"],
         "gas-evolution", "Ammonium chloride and sodium hydroxide",
         "Assumes strong-base treatment releases ammonia."),
        ({"cao", "h2o"}, ["CaO", "H2O"], ["Ca(OH)2"], "synthesis",
         "Calcium oxide hydration", "Assumes hydration of calcium oxide."),
        ({"zn", "cuso4"}, ["Zn", "CuSO4"], ["ZnSO4", "Cu"],
         "single-displacement", "Zinc displacement of copper",
         "Assumes aqueous copper sulfate; zinc displaces copper."),
    ]
    for required, rule_reactants, products, reaction_type, name, assumption in rule_specs:
        if set(formulas) != required:
            continue
        return _rule_prediction(
            rule_reactants, products, reaction_type, name, assumption
        )

    no_reaction_notes = {
        frozenset(("cu", "hcl")):
            "No reaction predicted under ordinary conditions: copper does not displace hydrogen from non-oxidizing hydrochloric acid.",
        frozenset(("ag", "cuso4")):
            "No reaction predicted under ordinary aqueous conditions: silver does not displace copper from copper sulfate.",
    }
    no_reaction = no_reaction_notes.get(frozenset(formulas))
    if no_reaction:
        return no_reaction

    halogens = {
        "f2": ("F2", "HF"),
        "cl2": ("Cl2", "HCl"),
        "br2": ("Br2", "HBr"),
        "i2": ("I2", "HI"),
    }
    if (
        len(formulas) == 2
        and "h2" in formulas
        and len(set(formulas) & set(halogens)) == 1
    ):
        halogen = next(formula for formula in formulas if formula in halogens)
        halogen_formula, product_formula = halogens[halogen]
        rule_reactants = ["H2", halogen_formula]
        products = [product_formula]
        try:
            balanced = balance_stoichiometry(rule_reactants, products, reversible=False)
        except ValueError as exc:
            return f"Could not balance predicted products: {exc}"
        candidate = Reaction(
            f"rule-hydrogen-halogen-{halogen}",
            "Hydrogen-halogen synthesis (rule-based)",
            "synthesis",
            False,
            balanced.reactants,
            balanced.products,
            {"assumption": "direct combination of hydrogen and a halogen"},
            "Assumes direct combination. This candidate does not predict reaction rate, yield, or conditions.",
            "ChemQL rule-based predictor",
            equation=balanced.equation.split("\t", 1)[0],
        )
        return ReturnTable({
            "name": [candidate.name],
            "equation": [str(candidate)],
            "source": [candidate.source],
            "notes": [candidate.notes],
        })

    oxygen = next((formula for formula in reactants if formula.casefold() == "o2"), None)
    fuels = [formula for formula in reactants if formula.casefold() != "o2"]
    if oxygen is None or len(fuels) != 1:
        return "No supported prediction rule matches these reactants"

    fuel = _reaction_formula(fuels[0])
    for token in values:
        if token.isdigit():
            continue
        token_formula = re.sub(r"^\d+(?=[A-Za-z])", "", token)
        candidate = _reaction_formula(token_formula)
        if candidate.casefold() == fuels[0]:
            fuel = candidate
            break
    try:
        composition = _formula_counts(fuel)
    except ValueError as exc:
        return f"Cannot evaluate prediction rule: {exc}"
    if not {"C", "H"}.issubset(composition) or set(composition) - {"C", "H", "O"}:
        return "No supported prediction rule matches these reactants"
    try:
        balanced = balance_stoichiometry([fuel, "O2"], ["CO2", "H2O"], reversible=False)
    except ValueError as exc:
        return f"Could not balance predicted products: {exc}"

    candidate = Reaction(
        "rule-complete-combustion",
        "Complete combustion (rule-based)",
        "combustion",
        False,
        balanced.reactants,
        balanced.products,
        {"assumption": "complete combustion"},
        "Hypothesis from a general formula rule; assumes complete combustion and "
        "does not predict kinetics, selectivity, or yield.",
        "ChemQL built-in rule",
        equation=balanced.equation.split("\t", 1)[0],
    )
    return ReturnTable({
        "name": [candidate.name],
        "equation": [str(candidate)],
        "source": [candidate.source],
        "notes": [candidate.notes],
    })


def current_conditions():
    temperature = reaction_state["temperature_k"]
    pressure = reaction_state["pressure_pa"]
    catalysts = reaction_state["catalysts"]

    temperature_text = f"{temperature:g} K" if temperature is not None else "Not Set"
    pressure_text = f"{pressure:g} Pa" if pressure is not None else "Not Set"
    catalysts_text = ", ".join(catalysts) if catalysts else "Not Set"

    return (
        f"Temperature: {temperature_text}\n"
        f"Pressure: {pressure_text}\n"
        f"Catalysts: {catalysts_text}"
    )


def execute(arguments, query_text=None, positions=None):
    global current_source

    if not arguments:
        return

    # Package installation is available both as a terminal CLI subcommand
    # (`chemql install NAME`) and from inside the interactive ChemQL prompt
    # (`install NAME [--version VERSION]`).
    if arguments[0].lower() == "install":
        if len(arguments) < 2:
            return "Usage: install PACKAGE [--version VERSION]"
        package_name = arguments[1]
        package_version = None
        index = 2
        while index < len(arguments):
            option = arguments[index]
            if option == "--version" and index + 1 < len(arguments):
                package_version = arguments[index + 1]
                index += 2
            else:
                return f"Usage: install PACKAGE [--version VERSION] (unexpected argument: {option})"
        output = io.StringIO()
        try:
            with contextlib.redirect_stdout(output):
                status = _download_package(package_name, package_version)
        except (RuntimeError, OSError, ValueError, KeyError, tarfile.TarError, json.JSONDecodeError) as exc:
            return format_error(f"Install failed: {exc}", query_text)
        message = output.getvalue().strip()
        if status != 0 and not message:
            message = f"Installation of {package_name} failed."
        return message or f"Installed {package_name}."
    if arguments[0].lower() == "balance":
        try:
            return _execute_balance_command(
                query_text.replace("< - >", "<->").replace("- >", "->").replace("<= >", "<->").replace("=  >", "->") if query_text is not None else shlex.join(arguments).replace("'<' - '>'", "<->").replace("- '>'", "->").replace("'<=' '>'", "<->").replace("= '>'", "->")
            )
        except ValueError as exc:
            return format_error(str(exc), query_text)

    if arguments[0].lower() in {"help", "?"}:
        if len(arguments) == 1:
            return HELP + "\n\nFor built-in function documentation, try `help{read_csv}` or `help read_csv`."
        return _help_text(" ".join(arguments[1:]))

    if arguments[0].lower() == "sorry":
        return "\033[34mIt's ok, everybody makes mistakes👌\033[0m"
    
    if arguments[0].lower() == "view":
        view_periodic_table()
        return "Check your browser to view periodic table"

    if arguments[0].lower() == "version":
        return __version__
    if arguments[0].lower() == "exit":
        return sys.exit(0)
    if arguments[0].lower() == "definitions":
        return "\n".join([f"@{name} = {value}" for name, value in DEFINITIONS.items()]) if DEFINITIONS else "No definitions."
        
    if arguments[0].lower() == "macros":
        return "\n".join([f"@{name} = {value}" for name, value in MACROS.items()]) if MACROS else "No macros."
    
    if arguments[0] == "conditions":
        if len(arguments) != 1:
            return "Usage: conditions"
        return current_conditions()

    if arguments[0] == "set":
        if len(arguments) < 2:
            return "Usage: set temperature|pressure|catalysts <value>"

        setting = arguments[1].lower()
        values = arguments[2:]

        if setting == "temperature":
            if len(values) != 1:
                return "Usage: set temperature <valueC|valueF|valueK|standard|room>"

            try:
                reaction_state["temperature_k"] = parse_temperature_setting(values[0])
            except ValueError as exc:
                return str(exc)

            return f"Temperature set to {reaction_state['temperature_k']:.2f} K"

        if setting == "pressure":
            if len(values) != 1:
                return "Usage: set pressure <valuePa|valueN/m^2|valuebar|valueatm|standard|room>"

            try:
                reaction_state["pressure_pa"] = parse_pressure_setting(values[0])
            except ValueError as exc:
                return str(exc)

            return f"Pressure set to {reaction_state['pressure_pa']:g} Pa"

        if setting == "catalysts":
            reaction_state["catalysts"] = normalize_catalysts(values)
            if not reaction_state["catalysts"]:
                return "Catalysts cleared"
            return f"Catalysts set to {', '.join(reaction_state['catalysts'])}"

        return (f"Unknown reaction setting `{setting}`" if NO_ANSI else f"Unknown reaction setting \033[1m{setting}\033[22m")

    if arguments[0] == "add" and len(arguments) >= 2 and arguments[1].lower() == "catalyst":
        if len(arguments) < 3:
            return 'Usage: add catalyst "name"'

        catalyst = " ".join(arguments[2:]).strip()
        current = reaction_state["catalysts"]
        if catalyst and catalyst.casefold() not in {item.casefold() for item in current}:
            current.append(catalyst)
        return f"Catalysts: {', '.join(current)}" if current else "Catalysts cleared"

    if arguments[0] == "remove" and len(arguments) >= 2 and arguments[1].lower() in {"catalyst", "calatyst"}:
        if len(arguments) < 3:
            return 'Usage: remove catalyst "name"'

        catalyst = " ".join(arguments[2:]).strip()
        reaction_state["catalysts"] = [
            item for item in reaction_state["catalysts"]
            if item.casefold() != catalyst.casefold()
        ]
        return f"Catalysts: {', '.join(reaction_state['catalysts'])}" if reaction_state["catalysts"] else "Catalysts cleared"

    if arguments[0] == "react":
        return react(arguments[1:])
    if arguments[0] == "predict":
        return predict_reaction(arguments[1:])

    # Convenience aliases for very common lookups.
    # These are syntactic sugar for normal search queries.
    if arguments[0] == "findel":
        if len(arguments) < 2:
            return "Usage: findel <name-or-symbol> [return <attribute> ...]"

        value = arguments[1]
        
        return_attributes = None
        if "return" in arguments[2:]:
            return_index = arguments.index("return", 2)
            return_attributes = arguments[return_index + 1:]

            if not return_attributes:
                return "Usage: findel <name-or-formula> return <attribute> ..."

            for attribute in return_attributes:
                if attribute not in elementKeys:
                    return (f"There is no key `{attribute}`" if NO_ANSI else f"There is no key \033[1m{attribute}\033[22m")

            if return_index != 2:
                return "Usage: findel <name-or-formula> [return <attribute> ...]"

        elif len(arguments) > 2:
            return "Usage: findel <name-or-formula> [return <attribute> ...]"

        if return_attributes is not None:
            return execute(
                ["search", "elements", "name", "like", value, "or", "symbol", "like", value, "return", *return_attributes]
            )
        else:
            return execute(
                ["search", "elements", "name", "like", value, "or", "symbol", "like", value]
            )

    if arguments[0] == "findmol":
        if len(arguments) < 2:
            return "Usage: findmol <name-or-formula> [return <attribute> ...]"

        value = arguments[1]

        # Optional return clause
        return_attributes = None

        if "return" in arguments[2:]:
            return_index = arguments.index("return", 2)
            return_attributes = arguments[return_index + 1:]

            if not return_attributes:
                return "Usage: findmol <name-or-formula> return <attribute> ..."

            for attribute in return_attributes:
                if attribute not in moleculeKeys:
                    return (f"There is no key `{attribute}`" if NO_ANSI else f"There is no key \033[1m{attribute}\033[22m")

            if return_index != 2:
                return "Usage: findmol <name-or-formula> [return <attribute> ...]"

        elif len(arguments) > 2:
            return "Usage: findmol <name-or-formula> [return <attribute> ...]"

        # Search the local dataset first.
        result = execute(
            ["search", "molecules", "name", "like", value, "or", "formula", "like", value]
        )

        if result == [] or result == "No matching item":
            result = fetch_pubchem_molecule(value)

        if result is None:
            return (f"Could not find molecule `{value}`" if NO_ANSI else f"Could not find molecule \033[1m{value}\033[22m")

        if isinstance(result, str) and "PubChem is currently unavailable" in result:
            return result

        if isinstance(result, str) and "could not be found in the recommended sources" in result.lower():
            return result

        # Apply optional projection.
        if return_attributes:
            if isinstance(result, list):
                return project_results(result, return_attributes)

            return ReturnTable({
                attribute: [getattr(result, attribute)]
                for attribute in return_attributes
            })

        return result

    if arguments[0] == "findre":
        if len(arguments) < 2:
            return "Usage: findre <name-or-id> [return <attribute> ...]"

        value = arguments[1]
        return_attributes = None

        if "return" in arguments[2:]:
            return_index = arguments.index("return", 2)
            return_attributes = arguments[return_index + 1:]

            if not return_attributes:
                return "Usage: findre <name-or-id> return <attribute> ..."

            for attribute in return_attributes:
                if attribute not in reactionKeys:
                    return (f"There is no key `{attribute}`" if NO_ANSI else f"There is no key \033[1m{attribute}\033[22m")

            if return_index != 2:
                return "Usage: findre <name-or-id> [return <attribute> ...]"

        elif len(arguments) > 2:
            return "Usage: findre <name-or-id> [return <attribute> ...]"

        result = execute([
            "search", "reactions",
            "name", "like", value,
            "or", "id", "like", value,
            "or", "equation", "like", value,
        ])

        if result == [] or result == "No matching item":
            result = find_reaction(value, external=True)
            if result is None:
                return (f"Could not find reaction `{value}`" if NO_ANSI else f"Could not find reaction \033[1m{value}\033[22m")

        if return_attributes:
            if isinstance(result, list):
                return project_results(result, return_attributes)

            return ReturnTable({
                attribute: [getattr(result, attribute)]
                for attribute in return_attributes
            })

        return result

    if arguments[0] == "clear":
        if len(arguments) != 1:
            return "Usage: clear"

        print("\033[2J\033[H", end="")
        return

    if arguments[0] == "source":
        if len(arguments) != 2:
            return "Usage: source <source>"

        source_name = arguments[1]

        if source_name not in SOURCES:
            return (f"There is no source `{source_name}`" if NO_ANSI else f"There is no source \033[1m{source_name}\033[22m")

        current_source = source_name
        return (f"Source set to `{source_name}`" if NO_ANSI else f"Source set to \033[1m{source_name}\033[22m")

    if arguments[0] == "list":
        if len(arguments) != 2 or arguments[1] != "all":
            return "Usage: list all"

        if current_source is None:
            return list(SOURCES)

        _, keys = SOURCES[current_source]
        return list(keys)

    if arguments[0] == "search":
        i = 1
        mode = "all"

        if i < len(arguments) and arguments[i] in ("first", "last", "all"):
            mode = arguments[i]
            i += 1

        if (
            i + 1 < len(arguments)
            and arguments[i] in SOURCES
            and (
                current_source is None
                or arguments[i + 1] not in operators
            )
        ):
            source_name = arguments[i]
            i += 1
        else:
            source_name = current_source

        if source_name is None:
            return (
                "No source selected. "
                "Specify one, e.g. "+
                ("`search all elements atomic_mass < 100`" if NO_ANSI else "\033[1msearch all elements atomic_mass < 100\033[22m")
            )

        source, keys = SOURCES[source_name]
        if i >= len(arguments):
            return list(source)
        return_attributes = None

        if "return" in arguments[i:]:
            return_index = arguments.index("return", i)
            query_tokens = arguments[i:return_index]
            return_attributes = arguments[return_index + 1:]

            if not return_attributes:
                return format_error("Usage: return <attribute> [<attribute> ...]", query_text)

            for attribute_index, attribute in enumerate(return_attributes):
                if attribute not in keys:
                    absolute_index = return_index + 1 + attribute_index
                    pos, length = error_position(positions, absolute_index) if positions else (None, 1)
                    return format_error(
                        (f"There is no key `{attribute}`" if NO_ANSI else f"There is no key \033[1m{attribute}\033[22m"),
                        query_text,
                        pos,
                        length
                    )
        else:
            query_tokens = arguments[i:]

        try:
            condition, operation_index = parse_query(
                query_tokens,
                source,
                keys,
                positions[i:] if positions else None
            )
        except ChemQLError as e:
            return format_error(str(e), query_text, e.position, e.length)
        except ValueError as e:
            return format_error(str(e))

        results = [item for item in source if condition(item)]

        try:
            results = apply_query_operations(
                results,
                query_tokens[operation_index:],
                keys,
                positions[i + operation_index:] if positions else None
            )
        except ChemQLError as e:
            return format_error(str(e), query_text, e.position, e.length)
        except ValueError as e:
            return format_error(str(e))

        if isinstance(results, int):
            if mode != "all":
                return format_error(("`count` cannot be combined with `first` or `last`" if NO_ANSI else "\033[1mcount\033[22m cannot be combined with \033[1mfirst\033[22m or \033[1mlast\033[22m"))
            if return_attributes is not None:
                return format_error(("`return` cannot be used with `count`" if NO_ANSI else "\033[1mreturn\033[22m cannot be used with \033[1mcount\033[22m"))
            return results

        # `return` is a projection. It intentionally happens after
        # filtering, sorting, limiting, and first/last selection.
        if return_attributes is not None:
            if mode == "first":
                selected = results[:1]
            elif mode == "last":
                selected = results[-1:]
            else:
                selected = results

            if not selected:
                if len(return_attributes) == 1:
                    return []
                return ReturnTable({attribute: [] for attribute in return_attributes})

            return project_results(selected, return_attributes)

        if mode == "first":
            result = results[0] if results else None
        elif mode == "last":
            result = results[-1] if results else None
        else:
            if len(results) == 1:
                result = results[0]
            else:
                result = results

        if result is None:
            return "No matching item"

        return result

    if query_text is not None and positions:
        pos, length = error_position(positions, 0)
        message = f"Unknown command `{arguments[0]}`"
        if _CHEMQL_RISK_DEPTH:
            raise _ChemQLUnknownCommand(message, pos, length)
        return format_error(
            (message if NO_ANSI else f"Unknown command \033[1m{arguments[0]}\033[22m"),
            query_text,
            pos,
            length
        )

    message = f"Unknown command `{arguments[0]}`"
    if _CHEMQL_RISK_DEPTH:
        raise _ChemQLUnknownCommand(message)
    return format_error(message if NO_ANSI else f"Unknown command \033[1m{arguments[0]}\033[22m")


HELP = (
    "\x1b[1;94m╭──────────────────────────────────────────────────────────────────────────────╮\x1b[0m\n"
   f"\x1b[1;94m│\x1b[0m  \x1b[1;96m✦ \x1b[1mChemQL\x1b[0m \x1b[97mv{__version__}\x1b[0m    \x1b[90m│\x1b[0m \x1b[1m\x1b[97mTHE PYTHON CHEMISTRY QUERY LANGUAGE\x1b[0m                    \x1b[1;94m│\x1b[0m\n"
    "\x1b[1;94m│\x1b[0m  \x1b[90mQuery chemistry · automate calculations · build reusable programs\x1b[0m           \x1b[1;94m│\x1b[0m\n"
    "\x1b[1;94m╰──────────────────────────────────────────────────────────────────────────────╯\x1b[0m\n"
    "\n"
    "\x1b[1;93m\x1b[1m▶  QUICK START\x1b[0m\n"
    "  \x1b[92msearch elements ...          \x1b[0m \x1b[90m│\x1b[0m Search the periodic table\n"
    "  \x1b[92msearch molecules ...         \x1b[0m \x1b[90m│\x1b[0m Search molecule records\n"
    "  \x1b[92msearch reactions ...         \x1b[0m \x1b[90m│\x1b[0m Search stored reactions\n"
    "  \x1b[92mfindel \"He\"                  \x1b[0m \x1b[90m│\x1b[0m Find an element\n"
    "  \x1b[92mfindmol \"Water\"              \x1b[0m \x1b[90m│\x1b[0m Find a molecule\n"
    "  \x1b[92mfindre \"Haber process\"       \x1b[0m \x1b[90m│\x1b[0m Find a reaction\n"
    "  \x1b[92mbalance H2 + O2 -> H2O       \x1b[0m \x1b[90m│\x1b[0m Balance a chemical equation\n"
    "  \x1b[92mpredict CH4 O2               \x1b[0m \x1b[90m│\x1b[0m Suggest products from stored data or a documented rule\n"
    "  \x1b[92mhelp  or  ?                  \x1b[0m \x1b[90m│\x1b[0m Display this help message\n"
    "  \x1b[92mhelp{read_csv}               \x1b[0m \x1b[90m│\x1b[0m Show detailed built-in documentation\n"
    "  \x1b[92mhelp{stdlib}                 \x1b[0m \x1b[90m│\x1b[0m List standard-library packages\n"
    "  \x1b[92mhelp{math}                   \x1b[0m \x1b[90m│\x1b[0m Show package documentation\n"
    "  \x1b[92mhelp{math::sqrt}             \x1b[0m \x1b[90m│\x1b[0m Show package function help\n"
    "  \x1b[92mversion                      \x1b[0m \x1b[90m│\x1b[0m Display the installed version\n"
    "  \x1b[92mexit                         \x1b[0m \x1b[90m│\x1b[0m Exit the interactive prompt\n"
    "\n"
    "\x1b[1;93m\x1b[1m◆  CHEMICAL DATA & SEARCH\x1b[0m\n"
    "  \x1b[1;96msearch elements [conditions]  \x1b[0m      \x1b[90m│\x1b[0m Query element data\n"
    "  \x1b[1;96msearch molecules [conditions] \x1b[0m      \x1b[90m│\x1b[0m Query molecule data\n"
    "  \x1b[1;96msearch reactions [conditions] \x1b[0m      \x1b[90m│\x1b[0m Query stored reaction data\n"
    "  \x1b[1;96msource elements|molecules|reactions\x1b[0m \x1b[90m│\x1b[0m Set the current source\n"
    "  \x1b[1;96mlist all                      \x1b[0m      \x1b[90m│\x1b[0m List available fields and sources\n"
    "    \x1b[95msearch elements symbol = \"Fe\" return name symbol number\x1b[0m\n"
    "    \x1b[95msearch molecules molecular_weight < 50 sort molecular_weight limit 10\x1b[0m\n"
    "    \x1b[95msearch reactions reversible = true return name equation source\x1b[0m\n"
    "\n"
    "\x1b[1;93m\x1b[1m◆  FILTERS & LOGIC\x1b[0m\n"
    "  \x1b[1;96m= != > < >= <=               \x1b[0m \x1b[90m│\x1b[0m Comparison operators\n"
    "  \x1b[1;96mlike                         \x1b[0m \x1b[90m│\x1b[0m Case-insensitive wildcard match\n"
    "  \x1b[1;96mlike!                        \x1b[0m \x1b[90m│\x1b[0m Case-sensitive wildcard match\n"
    "  \x1b[1;96mlikep                        \x1b[0m \x1b[90m│\x1b[0m Pattern-based matching\n"
    "  \x1b[1;96mhas                          \x1b[0m \x1b[90m│\x1b[0m Check whether a collection contains an item\n"
    "  \x1b[1;96mand / or                     \x1b[0m \x1b[90m│\x1b[0m Combine conditions\n"
    "    \x1b[95msearch elements number > 10 and number < 20\x1b[0m\n"
    "    \x1b[95msearch molecules name like \"*water*\"\x1b[0m\n"
    "    \x1b[95msearch reactions reactants has \"O2\" and products has \"H2O\"\x1b[0m\n"
    "\n"
    "\x1b[1;93m\x1b[1m◆  RESULT OPERATIONS\x1b[0m\n"
    "  \x1b[92mfirst / last                 \x1b[0m \x1b[90m│\x1b[0m Select the first or last result\n"
    "  \x1b[92msort FIELD [asc|desc]        \x1b[0m \x1b[90m│\x1b[0m Sort matching records\n"
    "  \x1b[92mlimit N                      \x1b[0m \x1b[90m│\x1b[0m Limit the number of results\n"
    "  \x1b[92mcount                        \x1b[0m \x1b[90m│\x1b[0m Count matching records\n"
    "  \x1b[92mreturn FIELD ...             \x1b[0m \x1b[90m│\x1b[0m Choose fields to display\n"
    "  \x1b[92munion / intersection         \x1b[0m \x1b[90m│\x1b[0m Combine result sets\n"
    "    \x1b[95msearch molecules molecular_weight < 20 sort molecular_weight asc limit 5\x1b[0m\n"
    "\n"
    "\x1b[1;93m\x1b[1m◆  REACTIONS & CONDITIONS\x1b[0m\n"
    "  \x1b[1;96mbalance H2 + O2 -> H2O       \x1b[0m \x1b[90m│\x1b[0m Balance an equation\n"
    "  \x1b[1;96mbalance N2 + H2 <-> NH3      \x1b[0m \x1b[90m│\x1b[0m Balance a reversible equation\n"
    "  \x1b[1;96mreact N2 3H2                 \x1b[0m \x1b[90m│\x1b[0m Find a matching stored reaction\n"
    "  \x1b[1;96mpredict CH4 O2               \x1b[0m \x1b[90m│\x1b[0m Suggest a candidate and show its source / assumptions\n"
    "  \x1b[1;96mset temperature 150C         \x1b[0m \x1b[90m│\x1b[0m Set the reaction temperature\n"
    "  \x1b[1;96mset pressure 1atm            \x1b[0m \x1b[90m│\x1b[0m Set the reaction pressure\n"
    "  \x1b[1;96mset catalysts iron zinc      \x1b[0m \x1b[90m│\x1b[0m Set available catalysts\n"
    "  \x1b[1;96mset catalysts                \x1b[0m \x1b[90m│\x1b[0m Clear the catalyst list\n"
    "  \x1b[1;96madd catalyst \"Iron\"          \x1b[0m \x1b[90m│\x1b[0m Add a catalyst\n"
    "  \x1b[1;96mremove catalyst \"Iron\"       \x1b[0m \x1b[90m│\x1b[0m Remove a catalyst\n"
    "  \x1b[1;96mconditions                   \x1b[0m \x1b[90m│\x1b[0m Display current conditions\n"
    "  \x1b[2mTemperature units: K, C, F. Pressure units include Pa, bar, and atm.\x1b[0m\n"
    "\n"
    "\x1b[1;93m\x1b[1m◆  VARIABLES & DEFINITIONS\x1b[0m\n"
    "  \x1b[95mlet answer = 42              \x1b[0m \x1b[90m│\x1b[0m Create or assign a variable\n"
    "  \x1b[95munset answer                 \x1b[0m \x1b[90m│\x1b[0m Remove a variable\n"
    "  \x1b[95mvariables                    \x1b[0m \x1b[90m│\x1b[0m List current variables\n"
    "  \x1b[95mdefine MAX 9                 \x1b[0m \x1b[90m│\x1b[0m Define a literal replacement\n"
    "  \x1b[95m@MAX                         \x1b[0m \x1b[90m│\x1b[0m Use a definition\n"
    "  \x1b[95mdefinitions                  \x1b[0m \x1b[90m│\x1b[0m List definitions\n"
    "  \x1b[95mremove definition MAX        \x1b[0m \x1b[90m│\x1b[0m Remove a definition\n"
    "  \x1b[95mremove macro MAX             \x1b[0m \x1b[90m│\x1b[0m Remove a macro\n"
    "    \x1b[95mdefine MAX 9\x1b[0m\n"
    "    \x1b[95msearch elements number <= @MAX\x1b[0m\n"
    "\n"
    "\x1b[1;93m\x1b[1m◆  FUNCTIONS & MACROS\x1b[0m\n"
    "  \x1b[95mfunc square                  \x1b[0m \x1b[90m│\x1b[0m Start a function definition\n"
    "  \x1b[95mfunc greet{name, age=10}     \x1b[0m \x1b[90m│\x1b[0m Declare named and default parameters\n"
    "  \x1b[95mreturn [\\1 * \\1]             \x1b[0m \x1b[90m│\x1b[0m Return a value using argument \\1\n"
    "  \x1b[95mendfunc                      \x1b[0m \x1b[90m│\x1b[0m Finish a function definition\n"
    "  \x1b[95msquare{5}                    \x1b[0m \x1b[90m│\x1b[0m Call a function\n"
    "  \x1b[95mgreet{age=20, name=\"Sam\"}   \x1b[0m \x1b[90m│\x1b[0m Pass arguments by name\n"
    "  \x1b[95mdefine double{}              \x1b[0m \x1b[90m│\x1b[0m Start a macro definition\n"
    "  \x1b[95menddefine                    \x1b[0m \x1b[90m│\x1b[0m Finish a macro definition\n"
    "  \x1b[95m@double{5}                   \x1b[0m \x1b[90m│\x1b[0m Expand and execute a macro\n"
    "  \x1b[95mmacros                       \x1b[0m \x1b[90m│\x1b[0m List defined macros\n"
    "  \x1b[2mUse `name?` for an optional parameter; `arguments` and `kwarguments` expose call values.\x1b[0m\n"
    "  \x1b[2mPositional placeholders remain available as \\1, \\2, and so on.\x1b[0m\n"
    "\n"
    "\x1b[1;93m\x1b[1m◆  CONTROL FLOW\x1b[0m\n"
    "  \x1b[95mif condition ... endif         \x1b[0m \x1b[90m│\x1b[0m Conditional execution\n"
    "  \x1b[95mif / elif / else / endif       \x1b[0m \x1b[90m│\x1b[0m Branch between conditions\n"
    "  \x1b[95mfor item in iterable ... endfor\x1b[0m \x1b[90m│\x1b[0m Iterate over values\n"
    "  \x1b[95mwhile condition ... endwhile   \x1b[0m \x1b[90m│\x1b[0m Repeat while a condition holds\n"
    "  \x1b[95mbreak / continue               \x1b[0m \x1b[90m│\x1b[0m Control loop execution\n"
    "    \x1b[95mfor i in range(5)\x1b[0m\n"
    "        \x1b[95mlet value = i\x1b[0m\n"
    "    \x1b[95mendfor\x1b[0m\n"
    "  \x1b[2mPython-style blocks are also available: [for ...] ... [endblock].\x1b[0m\n"
    "\n"
    "\x1b[1;93m\x1b[1m◆  ERROR HANDLING\x1b[0m\n"
    "  \x1b[95mrisk ... endrisk             \x1b[0m \x1b[90m│\x1b[0m Run a protected block\n"
    "  \x1b[95mfix                          \x1b[0m \x1b[90m│\x1b[0m Handle an error from the risk block\n"
    "  \x1b[95mcleanup                      \x1b[0m \x1b[90m│\x1b[0m Run cleanup whether successful or not\n"
    "  \x1b[95msignal \"message\"             \x1b[0m \x1b[90m│\x1b[0m Raise a ChemQL signal, latest signal is stored in error\n"
    "  \x1b[95mwarn \"message\"              \x1b[0m \x1b[90m│\x1b[0m Raise a warning, latest warning is stored in warnings\n"
    "  \x1b[95merror                        \x1b[0m \x1b[90m│\x1b[0m Inspect the error type in a fix block\n"
    "    \x1b[95mrisk\x1b[0m\n"
    "        \x1b[95msignal \"Something went wrong\"\x1b[0m\n"
    "    \x1b[95mfix\x1b[0m\n"
    "        \x1b[95mlet handled = error\x1b[0m\n"
    "    \x1b[95mcleanup\x1b[0m\n"
    "        \x1b[95mlet finished = true\x1b[0m\n"
    "    \x1b[95mendrisk\x1b[0m\n"
    "  \x1b[2mThe variable error contains the error type, or None after success.\x1b[0m\n"
    "\n"
    "\x1b[1;93m\x1b[1m◆  STRUCTS & METHODS\x1b[0m\n"
    "  \x1b[95menum Name [from Base] ... endenum\x1b[0m \x1b[90m│\x1b[0m Define named values; omitted values auto-increment\n"
    "  \x1b[95mstruct Name                  \x1b[0m \x1b[90m│\x1b[0m Define a structured data type\n"
    "  \x1b[95mstruct Name from Base        \x1b[0m \x1b[90m│\x1b[0m Inherit from structs, records, or Python classes\n"
    "  \x1b[95mrecord Name [from Base]      \x1b[0m \x1b[90m│\x1b[0m Define a record; records inherit from records\n"
    "  \x1b[95mfunc Type.__add__            \x1b[0m \x1b[90m│\x1b[0m Define an operator method\n"
    "  \x1b[2mEnum members use `Name.MEMBER`; explicit values can be mixed with automatic values.\x1b[0m\n"
    "  \x1b[2mStruct methods can implement custom behaviour and operator overloads.\x1b[0m\n"
    "    \x1b[95menum Levels\x1b[0m\n"
    "        \x1b[95mLOW = 50\x1b[0m\n"
    "        \x1b[95mMEDIUM\x1b[0m\n"
    "        \x1b[95mHIGH\x1b[0m\n"
    "    \x1b[95mendenum\x1b[0m\n"
    "    \x1b[95mstruct Dog from Animal\x1b[0m\n"
    "        \x1b[95mcolor!\x1b[0m\n"
    "    \x1b[95mendstruct\x1b[0m\n"
    "\n"
    "\x1b[1;93m\x1b[1m◆  PYTHON INTEGRATION\x1b[0m\n"
    "  \x1b[1;96m[x = 10]                     \x1b[0m \x1b[90m│\x1b[0m Execute a Python statement\n"
    "  \x1b[1;96m[print(x)]                   \x1b[0m \x1b[90m│\x1b[0m Run Python code\n"
    "  \x1b[1;96m[x * 2]                      \x1b[0m \x1b[90m│\x1b[0m Evaluate a Python expression\n"
    "    \x1b[95m{{ search elements name = \"Hydrogen\" }}\x1b[0m\n"
    "  \x1b[2mEmbedded {{ ... }} queries return results as values.\x1b[0m\n"
    "  Multiline Python blocks:\n"
    "    \x1b[95m[[[\x1b[0m\n"
    "    \x1b[95mfor x in range(3):\x1b[0m\n"
    "    \x1b[95m    print(x)\x1b[0m\n"
    "    \x1b[95m]]]\x1b[0m\n"
    "\n"
    "\x1b[1;93m\x1b[1m◆  SHELL, COMMENTS & COMPOSITION\x1b[0m\n"
    "  \x1b[1;96m`command`                    \x1b[0m \x1b[90m│\x1b[0m Run a system-shell command\n"
    "  \x1b[1;96m```bash ... ```              \x1b[0m \x1b[90m│\x1b[0m Run a multiline shell block\n"
    "  \x1b[1;96m// comment                   \x1b[0m \x1b[90m│\x1b[0m Single-line comment\n"
    "  \x1b[1;96m/// ... ///                  \x1b[0m \x1b[90m│\x1b[0m Multiline comment\n"
    "  \x1b[1;96mcommand1; command2           \x1b[0m \x1b[90m│\x1b[0m Execute multiple commands\n"
    "  \x1b[1;96m\\                            \x1b[0m \x1b[90m│\x1b[0m Continue input on the next line\n"
    "  \x1b[1;96mview                         \x1b[0m \x1b[90m│\x1b[0m Open the periodic-table viewer\n"
    "  \x1b[1;96mclear                        \x1b[0m \x1b[90m│\x1b[0m Clear the terminal\n"
    "\n"
    "\x1b[1;93m\x1b[1m◆  EXECUTION HISTORY\x1b[0m\n"
    "  \x1b[92mdump FILE                     \x1b[0m \x1b[90m│\x1b[0m Export queries and results\n"
    "  \x1b[92mdump all FILE                 \x1b[0m \x1b[90m│\x1b[0m Export all execution records\n"
    "  \x1b[92mdump good FILE                \x1b[0m \x1b[90m│\x1b[0m Export successful executions\n"
    "  \x1b[92mdump bad FILE                 \x1b[0m \x1b[90m│\x1b[0m Export failed executions\n"
    "  \x1b[92mdump all|good|bad queries FILE\x1b[0m \x1b[90m│\x1b[0m Export query text only\n"
    "  \x1b[92mdump all|good|bad results FILE\x1b[0m \x1b[90m│\x1b[0m Export results only\n"
    "\n"
    "\x1b[1;93m\x1b[1m◆  COMMAND-LINE OPTIONS\x1b[0m\n"
    "  \x1b[1;96mchemql                       \x1b[0m \x1b[90m│\x1b[0m Start the interactive prompt\n"
    "  \x1b[1;96mchemql -c \"COMMAND\"          \x1b[0m \x1b[90m│\x1b[0m Execute one command\n"
    "  \x1b[1;96mchemql -f FILE               \x1b[0m \x1b[90m│\x1b[0m Execute a file\n"
    "  \x1b[1;96mchemql --version             \x1b[0m \x1b[90m│\x1b[0m Display version information\n"
    "  \x1b[1;96mchemql --no-ansi             \x1b[0m \x1b[90m│\x1b[0m Disable ANSI styling\n"
    "  \x1b[1;96mchemql -c \"COMMAND\" -o FILE  \x1b[0m \x1b[90m│\x1b[0m Save command output to a file\n"
    "  \x1b[1;96mchemql --upgrade [VERSION]   \x1b[0m \x1b[90m│\x1b[0m Upgrade ChemQL\n"
    "  \x1b[1;96mchemql --force               \x1b[0m \x1b[90m│\x1b[0m Override package-manager protections\n"
    "\n"
    "\x1b[1;93m\x1b[1m◆  PYTHON API\x1b[0m\n"
    "    \x1b[95mfrom chemql import execute_query_text, execute_query\x1b[0m\n"
    "    \x1b[95mresult = execute_query_text('search elements symbol = \"O\"')\x1b[0m\n"
    "  \x1b[2mDistribution: chemql-python · Import and CLI name: chemql\x1b[0m\n"
    "\n"
    "\x1b[1;93m\x1b[1m⚠  SAFETY NOTES\x1b[0m\n"
    "  \x1b[2mPython blocks and shell commands execute real code with your permissions.\x1b[0m\n"
    "  \x1b[2mOnly run code and commands you trust. External lookups require network access.\x1b[0m\n"
    "\n"
    "\x1b[1;94m────────────────────────────────────────────────────────────────────────────────\x1b[0m\n"
   f"\x1b[90mChemQL {__version__} · Type \x1b[92mhelp\x1b[90m for help, or \x1b[92mexit\x1b[90m to quit.\x1b[0m\n"
)


import webbrowser
from pathlib import Path

def view_periodic_table():
    path = Path(__file__).parent / "html" /"periodic_table.html"
    webbrowser.open(path.resolve().as_uri())


_MATH_STYLE_CLASSES = {
    "command": "class:command",
    "math_command": "class:mathcommand", "math_symbol": "class:mathsymbol",
    "math_env": "class:mathenv", "math_function": "class:mathfunction",
    "math_constant": "class:mathconstant", "math_keyword": "class:mathkeyword",
    "math_unknown": "class:mathunknown", "math_dollar": "class:mathdollar",
    "number": "class:number", "operator": "class:operator", "delimiter": "class:delimiter",
}


def _math_tokens(text, start, spans):
    """prompt_toolkit fragments for `text`, styled by the algebra syntax spans."""
    tokens, position = [], start
    for span_start, span_end, kind in sorted(spans):
        if span_start < position:
            continue
        if span_start > position:
            tokens.append(("", text[position:span_start]))
        tokens.append((_MATH_STYLE_CLASSES.get(kind, ""), text[span_start:span_end]))
        position = span_end
    if position < len(text):
        tokens.append(("", text[position:]))
    return tokens


class ChemqlLexer(Lexer):
    """Dynamic syntax highlighting for ChemQL and its interactive objects."""

    COMMANDS = {
        "search", "source", "list", "clear", "exit", "findel", "findmol",
        "findre", "set", "add", "remove", "react", "predict", "balance", "conditions",
        "view", "help", "dump", "version", "return", "union", "intersection",
        "let", "unset", "variables", "macros", "definitions",
        "define", "func", "struct", "record", "enum", "risk", "fix", "cleanup",
        "signal", "import", "remove", "load", "algebra", "sym"
    }
    OPERATORS = {
        "and", "or", "has", "like", "like!", "likep", "sort", "limit",
        "count", "asc", "desc", "in", "not", "is", "arguments"
    }
    CONTROL_WORDS = {
        "if", "elif", "else", "for", "while", "break", "continue", "skip", "endblock",
        "endfor", "endwhile", "endif", "endrisk", "endstruct", "endrecord", "endenum",
        "endfunc", "enddefine", "func", "define", "struct", "record", "risk", "static",
        "fix", "cleanup", "signal", "import", "as", "return", "public", "private",
        "required", "namespace", "endnamespace", "enum", "from", "test", "endtest", "assert"
    }
    CONDITIONS = {
        "temperature", "pressure", "catalyst", "catalysts", "standard", "room",
        "c", "f", "k", "pa", "bar",
    }

    @staticmethod
    def _dynamic_names():
        return {
            "variables": set(CHEMQL_VARIABLES) | {
                name for name in python_globals
                if isinstance(name, str) and not name.startswith("__")
            },
            "structs": set(STRUCTS),
            "records": set(RECORDS),
            "enums": set(ENUMS),
            "functions": set(FUNCTIONS),
            "macros": set(MACROS),
            "definitions": set(DEFINITIONS),
        }

    def lex_document(self, document):
        lines = document.lines
        names = self._dynamic_names()
        function_names = {n.split(".")[-1] for n in names["functions"]}

        def get_line(lineno):
            if lineno >= len(lines):
                return []
            line = lines[lineno]
            tokens = []
            i = 0

            # Leading indentation is kept verbatim for prompt_toolkit.
            while i < len(line) and line[i].isspace():
                start = i
                while i < len(line) and line[i].isspace():
                    i += 1
                tokens.append(("", line[start:i]))

            # Mark declaration names according to the declaration being edited.
            declaration = re.match(
                r"(?:struct|record|enum|func)\s+([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)?)", line[i:], re.I
            )
            macro_declaration = re.match(r"define\s+([A-Za-z_]\w*)\s*\{\s*\}", line[i:], re.I)
            definition_declaration = re.match(r"define\s+([A-Za-z_]\w*)\s+", line[i:], re.I)
            declared_name = None
            declared_style = None
            if declaration:
                prefix = line[i:]
                keyword = prefix.split(None, 1)[0].casefold()
                declared_name = declaration.group(1)
                declared_style = "struct" if keyword == "struct" else "record" if keyword == "record" else "enum" if keyword == "enum" else "function"
            elif macro_declaration:
                declared_name, declared_style = macro_declaration.group(1), "macro"
            elif definition_declaration:
                declared_name, declared_style = definition_declaration.group(1), "definition"

            # `algebra ...` / `sym ...`: the rest of the line is maths, not ChemQL.
            math_spans = _algebra_syntax.line_spans(line)
            if math_spans is not None:
                return _math_tokens(line, i, math_spans)

            while i < len(line):
                ch = line[i]
                if ch.isspace():
                    j = i + 1
                    while j < len(line) and line[j].isspace():
                        j += 1
                    tokens.append(("", line[i:j]))
                    i = j
                    continue
                if ch == "$" and not line.startswith("${", i):
                    # inline maths, e.g. the argument of @someMacro{$\\frac{3}{4}$}
                    close = line.find("$", i + 1)
                    if close > 0:
                        tokens.extend(_math_tokens(line[i:close + 1], 0,
                                                   _algebra_syntax.inline_math_spans(line[i:close + 1])))
                        i = close + 1
                        continue
                if line.startswith("//", i):
                    tokens.append(("class:comment", line[i:]))
                    break
                if line.startswith("///", i):
                    tokens.append(("class:comment", line[i:]))
                    break
                if ch == "`":
                    j = line.find("`", i + 1)
                    j = len(line) - 1 if j < 0 else j
                    tokens.append(("class:terminalcommand", line[i:j + 1]))
                    i = j + 1
                    continue
                if line.startswith("[[[", i) or line.startswith("]]]", i):
                    marker = line[i:i + 3]
                    tokens.append(("class:python", marker))
                    i += 3
                    continue
                if line.startswith("{{", i):
                    j = line.find("}}", i + 2)
                    j = len(line) if j < 0 else j + 2
                    interpolation = line[i:j]
                    tokens.append(("class:interpolation", interpolation[:2]))
                    body = interpolation[2:-2] if interpolation.endswith("}}") else interpolation[2:]
                    for style, value in self.lex_document(Document(body))(0):
                        tokens.append((
                            f"{style} class:interpolation" if style else "class:interpolation",
                            value,
                        ))
                    if interpolation.endswith("}}"):
                        tokens.append(("class:interpolation", "}}"))
                    i = j
                    continue
                if ch in "'\"":
                    quote, j = ch, i + 1
                    while j < len(line):
                        if line[j] == "\\":
                            j += 2
                            continue
                        if line[j] == quote:
                            j += 1
                            break
                        j += 1
                    tokens.append(("class:string", line[i:j]))
                    i = j
                    continue
                if ch == "@":
                    match = re.match(r"@[A-Za-z_]\w*(?:\{[^}$]*\})?", line[i:])
                    if match:
                        value = match.group(0)
                        key = value[1:].split("{", 1)[0]
                        style = "class:macro" if key in names["macros"] else "class:definition" if key in names["definitions"] else "class:operator"
                        tokens.append((style, value))
                        i += len(value)
                        continue
                if ch.isdigit():
                    match = re.match(r"(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", line[i:])
                    value = match.group(0) #type:ignore
                    tokens.append(("class:number", value))
                    i += len(value)
                    continue
                if ch.isalpha() or ch == "_":
                    match = re.match(r"[A-Za-z_]\w*", line[i:])
                    word = match.group(0) #type:ignore
                    folded = word.casefold()
                    style = ""
                    if declared_name and word == declared_name.split(".")[-1]:
                        style = "class:" + declared_style #type:ignore
                        declared_name = None
                    elif not line[:i].strip():
                        style = "class:command" if folded in self.COMMANDS else ""
                    if not style:
                        if word in names["structs"]:
                            style = "class:struct"
                        elif word in names["records"]:
                            style = "class:record"
                        elif word in names["enums"]:
                            style = "class:enum"
                        elif word in names["functions"] or word in function_names:
                            style = "class:function"
                        elif word in names["macros"]:
                            style = "class:macro"
                        elif word in names["definitions"]:
                            style = "class:definition"
                        elif word in names["variables"]:
                            style = "class:variable"
                        elif folded in self.COMMANDS:
                            style = "class:command"
                        elif folded in self.CONTROL_WORDS:
                            style = "class:control"
                        elif word in {"True", "False", "None"}:
                            style = "class:number"
                        elif word in {"print", "len", "str", "int", "float", "range", "enumerate", "zip", "list", "dict", "set", "tuple", "sum", "min", "max", "abs", "type", "isinstance"}:
                            style = "class:python"
                        elif word in SOURCES:
                            style = "class:source"
                        elif folded in self.CONDITIONS:
                            style = "class:condition"
                        elif folded in self.OPERATORS:
                            style = "class:operator"
                        elif word in elementKeys or word in moleculeKeys or word in reactionKeys:
                            style = "class:key"
                    tokens.append((style, word))
                    i += len(word)
                    continue
                operator = next((op for op in ("<->", "**", "//", "!=", ">=", "<=", "==", "+=", "-=", "*=", "/=", "->", "+/-", "±", "=", ">", "<", "+", "-", "*", "/", "%") if line.startswith(op, i)), None)
                if operator:
                    tokens.append(("class:operator", operator))
                    i += len(operator)
                    continue
                tokens.append(("", ch))
                i += 1
            return tokens
        return get_line


def _stdlib_function_names(module_name):
    """Function names of a standard-library module, from loaded namespaces or the help registry."""
    names = set()
    namespace = NAMESPACES.get(module_name)
    if namespace is not None:
        names |= set(namespace._chemql_public)
    entry = _STDLIB_HELP.get(module_name)
    if entry:
        for line in entry[1]:
            match = re.match(r"([A-Za-z_]\w*)\{", line)
            if match:
                names.add(match.group(1))
    return names


def _stdlib_completion_candidates(fragment):
    """Completions for a namespace fragment such as `math::nu` or `sql::fi`."""
    modules = set(_STDLIB_HELP) | {name for name in NAMESPACES if "::" in name or name in _STDLIB_HELP}
    results = set()
    if "::" not in fragment:
        return sorted(m for m in modules if m.startswith(fragment))
    # longest module that the fragment already spells out, e.g. `math::numbers` in `math::numbers::is_p`
    complete = [m for m in modules if fragment.startswith(m + "::")]
    module = max(complete, key=len) if complete else None
    if module is not None:
        remainder = fragment[len(module) + 2:]
        for name in _stdlib_function_names(module):
            if name.startswith(remainder):
                results.add(f"{module}::{name}")
        for other in modules:
            if other.startswith(module + "::") and other.startswith(fragment):
                results.add(other)
    for candidate in modules:
        if candidate.startswith(fragment):
            results.add(candidate)
    return sorted(results)


class ChemqlCompleter(Completer):
    """Context-aware completion for commands and dynamically created objects."""

    COMMANDS = (
        "search", "source", "list", "clear", "return", "exit", "findel", "findmol",
        "findre", "set", "add", "remove", "react", "predict", "balance", "conditions", "version",
        "help", "view", "dump", "let", "unset", "variables", "func", "define", "struct",
        "record", "enum", "risk", "fix", "cleanup", "signal", "import", "definitions", "macros",
        "endfor", "endwhile", "endif", "endrisk", "endstruct", "endrecord", "endenum", "endfunc", "enddefine",
        "test", "endtest", "assert", "load", "algebra", "sym",
    )
    QUERY_OPERATORS = ["=", "!=", ">", "<", ">=", "<=", "like", "like!", "likep", "has", "sort", "limit", "count", "asc", "desc", "return", "and", "or", "union", "intersection"]
    CONTROL_COMPLETIONS = ["if ", "for ", "while ", "endfor", "endwhile", "endif", "risk", "fix", "cleanup", "endrisk", "struct ", "endstruct", "record ", "endrecord", "enum ", "endenum", "func ", "endfunc", "define ", "enddefine"]

    @staticmethod
    def _names():
        variables = set(CHEMQL_VARIABLES) | {
            name for name in python_globals
            if isinstance(name, str) and not name.startswith("__") and name.isidentifier()
        }
        return {
            "variables": variables,
            "structs": ChemqlCompleter._public_namespace_types(STRUCTS),
            "records": ChemqlCompleter._public_namespace_types(RECORDS),
            "enums": ChemqlCompleter._public_namespace_types(ENUMS),
            "python_types": {
                name for name, value in python_globals.items()
                if isinstance(name, str) and isinstance(value, type) and not issubclass(value, Enum)
            },
            "functions": ChemqlCompleter._public_namespace_types(FUNCTIONS),
            "macros": set(MACROS),
            "definitions": set(DEFINITIONS),
        }
    @staticmethod
    def _public_namespace_types(registry):
        visible = set()

        for qualified_name in registry:
            if "::" not in qualified_name:
                visible.add(qualified_name)
                continue

            namespace_name, type_name = qualified_name.rsplit("::", 1)
            namespace = NAMESPACES.get(namespace_name)

            if namespace is not None and type_name in namespace._chemql_public:
                visible.add(qualified_name)

        return visible
    def get_completions(self, document, complete_event):
        text = document.text_before_cursor
        stripped = text.lstrip()
        parts = stripped.split()
        trailing_space = bool(text and text[-1].isspace())
        current = "" if trailing_space or not parts else parts[-1]
        command_words = parts if trailing_space else parts[:-1]
        names = self._names()

        # Namespaced names (math::numbers::is_prime) complete anywhere in a line.
        namespace_fragment = re.search(r"([A-Za-z_]\w*(?:::\w*)+)$", text)
        if namespace_fragment:
            fragment = namespace_fragment.group(1)
            for candidate in _stdlib_completion_candidates(fragment):
                yield Completion(candidate, start_position=-len(fragment))
            return

        def emit(values):
            seen = set()
            for value in values:
                value = str(value)
                key = value.casefold()
                if key not in seen and key.startswith(current.casefold()):
                    seen.add(key)
                    yield Completion(value, start_position=-len(current))

        dynamic = sorted(set().union(*names.values()), key=str.casefold)
        if not command_words:
            yield from emit(list(self.COMMANDS) + self.CONTROL_COMPLETIONS + dynamic)
            return

        command = command_words[0].casefold()
        suggestions = []
        if command in ("load", "import") and len(command_words) == 1:
            suggestions = sorted(set(_STDLIB_HELP) | {p.stem for p in Path(".").glob("*.cql")})
        elif command == "let":
            suggestions = ["name = value"] if len(command_words) == 1 else ["="]
        elif command == "unset":
            suggestions = sorted(names["variables"])
        elif command == "source":
            suggestions = list(SOURCES)
        elif command == "search":
            if len(command_words) == 1:
                suggestions = list(SOURCES)
            elif len(command_words) >= 2 and command_words[1] in SOURCES:
                _, keys = SOURCES[command_words[1]]
                suggestions = list(keys) + self.QUERY_OPERATORS
        elif command == "set":
            if len(command_words) == 1:
                suggestions = ["temperature", "pressure", "catalysts"]
            elif len(command_words) == 2:
                setting = command_words[1].casefold()
                suggestions = {
                    "temperature": ["standard", "room", "0C", "0F", "0K"],
                    "pressure": ["standard", "room", "0Pa", "0N/m^2", "0Nm^-2", "0bar", "1atm"],
                    "catalysts": list(reaction_state["catalysts"]),
                }.get(setting, [])
        elif command in {"add", "remove"}:
            if len(command_words) == 1:
                suggestions = ["catalyst", "definition", "macro"] if command == "remove" else ["catalyst"]
            elif command == "remove" and command_words[1].casefold() == "catalyst":
                suggestions = list(reaction_state["catalysts"])
            elif command == "remove" and command_words[1].casefold() == "definition":
                suggestions = sorted(names["definitions"])
            elif command == "remove" and command_words[1].casefold() == "macro":
                suggestions = sorted(names["macros"])
        elif command == "variables":
            suggestions = sorted(names["variables"])
        elif command == "definitions":
            suggestions = sorted(names["definitions"])
        elif command == "macros":
            suggestions = sorted(names["macros"])
        elif command == "func":
            suggestions = sorted(names["structs"])
        elif command == "struct":
            if len(command_words) >= 3 and command_words[2].casefold() == "from":
                suggestions = sorted(names["structs"] | names["records"] | names["python_types"])
            else:
                suggestions = sorted(names["structs"])
        elif command == "record":
            suggestions = sorted(names["records"])
        elif command == "enum":
            suggestions = sorted(names["enums"])
        elif command in {"print", "return", "unset"}:
            suggestions = sorted(names["variables"])
        elif command in {"risk", "fix", "cleanup", "endrisk", "endstruct", "endrecord", "endenum", "endfunc", "enddefine", "endfor", "endwhile", "endif"}:
            suggestions = self.CONTROL_COMPLETIONS

        # In expressions, Python blocks, attribute access, and function calls,
        # offer all user-defined symbols, not just built-in commands.
        if not suggestions or "{{" in text or text.lstrip().startswith("[") or "." in current:
            suggestions += dynamic
        yield from emit(suggestions)


chemql_style = Style.from_dict({
    "command": "ansicyan",
    "terminalcommand": "ansipurple",
    "comment": "#545454 bold underline",
    "source": "ansiblue",
    "key": "ansimagenta",
    "operator": "ansiyellow",
    "string": "ansigreen",
    "number": "ansimagenta",
    "control": "ansired",
    "python": "ansibrightcyan",
    "condition": "ansibrightyellow",
    "variable": "ansibrightgreen",
    "struct": "ansibrightblue bold",
    "record": "ansicyan bold",
    "enum": "ansimagenta bold",
    "function": "ansiyellow bold",
    "macro": "ansimagenta bold",
    "definition": "ansibrightmagenta",
    "interpolation": "italic",
    "mathcommand": "ansibrightcyan",
    "mathsymbol": "ansibrightmagenta",
    "mathenv": "ansibrightyellow bold",
    "mathfunction": "ansiyellow bold",
    "mathconstant": "ansibrightred",
    "mathkeyword": "ansicyan",
    "mathunknown": "ansired underline",
    "mathdollar": "#888888 bold",
    "delimiter": "#a0a0a0",
})


class _ChemQLField:
    """Field selector used by the fluent Python query API."""
    def __init__(self, query, field):
        self.query = query
        self.field = field

    def condition(self, **conditions):
        operators = {
            "eq": "=", "ne": "!=", "lt": "<", "lte": "<=",
            "gt": ">", "gte": ">=", "like": "like", "likep": "likep",
            "has": "has",
        }
        if len(conditions) != 1:
            raise ValueError("condition() expects exactly one condition, e.g. lt=10")
        name, value = next(iter(conditions.items()))
        if name not in operators:
            raise ValueError(f"Unknown condition {name!r}; use {', '.join(operators)}")
        rendered = shlex.quote(str(value))
        return ChemQLQuery(f"{self.query.query} {self.field} {operators[name]} {rendered}")


class ChemQLQuery:
    """Composable ChemQL query. Use .execute() to evaluate it."""
    def __init__(self, query):
        self.query = str(query).strip()

    def __getattr__(self, field):
        if field.startswith("_"):
            raise AttributeError(field)
        return _ChemQLField(self, field)

    def return_(self, *attributes):
        if not attributes:
            raise ValueError("return_() requires at least one attribute")
        return ChemQLQuery(f"{self.query} return " + " ".join(attributes))

    def execute(self):
        return _execute_query_language_text(self.query)

    def __or__(self, other):
        if not isinstance(other, ChemQLQuery):
            return NotImplemented
        return ChemQLQuery(f"{self.query} union {other.query}")

    def __and__(self, other):
        if not isinstance(other, ChemQLQuery):
            return NotImplemented
        return ChemQLQuery(f"{self.query} intersection {other.query}")

    def __str__(self):
        return (f"Query of `{self.query}`" if NO_ANSI else f"Query of \033[1m{self.query}\033[22m")

    def __repr__(self):
        return str(self)


def search(source):
    """Create a native Python API query, e.g. search('elements')."""
    source = str(source).strip()
    if source not in SOURCES:
        raise ValueError(f"Unknown ChemQL source {source!r}; expected one of {', '.join(SOURCES)}")
    return ChemQLQuery(f"search {source}")


def union(x, y):
    """Return the left-to-right union of two ChemQLQuery objects."""
    if not isinstance(x, ChemQLQuery) or not isinstance(y, ChemQLQuery):
        raise TypeError("union() expects two ChemQLQuery objects")
    return x | y


def intersection(x, y):
    """Return the intersection of two ChemQLQuery objects."""
    if not isinstance(x, ChemQLQuery) or not isinstance(y, ChemQLQuery):
        raise TypeError("intersection() expects two ChemQLQuery objects")
    return x & y

PACKAGE_NAME = "chemql-python"

def upgrade_package(version=None, force=False):
    """Upgrade ChemQL, optionally to a specific version."""

    if version is not None:
        # Accept ordinary numeric release versions, optionally with
        # prerelease or post-release suffixes.
        if not re.fullmatch(
            r"\d+(?:\.\d+)*(?:(?:a|b|rc)\d+)?(?:\.post\d+)?(?:\.dev\d+)?",
            version,
            re.IGNORECASE,
        ):
            print(f"Invalid version: {version}", file=sys.stderr)
            return 2

        target = f"{PACKAGE_NAME}=={version}"
        print(f"Installing {target}...")
        if force:
            cmd = [
                sys.executable, "-m", "pip", "install",
                "--force-reinstall", target, "--break-system-packages"
            ]
        else:
            cmd = [
                sys.executable, "-m", "pip", "install",
                "--force-reinstall", target,
            ]
    else:
        print(f"Upgrading {PACKAGE_NAME} to the latest version...")
        if force:
            cmd = [
                sys.executable, "-m", "pip", "install",
                "--upgrade", PACKAGE_NAME, "--break-system-packages"
            ]
        else:
            cmd = [
                sys.executable, "-m", "pip", "install",
                "--upgrade", PACKAGE_NAME,
            ]

    try:
        result = subprocess.run(cmd, check=False)
        if result.returncode != 0:
            print(
                f"Installation failed (exit code {result.returncode}).",
                file=sys.stderr,
            )
            return result.returncode

    except KeyboardInterrupt:
        print("\nUpgrade cancelled.", file=sys.stderr)
        return 130
    except OSError as exc:
        print(f"Could not run pip: {exc}", file=sys.stderr)
        return 1

    print("ChemQL installation completed.")
    return 0


ChemQLQuery.__name__ = "ChemQLQuery"
ChemQLQuery.__qualname__ = "ChemQLQuery"



def _unclosed_expression_delimiters(lines):
    """Return expected closing delimiters for an unfinished expression.

    This scanner is intentionally for REPL continuation only. It recognizes
    ChemQL's {{...}} query delimiters before ordinary braces and ignores
    delimiters inside quoted strings and // comments. The dedicated [[[...]]]
    block is handled separately by the REPL and must not be treated as a stack
    of ordinary square brackets.
    """
    expected = []
    quote = None
    escaped = False
    openers = ("{{", "{", "(", "[")
    closers = ("}}", "}", ")", "]")

    for line in lines:
        i = 0
        while i < len(line):
            ch = line[i]

            if quote is not None:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == quote:
                    quote = None
                i += 1
                continue

            if ch in ("'", '"'):
                quote = ch
                i += 1
                continue

            # ChemQL's single-line comments must not affect delimiter balance.
            if line.startswith("//", i):
                break

            # The triple-bracket multiline Python form is managed elsewhere.
            if line.startswith("[[[", i):
                i += 3
                continue
            if line.startswith("]]]", i):
                i += 3
                continue

            token = next((t for t in openers if line.startswith(t, i)), None)
            if token is not None:
                expected.append({"{{": "}}", "{": "}", "(": ")", "[": "]"}[token])
                i += len(token)
                continue

            token = next((t for t in closers if line.startswith(t, i)), None)
            if token is not None:
                if expected:
                    if expected[-1] != token:
                        raise SyntaxError(
                            f"Mismatched delimiter: expected {expected[-1]!r}, got {token!r}"
                        )
                    expected.pop()
                else:
                    # An unmatched closer belongs to the normal ChemQL parser
                    # to diagnose; it should not cause continuation prompting.
                    return []
                i += len(token)
                continue

            i += 1

        # A single-line string cannot legitimately span REPL input lines in
        # ordinary ChemQL expressions; retain quote state only for completeness.

    return expected



# ---------------------------------------------------------------------------
# ChemQL package manager and project commands
# ---------------------------------------------------------------------------

def _registry_url():
    return "https://chemqlreg.pythonanywhere.com/".rstrip("/")


def _package_root():
    configured = os.environ.get("CHEMQL_PACKAGE_DIR")
    return Path(configured).expanduser() if configured else Path.home() / ".chemql" / "packages"


def _installed_state_path():
    configured = os.environ.get("CHEMQL_INSTALLED_FILE")
    return Path(configured).expanduser() if configured else Path.home() / ".chemql" / "installed.json"


def _read_installed_state():
    path = _installed_state_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Could not read installed package state {path}: {exc}") from exc


def _write_installed_state(state):
    path = _installed_state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def _http_json(url):
    request = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": f"ChemQL/{__version__}"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.loads(response.read(5_000_001).decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read(2048).decode("utf-8", errors="replace")
        raise RuntimeError(f"Registry returned HTTP {exc.code}: {detail or exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Could not connect to ChemQL registry {_registry_url()}: {exc.reason}") from exc
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Registry returned invalid JSON: {exc}") from exc


def _api_object(data):
    if not isinstance(data, dict):
        raise RuntimeError("Unexpected registry response: expected a JSON object.")
    for key in ("package", "data", "result", "release", "version_info", "version_data"):
        if isinstance(data.get(key), dict):
            return data[key]
    return data


def _safe_package_name(name):
    return bool(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name))


def _read_archive_manifest(archive_path):
    with tarfile.open(archive_path, "r:gz") as archive:
        members = archive.getmembers()
        if len(members) > 10000:
            raise RuntimeError("Package archive contains too many entries (limit: 10000).")
        total_size = 0
        manifests = []
        for member in members:
            raw = member.name.replace("\\", "/")
            parts = Path(raw).parts
            if raw.startswith("/") or not parts or any(part == ".." for part in parts) or ":" in parts[0]:
                raise RuntimeError(f"Unsafe path in package archive: {member.name!r}")
            if not (member.isfile() or member.isdir()):
                raise RuntimeError(f"Unsupported archive entry type: {member.name!r}")
            total_size += max(0, member.size)
            if total_size > 100 * 1024 * 1024:
                raise RuntimeError("Package archive is too large (limit: 100 MiB uncompressed).")
            if member.isfile() and Path(raw).name in {"cqlpackage.json", "cqlpackage.toml"}:
                manifests.append(member)
        if not manifests:
            raise RuntimeError("Archive has no cqlpackage.json or cqlpackage.toml manifest.")
        manifests.sort(key=lambda m: (len(Path(m.name).parts), m.name))
        member = manifests[0]
        stream = archive.extractfile(member)
        if stream is None:
            raise RuntimeError("Could not read package manifest.")
        raw = stream.read(1_000_001)
        if len(raw) > 1_000_000:
            raise RuntimeError("Package manifest is too large.")
        if Path(member.name).name == "cqlpackage.json":
            return json.loads(raw.decode("utf-8"))
        try:
            import tomllib
        except ImportError as exc:
            raise RuntimeError("TOML manifests require Python 3.11 or newer.") from exc
        return tomllib.loads(raw.decode("utf-8"))


def _download_package(name, version=None, force_replace=False, allow_unsafe=False):
    if not _safe_package_name(name):
        raise RuntimeError("Invalid package name.")
    base = _registry_url()
    endpoint = f"{base}/api/v1/packages/{urllib.parse.quote(name, safe='')}"
    package_info = _api_object(_http_json(endpoint))
    if version is None:
        release_info = _api_object(_http_json(f"{endpoint}/latest"))
    else:
        release_info = _api_object(_http_json(f"{endpoint}/{urllib.parse.quote(version, safe='')}"))
    if release_info.get("safe") != 1:
        raise RuntimeError("Package was too unsafe to download")
    actual_version = str(release_info.get("version") or release_info.get("version_number") or version or "")
    if not actual_version or not re.fullmatch(r"[A-Za-z0-9.+_-]+", actual_version):
        raise RuntimeError("Registry response did not include a valid package version.")

    install_dir = _package_root() / name / actual_version
    if install_dir.is_dir() and not force_replace:
        print(f"{name} {actual_version} is already installed at {install_dir}")
        return 0

    download_url = f"{endpoint}/{urllib.parse.quote(actual_version, safe='')}/download"
    request = urllib.request.Request(download_url, headers={"User-Agent": f"ChemQL/{__version__}"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            final_url = urllib.parse.urlparse(response.geturl())
            origin_url = urllib.parse.urlparse(base)
            if final_url.scheme not in {"http", "https"} or final_url.netloc != origin_url.netloc:
                raise RuntimeError("Registry redirected the download to an unexpected host.")
            payload = response.read(100 * 1024 * 1024 + 1)
    except urllib.error.HTTPError as exc:
        detail = exc.read(2048).decode("utf-8", errors="replace")
        raise RuntimeError(f"Package download failed (HTTP {exc.code}): {detail or exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Package download failed: {exc.reason}") from exc
    if len(payload) > 100 * 1024 * 1024:
        raise RuntimeError("Package archive exceeds the 100 MiB download limit.")

    _package_root().mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="chemql-install-") as temporary:
        temp = Path(temporary)
        archive_path = temp / "package.tar.gz"
        archive_path.write_bytes(payload)
        actual_digest = hashlib.sha256(payload).hexdigest()
        expected_digest = release_info.get("sha256")
        if isinstance(expected_digest, str) and expected_digest.strip():
            if expected_digest.strip().lower() != actual_digest:
                raise RuntimeError(
                    "Checksum mismatch: the downloaded archive does not match the SHA-256 published by the "
                    f"registry (expected {expected_digest.strip().lower()[:16]}..., got {actual_digest[:16]}...). "
                    "Nothing was installed.")
        report = scan_archive(archive_path)
        if report.findings:
            print(f"Safety scan: {report.summary()}")
            for finding in report.findings[:8]:
                print("  " + finding.format())
            if len(report.findings) > 8:
                print(f"  ... and {len(report.findings) - 8} more (run `chemql scan` on the archive for the full list)")
        if report.counts["critical"] and not allow_unsafe:
            raise RuntimeError(
                "The local safety scan found critical problems in this package, so it was not installed. "
                "Review the findings above; use --allow-unsafe only if you trust the author.")
        manifest = _read_archive_manifest(archive_path)
        manifest_name = str(manifest.get("name", ""))
        manifest_version = str(manifest.get("version", ""))
        if manifest_name.casefold() != name.casefold() or manifest_version != actual_version:
            raise RuntimeError(f"Manifest identity mismatch: expected {name} {actual_version}, got {manifest_name or '(missing)'} {manifest_version or '(missing)'}.")
        stage = temp / "contents"
        stage.mkdir()
        with tarfile.open(archive_path, "r:gz") as archive:
            members = archive.getmembers()
            top_names = {Path(m.name.replace("\\", "/")).parts[0] for m in members if Path(m.name.replace("\\", "/")).parts}
            strip_root = len(top_names) == 1 and all(len(Path(m.name.replace("\\", "/")).parts) > 1 for m in members)
            for member in members:
                raw = member.name.replace("\\", "/")
                parts = Path(raw).parts
                if raw.startswith("/") or not parts or any(part in {"", ".", ".."} for part in parts) or ":" in parts[0]:
                    raise RuntimeError(f"Unsafe path in package archive: {member.name!r}")
                if not (member.isfile() or member.isdir()):
                    raise RuntimeError(f"Unsupported archive entry type: {member.name!r}")
                relative = parts[1:] if strip_root else parts
                if not relative:
                    continue
                target = stage.joinpath(*relative)
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    stream = archive.extractfile(member)
                    if stream is None:
                        raise RuntimeError(f"Could not extract {member.name!r}")
                    with target.open("wb") as output:
                        shutil.copyfileobj(stream, output)
        if not any(stage.rglob("*.cql")):
            raise RuntimeError("Package archive contains no .cql source files.")
        install_dir.parent.mkdir(parents=True, exist_ok=True)
        if install_dir.exists():
            shutil.rmtree(install_dir)
        shutil.move(str(stage), str(install_dir))

    state = _read_installed_state()
    state[name] = {
        "version": actual_version,
        "path": str(install_dir),
        "sha256": hashlib.sha256(payload).hexdigest(),
    }
    _write_installed_state(state)
    print(f"{'Upgraded' if force_replace else 'Installed'} {name} {actual_version}")
    print(f"Location: {install_dir}")
    print(f"Load it in ChemQL with: load {name}")
    return 0


def _package_command(args):
    try:
        if args.subcommand == "install":
            return _download_package(args.name, args.version, allow_unsafe=getattr(args, "allow_unsafe", False))
        if args.subcommand == "upgrade":
            return _download_package(args.name, args.version, force_replace=True, allow_unsafe=getattr(args, "allow_unsafe", False))
        if args.subcommand == "upload":
            return _upload_project()
        if args.subcommand == "search":
            data = _http_json(f"{_registry_url()}/api/v1/search?q={urllib.parse.quote(args.query)}")
            results = data.get("results", data.get("packages", [])) if isinstance(data, dict) else data
            if isinstance(results, dict):
                results = results.get("results", [])
            if not results:
                print("No packages found.")
            for item in results:
                if isinstance(item, dict):
                    print(f"{item.get('name', '?')} {item.get('version', '')} — {item.get('description', '')}")
            return 0
        if args.subcommand == "info":
            data = _api_object(_http_json(f"{_registry_url()}/api/v1/packages/{urllib.parse.quote(args.name, safe='')}"))
            print(json.dumps(data, indent=2, ensure_ascii=False))
            return 0
        if args.subcommand == "list":
            state = _read_installed_state()
            if not state:
                print("No ChemQL packages installed.")
            for name, info in sorted(state.items()):
                print(f"{name} {info.get('version', '?')} — {info.get('path', '')}")
            return 0
        if args.subcommand == "uninstall":
            state = _read_installed_state()
            if args.name not in state:
                print(f"{args.name} is not recorded as installed.")
                return 1
            root = _package_root().resolve()
            package_dir = (_package_root() / args.name).resolve()
            if root not in package_dir.parents:
                raise RuntimeError("Refusing to remove a directory outside the package directory.")
            if package_dir.exists():
                shutil.rmtree(package_dir)
            del state[args.name]
            _write_installed_state(state)
            print(f"Uninstalled {args.name}")
            return 0
        if args.subcommand == "build":
            return _build_project()
        if args.subcommand == "init":
            return _init_project(args.name, args.directory)
    except (RuntimeError, OSError, ValueError, KeyError, tarfile.TarError, json.JSONDecodeError) as exc:
        print(f"ChemQL: {exc}", file=sys.stderr)
        return 1
    return 2

def _upload_project(directory="."):
    root = Path(directory).expanduser().resolve()
    manifest_path = root / "cqlpackage.json"

    if not manifest_path.is_file():
        raise RuntimeError(
            f"No cqlpackage.json found in {root}"
        )

    with manifest_path.open("r", encoding="utf-8") as stream:
        package = json.load(stream)

    if not isinstance(package, dict):
        raise RuntimeError("Invalid package manifest.")

    name = package.get("name")
    version = str(package.get("version", "")).strip()

    if not isinstance(name, str) or not _safe_package_name(name):
        raise RuntimeError("Invalid package name.")

    if not version or not re.fullmatch(r"[A-Za-z0-9.+_-]+", version):
        raise RuntimeError("Invalid package version.")

    archive_path = root / "dist" / f"{name}-{version}.tar.gz"

    if not archive_path.is_file():
        raise RuntimeError(
            f"Package archive not found: {archive_path}\n"
            "Run `chemql build` first."
        )

    payload = archive_path.read_bytes()

    if len(payload) > 10 * 1024 * 1024:
        raise RuntimeError(
            "Package archive exceeds the registry's 10 MB upload limit."
        )

    boundary = "----ChemQL" + os.urandom(16).hex()

    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; '
        f'filename="{archive_path.name}"\r\n'
        f"Content-Type: application/gzip\r\n\r\n"
    ).encode("utf-8")

    body += payload
    body += f"\r\n--{boundary}--\r\n".encode("utf-8")

    endpoint = f"{_registry_url()}/api/v1/upload"

    request = urllib.request.Request(
        endpoint,
        data=body,
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Accept": "application/json",
            "User-Agent": f"ChemQL/{__version__}",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            result = json.loads(response.read(1_000_001))
    except urllib.error.HTTPError as exc:
        try:
            result = json.loads(exc.read(1_000_001))
            message = result.get("error", exc.reason)
        except (json.JSONDecodeError, UnicodeDecodeError):
            message = exc.reason

        raise RuntimeError(
            f"Upload failed (HTTP {exc.code}): {message}"
        ) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(
            f"Could not connect to ChemQL registry: {exc.reason}"
        ) from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise RuntimeError(
            "Registry returned an invalid response."
        ) from exc

    print(f"Published {name} v{version}!")
    print(result.get("message", "Upload successful."))
    return 0

def _build_project(directory="."):
    """Build a ChemQL package without requiring a package-local build.py."""
    root = Path(directory).expanduser().resolve()
    json_manifest = root / "cqlpackage.json"
    toml_manifest = root / "cqlpackage.toml"

    if json_manifest.is_file():
        manifest_path = json_manifest
        with manifest_path.open("r", encoding="utf-8") as stream:
            package = json.load(stream)
    elif toml_manifest.is_file():
        try:
            import tomllib
        except ImportError:
            try:
                import tomli as tomllib # type: ignore
            except ImportError as exc:
                raise RuntimeError(
                    "Building from cqlpackage.toml requires Python 3.11+ or the 'tomli' package."
                ) from exc
        manifest_path = toml_manifest
        with manifest_path.open("rb") as stream:
            package = tomllib.load(stream)
    else:
        raise FileNotFoundError(
            f"No cqlpackage.json or cqlpackage.toml found in {root}"
        )

    if not isinstance(package, dict):
        raise RuntimeError("The package manifest must contain an object/table.")
    name = package.get("name")
    version = str(package.get("version", "")).strip()
    if not isinstance(name, str) or not _safe_package_name(name):
        raise RuntimeError(f"Invalid or missing package name in {manifest_path.name}: {name!r}")
    if not version or version in {".", ".."} or any(c in version for c in "/\\\0"):
        raise RuntimeError(f"Invalid or missing package version in {manifest_path.name}: {version!r}")

    root_name = f"{name}-{version}"
    dist_dir = root / "dist"
    dist_dir.mkdir(parents=True, exist_ok=True)
    archive_path = dist_dir / f"{root_name}.tar.gz"

    excluded_dirs = {
        ".git", ".venv", "venv", "__pycache__", ".pytest_cache",
        ".mypy_cache", ".ruff_cache", "node_modules", "dist", "build",
    }
    excluded_files = {"build.py", ".DS_Store"}
    included = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(root)
        if any(part in excluded_dirs for part in relative.parts):
            continue
        if path.name in excluded_files or path.suffix in {".pyc", ".pyo"}:
            continue
        included.append(path)

    if manifest_path not in included:
        raise RuntimeError("The package manifest was not included in the build.")
    if not any(path.suffix == ".cql" for path in included):
        raise RuntimeError("The package contains no .cql source files.")

    with tarfile.open(archive_path, "w:gz") as archive:
        for path in sorted(included):
            relative = path.relative_to(root)
            archive.add(path, arcname=f"{root_name}/{relative.as_posix()}", recursive=False)

    print(f"Package  : {name}")
    print(f"Version  : {version}")
    print(f"Manifest : {manifest_path.name}")
    print(f"Files    : {len(included)}")
    print(f"Archive  : {archive_path}")
    print("Build successful!")
    return 0


def _init_project(name=None, directory="."):
    package_name = name or Path(directory).expanduser().resolve().name

    if not _safe_package_name(package_name):
        raise RuntimeError(f"Invalid project/package name: {package_name!r}")

    target = Path(directory).expanduser().resolve()
    if name and target == Path(".").resolve():
        target = target / name

    target.mkdir(parents=False, exist_ok=True)

    manifest = target / "cqlpackage.json"
    source = target / f"{package_name}.cql"
    readme = target / "README.md"
    existing = [p.name for p in (manifest, source, readme) if p.exists()]
    if existing:
        raise RuntimeError("Refusing to overwrite existing files: " + ", ".join(existing))
    manifest.write_text(json.dumps({
        "name": package_name, "author": "", "version": "1.0.0",
        "description": f"A ChemQL package named {package_name}.",
        "help": "README.md", "main": f"{package_name}.cql", "submodules": [],
        "buildsystem": "chemql-build", "chemql-dependencies": [],
        "python-dependencies": [], "readme": "README.md", "license": "MIT",
        "source-code": {}, "help-individual": {}
    }, indent=4, ensure_ascii=False) + "\n", encoding="utf-8")
    source.write_text(
        f'// {package_name} — ChemQL package entry point\n'
        'public func hello\n'
        f'    return "Hello from {package_name}!"\n'
        'endfunc\n', encoding="utf-8")
    readme.write_text(
        f"# {package_name}\n\nA ChemQL package.\n\n## Usage\n\n"
        f"```chemql\nload {package_name}\n{package_name}::hello{{}}\n```\n",
        encoding="utf-8")
    print(f"Created ChemQL project: {target}")
    print(f"  {manifest.name}\n  {source.name}\n  {readme.name}")
    print("Next: chemql build")
    return 0


def format_command(paths, check=False, show_diff=False):
    """`chemql fmt`: re-indent ChemQL files. Returns an exit code."""
    import difflib
    files = _collect_cql_files(paths)
    changed = 0
    for file in files:
        original = file.read_text(encoding="utf-8")
        formatted = format_source(original)
        if formatted == original:
            continue
        changed += 1
        if show_diff:
            sys.stdout.writelines(difflib.unified_diff(
                original.splitlines(keepends=True), formatted.splitlines(keepends=True),
                fromfile=str(file), tofile=str(file) + " (formatted)"))
        if check:
            print(f"Would reformat {file}")
        elif not show_diff:
            file.write_text(formatted, encoding="utf-8")
            print(f"Reformatted {file}")
    verb = "would be reformatted" if (check or show_diff) else "reformatted"
    print(f"{changed} file(s) {verb}, {len(files) - changed} already formatted.")
    return 1 if (check and changed) else 0


def lint_command(paths, strict=False):
    """`chemql lint`: report structural problems and likely bugs. Returns an exit code."""
    modules = set(_STDLIB_HELP)
    builtin_names = set(BUILTIN_FUNCTIONS)
    errors = warnings = 0
    files = _collect_cql_files(paths)
    for file in files:
        text = file.read_text(encoding="utf-8", errors="replace")
        for diagnostic in lint_source(text, builtins=builtin_names, modules=modules):
            print(diagnostic.format(str(file)))
            if diagnostic.severity == "error":
                errors += 1
            elif diagnostic.severity == "warning":
                warnings += 1
    print(f"{len(files)} file(s) checked: {errors} error(s), {warnings} warning(s).")
    return 1 if (errors or (strict and warnings)) else 0


def scan_command(paths, as_json=False, strict=False):
    """`chemql scan`: screen .cql files, folders or .tar.gz packages for risky behaviour."""
    if not paths:
        paths = ["."]
    worst = 0
    reports = {}
    for raw in paths:
        if not Path(raw).exists():
            raise FileNotFoundError(f"No such file or folder: {raw}")
        reports[raw] = scan_path(raw)
    if as_json:
        print(json.dumps({raw: report.to_dict() for raw, report in reports.items()}, indent=2))
    for raw, report in reports.items():
        if not as_json:
            print(f"{raw}: {report.summary()}")
            for finding in report.findings:
                print("  " + finding.format())
        if report.verdict == "unsafe":
            worst = max(worst, 2)
        elif report.verdict == "review":
            worst = max(worst, 1)
    if strict:
        return 1 if worst else 0
    return 1 if worst == 2 else 0


def _set_no_ansi(value):
    global NO_ANSI
    NO_ANSI = bool(value)


def _collect_cql_files(paths, only_with_tests=False):
    files = []
    for raw in paths or ["."]:
        path = Path(raw)
        if path.is_dir():
            for candidate in sorted(path.rglob("*.cql")):
                if any(part.startswith(".") for part in candidate.relative_to(path).parts):
                    continue
                files.append(candidate)
        elif path.is_file():
            files.append(path)
        else:
            raise FileNotFoundError(f"No such file or folder: {raw}")
    if only_with_tests:
        files = [f for f in files if re.search(r"^\s*test\s+\S", f.read_text(encoding="utf-8", errors="replace"), re.MULTILINE | re.IGNORECASE)]
    return files


def run_tests(paths=None, verbose=False):
    """Run the `test` blocks of ChemQL files; returns a process exit code."""
    global _TEST_MODE
    explicit_files = [p for p in (paths or []) if Path(p).is_file()]
    files = _collect_cql_files(paths, only_with_tests=not explicit_files)
    if not files:
        print('No tests found. Add `test "name"` ... `endtest` blocks to your .cql files.')
        return 0
    green = "" if NO_ANSI else "\033[32m"
    red = "" if NO_ANSI else "\033[31m"
    dim = "" if NO_ANSI else "\033[2m"
    reset = "" if NO_ANSI else "\033[0m"
    passed = failed = 0
    previous_mode = _TEST_MODE
    _TEST_MODE = True
    try:
        for file in files:
            TEST_RESULTS.clear()
            captured = io.StringIO()
            file_error = None
            with _isolated_state():
                try:
                    if verbose:
                        process_lines(file.read_text(encoding="utf-8").splitlines())
                    else:
                        with contextlib.redirect_stdout(captured):
                            process_lines(file.read_text(encoding="utf-8").splitlines())
                except Exception as exc:
                    inner, line = _unwrap_exception(exc)
                    file_error = f"{type(inner).__name__}: {inner}" + (f" (line {line})" if line else "")
            print(f"{file}")
            for result in TEST_RESULTS:
                mark = f"{green}✓{reset}" if result["status"] == "pass" else f"{red}✗{reset}"
                detail = "" if result["status"] == "pass" else f" {dim}-{reset} {result['message']}"
                print(f"  {mark} {result['name']}{detail}")
                if result["status"] == "pass":
                    passed += 1
                else:
                    failed += 1
            if file_error:
                failed += 1
                print(f"  {red}✗ file failed to run{reset} {dim}-{reset} {file_error}")
    finally:
        _TEST_MODE = previous_mode
    summary = f"{passed} passed, {failed} failed"
    print(("" if failed == 0 else red) + summary + reset)
    return 1 if failed else 0


def main(ANSI: bool = True):
    if len(sys.argv) >= 2 and sys.argv[1] == "edit":
        from .codecql import main as codecql_main # type: ignore

        sys.argv = ["codecql"] + sys.argv[2:]
        codecql_main()
        return
    if len(sys.argv) >= 2 and sys.argv[1] == "notebook":
        from .cqlbook import main as cqlbook_main # type: ignore

        sys.exit(cqlbook_main(sys.argv[2:]))
    parser = argparse.ArgumentParser(
        description=(
            "ChemQL query and chemistry language.\n"
            "Version 1.5.0 adds enums and inheritance for structs and records."
        )
    )

    subparsers = parser.add_subparsers(dest="subcommand")

    p_install = subparsers.add_parser("install", help="Install a package from the ChemQL registry")
    subparsers.add_parser("upload", help="Upload the current ChemQL package to the registry")
    p_install.add_argument("name")
    p_install.add_argument("--version", default=None)
    p_install.add_argument("--allow-unsafe", action="store_true", help="Install even if the local safety scan finds critical problems")

    p_upgrade = subparsers.add_parser("upgrade", help="Upgrade an installed package")
    p_upgrade.add_argument("name")
    p_upgrade.add_argument("--version", default=None)
    p_upgrade.add_argument("--allow-unsafe", action="store_true", help="Upgrade even if the local safety scan finds critical problems")

    p_search = subparsers.add_parser("search", help="Search the ChemQL package registry")
    p_search.add_argument("query")

    p_info = subparsers.add_parser("info", help="Show registry information for a package")
    p_info.add_argument("name")

    subparsers.add_parser("list", help="List installed packages")

    p_uninstall = subparsers.add_parser("uninstall", help="Uninstall a package")
    p_uninstall.add_argument("name")

    subparsers.add_parser("build", help="Build the current ChemQL package")

    p_fmt = subparsers.add_parser("fmt", help="Format ChemQL files (consistent block indentation)")
    p_fmt.add_argument("paths", nargs="*", help="Files or folders (default: the current folder)")
    p_fmt.add_argument("--check", action="store_true", help="Do not write; exit 1 if any file needs formatting")
    p_fmt.add_argument("--diff", action="store_true", help="Show what would change without writing")

    p_lint = subparsers.add_parser("lint", help="Check ChemQL files for mistakes")
    p_lint.add_argument("paths", nargs="*", help="Files or folders (default: the current folder)")
    p_lint.add_argument("--strict", action="store_true", help="Exit 1 on warnings as well as errors")

    p_scan = subparsers.add_parser("scan", help="Screen files or .tar.gz packages for risky behaviour")
    p_scan.add_argument("paths", nargs="*", help="Files, folders or .tar.gz archives (default: the current folder)")
    p_scan.add_argument("--json", action="store_true", help="Print the report as JSON")
    p_scan.add_argument("--strict", action="store_true", help="Exit 1 unless the verdict is `safe`")

    p_test = subparsers.add_parser("test", help="Run the test blocks in ChemQL files")
    p_test.add_argument("paths", nargs="*", help="Files or folders (default: the current folder)")
    p_test.add_argument("-v", "--verbose", action="store_true", help="Show output printed by the files")

    p_init = subparsers.add_parser("init", help="Create a ChemQL package project")
    p_init.add_argument("name", nargs="?", default=None)
    p_init.add_argument("--directory", "-d", default=".")

    parser.add_argument(
        "-c",
        "--command",
        help="Execute Chemql code"
    )

    parser.add_argument(
        "-f",
        "--file",
        help="Execute Chemql code from a file"
    )

    parser.add_argument(
        "--no-ansi",
        action="store_true",
        help="Strip ANSI escape sequences from output.",
    )
    parser.add_argument(
        "--sandbox",
        action="store_true",
        help="Restrict untrusted code: no eval/exec/open, no shell, files, or network modules.",
    )
    parser.add_argument(
        "--suppress-warnings",
        action="store_true",
        help="Suppress warning messages.",
    )

    parser.add_argument(
        "-o", "--output",
        metavar="FILE",
        help="Write -c or -f output to a file without ANSI sequences.",
    )

    parser.add_argument(
        "-v",
        "--version",
        action="version",
        version=__version__,
    )


    parser.add_argument(
        "--upgrade",
        nargs="?",
        const="latest",
        default=None,
        metavar="VERSION",
        help="Upgrade ChemQL, optionally to a specific version.",
    )

    parser.add_argument(
    "--force",
    "--dangerously",
    dest="force",
    action="store_true",
    help="Force the upgrade, including breaking system-package protections.",
    )

    args = parser.parse_args()

    if args.subcommand:
        if args.command is not None or args.file is not None or args.output:
            parser.error("ChemQL subcommands cannot be combined with -c, -f, or -o.")
        if args.subcommand == "test":
            _set_no_ansi(not ANSI or args.no_ansi)
            sys.exit(run_tests(args.paths, args.verbose))
        if args.subcommand == "scan":
            sys.exit(scan_command(args.paths, args.json, args.strict))
        if args.subcommand == "fmt":
            sys.exit(format_command(args.paths, args.check, args.diff))
        if args.subcommand == "lint":
            sys.exit(lint_command(args.paths, args.strict))
        sys.exit(_package_command(args))

    if args.upgrade is not None:
        version_target = (
            None if args.upgrade == "latest" else args.upgrade
        )
        sys.exit(upgrade_package(version_target, args.force))

    global NO_ANSI, SUPPRESS_WARNINGS

    NO_ANSI = not ANSI or args.no_ansi or bool(args.output)
    if args.sandbox:
        _enable_sandbox()
    SUPPRESS_WARNINGS = args.suppress_warnings

    if args.output and args.command is None and args.file is None:
        parser.error("-o/--output requires -c/--command or -f/--file")

    if args.command is not None or args.file:
        if args.command is not None:
            code = args.command
        else:
            code = Path(args.file).read_text(encoding="utf-8")

        try:
            if args.output:
                stdout_capture = io.StringIO()
                stderr_capture = io.StringIO()
                with contextlib.redirect_stdout(stdout_capture), contextlib.redirect_stderr(stderr_capture):
                    process_lines(code.splitlines())
                output_text = stdout_capture.getvalue() + stderr_capture.getvalue()
                Path(args.output).write_text(strip_ansi(output_text), encoding="utf-8")
            else:
                process_lines(code.splitlines())
        except Exception as exc:
            message = f"Error: {exc}" if str(exc).startswith("Line ") else f"Error: {type(exc).__name__}: {exc}"
            print(message if NO_ANSI else f"\033[31m{message}\033[0m", file=sys.stderr)
            raise SystemExit(1) from None
        return

    if not sys.stdin.isatty():
        piped = sys.stdin.read()
        if piped.strip():
            process_lines(piped.splitlines())
        else:
            run_interactive()
    else:
        run_interactive()

def _remove_trailing_repl_exit(history_path):
    history = FileHistory(str(history_path))
    entries = iter(history.load_history_strings())
    if next(entries, None) != "exit":
        return

    content = history_path.read_bytes()
    offset = 0
    last_entry_start = 0
    for line in content.splitlines(keepends=True):
        if line.startswith(b"# "):
            last_entry_start = offset
        offset += len(line)

    with history_path.open("r+b") as history_file:
        history_file.truncate(last_entry_start)


def _create_repl_history():
    history_path = Path.home() / ".chemql" / ".repl_history"
    history_path.parent.mkdir(parents=True, exist_ok=True)
    _remove_trailing_repl_exit(history_path)
    return FileHistory(str(history_path))


def multiline_input_needs_more(text):
    """Return whether ChemQL input is waiting for a block terminator."""
    if not text:
        return False
    source_lines = expand_inline_blocks(text.splitlines())
    first = source_lines[0].strip()
    last = source_lines[-1].strip()

    if last.endswith("\\"):
        return True

    if first in {"[[[", "```", "```bash", "```sh", "```cmd", "```terminal"}:
        closer = "]]]" if first == "[[[" else "```"
        return not (len(source_lines) > 1 and last == closer)

    if re.fullmatch(_FUNCTION_HEADER_PATTERN, first, re.IGNORECASE):
        return last.casefold() != "endfunc"

    if re.fullmatch(r"define\s+" + _DEFINITION_NAME + r"\s*\{\s*\}", first):
        return last.casefold() != "enddefine"

    if "///" in first:
        return sum(line.count("///") for line in source_lines) < 2

    stack = []
    closers = {
        "endrisk": "risk", "endstruct": "struct", "endrecord": "record",
        "endenum": "enum", "endfunc": "func", "enddefine": "macro",
        "endfor": "for", "endwhile": "while", "endif": "if",
        "[endblock]": "bracket", "endnamespace": "namespace", "endtest": "test",
    }
    for source_line in source_lines:
        stripped = source_line.strip()
        folded = stripped.casefold()
        if not stripped or stripped.startswith("//"):
            continue

        if re.fullmatch(r"(((public)|(private))\s+)?namespace\s+[A-Za-z_]\w*", stripped, re.IGNORECASE):
            stack.append("namespace")
        declaration_line = re.sub(r"^(?:public|private)\s+", "", stripped, flags=re.IGNORECASE)
        if re.fullmatch(r"struct\s+[A-Za-z_]\w*(?:\s+from\s+(?:\[[^\]]+\]|[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*))?", declaration_line, re.IGNORECASE):
            stack.append("struct")
        elif re.fullmatch(r"record\s+[A-Za-z_]\w*(?:\s+from\s+(?:\[[^\]]+\]|[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*))?", declaration_line, re.IGNORECASE):
            stack.append("record")
        elif re.fullmatch(r"enum\s+[A-Za-z_]\w*", declaration_line, re.IGNORECASE):
            stack.append("enum")
        elif re.fullmatch(
            r"(?:static\s+func|func\s+static|func)\s+"
            + _FUNCTION_NAME
            + r"(?:\{.*\})?",
            declaration_line,
            re.IGNORECASE,
        ):
            stack.append("func")
        elif re.fullmatch(r"define\s+[A-Za-z_]\w*\s*\{\s*\}", stripped, re.IGNORECASE):
            stack.append("macro")
        elif folded == "risk":
            stack.append("risk")
        elif re.fullmatch(r"test\s+(?:\"[^\"]*\"|'[^']*'|[A-Za-z_][\w\- ]*)", stripped, re.IGNORECASE):
            stack.append("test")
        elif re.match(r"^(for|while|if)\s+.+$", stripped, re.IGNORECASE) and not stripped.startswith("["):
            stack.append(folded.split(None, 1)[0])
        elif is_python_block_header(stripped):
            stack.append("bracket")
        elif folded in closers:
            expected = closers[folded]
            if stack and stack[-1] == expected:
                stack.pop()

    return bool(stack)


def run_interactive():
        global _IN_REPL
        _IN_REPL = True
        history = []
        welcome = "Type help or ? for help"
        print(welcome if NO_ANSI else "\033[1m" + welcome + "\033[0m")
        bindings = KeyBindings()

        @bindings.add(Keys.Enter)
        def _handle_enter(event):
            buffer = event.current_buffer
            if multiline_input_needs_more(buffer.text):
                buffer.insert_text("\n")
            else:
                buffer.validate_and_handle()

        session = PromptSession(
            history=_create_repl_history(),
            lexer=ChemqlLexer(),
            completer=ChemqlCompleter(),
            style=Style.from_dict({}) if NO_ANSI else chemql_style,
            reserve_space_for_menu=0,
            multiline=True,
            key_bindings=bindings,
            prompt_continuation=lambda width, line_number, is_soft_wrap: "... ",
        )
        while True:
            try:
                first_line = session.prompt(">>> ")

            except KeyboardInterrupt:
                print()
                break

            except EOFError:
                message = "\nUse CTRL+C or type 'exit' to exit"
                print(message if NO_ANSI else "\n\033[34mUse \033[1mCTRL+C\033[22m or type '\033[1mexit\033[22m' to exit\033[0m")
                continue
            if first_line.strip() == "":
                continue
            elif first_line.strip() == "exit":
                break

            elif first_line.strip() in ("?", "help"):
                print(strip_ansi(HELP) if NO_ANSI else HELP)
                continue

            elif first_line.strip().lower() == "sorry":
                message = "It's ok, everybody makes mistakes👌"
                print(message if NO_ANSI else "\033[34m" + message + "\033[0m")
                continue
            
            elif first_line.strip().split()[0].casefold() == "dump":
                try:
                    print(_dump_history(first_line.strip()))
                except Exception as exc:
                    print(f"Error: {exc}" if NO_ANSI else "\033[31m" + f"Error: {exc}" + "\033[0m")
                continue
        
            if not first_line.strip():
                continue

            # PromptSession now edits multiline blocks in one buffer, so the
            # user can move across lines and Backspace can join them.
            lines = first_line.splitlines() or [first_line]

            # Preserve the existing backslash continuation behavior for commands
            # that were not collected as a block by the Enter key binding.
            while lines[-1].rstrip().endswith("\\"):
                lines[-1] = lines[-1].rstrip()[:-1] + " "
                try:
                    next_line = session.prompt("... ")
                except KeyboardInterrupt:
                    print()
                    lines = []
                    break
                except EOFError:
                    message = "Error: Incomplete continued input"
                    print("\n" + (message if NO_ANSI else "\033[31m" + message + "\033[0m"))
                    lines = []
                    break
                lines.extend(next_line.splitlines() or [next_line])
            if not lines:
                continue
            # Allow whole blocks on one line: `for i in range(3); i; endfor`.
            lines = expand_inline_blocks(lines)

            # Collect function and macro declarations as complete REPL units.
            if lines and re.fullmatch(
                _FUNCTION_HEADER_PATTERN,
                lines[0].strip(),
                re.IGNORECASE,
            ):
                while lines[-1].strip().casefold() != "endfunc":
                    try:
                        lines.append(session.prompt("... "))
                    except (KeyboardInterrupt, EOFError):
                        print("\nIncomplete function definition")
                        lines = []
                        break
                if not lines:
                    continue
            elif lines and re.fullmatch(r"define\s+" + _DEFINITION_NAME + r"\s*\{\s*\}", lines[0].strip()):
                while lines[-1].strip().casefold() != "enddefine":
                    try:
                        lines.append(session.prompt("... "))
                    except (KeyboardInterrupt, EOFError):
                        print("\nIncomplete macro definition")
                        lines = []
                        break
                if not lines:
                    continue
                        # Collect risk/fix/cleanup blocks as complete REPL units.
            if lines and lines[0].strip().casefold() == "risk":
                depth = 0

                for existing_line in lines:
                    token = existing_line.strip().casefold()
                    if token == "risk":
                        depth += 1
                    elif token == "endrisk":
                        depth -= 1

                while depth > 0:
                    try:
                        next_line = session.prompt("... ")
                    except (KeyboardInterrupt, EOFError):
                        print("\nIncomplete risk block")
                        lines = []
                        break

                    added_lines = next_line.splitlines() or [next_line]
                    lines.extend(added_lines)

                    for added_line in added_lines:
                        token = added_line.strip().casefold()
                        if token == "risk":
                            depth += 1
                        elif token == "endrisk":
                            depth -= 1

                if not lines:
                    continue
            # Collect new multiline Python, terminal, and comment blocks in the REPL.
            if lines and lines[0].strip() in {"[[[", "```", "```bash", "```sh", "```cmd", "```terminal"}:
                opener = lines[0].strip()
                closer = "]]]" if opener == "[[[" else "```"
                while not (len(lines) > 1 and lines[-1].strip() == closer):
                    try:
                        next_line = session.prompt("... ")
                    except (KeyboardInterrupt, EOFError):
                        print("\nIncomplete multiline block")
                        lines = []
                        break
                    lines.append(next_line)
                if not lines:
                    continue

            elif lines and "///" in lines[0]:
                # Collect multiline comment until its closing marker.
                while sum(line.count("///") for line in lines) < 2:
                    try:
                        next_line = session.prompt("... ")
                    except (KeyboardInterrupt, EOFError):
                        print("\nIncomplete multiline comment")
                        lines = []
                        break
                    lines.append(next_line)
                if not lines:
                    continue

            # Collect multiline expressions only when a physical line ends
            # with an expression opener. Structured constructs are handled by
            # their existing collectors above/below and must retain newlines.
            structured_start = bool(lines) and (
                lines[0].strip() == "[[["
                or lines[0].strip().startswith(("```", "func ", "define "))
                or "///" in lines[0]
                or is_python_block_header(lines[0].strip())
            )
            opens_at_line_end = bool(lines) and any(
                line.rstrip().endswith(("{{", "{", "(", "["))
                for line in lines
            )
            if lines and not structured_start and opens_at_line_end:
                try:
                    pending = _unclosed_expression_delimiters(lines)
                    while pending:
                        next_line = session.prompt("... ")
                        lines.extend(next_line.splitlines() or [next_line])
                        pending = _unclosed_expression_delimiters(lines)
                    if len(lines) > 1:
                        # These delimiters represent one expression: collapse
                        # physical lines before handing it to ChemQL evaluation.
                        lines = [" ".join(part.strip() for part in lines if part.strip())]
                except KeyboardInterrupt:
                    print()
                    lines = []
                except EOFError:
                    message = "Error: Incomplete expression; missing closing delimiter"
                    print("\n" + (message if NO_ANSI else "\033[31m" + message + "\033[0m"))
                    lines = []
                except SyntaxError as exc:
                    message = f"Error: {exc}"
                    print(message if NO_ANSI else f"\033[31m{message}\033[0m")
                    lines = []
                if not lines:
                    continue

            # Collect a Python control block only if the single editable buffer
            # was submitted before its matching [endblock] was entered.
            if lines and is_python_block_header(lines[0].strip()):
                depth = 0
                for existing_line in lines:
                    if is_python_block_header(existing_line.strip()):
                        depth += 1
                    elif existing_line.strip() == "[endblock]":
                        depth -= 1

                while depth > 0:
                    try:
                        line = session.prompt(">>> ")
                    except KeyboardInterrupt:
                        print()
                        lines = []
                        break
                    except EOFError:
                        message = ("Missing `[endblock]`" if NO_ANSI else "Missing \033[1m[endblock]\033[22m")
                        print("\n" + (message if NO_ANSI else "\033[31mMissing `\033[1m[endblock]\033[22m`\033[0m"))
                        lines = []
                        break

                    lines.extend(line.splitlines() or [line])
                    for added_line in (line.splitlines() or [line]):
                        if is_python_block_header(added_line.strip()):
                            depth += 1
                        elif added_line.strip() == "[endblock]":
                            depth -= 1
                if not lines:
                    continue

            try:
                process_lines(lines)
                history.extend(lines)
            except Exception as e:
                if isinstance(e, ChemQLBuiltinError):
                    message = f"Error: {type(e).__name__}: {e}"
                else:
                    message = f"Error: {e}"
                print(message if NO_ANSI else f"\033[31m{message}\033[0m")


if __name__ == "__main__":
    main(True)
