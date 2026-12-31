"""Pure (terminal-independent) helpers shared by CodecQL's editors.

Highlighting (ANSI output), colour themes, the search-query language, clipboard access and
the lightweight diagnostics live here so that both the Textual editor (`codecql`) and the
raw-terminal fallback (`codecql_legacy`) can use them without importing each other's
terminal handling.
"""
import os
import re
import json
import keyword
import builtins
import shutil
import subprocess
import sys

from .highlighting import HighlightProfiles

def _write_system_clipboard(text):
    """Copy text to the host system clipboard when a clipboard command exists."""
    commands = []
    if os.name == "nt":
        commands = [["clip"]]
    elif "WSL_DISTRO_NAME" in os.environ:
        commands = [["clip.exe"]]
    elif sys.platform == "darwin":
        commands = [["pbcopy"]]
    else:
        commands = [["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]]

    for command in commands:
        if shutil.which(command[0]):
            subprocess.run(
                command, input=text, text=True, encoding="utf-8",
                check=True, timeout=3,
            )
            return True
    return False


def _read_system_clipboard():
    """Read text from the host system clipboard, or None if unavailable.

    Symmetric with _write_system_clipboard(): tries the clipboard first so
    Ctrl+V pastes whatever is actually on the OS clipboard (not just text
    the editor itself copied earlier), falling back to the editor's own
    clipboard when no system tool is available.
    """
    if os.name == "nt":
        try:
            import ctypes
            CF_UNICODETEXT = 13
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            if not user32.OpenClipboard(0):
                return None
            try:
                handle = user32.GetClipboardData(CF_UNICODETEXT)
                if not handle:
                    return None
                pointer = kernel32.GlobalLock(handle)
                if not pointer:
                    return None
                try:
                    text = ctypes.wstring_at(pointer)
                finally:
                    kernel32.GlobalUnlock(handle)
            finally:
                user32.CloseClipboard()
            return text.replace("\r\n", "\n").replace("\r", "\n")
        except OSError:
            return None

    if "WSL_DISTRO_NAME" in os.environ and shutil.which("clip.exe"):
        # clip.exe can only write; WSL has no native clipboard reader, so ask
        # the host's PowerShell for it instead.
        try:
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-Command", "Get-Clipboard"],
                capture_output=True, text=True, encoding="utf-8", timeout=3,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        return result.stdout.replace("\r\n", "\n").rstrip("\n") if result.returncode == 0 else None

    if sys.platform == "darwin":
        commands = [["pbpaste"]]
    else:
        commands = [
            ["wl-paste", "-n"],
            ["xclip", "-selection", "clipboard", "-o"],
            ["xsel", "--clipboard", "--output"],
        ]
    for command in commands:
        if not shutil.which(command[0]):
            continue
        try:
            result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=3)
        except (OSError, subprocess.SubprocessError):
            continue
        if result.returncode == 0:
            return result.stdout.replace("\r\n", "\n")
    return None



def _parse_search_query(query):
    flags = ""
    pattern = query
    if ":" in query:
        prefix, remainder = query.split(":", 1)
        if prefix and all(flag in "rlwi" for flag in prefix):
            if "r" in prefix and "l" in prefix:
                raise ValueError("Use either `r` or `l`, not both")
            flags = prefix
            pattern = remainder

    expression = pattern if "r" in flags else re.escape(pattern)
    if "w" in flags:
        expression = rf"(?<!\w)(?:{expression})(?!\w)"
    ignore_case = "i" in flags or not flags
    return re.compile(expression, re.IGNORECASE if ignore_case else 0)



RESET = "\x1b[0m"
DIM = "\x1b[2m"


def load_color_styles():
    config_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "colors.json")
    try:
        with open(config_path, encoding="utf-8") as config_file:
            config = json.load(config_file)
    except FileNotFoundError:
        # Keep informational flags such as --version usable without the theme
        # file. The editor still gets a readable built-in ANSI palette.
        syntax_colors = {
            "comment": 244, "string": 114, "number": 179,
            "formula": 117, "operator": 213, "delimiter": 250,
            "command": 81, "keyword": 141, "constant": 215,
            "type": 150, "source": 110, "condition": 180,
            "property": 116, "builtin": 222,
        }
        ui_colors = {"line_numbers": 244, "status_background": 24,
                     "status_foreground": 255, "selection_background": 24}
        config = {
            "syntax": {key: {"ansi256": value} for key, value in syntax_colors.items()},
            "ui": {
                "line_numbers": {"ansi256": ui_colors["line_numbers"]},
                "status_background": {"ansi256": ui_colors["status_background"], "channel": "background"},
                "status_foreground": {"ansi256": ui_colors["status_foreground"]},
                "selection_background": {"ansi256": ui_colors["selection_background"], "channel": "background"},
            },
        }
    groups = {}
    for group_name in ("syntax", "ui"):
        colors = config.get(group_name)
        if not isinstance(colors, dict):
            raise ValueError(f"Expected a '{group_name}' object in {config_path}")
        styles = {}
        for category, details in colors.items():
            if not isinstance(details, dict):
                raise ValueError(f"Color definition for '{category}' must be an object")
            color = details.get("ansi256")
            channel = details.get("channel", "foreground")
            if not isinstance(color, int) or isinstance(color, bool) or not 0 <= color <= 255:
                raise ValueError(f"Color definition for '{category}' needs an ANSI 256 color number")
            if channel not in {"foreground", "background"}:
                raise ValueError(f"Color definition for '{category}' has an invalid channel")
            ansi_channel = 38 if channel == "foreground" else 48
            styles[category] = f"\x1b[{ansi_channel};5;{color}m"
        groups[group_name] = styles
    return groups


