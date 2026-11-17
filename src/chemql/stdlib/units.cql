// units — Unit conversion between common scientific units. (ChemQL standard library)

[[[
_U_TABLE = {
    "length": {"m": 1.0, "km": 1e3, "cm": 1e-2, "mm": 1e-3, "um": 1e-6, "nm": 1e-9, "pm": 1e-12,
               "angstrom": 1e-10, "in": 0.0254, "ft": 0.3048, "yd": 0.9144, "mi": 1609.344},
    "mass": {"kg": 1.0, "g": 1e-3, "mg": 1e-6, "ug": 1e-9, "t": 1e3, "lb": 0.45359237, "oz": 0.028349523125,
             "amu": 1.66053906660e-27},
    "volume": {"l": 1.0, "ml": 1e-3, "ul": 1e-6, "m3": 1e3, "cm3": 1e-3, "gal": 3.785411784,
               "qt": 0.946352946, "pt": 0.473176473, "floz": 0.0295735295625},
    "pressure": {"pa": 1.0, "kpa": 1e3, "mpa": 1e6, "bar": 1e5, "mbar": 1e2, "atm": 101325.0,
                 "torr": 101325.0 / 760.0, "mmhg": 133.322387415, "psi": 6894.757293168},
    "energy": {"j": 1.0, "kj": 1e3, "mj": 1e6, "cal": 4.184, "kcal": 4184.0, "ev": 1.602176634e-19,
               "kwh": 3.6e6, "wh": 3600.0},
    "time": {"s": 1.0, "ms": 1e-3, "us": 1e-6, "min": 60.0, "h": 3600.0, "day": 86400.0, "week": 604800.0},
    "power": {"w": 1.0, "kw": 1e3, "mw": 1e6, "hp": 745.6998715822702},
    "force": {"n": 1.0, "kn": 1e3, "dyn": 1e-5, "lbf": 4.4482216152605},
}

_U_TEMPERATURE = ("c", "k", "f")

def _u_normalize(unit):
    if not isinstance(unit, str) or not unit.strip():
        raise ValueError("Unit must be a non-empty string.")
    return unit.strip().casefold().replace("°", "").replace("µ", "u").replace("μ", "u").replace(" ", "")

def _u_to_kelvin(value, unit):
    if unit == "c":
        return value + 273.15
    if unit == "f":
        return (value - 32) * 5 / 9 + 273.15
    return value

def _u_from_kelvin(value, unit):
    if unit == "c":
        return value - 273.15
    if unit == "f":
        return (value - 273.15) * 9 / 5 + 32
    return value

def _u_convert(value, source, target):
    """Convert a value between units, e.g. convert{1, "atm", "kPa"}."""
    a, b = _u_normalize(source), _u_normalize(target)
    if a in _U_TEMPERATURE and b in _U_TEMPERATURE:
        return _u_from_kelvin(_u_to_kelvin(value, a), b)
    for table in _U_TABLE.values():
        if a in table and b in table:
            return value * table[a] / table[b]
    known = sorted({name for table in _U_TABLE.values() for name in table} | set(_U_TEMPERATURE))
    if a not in known or b not in known:
        raise ValueError("Unknown unit. Known units: " + ", ".join(known))
    raise ValueError("Cannot convert " + str(source) + " to " + str(target) + ": different quantities.")

def _u_units():
    """List supported units grouped by quantity."""
    result = {name: list(table) for name, table in _U_TABLE.items()}
    result["temperature"] = list(_U_TEMPERATURE)
    return result

def _u_celsius_to_kelvin(value):
    """Convert degrees Celsius to kelvin."""
    return value + 273.15

def _u_kelvin_to_celsius(value):
    """Convert kelvin to degrees Celsius."""
    return value - 273.15

def _u_celsius_to_fahrenheit(value):
    """Convert degrees Celsius to degrees Fahrenheit."""
    return value * 9 / 5 + 32

def _u_fahrenheit_to_celsius(value):
    """Convert degrees Fahrenheit to degrees Celsius."""
    return (value - 32) * 5 / 9
]]]

public func convert{value, source, target}
    return _u_convert(value, source, target)
endfunc

public func units{}
    return _u_units()
endfunc

public func celsius_to_kelvin{value}
    return _u_celsius_to_kelvin(value)
endfunc

public func kelvin_to_celsius{value}
    return _u_kelvin_to_celsius(value)
endfunc

public func celsius_to_fahrenheit{value}
    return _u_celsius_to_fahrenheit(value)
endfunc

public func fahrenheit_to_celsius{value}
    return _u_fahrenheit_to_celsius(value)
endfunc
