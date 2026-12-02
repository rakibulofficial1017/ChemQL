// text::utils — Padding, case conversion, slugs, wrapping, and similarity for text. (ChemQL standard library)

[[[
def _tu_text(value, name="text"):
    if not isinstance(value, str):
        raise ValueError(name + " must be text.")
    return value

def _tu_split_words(text):
    import re
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\g<1> \g<2>", _tu_text(text))
    spaced = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\g<1> \g<2>", spaced)
    return [w for w in re.split(r"[^A-Za-z0-9]+", spaced) if w]

def _tu_pad_left(text, width, fill=" "):
    """Pad on the left to a minimum width."""
    if len(_tu_text(fill, "fill")) != 1:
        raise ValueError("fill must be a single character.")
    return _tu_text(text).rjust(int(width), fill)

def _tu_pad_right(text, width, fill=" "):
    """Pad on the right to a minimum width."""
    if len(_tu_text(fill, "fill")) != 1:
        raise ValueError("fill must be a single character.")
    return _tu_text(text).ljust(int(width), fill)

def _tu_center(text, width, fill=" "):
    """Centre within a minimum width."""
    if len(_tu_text(fill, "fill")) != 1:
        raise ValueError("fill must be a single character.")
    return _tu_text(text).center(int(width), fill)

def _tu_truncate(text, length, suffix="..."):
    """Shorten to at most `length` characters, ending with suffix when cut."""
    value, length = _tu_text(text), int(length)
    if length < len(suffix):
        raise ValueError("length must be at least the suffix length.")
    return value if len(value) <= length else value[:length - len(suffix)] + suffix

def _tu_words(text):
    """Split into words (letters and digits)."""
    import re
    return re.findall(r"[A-Za-z0-9']+", _tu_text(text))

def _tu_word_count(text):
    """Number of words."""
    return len(_tu_words(text))

def _tu_lines(text):
    """Split into lines without line endings."""
    return _tu_text(text).splitlines()

def _tu_snake_case(text):
    """hello_world"""
    return "_".join(w.lower() for w in _tu_split_words(text))

def _tu_kebab_case(text):
    """hello-world"""
    return "-".join(w.lower() for w in _tu_split_words(text))

def _tu_camel_case(text):
    """helloWorld"""
    words = [w.lower() for w in _tu_split_words(text)]
    return words[0] + "".join(w.capitalize() for w in words[1:]) if words else ""

def _tu_pascal_case(text):
    """HelloWorld"""
    return "".join(w.capitalize() for w in _tu_split_words(text))

def _tu_slugify(text):
    """URL-friendly lowercase text with hyphens."""
    import re
    import unicodedata
    ascii_text = unicodedata.normalize("NFKD", _tu_text(text)).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")

def _tu_is_palindrome(text):
    """True if text reads the same backwards, ignoring case, spaces and punctuation."""
    cleaned = [c.casefold() for c in _tu_text(text) if c.isalnum()]
    return cleaned == cleaned[::-1]

def _tu_is_numeric(text):
    """True if text can be read as a number."""
    try:
        float(_tu_text(text).strip())
        return True
    except ValueError:
        return False

def _tu_levenshtein(first, second):
    """Edit distance: fewest single-character changes turning one text into the other."""
    a, b = _tu_text(first, "first"), _tu_text(second, "second")
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb)))
        previous = current
    return previous[-1]

def _tu_similarity(first, second):
    """Similarity from 0 (different) to 1 (identical)."""
    a, b = _tu_text(first, "first"), _tu_text(second, "second")
    longest = max(len(a), len(b))
    return 1.0 if longest == 0 else 1 - _tu_levenshtein(a, b) / longest

def _tu_wrap(text, width):
    """Wrap text into a list of lines of at most `width` characters."""
    import textwrap
    if int(width) < 1:
        raise ValueError("width must be at least 1.")
    return textwrap.wrap(_tu_text(text), int(width))

def _tu_indent(text, prefix="    "):
    """Add a prefix to the start of every non-empty line."""
    import textwrap
    return textwrap.indent(_tu_text(text), _tu_text(prefix, "prefix"))

def _tu_dedent(text):
    """Remove common leading whitespace from every line."""
    import textwrap
    return textwrap.dedent(_tu_text(text))

def _tu_remove_prefix(text, prefix):
    """Remove a prefix if present."""
    value, prefix = _tu_text(text), _tu_text(prefix, "prefix")
    return value[len(prefix):] if prefix and value.startswith(prefix) else value

def _tu_remove_suffix(text, suffix):
    """Remove a suffix if present."""
    value, suffix = _tu_text(text), _tu_text(suffix, "suffix")
    return value[:len(value) - len(suffix)] if suffix and value.endswith(suffix) else value

def _tu_repeat_text(text, count):
    """Repeat text `count` times."""
    if int(count) < 0:
        raise ValueError("count must not be negative.")
    return _tu_text(text) * int(count)

def _tu_contains_any(text, *parts):
    """True if text contains any of the given pieces."""
    value = _tu_text(text)
    return any(part in value for part in parts)
]]]

public func pad_left{text, width, fill=' '}
    return _tu_pad_left(text, width, fill)
endfunc

public func pad_right{text, width, fill=' '}
    return _tu_pad_right(text, width, fill)
endfunc

public func center{text, width, fill=' '}
    return _tu_center(text, width, fill)
endfunc

public func truncate{text, length, suffix='...'}
    return _tu_truncate(text, length, suffix)
endfunc

public func words{text}
    return _tu_words(text)
endfunc

public func word_count{text}
    return _tu_word_count(text)
endfunc

public func lines{text}
    return _tu_lines(text)
endfunc

public func snake_case{text}
    return _tu_snake_case(text)
endfunc

public func kebab_case{text}
    return _tu_kebab_case(text)
endfunc

public func camel_case{text}
    return _tu_camel_case(text)
endfunc

public func pascal_case{text}
    return _tu_pascal_case(text)
endfunc

public func slugify{text}
    return _tu_slugify(text)
endfunc

public func is_palindrome{text}
    return _tu_is_palindrome(text)
endfunc

public func is_numeric{text}
    return _tu_is_numeric(text)
endfunc

public func levenshtein{first, second}
    return _tu_levenshtein(first, second)
endfunc

public func similarity{first, second}
    return _tu_similarity(first, second)
endfunc

public func wrap{text, width}
    return _tu_wrap(text, width)
endfunc

public func indent{text, prefix='    '}
    return _tu_indent(text, prefix)
endfunc

public func dedent{text}
    return _tu_dedent(text)
endfunc

public func remove_prefix{text, prefix}
    return _tu_remove_prefix(text, prefix)
endfunc

public func remove_suffix{text, suffix}
    return _tu_remove_suffix(text, suffix)
endfunc

public func repeat_text{text, count}
    return _tu_repeat_text(text, count)
endfunc

public func contains_any
    return _tu_contains_any(*arguments)
endfunc
