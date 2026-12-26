"""Physical quantities with units for ChemQL.

    5 mol            25 °C            1.5 atm            9.81 m/s^2
    R * T / P        to{q, "kPa"}     (2 mol) / (500 mL) gives 4000 mol/m^3 when converted

A quantity is a number with units.  Adding or comparing quantities of different
kinds raises UnitError; multiplying and dividing combine the units, and a result
whose units cancel completely becomes a plain number.
"""
from __future__ import annotations

import keyword
import math
import re
from functools import lru_cache

__all__ = ["Quantity", "Unit", "UnitError", "quantity", "parse_quantity", "rewrite_quantities",
           "known_units", "unit_dimension_name"]


class UnitError(ValueError):
    """Raised for unknown units or incompatible unit arithmetic."""


# Dimension vector order: length (m), mass (kg), time (s), current (A),
# temperature (K), amount (mol), luminous intensity (cd).
_DIM_SYMBOLS = ("m", "kg", "s", "A", "K", "mol", "cd")


def _dim(length=0, mass=0, time=0, current=0, temperature=0, amount=0, luminosity=0):
    return (length, mass, time, current, temperature, amount, luminosity)


_NONE = _dim()
_LENGTH, _MASS, _TIME, _CURRENT = _dim(length=1), _dim(mass=1), _dim(time=1), _dim(current=1)
_TEMPERATURE, _AMOUNT = _dim(temperature=1), _dim(amount=1)
_VOLUME = _dim(length=3)
_PRESSURE = _dim(length=-1, mass=1, time=-2)
_ENERGY = _dim(length=2, mass=1, time=-2)
_POWER = _dim(length=2, mass=1, time=-3)
_FORCE = _dim(length=1, mass=1, time=-2)
_FREQUENCY = _dim(time=-1)
_CHARGE = _dim(current=1, time=1)
_VOLTAGE = _dim(length=2, mass=1, time=-3, current=-1)
_RESISTANCE = _dim(length=2, mass=1, time=-3, current=-2)
_CONCENTRATION = _dim(length=-3, amount=1)
_LUMINOSITY = _dim(luminosity=1)
_ILLUMINANCE = _dim(luminosity=1, length=-2)
_CAPACITANCE = _dim(length=-2, mass=-1, time=4, current=2)
_CONDUCTANCE = _dim(length=-2, mass=-1, time=3, current=2)
_INDUCTANCE = _dim(length=2, mass=1, time=-2, current=-2)
_MAGNETIC_FLUX = _dim(length=2, mass=1, time=-2, current=-1)
_MAGNETIC_FLUX_DENSITY = _dim(mass=1, time=-2, current=-1)

