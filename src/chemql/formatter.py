"""Formatter and linter for ChemQL source files (pure text processing, no interpreter state).

`format_source` re-indents block structure and tidies whitespace without changing
what a program does: Python blocks, shell blocks and `///` comments are copied
verbatim, and expressions are never rewritten.  `lint_source` reports structural
mistakes and likely bugs.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

__all__ = ["format_source", "lint_source", "Diagnostic", "strip_comment", "split_statements"]

INDENT = "    "

_OPEN_WORDS = {"for", "while", "if"}
_CLOSERS = {
    "endfor": "for", "endwhile": "while", "endif": "if", "endfunc": "func", "endstruct": "struct",
    "endrecord": "record", "endenum": "enum", "endnamespace": "namespace", "enddefine": "macro",
    "endrisk": "risk", "endtest": "test", "[endblock]": "bracket",
}
_SHELL_FENCES = {"```", "```bash", "```sh", "```cmd", "```terminal"}
_FUNC_HEADER = re.compile(
    r"(?:(?:public|private)\s+)?(?:static\s+func|func\s+static|func)\s+[A-Za-z_]\w*(?:::[A-Za-z_]\w*)*(?:\s*\{.*\})?$",
    re.IGNORECASE)
_STRUCT_HEADER = re.compile(
    r"(?:(?:public|private)\s+)?(struct|record)\s+[A-Za-z_]\w*(?:\s+from\s+.+)?$", re.IGNORECASE)
_ENUM_HEADER = re.compile(r"(?:(?:public|private)\s+)?enum\s+[A-Za-z_]\w*$", re.IGNORECASE)
_NAMESPACE_HEADER = re.compile(r"(?:(?:public|private)\s+)?namespace\s+[A-Za-z_]\w*$", re.IGNORECASE)
_MACRO_HEADER = re.compile(r"define\s+[A-Za-z_]\w*\s*\{\s*\}$", re.IGNORECASE)
_TEST_HEADER = re.compile(r"test\s+(?:\"[^\"]*\"|'[^']*'|[A-Za-z_][\w\- ]*)$", re.IGNORECASE)
_BRACKET_OPEN = re.compile(r"\[\s*(for|while|if)\s.*\]$", re.IGNORECASE | re.DOTALL)
_BRACKET_MID = re.compile(r"\[\s*(elif\s.*|else)\s*\]$", re.IGNORECASE | re.DOTALL)


@dataclass
class Diagnostic:
    line: int
    column: int
    severity: str  # "error", "warning" or "info"
    code: str
    message: str

    def format(self, path="<input>"):
        return f"{path}:{self.line}:{self.column}: {self.severity}: {self.message} [{self.code}]"


# ----- text helpers ----------------------------------------------------------

def strip_comment(line):
    """Remove a trailing `//` comment that is not inside a string."""
    quote = None
    escaped = False
    for i, ch in enumerate(line):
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
        elif line.startswith("//", i):
            return line[:i].rstrip()
    return line.rstrip()


def split_statements(line):
    """Split a line on top-level `;` (outside strings and brackets)."""
    parts, depth, quote, escaped, start = [], 0, None, False, 0
    for i, ch in enumerate(line):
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
            depth = max(0, depth - 1)
        elif ch == "`":
            quote = "`"
        elif ch == ";" and depth == 0:
            parts.append(line[start:i].strip())
            start = i + 1
    parts.append(line[start:].strip())
    return [p for p in parts if p]


def classify(statement):
    """Return (kind, block) for one statement.

    kind is "open", "mid", "close" or "plain"; block names the construct.
    """
    s = statement.strip()
    folded = s.casefold()
    if not s:
        return "plain", None
    if folded in _CLOSERS:
        return "close", _CLOSERS[folded]
    if folded in ("else", "fix", "cleanup"):
        return "mid", folded
    if re.match(r"elif\s+\S", s, re.IGNORECASE):
        return "mid", "elif"
    if _BRACKET_MID.fullmatch(s):
        return "mid", "bracket"
    if _BRACKET_OPEN.fullmatch(s):
        return "open", "bracket"
    if folded == "risk":
        return "open", "risk"
    if re.match(r"(for|while|if)\s+\S", s, re.IGNORECASE):
        return "open", folded.split(None, 1)[0]
    declaration = re.sub(r"^(?:public|private)\s+", "", s, flags=re.IGNORECASE)
    if _FUNC_HEADER.fullmatch(s) or _FUNC_HEADER.fullmatch(declaration):
        return "open", "func"
    struct = _STRUCT_HEADER.fullmatch(s)
    if struct:
        return "open", struct.group(1).casefold()
    if _ENUM_HEADER.fullmatch(s):
        return "open", "enum"
    if _NAMESPACE_HEADER.fullmatch(s):
        return "open", "namespace"
    if _MACRO_HEADER.fullmatch(s):
        return "open", "macro"
    if _TEST_HEADER.fullmatch(s):
        return "open", "test"
    return "plain", None


def _bracket_delta(code):
    depth, quote, escaped = 0, None, False
    for ch in code:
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
    return depth


def _expand_tabs(text):
    return text.expandtabs(4)


def _leading_width(line):
    expanded = _expand_tabs(line)
    return len(expanded) - len(expanded.lstrip(" "))


# ----- formatter -------------------------------------------------------------

def format_source(text):
    """Return `text` with consistent block indentation and tidy whitespace."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out = []
    level = 0
    mode = None            # None, "python", "shell", "comment"
    pending_continuation = False
    open_brackets = 0
    base_original_indent = 0
    blank_run = 0

    def emit(content, indent_level):
        out.append((INDENT * max(indent_level, 0) + content) if content else "")

    for raw in lines:
        line = raw.rstrip()
        stripped = line.strip()

        if mode == "python":
            if stripped == "]]]":
                emit("]]]", level)
                mode = None
            else:
                out.append(line)
            blank_run = 0
            continue
        if mode == "shell":
            if stripped == "```":
                emit("```", level)
                mode = None
            else:
                out.append(line)
            blank_run = 0
            continue
        if mode == "comment":
            out.append(line)
            if "///" in stripped:
                mode = None
            blank_run = 0
            continue

        if not stripped:
            blank_run += 1
            if blank_run == 1:
                out.append("")
            continue
        blank_run = 0

        # Continuation of a multi-line statement: keep relative indentation.
        if pending_continuation or open_brackets > 0:
            relative = _leading_width(line) - base_original_indent
            emit(" " * max(4, relative) + stripped if relative > 4 else stripped, level + (0 if relative > 4 else 1))
            if relative > 4:
                out[-1] = INDENT * level + " " * max(4, relative) + stripped
            code = strip_comment(stripped)
            pending_continuation = code.endswith("\\")
            open_brackets = max(0, open_brackets + _bracket_delta(code))
            continue

        if stripped == "[[[":
            emit("[[[", level)
            mode = "python"
            continue
        if stripped in _SHELL_FENCES:
            emit(stripped, level)
            mode = "shell"
            continue
        if "///" in stripped:
            first = stripped.find("///")
            if stripped.count("///") >= 2:
                emit(stripped, level)
            else:
                emit(stripped, level)
                mode = "comment"
            continue
        if stripped.startswith("//"):
            emit(stripped, level)
            continue

        code = strip_comment(stripped)
        comment = stripped[len(code):].strip() if len(stripped) > len(code) else ""
        statements = split_statements(code)
        local = level
        first_indent = None
        for index, statement in enumerate(statements):
            kind, _ = classify(statement)
            if index == 0:
                first_indent = local - 1 if kind in ("mid", "close") else local
            if kind == "open":
                local += 1
            elif kind == "close":
                local = max(0, local - 1)
            # "mid" keeps the nesting level for what follows
        if first_indent is None:
            first_indent = level
        content = stripped
        emit(content, first_indent)
        level = max(0, local)
        base_original_indent = _leading_width(line)
        pending_continuation = code.endswith("\\")
        open_brackets = max(0, _bracket_delta(code))
        _ = comment

    while out and out[-1] == "":
        out.pop()
    return "\n".join(out) + "\n" if out else ""


