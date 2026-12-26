"""Syntax classification for the maths text of the `algebra` command.

This module has no dependency on any terminal or GUI toolkit: it turns a piece of text
into ``(start, end, kind)`` spans, and each of ChemQL's highlighters (the interactive
prompt, the terminal editor and the GUI editor) maps the kinds to its own colours.

The LaTeX command tables come straight from the parser, so a command is highlighted as
understood exactly when the algebra engine can read it.

Kinds
-----
``math_command``   structure and functions: \\frac \\sqrt \\sum \\int \\sin \\det \\left ...
``math_symbol``    symbols: Greek letters, \\infty, relations, set and logic operators
``math_env``       \\begin{...} and \\end{...} with the environment name
``math_function``  plain function names such as sin( or ln(
``math_constant``  pi, e, i (imaginary unit), I (identity matrix), inf, ans
``math_keyword``   algebra words: let, diff, integrate, solve, from, to ...
``math_unknown``   a \\command the parser does not know
``math_dollar``    the $ that opens or closes inline maths
``number`` ``operator`` ``delimiter``   as elsewhere in ChemQL
"""

from __future__ import annotations

import re

from . import helper

KINDS = (
    "math_command", "math_symbol", "math_env", "math_function", "math_constant",
    "math_keyword", "math_unknown", "math_dollar", "number", "operator", "delimiter",
)

COMMAND_WORDS = frozenset({
    "algebra", "sym",
})

KEYWORDS = frozenset({
    "let", "unset", "diff", "integrate", "limit", "lim", "series", "taylor", "eval",
    "solve", "factor", "apart", "partial", "fractions", "table", "plot", "set",
    "gcd", "lcm", "factorint", "vars", "reset", "help", "matrix", "mat", "from", "to", "step",
    "precision", "mode", "standard", "decimal", "default",
})

# Commands that read as functions or structure (take arguments, build something).
_STRUCTURE = (
    set(helper._LATEX_FUNCTIONS) | helper._LATEX_FRACTIONS | helper._LATEX_BINOMIALS
    | set(helper._LATEX_TEXT) | helper._LATEX_WRAPPERS | set(helper._LATEX_DECORATIONS)
    | helper._LATEX_SIZING | set(helper._LATEX_DROP_ARGUMENT)
    | {"sqrt", "sum", "prod", "int", "over", "choose", "lfloor", "rfloor", "lceil", "rceil",
       "lvert", "rvert", "vert", "langle", "rangle", "lbrace", "rbrace", "lbrack", "rbrack",
       "lparen", "rparen", "operatorname", "mathbb", "det", "mod", "bmod", "top", "intercal",
       "lim", "hline", "label", "tag", "nonumber", "notag", "displaystyle", "textstyle", "limits",
       "nolimits", "quad", "qquad", "circ", "%"}
)

# Commands that are symbols: letters, constants, relations, operators, logic, sets.
_SYMBOLS = (
    set(helper._GREEK)
    | {"infty", "cdot", "times", "div", "ast", "leq", "le", "geq", "ge", "leqslant",
       "geqslant", "neq", "ne", "lt", "gt", "cdots", "ldots", "dots", "dotsc", "dotsb", "hdots",
       "mathellipsis", "in", "notin", "subset", "subseteq", "subseteqq", "supset", "supseteq",
       "supseteqq", "subsetneq", "supsetneq", "cup", "cap", "setminus", "triangle", "symdiff",
       "forall", "exists", "land", "lor", "wedge", "vee", "neg", "lnot"}
)

_ENVIRONMENT_NAMES = frozenset({
    "matrix", "pmatrix", "bmatrix", "Bmatrix", "vmatrix", "Vmatrix", "smallmatrix", "array",
    "cases", "dcases", "rcases", "align", "alignat", "aligned", "alignedat", "flalign", "gather",
    "gathered", "split", "multline", "eqnarray", "equation", "displaymath", "math", "subequations",
})

CONSTANTS = frozenset({"pi", "π", "e", "i", "I", "inf", "ans", "identity", "True", "False"})