# symbol -> (factor to SI base units, dimensions, offset)
# Absolute value in kelvin for offset units is (value + offset) * factor.
_UNITS = {
    # length
    "m": (1.0, _LENGTH, 0.0), "angstrom": (1e-10, _LENGTH, 0.0), "Å": (1e-10, _LENGTH, 0.0),
    "inch": (0.0254, _LENGTH, 0.0), "ft": (0.3048, _LENGTH, 0.0), "yd": (0.9144, _LENGTH, 0.0),
    "mi": (1609.344, _LENGTH, 0.0),
    # mass (kg is the SI base; g and the rest are derived from it)
    "kg": (1.0, _MASS, 0.0), "g": (1e-3, _MASS, 0.0), "lb": (0.45359237, _MASS, 0.0),
    "oz": (0.028349523125, _MASS, 0.0), "tonne": (1e3, _MASS, 0.0),
    "amu": (1.66053906660e-27, _MASS, 0.0), "Da": (1.66053906660e-27, _MASS, 0.0),
    # time
    "s": (1.0, _TIME, 0.0), "min": (60.0, _TIME, 0.0), "h": (3600.0, _TIME, 0.0), "hr": (3600.0, _TIME, 0.0),
    "day": (86400.0, _TIME, 0.0), "week": (604800.0, _TIME, 0.0),
    # amount, current, temperature
    "mol": (1.0, _AMOUNT, 0.0), "A": (1.0, _CURRENT, 0.0),
    "K": (1.0, _TEMPERATURE, 0.0),
    "°C": (1.0, _TEMPERATURE, 273.15), "degC": (1.0, _TEMPERATURE, 273.15),
    "°F": (5.0 / 9.0, _TEMPERATURE, 459.67), "degF": (5.0 / 9.0, _TEMPERATURE, 459.67),
    # volume
    "L": (1e-3, _VOLUME, 0.0), "l": (1e-3, _VOLUME, 0.0), "cc": (1e-6, _VOLUME, 0.0),
    "gal": (3.785411784e-3, _VOLUME, 0.0), "floz": (2.95735295625e-5, _VOLUME, 0.0),
    # pressure
    "Pa": (1.0, _PRESSURE, 0.0), "bar": (1e5, _PRESSURE, 0.0), "atm": (101325.0, _PRESSURE, 0.0),
    "torr": (101325.0 / 760.0, _PRESSURE, 0.0), "Torr": (101325.0 / 760.0, _PRESSURE, 0.0),
    "mmHg": (133.322387415, _PRESSURE, 0.0), "psi": (6894.757293168, _PRESSURE, 0.0),
    # energy, power, force
    "J": (1.0, _ENERGY, 0.0), "cal": (4.184, _ENERGY, 0.0), "eV": (1.602176634e-19, _ENERGY, 0.0),
    "kWh": (3.6e6, _ENERGY, 0.0), "Wh": (3600.0, _ENERGY, 0.0),
    "W": (1.0, _POWER, 0.0), "hp": (745.6998715822702, _POWER, 0.0),
    "N": (1.0, _FORCE, 0.0), "dyn": (1e-5, _FORCE, 0.0), "lbf": (4.4482216152605, _FORCE, 0.0),
    # electrical, frequency, concentration
    "Hz": (1.0, _FREQUENCY, 0.0), "C": (1.0, _CHARGE, 0.0), "V": (1.0, _VOLTAGE, 0.0),
    "ohm": (1.0, _RESISTANCE, 0.0), "Ω": (1.0, _RESISTANCE, 0.0),
    "M": (1000.0, _CONCENTRATION, 0.0),
    # more electrical/magnetic SI derived units
    "F": (1.0, _CAPACITANCE, 0.0), "S": (1.0, _CONDUCTANCE, 0.0), "H": (1.0, _INDUCTANCE, 0.0),
    "Wb": (1.0, _MAGNETIC_FLUX, 0.0), "T": (1.0, _MAGNETIC_FLUX_DENSITY, 0.0),
    # luminous intensity, flux and illuminance (the dimension vector had a
    # luminosity slot that no unit ever used)
    "cd": (1.0, _LUMINOSITY, 0.0), "lm": (1.0, _LUMINOSITY, 0.0), "lx": (1.0, _ILLUMINANCE, 0.0),
    # plane angle (dimensionless, like radians already are in SI)
    "rad": (1.0, _NONE, 0.0), "deg": (math.pi / 180.0, _NONE, 0.0), "°": (math.pi / 180.0, _NONE, 0.0),
    # dimensionless concentration ratios
    "ppm": (1e-6, _NONE, 0.0), "ppb": (1e-9, _NONE, 0.0),
}

_PREFIXES = {
    "y": 1e-24, "z": 1e-21, "a": 1e-18, "f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6,
    "m": 1e-3, "c": 1e-2, "d": 1e-1, "h": 1e2, "k": 1e3, "M": 1e6, "G": 1e9, "T": 1e12, "P": 1e15,
}
_PREFIXABLE = {"m", "g", "s", "mol", "L", "l", "Pa", "J", "W", "N", "V", "A", "Hz", "C", "M", "eV", "cal",
               "bar", "ohm", "Ω", "Wh", "K", "Da", "amu", "torr", "angstrom",
               "F", "S", "H", "T", "rad"}
_SUPERSCRIPTS = {"⁰": "0", "¹": "1", "²": "2", "³": "3", "⁴": "4", "⁵": "5", "⁶": "6", "⁷": "7", "⁸": "8",
                 "⁹": "9", "⁻": "-"}
_ATOM = re.compile(r"[A-Za-zµμΩÅ°][A-Za-zµμΩÅ°0-9]*")


@lru_cache(maxsize=1)
def all_known_unit_symbols():
    """Every bare unit symbol, plus every valid prefix+base combination
    (e.g. "mmol", "kPa", "µL"), for "did you mean" suggestions."""
    symbols = set(_UNITS)
    for prefix in _PREFIXES:
        for base in _PREFIXABLE:
            symbols.add(prefix + base)
    return sorted(symbols)


def _suggest_unit(symbol):
    """A short "did you mean ...?" clause for an unrecognized unit, or ""."""
    import difflib
    matches = difflib.get_close_matches(symbol, all_known_unit_symbols(), n=3, cutoff=0.6)
    if not matches:
        return ""
    return " Did you mean %s?" % " or ".join("`%s`" % m for m in matches)


@lru_cache(maxsize=4096)
def _lookup_atom(symbol):
    """Return (factor, dims, offset) for a unit symbol, or None."""
    if symbol in _UNITS:
        return _UNITS[symbol]
    if keyword.iskeyword(symbol):
        return None
    for size in (1, 2):
        prefix, base = symbol[:size], symbol[size:]
        if prefix in _PREFIXES and base in _PREFIXABLE and base in _UNITS:
            factor, dims, offset = _UNITS[base]
            if offset:
                return None
            return (factor * _PREFIXES[prefix], dims, 0.0)
    return None


