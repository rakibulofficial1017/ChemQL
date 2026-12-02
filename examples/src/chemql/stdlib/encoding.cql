// encoding — Base64, hex, URL, HTML, and character-code encoding of text (UTF-8). (ChemQL standard library)

[[[
def _e_text(value, name="text"):
    if not isinstance(value, str):
        raise ValueError(name + " must be text.")
    return value

def _e_base64_encode(text):
    """Encode text as Base64."""
    import base64
    return base64.b64encode(_e_text(text).encode("utf-8")).decode("ascii")

def _e_base64_decode(text):
    """Decode Base64 into text."""
    import base64
    import binascii
    try:
        return base64.b64decode(_e_text(text), validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError) as exc:
        raise ValueError("Invalid Base64 text.") from exc

def _e_base64url_encode(text):
    """Encode text as URL-safe Base64 (no padding)."""
    import base64
    return base64.urlsafe_b64encode(_e_text(text).encode("utf-8")).decode("ascii").rstrip("=")

def _e_base64url_decode(text):
    """Decode URL-safe Base64 (padding optional)."""
    import base64
    import binascii
    raw = _e_text(text)
    try:
        return base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError) as exc:
        raise ValueError("Invalid URL-safe Base64 text.") from exc

def _e_hex_encode(text):
    """Encode text as hexadecimal."""
    return _e_text(text).encode("utf-8").hex()

def _e_hex_decode(text):
    """Decode hexadecimal into text."""
    try:
        return bytes.fromhex(_e_text(text)).decode("utf-8")
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValueError("Invalid hexadecimal text.") from exc

def _e_url_encode(text):
    """Percent-encode text for use in a URL."""
    import urllib.parse
    return urllib.parse.quote(_e_text(text), safe="")

def _e_url_decode(text):
    """Decode percent-encoded text."""
    import urllib.parse
    return urllib.parse.unquote(_e_text(text))

def _e_html_escape(text):
    """Escape & < > and quotes for HTML."""
    import html
    return html.escape(_e_text(text))

def _e_html_unescape(text):
    """Turn HTML entities back into characters."""
    import html
    return html.unescape(_e_text(text))

def _e_char_codes(text):
    """Unicode code points of every character."""
    return [ord(c) for c in _e_text(text)]

def _e_from_char_codes(codes):
    """Build text from Unicode code points."""
    try:
        return "".join(chr(int(c)) for c in codes)
    except (ValueError, OverflowError, TypeError) as exc:
        raise ValueError("Invalid Unicode code point.") from exc
]]]

public func base64_encode{text}
    return _e_base64_encode(text)
endfunc

public func base64_decode{text}
    return _e_base64_decode(text)
endfunc

public func base64url_encode{text}
    return _e_base64url_encode(text)
endfunc

public func base64url_decode{text}
    return _e_base64url_decode(text)
endfunc

public func hex_encode{text}
    return _e_hex_encode(text)
endfunc

public func hex_decode{text}
    return _e_hex_decode(text)
endfunc

public func url_encode{text}
    return _e_url_encode(text)
endfunc

public func url_decode{text}
    return _e_url_decode(text)
endfunc

public func html_escape{text}
    return _e_html_escape(text)
endfunc

public func html_unescape{text}
    return _e_html_unescape(text)
endfunc

public func char_codes{text}
    return _e_char_codes(text)
endfunc

public func from_char_codes{codes}
    return _e_from_char_codes(codes)
endfunc
