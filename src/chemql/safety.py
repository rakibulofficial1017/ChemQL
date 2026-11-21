"""Static safety scanning for ChemQL packages, and the policy used by sandbox mode.

The scanner looks for things a package should not do silently: run shell
commands, execute dynamic code, touch the network or the file system, or hide
payloads.  It is a screening tool for a registry (and a helpful warning for
users), not a proof of safety.  Sandbox mode applies a strict allow-list to
untrusted code; it is defense in depth, not a security boundary.
"""
from __future__ import annotations

import ast
import io
import json
import re
import tarfile
from dataclasses import dataclass, field

__all__ = ["Finding", "ScanReport", "scan_cql_text", "scan_python_source", "scan_archive", "scan_path",
           "sandbox_violations", "SANDBOX_ALLOWED_MODULES", "SANDBOX_BLOCKED_BUILTINS",
           "SANDBOX_BLOCKED_MODULES", "SEVERITIES"]

SEVERITIES = ("critical", "high", "medium", "low")
_WEIGHT = {"critical": 100, "high": 40, "medium": 10, "low": 2}

_CRITICAL_MODULES = {"subprocess", "ctypes", "cffi", "pickle", "cPickle", "marshal", "shelve", "pty", "code",
                     "codeop", "runpy", "pdb", "imp"}
_HIGH_MODULES = {"os", "shutil", "socket", "ssl", "http", "urllib", "requests", "httpx", "aiohttp", "ftplib",
                 "smtplib", "telnetlib", "xmlrpc", "webbrowser", "multiprocessing", "importlib", "builtins",
                 "pkgutil", "zipimport", "gc", "inspect", "posix", "nt", "signal", "resource", "fcntl", "mmap",
                 "select", "selectors", "asyncio", "socketserver", "paramiko", "fabric", "winreg", "msvcrt"}
_MEDIUM_MODULES = {"sys", "threading", "tempfile", "glob", "pathlib", "zipfile", "tarfile", "gzip", "bz2",
                   "lzma", "sqlite3", "fileinput", "getpass", "pwd", "grp", "atexit", "concurrent", "queue",
                   "sched", "sysconfig", "site", "shlex", "fnmatch"}
_SAFE_MODULES = {"math", "cmath", "statistics", "fractions", "decimal", "random", "itertools", "functools",
                 "operator", "collections", "heapq", "bisect", "copy", "re", "json", "string", "textwrap",
                 "difflib", "datetime", "calendar", "time", "uuid", "hashlib", "hmac", "base64", "binascii",
                 "zlib", "html", "colorsys", "enum", "dataclasses", "typing", "numbers", "secrets",
                 "unicodedata", "csv", "keyword", "struct", "array", "abc", "contextlib", "locale", "platform",
                 "tkinter", "__future__", "io", "ipaddress"}
SANDBOX_ALLOWED_MODULES = {m for m in _SAFE_MODULES if m not in ("platform", "tkinter", "locale", "time", "io")}
SANDBOX_BLOCKED_BUILTINS = {"eval", "exec", "compile", "open", "__import__", "input", "breakpoint", "globals",
                            "locals", "vars", "getattr", "setattr", "delattr", "memoryview", "exit", "quit",
                            "help", "__builtins__", "__loader__", "__spec__"}