def known_units():
    """Explicitly listed unit symbols (SI prefixes such as k, m, u, n work on most of them)."""
    return sorted(_UNITS)


def unit_dimension_name(dims):
    """A readable name for a dimension vector, e.g. 'pressure' or 'length^2'."""
    names = {_LENGTH: "length", _MASS: "mass", _TIME: "time", _CURRENT: "current", _TEMPERATURE: "temperature",
             _AMOUNT: "amount", _VOLUME: "volume", _PRESSURE: "pressure", _ENERGY: "energy", _POWER: "power",
             _FORCE: "force", _FREQUENCY: "frequency", _CHARGE: "charge", _VOLTAGE: "voltage",
             _RESISTANCE: "resistance", _CONCENTRATION: "concentration", _NONE: "dimensionless",
             _LUMINOSITY: "luminous intensity/flux", _ILLUMINANCE: "illuminance",
             _CAPACITANCE: "capacitance", _CONDUCTANCE: "conductance", _INDUCTANCE: "inductance",
             _MAGNETIC_FLUX: "magnetic flux", _MAGNETIC_FLUX_DENSITY: "magnetic flux density"}
    if dims in names:
        return names[dims]
    parts = []
    for symbol, power in zip(_DIM_SYMBOLS, dims):
        if power:
            parts.append(symbol if power == 1 else "%s^%s" % (symbol, _fmt_exp(power)))
    return "·".join(parts)


def _fmt_exp(value):
    return str(int(value)) if float(value).is_integer() else ("%g" % value)


def _merge(parts, extra, sign=1):
    """Combine (symbol, exponent) tuples, dropping symbols whose exponent reaches zero."""
    merged = dict(parts)
    for symbol, exponent in extra:
        merged[symbol] = merged.get(symbol, 0) + sign * exponent
    return tuple((s, e) for s, e in merged.items() if e != 0)


class Unit:
    """A unit expression such as mol/L, built from symbols and exponents."""

    __slots__ = ("parts", "factor", "dims", "offset")

    def __init__(self, parts):
        self.parts = tuple((s, e) for s, e in parts if e != 0)
        factor, dims = 1.0, [0] * 7
        offset = 0.0
        for symbol, exponent in self.parts:
            entry = _lookup_atom(symbol)
            if entry is None:
                raise UnitError("Unknown unit `%s`.%s" % (symbol, _suggest_unit(symbol)))
            atom_factor, atom_dims, atom_offset = entry
            factor *= atom_factor ** exponent
            for i, d in enumerate(atom_dims):
                dims[i] += d * exponent
            if atom_offset:
                if len(self.parts) != 1 or exponent != 1:
                    raise UnitError("Temperature units like %s cannot be combined with other units; "
                                    "convert to K first." % symbol)
                offset = atom_offset
        self.factor = factor
        self.dims = tuple(int(d) if float(d).is_integer() else d for d in dims)
        self.offset = offset

    @classmethod
    def parse(cls, text):
        text = str(text).strip()
        if not text:
            return cls(())
        reciprocal = re.match(r"1\s*/\s*(.+)$", text)
        if reciprocal:
            inner = cls.parse(reciprocal.group(1))
            return cls(tuple((symbol, -exponent) for symbol, exponent in inner.parts))
        result = _scan_unit(text, 0, lambda name: False, allow_trailing=False)
        if result is None or result[1] != len(text):
            for word in _ATOM.findall(text):
                if _lookup_atom(word) is None and not re.fullmatch(r"([A-Za-zµμΩÅ°]+)(\d+)", word):
                    raise UnitError("Unknown unit `%s`.%s" % (word, _suggest_unit(word)))
            raise UnitError("Cannot read unit `%s`." % text)
        return cls(result[0])

    def __str__(self):
        numerator = [(s, e) for s, e in self.parts if e > 0]
        denominator = [(s, -e) for s, e in self.parts if e < 0]

        def term(symbol, exponent):
            return symbol if exponent == 1 else "%s^%s" % (symbol, _fmt_exp(exponent))

        top = "*".join(term(s, e) for s, e in numerator) or ("1" if denominator else "")
        if not denominator:
            return top
        bottom = "*".join(term(s, e) for s, e in denominator)
        return top + "/" + (("(" + bottom + ")") if len(denominator) > 1 else bottom)

    def __repr__(self):
        return "Unit(%r)" % str(self)

    def __eq__(self, other):
        return isinstance(other, Unit) and dict(self.parts) == dict(other.parts)

    def __hash__(self):
        return hash(frozenset(self.parts))

    @property
    def dimensionless(self):
        return all(d == 0 for d in self.dims)


