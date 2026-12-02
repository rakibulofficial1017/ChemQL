// colors — Colour conversion and contrast. Colours are hex text like #ff8800 or [r, g, b] lists (0-255). (ChemQL standard library)

[[[
_K2_NAMES = {"black": "#000000", "white": "#ffffff", "red": "#ff0000", "green": "#008000", "blue": "#0000ff",
             "yellow": "#ffff00", "cyan": "#00ffff", "magenta": "#ff00ff", "orange": "#ffa500", "purple": "#800080",
             "pink": "#ffc0cb", "brown": "#a52a2a", "gray": "#808080", "grey": "#808080", "navy": "#000080",
             "teal": "#008080", "lime": "#00ff00", "maroon": "#800000", "olive": "#808000", "silver": "#c0c0c0",
             "gold": "#ffd700", "indigo": "#4b0082", "violet": "#ee82ee", "coral": "#ff7f50", "salmon": "#fa8072"}

def _k2_rgb(color):
    import re
    if isinstance(color, str):
        label = color.strip().casefold()
        label = _K2_NAMES.get(label, label)
        match = re.fullmatch(r"#?([0-9a-f]{3}|[0-9a-f]{6})", label)
        if not match:
            raise ValueError("Invalid colour: " + color)
        digits = match.group(1)
        if len(digits) == 3:
            digits = "".join(ch * 2 for ch in digits)
        return [int(digits[i:i + 2], 16) for i in (0, 2, 4)]
    if isinstance(color, (list, tuple)) and len(color) == 3 and all(0 <= c <= 255 for c in color):
        return [int(round(c)) for c in color]
    raise ValueError("Colour must be hex text, a colour name, or [r, g, b] with values 0-255.")

def _k2_hex(rgb):
    return "#" + "".join("%02x" % max(0, min(255, int(round(c)))) for c in rgb)

def _k2_hex_to_rgb(color):
    """Convert hex text or a colour name to [r, g, b]."""
    return _k2_rgb(color)

def _k2_rgb_to_hex(rgb):
    """Convert [r, g, b] (0-255) to hex text."""
    return _k2_hex(_k2_rgb(rgb))

def _k2_rgb_to_hsl(color):
    """Convert a colour to [hue 0-360, saturation 0-100, lightness 0-100]."""
    import colorsys
    r, g, b = [c / 255 for c in _k2_rgb(color)]
    h, l, s = colorsys.rgb_to_hls(r, g, b)
    return [h * 360, s * 100, l * 100]

def _k2_hsl_to_rgb(hue, saturation, lightness):
    """Convert hue (0-360), saturation and lightness (0-100) to [r, g, b]."""
    import colorsys
    r, g, b = colorsys.hls_to_rgb((hue % 360) / 360, lightness / 100, saturation / 100)
    return [int(round(r * 255)), int(round(g * 255)), int(round(b * 255))]

def _k2_rgb_to_hsv(color):
    """Convert a colour to [hue 0-360, saturation 0-100, value 0-100]."""
    import colorsys
    r, g, b = [c / 255 for c in _k2_rgb(color)]
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    return [h * 360, s * 100, v * 100]

def _k2_blend(first_color, second_color, amount=0.5):
    """Mix two colours; amount 0 gives the first, 1 the second."""
    a, b = _k2_rgb(first_color), _k2_rgb(second_color)
    return _k2_hex([x + (y - x) * amount for x, y in zip(a, b)])

def _k2_lighten(color, amount):
    """Move a colour towards white by amount (0-1)."""
    return _k2_blend(color, "#ffffff", amount)

def _k2_darken(color, amount):
    """Move a colour towards black by amount (0-1)."""
    return _k2_blend(color, "#000000", amount)

def _k2_complement(color):
    """The colour with its hue rotated by 180 degrees."""
    h, s, l = _k2_rgb_to_hsl(color)
    return _k2_hex(_k2_hsl_to_rgb(h + 180, s, l))

def _k2_luminance(color):
    """Relative luminance (WCAG), 0 for black to 1 for white."""
    def channel(c):
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = [channel(c) for c in _k2_rgb(color)]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b

def _k2_contrast_ratio(first_color, second_color):
    """WCAG contrast ratio between two colours (1 to 21)."""
    la, lb = _k2_luminance(first_color), _k2_luminance(second_color)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)

def _k2_is_light(color):
    """True if black text would be more readable on this colour than white."""
    return _k2_contrast_ratio(color, "#000000") > _k2_contrast_ratio(color, "#ffffff")
]]]

public func hex_to_rgb{color}
    return _k2_hex_to_rgb(color)
endfunc

public func rgb_to_hex{rgb}
    return _k2_rgb_to_hex(rgb)
endfunc

public func rgb_to_hsl{color}
    return _k2_rgb_to_hsl(color)
endfunc

public func hsl_to_rgb{hue, saturation, lightness}
    return _k2_hsl_to_rgb(hue, saturation, lightness)
endfunc

public func rgb_to_hsv{color}
    return _k2_rgb_to_hsv(color)
endfunc

public func blend{first_color, second_color, amount=0.5}
    return _k2_blend(first_color, second_color, amount)
endfunc

public func lighten{color, amount}
    return _k2_lighten(color, amount)
endfunc

public func darken{color, amount}
    return _k2_darken(color, amount)
endfunc

public func complement{color}
    return _k2_complement(color)
endfunc

public func luminance{color}
    return _k2_luminance(color)
endfunc

public func contrast_ratio{first_color, second_color}
    return _k2_contrast_ratio(first_color, second_color)
endfunc

public func is_light{color}
    return _k2_is_light(color)
endfunc