# ChemQL functions and standard-library modules that reach files, the shell, or the network.
SANDBOX_BLOCKED_MODULES = {"sql", "sysinfo", "pathlib", "http", "archive", "logs"}
_RISKY_CQL_MODULES = {
    "sql": ("medium", "S301", "uses the sql module (creates and writes database files)"),
    "sysinfo": ("medium", "S302", "uses sysinfo (reads environment variables and machine details)"),
    "http": ("high", "S303", "uses the http module (network access)"),
    "archive": ("medium", "S304", "uses the archive module (reads and writes archive files)"),
    "pathlib": ("medium", "S305", "uses the pathlib module (file system access)"),
    "logs": ("low", "S306", "uses the logs module (writes log files)"),
}
_FILE_WRITE_BUILTINS = {"write_text", "write_json", "write_csv"}
_FILE_READ_BUILTINS = {"read_text", "read_json", "read_csv", "read_lines", "list_files", "file_exists", "print_image"}
_DANGEROUS_CALLS = {
    "eval": ("critical", "P101", "calls eval() on dynamic code"),
    "exec": ("critical", "P102", "calls exec() on dynamic code"),
    "compile": ("critical", "P103", "calls compile() to build code at run time"),
    "__import__": ("critical", "P104", "imports modules dynamically with __import__"),
    "breakpoint": ("medium", "P105", "calls breakpoint()"),
    "globals": ("medium", "P106", "reads globals()"),
    "locals": ("medium", "P107", "reads locals()"),
    "vars": ("medium", "P108", "calls vars()"),
    "input": ("low", "P109", "reads from standard input"),
    "memoryview": ("medium", "P110", "uses memoryview"),
}
_DANGEROUS_ATTR_CALLS = {
    ("os", "system"): ("critical", "P201", "runs a shell command with os.system"),
    ("os", "popen"): ("critical", "P202", "runs a shell command with os.popen"),
    ("os", "remove"): ("high", "P203", "deletes files"), ("os", "unlink"): ("high", "P203", "deletes files"),
    ("os", "rmdir"): ("high", "P203", "deletes directories"), ("os", "rename"): ("high", "P204", "renames files"),
    ("os", "chmod"): ("high", "P205", "changes file permissions"), ("os", "kill"): ("high", "P206", "kills processes"),
    ("os", "environ"): ("medium", "P207", "reads environment variables"), ("os", "getenv"): ("medium", "P207", "reads environment variables"),
    ("shutil", "rmtree"): ("high", "P208", "deletes directory trees"), ("shutil", "move"): ("high", "P209", "moves files"),
    ("shutil", "copy"): ("medium", "P210", "copies files"), ("shutil", "copyfile"): ("medium", "P210", "copies files"),
    ("sys", "exit"): ("low", "P211", "exits the interpreter"), ("sys", "modules"): ("medium", "P212", "inspects loaded modules"),
}
_DUNDER_ESCAPES = {"__class__", "__bases__", "__subclasses__", "__mro__", "__globals__", "__builtins__",
                   "__code__", "__dict__", "__reduce__", "__reduce_ex__", "__getattribute__", "__loader__",
                   "__import__", "__closure__", "__func__", "__self__", "__traceback__", "__base__"}
_SHELL_DANGER = re.compile(r"\b(?:rm\s+-[a-z]*r[a-z]*f?|curl|wget|nc|ncat|sudo|chmod|chown|mkfifo|dd|powershell|Invoke-Expression|iex|certutil|bitsadmin)\b", re.IGNORECASE)
_EXECUTABLE_SUFFIXES = {".exe": "high", ".dll": "high", ".so": "high", ".dylib": "high", ".bat": "high", ".cmd": "high",
                        ".ps1": "high", ".sh": "medium", ".py": "medium", ".pyc": "high", ".pyd": "high", ".jar": "high",
                        ".msi": "high", ".scr": "high", ".com": "high", ".vbs": "high", ".js": "medium"}
_MAGIC = ((b"MZ", "a Windows executable"), (b"\x7fELF", "a Linux executable"), (b"\xcf\xfa\xed\xfe", "a macOS executable"),
          (b"\xca\xfe\xba\xbe", "a macOS/Java executable"), (b"#!", "a script with a shebang"))


@dataclass
class Finding:
    severity: str
    code: str
    message: str
    file: str = ""
    line: int = 0

    def to_dict(self):
        return {"severity": self.severity, "code": self.code, "message": self.message, "file": self.file, "line": self.line}

    def format(self):
        where = f"{self.file}:{self.line}" if self.file and self.line else (self.file or "")
        return f"[{self.severity.upper()}] {where + ': ' if where else ''}{self.message} ({self.code})"


