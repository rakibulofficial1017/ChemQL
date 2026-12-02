// fmt — Number and table formatting, significant figures, and number words. (ChemQL standard library)

[[[
def _fm_thousands(number, decimals=0):
    """Group digits with commas, e.g. 1,234,567.89."""
    return format(number, "," + "." + str(int(decimals)) + "f")

def _fm_fixed(number, decimals=2):
    """Fixed number of decimal places."""
    return format(number, "." + str(int(decimals)) + "f")

def _fm_scientific(number, digits=3):
    """Scientific notation with the given number of significant digits."""
    if int(digits) < 1:
        raise ValueError("digits must be at least 1.")
    return format(number, "." + str(int(digits) - 1) + "e")

def _fm_percent(fraction, decimals=1):
    """A fraction written as a percentage: 0.256 gives 25.6%."""
    return format(fraction * 100, "." + str(int(decimals)) + "f") + "%"

def _fm_ordinal(number):
    """1st, 2nd, 3rd, 4th, ..."""
    n = int(number)
    suffix = "th" if 10 <= abs(n) % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(abs(n) % 10, "th")
    return str(n) + suffix

def _fm_human_bytes(count, decimals=1):
    """Sizes such as 1.5 MB (powers of 1000)."""
    value = float(count)
    for unit in ("B", "kB", "MB", "GB", "TB", "PB"):
        if abs(value) < 1000 or unit == "PB":
            return (str(int(value)) if unit == "B" else format(value, "." + str(int(decimals)) + "f")) + " " + unit
        value /= 1000.0

def _fm_si_format(number, unit="", digits=3):
    """Write with an SI prefix, e.g. 0.0000123 gives 12.3 u."""
    import math
    prefixes = {-12: "p", -9: "n", -6: "u", -3: "m", 0: "", 3: "k", 6: "M", 9: "G", 12: "T"}
    if number == 0:
        return ("0 " + unit).strip()
    exponent = max(-12, min(12, int(math.floor(math.log10(abs(number)) / 3) * 3)))
    scaled = number / 10 ** exponent
    rendered = ("%." + str(int(digits)) + "g") % scaled
    return (rendered + " " + prefixes[exponent] + unit).strip()

def _fm_sig_figs(number, figures):
    """Round a number to a number of significant figures."""
    import math
    if int(figures) != figures or figures < 1:
        raise ValueError("figures must be a positive integer.")
    if number == 0:
        return 0.0
    return round(number, int(figures) - 1 - int(math.floor(math.log10(abs(number)))))

def _fm_sig_figs_text(number, figures):
    """Round to significant figures as text, keeping trailing zeros (e.g. 2.50)."""
    import math
    from decimal import Decimal
    if int(figures) != figures or figures < 1:
        raise ValueError("figures must be a positive integer.")
    figures = int(figures)
    if number == 0:
        return "0" + ("." + "0" * (figures - 1) if figures > 1 else "")
    exponent = int(math.floor(math.log10(abs(number))))
    rounded = round(number, figures - 1 - exponent)
    exponent = int(math.floor(math.log10(abs(rounded)))) if rounded else exponent
    decimals = max(figures - 1 - exponent, 0)
    return format(Decimal(repr(rounded)), "." + str(decimals) + "f")

def _fm_count_sig_figs(text):
    """Count significant figures in text such as 0.00120 (3); trailing zeros of whole numbers do not count."""
    import re
    cleaned = str(text).strip().lower().lstrip("+-")
    if not re.fullmatch(r"(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?", cleaned):
        raise ValueError("Not a number: " + str(text))
    mantissa = cleaned.split("e")[0]
    if "." in mantissa:
        digits = mantissa.replace(".", "").lstrip("0")
        return len(digits) if digits else 1
    stripped = mantissa.strip("0")
    return len(stripped) if stripped else 1

def _fm_plural(count, singular, plural_form=None):
    """Pick singular or plural: 1 mole, 2 moles."""
    return singular if count == 1 else (plural_form if plural_form is not None else singular + "s")

def _fm_bar(value, maximum, width=20):
    """A text progress bar such as [#####-----] 50%."""
    if maximum <= 0 or int(width) < 1:
        raise ValueError("maximum and width must be positive.")
    fraction = max(0.0, min(1.0, value / maximum))
    filled = int(round(fraction * int(width)))
    return "[" + "#" * filled + "-" * (int(width) - filled) + "] " + str(int(round(fraction * 100))) + "%"

def _fm_to_words(number):
    """An integer in English words: 1234 gives one thousand two hundred thirty-four."""
    n = int(number)
    if n != number:
        raise ValueError("number must be an integer.")
    if abs(n) >= 10 ** 15:
        raise ValueError("number is too large.")
    ones = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
            "sixteen seventeen eighteen nineteen").split()
    tens = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()

    def below_thousand(k):
        parts = []
        if k >= 100:
            parts.append(ones[k // 100] + " hundred")
            k %= 100
        if k >= 20:
            parts.append(tens[k // 10] + ("-" + ones[k % 10] if k % 10 else ""))
        elif k > 0 or not parts:
            parts.append(ones[k])
        return " ".join(parts)

    if n == 0:
        return "zero"
    sign, n = ("minus " if n < 0 else ""), abs(n)
    scales = ["", " thousand", " million", " billion", " trillion"]
    chunks, i = [], 0
    while n:
        n, rest = divmod(n, 1000)
        if rest:
            chunks.append(below_thousand(rest) + scales[i])
        i += 1
    return sign + " ".join(reversed(chunks))

def _fm_table(rows, headers=None):
    """Draw a text table from a list of rows (lists), with optional headers."""
    grid = [[str(cell) for cell in row] for row in rows]
    if headers is not None:
        grid = [[str(h) for h in headers]] + grid
    if not grid:
        return ""
    width = max(len(row) for row in grid)
    grid = [row + [""] * (width - len(row)) for row in grid]
    sizes = [max(len(row[i]) for row in grid) for i in range(width)]
    rule = "+" + "+".join("-" * (s + 2) for s in sizes) + "+"
    lines = [rule]
    for index, row in enumerate(grid):
        lines.append("| " + " | ".join(cell.ljust(sizes[i]) for i, cell in enumerate(row)) + " |")
        if index == 0 and headers is not None:
            lines.append(rule)
    lines.append(rule)
    return "\n".join(lines)
]]]

public func thousands{number, decimals=0}
    return _fm_thousands(number, decimals)
endfunc

public func fixed{number, decimals=2}
    return _fm_fixed(number, decimals)
endfunc

public func scientific{number, digits=3}
    return _fm_scientific(number, digits)
endfunc

public func percent{fraction, decimals=1}
    return _fm_percent(fraction, decimals)
endfunc

public func ordinal{number}
    return _fm_ordinal(number)
endfunc

public func human_bytes{count, decimals=1}
    return _fm_human_bytes(count, decimals)
endfunc

public func si_format{number, unit='', digits=3}
    return _fm_si_format(number, unit, digits)
endfunc

public func sig_figs{number, figures}
    return _fm_sig_figs(number, figures)
endfunc

public func sig_figs_text{number, figures}
    return _fm_sig_figs_text(number, figures)
endfunc

public func count_sig_figs{text}
    return _fm_count_sig_figs(text)
endfunc

public func plural{count, singular, plural_form?}
    return _fm_plural(count, singular, plural_form)
endfunc

public func bar{value, maximum, width=20}
    return _fm_bar(value, maximum, width)
endfunc

public func to_words{number}
    return _fm_to_words(number)
endfunc

public func table{rows, headers?}
    return _fm_table(rows, headers)
endfunc