def _scan_unit(text, start, is_variable, allow_trailing=True):
    """Parse a unit expression starting at `start`.

    Returns (parts, end_position) or None.  Operators `*` and `/` continue the
    expression only when what follows is another unit (or a parenthesised unit
    expression), so `5 mol / 2` stays a division by 2.
    """
    parts = []
    position = start
    sign = 1
    first = True
    while True:
        term = _scan_term(text, position, is_variable, check_variables=not first)
        if term is None:
            if first:
                return None
            break
        term_parts, end = term
        parts.extend((s, e * sign) for s, e in term_parts)
        position = end
        first = False
        lookahead = position
        while lookahead < len(text) and text[lookahead] in " \t":
            lookahead += 1
        if lookahead < len(text) and text[lookahead] in "*/·":
            sign_next = -1 if text[lookahead] == "/" else 1
            probe = lookahead + 1
            while probe < len(text) and text[probe] in " \t":
                probe += 1
            if text.startswith("*", lookahead) and text.startswith("**", lookahead):
                break
            candidate = _scan_term(text, probe, is_variable, check_variables=True)
            if candidate is None:
                break
            sign = sign_next
            position = probe
            # the loop re-scans the term at `position`
            continue
        break
    return _combine(parts), position


def _combine(parts):
    merged = {}
    for symbol, exponent in parts:
        merged[symbol] = merged.get(symbol, 0) + exponent
    return tuple((s, e) for s, e in merged.items() if e != 0)


def _scan_term(text, position, is_variable, check_variables):
    if position >= len(text):
        return None
    if text[position] == "(":
        depth, i = 1, position + 1
        while i < len(text) and depth:
            depth += {"(": 1, ")": -1}.get(text[i], 0)
            i += 1
        if depth:
            return None
        inner = _scan_unit(text[position + 1:i - 1], 0, is_variable, allow_trailing=False)
        if inner is None or inner[1] != len(text[position + 1:i - 1].rstrip()):
            if inner is None or text[position + 1:i - 1][inner[1]:].strip():
                return None
        parts, end = inner[0], i
        exponent, end = _scan_exponent(text, end)
        return tuple((s, e * exponent) for s, e in parts), end
    match = _ATOM.match(text, position)
    if not match:
        return None
    word = match.group(0)
    if keyword.iskeyword(word):
        return None
    exponent_from_digits = 1
    symbol = word
    if _lookup_atom(symbol) is None:
        split = re.fullmatch(r"([A-Za-zµμΩÅ°]+)(\d+)", word)
        if split and _lookup_atom(split.group(1)) is not None:
            symbol, exponent_from_digits = split.group(1), int(split.group(2))
        else:
            return None
    if check_variables and is_variable(word):
        return None
    end = match.end()
    exponent, end = _scan_exponent(text, end)
    return ((symbol, exponent * exponent_from_digits),), end


def _scan_exponent(text, position):
    match = re.compile(r"\s*\^\s*(-?\d+(?:\.\d+)?)").match(text, position)
    if match:
        value = float(match.group(1))
        return (int(value) if value.is_integer() else value), match.end()
    i = position
    digits = ""
    while i < len(text) and text[i] in _SUPERSCRIPTS:
        digits += _SUPERSCRIPTS[text[i]]
        i += 1
    if digits:
        return int(digits), i
    return 1, position


# Named derived units that a product or quotient of units collapses into, so that
# 3 W * 4 s is 12 J (not 12 W*s) and 2 V * 3 A is 6 W.  Hz, M and the angle units
# are left out on purpose: 0.5 1/s is a rate constant, not a frequency, and mol/L is
# usually left as written.
_DERIVED_UNITS = (
    ("J", _ENERGY), ("W", _POWER), ("N", _FORCE), ("Pa", _PRESSURE), ("C", _CHARGE),
    ("V", _VOLTAGE), ("Ω", _RESISTANCE), ("F", _CAPACITANCE), ("S", _CONDUCTANCE),
    ("H", _INDUCTANCE), ("Wb", _MAGNETIC_FLUX), ("T", _MAGNETIC_FLUX_DENSITY), ("A", _CURRENT),
)
_DERIVED_BY_DIMENSION = {dims: symbol for symbol, dims in _DERIVED_UNITS}
# Engineering prefixes only: 5 N*cm stays as written rather than becoming 5 cJ.
_AUTO_PREFIXES = tuple((prefix, _PREFIXES[prefix]) for prefix in
                       ("y", "z", "a", "f", "p", "n", "µ", "m", "k", "M", "G", "T", "P"))


