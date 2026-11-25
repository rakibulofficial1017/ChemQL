// toml — Read and write TOML configuration text. (ChemQL standard library)

[[[
import datetime as _tm_datetime

def _tm_parse(toml_text):
    import tomllib
    if not isinstance(toml_text, str):
        raise ValueError("toml_text must be a string.")
    try:
        return tomllib.loads(toml_text)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError("Invalid TOML: " + str(exc)) from exc

def _tm_is_valid(toml_text):
    import tomllib
    if not isinstance(toml_text, str):
        return False
    try:
        tomllib.loads(toml_text)
        return True
    except tomllib.TOMLDecodeError:
        return False

def _tm_escape_string(value):
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    escaped = escaped.replace("\n", "\\n").replace("\t", "\\t").replace("\r", "\\r")
    return '"' + escaped + '"'

def _tm_format_scalar(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value != value:  # NaN
            return "nan"
        if value == float("inf"):
            return "inf"
        if value == float("-inf"):
            return "-inf"
        return repr(value)
    if isinstance(value, str):
        return _tm_escape_string(value)
    if isinstance(value, (_tm_datetime.datetime, _tm_datetime.date, _tm_datetime.time)):
        return value.isoformat()
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_tm_format_scalar(v) if not isinstance(v, dict) else _tm_format_inline_table(v) for v in value) + "]"
    if isinstance(value, dict):
        return _tm_format_inline_table(value)
    raise ValueError(f"Cannot write a value of type {type(value).__name__} as TOML.")

def _tm_format_inline_table(table):
    parts = [f"{_tm_key(k)} = {_tm_format_scalar(v)}" for k, v in table.items()]
    return "{ " + ", ".join(parts) + " }"

def _tm_key(name):
    name = str(name)
    if name and all(c.isalnum() or c in "_-" for c in name):
        return name
    return _tm_escape_string(name)

def _tm_is_array_of_tables(value):
    return isinstance(value, (list, tuple)) and value and all(isinstance(v, dict) for v in value)

def _tm_dumps(data, _prefix=()):
    if not isinstance(data, dict):
        raise ValueError("data must be a dictionary.")
    scalar_lines = []
    table_blocks = []
    for key, value in data.items():
        if isinstance(value, dict):
            table_blocks.append((key, value))
        elif _tm_is_array_of_tables(value):
            table_blocks.append((key, value))
        else:
            scalar_lines.append(f"{_tm_key(key)} = {_tm_format_scalar(value)}")
    lines = list(scalar_lines)
    for key, value in table_blocks:
        path = _prefix + (key,)
        header = ".".join(_tm_key(p) for p in path)
        if isinstance(value, dict):
            if lines:
                lines.append("")
            lines.append(f"[{header}]")
            lines.append(_tm_dumps(value, path))
        else:  # array of tables
            for entry in value:
                if lines:
                    lines.append("")
                lines.append(f"[[{header}]]")
                lines.append(_tm_dumps(entry, path))
    return "\n".join(lines).strip("\n")
]]]

public func parse{toml_text}
    return _tm_parse(toml_text)
endfunc

public func is_valid{toml_text}
    return _tm_is_valid(toml_text)
endfunc

public func dumps{data}
    return _tm_dumps(data)
endfunc