@dataclass
class ScanReport:
    findings: list = field(default_factory=list)
    files_scanned: int = 0

    @property
    def counts(self):
        return {s: sum(1 for f in self.findings if f.severity == s) for s in SEVERITIES}

    @property
    def score(self):
        return sum(_WEIGHT[f.severity] for f in self.findings)

    @property
    def verdict(self):
        counts = self.counts
        if counts["critical"] or counts["high"] >= 2:
            return "unsafe"
        if counts["high"] or counts["medium"]:
            return "review"
        return "safe"

    def to_dict(self):
        return {"verdict": self.verdict, "score": self.score, "counts": self.counts,
                "files_scanned": self.files_scanned, "findings": [f.to_dict() for f in self.findings]}

    def to_json(self):
        return json.dumps(self.to_dict())

    def summary(self):
        c = self.counts
        return (f"{self.verdict.upper()}: {c['critical']} critical, {c['high']} high, {c['medium']} medium, "
                f"{c['low']} low in {self.files_scanned} file(s)")


def _root(module):
    return module.split(".")[0]


def _module_finding(module, line, filename):
    root = _root(module)
    if module == "urllib.parse":
        return None
    if root in _CRITICAL_MODULES:
        return Finding("critical", "P301", f"imports `{module}`, which can run arbitrary code or programs", filename, line)
    if root in _HIGH_MODULES:
        return Finding("high", "P302", f"imports `{module}` (system, file or network access)", filename, line)
    if root in _MEDIUM_MODULES:
        return Finding("medium", "P303", f"imports `{module}` (file or process access)", filename, line)
    if root in _SAFE_MODULES:
        return None
    return Finding("medium", "P304", f"imports third-party or unknown module `{module}`", filename, line)


class _PythonVisitor(ast.NodeVisitor):
    def __init__(self, filename, base_line):
        self.filename = filename
        self.base = base_line
        self.findings = []
        self.imported = {}

    def add(self, node, severity, code, message):
        self.findings.append(Finding(severity, code, message, self.filename, self.base + getattr(node, "lineno", 1)))

    def visit_Import(self, node):
        for alias in node.names:
            finding = _module_finding(alias.name, self.base + node.lineno, self.filename)
            self.imported[alias.asname or _root(alias.name)] = _root(alias.name)
            if finding:
                self.findings.append(finding)
        self.generic_visit(node)

    def visit_ImportFrom(self, node):
        if node.module and node.level == 0:
            finding = _module_finding(node.module, self.base + node.lineno, self.filename)
            if finding:
                self.findings.append(finding)
            for alias in node.names:
                self.imported[alias.asname or alias.name] = _root(node.module)
                if _root(node.module) in ("os", "shutil", "sys") and (_root(node.module), alias.name) in _DANGEROUS_ATTR_CALLS:
                    severity, code, message = _DANGEROUS_ATTR_CALLS[(_root(node.module), alias.name)]
                    self.add(node, severity, code, f"imports `{alias.name}` from `{node.module}`: {message}")
        self.generic_visit(node)

    def visit_Call(self, node):
        func = node.func
        if isinstance(func, ast.Name):
            if func.id in _DANGEROUS_CALLS:
                severity, code, message = _DANGEROUS_CALLS[func.id]
                self.add(node, severity, code, message)
            elif func.id == "open":
                mode = ""
                if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
                    mode = str(node.args[1].value)
                for keyword in node.keywords:
                    if keyword.arg == "mode" and isinstance(keyword.value, ast.Constant):
                        mode = str(keyword.value.value)
                writing = any(ch in mode for ch in "wax+")
                self.add(node, "high" if writing else "medium", "P120" if writing else "P121",
                         "opens a file for writing" if writing else "opens a file")
            elif func.id in ("getattr", "setattr", "delattr"):
                attr = node.args[1] if len(node.args) > 1 else None
                if not (isinstance(attr, ast.Constant) and isinstance(attr.value, str)):
                    self.add(node, "high", "P130", f"{func.id}() with a computed attribute name")
        elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
            owner = self.imported.get(func.value.id, func.value.id)
            if owner in _CRITICAL_MODULES and owner == "subprocess":
                self.add(node, "critical", "P140", f"runs programs with subprocess.{func.attr}")
            elif owner == "socket" and func.attr != "gethostname":
                self.add(node, "high", "P141", f"network access with socket.{func.attr}")
            elif owner == "io" and func.attr in ("open", "FileIO", "open_code"):
                self.add(node, "medium", "P121", f"opens a file with io.{func.attr}")
            elif (owner, func.attr) in _DANGEROUS_ATTR_CALLS:
                severity, code, message = _DANGEROUS_ATTR_CALLS[(owner, func.attr)]
                self.add(node, severity, code, message)
            elif owner == "pathlib" or func.attr in ("write_text", "write_bytes", "unlink", "rmdir", "mkdir", "touch"):
                if func.attr in ("write_text", "write_bytes", "unlink", "rmdir", "mkdir", "touch"):
                    self.add(node, "medium", "P150", f"file-system call `.{func.attr}()`")
        elif isinstance(func, ast.Attribute) and func.attr in ("write_text", "write_bytes", "unlink", "rmdir"):
            self.add(node, "medium", "P150", f"file-system call `.{func.attr}()`")
        self.generic_visit(node)

    def visit_Attribute(self, node):
        if node.attr in _DUNDER_ESCAPES:
            self.add(node, "high", "P160", f"accesses `{node.attr}` (a common sandbox-escape technique)")
        elif isinstance(node.value, ast.Name) and (self.imported.get(node.value.id, node.value.id), node.attr) in (("os", "environ"), ("sys", "modules")):
            severity, code, message = _DANGEROUS_ATTR_CALLS[(self.imported.get(node.value.id, node.value.id), node.attr)]
            self.add(node, severity, code, message)
        self.generic_visit(node)

    def visit_Constant(self, node):
        if isinstance(node.value, str):
            text = node.value
            if len(text) > 400 and re.fullmatch(r"[A-Za-z0-9+/=\s]+", text):
                self.add(node, "medium", "P170", "contains a long encoded string (possible hidden payload)")
            if re.search(r"\{[^{}]*\.__\w+", text):
                self.add(node, "high", "P161", "string format expression reaches a dunder attribute")
        self.generic_visit(node)