def _simplify_unit(value, unit):
    """Rewrite a compound unit as one named derived unit when the scale allows it.

    kg*m^2/s^2 -> J, W*s -> J, kW*s -> kJ, V*A -> W, J/s -> W, N/m^2 -> Pa.
    The value only changes when the scale factor is a clean power of ten that a prefix
    cannot express; anything else (W*h, bar*L, N*cm ...) is left exactly as it was.
    """
    if len(unit.parts) == 1 and unit.parts[0][1] == 1:
        return value, unit
    symbol = _DERIVED_BY_DIMENSION.get(unit.dims)
    if symbol is None or unit.offset:
        return value, unit
    if math.isclose(unit.factor, 1.0, rel_tol=1e-9):
        return value, Unit(((symbol, 1),))
    if symbol in _PREFIXABLE:
        for prefix, scale in _AUTO_PREFIXES:
            if math.isclose(unit.factor, scale, rel_tol=1e-9):
                return value, Unit(((prefix + symbol, 1),))
    return value, unit


@lru_cache(maxsize=2048)
def _parse_unit_cached(text):
    return Unit.parse(text)


class Quantity:
    """A number with units.  Create one with ``Quantity(5, "mol")`` or write ``5 mol`` in ChemQL."""

    __slots__ = ("value", "unit")
    __array_priority__ = 1000

    def __init__(self, value, unit):
        if isinstance(value, Quantity):
            raise TypeError("value must be a plain number.")
        self.value = float(value) if not isinstance(value, (int, float)) or isinstance(value, bool) else value
        self.unit = unit if isinstance(unit, Unit) else _parse_unit_cached(str(unit))

    # ----- conversion -----
    def si(self):
        """The value in SI base units (kelvin for temperatures)."""
        if self.unit.offset:
            return (self.value + self.unit.offset) * self.unit.factor
        return self.value * self.unit.factor

    def to(self, target):
        """Return this quantity expressed in another unit of the same kind."""
        unit = target if isinstance(target, Unit) else _parse_unit_cached(str(target))
        if unit.dims != self.unit.dims:
            raise UnitError("Cannot convert %s (%s) to %s (%s)." % (
                self.unit or "no unit", unit_dimension_name(self.unit.dims), unit or "no unit",
                unit_dimension_name(unit.dims)))
        if unit.dimensionless:
            return self.si()
        return Quantity(self.si() / unit.factor - unit.offset, unit)

    def value_in(self, target):
        """The plain number you get after converting to `target`."""
        converted = self.to(target)
        return converted.value if isinstance(converted, Quantity) else converted

    @property
    def dimension(self):
        return unit_dimension_name(self.unit.dims)

    def _absolute(self):
        """This quantity with offset temperature units replaced by kelvin."""
        if self.unit.offset:
            return Quantity(self.si(), "K")
        return self

    # ----- helpers -----
    def _coerce_same(self, other, verb):
        if isinstance(other, Quantity):
            if other.unit.dims != self.unit.dims:
                raise UnitError("Cannot %s %s (%s) and %s (%s)." % (
                    verb, self.unit, unit_dimension_name(self.unit.dims), other.unit,
                    unit_dimension_name(other.unit.dims)))
            if other.unit == self.unit:
                return other.value
            return other.value_in(self.unit)
        raise UnitError("Cannot %s a plain number and a quantity with units (%s); write %s %s." % (
            verb, self.unit, "5", "%s" % self.unit))

    # ----- arithmetic -----
    def __add__(self, other):
        if isinstance(other, UncertainValue):
            return other.__radd__(self)
        if isinstance(other, (int, float)) and not isinstance(other, bool) and other == 0:
            return self
        return Quantity(self.value + self._coerce_same(other, "add"), self.unit)

    __radd__ = __add__

    def __sub__(self, other):
        if isinstance(other, UncertainValue):
            return other.__rsub__(self)
        return Quantity(self.value - self._coerce_same(other, "subtract"), self.unit)

    def __rsub__(self, other):
        if isinstance(other, (int, float)) and not isinstance(other, bool) and other == 0:
            return -self
        raise UnitError("Cannot subtract a quantity from a plain number.")

    def __neg__(self):
        return Quantity(-self.value, self.unit)

    def __pos__(self):
        return self

    def __abs__(self):
        return Quantity(abs(self.value), self.unit)

    def _finish(self, value, parts):
        unit = Unit(parts)
        if unit.dimensionless:
            return value * unit.factor
        value, unit = _simplify_unit(value, unit)
        return Quantity(value, unit)

    def __mul__(self, other):
        if isinstance(other, UncertainValue):
            return other.__rmul__(self)
        if isinstance(other, Quantity):
            a, b = self._absolute(), other._absolute()
            return self._finish(a.value * b.value, _merge(a.unit.parts, b.unit.parts))
        if isinstance(other, (int, float)):
            return Quantity(self.value * other, self.unit)
        return NotImplemented

    def __rmul__(self, other):
        if isinstance(other, (int, float)):
            return Quantity(other * self.value, self.unit)
        return NotImplemented

    def __truediv__(self, other):
        if isinstance(other, UncertainValue):
            return other.__rtruediv__(self)
        if isinstance(other, Quantity):
            a, b = self._absolute(), other._absolute()
            if b.value == 0:
                raise ZeroDivisionError("division by a zero quantity")
            return self._finish(a.value / b.value, _merge(a.unit.parts, b.unit.parts, -1))
        if isinstance(other, (int, float)):
            return Quantity(self.value / other, self.unit)
        return NotImplemented

    def __rtruediv__(self, other):
        if isinstance(other, (int, float)):
            a = self._absolute()
            return self._finish(other / a.value, tuple((s, -e) for s, e in a.unit.parts))
        return NotImplemented

    def __pow__(self, exponent):
        if isinstance(exponent, Quantity) or isinstance(exponent, bool) or not isinstance(exponent, (int, float)):
            raise UnitError("The exponent of a quantity must be a plain number.")
        a = self._absolute()
        return self._finish(a.value ** exponent, tuple((s, e * exponent) for s, e in a.unit.parts))

    def __floordiv__(self, other):
        raise UnitError("Floor division of quantities is not supported; divide and round instead.")

    def __mod__(self, other):
        raise UnitError("The % operator is not supported for quantities.")

    # ----- comparison -----
    def _compare_value(self, other):
        if isinstance(other, Quantity):
            if other.unit.dims != self.unit.dims:
                raise UnitError("Cannot compare %s (%s) with %s (%s)." % (
                    self.unit, unit_dimension_name(self.unit.dims), other.unit, unit_dimension_name(other.unit.dims)))
            return self.si(), other.si()
        if isinstance(other, (int, float)) and not isinstance(other, bool) and other == 0:
            return self.value, 0
        raise UnitError("Cannot compare a quantity (%s) with a plain number; compare quantities with units." % self.unit)

    def __eq__(self, other):
        if isinstance(other, Quantity):
            if other.unit.dims != self.unit.dims:
                return False
            a, b = self.si(), other.si()
            return math.isclose(a, b, rel_tol=1e-12, abs_tol=0.0) or a == b
        if isinstance(other, (int, float)) and not isinstance(other, bool) and other == 0:
            return self.value == 0
        return False

    def __ne__(self, other):
        return not self.__eq__(other)

    def __lt__(self, other):
        a, b = self._compare_value(other)
        return a < b

    def __le__(self, other):
        a, b = self._compare_value(other)
        return a <= b or self.__eq__(other)

    def __gt__(self, other):
        a, b = self._compare_value(other)
        return a > b

    def __ge__(self, other):
        a, b = self._compare_value(other)
        return a >= b or self.__eq__(other)

    def __hash__(self):
        return hash((round(self.si(), 12), self.unit.dims))

    def __bool__(self):
        return bool(self.value)

    # ----- conversion to plain numbers -----
    def __float__(self):
        if self.unit.dimensionless:
            return float(self.si())
        raise UnitError("Cannot treat %s as a plain number; use to{q, \"unit\"} or magnitude{q, \"unit\"}." % self)

    def __int__(self):
        return int(float(self))

    def __round__(self, digits=None):
        return Quantity(round(self.value, digits) if digits is not None else round(self.value), self.unit)

    # ----- text -----
    def __format__(self, spec):
        number = format(self.value, spec) if spec else _fmt_number(self.value)
        return "%s %s" % (number, self.unit)

    def __str__(self):
        return self.__format__("")

    def __repr__(self):
        return str(self)

    def __reduce__(self):
        return (Quantity, (self.value, str(self.unit)))