COLOR_STYLES = load_color_styles()
HIGHLIGHT_STYLES = COLOR_STYLES["syntax"]
UI_STYLES = COLOR_STYLES["ui"]
MUTED = UI_STYLES["line_numbers"]
STATUS_BG = UI_STYLES["status_background"]
STATUS_FG = UI_STYLES["status_foreground"]
# .get() with a fallback so a colors.json saved before this key existed
# (by a user who customized their theme) still loads instead of KeyError-ing.
SELECTION_BG = UI_STYLES.get("selection_background", "\x1b[48;5;24m")

COMMANDS = {
    "search", "source", "list", "clear", "return", "exit", "findel",
    "findmol", "findre", "set", "add", "remove", "react", "predict", "balance",
    "conditions", "view", "help", "dump", "version", "let", "unset",
    "variables", "func", "define", "load", "import", "signal", "fix",
    "cleanup", "arguments", "kwarguments", "algebra", "sym"
}
CONTROL_KEYWORDS = {
    "if", "elif", "else", "endif", "for", "while", "in", "endfor",
    "endwhile", "break", "continue", "skip", "endblock", "from", "as", "public",
    "private", "required", "struct", "record", "enum", "endstruct", "static",
    "endrecord", "endenum", "namespace", "endnamespace",
}
WORD_OPERATORS = {
    "and", "or", "has", "like", "like!", "likep", "sort", "limit",
    "count", "first", "last", "asc", "desc", "union", "intersection",
}
SOURCES = {"elements", "molecules", "reactions"}
CONDITIONS = {
    "temperature", "pressure", "catalyst", "catalysts", "standard",
    "room", "c", "f", "k", "pa", "kpa", "mpa", "hpa", "bar",
    "atm", "torr", "mmhg", "psi",
}
PROPERTIES = set("""
name appearance atomic_mass boil category density discovered_by melt
molar_heat named_by number period group phase source bohr_model_image
bohr_model_3d spectral_img summary symbol xpos ypos wxpos wypos shells
electron_configuration electron_configuration_semantic electron_affinity
electronegativity_pauling ionization_energies cpk_hex cpk-hex image block
formula elements molecular_weight iupac_name smiles cid melting_point
boiling_point state bonds total_bond_energy id equation reaction_type
reversible reactants products conditions notes
""".split())
PYTHON_BUILTINS = set(dir(builtins))
TOKEN_RE = re.compile(
    r"""(?P<comment>//.*$|#.*$)"""
    r"""|(?P<string>'''(?:\\.|[^\\])*?'''|\"\"\"(?:\\.|[^\\])*?\"\"\"|"""
    r"""'(?:\\.|[^'\\])*'?|"(?:\\.|[^"\\])*"?)"""
    r"""|(?P<formula>(?<![A-Za-z0-9_])(?-i:(?:[A-Z][a-z]?\d*)+)(?![A-Za-z0-9_]))"""
    r"""|(?P<number>(?<![\w.])[+-]?(?:\d+(?:\.\d*)?|\.\d+)"""
    r"""\s*(?:°\s*[cfk]|nm\^-?2|n/m\^?2|pa|kpa|mpa|hpa|bar|atm|torr|mmhg|psi|[cfk])?(?!\w))"""
    r"""|(?P<identifier>[A-Za-z_]\w*!?)"""
    r"""|(?P<operator><->|->|!=|==|>=|<=|:=|\+/-|[-+*/%=<>])"""
    r"""|(?P<delimiter>\{\{|\}\}|\[\[\[|\]\]\]|\{|\}|\[|\]|\(|\)|,|:|\.|;|\\|\?)""",
    re.IGNORECASE,
)
AUTO_INDENT = re.compile(
    r"^\s*(?:(?:(?:public|private)\s+)?(?:(?:static\s+)?func|func\s+static)\s+"
    r"[A-Za-z_]\w*(?:::[A-Za-z_]\w*)*(?:\.[A-Za-z_]\w*)?(?:\s*\{.*\})?$|"
    r"(?:func|define)\b.*(?:\{\}|\{)$|"
    r"(?:struct|record|enum)\s+\w+(?:\s+from\b.*)?$|"
    r"namespace\s+[A-Za-z_]\w*$|"
    r"(?:if|elif|else|for|while)\b.*|.*\\)$",
    re.IGNORECASE,
)