# ----- linter ----------------------------------------------------------------

_ASSIGNMENT = re.compile(r"^(?:let\s+)?([A-Za-z_]\w*)\s*=(?!=)\s*(.+)$", re.IGNORECASE | re.DOTALL)
_CALL = re.compile(r"(?<![A-Za-z0-9_.:])([A-Za-z_]\w*(?:::[A-Za-z_]\w*)*)\s*\{")
_FUNC_NAME = re.compile(r"(?:(?:public|private)\s+)?(?:static\s+func|func\s+static|func)\s+([A-Za-z_]\w*(?:::[A-Za-z_]\w*)*)", re.IGNORECASE)
_PY_KEYWORDS = {"if", "elif", "else", "for", "while", "in", "not", "and", "or", "is", "lambda", "return", "fn",
                "import", "def", "class", "with", "as", "from", "try", "except", "raise", "assert", "yield"}


def _blank_strings(code):
    """Replace string contents with spaces so searches ignore text inside strings."""
    out, quote, escaped = [], None, False
    for ch in code:
        if quote is not None:
            if escaped:
                escaped = False
                out.append(" ")
            elif ch == "\\":
                escaped = True
                out.append(" ")
            elif ch == quote:
                quote = None
                out.append(ch)
            else:
                out.append(" ")
        else:
            if ch in ("'", '"'):
                quote = ch
            out.append(ch)
    return "".join(out)