def scan_python_source(source, filename="<python>", base_line=0):
    """Scan Python source text; returns a list of Finding."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return _scan_python_with_regex(source, filename, base_line)
    visitor = _PythonVisitor(filename, base_line)
    visitor.visit(tree)
    return visitor.findings


def _blank_strings(text):
    out, quote, escaped = [], None, False
    for ch in text:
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
                out.append(" " if ch != "\n" else "\n")
        else:
            if ch in ("'", '"'):
                quote = ch
            out.append(ch)
    return "".join(out)


def _scan_python_with_regex(source, filename, base_line, line_offset=0):
    """Fallback for text that is not valid Python (ChemQL expressions): token search outside strings."""
    findings = []
    code = _blank_strings(source)
    for number, line in enumerate(code.split("\n"), start=1):
        absolute = base_line + number + line_offset
        for name, (severity, rule, message) in _DANGEROUS_CALLS.items():
            if re.search(r"(?<![\w.])" + re.escape(name) + r"\s*\(", line):
                findings.append(Finding(severity, rule, message, filename, absolute))
        if re.search(r"(?<![\w.])open\s*\(", line):
            findings.append(Finding("medium", "P121", "opens a file", filename, absolute))
        for match in re.finditer(r"\b(os|subprocess|socket|shutil|sys|ctypes|pickle|importlib)\s*\.\s*(\w+)", line):
            owner, attr = match.groups()
            if owner == "subprocess":
                findings.append(Finding("critical", "P140", f"runs programs with subprocess.{attr}", filename, absolute))
            elif (owner, attr) in _DANGEROUS_ATTR_CALLS:
                severity, rule, message = _DANGEROUS_ATTR_CALLS[(owner, attr)]
                findings.append(Finding(severity, rule, message, filename, absolute))
            elif owner in ("socket", "ctypes", "pickle", "importlib"):
                findings.append(Finding("critical" if owner in ("ctypes", "pickle") else "high", "P302",
                                        f"uses `{owner}.{attr}`", filename, absolute))
        for dunder in _DUNDER_ESCAPES:
            if re.search(r"\.\s*" + re.escape(dunder) + r"\b", line):
                findings.append(Finding("high", "P160", f"accesses `{dunder}` (a common sandbox-escape technique)", filename, absolute))
    return findings


def scan_cql_text(text, filename="<source>"):
    """Scan the text of a .cql file; returns a list of Finding."""
    findings = []
    lines = text.replace("\r\n", "\n").split("\n")
    i = 0
    while i < len(lines):
        raw = lines[i]
        stripped = raw.strip()
        number = i + 1
        if stripped == "[[[":
            j = i + 1
            while j < len(lines) and lines[j].strip() != "]]]":
                j += 1
            block = "\n".join(lines[i + 1:j])
            findings.extend(scan_python_source(block, filename, base_line=i + 1))
            i = j + 1
            continue
        if stripped in ("```", "```bash", "```sh", "```cmd", "```terminal"):
            j = i + 1
            while j < len(lines) and lines[j].strip() != "```":
                j += 1
            body = "\n".join(lines[i + 1:j])
            severity = "critical" if _SHELL_DANGER.search(body) else "high"
            findings.append(Finding(severity, "S201", "runs shell commands" + (" (includes download, delete or privilege commands)" if severity == "critical" else ""), filename, number))
            i = j + 1
            continue
        if "///" in stripped and stripped.count("///") < 2:
            j = i + 1
            while j < len(lines) and "///" not in lines[j]:
                j += 1
            i = j + 1
            continue
        if not stripped or stripped.startswith("//"):
            i += 1
            continue
        code = _strip_cql_comment(raw)
        blanked = _blank_strings(code)
        for match in re.finditer(r"`([^`]*)`", code):
            severity = "critical" if _SHELL_DANGER.search(match.group(1)) else "high"
            findings.append(Finding(severity, "S202", "runs a shell command in backticks", filename, number))
        findings.extend(_scan_python_with_regex(code, filename, 0, line_offset=number - 1))
        for module, (severity, rule, message) in _RISKY_CQL_MODULES.items():
            if re.search(r"(?<![\w:])" + module + r"::", blanked) or re.match(r"\s*load\s+" + module + r"\b", code):
                findings.append(Finding(severity, rule, message, filename, number))
        for name in _FILE_WRITE_BUILTINS:
            if re.search(r"(?<![\w.:])" + name + r"\s*\{", blanked):
                findings.append(Finding("medium", "S210", f"writes files with {name}{{}}", filename, number))
        for name in _FILE_READ_BUILTINS:
            if re.search(r"(?<![\w.:])" + name + r"\s*\{", blanked):
                absolute = re.search(r"""[\"'](?:/|~|[A-Za-z]:\\|\.\./)""", code)
                findings.append(Finding("medium" if absolute else "low", "S211",
                                        f"reads files with {name}{{}}" + (" outside the working folder" if absolute else ""), filename, number))
        i += 1
    seen, unique = set(), []
    for finding in findings:
        key = (finding.code, finding.line, finding.message)
        if key not in seen:
            seen.add(key)
            unique.append(finding)
    return unique