def _token_style(kind, value, profiles=None, filename=None):
    extension = os.path.splitext(filename or "")[1].casefold()
    is_chemql = extension == ".cql"
    is_python = extension == ".py"

    # These lexical categories are shared by all file types.
    if kind == "comment":
        return HIGHLIGHT_STYLES["comment"]
    if kind == "string":
        return HIGHLIGHT_STYLES["string"]
    if kind == "number":
        return HIGHLIGHT_STYLES["number"]
    if kind == "formula" and is_chemql and (
        any(char.isdigit() for char in value)
        or len(re.findall(r"[A-Z]", value)) > 1
    ):
        return HIGHLIGHT_STYLES["formula"]
    if kind == "operator":
        return HIGHLIGHT_STYLES["operator"]
    if kind == "delimiter":
        if value == "?" and is_chemql:
            return HIGHLIGHT_STYLES["command"]
        return HIGHLIGHT_STYLES["delimiter"]

    if kind != "identifier":
        return ""

    word = value.casefold()

    # User-defined profiles remain extension-specific and can add highlighting
    # for languages other than ChemQL.
    if profiles and filename:
        configured_style = profiles.get_keyword_style(filename, word)
        if configured_style:
            return parse_highlight_style(configured_style)

    if is_chemql:
        if word in {"true", "false", "none"}:
            category = "constant"
        elif word in {"enum", "struct", "record"}:
            category = "type"
        elif word in COMMANDS or word == "?":
            category = "command"
        elif word in CONTROL_KEYWORDS:
            category = "keyword"
        elif word in WORD_OPERATORS:
            category = "operator"
        elif word in SOURCES:
            category = "source"
        elif word in CONDITIONS:
            category = "condition"
        elif word in PROPERTIES:
            category = "property"
        elif word in PYTHON_BUILTINS:
            category = "builtin"
        else:
            return ""
        return HIGHLIGHT_STYLES[category]

    # Python files get Python's own keywords and built-ins, never ChemQL's.
    if is_python:
        if value in {"True", "False", "None"}:
            return HIGHLIGHT_STYLES["constant"]
        if keyword.iskeyword(value):
            return HIGHLIGHT_STYLES["keyword"]
        if value in PYTHON_BUILTINS:
            return HIGHLIGHT_STYLES["builtin"]

    if word in CONTROL_KEYWORDS:
        return HIGHLIGHT_STYLES["keyword"]

    # Plain-text and unknown extensions receive lexical styling only.
    return ""


MANIFEST_TOKEN_RE = re.compile(
    r"(?P<comment>#.*$)"
    r"|(?P<string>'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\")"
    r"|(?P<number>(?<![\w.])[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?(?!\w))"
    r"|(?P<literal>\b(?:true|false|null)\b)"
    r"|(?P<identifier>[A-Za-z_][A-Za-z0-9_-]*)"
    r"|(?P<operator>=)"
    r"|(?P<delimiter>[\[\]{}:,.])",
    re.IGNORECASE,
)
def load_highlighting_profiles():
    profiles = HighlightProfiles()

    main_config = os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "highlighting.json",
    )

    local_config = os.path.join(
        os.getcwd(),
        "highlighting.json",
    )

    loaded_paths = set()

    for path in (main_config, local_config):
        path = os.path.abspath(path)

        # Avoid loading the same file twice.
        if path in loaded_paths:
            continue

        loaded_paths.add(path)

        if os.path.isfile(path):
            profiles.load(path)

    return profiles