class UncertainValue:
    """A value with an independent standard uncertainty."""

    __slots__ = ("nominal", "_uncertainty")
    __array_priority__ = 1001

    def __init__(self, nominal, uncertainty):
        if isinstance(nominal, Quantity):
            if isinstance(uncertainty, Quantity):
                if uncertainty.unit.dims != nominal.unit.dims:
                    raise UnitError("A value and its uncertainty must have compatible units.")
                sigma_si = abs(uncertainty.value * uncertainty.unit.factor)
            else:
                sigma_si = abs(float(uncertainty) * nominal.unit.factor)
            self._uncertainty = sigma_si / nominal.unit.factor
        else:
            if isinstance(uncertainty, Quantity):
                if not uncertainty.unit.dimensionless:
                    raise UnitError("A plain value cannot have an uncertainty with units.")
                sigma_si = abs(uncertainty.si())
            else:
                sigma_si = abs(float(uncertainty))
            self._uncertainty = sigma_si
        self.nominal = nominal

    @property
    def value(self):
        return self.nominal

    @property
    def uncertainty(self):
        if isinstance(self.nominal, Quantity):
            return Quantity(self._uncertainty, self.nominal.unit)
        return self._uncertainty

    @property
    def sigma(self):
        return self.uncertainty

    def _nominal_si(self):
        return self.nominal.si() if isinstance(self.nominal, Quantity) else float(self.nominal)

    def _uncertainty_si(self):
        if isinstance(self.nominal, Quantity):
            return self._uncertainty * self.nominal.unit.factor
        return self._uncertainty

    @staticmethod
    def _as_uncertain(value):
        return value if isinstance(value, UncertainValue) else UncertainValue(value, 0)

    @staticmethod
    def _from_si(nominal, uncertainty_si):
        if isinstance(nominal, Quantity):
            return UncertainValue(
                nominal,
                Quantity(uncertainty_si / nominal.unit.factor, nominal.unit),
            )
        return UncertainValue(nominal, uncertainty_si)

    def __add__(self, other):
        other = self._as_uncertain(other)
        nominal = self.nominal + other.nominal
        uncertainty = math.hypot(self._uncertainty_si(), other._uncertainty_si())
        return self._from_si(nominal, uncertainty)

    __radd__ = __add__

    def __sub__(self, other):
        other = self._as_uncertain(other)
        nominal = self.nominal - other.nominal
        uncertainty = math.hypot(self._uncertainty_si(), other._uncertainty_si())
        return self._from_si(nominal, uncertainty)

    def __rsub__(self, other):
        other = self._as_uncertain(other)
        return other.__sub__(self)

    def __mul__(self, other):
        other = self._as_uncertain(other)
        nominal = self.nominal * other.nominal
        x, y = self._nominal_si(), other._nominal_si()
        sx, sy = self._uncertainty_si(), other._uncertainty_si()
        uncertainty = math.hypot(y * sx, x * sy)
        return self._from_si(nominal, uncertainty)

    __rmul__ = __mul__

    def __truediv__(self, other):
        other = self._as_uncertain(other)
        x, y = self._nominal_si(), other._nominal_si()
        if y == 0:
            raise ZeroDivisionError("division by a zero uncertain value")
        nominal = self.nominal / other.nominal
        sx, sy = self._uncertainty_si(), other._uncertainty_si()
        uncertainty = math.hypot(sx / y, x * sy / (y * y))
        return self._from_si(nominal, uncertainty)

    def __rtruediv__(self, other):
        return self._as_uncertain(other).__truediv__(self)

    def __pow__(self, exponent):
        if isinstance(exponent, Quantity) or isinstance(exponent, bool) or not isinstance(exponent, (int, float)):
            raise UnitError("The exponent of an uncertain value must be a plain number.")
        x = self._nominal_si()
        nominal = self.nominal ** exponent
        uncertainty = abs(exponent * (x ** (exponent - 1))) * self._uncertainty_si()
        return self._from_si(nominal, uncertainty)

    def __neg__(self):
        return self._from_si(-self.nominal, self._uncertainty_si())

    def __float__(self):
        return float(self.nominal)

    def __str__(self):
        if isinstance(self.nominal, Quantity):
            return "%s ± %s %s" % (
                _fmt_number(self.nominal.value),
                _fmt_number(self._uncertainty),
                self.nominal.unit,
            )
        return "%s ± %s" % (_fmt_number(self.nominal), _fmt_number(self._uncertainty))

    def __repr__(self):
        return str(self)