def lint_source(text, builtins=None, modules=None):
    """Check ChemQL source; returns a list of Diagnostic.

    `builtins`: names of built-in functions; `modules`: known standard-library
    module names (for example "math::numbers").  Both are optional.
    """
    builtins = set(builtins or ())
    modules = set(modules or ())
    module_roots = {m.split("::")[0] for m in modules}
    diagnostics = []
    lines = text.replace("\r\n", "\n").split("\n")

    def add(line_number, column, severity, code, message):
        diagnostics.append(Diagnostic(line_number, column, severity, code, message))

    stack = []                 # (block, line_number)
    mode = None                # python / shell / comment
    mode_line = 0
    defined_functions = {}     # (namespace path, name) -> line
    declared_types = set()
    loaded = set()
    namespaces = []
    assigned = {}              # name -> first line
    statements_info = []       # (line_number, statement, code_line)
    reachable_after_return = {}
    test_has_assert = {}
    after_return_block = None

    for number, raw in enumerate(lines, start=1):
        stripped = raw.strip()
        if mode == "python":
            if stripped == "]]]":
                mode = None
            continue
        if mode == "shell":
            if stripped == "```":
                mode = None
            continue
        if mode == "comment":
            if "///" in stripped:
                mode = None
            continue
        if not stripped or stripped.startswith("//"):
            continue
        if stripped == "[[[":
            mode, mode_line = "python", number
            continue
        if stripped in _SHELL_FENCES:
            mode, mode_line = "shell", number
            continue
        if "///" in stripped:
            if stripped.count("///") < 2:
                mode, mode_line = "comment", number
            continue

        code = strip_comment(stripped)
        for statement in split_statements(code):
            statements_info.append((number, statement, code))
            kind, block = classify(statement)
            first_word = statement.split(None, 1)[0].casefold() if statement.split() else ""

            load_match = re.fullmatch(r"(?:load|import)\s+([A-Za-z_][\w:]*)(?:\s+as\s+\w+)?", statement, re.IGNORECASE)
            if load_match:
                loaded.add(load_match.group(1))

            if kind == "open":
                if block == "func":
                    match = _FUNC_NAME.match(statement)
                    if match:
                        key = (tuple(namespaces), match.group(1))
                        if key in defined_functions:
                            add(number, 1, "warning", "W104",
                                f"Function `{match.group(1)}` is already defined on line {defined_functions[key]}")
                        defined_functions[key] = number
                elif block in ("struct", "record", "enum"):
                    declared_types.add(statement.split()[-1] if block == "enum" else re.sub(r"^(?:public|private)\s+", "", statement, flags=re.I).split()[1])
                elif block == "namespace":
                    namespaces.append(statement.split()[-1])
                if block == "test":
                    test_has_assert[number] = False
                if block in ("for", "while", "if"):
                    header = _blank_strings(statement)
                    condition = re.sub(r"==|!=|<=|>=|:=", "  ", header[len(first_word):])
                    if block != "for" and re.search(r"(?<![=!<>])=(?!=)", condition):
                        add(number, 1, "warning", "W106", "Assignment in a condition; did you mean `==`?")
                stack.append((block, number))
                after_return_block = None
            elif kind == "close":
                if not stack:
                    add(number, 1, "error", "E001", f"`{statement}` has no matching block to close")
                else:
                    expected_block, opened = stack[-1]
                    if expected_block != block:
                        add(number, 1, "error", "E001",
                            f"`{statement}` closes a {block} block, but the open block is {expected_block} (line {opened})")
                        # try to recover by popping to the matching block
                        for position in range(len(stack) - 1, -1, -1):
                            if stack[position][0] == block:
                                del stack[position:]
                                break
                    else:
                        stack.pop()
                        if block == "namespace" and namespaces:
                            namespaces.pop()
                after_return_block = None
            elif kind == "mid":
                if not stack:
                    add(number, 1, "error", "E001", f"`{statement}` appears outside of a block")
                after_return_block = None
            else:
                if first_word == "assert" and stack:
                    for position in range(len(stack) - 1, -1, -1):
                        if stack[position][0] == "test":
                            test_has_assert[stack[position][1]] = True
                            break
                if after_return_block is not None and stack and stack[-1][1] == after_return_block[0]:
                    add(number, 1, "warning", "W105", f"Unreachable code after `return` on line {after_return_block[1]}")
                    after_return_block = None
                if first_word == "return" and stack:
                    after_return_block = (stack[-1][1], number)
                assignment = _ASSIGNMENT.match(statement)
                if assignment and not re.match(r"(?:static|public|private)\b", statement, re.I):
                    name = assignment.group(1)
                    if name not in assigned:
                        assigned[name] = number

    for block, opened in stack:
        add(opened, 1, "error", "E001", f"`{block}` block is never closed")
    if mode is not None:
        add(mode_line, 1, "error", "E002", f"Unterminated {mode} block")

    for number, has_assert in test_has_assert.items():
        if not has_assert:
            add(number, 1, "warning", "W107", "Test has no `assert`")

    # unused variables: appearing only at their assignment
    code_text = "\n".join(_blank_strings(strip_comment(s)) for _, s, _ in statements_info)
    full_text = "\n".join(s for _, s, _ in statements_info)
    for name, number in assigned.items():
        if name.startswith("_"):
            continue
        occurrences = len(re.findall(r"(?<![\w.])" + re.escape(name) + r"(?!\w)", code_text))
        interpolated = len(re.findall(r"\$\{[^}]*(?<![\w.])" + re.escape(name) + r"(?!\w)", full_text))
        # the assignment itself counts as one occurrence
        if occurrences + interpolated <= 1:
            add(number, 1, "warning", "W101", f"Variable `{name}` is assigned but never used")

    # function calls
    local_names = {name for (_, name) in defined_functions} | declared_types
    reported = set()
    for number, statement, _ in statements_info:
        if re.match(r"(?:(?:public|private)\s+)?(?:static\s+func|func\s+static|func)\s", statement, re.IGNORECASE):
            continue
        scan = _blank_strings(statement)
        for match in _CALL.finditer(scan):
            name = match.group(1)
            if name in _PY_KEYWORDS:
                continue
            if "::" in name:
                root = name.split("::")[0]
                if root in local_names or root in namespaces:
                    continue
                known_root = root in module_roots or root in {n.split("::")[0] for n in loaded}
                if modules and root in module_roots and not any(
                        name.startswith(m + "::") and True for m in modules if m in loaded or m.split("::")[0] in loaded):
                    key = (root, number)
                    if key not in reported and not any(l.split("::")[0] == root for l in loaded):
                        reported.add(key)
                        add(number, match.start() + 1, "warning", "W103", f"`{name}` is used but `load {root}` was never written")
                elif not known_root and modules:
                    key = (name, number)
                    if key not in reported:
                        reported.add(key)
                        add(number, match.start() + 1, "warning", "W102", f"Unknown function `{name}`")
                continue
            if name in local_names or name in builtins or not builtins:
                continue
            if name in {n.split("::")[-1] for n in loaded}:
                continue
            key = (name, number)
            if key not in reported:
                reported.add(key)
                add(number, match.start() + 1, "warning", "W102", f"Unknown function `{name}`")

    diagnostics.sort(key=lambda d: (d.line, d.column, d.code))
    return diagnostics