def _apply_manifest_syntax_highlighting(text, filename):
    """Highlight JSON/TOML package manifests with the editor's existing theme."""
    is_json = os.path.basename(filename).casefold() == "cqlpackage.json"
    is_toml = os.path.basename(filename).casefold() == "cqlpackage.toml"
    if not (is_json or is_toml):
        return None

    # TOML table headers are clearer when highlighted as a unit.
    stripped = text.lstrip()
    if is_toml and stripped.startswith("[") and stripped.endswith("]"):
        leading = text[:len(text) - len(stripped)]
        return leading + HIGHLIGHT_STYLES["type"] + stripped + RESET

    parts = []
    last_end = 0
    for match in MANIFEST_TOKEN_RE.finditer(text):
        parts.append(text[last_end:match.start()])
        token = match.group()
        kind = match.lastgroup
        tail = text[match.end():]
        style = ""

        if kind == "comment" and is_toml:
            style = HIGHLIGHT_STYLES["comment"]
        elif kind == "string":
            next_nonspace = tail.lstrip()[:1]
            if (is_json and next_nonspace == ":") or (is_toml and next_nonspace == "="):
                style = HIGHLIGHT_STYLES["property"]
            else:
                style = HIGHLIGHT_STYLES["string"]
        elif kind == "number":
            style = HIGHLIGHT_STYLES["number"]
        elif kind == "literal":
            # JSON literals are lowercase; TOML booleans are lowercase too.
            style = HIGHLIGHT_STYLES["constant"]
        elif kind == "identifier" and is_toml:
            if tail.lstrip().startswith("="):
                style = HIGHLIGHT_STYLES["property"]
            elif token.casefold() in {"true", "false", "inf", "nan"}:
                style = HIGHLIGHT_STYLES["constant"]
        elif kind == "operator":
            style = HIGHLIGHT_STYLES["operator"]
        elif kind == "delimiter" and token.strip():
            style = HIGHLIGHT_STYLES["delimiter"]

        if style:
            parts.extend((style, token, RESET))
        else:
            parts.append(token)
        last_end = match.end()
    parts.append(text[last_end:])
    return "".join(parts)

def parse_highlight_style(style):
    parts = style.split()
    codes = []

    named_styles = {
        "keyword": HIGHLIGHT_STYLES["keyword"],
        "command": HIGHLIGHT_STYLES["command"],
        "operator": HIGHLIGHT_STYLES["operator"],
        "string": HIGHLIGHT_STYLES["string"],
        "comment": HIGHLIGHT_STYLES["comment"],
        "number": HIGHLIGHT_STYLES["number"],
        "constant": HIGHLIGHT_STYLES["constant"],
        "type": HIGHLIGHT_STYLES["type"],
        "source": HIGHLIGHT_STYLES["source"],
        "condition": HIGHLIGHT_STYLES["condition"],
        "property": HIGHLIGHT_STYLES["property"],
        "builtin": HIGHLIGHT_STYLES["builtin"],
    }

    formatting = {
        "bold": "1",
        "dim": "2",
        "italic": "3",
        "underline": "4",
        "reverse": "7",
        "strike": "9",
    }

    for part in parts:
        part = part.casefold()

        if part in named_styles:
            # Existing theme styles are already ANSI escape sequences.
            codes.append(named_styles[part])

        elif part in formatting:
            codes.append(f"\033[{formatting[part]}m")

        elif re.fullmatch(r"#[0-9a-f]{6}", part):
            r, g, b = (
                int(part[i:i + 2], 16)
                for i in (1, 3, 5)
            )
            codes.append(f"\033[38;2;{r};{g};{b}m")

        elif part.startswith("bg:#") and re.fullmatch(
            r"bg:#[0-9a-f]{6}", part
        ):
            color = part[3:]
            r, g, b = (
                int(color[i:i + 2], 16)
                for i in (1, 3, 5)
            )
            codes.append(f"\033[48;2;{r};{g};{b}m")

        else:
            raise ValueError(f"Unknown highlight style component: {part}")

    return "".join(codes)


_MATH_FALLBACK_COLORS = {
    "math_command": 87, "math_symbol": 177, "math_env": 221, "math_function": 222,
    "math_constant": 209, "math_keyword": 75, "math_unknown": 196, "math_dollar": 244,
}


def _math_style(kind):
    """ANSI style for an algebra syntax kind (colors.json may predate the math_* keys)."""
    if kind in ("number", "operator", "delimiter", "command"):
        return HIGHLIGHT_STYLES.get(kind, "")
    style = HIGHLIGHT_STYLES.get(kind)
    if style is None:
        style = f"\x1b[38;5;{_MATH_FALLBACK_COLORS.get(kind, 250)}m"
    return style + ("\x1b[4m" if kind == "math_unknown" else "")


