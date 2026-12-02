// timing — Clocks, sleeping, and human-readable durations. (ChemQL standard library)

[[[
def _tm_now_seconds():
    """Seconds since the Unix epoch (wall clock)."""
    import time
    return time.time()

def _tm_monotonic():
    """A clock that never goes backwards, for measuring intervals."""
    import time
    return time.monotonic()

def _tm_perf_counter():
    """High-resolution timer for measuring short intervals."""
    import time
    return time.perf_counter()

def _tm_sleep(seconds):
    """Pause for a number of seconds (at most 3600)."""
    import time
    if seconds < 0 or seconds > 3600:
        raise ValueError("seconds must be between 0 and 3600.")
    time.sleep(seconds)
    return None

def _tm_format_duration(seconds):
    """Write seconds as text such as 1h 02m 05s."""
    negative = seconds < 0
    total = abs(seconds)
    if total < 60:
        result = ("%.3f" % total).rstrip("0").rstrip(".") + "s"
    else:
        whole = int(round(total))
        days, rest = divmod(whole, 86400)
        hours, rest = divmod(rest, 3600)
        minutes, secs = divmod(rest, 60)
        parts = []
        if days:
            parts.append(str(days) + "d")
        if days or hours:
            parts.append(str(hours) + "h" if not days else "%02dh" % hours)
        parts.append(("%02dm" % minutes) if parts else (str(minutes) + "m"))
        parts.append("%02ds" % secs)
        result = " ".join(parts)
    return "-" + result if negative else result

def _tm_parse_duration(text):
    """Read text such as 1h30m, 90s or 2d into seconds."""
    import re
    if not isinstance(text, str) or not text.strip():
        raise ValueError("text must be a non-empty duration such as 1h30m.")
    compact = text.strip().casefold().replace(" ", "")
    if not re.fullmatch(r"(?:\d+(?:\.\d+)?[dhms])+", compact):
        raise ValueError("Invalid duration. Use d, h, m, s, e.g. 1h30m.")
    factors = {"d": 86400, "h": 3600, "m": 60, "s": 1}
    return sum(float(number) * factors[unit] for number, unit in re.findall(r"(\d+(?:\.\d+)?)([dhms])", compact))
]]]

public func now_seconds{}
    return _tm_now_seconds()
endfunc

public func monotonic{}
    return _tm_monotonic()
endfunc

public func perf_counter{}
    return _tm_perf_counter()
endfunc

public func sleep{seconds}
    return _tm_sleep(seconds)
endfunc

public func format_duration{seconds}
    return _tm_format_duration(seconds)
endfunc

public func parse_duration{text}
    return _tm_parse_duration(text)
endfunc