def _strip_cql_comment(line):
    quote, escaped = None, False
    for i, ch in enumerate(line):
        if quote is not None:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
            continue
        if ch in ("'", '"', "`"):
            quote = ch
        elif line.startswith("//", i):
            return line[:i]
    return line


def scan_archive(source, max_files=5000, max_total=200 * 1024 * 1024):
    """Scan a .tar.gz package (path or file object); returns a ScanReport."""
    report = ScanReport()
    opener = {"fileobj": source} if hasattr(source, "read") else {"name": str(source)}
    try:
        archive = tarfile.open(mode="r:*", **opener)
    except (tarfile.TarError, OSError) as exc:
        report.findings.append(Finding("high", "A001", f"cannot read archive: {exc}"))
        return report
    with archive:
        members = archive.getmembers()
        if len(members) > max_files:
            report.findings.append(Finding("high", "A002", f"archive holds {len(members)} entries (limit {max_files})"))
            members = members[:max_files]
        total = 0
        for member in members:
            name = member.name.replace("\\", "/")
            parts = [p for p in name.split("/") if p]
            if name.startswith("/") or ".." in parts or (parts and re.match(r"^[A-Za-z]:", parts[0])):
                report.findings.append(Finding("critical", "A010", "path escapes the package folder", name))
                continue
            if member.issym() or member.islnk():
                report.findings.append(Finding("high", "A011", f"contains a link to `{member.linkname}`", name))
                continue
            if member.isdev() or member.isfifo():
                report.findings.append(Finding("high", "A012", "contains a device or pipe file", name))
                continue
            if not member.isfile():
                continue
            total += member.size
            if total > max_total:
                report.findings.append(Finding("high", "A003", "archive expands to more than 200 MB"))
                break
            report.files_scanned += 1
            suffix = "." + name.rsplit(".", 1)[-1].lower() if "." in name.rsplit("/", 1)[-1] else ""
            data = archive.extractfile(member)
            head = data.read(8) if data else b""
            for magic, label in _MAGIC:
                if head.startswith(magic) and suffix != ".cql":
                    report.findings.append(Finding("high", "A020", f"is {label}", name))
                    break
            if suffix in _EXECUTABLE_SUFFIXES and suffix != ".py":
                report.findings.append(Finding(_EXECUTABLE_SUFFIXES[suffix], "A021", f"contains a `{suffix}` file", name))
            if suffix in (".cql", ".py") and member.size <= 4 * 1024 * 1024:
                content = archive.extractfile(member).read().decode("utf-8", errors="replace")
                if suffix == ".cql":
                    report.findings.extend(scan_cql_text(content, name))
                else:
                    report.findings.append(Finding("medium", "A022", "ships a Python file (packages are normally .cql only)", name))
                    report.findings.extend(scan_python_source(content, name))
    report.findings.sort(key=lambda f: (SEVERITIES.index(f.severity), f.file, f.line))
    return report