def _apply_math_highlighting(text, spans):
    parts, position = [], 0
    for start, end, kind in sorted(spans):
        if start < position:
            continue
        parts.append(text[position:start])
        style = _math_style(kind)
        parts.extend((style, text[start:end], RESET) if style else (text[start:end],))
        position = end
    parts.append(text[position:])
    return "".join(parts)


def apply_syntax_highlighting(text, filename=None, profiles=None):
    if filename:
        manifest_highlighting = _apply_manifest_syntax_highlighting(text, filename)
        if manifest_highlighting is not None:
            return manifest_highlighting
    if os.path.splitext(filename or "")[1].casefold() == ".cql":
        from .algebra import syntax as algebra_syntax
        spans = algebra_syntax.line_spans(text)
        if spans:
            return _apply_math_highlighting(text, spans)
        inline = algebra_syntax.inline_math_spans(text)
        if inline:
            # $...$ is maths; everything around it keeps the normal ChemQL highlighting
            parts, position = [], 0
            for match in algebra_syntax._INLINE_MATH.finditer(text):
                parts.append(apply_syntax_highlighting(text[position:match.start()], filename, profiles))
                parts.append(_apply_math_highlighting(
                    text[match.start():match.end()],
                    [(a - match.start(), b - match.start(), k) for a, b, k in inline
                     if match.start() <= a < match.end()]))
                position = match.end()
            parts.append(apply_syntax_highlighting(text[position:], filename, profiles))
            return "".join(parts)
    parts = []
    last_end = 0
    for match in TOKEN_RE.finditer(text):
        parts.append(text[last_end:match.start()])
        kind = match.lastgroup
        token = match.group()
        style = _token_style(kind, token, profiles, filename) if kind else ""
        if kind == "identifier" and os.path.splitext(filename or "")[1].casefold() == ".cql":
            prefix = text[:match.start()]
            if re.search(r"\b(?:enum|struct|record|namespace)\s+$", prefix, re.IGNORECASE):
                style = HIGHLIGHT_STYLES["type"]
            elif re.search(r"\bfunc\s+$", prefix, re.IGNORECASE):
                style = HIGHLIGHT_STYLES["builtin"]
        if style:
            parts.extend((style, token, RESET))
        else:
            parts.append(token)
        last_end = match.end()
    parts.append(text[last_end:])
    return "".join(parts)


def compute_diagnostics(lines, filename, kind):
    """Lightweight, line-aware diagnostics as (line number, severity, message) tuples.

    These checks encode ChemQL syntax/semantics (the `warn` statement, division-by-zero as
    a query condition, etc.), so they only apply to .cql files; anything else reports none.
    `kind` is "error" or "warning".
    """
    if os.path.splitext(filename or "")[1].casefold() != ".cql":
        return []
    found = []
    pairs = {"(": ")", "[": "]", "{": "}"}
    stack = []
    quote = None
    escaped = False

    for number, line in enumerate(lines, 1):
        if kind == "warning":
            if re.search(r"\b(?:TODO|FIXME|XXX)\b", line, re.I):
                found.append((number, "Warning", "TODO/FIXME marker"))
            if re.match(r"^\s*warn\s+", line, re.I):
                found.append((number, "Warning", "Explicit ChemQL warning"))
            if len(line) > 120:
                found.append((number, "Warning", "Line exceeds 120 characters"))
        elif re.search(r"(?<![\w.])\d+(?:\.\d+)?\s*/\s*0(?:\.0+)?(?![\w.])", line):
            found.append((number, "Error", "Division by zero"))

        # Scan delimiters while ignoring quoted strings and comments.
        for column, char in enumerate(line):
            if quote:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == quote:
                    quote = None
                continue
            if char in ("'", '"'):
                quote = char
            elif char in "#" or line[column:column + 2] == "//":
                break
            elif kind == "error" and char in pairs:
                stack.append((char, number, column))
            elif kind == "error" and char in pairs.values():
                if not stack or pairs[stack[-1][0]] != char:
                    found.append((number, "Error", f"Unmatched {char}"))
                else:
                    stack.pop()

        if kind == "error" and quote:
            # Only report an unclosed quote at the end of a line; escaped
            # quote handling above prevents false positives for normal strings.
            if not escaped:
                found.append((number, "Error", "Possibly unterminated string"))
            quote = None
            escaped = False

    if kind == "error":
        for opener, number, _column in stack:
            found.append((number, "Error", f"Unclosed {opener}"))
    return found