def _fmt_number(value):
    if isinstance(value, int):
        return str(value)
    if hasattr(value, "shape") and hasattr(value, "dtype"):
        return str(value)
    text = format(value, ".12g")
    return text


def quantity(value, unit=None):
    """Make a quantity from a number and a unit, or from text like "5 mol/L".

    Returns a plain number when the unit is empty or dimensionless.
    """
    if unit is None:
        if isinstance(value, Quantity):
            return value
        if isinstance(value, str):
            return parse_quantity(value)
        raise TypeError("quantity{value, unit} needs a unit, or one text argument such as \"5 mol\".")
    if isinstance(value, Quantity):
        return value.to(unit)
    parsed = _parse_unit_cached(str(unit))
    if parsed.dimensionless:
        return value * parsed.factor
    return Quantity(value, parsed)


def parse_quantity(text):
    """Read text such as "5 mol/L" or "25 °C" into a quantity."""
    text = str(text).strip()
    match = re.match(r"([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*(.*)$", text)
    if not match:
        raise UnitError("Cannot read quantity `%s`; write a number and a unit, e.g. 5 mol." % text)
    number = float(match.group(1))
    if number.is_integer() and re.fullmatch(r"[-+]?\d+", match.group(1)):
        number = int(match.group(1))
    return quantity(number, match.group(2))


