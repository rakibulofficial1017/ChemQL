// regex — Regular-expression matching, extraction, splitting, and replacing. (ChemQL standard library)

[[[
def _r_compile(pattern, flags=""):
    import re
    if not isinstance(pattern, str):
        raise ValueError("pattern must be text.")
    mask = 0
    for flag in str(flags).casefold():
        if flag == "i":
            mask |= re.IGNORECASE
        elif flag == "m":
            mask |= re.MULTILINE
        elif flag == "s":
            mask |= re.DOTALL
        elif flag == "x":
            mask |= re.VERBOSE
        else:
            raise ValueError("Unknown flag " + repr(flag) + ". Use i, m, s, x.")
    try:
        return re.compile(pattern, mask)
    except re.error as exc:
        raise ValueError("Invalid pattern: " + str(exc)) from exc

def _r_subject(value):
    if not isinstance(value, str):
        raise ValueError("text must be text.")
    return value

def _r_is_valid(pattern):
    """True if the pattern is a valid regular expression."""
    try:
        _r_compile(pattern)
        return True
    except ValueError:
        return False

def _r_is_match(pattern, text, flags=""):
    """True if the pattern matches anywhere in the text."""
    return _r_compile(pattern, flags).search(_r_subject(text)) is not None

def _r_full_match(pattern, text, flags=""):
    """True if the pattern matches the whole text."""
    return _r_compile(pattern, flags).fullmatch(_r_subject(text)) is not None

def _r_search(pattern, text, flags=""):
    """The first matching piece of text, or None."""
    match = _r_compile(pattern, flags).search(_r_subject(text))
    return match.group(0) if match else None

def _r_first_index(pattern, text, flags=""):
    """Position of the first match, or -1."""
    match = _r_compile(pattern, flags).search(_r_subject(text))
    return match.start() if match else -1

def _r_find_all(pattern, text, flags=""):
    """Every non-overlapping match as text."""
    return [m.group(0) for m in _r_compile(pattern, flags).finditer(_r_subject(text))]

def _r_count_matches(pattern, text, flags=""):
    """How many non-overlapping matches there are."""
    return len(_r_find_all(pattern, text, flags))

def _r_groups(pattern, text, flags=""):
    """The capture groups of the first match, or None."""
    match = _r_compile(pattern, flags).search(_r_subject(text))
    return list(match.groups()) if match else None

def _r_named_groups(pattern, text, flags=""):
    """Named capture groups of the first match as a dictionary, or None."""
    match = _r_compile(pattern, flags).search(_r_subject(text))
    return match.groupdict() if match else None

def _r_find_all_groups(pattern, text, flags=""):
    """Capture groups of every match, one list per match."""
    return [list(m.groups()) for m in _r_compile(pattern, flags).finditer(_r_subject(text))]

def _r_split_by(pattern, text, flags=""):
    """Split text wherever the pattern matches."""
    return _r_compile(pattern, flags).split(_r_subject(text))

def _r_replace_all(pattern, replacement, text, flags=""):
    """Replace every match (use \\1 or \\g<name> in the replacement for groups)."""
    return _r_compile(pattern, flags).sub(replacement, _r_subject(text))

def _r_replace_first(pattern, replacement, text, flags=""):
    """Replace only the first match."""
    return _r_compile(pattern, flags).sub(replacement, _r_subject(text), count=1)

def _r_escape_text(text):
    """Escape special characters so text matches literally."""
    import re
    return re.escape(_r_subject(text))

def _r_extract_numbers(text):
    """Every number in the text (integers, decimals, exponents) as numbers."""
    import re
    found = re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", _r_subject(text))
    return [int(item) if re.fullmatch(r"[-+]?\d+", item) else float(item) for item in found]
]]]

public func is_valid{pattern}
    return _r_is_valid(pattern)
endfunc

public func is_match{pattern, text, flags=''}
    return _r_is_match(pattern, text, flags)
endfunc

public func full_match{pattern, text, flags=''}
    return _r_full_match(pattern, text, flags)
endfunc

public func search{pattern, text, flags=''}
    return _r_search(pattern, text, flags)
endfunc

public func first_index{pattern, text, flags=''}
    return _r_first_index(pattern, text, flags)
endfunc

public func find_all{pattern, text, flags=''}
    return _r_find_all(pattern, text, flags)
endfunc

public func count_matches{pattern, text, flags=''}
    return _r_count_matches(pattern, text, flags)
endfunc

public func groups{pattern, text, flags=''}
    return _r_groups(pattern, text, flags)
endfunc

public func named_groups{pattern, text, flags=''}
    return _r_named_groups(pattern, text, flags)
endfunc

public func find_all_groups{pattern, text, flags=''}
    return _r_find_all_groups(pattern, text, flags)
endfunc

public func split_by{pattern, text, flags=''}
    return _r_split_by(pattern, text, flags)
endfunc

public func replace_all{pattern, replacement, text, flags=''}
    return _r_replace_all(pattern, replacement, text, flags)
endfunc

public func replace_first{pattern, replacement, text, flags=''}
    return _r_replace_first(pattern, replacement, text, flags)
endfunc

public func escape_text{text}
    return _r_escape_text(text)
endfunc

public func extract_numbers{text}
    return _r_extract_numbers(text)
endfunc
