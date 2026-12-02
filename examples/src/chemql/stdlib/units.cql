// units — Unit conversion between common scientific units. (ChemQL standard library)
//
// Built directly on ChemQL's own quantity system (the same one behind
// `5 mol`, `25 °C`, `1.5 atm` literals), so every unit, SI prefix and
// compound unit it understands (e.g. "kJ/mol", "mmol/L", "mT") works here
// too — this used to be a separate, hand-maintained table that only knew a
// fixed list of units and could not combine or prefix them freely.
//
// For backward compatibility, lowercase/casefolded spellings from the old
// table (e.g. "kpa", "mmhg", "ul") are still accepted as a fallback.

[[[
import re as _u_re
from functools import lru_cache as _u_lru_cache

# The handful of historical single-letter temperature spellings this package
# used before it had access to the real unit system (which spells these
# "degC", "degF" and "K" — "C", "F" and "c"/"f" alone mean other things
# there: Coulomb, Farad, and nothing at all).
_U_TEMPERATURE_ALIASES = {"c": "degC", "f": "degF", "k": "K"}

# A couple of other historical spellings that do not casefold-match their
# real-system equivalent directly (the real system is case-sensitive and
# prefers these particular spellings).
_U_LEGACY_ALIASES = {
    "in": "inch", "t": "tonne", "l": "L", "ul": "µL", "m3": "m^3", "cm3": "cm^3",
    "ohm": "ohm",
}

def _u_normalize_legacy(symbol):
    """The old table's normalization: casefold, strip °/spaces, µ/μ -> u."""
    return symbol.strip().casefold().replace("°", "").replace("µ", "u").replace("μ", "u").replace(" ", "")

@_u_lru_cache(maxsize=512)
def _u_legacy_lookup(normalized):
    """Map a casefolded legacy spelling to a real-system unit spelling, by
    casefold-matching it against every known real unit symbol and valid
    prefix+unit combination. Returns None if nothing matches."""
    if normalized in _U_TEMPERATURE_ALIASES:
        return _U_TEMPERATURE_ALIASES[normalized]
    if normalized in _U_LEGACY_ALIASES:
        return _U_LEGACY_ALIASES[normalized]
    for real_symbol in all_known_unit_symbols():
        if real_symbol.casefold().replace("µ", "u").replace("μ", "u") == normalized:
            return real_symbol
    return None

def _u_resolve(symbol):
    """The real-system spelling for `symbol`, trying it as-is first, then
    falling back to the legacy casefolded lookup. Raises UnitError (with a
    "did you mean" suggestion from the real system) if nothing matches."""
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError("Unit must be a non-empty string.")
    symbol = symbol.strip()
    try:
        Unit.parse(symbol)
        return symbol  # already a valid real-system spelling
    except UnitError:
        pass
    legacy = _u_legacy_lookup(_u_normalize_legacy(symbol))
    if legacy is not None:
        return legacy
    Unit.parse(symbol)  # re-raise the real UnitError, with its suggestion

def _u_convert(value, source, target):
    """Convert a value between units, e.g. convert{1, "atm", "kPa"}."""
    source_symbol = _u_resolve(source)
    target_symbol = _u_resolve(target)
    try:
        return Quantity(value, source_symbol).value_in(target_symbol)
    except UnitError as exc:
        raise ValueError(str(exc)) from exc

def _u_units():
    """List supported units grouped by quantity (SI prefixes such as k, m,
    u, n, p work on most of these in addition to what's listed)."""
    groups = {}
    for symbol in known_units():
        dims, _offset = _u_dims_and_offset(symbol)
        name = unit_dimension_name(dims)
        groups.setdefault(name, []).append(symbol)
    return {name: sorted(symbols) for name, symbols in groups.items()}

def _u_dims_and_offset(symbol):
    unit = Unit.parse(symbol)
    return unit.dims, unit.offset

def _u_celsius_to_kelvin(value):
    """Convert degrees Celsius to kelvin."""
    return Quantity(value, "degC").value_in("K")

def _u_kelvin_to_celsius(value):
    """Convert kelvin to degrees Celsius."""
    return Quantity(value, "K").value_in("degC")

def _u_celsius_to_fahrenheit(value):
    """Convert degrees Celsius to degrees Fahrenheit."""
    return Quantity(value, "degC").value_in("degF")

def _u_fahrenheit_to_celsius(value):
    """Convert degrees Fahrenheit to degrees Celsius."""
    return Quantity(value, "degF").value_in("degC")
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
