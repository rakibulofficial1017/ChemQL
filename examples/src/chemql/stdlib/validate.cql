// validate — Check whether text looks like an email, URL, IP address, UUID, date, CAS number, and more. (ChemQL standard library)

[[[
def _v_text(value):
    return isinstance(value, str)

def _v_is_email(text):
    """True for a plausible email address."""
    import re
    return _v_text(text) and len(text) <= 254 and re.fullmatch(
        r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}", text) is not None

def _v_is_url(text):
    """True for an http, https, or ftp URL with a host."""
    import urllib.parse
    if not _v_text(text) or " " in text:
        return False
    parts = urllib.parse.urlsplit(text)
    return parts.scheme in ("http", "https", "ftp") and bool(parts.netloc)

def _v_is_ipv4(text):
    """True for a dotted IPv4 address."""
    import ipaddress
    try:
        ipaddress.IPv4Address(text)
        return _v_text(text)
    except ValueError:
        return False

def _v_is_ipv6(text):
    """True for an IPv6 address."""
    import ipaddress
    try:
        ipaddress.IPv6Address(text)
        return _v_text(text)
    except ValueError:
        return False

def _v_is_uuid(text):
    """True for a UUID such as 123e4567-e89b-12d3-a456-426614174000."""
    import re
    return _v_text(text) and re.fullmatch(
        r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", text) is not None

def _v_is_hex_color(text):
    """True for #rgb or #rrggbb."""
    import re
    return _v_text(text) and re.fullmatch(r"#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})", text) is not None

def _v_is_integer_text(text):
    """True if text is a whole number such as -12."""
    import re
    return _v_text(text) and re.fullmatch(r"[-+]?\d+", text.strip()) is not None

def _v_is_float_text(text):
    """True if text can be read as a decimal number."""
    if not _v_text(text):
        return False
    try:
        float(text.strip())
        return True
    except ValueError:
        return False

def _v_is_iso_date(text):
    """True for a real calendar date written YYYY-MM-DD."""
    import datetime
    import re
    if not _v_text(text) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return False
    try:
        datetime.date.fromisoformat(text)
        return True
    except ValueError:
        return False

def _v_is_iso_datetime(text):
    """True for an ISO 8601 date and time such as 2026-10-24T11:57:14."""
    import datetime
    if not _v_text(text) or "T" not in text:
        return False
    try:
        datetime.datetime.fromisoformat(text)
        return True
    except ValueError:
        return False

def _v_is_json(text):
    """True if text is valid JSON."""
    import json
    if not _v_text(text):
        return False
    try:
        json.loads(text)
        return True
    except ValueError:
        return False

def _v_is_identifier(text):
    """True if text is a valid variable name."""
    return _v_text(text) and text.isidentifier()

def _v_is_ascii(text):
    """True if every character is plain ASCII."""
    return _v_text(text) and text.isascii()

def _v_luhn_valid(text):
    """True if a card or ID number passes the Luhn checksum."""
    digits = [int(c) for c in str(text) if c.isdigit()]
    if len(digits) < 2 or any(not (c.isdigit() or c in " -") for c in str(text)):
        return False
    total = 0
    for index, digit in enumerate(reversed(digits)):
        if index % 2 == 1:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return total % 10 == 0

def _v_is_isbn(text):
    """True for a valid ISBN-10 or ISBN-13."""
    cleaned = str(text).replace("-", "").replace(" ", "").upper()
    if len(cleaned) == 10 and cleaned[:9].isdigit() and (cleaned[9].isdigit() or cleaned[9] == "X"):
        total = sum((10 - i) * (10 if c == "X" else int(c)) for i, c in enumerate(cleaned))
        return total % 11 == 0
    if len(cleaned) == 13 and cleaned.isdigit():
        total = sum(int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(cleaned))
        return total % 10 == 0
    return False

def _v_is_cas_number(text):
    """True for a valid CAS Registry Number such as 7732-18-5 (water)."""
    import re
    if not _v_text(text) or not re.fullmatch(r"\d{2,7}-\d{2}-\d", text):
        return False
    body, check = text.replace("-", "")[:-1], int(text[-1])
    return sum((i + 1) * int(c) for i, c in enumerate(reversed(body))) % 10 == check

def _v_is_in_range(value, low, high):
    """True if low <= value <= high."""
    return low <= value <= high
]]]

public func is_email{text}
    return _v_is_email(text)
endfunc

public func is_url{text}
    return _v_is_url(text)
endfunc

public func is_ipv4{text}
    return _v_is_ipv4(text)
endfunc

public func is_ipv6{text}
    return _v_is_ipv6(text)
endfunc

public func is_uuid{text}
    return _v_is_uuid(text)
endfunc

public func is_hex_color{text}
    return _v_is_hex_color(text)
endfunc

public func is_integer_text{text}
    return _v_is_integer_text(text)
endfunc

public func is_float_text{text}
    return _v_is_float_text(text)
endfunc

public func is_iso_date{text}
    return _v_is_iso_date(text)
endfunc

public func is_iso_datetime{text}
    return _v_is_iso_datetime(text)
endfunc

public func is_json{text}
    return _v_is_json(text)
endfunc

public func is_identifier{text}
    return _v_is_identifier(text)
endfunc

public func is_ascii{text}
    return _v_is_ascii(text)
endfunc

public func luhn_valid{text}
    return _v_luhn_valid(text)
endfunc

public func is_isbn{text}
    return _v_is_isbn(text)
endfunc

public func is_cas_number{text}
    return _v_is_cas_number(text)
endfunc

public func is_in_range{value, low, high}
    return _v_is_in_range(value, low, high)
endfunc