_NUMBER_TEXT = r"(?:\d+\.?\d*(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?)"
_NUMBER = re.compile(r"(?<![\w.])" + _NUMBER_TEXT)


def rewrite_quantities(code, is_variable=None, constructor="__chemql_q"):
    """Rewrite ``5 mol`` into ``__chemql_q(5, "mol")`` outside of string literals.

    `is_variable(name)` tells the rewriter which names are user variables, so
    ``2 mol / V`` keeps V as a variable when V has been assigned.
    """
    if is_variable is None:
        is_variable = lambda name: False
    out = []
    i = 0
    quote = None
    escaped = False
    n = len(code)
    while i < n:
        ch = code[i]
        if quote is not None:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            out.append(ch)
            i += 1
            continue
        if code.startswith("{{", i):
            close = code.find("}}", i + 2)
            close = n - 2 if close < 0 else close
            out.append(code[i:close + 2])
            i = close + 2
            continue
        if ch == "(":
            grouped_uncertainty = re.match(
                r"\(\s*(" + _NUMBER_TEXT + r")\s*(?:±|\+/-)\s*("
                + _NUMBER_TEXT + r")\s*\)",
                code[i:],
            )
            if grouped_uncertainty:
                unit_start = i + grouped_uncertainty.end()
                while unit_start < n and code[unit_start] in " \t":
                    unit_start += 1
                if unit_start < n and (
                    code[unit_start].isalpha() or code[unit_start] in "°µμΩÅ"
                ):
                    result = _scan_unit(code, unit_start, is_variable)
                    if result is not None and result[0]:
                        parts, unit_end = result
                        unit_text = re.sub(
                            r"\s*([*/])\s*", r"\1",
                            code[unit_start:unit_end].strip(),
                        )
                        value, uncertainty = grouped_uncertainty.groups()
                        out.append(
                            "__chemql_uncertain(%s(%s, %r), %s(%s, %r))"
                            % (
                                constructor, value, unit_text,
                                constructor, uncertainty, unit_text,
                            )
                        )
                        i = unit_end
                        continue
        if ch.isdigit() or ch == ".":
            match = _NUMBER.match(code, i)
            if match and (i == 0 or not (code[i - 1].isalnum() or code[i - 1] in "_.")):
                number_end = match.end()
                uncertainty_match = re.match(
                    r"\s*(?:±|\+/-)\s*(" + _NUMBER_TEXT + r")",
                    code[number_end:],
                )
                if uncertainty_match:
                    uncertainty_end = number_end + uncertainty_match.end()
                    unit_start = uncertainty_end
                    while unit_start < n and code[unit_start] in " \t":
                        unit_start += 1
                    parts = ()
                    unit_end = unit_start
                    if unit_start < n and (code[unit_start].isalpha() or code[unit_start] in "°µμΩÅ"):
                        result = _scan_unit(code, unit_start, is_variable)
                        if result is not None:
                            parts, unit_end = result
                    if parts:
                        unit_text = re.sub(r"\s*([*/])\s*", r"\1", code[unit_start:unit_end].strip())
                        out.append(
                            "__chemql_uncertain(%s(%s, %r), %s(%s, %r))"
                            % (
                                constructor, match.group(0), unit_text,
                                constructor, uncertainty_match.group(1), unit_text,
                            )
                        )
                        i = unit_end
                        continue
                    out.append(
                        "__chemql_uncertain(%s, %s)"
                        % (match.group(0), uncertainty_match.group(1))
                    )
                    i = uncertainty_end
                    continue
                j = number_end
                while j < n and code[j] in " \t":
                    j += 1
                spaced = j > number_end
                if j < n and (code[j].isalpha() or code[j] in "°µμΩÅ") and (
                        spaced or (j < n and code[j] in "°µμΩÅ") or _unspaced_ok(code, j)):
                    result = _scan_unit(code, j, is_variable)
                    word = _ATOM.match(code, j)
                    imaginary = word and word.group(0) in ("j", "J") and not spaced
                    if result is not None and not imaginary:
                        parts, end = result
                        unit_text = re.sub(r"\s*([*/])\s*", r"\1", code[j:end].strip())
                        out.append("%s(%s, %r)" % (constructor, match.group(0), unit_text))
                        i = end
                        continue
        out.append(ch)
        i += 1
    return "".join(out)


def _unspaced_ok(code, position):
    """Allow 5mol / 1.5atm (no space) when the unit text has at least two letters."""
    match = _ATOM.match(code, position)
    return bool(match) and len(match.group(0)) >= 2 and not re.fullmatch(r"[eE]\d*", match.group(0))
