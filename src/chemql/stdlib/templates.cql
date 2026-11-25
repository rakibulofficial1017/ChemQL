// templates — Fill text templates: $name placeholders replaced from a
// dictionary. (ChemQL standard library)

[[[
import re as _tpl_re

_TPL_PLACEHOLDER = _tpl_re.compile(r"\$(\{(?P<braced>[A-Za-z_][A-Za-z0-9_]*)\}|(?P<plain>[A-Za-z_][A-Za-z0-9_]*)|(?P<digit>[0-9]+))")

def _tpl_name_of(match):
    return match.group("braced") or match.group("plain") or match.group("digit")

def _tpl_render(template, values):
    if not isinstance(template, str):
        raise ValueError("template must be text.")
    if not isinstance(values, dict):
        raise ValueError("values must be a dictionary.")
    missing = []

    def _repl(match):
        name = _tpl_name_of(match)
        if name not in values:
            missing.append(name)
            return ""
        return str(values[name])

    result = _TPL_PLACEHOLDER.sub(_repl, template)
    if missing:
        raise ValueError("Missing value(s) for: " + ", ".join(sorted(set(missing))))
    return result

def _tpl_render_safe(template, values):
    if not isinstance(template, str):
        raise ValueError("template must be text.")
    if not isinstance(values, dict):
        raise ValueError("values must be a dictionary.")

    def _repl(match):
        name = _tpl_name_of(match)
        if name not in values:
            return match.group(0)
        return str(values[name])

    return _TPL_PLACEHOLDER.sub(_repl, template)

def _tpl_placeholders(template):
    if not isinstance(template, str):
        raise ValueError("template must be text.")
    seen = []
    for match in _TPL_PLACEHOLDER.finditer(template):
        name = _tpl_name_of(match)
        if name not in seen:
            seen.append(name)
    return seen

def _tpl_render_each(template, items, separator="\n"):
    if not isinstance(items, (list, tuple)):
        raise ValueError("items must be a list of dictionaries.")
    return separator.join(_tpl_render(template, item) for item in items)

def _tpl_render_row(template, row):
    if not isinstance(row, (list, tuple)):
        raise ValueError("row must be a list.")
    values = {str(i + 1): v for i, v in enumerate(row)}
    return _tpl_render(template, values)
]]]

public func render{template, values}
    return _tpl_render(template, values)
endfunc

public func render_safe{template, values}
    return _tpl_render_safe(template, values)
endfunc

public func placeholders{template}
    return _tpl_placeholders(template)
endfunc

public func render_each{template, items, separator="\n"}
    return _tpl_render_each(template, items, separator)
endfunc

public func render_row{template, row}
    return _tpl_render_row(template, row)
endfunc