def scan_path(path):
    """Scan a .cql file, a .tar.gz archive, or a folder of .cql files."""
    from pathlib import Path
    target = Path(path)
    if target.is_file() and (target.name.endswith((".tar.gz", ".tgz", ".tar"))):
        return scan_archive(target)
    report = ScanReport()
    files = [target] if target.is_file() else sorted(target.rglob("*.cql"))
    for file in files:
        report.files_scanned += 1
        report.findings.extend(scan_cql_text(file.read_text(encoding="utf-8", errors="replace"), str(file)))
    report.findings.sort(key=lambda f: (SEVERITIES.index(f.severity), f.file, f.line))
    return report


# ----- sandbox policy -----------------------------------------------------------

def sandbox_violations(tree):
    """Return a list of human-readable violations for a parsed Python tree."""
    problems = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name not in SANDBOX_ALLOWED_MODULES and alias.name != "urllib.parse" and _root(alias.name) not in SANDBOX_ALLOWED_MODULES:
                    problems.append(f"import of `{alias.name}` is not allowed")
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level or (module not in SANDBOX_ALLOWED_MODULES and module != "urllib.parse" and _root(module) not in SANDBOX_ALLOWED_MODULES):
                problems.append(f"import from `{'.' * node.level + module}` is not allowed")
        elif isinstance(node, ast.Name):
            if node.id in SANDBOX_BLOCKED_BUILTINS:
                problems.append(f"use of `{node.id}` is not allowed")
            elif node.id.startswith("__") and not node.id.startswith("__chemql_"):
                problems.append(f"name `{node.id}` is not allowed")
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__") and node.attr.endswith("__"):
                problems.append(f"access to `{node.attr}` is not allowed")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if re.search(r"\{[^{}]*\.__", node.value):
                problems.append("format strings may not reach dunder attributes")
    seen, unique = set(), []
    for problem in problems:
        if problem not in seen:
            seen.add(problem)
            unique.append(problem)
    return unique