# Plain (non-LaTeX) function names the parser understands.
FUNCTION_NAMES = frozenset(helper._FUNCTION_NAMES) | {
    "det", "inv", "transpose", "trace", "identity", "linsolve", "factorial", "conj", "Re", "Im",
}

_TOKEN = re.compile(
    r"""
    (?P<env>\\(?:begin|end)\s*\{[^{}]*\})
  | (?P<command>\\(?:[A-Za-z]+|.))
  | (?P<dollar>\$\$?)
  | (?P<number>(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)
  | (?P<word>[^\W\d]\w*)
  | (?P<operator><=|>=|!=|==|->|\*\*|//|[-+*/^=<>%!&|~@])
  | (?P<delimiter>[()\[\]{},;:.]|\\\\)
    """,
    re.VERBOSE,
)


def command_kind(name: str) -> str:
    """Kind of the LaTeX command `\\name` (name without the backslash)."""
    if name in _SYMBOLS:
        return "math_symbol"
    if name in _STRUCTURE:
        return "math_command"
    if name in ("begin", "end"):
        return "math_env"
    if len(name) == 1 and not name.isalpha():
        return "math_command"          # \, \; \{ \} \\ \% \| and the like
    return "math_unknown"


def is_known_command(name: str) -> bool:
    return command_kind(name) != "math_unknown"


def word_kind(word: str, followed_by_paren: bool) -> str | None:
    if word in KEYWORDS:
        return "math_keyword"
    if followed_by_paren and word.lower() in FUNCTION_NAMES | {n.lower() for n in FUNCTION_NAMES}:
        return "math_function"
    if word in CONSTANTS:
        return "math_constant"
    if re.fullmatch(r"I_\d+", word):
        return "math_constant"
    return None


def tokenize(text: str, offset: int = 0) -> list[tuple[int, int, str]]:
    """Classify `text` into (start, end, kind) spans; plain variables get no span."""
    spans: list[tuple[int, int, str]] = []
    for match in _TOKEN.finditer(text):
        start, end = match.start() + offset, match.end() + offset
        group = match.lastgroup
        value = match.group()
        if group == "env":
            name = re.search(r"\{([^{}]*)\}", value).group(1).strip().rstrip("*")
            spans.append((start, end, "math_env" if name in _ENVIRONMENT_NAMES else "math_unknown"))
        elif group == "command":
            if value == "\\\\":
                spans.append((start, end, "delimiter"))
            else:
                spans.append((start, end, command_kind(value[1:])))
        elif group == "dollar":
            spans.append((start, end, "math_dollar"))
        elif group == "word":
            ahead = text[match.end():match.end() + 1] == "("
            kind = word_kind(value, ahead)
            if kind:
                spans.append((start, end, kind))
        elif group in ("number", "operator", "delimiter"):
            spans.append((start, end, group))
    return spans


_ALGEBRA_LINE = re.compile(r"(\s*)(algebra|sym)(?=\s|$)", re.IGNORECASE)
_INLINE_MATH = re.compile(r"(?<!\$)\$(?!\{|\$)([^$\n]*)\$")


def algebra_prefix_end(line: str) -> int | None:
    """Index just after the `algebra`/`sym` word when `line` is an algebra command."""
    match = _ALGEBRA_LINE.match(line)
    return match.end() if match else None


def line_spans(line: str) -> list[tuple[int, int, str]] | None:
    """Spans for the maths of an algebra command line, or None for any other line.

    The `algebra` word itself is reported with kind ``command``.
    """
    end = algebra_prefix_end(line)
    if end is None:
        return None
    prefix = _ALGEBRA_LINE.match(line)
    spans = [(prefix.start(2), prefix.end(2), "command")]
    spans.extend(tokenize(line[end:], end))
    return spans


def inline_math_spans(line: str) -> list[tuple[int, int, str]]:
    """Spans for every $...$ in a line (macro arguments such as @m{$\\frac{3}{4}$})."""
    spans = []
    for match in _INLINE_MATH.finditer(line):
        spans.append((match.start(), match.start() + 1, "math_dollar"))
        spans.extend(tokenize(match.group(1), match.start() + 1))
        spans.append((match.end() - 1, match.end(), "math_dollar"))
    return spans
