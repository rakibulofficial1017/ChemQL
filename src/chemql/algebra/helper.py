from decimal import Decimal, ROUND_DOWN, getcontext, localcontext
import cmath
import math
import sys

# High precision values have thousands of digits; lift Python's str<->int cap.
if hasattr(sys, "set_int_max_str_digits"):
    sys.set_int_max_str_digits(0)

# ---------------------------------------------------------------------------
# Global settings: precision of inexact results and the display mode
# ---------------------------------------------------------------------------

PRECISION = 50
MODE = "default"
MODES = ("default", "standard", "decimal")
MIN_PRECISION, MAX_PRECISION = 15, 5000

_RECOGNISE_CACHE: dict = {}
_KNOWN_CACHE: dict = {}

# Add this global registry in helper.py
FUNCTIONS: dict[str, tuple[list[str], "Expression"]] = {}


def _substitute_variables(expression, env: dict) -> "Expression":
    """Substitute expression values for variables, including inside atoms and |...|."""
    if isinstance(expression, Quotient):
        return divide(_substitute_variables(expression.numerator, env),
                      _substitute_variables(expression.denominator, env))
    result = Expression([])
    for term in expression.terms:
        expanded = Expression([Term(term.coefficient, {})])
        for name, exponent in term.variables.items():
            exp_const = exponent if isinstance(exponent, Constant) else Constant(exponent)
            if name in env:
                factor = env[name] ** exp_const
            elif name in _ATOMS and any(_atom_depends_on(name, key) for key in env):
                factor = rebuild_atom(name, lambda part: _substitute_variables(part, env)) ** exp_const
            elif name in _ABS_ARGUMENTS and any(_depends_on(_ABS_ARGUMENTS[name], key) for key in env):
                factor = absolute_value(_substitute_variables(_ABS_ARGUMENTS[name], env)) ** exp_const
            else:
                factor = Expression([Term(Constant("1"), {name: exponent})])
            expanded = expanded * factor
        result = result + expanded
    return result


def get_precision() -> int:
    return PRECISION


def set_precision(digits: int) -> int:
    """Number of significant digits used for inexact results (roots, powers, sin/cos/tan...)."""
    global PRECISION
    if isinstance(digits, bool) or not isinstance(digits, int):
        raise ValueError("precision must be a whole number")
    if not MIN_PRECISION <= digits <= MAX_PRECISION:
        raise ValueError(
            f"precision must be between {MIN_PRECISION} and {MAX_PRECISION}"
        )
    PRECISION = digits
    _RECOGNISE_CACHE.clear()
    return PRECISION


def get_mode() -> str:
    return MODE


def set_mode(mode: str) -> str:
    """default: shorter of fraction/decimal; standard: fractions (and known
    constants such as sqrt(2) or pi); decimal: always decimals."""
    global MODE
    normalised = str(mode).strip().lower()
    if normalised not in MODES:
        raise ValueError("mode must be one of: " + ", ".join(MODES))
    MODE = normalised
    return MODE


# Above this many digits, big-number work uses Python's native integers.
_FAST_DIGITS = 60


class Constant:
    """An exact rational number backed by arbitrary-precision digit strings.

    No Python int, float, Decimal, or fractions.Fraction is used for the
    core rational arithmetic. Decimal is used only for explicitly inexact
    fractional powers and conversion to float for numerical evaluation.
    """

    def __init__(self, numerator: str | int, denominator: str | int = "1"):
        n = str(numerator).strip()
        d = str(denominator).strip()
        if "/" in n and d == "1":
            parts = n.split("/")
            if len(parts) != 2:
                raise ValueError("invalid rational constant")
            n, d = parts
        if not n or not d:
            raise ValueError("numerator and denominator cannot be empty")
        sign = "negative" if n.startswith("-") else "positive"
        n = n.lstrip("+-")
        if not n.isdigit() or not d.isdigit():
            # Preserve the convenient decimal-string constructor.
            if d != "1" or n.count(".") != 1:
                raise ValueError("constants must be integers, decimals, or fractions")
            whole, fractional = n.split(".")
            whole = whole or "0"
            if not whole.isdigit() or (fractional and not fractional.isdigit()):
                raise ValueError("invalid decimal constant")
            n = (whole + fractional).lstrip("0") or "0"
            d = "1" + "0" * len(fractional)
        n = n.lstrip("0") or "0"
        d = d.lstrip("0") or "0"
        if d == "0":
            raise ZeroDivisionError("constant denominator cannot be zero")
        if n == "0":
            sign = "positive"
            d = "1"
        else:
            common = self._gcd(n, d)
            n, _ = self._divide_digits(n, common)
            d, _ = self._divide_digits(d, common)
        self.sign = sign
        self.numerator = ("-" if sign == "negative" else "") + n
        self.denominator = d

    @staticmethod
    def _add_digits(a: str, b: str) -> str:
        width = max(len(a), len(b))
        a, b = a.zfill(width), b.zfill(width)
        out, carry = [], 0
        for x, y in zip(reversed(a), reversed(b)):
            total = int(x) + int(y) + carry
            out.append(str(total % 10)); carry = total // 10
        if carry: out.append(str(carry))
        return "".join(reversed(out)).lstrip("0") or "0"

    @staticmethod
    def _subtract_digits(a: str, b: str) -> str:
        width = max(len(a), len(b))
        a, b = a.zfill(width), b.zfill(width)
        out, borrow = [], 0
        for x, y in zip(reversed(a), reversed(b)):
            v = int(x) - int(y) - borrow
            borrow = int(v < 0); out.append(str(v % 10))
        return "".join(reversed(out)).lstrip("0") or "0"

    @staticmethod
    def _compare_digits(a: str, b: str) -> int:
        a, b = a.lstrip("0") or "0", b.lstrip("0") or "0"
        return (len(a) > len(b)) - (len(a) < len(b)) or ((a > b) - (a < b))

    @classmethod
    def _multiply_digits(cls, a: str, b: str) -> str:
        if a == "0" or b == "0": return "0"
        if len(a) + len(b) > _FAST_DIGITS:
            return str(int(a) * int(b))
        out = [0] * (len(a) + len(b))
        for i in range(len(a)-1, -1, -1):
            for j in range(len(b)-1, -1, -1):
                k = i + j + 1
                v = int(a[i]) * int(b[j]) + out[k]
                out[k] = v % 10
                out[k-1] += v // 10
        return "".join(map(str, out)).lstrip("0") or "0"

    @classmethod
    def _divide_digits(cls, dividend: str, divisor: str) -> tuple[str, str]:
        divisor = divisor.lstrip("0") or "0"
        if divisor == "0": raise ZeroDivisionError("division by zero")
        if len(dividend) > _FAST_DIGITS:
            quotient, remainder = divmod(int(dividend), int(divisor))
            return str(quotient), str(remainder)
        quotient, remainder = [], "0"
        for digit in dividend.lstrip("0") or "0":
            partial = ((remainder if remainder != "0" else "") + digit).lstrip("0") or "0"
            qdigit = 0
            while cls._compare_digits(partial, divisor) >= 0:
                partial = cls._subtract_digits(partial, divisor)
                qdigit += 1
            quotient.append(str(qdigit)); remainder = partial
        return "".join(quotient).lstrip("0") or "0", remainder

    @staticmethod
    def _divide_small(digits: str, divisor: int) -> tuple[str, int]:
        out, rem = [], 0
        for digit in digits:
            current = rem * 10 + int(digit)
            out.append(str(current // divisor)); rem = current % divisor
        return "".join(out).lstrip("0") or "0", rem

    @classmethod
    def _gcd(cls, a: str, b: str) -> str:
        while b != "0":
            _, r = cls._divide_digits(a, b)
            a, b = b, r
        return a

    @classmethod
    def _from_parts(cls, numerator: str, denominator: str = "1", negative=False):
        return cls(("-" if negative else "") + numerator, denominator)

    @property
    def is_integer(self) -> bool:
        return self.denominator == "1"

    @property
    def is_zero(self) -> bool:
        return self.numerator == "0"

    @property
    def type(self) -> str:
        return "integer" if self.is_integer else "fraction"

    @property
    def int(self) -> str:
        """Compatibility accessor: integer numerator magnitude."""
        return self.numerator.lstrip("-")

    @property
    def float(self) -> str:
        """Legacy compatibility only; rational values need not be decimals."""
        return "0" if self.is_integer else "1"

    def _decimal_form(self) -> str | None:
        """Return an exact finite decimal representation, if one exists."""
        denominator = self.denominator
        twos = fives = 0

        while True:
            quotient, remainder = self._divide_small(denominator, 2)
            if remainder:
                break
            denominator = quotient
            twos += 1

        while True:
            quotient, remainder = self._divide_small(denominator, 5)
            if remainder:
                break
            denominator = quotient
            fives += 1

        # Other prime factors produce a recurring decimal, so don't round it
        # and accidentally present an approximation as an exact value.
        if denominator != "1":
            return None

        places = max(twos, fives)
        scaled = self.int
        if twos < places:
            for _ in range(places - twos):
                scaled = self._multiply_digits(scaled, "2")
        if fives < places:
            for _ in range(places - fives):
                scaled = self._multiply_digits(scaled, "5")

        if places == 0:
            whole = scaled
            fractional = ""
        else:
            scaled = scaled.zfill(places + 1)
            whole, fractional = scaled[:-places], scaled[-places:]
            fractional = fractional.rstrip("0")

        result = whole if not fractional else f"{whole}.{fractional}"
        return ("-" if self.sign == "negative" else "") + result

    # ------------------------------------------------------------------
    # Display
    # ------------------------------------------------------------------

    def _fraction_text(self) -> str:
        if self.denominator == "1":
            return self.numerator
        return f"{self.numerator}/{self.denominator}"

    def _looks_inexact(self) -> bool:
        """True for a non-integer with about PRECISION digits: almost certainly
        a rounded irrational (sqrt(2), pi ...) rather than a genuine fraction."""
        return (
            not self.is_integer
            and max(len(self.int), len(self.denominator)) >= PRECISION - 5
        )

    def _decimal_text(self) -> str:
        """Decimal expansion rounded to at most PRECISION significant digits."""
        if self.is_integer:
            return self.numerator
        with localcontext() as ctx:
            ctx.prec = PRECISION
            quotient = Decimal(self.numerator) / Decimal(self.denominator)
        return format(quotient, "f")

    def _format(self) -> str:
        """Default mode: the shorter of fraction and decimal, favouring decimal."""
        if getattr(self, "approximate", False):
            return self._decimal_text()
        fraction = self._fraction_text()
        if self.is_integer:
            return fraction

        # A recurring decimal stays a fraction unless the value is a rounded
        # irrational, where the "fraction" is just a huge ratio of digits.
        if self._decimal_form() is None and not self._looks_inexact():
            return fraction

        decimal = self._decimal_text()

        # A small discount makes equally-sized decimal forms win naturally.
        return decimal if len(decimal) * 0.9 < len(fraction) else fraction

    def display(self, mode: str | None = None) -> str:
        mode = mode or MODE
        if mode == "decimal":
            return self._decimal_text()
        if mode == "standard":
            recognized = _recognise_constant(self)
            if recognized is not None:
                return recognized
            fraction = self._fraction_text()
            if len(fraction) > PRECISION:
                return self._decimal_text()
            return fraction
        return self._format()

    @property
    def value(self) -> str:
        """Mode-independent (default style) text, kept for compatibility."""
        return self._format()

    def __str__(self): return self.display()
    def __repr__(self): return f"Constant({self.numerator!r}, {self.denominator!r})"
    def __bool__(self): return not self.is_zero
    def __float__(self):
        # float() of a 300-digit numerator overflows, so divide as Decimals.
        with localcontext() as ctx:
            ctx.prec = 40
            return float(Decimal(self.numerator) / Decimal(self.denominator))

    def __neg__(self):
        return self._from_parts(self.int, self.denominator, self.sign == "positive" and not self.is_zero)
    def __pos__(self): return self
    def __abs__(self): return self._from_parts(self.int, self.denominator)

    def _coerce(self, other):
        if isinstance(other, Constant): return other
        if isinstance(other, (str, int)): return Constant(other)
        return NotImplemented

    def __add__(self, other):
        other = self._coerce(other)
        if other is NotImplemented: return NotImplemented
        left = self._multiply_digits(self.int, other.denominator)
        right = self._multiply_digits(other.int, self.denominator)
        den = self._multiply_digits(self.denominator, other.denominator)
        if self.sign == other.sign:
            num, neg = self._add_digits(left, right), self.sign == "negative"
        else:
            cmp = self._compare_digits(left, right)
            if cmp == 0: return Constant("0")
            if cmp > 0: num, neg = self._subtract_digits(left, right), self.sign == "negative"
            else: num, neg = self._subtract_digits(right, left), other.sign == "negative"
        return self._from_parts(num, den, neg)

    def __radd__(self, other): return self.__add__(other)
    def __sub__(self, other):
        other = self._coerce(other)
        if other is NotImplemented: return NotImplemented
        return self + (-other)
    def __rsub__(self, other):
        other = self._coerce(other)
        return NotImplemented if other is NotImplemented else other - self

    def __mul__(self, other):
        other = self._coerce(other)
        if other is NotImplemented: return NotImplemented
        num = self._multiply_digits(self.int, other.int)
        den = self._multiply_digits(self.denominator, other.denominator)
        return self._from_parts(num, den, self.sign != other.sign)
    def __rmul__(self, other): return self.__mul__(other)

    def __truediv__(self, other):
        other = self._coerce(other)
        if other is NotImplemented: return NotImplemented
        if other.is_zero: raise ZeroDivisionError("division by zero")
        num = self._multiply_digits(self.int, other.denominator)
        den = self._multiply_digits(self.denominator, other.int)
        return self._from_parts(num, den, self.sign != other.sign)
    def __rtruediv__(self, other):
        other = self._coerce(other)
        return NotImplemented if other is NotImplemented else other / self

    def __floordiv__(self, other):
        other = self._coerce(other)
        if other is NotImplemented: return NotImplemented
        ratio = self / other
        q, r = self._divide_digits(ratio.int, ratio.denominator)
        if ratio.sign == "negative" and r != "0": q = self._add_digits(q, "1")
        return self._from_parts(q, "1", ratio.sign == "negative" and q != "0")

    def __mod__(self, other):
        other = self._coerce(other)
        if other is NotImplemented: return NotImplemented
        return self - (self // other) * other

    def __divmod__(self, other):
        other = self._coerce(other)
        if other is NotImplemented: return NotImplemented
        q = self // other
        return q, self - q * other

    def __pow__(self, other, modulo=None):
        other = self._coerce(other)
        if other is NotImplemented: return NotImplemented
        if modulo is not None:
            modulo = self._coerce(modulo)
            if modulo is NotImplemented or not (self.is_integer and other.is_integer and modulo.is_integer):
                raise TypeError("modular exponentiation requires integer constants")
            if other.sign == "negative": raise ValueError("negative modular exponent")
            result, base, exponent = Constant(1) % modulo, self % modulo, other.int
            while exponent != "0":
                exponent, odd = self._divide_small(exponent, 2)
                if odd: result = (result * base) % modulo
                if exponent != "0": base = (base * base) % modulo
            return result
        if other.is_integer:
            exponent = other.int
            result, base = Constant(1), self
            while exponent != "0":
                exponent, odd = self._divide_small(exponent, 2)
                if odd: result = result * base
                if exponent != "0": base = base * base
            return Constant(1) / result if other.sign == "negative" else result
        # Fractional powers are inherently not always rational. Keep the
        # existing approximate Decimal pathway isolated to this case.
        exact = _exact_rational_power(self, other)
        if exact is not None:
            return exact

        with localcontext() as ctx:
            ctx.prec = PRECISION + 10
            base = Decimal(self.numerator) / Decimal(self.denominator)
            exponent = Decimal(other.numerator) / Decimal(other.denominator)
            negative_result = False
            if base < 0:
                if other.denominator[-1] in "02468":
                    raise ValueError("fractional power of a negative base is not real")
                negative_result = other.int[-1] in "13579"
                base = -base
            result = base.__pow__(exponent)
            if negative_result:
                result = -result
            ctx.prec = PRECISION
            return Constant(format(+result, "f"))

    def _compare(self, other):
        other = self._coerce(other)
        if other is NotImplemented: return NotImplemented
        if self.sign != other.sign:
            return -1 if self.sign == "negative" else 1
        left = self._multiply_digits(self.int, other.denominator)
        right = self._multiply_digits(other.int, self.denominator)
        cmp = self._compare_digits(left, right)
        return -cmp if self.sign == "negative" else cmp

    def __eq__(self, other):
        cmp = self._compare(other)
        return NotImplemented if cmp is NotImplemented else cmp == 0
    def __lt__(self, other):
        cmp = self._compare(other)
        return NotImplemented if cmp is NotImplemented else cmp < 0
    def __le__(self, other): return self == other or self < other
    def __gt__(self, other): return not self <= other
    def __ge__(self, other): return not self < other
    def __hash__(self): return hash((self.numerator, self.denominator))


class Variable:
    def __init__(self, variable: str = "x"):
        self.variable = variable

    def __str__(self):
        return self.variable

    def __add__(self, other):
        return _to_term(self).__add__(other)

    def __radd__(self, other):
        return self.__add__(other)

    def __sub__(self, other):
        return _to_term(self).__sub__(other)

    def __rsub__(self, other):
        return _to_term(other).__sub__(self)

    def __mul__(self, other):
        return _to_term(self).__mul__(other)

    def __rmul__(self, other):
        return self.__mul__(other)

    def __truediv__(self, other):
        return _to_term(self).__truediv__(other)

    def __rtruediv__(self, other):
        return _to_term(other).__truediv__(self)

    def __pow__(self, other, modulo=None):
        return _to_term(self).__pow__(other, modulo)

    def __neg__(self):
        return -_to_term(self)

    def __pos__(self):
        return self


class Term:
    def __init__(
        self,
        coefficient: Constant,
        variables: dict[str, int] | None = None
    ):
        if not isinstance(coefficient, Constant):
            raise TypeError("coefficient must be a Constant")

        self.coefficient = coefficient

        # Remove variables with exponent zero.
        # Copy the mapping to prevent accidental external mutation.
        self.variables = {
            name: exponent
            for name, exponent in (variables or {}).items()
            if exponent != 0
        }

        if any(not isinstance(name, str) or not name for name in self.variables):
            raise ValueError("variable names must be non-empty strings")

        normalized = {}
        for name, power in self.variables.items():
            exponent = power if isinstance(power, Constant) else Constant(power)
            normalized[name] = int(exponent.int) if exponent.is_integer and exponent.sign == "positive" else (
                -int(exponent.int) if exponent.is_integer else exponent
            )
        self.variables = normalized

    def __str__(self):
        coefficient = str(self.coefficient)

        if not self.variables:
            return coefficient

        variables = []

        for name in sorted(self.variables):
            exponent = self.variables[name]

            shown = _display_factor(name, exponent)
            if exponent == 1:
                variables.append(shown)
            else:
                exponent_text = str(exponent)
                # x^1/5 would read as (x^1)/5, so bracket fractions.
                if "/" in exponent_text:
                    exponent_text = f"({exponent_text})"
                variables.append(f"{shown}^{exponent_text}")

        variable_text = "*".join(variables)

        if coefficient == "1":
            return variable_text

        if coefficient == "-1":
            return "-" + variable_text

        negative = coefficient.startswith("-")
        magnitude = coefficient.lstrip("-")
        symbolic = any(character.isalpha() for character in magnitude)
        if "/" in magnitude:
            magnitude = f"({magnitude})"
        # sqrt(2)x would be ambiguous, so symbolic coefficients take a "*".
        joiner = "*" if symbolic or variable_text[0].isdigit() or variable_text[0] == "(" else ""
        return ("-" if negative else "") + magnitude + joiner + variable_text

    def __eq__(self, other):
        if not isinstance(other, Term):
            return NotImplemented

        return (
            self.coefficient == other.coefficient
            and self.variables == other.variables
        )

    def __neg__(self):
        return Term(
            Constant("0") - self.coefficient,
            self.variables
        )

    def __pos__(self):
        return self

    def __abs__(self):
        return Term(abs(self.coefficient), self.variables)

    def __add__(self, other):
        if isinstance(other, Expression):
            return other + self

        other = _to_term(other)

        if other is None:
            return NotImplemented

        if self.variables == other.variables:
            return Term(
                self.coefficient + other.coefficient,
                self.variables
            )

        return Expression([self, other])

    def __radd__(self, other):
        return self.__add__(other)

    def __sub__(self, other):
        if isinstance(other, Expression):
            return Expression([self]) - other

        other = _to_term(other)

        if other is None:
            return NotImplemented

        return self + (-other)

    def __rsub__(self, other):
        other = _to_expression(other)

        if other is NotImplemented:
            return NotImplemented

        return other - self

    def __mul__(self, other):
        if isinstance(other, Expression):
            return other * self

        other = _to_term(other)

        if other is None:
            return NotImplemented

        variables = self.variables.copy()

        for name, exponent in other.variables.items():
            variables[name] = variables.get(name, 0) + exponent

            if variables[name] == 0:
                del variables[name]

        return Term(
            self.coefficient * other.coefficient,
            variables
        )

    def __rmul__(self, other):
        return self.__mul__(other)

    def __truediv__(self, other):
        if isinstance(other, Expression):
            if len(other.terms) != 1:
                return NotImplemented
            other = other.terms[0]

        other = _to_term(other)

        if other is None:
            return NotImplemented

        variables = self.variables.copy()

        for name, exponent in other.variables.items():
            variables[name] = variables.get(name, 0) - exponent

            if variables[name] == 0:
                del variables[name]

        return Term(
            self.coefficient / other.coefficient,
            variables
        )

    def __rtruediv__(self, other):
        other = _to_term(other)

        if other is None:
            return NotImplemented

        return other / self

    def __floordiv__(self, other):
        other = _to_term(other)

        if other is None:
            return NotImplemented

        if other.variables and other.variables != self.variables:
            return NotImplemented

        variables = (
            {}
            if other.variables == self.variables
            else self.variables
        )

        return Term(
            self.coefficient // other.coefficient,
            variables
        )

    def __mod__(self, other):
        other = _to_term(other)

        if other is None:
            return NotImplemented

        if other.variables and other.variables != self.variables:
            return NotImplemented

        variables = (
            {}
            if other.variables == self.variables
            else self.variables
        )

        return Term(
            self.coefficient % other.coefficient,
            variables
        )

    def __divmod__(self, other):
        other = _to_term(other)

        if other is None:
            return NotImplemented

        if other.variables and other.variables != self.variables:
            return NotImplemented

        variables = (
            {}
            if other.variables == self.variables
            else self.variables
        )

        quotient, remainder = divmod(
            self.coefficient,
            other.coefficient
        )

        return (
            Term(quotient, variables),
            Term(remainder, variables)
        )

    def __pow__(self, other, modulo=None):
        """Raise to a constant power: integer, decimal (x^0.2) or fraction."""
        if modulo is not None:
            return NotImplemented

        exponent = _constant_value(other)

        if exponent is None:
            return NotImplemented

        if exponent.is_zero:
            return Term(Constant(1))

        # Exponents are multiplied exactly; Term normalises integer results
        # back to plain ints and keeps non-integers as Constants.
        variables = {
            name: Constant(power) * exponent
            for name, power in self.variables.items()
        }

        return Term(
            self.coefficient ** exponent,
            variables
        )


def _to_term(value):
    if isinstance(value, Term):
        return value

    if isinstance(value, Variable):
        return Term(
            Constant("1"),
            {value.variable: 1} if value.variable else {}
        )

    if isinstance(value, Constant):
        return Term(value)

    return None


def _constant_value(value):
    """Return ``value`` as a Constant if it is a plain number, else None."""
    if isinstance(value, Constant):
        return value

    if isinstance(value, (int, str)) and not isinstance(value, bool):
        try:
            return Constant(value)
        except (ValueError, ZeroDivisionError):
            return None

    if isinstance(value, Term):
        return None if value.variables else value.coefficient

    if isinstance(value, Expression):
        if not value.terms:
            return Constant(0)
        if len(value.terms) == 1 and not value.terms[0].variables:
            return value.terms[0].coefficient

    return None


def _to_expression(value):
    if isinstance(value, Expression):
        return value

    term = _to_term(value)

    if term is None:
        return NotImplemented

    return Expression([term])
        

class Expression:
    def __init__(self, terms: list[Term]):
        combined_terms: dict[tuple, Term] = {}

        for term in terms:
            if isinstance(term, Expression):
                incoming_terms = term.terms
            else:
                converted = _to_term(term)

                if converted is None:
                    raise TypeError(
                        "expressions can only contain terms, "
                        "variables, or constants"
                    )

                incoming_terms = [converted]

            for incoming in incoming_terms:
                # A canonical key representing the monomial.
                key = tuple(sorted(incoming.variables.items()))

                if key in combined_terms:
                    existing = combined_terms[key]

                    combined_terms[key] = Term(
                        existing.coefficient + incoming.coefficient,
                        existing.variables
                    )
                else:
                    combined_terms[key] = incoming

        self.terms = [
            term
            for term in combined_terms.values()
            if not term.coefficient.is_zero
        ]

        self.expression = self._format_terms()

    def _format_terms(self):
        if not self.terms:
            return "0"

        result = []

        for index, term in enumerate(self.terms):
            text = str(term)

            if index == 0:
                result.append(text)
            elif text.startswith("-"):
                result.append(" - " + text[1:])
            else:
                result.append(" + " + text)

        return "".join(result)

    def __str__(self):
        self.expression = self._format_terms()
        return self.expression

    def __eq__(self, other):
        other_expression = _to_expression(other)
        if other_expression is NotImplemented:
            return NotImplemented

        def canonical(expression):
            return {
                tuple(sorted(
                    (name, Constant(power).numerator, Constant(power).denominator)
                    for name, power in term.variables.items()
                )): term.coefficient
                for term in expression.terms
            }

        return canonical(self) == canonical(other_expression)

    def __add__(self, other):
        other_expression = _to_expression(other)
        if other_expression is NotImplemented:
            return NotImplemented
        return Expression(self.terms + other_expression.terms)

    def __radd__(self, other):
        return self.__add__(other)

    def __neg__(self):
        return Expression([-term for term in self.terms])

    def __pos__(self):
        return self

    def __abs__(self):
        if len(self.terms) == 1:
            return abs(self.terms[0])
        raise TypeError("absolute value is only defined for a single-term expression")

    def __sub__(self, other):
        other_expression = _to_expression(other)
        if other_expression is NotImplemented:
            return NotImplemented
        return self + (-other_expression)

    def __rsub__(self, other):
        other_expression = _to_expression(other)
        return NotImplemented if other_expression is NotImplemented else other_expression - self

    def __mul__(self, other):
        other_expression = _to_expression(other)
        if other_expression is NotImplemented:
            return NotImplemented
        return Expression([
            left_term * right_term
            for left_term in self.terms
            for right_term in other_expression.terms
        ])

    def __rmul__(self, other):
        return self.__mul__(other)

    def __truediv__(self, other):
        if isinstance(other, Expression):
            return divide(self, other)
        other_term = _to_term(other)
        if other_term is None:
            return NotImplemented
        return Expression([term / other_term for term in self.terms])

    def __rtruediv__(self, other):
        numerator = _to_expression(other)
        if numerator is NotImplemented:
            return NotImplemented
        return divide(numerator, self)

    def __floordiv__(self, other):
        other_term = _to_term(other)
        if other_term is None:
            return NotImplemented
        return Expression([term // other_term for term in self.terms])

    def __mod__(self, other):
        other_term = _to_term(other)
        if other_term is None:
            return NotImplemented
        return Expression([term % other_term for term in self.terms])

    def __divmod__(self, other):
        other_term = _to_term(other)
        if other_term is None:
            return NotImplemented
        results = [divmod(term, other_term) for term in self.terms]
        return (
            Expression([result[0] for result in results]),
            Expression([result[1] for result in results]),
        )

    def __pow__(self, other, modulo=None):
        if modulo is not None:
            return NotImplemented

        exponent = _constant_value(other)

        if exponent is None:
            return NotImplemented

        if exponent.is_zero:
            return Expression([Term(Constant("1"), {})])

        # A single term can take any constant power (x^0.2, 2x^-1, ...).
        if len(self.terms) == 1:
            return Expression([self.terms[0] ** exponent])

        if not self.terms:
            if exponent.sign == "negative":
                raise ZeroDivisionError("zero cannot be raised to a negative power")
            return Expression([])

        if not exponent.is_integer:
            raise ValueError("fractional powers of sums are not supported")

        if exponent.sign == "negative":
            return divide(Expression([Term(Constant(1))]), self ** (-exponent))

        result = Expression([Term(Constant("1"), {})])
        base = self
        count = exponent.int
        while count != "0":
            count, odd = Constant._divide_small(count, 2)
            if odd:
                result = result * base
            if count != "0":
                base = base * base
        return result

    # ------------------------------------------------------------------
    # Calculus and numeric evaluation
    # ------------------------------------------------------------------

    def evaluate(self, values=None, **named):
        """Numerically evaluate with e.g. ``expr.evaluate({'x': 2})``.

        Fractional powers use the real root where one exists.
        """
        mapping = dict(values or {})
        mapping.update(named)
        return _evaluate_expression(
            self, {name: float(value) for name, value in mapping.items()}
        )

    def differentiate(self, variable="x"):
        """Differentiate term by term (power rule); other variables are constants."""
        name = variable.variable if isinstance(variable, Variable) else variable
        result = Expression([])
        for term in self.terms:
            power = term.variables.get(name)
            if power is not None:
                variables = dict(term.variables)
                variables[name] = Constant(power) - Constant(1)
                result = result + Expression(
                    [Term(term.coefficient * Constant(power), variables)]
                )
            for atom, atom_power in term.variables.items():
                if atom in _ATOMS and _atom_depends_on(atom, name):
                    # chain rule: c * p * atom^(p-1) * rest * d(atom)/d(name)
                    variables = dict(term.variables)
                    variables[atom] = Constant(atom_power) - Constant(1)
                    base = Expression(
                        [Term(term.coefficient * Constant(atom_power), variables)]
                    )
                    result = result + base * _differentiate_atom(atom, name)
                    continue
                argument = _ABS_ARGUMENTS.get(atom)
                if argument is None or not _depends_on(argument, name):
                    continue
                inner = argument.differentiate(name)
                if not inner.terms:
                    continue
                variables = dict(term.variables)
                variables[atom] = Constant(atom_power) - Constant(2)
                base = Expression(
                    [Term(term.coefficient * Constant(atom_power), variables)]
                )
                result = result + base * (inner * argument)
        return simplify_abs(result)

    diff = differentiate

    def integrate(self, variable="x"):
        """Indefinite integral (without the +C); other variables are constants."""
        name = variable.variable if isinstance(variable, Variable) else variable
        algebraic, logs = [], []
        absolute_parts = Expression([])
        for term in self.terms:
            if any(
                atom in _ATOMS and _atom_depends_on(atom, name)
                for atom in term.variables
            ):
                absolute_parts = absolute_parts + _integrate_atom_term(term, name)
                continue
            if any(
                atom in _ABS_ARGUMENTS and _depends_on(_ABS_ARGUMENTS[atom], name)
                for atom in term.variables
            ):
                absolute_parts = absolute_parts + _integrate_abs_term(term, name)
                continue
            power = term.variables.get(name, 0)
            new_power = Constant(power) + Constant(1)
            rest = {k: v for k, v in term.variables.items() if k != name}
            if new_power.is_zero:
                logs.append((
                    Expression([Term(term.coefficient, rest)]),
                    Expression([Term(Constant(1), {name: 1})]),
                ))
                continue
            variables = dict(term.variables)
            variables[name] = new_power
            algebraic.append(Term(term.coefficient / new_power, variables))
        result = simplify_abs(Expression(algebraic) + absolute_parts)
        return Antiderivative(result, logs) if logs else result

    @property
    def degree(self):
        if not self.terms:
            return 0
        return max(sum(term.variables.values()) for term in self.terms)

    @property
    def variables(self):
        variable_set = set()
        for term in self.terms:
            variable_set.update(term.variables.keys())
        return variable_set
    
    def solve(self, *others):
        """
        Solve a polynomial or simultaneous linear equations.

        Returns:
            Single variable: {'x': [root1, root2, ...]}
            Multiple variables: {'x': value, 'y': value}
        """

        if any(
            name in _ATOMS
            for expression in (self, *others)
            if isinstance(expression, Expression)
            for name in expression.variables
        ):
            return _solve_numeric(self, *others)

        if any(
            name in _ABS_ARGUMENTS
            for expression in (self, *others)
            if isinstance(expression, Expression)
            for name in expression.variables
        ):
            if others:
                raise NotImplementedError("absolute values in systems are not supported")
            return _solve_absolute(self)

        expressions = [self]

        for other in others:
            if not isinstance(other, Expression):
                other = _to_expression(other)

            if other is NotImplemented:
                raise TypeError(
                    "solve() arguments must be Expressions, Terms, "
                    "Variables, or Constants"
                )

            expressions.append(other)

        # Simultaneous equations.
        if len(expressions) > 1:
            return _linear_system(expressions)

        # Single polynomial.
        variables = self.variables

        if len(variables) != 1:
            raise ValueError(
                "Polynomial solving requires exactly one variable"
            )

        variable = next(iter(variables))

        # Fractional powers (x^0.2, sqrt, cbrt ...). Try an exact solution by
        # substituting t = x^(1/d); otherwise fall back to a numerical search.
        if any(
            isinstance(power, Constant) and not power.is_integer
            for term in self.terms
            for power in term.variables.values()
        ):
            exact = _solve_rational_powers(self, variable)
            if exact is not None:
                return {variable: exact}

            numerical_solutions = _nonlinear_system([self])
            return {
                variable: [solution[variable] for solution in numerical_solutions]
            }

        coefficients = {}

        for term in self.terms:
            if not term.variables:
                power = 0
            else:
                if (
                    len(term.variables) != 1
                    or variable not in term.variables
                ):
                    raise ValueError("Invalid polynomial term")

                power = term.variables[variable]
                if isinstance(power, Constant) and power.is_integer:
                    power = int(power.int) * (-1 if power.sign == "negative" else 1)

            if power < 0:
                raise ValueError(
                    "Negative exponents are not supported"
                )

            coefficients[power] = (
                coefficients.get(power, Constant(0))
                + term.coefficient
            )

        coefficients = {
            power: coefficient
            for power, coefficient in coefficients.items()
            if coefficient != 0
        }

        if not coefficients:
            raise ValueError("Infinite number of solutions")

        return {
            variable: _polynomial_roots(coefficients)
        }


import re


TOKEN_PATTERN = re.compile(
    r"""
    (?P<NUMBER>(?:\d+(?:\.\d*)?|\.\d+))
    |(?P<IDENTIFIER>[^\W\d]\w*)
    |(?P<OP>\*\*|//|[+\-*/%^!(),|])
    """,
    re.VERBOSE
)


def _clean_number(value, tolerance=1e-9):
    """Convert numerical results into convenient Python numbers."""
    if abs(value.imag) < tolerance:
        real = value.real

        if abs(real - round(real)) < tolerance:
            return int(round(real))

        return round(real, 10)

    return complex(round(value.real, 10), round(value.imag, 10))


def _polynomial_roots(coefficients):
    """
    Solve a polynomial of degree 1, 2, or 3.

    coefficients:
        Dictionary mapping powers to exact Constant coefficients.
        Example: {2: 1, 1: -3, 0: 2}
    """

    degree = max(coefficients)

    if degree == 0:
        if coefficients[0] == 0:
            raise ValueError("Infinite number of solutions")
        raise ValueError("No solutions")

    # Remove leading zero coefficients.
    while degree > 0 and coefficients.get(degree, 0) == 0:
        degree -= 1

    if degree == 0:
        raise ValueError("No unique polynomial roots")

    if degree > 3:
        raise NotImplementedError(
            "Polynomial degrees above 3 are not supported yet"
        )

    # Degree 1: ax + b = 0
    if degree == 1:
        a = coefficients[1]
        b = coefficients.get(0, Constant(0))

        return [-b / a]

    # Convert coefficients to complex numbers for radicals.
    a = complex(float(coefficients.get(degree, Constant(0))))

    values = {
        power: complex(float(coefficients.get(power, Constant(0)))) / a
        for power in range(degree)
    }

    # Degree 2: ax² + bx + c = 0
    if degree == 2:
        # Real roots stay exact Constants (sqrt(2) rather than a float), so the
        # display modes and constant recognition apply to them.
        lead = coefficients[2]
        exact_b = coefficients.get(1, Constant(0)) / lead
        exact_c = coefficients.get(0, Constant(0)) / lead
        exact_discriminant = exact_b * exact_b - Constant(4) * exact_c
        if exact_discriminant >= 0:
            # x = -b/2 ± sqrt(D/4): one correctly rounded root, no halving of
            # an already-rounded value.
            half_b = exact_b / Constant(2)
            exact_root = _root_constant(exact_discriminant / Constant(4), 2)
            return [-half_b + exact_root, -half_b - exact_root]

        b = values[1]
        c = values[0]

        discriminant = b**2 - 4*c
        root = cmath.sqrt(discriminant)

        return [
            _clean_number((-b + root) / 2),
            _clean_number((-b - root) / 2),
        ]

    # Degree 3: x³ + ax² + bx + c = 0
    a = values[2]
    b = values[1]
    c = values[0]

    p = b - a**2 / 3
    q = 2*a**3 / 27 - a*b / 3 + c

    discriminant = (q / 2)**2 + (p / 3)**3
    sqrt_discriminant = cmath.sqrt(discriminant)

    def cube_root(value):
        if abs(value) < 1e-14:
            return 0j

        return value ** (1 / 3)

    u = cube_root(-q / 2 + sqrt_discriminant)

    if abs(u) > 1e-14:
        v = -p / (3*u)
    else:
        v = cube_root(-q / 2 - sqrt_discriminant)

    omega = complex(-0.5, cmath.sqrt(3).real / 2)

    roots = [
        u + v - a / 3,
        omega*u + omega.conjugate()*v - a / 3,
        omega.conjugate()*u + omega*v - a / 3,
    ]

    roots = [_clean_number(root) for root in roots]

    return sorted(
        roots,
        key=lambda root: (
            complex(root).real,
            complex(root).imag
        )
    )


def _solve_rational_powers(expression, variable):
    """Solve a polynomial in x^(1/d) exactly, or return None if not applicable.

    With t = x^(1/d) every exponent becomes a non-negative integer, so the
    ordinary polynomial solver applies. Only real solutions are returned; for
    even d the root t must be non-negative or the solution is extraneous.
    """
    denominator = 1
    for term in expression.terms:
        for power in term.variables.values():
            if isinstance(power, Constant) and not power.is_integer:
                denominator = math.lcm(denominator, int(power.denominator))

    scale = Constant(denominator)
    coefficients = {}

    for term in expression.terms:
        power = term.variables.get(variable, 0)
        scaled = Constant(power) * scale
        if scaled.sign == "negative":
            return None
        key = int(scaled.int)
        coefficients[key] = coefficients.get(key, Constant(0)) + term.coefficient

    coefficients = {k: c for k, c in coefficients.items() if c != 0}

    if not coefficients:
        raise ValueError("Infinite number of solutions")
    if max(coefficients) > 3:
        return None

    solutions, seen = [], set()

    for root in _polynomial_roots(coefficients):
        if isinstance(root, Constant):
            if denominator % 2 == 0 and root < 0:
                continue
            value = root ** Constant(denominator)
        else:
            number = complex(root)
            if abs(number.imag) > 1e-9:
                continue
            if denominator % 2 == 0 and number.real < -1e-12:
                continue
            value = _clean_number(complex(number.real ** denominator))

        if str(value) not in seen:
            seen.add(str(value))
            solutions.append(value)

    if not solutions:
        raise ValueError("No real solutions")

    return sorted(solutions, key=float)


def _linear_system(expressions):
    """Solve simultaneous linear equations using Gaussian elimination."""

    variables = sorted(
        set().union(*(expression.variables for expression in expressions))
    )

    if not variables:
        raise ValueError("The system contains no variables")

    matrix = []

    for expression in expressions:
        row = [Constant(0) for _ in range(len(variables) + 1)]

        for term in expression.terms:
            coefficient = term.coefficient

            if not term.variables:
                row[-1] -= coefficient
                continue

            if (
                len(term.variables) != 1
                or next(iter(term.variables.values())) != 1
            ):
                raise ValueError(
                    "Simultaneous equation solving only supports "
                    "linear expressions"
                )

            name = next(iter(term.variables))

            row[variables.index(name)] += coefficient

        matrix.append(row)

    rows = len(matrix)
    columns = len(variables)

    # Gaussian elimination with partial pivoting.
    pivot_row = 0
    pivots = []

    for column in range(columns):
        if pivot_row >= rows:
            break

        selected = max(
            range(pivot_row, rows),
            key=lambda r: abs(matrix[r][column])
        )

        if pivot_row >= rows or matrix[selected][column] == 0:
            continue

        matrix[pivot_row], matrix[selected] = (
            matrix[selected],
            matrix[pivot_row]
        )

        pivot = matrix[pivot_row][column]

        matrix[pivot_row] = [
            value / pivot for value in matrix[pivot_row]
        ]

        for r in range(rows):
            if r == pivot_row:
                continue

            factor = matrix[r][column]

            if factor == 0:
                continue

            matrix[r] = [
                matrix[r][c] - factor * matrix[pivot_row][c]
                for c in range(columns + 1)
            ]

        pivots.append(column)
        pivot_row += 1

        if pivot_row == rows:
            break

    # Detect inconsistent equations.
    for row in matrix:
        if all(value == 0 for value in row[:-1]) and row[-1] != 0:
            raise ValueError("The system has no solutions")

    if len(pivots) < columns:
        raise ValueError(
            "The system has infinitely many solutions "
            "or is underdetermined"
        )

    result = {}

    for row_index, column in enumerate(pivots):
        result[variables[column]] = matrix[row_index][-1]

    return result


class ExpressionSyntaxError(Exception):
    pass


# ---------------------------------------------------------------------------
# Input translation: Unicode maths and LaTeX -> this module's plain syntax
# ---------------------------------------------------------------------------

_LATEX_MARKERS = re.compile(r"[\\{}$]")
_COMMAND = re.compile(r"\\([A-Za-z]+|.)", re.DOTALL)
_NUMBER_AT = re.compile(r"-?(?:\d+(?:\.\d*)?|\.\d+)")

_GREEK = {
    name: char for name, char in zip(
        "alpha beta gamma delta epsilon varepsilon zeta eta theta vartheta iota "
        "kappa lambda mu nu xi pi varpi rho varrho sigma varsigma tau upsilon "
        "phi varphi chi psi omega Gamma Delta Theta Lambda Xi Pi Sigma Upsilon "
        "Phi Psi Omega".split(),
        "αβγδεεζηθϑικλμνξπϖρϱσςτυφϕχψωΓΔΘΛΞΠΣΥΦΨΩ",
    )
}
_LATEX_SIZING = {
    "left", "right", "big", "Big", "bigg", "Bigg", "bigl", "bigr", "Bigl",
    "Bigr", "biggl", "biggr", "Biggl", "Biggr",
}
_LATEX_SPACES = {",", ";", ":", "!", " ", "quad", "qquad", "enspace", "thinspace",
                 "medspace", "thickspace", "negthinspace", "negmedspace", "negthickspace"}
_LATEX_TEXT = {
    "text", "textrm", "textit", "textbf", "textsf", "texttt", "emph", "mbox", "hbox",
    "mathrm", "mathit", "mathbf", "mathsf", "mathtt", "mathnormal", "operatorname",
    "mathbb", "mathcal", "mathfrak", "mathscr", "boldsymbol", "bm",
}
# Real LaTeX function names, and what each is called in this module's syntax.
_LATEX_FUNCTIONS = {
    **{name: name for name in (
        "abs", "ln", "log", "exp", "sin", "cos", "tan", "sec", "csc", "cot",
        "arcsin", "arccos", "arctan", "arcsec", "arccsc", "arccot",
        "sinh", "cosh", "tanh", "sech", "csch", "coth",
        "arsinh", "arcosh", "artanh", "arcsinh", "arccosh", "arctanh",
        "sign", "min", "max", "floor", "ceil", "round", "trunc", "det",
    )},
    "sgn": "sign", "lg": "log10", "lb": "log2",
}
_INVERSE_FUNCTIONS = {
    "sin": "asin", "cos": "acos", "tan": "atan", "sec": "asec", "csc": "acsc",
    "cot": "acot", "sinh": "asinh", "cosh": "acosh", "tanh": "atanh",
}
# Symbols and punctuation commands that become plain text.
_LATEX_SYMBOLS = {
    "leq": "<=", "le": "<=", "leqslant": "<=", "geq": ">=", "ge": ">=", "geqslant": ">=",
    "neq": "!=", "ne": "!=", "lt": "<", "gt": ">",
    "cdots": "...", "ldots": "...", "dots": "...", "dotsc": "...", "dotsb": "...",
    "hdots": "...", "mathellipsis": "...",
    "lbrace": "{", "rbrace": "}", "{": "{", "}": "}", "lbrack": "[", "rbrack": "]",
    "lparen": "(", "rparen": ")", "langle": "(", "rangle": ")",
    "lfloor": "floor(", "rfloor": ")", "lceil": "ceil(", "rceil": ")",
    "%": "%", "bmod": " % ", "\\": " ",
}
# Commands that only affect typesetting and take no argument.
_LATEX_IGNORED = {
    "displaystyle", "textstyle", "scriptstyle", "scriptscriptstyle", "limits", "nolimits",
    "nonumber", "notag", "hfill", "centering", "hline", "allowbreak", "relax",
}
# Commands whose single argument is typesetting only (labels, spacing, ...).
_LATEX_DROP_ARGUMENT = {
    "label", "tag", "hspace", "vspace", "phantom", "hphantom", "vphantom", "ref", "eqref",
}
# Harmless wrappers: keep the content, in parentheses.
_LATEX_WRAPPERS = {"boxed", "underline", "mathbin", "mathrel", "mathop", "mathord"}
# Decorated symbols become their own variable names: \bar{x} -> x_bar.
_LATEX_DECORATIONS = {
    "bar": "bar", "overline": "bar", "vec": "vec", "overrightarrow": "vec", "hat": "hat",
    "widehat": "hat", "tilde": "tilde", "widetilde": "tilde", "dot": "dot", "ddot": "ddot",
}
_LATEX_FRACTIONS = {"frac", "dfrac", "tfrac", "cfrac"}
_LATEX_BINOMIALS = {"binom", "dbinom", "tbinom"}
_LATEX_INFIX = re.compile(r"\\(over|choose)(?![A-Za-z])")

_UNICODE_TABLE = str.maketrans({
    "×": "*", "·": "*", "⋅": "*", "∗": "*", "÷": "/",
    "−": "-", "–": "-", "—": "-", "（": "(", "）": ")",
})
_SUPERSCRIPTS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺", "0123456789-+")


def _latex_group(text: str, start: int):
    """Contents of the {...} group opening at text[start]; returns (inner, next)."""
    depth = 0
    for position in range(start, len(text)):
        if text[position] == "\\":
            continue
        if text[position] == "{" and text[position - 1] != "\\":
            depth += 1
        elif text[position] == "}" and text[position - 1] != "\\":
            depth -= 1
            if depth == 0:
                return text[start + 1:position], position + 1
    raise ExpressionSyntaxError("Unbalanced '{' in LaTeX input")


def _latex_argument(text: str, position: int):
    """One command argument: {group}, a \\command, or a single character."""
    while position < len(text) and text[position].isspace():
        position += 1
    if position >= len(text):
        raise ExpressionSyntaxError("A LaTeX command is missing its argument")
    if text[position] == "{":
        return _latex_group(text, position)
    if text[position] == "\\":
        match = _COMMAND.match(text, position)
        return match.group(0), match.end()
    return text[position], position + 1


def _skip_spaces(text: str, position: int) -> int:
    while position < len(text) and text[position].isspace():
        position += 1
    return position


def _latex_paren_argument(text: str, position: int):
    r"""(...) or \left(...\right) at position -> (inner source, next position) or None."""
    opening = re.compile(r"\\left\s*\(").match(text, position)
    if opening:
        cursor = opening.end()
    elif text.startswith("(", position):
        cursor = position + 1
    else:
        return None
    depth = 1
    inner_start = cursor
    while cursor < len(text):
        character = text[cursor]
        if character == "\\":
            cursor = _COMMAND.match(text, cursor).end()
            continue
        if character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
            if depth == 0:
                inner = re.sub(r"\\right\s*$", "", text[inner_start:cursor])
                return inner, cursor + 1
        cursor += 1
    raise ExpressionSyntaxError("Unbalanced '(' in LaTeX input")


def _latex_function_argument(text: str, position: int):
    """The argument of a function command: (..), {..}, a symbol, or a number.

    Returns (translated text, next position), or None when nothing sensible follows.
    """
    position = _skip_spaces(text, position)
    if position >= len(text):
        return None
    paren = _latex_paren_argument(text, position)
    if paren:
        return latex_to_text(paren[0]), paren[1]
    if text[position] == "{":
        inner, position = _latex_group(text, position)
        return latex_to_text(inner), position

    pieces: list = []
    number = re.compile(r"\d+(?:\.\d+)?[A-Za-z]?").match(text, position)
    if number:
        pieces.append(number.group(0))
        position = number.end()
    elif text[position].isalpha():
        pieces.append(text[position])
        position += 1
    elif text[position] == "\\":
        command = _COMMAND.match(text, position)
        if command.group(1) not in _GREEK:
            return None
        position = _latex_command(text, position, pieces)
    else:
        return None
    # \sin x^2 means sin(x^2): keep the scripts that follow the symbol.
    probe = _skip_spaces(text, position)
    while probe < len(text) and text[probe] in "^_":
        position = _latex_script(text, probe, pieces)
        probe = _skip_spaces(text, position)
    return "".join(pieces), position


def _latex_function(text: str, position: int, name: str, out: list) -> int:
    r"""\sin x, \sin^2 x, \sin^{-1}(x), \ln|x| ... in this module's function syntax."""
    function = _LATEX_FUNCTIONS[name]
    power = None
    probe = _skip_spaces(text, position)
    if probe < len(text) and text[probe] == "^":
        parts: list = []
        after = _latex_script(text, probe, parts)
        script = "".join(parts)
        power = script[1:]
        if power.startswith("(") and power.endswith(")"):
            power = power[1:-1]
        position = after

    argument = _latex_function_argument(text, position)
    if argument is None:
        if power is not None:
            raise ExpressionSyntaxError(
                f"Write the argument of \\{name}^{{...}} in parentheses or braces"
            )
        out.append(function)
        return position
    body, position = argument
    if power is None:
        out.append(f"{function}({body})")
    elif power.replace(" ", "") == "-1" and function in _INVERSE_FUNCTIONS:
        out.append(f"{_INVERSE_FUNCTIONS[function]}({body})")
    else:
        out.append(f"(({function}({body}))^({power}))")
    return position


def _binomial_text(n: str, k: str) -> str:
    return f"binom({n},{k})"


def _latex_command(text: str, position: int, out: list) -> int:
    match = _COMMAND.match(text, position)
    name, position = match.group(1), match.end()

    if name == "mod":
        position = _skip_spaces(text, position)
        paren = _latex_paren_argument(text, position)
        if paren:
            arguments = _split_latex_arguments(paren[0])
            position = paren[1]
        else:
            first, position = _latex_argument(text, position)
            second, position = _latex_argument(text, position)
            arguments = [latex_to_text(first), latex_to_text(second)]
        if len(arguments) != 2 or any(not argument.strip() for argument in arguments):
            raise ExpressionSyntaxError(r"\mod expects two arguments")
        out.append(f"mod({arguments[0]}, {arguments[1]})")
    elif name in _LATEX_SIZING:
        if position < len(text) and text[position] == ".":
            position += 1
    elif name in ("lvert", "rvert", "vert"):
        out.append("|")
    elif name in ("(", ")", "[", "]"):
        pass
    elif name in _LATEX_SPACES:
        out.append(" ")
    elif name in _LATEX_IGNORED:
        pass
    elif name in _LATEX_DROP_ARGUMENT:
        _, position = _latex_argument(text, position)
    elif name in _LATEX_SYMBOLS:
        out.append(_LATEX_SYMBOLS[name])
    elif name in ("cdot", "times", "ast"):
        out.append("*")
    elif name in ("infty",):
        out.append("inf")
    elif name == "div":
        out.append("/")
    elif name in _LATEX_FRACTIONS:
        top, position = _latex_argument(text, position)
        bottom, position = _latex_argument(text, position)
        out.append(f"(({latex_to_text(top)})/({latex_to_text(bottom)}))")
    elif name in _LATEX_BINOMIALS:
        top, position = _latex_argument(text, position)
        bottom, position = _latex_argument(text, position)
        out.append(_binomial_text(latex_to_text(top), latex_to_text(bottom)))
    elif name == "sqrt":
        index = None
        probe = position
        while probe < len(text) and text[probe].isspace():
            probe += 1
        if probe < len(text) and text[probe] == "[":
            close = text.find("]", probe)
            if close < 0:
                raise ExpressionSyntaxError("Unbalanced '[' in \\sqrt[...]")
            index, position = text[probe + 1:close], close + 1
        radicand, position = _latex_argument(text, position)
        if index is None:
            out.append(f"sqrt({latex_to_text(radicand)})")
        else:
            out.append(f"root({latex_to_text(radicand)}, {latex_to_text(index)})")
    elif name in _GREEK:
        if out and out[-1][-1:].isalnum():
            out.append(" ")     # x\alpha is x times alpha, not one name "xα"
        out.append(_GREEK[name])
        # \lambda I is two symbols, not one name "λI"; a subscript stays attached.
        ahead = _skip_spaces(text, position)
        if ahead < len(text) and (text[ahead].isalpha() or (
                text[ahead] == "\\" and ahead + 1 < len(text) and text[ahead + 1].isalpha())):
            out.append(" ")
    elif name in _LATEX_TEXT:
        content, position = _latex_argument(text, position)
        out.append(latex_to_text(content).replace(" ", ""))
    elif name in _LATEX_WRAPPERS:
        content, position = _latex_argument(text, position)
        out.append(f"({latex_to_text(content)})")
    elif name in _LATEX_DECORATIONS:
        content, position = _latex_argument(text, position)
        symbol = re.sub(r"[\s()]", "", latex_to_text(content))
        if not re.fullmatch(r"[^\W\d]\w*", symbol):
            raise ExpressionSyntaxError(f"\\{name} only applies to a single symbol")
        out.append(f"{symbol}_{_LATEX_DECORATIONS[name]}")
    elif name == "log" and _skip_spaces(text, position) < len(text) \
            and text[_skip_spaces(text, position)] == "_":
        base_text, position = _read_latex_script(text, _skip_spaces(text, position), "_")
        argument = _latex_function_argument(text, position)
        if argument is None:
            raise ExpressionSyntaxError("\\log_{base} is missing its argument")
        out.append(f"logbase({argument[0]},{latex_to_text(base_text)})")
        position = argument[1]
    elif name in _LATEX_FUNCTIONS:
        position = _latex_function(text, position, name, out)
    else:
        raise ExpressionSyntaxError(f"Unsupported LaTeX command \\{name}")
    return position


def _split_latex_arguments(text: str) -> list[str]:
    arguments, start = [], 0
    depth = 0
    position = 0
    while position < len(text):
        if text[position] == "\\":
            position = _COMMAND.match(text, position).end()
            continue
        character = text[position]
        if character in "({[":
            depth += 1
        elif character in ")}]":
            depth -= 1
        elif character == "," and depth == 0:
            arguments.append(latex_to_text(text[start:position]).strip())
            start = position + 1
        position += 1
    arguments.append(latex_to_text(text[start:]).strip())
    return arguments


def _latex_script(text: str, position: int, out: list) -> int:
    """Handle ^ and _ : x^{1/5}, x^2, x^\\pi, x_{12}, x_i."""
    kind = text[position]
    position += 1
    while position < len(text) and text[position].isspace():
        position += 1
    if position >= len(text):
        raise ExpressionSyntaxError(f"Nothing follows {kind!r} in LaTeX input")

    if kind == "^":
        degree = re.compile(r"\\circ(?![A-Za-z])|\{\s*\\circ\s*\}").match(text, position)
        if degree:
            out.append("*(" + _GREEK["pi"] + "/180)")
            return degree.end()

    plain_number = kind == "^" and _NUMBER_AT.match(text, position)
    if text[position] == "{":
        inner, position = _latex_group(text, position)
        body = latex_to_text(inner)
    elif kind == "^" and text[position] == "(":
        argument = _latex_paren_argument(text, position)
        body, position = latex_to_text(argument[0]), argument[1]
    elif text[position] == "\\":
        parts: list = []
        position = _latex_command(text, position, parts)
        body = "".join(parts)
    elif plain_number:
        body, position = plain_number.group(0), plain_number.end()
    else:
        body, position = text[position], position + 1

    if kind == "^":
        out.append(f"^{body}" if plain_number else f"^({body})")
    else:
        name = re.sub(r"[\s()]", "", body)
        if not re.fullmatch(r"\w+", name):
            raise ExpressionSyntaxError("Subscripts must be letters or digits")
        out.append("_" + name)
    return position


def _split_latex_infix(code: str):
    r"""Split a group at a top-level \over or \choose: ('a', 'over', 'b') or None."""
    depth, position = 0, 0
    while position < len(code):
        character = code[position]
        if character == "\\":
            infix = _LATEX_INFIX.match(code, position)
            if infix and depth == 0:
                return code[:position], infix.group(1), code[infix.end():]
            position = _COMMAND.match(code, position).end()
            continue
        if character == "{":
            depth += 1
        elif character == "}":
            depth -= 1
        position += 1
    return None


def latex_to_text(code: str) -> str:
    infix = _split_latex_infix(code)
    if infix:
        left, kind, right = (latex_to_text(infix[0]), infix[1], latex_to_text(infix[2]))
        return f"(({left})/({right}))" if kind == "over" else _binomial_text(left, right)
    out: list = []
    position = 0
    while position < len(code):
        character = code[position]
        if character == "\\":
            position = _latex_command(code, position, out)
        elif character == "{":
            inner, position = _latex_group(code, position)
            out.append(f"({latex_to_text(inner)})")
        elif character == "}":
            raise ExpressionSyntaxError("Unbalanced '}' in LaTeX input")
        elif character in "^_":
            position = _latex_script(code, position, out)
        elif character == "$":
            position += 1
        elif character == "~":
            out.append(" ")
            position += 1
        else:
            out.append(character)
            position += 1
    return "".join(out)


def _read_latex_script(text: str, position: int, marker: str):
    while position < len(text) and text[position].isspace():
        position += 1
    if position >= len(text) or text[position] != marker:
        raise ExpressionSyntaxError(f"Expected {marker!r} after LaTeX sum/product")
    position += 1
    while position < len(text) and text[position].isspace():
        position += 1
    if position < len(text) and text[position] == "{":
        value, position = _latex_group(text, position)
        return value, position
    match = re.match(r"[A-Za-z]+|[-+]?\d+(?:\.\d+)?", text[position:])
    if not match:
        raise ExpressionSyntaxError("Missing summation/product limit")
    return match.group(0), position + len(match.group(0))


def _expand_latex_sums(code: str) -> str:
    """Convert finite braced or trailing \\sum/\\prod notation to sum()/prod()."""
    output = []
    position = 0
    while position < len(code):
        match = re.match(r"\\(sum|prod)(?![A-Za-z])", code[position:])
        if not match:
            output.append(code[position])
            position += 1
            continue

        operation = match.group(1)
        cursor = position + len(match.group(0))
        scripts = {}
        for _ in range(2):
            while cursor < len(code) and code[cursor].isspace():
                cursor += 1
            if cursor < len(code) and code[cursor] in "_^" and code[cursor] not in scripts:
                marker = code[cursor]
                scripts[marker], cursor = _read_latex_script(code, cursor, marker)
            else:
                break
        if "_" not in scripts or "^" not in scripts:
            raise ExpressionSyntaxError(
                f"Use \\{operation}_{{i=lower}}^{{upper}}{{expression}}"
            )

        while cursor < len(code) and code[cursor].isspace():
            cursor += 1
        if cursor < len(code) and code[cursor] == "{":
            body, cursor = _latex_group(code, cursor)
        else:
            # In standard LaTeX an unbraced summand is one atom; accepting the
            # remaining expression is also convenient in this single-line REPL.
            body = code[cursor:].strip()
            cursor = len(code)
        assignment = re.fullmatch(
            r"\s*([^\W\d]\w*)\s*=\s*(.+?)\s*", scripts["_"], re.DOTALL
        )
        if not assignment:
            raise ExpressionSyntaxError("sum/product lower limit must look like i=1")
        index, lower = assignment.groups()
        body = _expand_latex_sums(body) if "\\" in body else body
        output.append(
            f"{operation}({index},({lower}),({scripts['^']}),({body}))"
        )
        position = cursor
    return "".join(output)


def translate_input(code: str) -> str:
    code = _expand_latex_sums(code)
    code = code.translate(_UNICODE_TABLE)
    code = re.sub(
        r"[⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺]+",
        lambda m: "^(" + m.group(0).translate(_SUPERSCRIPTS) + ")",
        code,
    )
    code = re.sub(r"√\s*(?=\()", "sqrt", code)
    code = re.sub(r"∛\s*(?=\()", "cbrt", code)
    code = re.sub(r"√\s*(\d+(?:\.\d+)?|[^\W\d]\w*)", r"sqrt(\1)", code)
    code = re.sub(r"∛\s*(\d+(?:\.\d+)?|[^\W\d]\w*)", r"cbrt(\1)", code)
    if _LATEX_MARKERS.search(code):
        code = latex_to_text(code)
    code = re.sub(r"(?<!\w)iπ(?!\w)", "i*π", code)
    code = re.sub(r"(?<!\w)πi(?!\w)", "π*i", code)
    return code


def tokenize(code: str) -> list[str]:
    code = translate_input(code)
    tokens = []
    position = 0

    while position < len(code):
        if code[position].isspace():
            position += 1
            continue

        match = TOKEN_PATTERN.match(code, position)

        if not match:
            raise ExpressionSyntaxError(
                f"Unexpected character {code[position]!r} "
                f"at position {position}"
            )

        tokens.append(match.group())
        position = match.end()

    tokens.append("<EOF>")
    return tokens


_FUNCTION_ALIASES = {
    "arcsin": "asin", "arccos": "acos", "arctan": "atan",
    "arcsinh": "asinh", "arsinh": "asinh", "arccosh": "acosh", "arcosh": "acosh",
    "arctanh": "atanh", "artanh": "atanh",
    "arcsec": "asec", "arccsc": "acsc", "arccot": "acot",
    "sgn": "sign", "lg": "log10", "lb": "log2",
}


def _binomial_coefficient(n, k) -> int:
    """C(n, k) for whole numbers n >= k >= 0 (0 when k > n)."""
    n_int, k_int = round(n), round(k)
    if abs(n - n_int) > 1e-9 or abs(k - k_int) > 1e-9 or n_int < 0 or k_int < 0:
        raise ValueError("binom() needs non-negative whole numbers")
    return math.comb(n_int, k_int)


def _round_half_up(value: float) -> float:
    return float(math.floor(value + 0.5))


_PRECISE_TRIG = {"sin", "cos", "tan", "sec", "csc", "cot"}
_PI_CACHE: dict[int, Decimal] = {}


def _cached_pi(digits: int) -> Decimal:
    if digits not in _PI_CACHE:
        if len(_PI_CACHE) >= 8:
            _PI_CACHE.clear()
        _PI_CACHE[digits] = _pi_decimal(digits)
    return _PI_CACHE[digits]


def _decimal_sin_cos(x: Decimal) -> tuple[Decimal, Decimal]:
    """sin(x) and cos(x) at the current Decimal context precision."""
    precision = getcontext().prec
    two_pi = _cached_pi(precision) * 2
    reduced = x - (x / two_pi).to_integral_value() * two_pi      # now in [-pi, pi]
    halvings = 4
    angle = reduced / (2 ** halvings)                            # faster Taylor convergence
    square = angle * angle
    epsilon = Decimal(10) ** -(precision + 2)

    sine = term = angle
    cosine, cos_term = Decimal(1), Decimal(1)
    n = 1
    while abs(term) > epsilon or abs(cos_term) > epsilon:
        term = -term * square / ((n + 1) * (n + 2))
        cos_term = -cos_term * square / (n * (n + 1))
        sine += term
        cosine += cos_term
        n += 2
    for _ in range(halvings):                                    # double-angle formulas
        sine, cosine = 2 * sine * cosine, cosine * cosine - sine * sine
    return sine, cosine


def _precise_trig(name: str, value: "Constant", inexact: bool) -> "Constant":
    """sin/cos/tan/sec/csc/cot of an exact or π/e-derived constant, to PRECISION digits."""
    digits = PRECISION
    # An argument built from the rounded π or e is only good to ~PRECISION digits, so the
    # last few digits of the result are noise: drop them (this is what turns
    # sin(π/6) into exactly 0.5 instead of 0.49999...).
    keep = digits - 3 if inexact else digits
    magnitude = max(0, len(value.numerator.lstrip("-")) - len(value.denominator))
    if magnitude > 20000:
        raise ValueError(f"{name}() argument is too large")
    with localcontext() as ctx:
        ctx.prec = digits + 20 + magnitude
        x = Decimal(value.numerator) / Decimal(value.denominator)
        sine, cosine = _decimal_sin_cos(x)
        if inexact and abs(x) > Decimal("1e-10"):
            noise = Decimal(10) ** -(digits - 3)
            sine = Decimal(0) if abs(sine) < noise else sine
            cosine = Decimal(0) if abs(cosine) < noise else cosine
        try:
            result = {
                "sin": lambda: sine, "cos": lambda: cosine,
                "tan": lambda: sine / cosine, "cot": lambda: cosine / sine,
                "sec": lambda: 1 / cosine, "csc": lambda: 1 / sine,
            }[name]()
        except ArithmeticError:
            raise ValueError(f"{name}({format(float(value), '.15g')}) is not defined") from None
    with localcontext() as ctx:
        ctx.prec = keep
        result = (+result).normalize()
    constant = Constant(format(result, "f"))
    constant.approximate = True
    return constant


# One-argument numeric functions shared by the symbolic parser and the tree parser.
_UNARY_FUNCTIONS = {
    "sin": math.sin, "cos": math.cos, "tan": math.tan,
    "asin": math.asin, "acos": math.acos, "atan": math.atan,
    "sec": lambda v: 1 / math.cos(v),
    "csc": lambda v: 1 / math.sin(v),
    "cot": lambda v: 1 / math.tan(v),
    "asec": lambda v: math.acos(1 / v),
    "acsc": lambda v: math.asin(1 / v),
    "acot": lambda v: math.pi / 2 - math.atan(v),
    "sinh": math.sinh, "cosh": math.cosh, "tanh": math.tanh,
    "asinh": math.asinh, "acosh": math.acosh, "atanh": math.atanh,
    "sech": lambda v: 1 / math.cosh(v),
    "csch": lambda v: 1 / math.sinh(v),
    "coth": lambda v: 1 / math.tanh(v),
    "ln": math.log, "log": math.log10, "log2": math.log2, "log10": math.log10,
    "exp": math.exp,
    "sign": lambda v: (v > 0) - (v < 0),
    "floor": lambda v: float(math.floor(v)),
    "ceil": lambda v: float(math.ceil(v)),
    "round": _round_half_up,
    "trunc": lambda v: float(math.trunc(v)),
}
_EXACT_RESULT_FUNCTIONS = {"floor", "ceil", "round", "trunc", "sign"}
_VARIADIC_FUNCTIONS = {"min": min, "max": max}

_FUNCTION_NAMES = {
    "sqrt", "cbrt", "root", "abs", "mod",
    "sum", "prod", "logbase", "binom", "factorial", "re", "im", "conj",
    *_UNARY_FUNCTIONS, *_FUNCTION_ALIASES, *_VARIADIC_FUNCTIONS,
}


class Parser:
    PRECEDENCE = {
        "+": 10,
        "-": 10,
        "*": 20,
        "/": 20,
        "//": 20,
        "%": 20,
        "**": 30,
        "^": 30,
    }

    def __init__(self, code: str):
        self.tokens = tokenize(code)
        self.position = 0
        self.abs_stack = [0]

    @property
    def current(self):
        return self.tokens[self.position]

    def advance(self):
        token = self.current
        self.position += 1
        return token

    def expect(self, token):
        if self.current != token:
            raise ExpressionSyntaxError(
                f"Expected {token!r}, got {self.current!r}"
            )
        return self.advance()

    def starts_atom(self, token):
        if token == "|":
            return self.abs_stack[-1] == 0
        return (
            token == "("
            or token == "<EOF>" and False
            or token not in {
                "+", "-", "*", "/", "//",
                "%", "**", "^", ")", ",", "<EOF>"
            }
        )

    def parse(self):
        if self.current == "<EOF>":
            raise ExpressionSyntaxError("Empty expression")

        result = self.expression(0)

        if self.current != "<EOF>":
            raise ExpressionSyntaxError(
                f"Unexpected token {self.current!r}"
            )

        if isinstance(result, Quotient):
            return simplify_abs(result)

        return simplify_abs(_to_expression(result))

    def expression(self, min_precedence=0):
        left = self.prefix()

        while True:
            token = self.current

            # Postfix factorial and percentage. A percent followed by another
            # operand remains the binary modulo operator.
            if token == "!":
                self.advance()
                left = factorial_of(left)
                continue
            if token == "%" and self.position + 1 < len(self.tokens) and self.tokens[self.position + 1] in (
                "<EOF>", ")", ",", "+", "-", "*", "/", "^", "**", "!"
            ):
                self.advance()
                left = left / Constant(100)
                continue

            implicit = self.starts_atom(token)

            if implicit:
                operator = "*"
                precedence = self.PRECEDENCE["*"]
            else:
                operator = token
                precedence = self.PRECEDENCE.get(operator, -1)

            if precedence < min_precedence:
                break

            if not implicit:
                self.advance()

            next_min = (
                precedence
                if operator in ("**", "^")
                else precedence + 1
            )

            right = self.expression(next_min)

            left = self.apply_operator(
                left, operator, right
            )

        return left

    def prefix(self):
        token = self.advance()

        if token == "+":
            return self.expression(25)

        if token == "-":
            return -self.expression(25)

        if token == "(":
            self.abs_stack.append(0)
            result = self.expression()
            self.expect(")")
            self.abs_stack.pop()
            return result

        if token == "|":
            self.abs_stack[-1] += 1
            inner = self.expression()
            self.expect("|")
            self.abs_stack[-1] -= 1
            return absolute_value(inner)

        if token == "<EOF>" or token == ")":
            raise ExpressionSyntaxError(
                "Unexpected end of expression"
            )

        if re.fullmatch(
            r"(?:\d+(?:\.\d*)?|\.\d+)", token
        ):
            return Constant(token)

        if re.fullmatch(r"[^\W\d]\w*", token):
            name_lower = token.lower()
            if self.current == "(":
                if name_lower in _FUNCTION_NAMES or name_lower in FUNCTIONS:
                    self.advance()
                    self.abs_stack.append(0)
                    arguments = []
                    if self.current != ")":
                        arguments.append(self.expression())
                        while self.current == ",":
                            self.advance()
                            arguments.append(self.expression())
                    self.expect(")")
                    self.abs_stack.pop()

                    return apply_function(name_lower, arguments)
            return Variable(token)

        raise ExpressionSyntaxError(
            f"Unexpected token {token!r}"
        )

    @staticmethod
    def apply_operator(left, operator, right):
        operations = {
            "+": lambda: left + right,
            "-": lambda: left - right,
            "*": lambda: left * right,
            "/": lambda: left / right,
            "//": lambda: left // right,
            "%": lambda: left % right,
            "**": lambda: power(left, right),
            "^": lambda: power(left, right),
        }

        try:
            return operations[operator]()
        except KeyError:
            raise ExpressionSyntaxError(
                f"Unknown operator {operator!r}"
            )
        except TypeError as exc:
            if operator in ("**", "^"):
                raise ExpressionSyntaxError(
                    "exponents must be constant numbers (e.g. x^2, x^0.2, x^(1/3))"
                ) from exc
            raise


def parse_expression(code: str) -> Expression:
    return Parser(code).parse()


# ---------------------------------------------------------------------------
# Absolute value: |expression|
# ---------------------------------------------------------------------------

_ABS_ARGUMENTS: dict = {}


def abs_argument(name):
    return _ABS_ARGUMENTS.get(name)


def _display_name(name):
    argument = _ABS_ARGUMENTS.get(name)
    return name if argument is None else f"|{argument}|"


def _display_factor(name, exponent):
    shown = _display_name(name)
    info = _ATOMS.get(name)
    if exponent != 1 and info is not None and info[0] == "pow":
        return f"({shown})"
    return shown


def _canonical_text(expression) -> str:
    global MODE
    saved, MODE = MODE, "default"
    try:
        return str(expression)
    finally:
        MODE = saved


def _abs_atom_name(expression) -> str:
    name = f"|{_canonical_text(expression)}|"
    _ABS_ARGUMENTS.setdefault(name, expression)
    return name


def _is_even_integer(power) -> bool:
    return isinstance(power, int) and power % 2 == 0


def _depends_on(expression, name) -> bool:
    for variable in expression.variables:
        if variable == name:
            return True
        argument = _ABS_ARGUMENTS.get(variable)
        if argument is not None and _depends_on(argument, name):
            return True
        if variable in _ATOMS and _atom_depends_on(variable, name):
            return True
    return False


def absolute_value(value):
    if isinstance(value, Quotient):
        return divide(absolute_value(value.numerator), absolute_value(value.denominator))

    expression = _to_expression(value)
    if expression is NotImplemented:
        raise TypeError("cannot take the absolute value of this operand")
    if not expression.terms:
        return expression

    if len(expression.terms) == 1:
        term = expression.terms[0]
        result = Expression([Term(abs(term.coefficient))])
        for name, power in term.variables.items():
            exponent = power if isinstance(power, Constant) else Constant(power)
            # A real fractional power with an even denominator is defined only
            # for a non-negative base; an even numerator also makes the result
            # non-negative. In either case the outer absolute value is redundant.
            nonnegative_power = (
                exponent.is_integer and _is_even_integer(int(exponent.numerator))
                or not exponent.is_integer and (
                    int(exponent.denominator) % 2 == 0
                    or int(exponent.numerator.lstrip("-")) % 2 == 0
                )
            )
            if name in _ABS_ARGUMENTS or nonnegative_power:
                factor = Term(Constant(1), {name: power})
            else:
                atom = _abs_atom_name(Expression([Term(Constant(1), {name: 1})]))
                factor = Term(Constant(1), {atom: power})
            result = result * Expression([factor])
        return result

    key = _lex_key(sorted(expression.variables))
    ordered = sorted(expression.terms, key=key, reverse=True)
    if ordered[0].coefficient.sign == "negative":
        ordered = [-term for term in ordered]
    return Expression([Term(Constant(1), {_abs_atom_name(Expression(ordered)): 1})])


def simplify_abs(value):
    if isinstance(value, Quotient):
        return divide(simplify_abs(value.numerator), simplify_abs(value.denominator))
    if not isinstance(value, Expression) or not any(
        name in _ABS_ARGUMENTS for name in value.variables
    ):
        return value

    result = Expression([])
    for term in value.terms:
        kept = {
            name: power for name, power in term.variables.items()
            if not (name in _ABS_ARGUMENTS and _is_even_integer(power))
        }
        piece = Expression([Term(term.coefficient, kept)])
        for name, power in term.variables.items():
            if name in _ABS_ARGUMENTS and _is_even_integer(power):
                piece = piece * (simplify_abs(_ABS_ARGUMENTS[name]) ** Constant(power))
        result = result + piece
    return result


def _substitute_variable(expression, name, replacement):
    return _substitute_variables(expression, {name: replacement})


def _solve_absolute(expression):
    atom = sorted(name for name in expression.variables if name in _ABS_ARGUMENTS)[0]
    argument = _ABS_ARGUMENTS[atom]
    found, variable = {}, None

    for sign in (1, -1):
        replaced = _substitute_variable(
            expression, atom, argument if sign > 0 else -argument
        )
        if isinstance(replaced, Expression) and not replaced.terms:
            raise ValueError(
                "Infinite number of solutions "
                f"(whenever {argument} {'>=' if sign > 0 else '<='} 0)"
            )
        if not replaced.variables:
            continue
        try:
            solution = replaced.solve()
        except ValueError as error:
            if str(error).startswith("No "):
                continue
            raise
        if len(solution) != 1:
            raise NotImplementedError("absolute values in systems are not supported")
        ((name, roots),) = solution.items()
        variable = name
        for root in roots:
            if isinstance(root, complex):
                if abs(root.imag) > 1e-9:
                    continue
                number = root.real
            else:
                number = float(root)
            side = argument.evaluate({name: number})
            if side >= -1e-9 if sign > 0 else side <= 1e-9:
                found[round(number, 9)] = root

    if not found:
        raise ValueError("No real solutions")
    return {variable: [found[key] for key in sorted(found)]}


def _integrate_abs_term(term, name):
    dependent = [
        atom for atom in term.variables
        if atom in _ABS_ARGUMENTS and _depends_on(_ABS_ARGUMENTS[atom], name)
    ]
    plain_dependence = name in term.variables or any(
        atom in _ABS_ARGUMENTS and atom not in dependent
        and _depends_on(_ABS_ARGUMENTS[atom], name)
        for atom in term.variables
    )
    if len(dependent) != 1 or plain_dependence:
        raise NotImplementedError(
            "integration of absolute values is supported only for c*|a*x + b|^p"
        )
    atom = dependent[0]
    argument = _ABS_ARGUMENTS[atom]
    slope = argument.differentiate(name)
    if len(slope.terms) != 1 or slope.terms[0].variables:
        raise NotImplementedError(
            "integration of absolute values is supported only when the "
            "expression inside |...| is linear in the variable"
        )
    k = slope.terms[0].coefficient
    power = Constant(term.variables[atom])
    if (power + Constant(1)).is_zero:
        raise NotImplementedError("the integral of 1/|u| is not supported")
    scaled = Term(term.coefficient / (k * (power + Constant(1))), term.variables)
    return Expression([scaled]) * argument


# ---------------------------------------------------------------------------
# Symbolic atoms: x^x, 2^x, e^(i*pi), sin(x), ln(x + 1), (x + 1)^(1/2) ...
#
# An Expression is a sum of monomials, so anything that is not a polynomial in the
# variables (a variable exponent, a function of a variable, a root of a sum) is kept as
# one opaque "atom" that behaves like a variable named by its own text.  The atom
# remembers its parts, so that assigning a value later (`let x = 2`) rebuilds it and
# folds it back into a plain number.
# ---------------------------------------------------------------------------

_ATOMS: dict[str, tuple] = {}

# The engine points this at its own set of predefined names (pi, e, i ...), so that
# `ln(e)` is 1 only while `e` still means Euler's number.
BUILTIN_NAMES: set = set()
_IMAGINARY = "i"


def imaginary_active() -> bool:
    """True while `i` is the imaginary unit (the user has not taken the name)."""
    return _IMAGINARY in BUILTIN_NAMES


def atom_info(name):
    return _ATOMS.get(name)


def _simple_text(text: str) -> bool:
    return re.fullmatch(r"[^\W\d]\w*|\d+(?:\.\d+)?|[^\W\d]\w*\([^()]*\)", text) is not None


def _wrap_text(text: str) -> str:
    return text if _simple_text(text) else f"({text})"


def _operand(value):
    return value if isinstance(value, Quotient) else _to_expression(value)


def _register_atom(name: str, info: tuple) -> "Expression":
    _ATOMS.setdefault(name, info)
    return Expression([Term(Constant(1), {name: 1})])


def _atom_children(name: str) -> list:
    info = _ATOMS.get(name)
    if info is None:
        return []
    return [info[1], info[2]] if info[0] == "pow" else list(info[2])


def _atom_depends_on(name: str, variable: str) -> bool:
    return any(_depends_on(child, variable) for child in _atom_children(name))


def power(base, exponent):
    """``base ** exponent`` where the exponent may itself be a variable or a sum."""
    exponent_constant = _constant_value(exponent)
    if exponent_constant is not None:
        if isinstance(base, Variable):
            base = _to_expression(base)
        try:
            return base ** exponent_constant
        except ValueError as error:
            message = str(error)
            if "fractional powers" not in message:
                raise
        except TypeError:
            pass
    base_expression, exponent_expression = _operand(base), _operand(exponent)
    if NotImplemented in (base_expression, exponent_expression):
        raise ExpressionSyntaxError("cannot raise these operands to a power")
    base_value = _constant_value(base_expression)
    if base_value is not None and base_value == 1:
        return Expression([Term(Constant(1))])
    euler = _euler_power(base_value, exponent_expression)
    if euler is not None:
        return euler
    name = (f"{_wrap_text(_canonical_text(base_expression))}"
            f"^{_wrap_text(_canonical_text(exponent_expression))}")
    return _register_atom(name, ("pow", base_expression, exponent_expression))


def _euler_power(base_value, exponent):
    """e^(a + b*i) = e^a (cos b + i sin b) once `e` and `b` are numbers."""
    if (base_value is None or isinstance(exponent, Quotient) or not imaginary_active()
            or abs(float(base_value) - math.e) > 1e-9):
        return None
    real, imaginary = Constant(0), Constant(0)
    for term in exponent.terms:
        if not term.variables:
            real = real + term.coefficient
        elif term.variables == {_IMAGINARY: 1}:
            imaginary = imaginary + term.coefficient
        else:
            return None
    if imaginary.is_zero:
        return None
    cosine = _precise_trig("cos", imaginary, True)
    sine = _precise_trig("sin", imaginary, True)
    scale = base_value ** real
    return (Expression([Term(cosine), Term(sine, {_IMAGINARY: 1})])
            * Expression([Term(scale)]))


def function_atom(name: str, arguments) -> "Expression":
    operands = tuple(_operand(argument) for argument in arguments)
    text = f"{name}({', '.join(_canonical_text(argument) for argument in operands)})"
    return _register_atom(text, ("fn", name, operands))


def rebuild_atom(name: str, transform):
    """Rebuild an atom with every part passed through `transform` (variable substitution)."""
    kind, *parts = _ATOMS[name]
    if kind == "pow":
        return _operand(power(transform(parts[0]), transform(parts[1])))
    function, operands = parts
    return _operand(apply_function(function, [transform(operand) for operand in operands]))


def _evaluate_atom(name: str, values):
    kind, *parts = _ATOMS[name]
    if kind == "pow":
        base, exponent = parts[0].evaluate(values), parts[1].evaluate(values)
        if isinstance(base, complex) or isinstance(exponent, complex):
            return complex(base) ** complex(exponent)
        return _real_power(base, exponent)
    function, operands = parts
    args = [operand.evaluate(values) for operand in operands]
    if function == "logbase":
        return math.log(args[0], args[1])
    if function == "binom":
        return float(_binomial_coefficient(args[0], args[1]))
    if function == "factorial":
        return math.gamma(args[0] + 1)
    if function == "mod":
        return args[0] % args[1]
    if function in _VARIADIC_FUNCTIONS:
        return _VARIADIC_FUNCTIONS[function](args)
    return _UNARY_FUNCTIONS[function](args[0])


def _differentiate_atom(name: str, variable: str):
    """d(atom)/d(variable): a power by the general rule, a function through the tree."""
    kind, *parts = _ATOMS[name]
    if kind == "pow":
        base, exponent = parts
        atom = Expression([Term(Constant(1), {name: 1})])
        d_exponent = exponent.differentiate(variable) if _depends_on(exponent, variable) else None
        d_base = base.differentiate(variable) if _depends_on(base, variable) else None
        if d_base is None:      # k^g(x): k^g * ln(k) * g'
            return atom * apply_function("ln", [base]) * d_exponent
        if d_exponent is None:  # f(x)^k: k * f^(k-1) * f'
            lowered = power(base, exponent - Expression([Term(Constant(1))]))
            return lowered * exponent * d_base
        # f(x)^g(x): f^g * (g' ln f + g f' / f)
        inner = d_exponent * apply_function("ln", [base]) + divide(exponent * d_base, base)
        return atom * inner
    try:
        derivative = parse_tree(name).differentiate(variable).simplify()
        return parse_expression(str(derivative))
    except (ExpressionSyntaxError, NotImplementedError, ValueError, TypeError) as error:
        raise NotImplementedError(f"cannot differentiate {name} with respect to {variable}") from error


def _linear_in(expression, variable):
    """(slope, intercept) when `expression` is slope*variable + intercept, else None."""
    if isinstance(expression, Quotient):
        return None
    slope = expression.differentiate(variable)
    if isinstance(slope, Quotient) or _depends_on(slope, variable):
        return None
    return slope, expression - slope * Expression([Term(Constant(1), {variable: 1})])


_ANTIDERIVATIVES = {
    "sin": ("cos", -1), "cos": ("sin", 1), "sinh": ("cosh", 1), "cosh": ("sinh", 1),
    "exp": ("exp", 1),
}


def _integrate_atom_term(term, variable):
    """Integrate c * f(a*x + b) or c * k^(a*x + b); anything else is not supported."""
    dependent = [atom for atom in term.variables if atom in _ATOMS
                 and _atom_depends_on(atom, variable)]
    plain = variable in term.variables
    unsupported = NotImplementedError(
        "integration of " + ", ".join(dependent) + " is not supported")
    if len(dependent) != 1 or plain or term.variables[dependent[0]] != 1:
        raise unsupported
    atom = dependent[0]
    kind, *parts = _ATOMS[atom]
    rest = Expression([Term(term.coefficient, {k: v for k, v in term.variables.items() if k != atom})])
    if kind == "fn" and parts[0] in _ANTIDERIVATIVES and len(parts[1]) == 1:
        linear = _linear_in(parts[1][0], variable)
        if linear is None:
            raise unsupported
        target, sign = _ANTIDERIVATIVES[parts[0]]
        result = function_atom(target, [parts[1][0]]) * rest * Constant(sign)
        return divide(result, linear[0])
    if kind == "pow" and not _depends_on(parts[0], variable):
        linear = _linear_in(parts[1], variable)
        if linear is None:
            raise unsupported
        log_base = apply_function("ln", [parts[0]])
        scale = _constant_value(linear[0] * log_base)
        if scale is not None and getattr(scale, "approximate", False):
            inverse = Constant(format(1 / float(scale), ".15g"))
            inverse.approximate = True
            return Expression([Term(inverse, {atom: 1})]) * rest
        return divide(Expression([Term(Constant(1), {atom: 1})]) * rest, linear[0] * log_base)
    raise unsupported


def _solve_numeric(expression, *others):
    """Numerically find the real roots of one equation in one variable (atoms present)."""
    if others:
        raise ValueError("systems of equations containing x^x, sin(x), ... are not supported")
    names = set()

    def collect(value):
        for name in value.variables:
            if name in _ATOMS:
                for child in _atom_children(name):
                    collect(child)
            elif name not in _ABS_ARGUMENTS:
                names.add(name)
            else:
                collect(_ABS_ARGUMENTS[name])
    collect(expression)
    if len(names) != 1:
        raise ValueError("an equation with x^x, sin(x), ... can only be solved for one variable")
    (variable,) = names

    def f(x):
        try:
            value = expression.evaluate({variable: x})
        except (ValueError, ZeroDivisionError, OverflowError):
            return None
        return value if isinstance(value, float) and math.isfinite(value) else None

    roots, steps, low, high = [], 4000, -10.0, 10.0
    previous_x, previous = low, f(low)
    for index in range(1, steps + 1):
        x = low + (high - low) * index / steps
        value = f(x)
        if previous is not None and value is not None:
            if value == 0:
                roots.append(x)
            elif previous * value < 0:
                lo, hi, f_lo = previous_x, x, previous
                for _ in range(100):
                    mid = (lo + hi) / 2
                    f_mid = f(mid)
                    if f_mid is None:
                        break
                    if f_lo * f_mid <= 0:
                        hi = mid
                    else:
                        lo, f_lo = mid, f_mid
                root = (lo + hi) / 2
                if abs(f(root) or 0.0) < 1e-6 * max(1.0, abs(root)):
                    roots.append(root)
        previous_x, previous = x, value
    unique = []
    for root in sorted(roots):
        if not unique or abs(root - unique[-1]) > 1e-7:
            unique.append(root)
    if not unique:
        raise ValueError("No real solutions found between -10 and 10")
    constants = []
    for root in unique:
        constant = Constant(format(round(root, 10), ".12g"))
        constant.approximate = True
        constants.append(constant)
    return {variable: constants}


def apply_function(name, arguments):
    """Apply the named function to parsed arguments, keeping it symbolic when it must."""
    name_lower = name.lower()
    if name_lower in ("sqrt", "cbrt", "root"):
        if name_lower == "root":
            if len(arguments) != 2:
                raise ExpressionSyntaxError("root() expects 2 arguments")
            degree_term = _to_term(arguments[1])
            if degree_term is None or degree_term.variables or not degree_term.coefficient.is_integer:
                # a symbolic degree: root(a, n) is a^(1/n)
                return power(arguments[0], divide(Expression([Term(Constant(1))]),
                                                  _operand(arguments[1])))
            degree = int(degree_term.coefficient.int)
        else:
            degree = 2 if name_lower == "sqrt" else 3
        argument = arguments[0]
        constant = _constant_value(argument)
        if (constant is not None and constant.sign == "negative" and degree == 2
                and imaginary_active()):
            return Expression([Term(_root_constant(abs(constant), 2), {_IMAGINARY: 1})])
        try:
            return _apply_symbolic_function(name_lower, argument, degree if name_lower == "root" else None)
        except TypeError:
            return power(argument, Constant(1, degree))
    elif name_lower in ("re", "im", "conj"):
        if len(arguments) != 1:
            raise ExpressionSyntaxError(f"{name_lower}() expects 1 argument")
        real, imaginary = split_complex(arguments[0])
        if name_lower == "re":
            return real
        if name_lower == "im":
            return imaginary
        return real - imaginary * Expression([Term(Constant(1), {_IMAGINARY: 1})])
    elif name_lower == "abs":
        if len(arguments) != 1:
            raise ExpressionSyntaxError("abs() expects 1 argument")
        real, imaginary = split_complex(arguments[0])
        if imaginary_active() and _IMAGINARY in _operand(arguments[0]).variables:
            # |a + b i| = sqrt(a^2 + b^2)
            return apply_function("sqrt", [real * real + imaginary * imaginary])
        return absolute_value(arguments[0])
    elif name_lower in ("sum", "prod"):
        if len(arguments) != 4:
            raise ExpressionSyntaxError(
                f"{name_lower}() expects (index, lower, upper, expression)"
            )
        index = arguments[0]
        if not isinstance(index, Variable):
            raise ExpressionSyntaxError("summation index must be a variable")
        lower = _constant_value(arguments[1])
        upper = _constant_value(arguments[2])
        if lower is None or upper is None or not lower.is_integer or not upper.is_integer:
            raise ExpressionSyntaxError("summation bounds must be integer constants")
        lo = int(lower.numerator)
        hi = int(upper.numerator)
        if abs(hi - lo) > 10000:
            raise ExpressionSyntaxError("sum/product range is limited to 10001 terms")
        body = _to_expression(arguments[3])
        result = Expression([Term(Constant(1))]) if name_lower == "prod" else Expression([])
        step = 1 if hi >= lo else -1
        for n in range(lo, hi + step, step):
            term = _substitute_variable(body, index.variable, Expression([Term(Constant(n))]))
            result = result + term if name_lower == "sum" else result * term
        return result
    elif name_lower == "logbase":
        if len(arguments) != 2:
            raise ExpressionSyntaxError("logbase() expects (value, base)")
        value = _constant_value(arguments[0])
        base = _constant_value(arguments[1])
        if value is None or base is None:
            return function_atom("logbase", arguments)
        result = Constant(format(math.log(float(value), float(base)), ".15g"))
        result.approximate = True
        return result
    elif name_lower == "binom":
        if len(arguments) != 2:
            raise ExpressionSyntaxError("binom() expects 2 arguments")
        n_value, k_value = (_constant_value(argument) for argument in arguments)
        if n_value is None or k_value is None:
            return function_atom("binom", arguments)
        return Constant(str(_binomial_coefficient(float(n_value), float(k_value))))
    elif name_lower == "factorial":
        if len(arguments) != 1:
            raise ExpressionSyntaxError("factorial() expects 1 argument")
        return factorial_of(arguments[0])
    elif name_lower == "mod":
        if len(arguments) != 2:
            raise ExpressionSyntaxError("mod() expects 2 arguments")
        left, right = (_constant_value(argument) for argument in arguments)
        if left is None or right is None:
            return function_atom("mod", arguments)
        return left % right
    elif name_lower in _VARIADIC_FUNCTIONS:
        if len(arguments) < 2:
            raise ExpressionSyntaxError(f"{name_lower}() expects at least 2 arguments")
        values = [_constant_value(argument) for argument in arguments]
        if any(value is None for value in values):
            return function_atom(name_lower, arguments)
        result = Constant(format(
            _VARIADIC_FUNCTIONS[name_lower](float(value) for value in values),
            ".15g",
        ))
        result.approximate = True
        return result
    elif name_lower in _UNARY_FUNCTIONS or name_lower in _FUNCTION_ALIASES:
        name_lower = _FUNCTION_ALIASES.get(name_lower, name_lower)
        if len(arguments) != 1:
            raise ExpressionSyntaxError(f"{name_lower}() expects 1 argument")
        value = _constant_value(arguments[0])
        inexact_argument = bool(getattr(value, "approximate", False))
        if value is None:
            # Resolve the built-in exact constants pi/e before
            # deciding that a function argument is symbolic.
            candidate = _to_expression(arguments[0])
            if (candidate is not NotImplemented and candidate.variables
                    and candidate.variables <= {"pi", "π", "e"}):
                for constant_name in tuple(candidate.variables):
                    factory = pi_constant if constant_name in (
                        "pi", "π") else e_constant
                    candidate = _substitute_variable(
                        candidate, constant_name,
                        Expression([Term(factory())])
                    )
                value = _constant_value(candidate)
                inexact_argument = True
        if value is None:
            if (name_lower == "ln" and "e" in BUILTIN_NAMES
                    and not isinstance(arguments[0], Quotient)
                    and _to_expression(arguments[0]) == Expression([Term(Constant(1), {"e": 1})])):
                return Expression([Term(Constant(1))])
            return function_atom(name_lower, arguments)
        if name_lower in _PRECISE_TRIG:
            return _precise_trig(name_lower, value, inexact_argument)
        x = float(value)
        try:
            computed = _UNARY_FUNCTIONS[name_lower](x)
        except (ValueError, ZeroDivisionError, OverflowError) as exc:
            raise ValueError(f"{name_lower}({format(x, '.15g')}) is not defined") from exc
        result = Constant(format(computed, ".15g"))
        result.approximate = name_lower not in _EXACT_RESULT_FUNCTIONS
        return result
    elif name_lower in FUNCTIONS:
        params, body = FUNCTIONS[name_lower]
        if len(arguments) != len(params):
            raise ExpressionSyntaxError(
                f"function {name} expects {len(params)} argument(s), got {len(arguments)}"
            )
        arg_exprs = [_to_expression(arg) for arg in arguments]
        subst_env = {param: arg_expr for param, arg_expr in zip(params, arg_exprs)}
        return _substitute_variables(body, subst_env)
    raise ExpressionSyntaxError(f"Unknown function {name!r}")


def split_complex(value):
    """(real part, imaginary part) of an expression written with the unit i."""
    value = _operand(value)
    if isinstance(value, Quotient):
        return value, Expression([])
    real = Expression([term for term in value.terms if _IMAGINARY not in term.variables])
    imaginary = Expression([
        Term(term.coefficient, {k: v for k, v in term.variables.items() if k != _IMAGINARY})
        for term in value.terms if _IMAGINARY in term.variables
    ])
    return real, imaginary


def factorial_of(value):
    """Evaluate integer factorials exactly and extend real values with Gamma."""
    constant = _constant_value(value)
    if constant is None:
        return function_atom("factorial", [value])
    if constant.is_integer:
        n = int(constant.numerator)
        if n < 0 or n > 10000:
            raise ExpressionSyntaxError("factorial supports integers from 0 to 10000")
        return Expression([Term(Constant(str(math.factorial(n))))])

    try:
        result = math.gamma(float(constant) + 1)
    except ValueError as exc:
        raise ExpressionSyntaxError("factorial is undefined at this value") from exc
    except OverflowError as exc:
        raise ExpressionSyntaxError("decimal factorial exceeds the numeric range") from exc
    if not math.isfinite(result):
        raise ExpressionSyntaxError("decimal factorial exceeds the numeric range")
    if result == 0:
        raise ExpressionSyntaxError("decimal factorial underflows the numeric range")

    result_text = format(Decimal(format(result, ".15g")), "f")
    return Expression([Term(Constant(result_text))])



# ---------------------------------------------------------------------------
# Rational functions: polynomial division, Quotient and Antiderivative
# ---------------------------------------------------------------------------

def _is_polynomial(expression) -> bool:
    return all(
        isinstance(power, int) and power >= 0
        for term in expression.terms
        for power in term.variables.values()
    )


def _lex_key(variables):
    return lambda term: tuple(term.variables.get(v, 0) for v in variables)


def _polynomial_divmod(numerator, denominator):
    if not denominator.terms:
        raise ZeroDivisionError("polynomial division by zero")
    variables = sorted(numerator.variables | denominator.variables)
    key = _lex_key(variables)
    lead = max(denominator.terms, key=key)
    lead_key = key(lead)

    quotient, remainder, work = [], [], numerator
    while work.terms:
        top = max(work.terms, key=key)
        if all(a >= b for a, b in zip(key(top), lead_key)):
            factor = top / lead
            quotient.append(factor)
            work = work - Expression([factor]) * denominator
        else:
            remainder.append(top)
            work = work - Expression([top])
    return Expression(quotient), Expression(remainder)


def _polynomial_gcd(a, b):
    while b.terms:
        a, b = b, _polynomial_divmod(a, b)[1]
    if not a.terms:
        return a
    variables = sorted(a.variables)
    lead = max(a.terms, key=_lex_key(variables))
    return a / Term(lead.coefficient)


def _normalise_scale(numerator, denominator):
    lcm = 1
    for term in denominator.terms:
        d = int(term.coefficient.denominator)
        lcm = lcm * d // math.gcd(lcm, d)
    divisor = 0
    for term in denominator.terms:
        scaled = int(term.coefficient.int) * (lcm // int(term.coefficient.denominator))
        divisor = math.gcd(divisor, scaled)
    variables = sorted(denominator.variables | numerator.variables)
    lead = max(denominator.terms, key=_lex_key(variables))
    sign = -1 if lead.coefficient.sign == "negative" else 1
    factor = Constant(str(sign * lcm), str(divisor))
    return numerator * factor, denominator * factor


def _simplify_fraction(numerator, denominator):
    if not _is_polynomial(numerator) or not _is_polynomial(denominator):
        return numerator, denominator

    one = Expression([Term(Constant(1))])
    if not numerator.terms:
        return numerator, one

    quotient, remainder = _polynomial_divmod(numerator, denominator)
    if not remainder.terms:
        return quotient, one

    if len(numerator.variables | denominator.variables) == 1:
        common = _polynomial_gcd(numerator, denominator)
        if common.variables:
            numerator = _polynomial_divmod(numerator, common)[0]
            denominator = _polynomial_divmod(denominator, common)[0]

    return _normalise_scale(numerator, denominator)


def divide(numerator, denominator):
    if isinstance(numerator, Quotient) or isinstance(denominator, Quotient):
        return _quotient_operand(numerator) / _quotient_operand(denominator)

    numerator = _to_expression(numerator)
    denominator = _to_expression(denominator)
    if numerator is NotImplemented or denominator is NotImplemented:
        raise TypeError("cannot divide these operands")
    if not denominator.terms:
        raise ZeroDivisionError("division by zero")
    if len(denominator.terms) == 1:
        return numerator / denominator.terms[0]

    numerator, denominator = _simplify_fraction(numerator, denominator)
    if len(denominator.terms) == 1:
        return numerator / denominator.terms[0]
    return Quotient(numerator, denominator)


def _quotient_operand(value):
    if isinstance(value, Quotient):
        return value
    expression = _to_expression(value)
    if expression is NotImplemented:
        return NotImplemented
    return Quotient(expression, Expression([Term(Constant(1))]))


class Quotient:
    def __init__(self, numerator, denominator):
        self.numerator = _to_expression(numerator)
        self.denominator = _to_expression(denominator)
        if self.numerator is NotImplemented or self.denominator is NotImplemented:
            raise TypeError("a Quotient needs Expression-like parts")
        if not self.denominator.terms:
            raise ZeroDivisionError("division by zero")

    @property
    def variables(self):
        return self.numerator.variables | self.denominator.variables

    def __add__(self, other):
        other = _quotient_operand(other)
        if other is NotImplemented:
            return NotImplemented
        return divide(
            self.numerator * other.denominator + other.numerator * self.denominator,
            self.denominator * other.denominator,
        )

    __radd__ = __add__

    def __neg__(self):
        return Quotient(-self.numerator, self.denominator)

    def __pos__(self):
        return self

    def __sub__(self, other):
        other = _quotient_operand(other)
        return NotImplemented if other is NotImplemented else self + (-other)

    def __rsub__(self, other):
        other = _quotient_operand(other)
        return NotImplemented if other is NotImplemented else other + (-self)

    def __mul__(self, other):
        other = _quotient_operand(other)
        if other is NotImplemented:
            return NotImplemented
        return divide(
            self.numerator * other.numerator,
            self.denominator * other.denominator,
        )

    __rmul__ = __mul__

    def __truediv__(self, other):
        other = _quotient_operand(other)
        if other is NotImplemented:
            return NotImplemented
        if not other.numerator.terms:
            raise ZeroDivisionError("division by zero")
        return divide(
            self.numerator * other.denominator,
            self.denominator * other.numerator,
        )

    def __rtruediv__(self, other):
        other = _quotient_operand(other)
        return NotImplemented if other is NotImplemented else other / self

    def __pow__(self, other, modulo=None):
        exponent = _constant_value(other)
        if modulo is not None or exponent is None:
            return NotImplemented
        if not exponent.is_integer:
            raise ValueError("fractional powers of rational functions are not supported")
        if exponent.is_zero:
            return Expression([Term(Constant(1))])
        count = Constant(exponent.int)
        top, bottom = self.numerator ** count, self.denominator ** count
        return divide(bottom, top) if exponent.sign == "negative" else divide(top, bottom)

    def __eq__(self, other):
        other = _quotient_operand(other)
        if other is NotImplemented:
            return NotImplemented
        return (self.numerator * other.denominator
                == other.numerator * self.denominator)

    __hash__ = None

    def evaluate(self, values=None, **named):
        top = self.numerator.evaluate(values, **named)
        bottom = self.denominator.evaluate(values, **named)
        if bottom == 0:
            raise ZeroDivisionError("the denominator is zero at this point")
        return top / bottom

    def differentiate(self, variable="x"):
        n, d = self.numerator, self.denominator
        return divide(
            n.differentiate(variable) * d - n * d.differentiate(variable),
            d * d,
        )

    diff = differentiate

    def integrate(self, variable="x"):
        name = variable.variable if isinstance(variable, Variable) else variable
        return _integrate_rational(self, name)

    def solve(self):
        if not self.numerator.variables:
            raise ValueError("No solutions")
        return self.numerator.solve()

    def __str__(self):
        top = str(self.numerator)
        if len(self.numerator.terms) > 1 or "/" in top:
            top = f"({top})"
        bottom = str(self.denominator)
        if not re.fullmatch(r"\d+(?:\.\d+)?|[A-Za-z_]\w*(?:\^\S+)?", bottom):
            bottom = f"({bottom})"
        return f"{top}/{bottom}"

    def __repr__(self):
        return f"Quotient({self})"


def _coefficient_list(expression, variable):
    coefficients = {}
    for term in expression.terms:
        if set(term.variables) - {variable}:
            raise NotImplementedError(
                f"only rational functions of the single variable {variable!r} "
                "can be integrated"
            )
        power = term.variables.get(variable, 0)
        if not isinstance(power, int) or power < 0:
            raise NotImplementedError(
                "integration of rational functions needs non-negative "
                "integer powers"
            )
        coefficients[power] = coefficients.get(power, Constant(0)) + term.coefficient
    degree = max(coefficients, default=0)
    return [coefficients.get(i, Constant(0)) for i in range(degree + 1)]


def _divisors(n: int):
    found = set()
    i = 1
    while i * i <= n:
        if n % i == 0:
            found.update((i, n // i))
        i += 1
    return sorted(found)


def _deflate(poly, root):
    high = poly[::-1]
    out = [high[0]]
    for coefficient in high[1:]:
        out.append(coefficient + out[-1] * root)
    return out[:-1][::-1], out[-1]


def _find_rational_root(poly):
    lcm = 1
    for c in poly:
        d = int(c.denominator)
        lcm = lcm * d // math.gcd(lcm, d)
    ints = [int(c.numerator) * (lcm // int(c.denominator)) for c in poly]
    constant, leading = abs(ints[0]), abs(ints[-1])
    if constant > 10 ** 12 or leading > 10 ** 12:
        return None
    degree = len(ints) - 1
    for q in _divisors(leading):
        for p in _divisors(constant):
            for sign in (1, -1):
                signed = sign * p
                if sum(a * signed ** i * q ** (degree - i) for i, a in enumerate(ints)) == 0:
                    return Constant(str(signed), str(q))
    return None


def _factor_denominator(monic, variable):
    linear, poly = [], list(monic)

    zeros = 0
    while len(poly) > 1 and poly[0].is_zero:
        poly, zeros = poly[1:], zeros + 1
    if zeros:
        linear.append((Constant(0), zeros))

    while len(poly) > 1:
        root = _find_rational_root(poly)
        if root is None:
            break
        multiplicity = 0
        while len(poly) > 1:
            quotient, remainder = _deflate(poly, root)
            if not remainder.is_zero:
                break
            poly, multiplicity = quotient, multiplicity + 1
        linear.append((root, multiplicity))

    quadratics = []
    if len(poly) == 3:
        quadratics.append((poly[1], poly[0]))
    elif len(poly) > 3:
        raise NotImplementedError(
            "the denominator has an irreducible factor of degree 3 or more, "
            "or several quadratic factors, which is not supported"
        )

    linear.sort(key=lambda item: float(item[0]))
    return linear, quadratics


def _from_coefficients(coefficients, variable):
    return Expression([
        Term(c, {variable: i}) for i, c in enumerate(coefficients)
    ])


def _integrate_rational(quotient, variable):
    numerator, denominator = quotient.numerator, quotient.denominator

    lowest = min(
        (term.variables.get(variable, 0)
         for part in (numerator, denominator) for term in part.terms
         if isinstance(term.variables.get(variable, 0), int)),
        default=0,
    )
    if lowest < 0:
        shift = Expression([Term(Constant(1), {variable: -lowest})])
        numerator, denominator = _simplify_fraction(
            numerator * shift, denominator * shift
        )
    denominator_coefficients = _coefficient_list(denominator, variable)
    _coefficient_list(numerator, variable)

    polynomial_part, remainder = _polynomial_divmod(numerator, denominator)
    total = polynomial_part.integrate(variable)
    if not remainder.terms:
        return total

    lead = denominator_coefficients[-1]
    monic = denominator / Term(lead)
    remainder = remainder / Term(lead)
    linear, quadratics = _factor_denominator(
        [c / lead for c in denominator_coefficients], variable
    )

    X = Expression([Term(Constant(1), {variable: 1})])
    size = len(denominator_coefficients) - 1

    bases = []
    for root, multiplicity in linear:
        for k in range(1, multiplicity + 1):
            bases.append(("lin", root, k, _polynomial_divmod(monic, (X - root) ** Constant(k))[0]))
    for p, q in quadratics:
        factor = X * X + X * p + q
        base = _polynomial_divmod(monic, factor)[0]
        bases.append(("quad_c", (p, q), 0, base))
        bases.append(("quad_x", (p, q), 1, base * X))

    names = [f"_c{i}" for i in range(len(bases))]
    columns = [_coefficient_list(base, variable) for *_, base in bases]
    target = _coefficient_list(remainder, variable)
    equations = []
    for power in range(size):
        terms = []
        for name, column in zip(names, columns):
            if power < len(column) and not column[power].is_zero:
                terms.append(Term(column[power], {name: 1}))
        if power < len(target) and not target[power].is_zero:
            terms.append(Term(-target[power]))
        equations.append(Expression(terms))
    solution = _linear_system_linear(equations)
    value = {name: solution.get(name, Constant(0)) for name in names}

    wrap = lambda constant: Expression([Term(constant)])
    logs, atans = [], []
    algebraic = total

    quad_parts = {}
    for name, (kind, data, k, _) in zip(names, bases):
        coefficient = value[name]
        if coefficient.is_zero:
            continue
        if kind == "lin":
            root = data
            factor = X - root
            if k == 1:
                logs.append((wrap(coefficient), factor))
            else:
                algebraic = algebraic + divide(
                    wrap(coefficient / Constant(1 - k)), factor ** Constant(k - 1)
                )
        else:
            quad_parts.setdefault(data, {})[kind] = coefficient

    for (p, q), parts in quad_parts.items():
        b = parts.get("quad_x", Constant(0))
        c = parts.get("quad_c", Constant(0))
        half_p = p / Constant(2)
        quadratic = X * X + X * p + q
        if not b.is_zero:
            logs.append((wrap(b / Constant(2)), quadratic))
        k = c - b * half_p
        if k.is_zero:
            continue
        spread = q - half_p * half_p
        shifted = X + half_p
        if spread > 0:
            s = _root_constant(spread, 2)
            atans.append((wrap(k / s), shifted * (Constant(1) / s)))
        else:
            s = _root_constant(-spread, 2)
            half_k = k / (Constant(2) * s)
            logs.append((wrap(half_k), shifted - s))
            logs.append((wrap(-half_k), shifted + s))

    return Antiderivative(algebraic, logs, atans) if (logs or atans) else algebraic


def partial_fractions(quotient, variable):
    """Format a partial-fraction decomposition of a supported rational function."""
    if not isinstance(quotient, Quotient):
        return str(quotient)

    numerator, denominator = quotient.numerator, quotient.denominator
    if not _is_polynomial(numerator) or not _is_polynomial(denominator):
        raise NotImplementedError("partial fractions require a rational function")
    if (numerator.variables | denominator.variables) - {variable}:
        raise NotImplementedError(
            f"partial fractions support only the variable {variable!r}"
        )

    denominator_coefficients = _coefficient_list(denominator, variable)
    polynomial_part, remainder = _polynomial_divmod(numerator, denominator)
    if not remainder.terms:
        return str(polynomial_part)

    lead = denominator_coefficients[-1]
    monic = denominator / Term(lead)
    remainder = remainder / Term(lead)
    linear, quadratics = _factor_denominator(
        [coefficient / lead for coefficient in denominator_coefficients], variable
    )
    X = Expression([Term(Constant(1), {variable: 1})])
    bases = []
    for root, multiplicity in linear:
        for power in range(1, multiplicity + 1):
            factor = (X - root) ** Constant(power)
            bases.append(("linear", factor, power,
                          _polynomial_divmod(monic, factor)[0]))
    for p, q in quadratics:
        factor = X * X + X * p + q
        base = _polynomial_divmod(monic, factor)[0]
        bases.append(("quadratic_constant", factor, 0, base))
        bases.append(("quadratic_linear", factor, 1, base * X))

    names = [f"_pf{i}" for i in range(len(bases))]
    columns = [_coefficient_list(base, variable) for *_, base in bases]
    target = _coefficient_list(remainder, variable)
    equations = []
    for power in range(len(denominator_coefficients) - 1):
        terms = [
            Term(column[power], {name: 1})
            for name, column in zip(names, columns)
            if power < len(column) and not column[power].is_zero
        ]
        if power < len(target) and not target[power].is_zero:
            terms.append(Term(-target[power]))
        equations.append(Expression(terms))
    solution = _linear_system_linear(equations)

    parts = [str(polynomial_part)] if polynomial_part.terms else []
    quadratic_numerators = []
    for name, (kind, factor, _, _) in zip(names, bases):
        coefficient = solution.get(name, Constant(0))
        if coefficient.is_zero:
            continue
        if kind == "linear":
            parts.append(f"({coefficient})/({factor})")
        else:
            term = (Expression([Term(coefficient, {variable: 1})])
                    if kind == "quadratic_linear"
                    else Expression([Term(coefficient)]))
            for index, (existing_factor, existing_numerator) in enumerate(quadratic_numerators):
                if existing_factor == factor:
                    quadratic_numerators[index] = (factor, existing_numerator + term)
                    break
            else:
                quadratic_numerators.append((factor, term))
    for factor, partial_numerator in quadratic_numerators:
        parts.append(f"({partial_numerator})/({factor})")
    return " + ".join(parts) if parts else "0"


class Antiderivative:
    def __init__(self, algebraic, logs=(), atans=()):
        self.algebraic = algebraic
        self.logs = list(logs)
        self.atans = list(atans)

    @property
    def variables(self):
        found = set(self.algebraic.variables)
        for coefficient, argument in self.logs + self.atans:
            found |= coefficient.variables | argument.variables
        return found

    def evaluate(self, values=None, **named):
        total = self.algebraic.evaluate(values, **named)
        for coefficient, argument in self.logs:
            total += coefficient.evaluate(values, **named) * math.log(abs(argument.evaluate(values, **named)))
        for coefficient, argument in self.atans:
            total += coefficient.evaluate(values, **named) * math.atan(argument.evaluate(values, **named))
        return total

    def differentiate(self, variable="x"):
        result = self.algebraic.differentiate(variable)
        for coefficient, argument in self.logs:
            result = result + coefficient * divide(argument.differentiate(variable), argument)
        for coefficient, argument in self.atans:
            one = Expression([Term(Constant(1))])
            result = result + coefficient * divide(
                argument.differentiate(variable), one + argument * argument
            )
        return result

    diff = differentiate

    def __str__(self):
        text = str(self.algebraic)
        if text == "0":
            text = ""

        def append(text, coefficient, function):
            if len(coefficient.terms) == 1:
                body = str(coefficient)
                negative = body.startswith("-")
                body = body.lstrip("-")
                if "/" in body or " " in body:
                    body = f"({body})"
            else:
                negative, body = False, f"({coefficient})"
            piece = function if body == "1" else f"{body}*{function}"
            if not text:
                return ("-" if negative else "") + piece
            return text + (" - " if negative else " + ") + piece

        for coefficient, argument in self.logs:
            text = append(text, coefficient, f"ln|{argument}|")
        for coefficient, argument in self.atans:
            text = append(text, coefficient, f"atan({argument})")
        return text or "0"

    def __repr__(self):
        return f"Antiderivative({self})"


# ---------------------------------------------------------------------------
# Famous constants and recognition of rounded irrationals
# ---------------------------------------------------------------------------

def _arctan_inverse(x: int, scale: int) -> int:
    term = total = scale // x
    x_squared, n, sign = x * x, 1, -1
    while term:
        term //= x_squared
        n += 2
        total += sign * (term // n)
        sign = -sign
    return total


def _pi_decimal(digits: int) -> Decimal:
    scale = 10 ** (digits + 10)
    scaled = 4 * (4 * _arctan_inverse(5, scale) - _arctan_inverse(239, scale))
    with localcontext() as ctx:
        ctx.prec = digits
        return Decimal(scaled) / Decimal(scale)


def _e_decimal(digits: int) -> Decimal:
    scale = 10 ** (digits + 10)
    term, total, k = scale, 0, 0
    while term:
        total += term
        k += 1
        term //= k
    with localcontext() as ctx:
        ctx.prec = digits
        return Decimal(total) / Decimal(scale)


def pi_constant() -> Constant:
    return Constant(format(_pi_decimal(PRECISION), "f"))


def e_constant() -> Constant:
    return Constant(format(_e_decimal(PRECISION), "f"))


def _known_constants():
    if PRECISION in _KNOWN_CACHE:
        return _KNOWN_CACHE[PRECISION]
    _KNOWN_CACHE.clear()

    work = PRECISION + 10
    table = [(None, 1, 1)]

    with localcontext() as ctx:
        ctx.prec = work
        for n in range(2, 1001):
            if not any(n % (m * m) == 0 for m in range(2, 32)):
                table.append((f"sqrt({n})", *Decimal(n).sqrt().as_integer_ratio()))
        for n in range(2, 1001):
            if not any(n % (m ** 3) == 0 for m in range(2, 11)):
                table.append((f"cbrt({n})", *_decimal_nth_root(Decimal(n), 3).as_integer_ratio()))
        table.append(("π", *_pi_decimal(work).as_integer_ratio()))
        table.append(("e", *_e_decimal(work).as_integer_ratio()))
        table.append(("phi", *((1 + Decimal(5).sqrt()) / 2).as_integer_ratio()))
        table.append(("ln(2)", *Decimal(2).ln().as_integer_ratio()))
        table.append(("ln(10)", *Decimal(10).ln().as_integer_ratio()))

    _KNOWN_CACHE[PRECISION] = table
    return table


def _small_ratio(numerator: int, denominator: int, max_denominator: int, tolerance_digits: int):
    bound = 10 ** tolerance_digits
    scale = max(1, numerator // denominator + 1)
    n, d = numerator, denominator
    p_prev, p = 0, 1
    q_prev, q = 1, 0
    while d:
        a = n // d
        p_prev, p = p, a * p + p_prev
        q_prev, q = q, a * q + q_prev
        if q > max_denominator:
            return None
        if abs(numerator * q - p * denominator) * bound <= denominator * q * scale:
            return p, q
        n, d = d, n - a * d
    return None


def _compose_constant(p: int, q: int, label, negative: bool) -> str:
    if label is None:
        body = str(p) if q == 1 else f"{p}/{q}"
    else:
        body = label if p == 1 else f"{p}*{label}"
        if q != 1:
            body += f"/{q}"
    return ("-" if negative else "") + body


def _recognise_constant(constant: Constant):
    if not constant._looks_inexact():
        return None

    key = (constant.numerator, constant.denominator, PRECISION)
    if key in _RECOGNISE_CACHE:
        return _RECOGNISE_CACHE[key]

    value_n, value_d = int(constant.int), int(constant.denominator)
    max_denominator = 10 ** min(30, max(2, (PRECISION - 12) // 2 - 2))
    tolerance_digits = PRECISION - 6

    text = None
    for label, known_n, known_d in _known_constants():
        match = _small_ratio(
            value_n * known_d, value_d * known_n, max_denominator, tolerance_digits
        )
        if match:
            text = _compose_constant(*match, label, constant.sign == "negative")
            break

    _RECOGNISE_CACHE[key] = text
    return text


# ---------------------------------------------------------------------------
# Extended symbolic functions and nonlinear simultaneous equation solving
# ---------------------------------------------------------------------------

def _decimal_nth_root(value: Decimal, degree: int) -> Decimal:
    if degree < 2:
        raise ValueError("root degree must be at least 2")
    if value < 0 and degree % 2 == 0:
        raise ValueError("even root of a negative number is not real")
    if value == 0:
        return Decimal(0)

    negative = value < 0
    target = -value if negative else value

    with localcontext() as context:
        context.prec = PRECISION + 10
        try:
            guess = Decimal(float(target) ** (1.0 / degree))
        except (OverflowError, ValueError):
            guess = target if target >= 1 else Decimal(1)
        degree_decimal = Decimal(degree)
        threshold = Decimal(10) ** -(PRECISION + 5) * guess

        for _ in range(500):
            next_guess = (
                (degree_decimal - 1) * guess
                + target / (guess ** (degree - 1))
            ) / degree_decimal
            if abs(next_guess - guess) < threshold:
                guess = next_guess
                break
            guess = next_guess

        return -guess if negative else guess


def _integer_root(n: int, degree: int):
    if n < 2:
        return n
    x = 1 << ((n.bit_length() + degree - 1) // degree)
    while True:
        y = ((degree - 1) * x + n // x ** (degree - 1)) // degree
        if y >= x:
            break
        x = y
    return x if x ** degree == n else None


def _exact_root(value: Constant, degree: int):
    negative = value.sign == "negative"
    if negative and degree % 2 == 0:
        return None
    top = _integer_root(int(value.int), degree)
    bottom = _integer_root(int(value.denominator), degree)
    if top is None or bottom is None:
        return None
    return Constant(("-" if negative and top else "") + str(top), str(bottom))


def _exact_rational_power(base: Constant, exponent: Constant):
    degree_text = exponent.denominator
    max_degree = 4 * max(len(base.int), len(base.denominator))
    max_degree_text = str(max_degree)
    # A d-digit integer is less than 2**(4*d), so larger degrees cannot have a nontrivial root.
    if (len(degree_text) > len(max_degree_text)
            or len(degree_text) == len(max_degree_text) and degree_text >= max_degree_text):
        return None

    degree = int(degree_text)
    root = _exact_root(base, degree)
    if root is None:
        return None
    power = Constant(("-" if exponent.sign == "negative" else "") + exponent.int)
    return root ** power


def _root_constant(value: Constant, degree: int) -> Constant:
    if degree < 2:
        raise ValueError("root degree must be at least 2")

    exact = _exact_root(value, degree)
    if exact is not None:
        return exact

    with localcontext() as ctx:
        ctx.prec = PRECISION + 10
        number = Decimal(value.numerator) / Decimal(value.denominator)
        if number < 0 and degree % 2 == 0:
            raise ValueError("even root of a negative number is not real")
        result = number.sqrt() if degree == 2 else _decimal_nth_root(number, degree)
        ctx.prec = PRECISION
        result = +result
    return Constant(format(result, "f"))


def _apply_symbolic_function(name, argument, degree=None):
    name = name.lower()
    if name == "abs":
        return absolute_value(argument)
    if name in ("sqrt", "cbrt"):
        degree = 2 if name == "sqrt" else 3
    elif name == "root":
        if degree is None:
            raise ExpressionSyntaxError(
                "Use root(expression, degree) with an integer degree"
            )
    else:
        raise ExpressionSyntaxError(f"Unknown function {name!r}")

    term = _to_term(argument)
    if term is None:
        raise TypeError(
            f"{name}() currently requires a single term; "
            "roots of sums are not representable in this expression format"
        )

    if not term.variables:
        return _root_constant(term.coefficient, degree)

    coefficient = _root_constant(term.coefficient, degree)
    variables = {
        variable: (exponent if isinstance(exponent, Constant) else Constant(exponent)) / degree
        for variable, exponent in term.variables.items()
    }
    return Term(coefficient, variables)


def _real_power(base, exponent):
    if isinstance(exponent, (int, float)) and not isinstance(exponent, bool):
        exponent = Constant(format(exponent, ".15g")) if isinstance(exponent, float) else Constant(exponent)
    elif not isinstance(exponent, Constant):
        exponent = Constant(exponent)
    if isinstance(base, complex):
        return base ** float(exponent)
    if base < 0:
        denominator = int(exponent.denominator)
        numerator = int(exponent.int)
        if denominator % 2 == 0:
            raise ValueError("expression is outside the real domain")
        magnitude = abs(base) ** float(exponent)
        return -magnitude if numerator % 2 else magnitude
    return base ** float(exponent)


def _evaluate_expression(expression, values):
    total = 0.0
    for term in expression.terms:
        value = float(term.coefficient)
        for variable, exponent in term.variables.items():
            if variable in values:
                base = values[variable]
            elif variable in _ABS_ARGUMENTS:
                base = abs(_ABS_ARGUMENTS[variable].evaluate(values))
            elif variable in _ATOMS:
                base = _evaluate_atom(variable, values)
            elif variable == _IMAGINARY and imaginary_active():
                base = 1j
            else:
                raise ValueError(f"No value supplied for variable {variable!r}")
            value *= _real_power(base, exponent)
        total += value
    return total


def _solve_numeric_linear_system(matrix, vector, tolerance=1e-12):
    size = len(vector)
    augmented = [
        [float(value) for value in matrix[row]] + [float(vector[row])]
        for row in range(size)
    ]

    for column in range(size):
        pivot = max(range(column, size),
                    key=lambda row: abs(augmented[row][column]))
        if abs(augmented[pivot][column]) < tolerance:
            raise ArithmeticError("singular Jacobian")
        augmented[column], augmented[pivot] = augmented[pivot], augmented[column]

        divisor = augmented[column][column]
        for j in range(column, size + 1):
            augmented[column][j] /= divisor

        for row in range(size):
            if row == column:
                continue
            factor = augmented[row][column]
            for j in range(column, size + 1):
                augmented[row][j] -= factor * augmented[column][j]

    return [augmented[row][-1] for row in range(size)]


def _nonlinear_system(expressions, tolerance=1e-9, max_iterations=100):
    variables = sorted(
        set().union(*(expression.variables for expression in expressions))
    )
    if not variables:
        raise ValueError("The system contains no variables")
    if len(expressions) != len(variables):
        raise ValueError(
            "Nonlinear solving currently requires the same number "
            "of independent equations and variables"
        )
    if len(variables) > 4:
        raise NotImplementedError(
            "Nonlinear systems with more than four variables are not supported"
        )

    def evaluate(point):
        mapping = dict(zip(variables, point))
        return [_evaluate_expression(expression, mapping)
                for expression in expressions]

    def norm(values):
        return max((abs(value) for value in values), default=0.0)

    seeds = (-4.0, -2.0, -1.0, 0.0, 1.0, 2.0, 4.0)
    import itertools
    solutions = []

    for initial in itertools.product(seeds, repeat=len(variables)):
        point = list(initial)

        try:
            for _ in range(max_iterations):
                residual = evaluate(point)
                current_error = norm(residual)
                if current_error < tolerance:
                    break

                dimension = len(variables)
                jacobian = [[0.0] * dimension for _ in range(dimension)]
                for column in range(dimension):
                    step = 1e-6 * max(1.0, abs(point[column]))
                    shifted = point.copy()
                    shifted[column] += step
                    shifted_values = evaluate(shifted)
                    for row in range(dimension):
                        jacobian[row][column] = (
                            shifted_values[row] - residual[row]
                        ) / step

                delta = _solve_numeric_linear_system(
                    jacobian, [-value for value in residual]
                )

                accepted = False
                scale = 1.0
                for _ in range(20):
                    candidate = [
                        point[index] + scale * delta[index]
                        for index in range(dimension)
                    ]
                    candidate_error = norm(evaluate(candidate))
                    if candidate_error < current_error:
                        point = candidate
                        accepted = True
                        break
                    scale *= 0.5

                if not accepted:
                    break

            if norm(evaluate(point)) >= tolerance:
                continue

            if any(
                max(abs(point[i] - existing[i]) for i in range(len(point)))
                < 1e-6
                for existing in solutions
            ):
                continue

            solutions.append(point)

        except (ArithmeticError, OverflowError, ValueError, ZeroDivisionError):
            continue

    if not solutions:
        raise ValueError(
            "No real solution was found. The system may have no real roots, "
            "or the numerical search may need different starting points."
        )

    solutions.sort(key=lambda solution: tuple(solution))
    return [
        {
            variable: _clean_number(complex(value))
            for variable, value in zip(variables, solution)
        }
        for solution in solutions
    ]


_linear_system_linear = _linear_system

def _linear_system(expressions):
    nonlinear = any(
        len(term.variables) > 1
        or any(exponent != 1 for exponent in term.variables.values())
        for expression in expressions
        for term in expression.terms
    )
    if nonlinear:
        return _nonlinear_system(expressions)
    return _linear_system_linear(expressions)


# ---------------------------------------------------------------------------
# General-purpose symbolic expression trees
# ---------------------------------------------------------------------------

class Node:
    @property
    def variables(self) -> set[str]:
        raise NotImplementedError

    def evaluate(self, values: dict[str, float] | None = None) -> float:
        raise NotImplementedError

    def differentiate(self, variable: str) -> "Node":
        raise NotImplementedError

    def simplify(self) -> "Node":
        return self

    def __add__(self, other):
        return BinaryNode("+", self, as_node(other)).simplify()

    def __radd__(self, other):
        return as_node(other).__add__(self)

    def __sub__(self, other):
        return BinaryNode("-", self, as_node(other)).simplify()

    def __rsub__(self, other):
        return as_node(other).__sub__(self)

    def __mul__(self, other):
        return BinaryNode("*", self, as_node(other)).simplify()

    def __rmul__(self, other):
        return as_node(other).__mul__(self)

    def __truediv__(self, other):
        return BinaryNode("/", self, as_node(other)).simplify()

    def __rtruediv__(self, other):
        return as_node(other).__truediv__(self)

    def __pow__(self, other):
        return BinaryNode("^", self, as_node(other)).simplify()

    def __xor__(self, other):
        return self.__pow__(other)

    def __rxor__(self, other):
        return as_node(other).__pow__(self)

    def __neg__(self):
        return UnaryNode("-", self).simplify()

    def __pos__(self):
        return self

    def diff(self, variable: str) -> "Node":
        return self.differentiate(variable)

    def __str__(self):
        raise NotImplementedError


class NumberNode(Node):
    def __init__(self, value):
        if isinstance(value, Constant):
            self.value = value
        elif isinstance(value, float):
            self.value = Constant(format(Decimal(str(value)), "f"))
        elif isinstance(value, Decimal):
            self.value = Constant(format(value, "f"))
        else:
            self.value = Constant(str(value))

    @property
    def variables(self):
        return set()

    def evaluate(self, values=None):
        return float(self.value)

    def differentiate(self, variable):
        return NumberNode(0)

    def __str__(self):
        return str(self.value)


class SymbolNode(Node):
    def __init__(self, name: str):
        if not isinstance(name, str) or not name:
            raise ValueError("symbol name must be a non-empty string")
        self.name = name

    @property
    def variables(self):
        return {self.name}

    def evaluate(self, values=None):
        values = values or {}
        if self.name not in values:
            raise ValueError(f"No value supplied for variable {self.name!r}")
        return float(values[self.name])

    def differentiate(self, variable):
        return NumberNode(1 if self.name == variable else 0)

    def __str__(self):
        return self.name


class UnaryNode(Node):
    def __init__(self, operator: str, operand: Node):
        if operator not in ("+", "-"):
            raise ValueError(f"unsupported unary operator {operator!r}")
        self.operator = operator
        self.operand = as_node(operand)

    @property
    def variables(self):
        return self.operand.variables

    def evaluate(self, values=None):
        value = self.operand.evaluate(values)
        return value if self.operator == "+" else -value

    def differentiate(self, variable):
        derivative = self.operand.differentiate(variable)
        return derivative if self.operator == "+" else -derivative

    def simplify(self):
        operand = self.operand.simplify()
        if self.operator == "+":
            return operand
        if isinstance(operand, NumberNode):
            return NumberNode(-operand.evaluate())
        if isinstance(operand, UnaryNode) and operand.operator == "-":
            return operand.operand
        return UnaryNode(self.operator, operand)

    def __str__(self):
        return f"{self.operator}({self.operand})"


class BinaryNode(Node):
    def __init__(self, operator: str, left: Node, right: Node):
        if operator not in ("+", "-", "*", "/", "^", "//", "%"):
            raise ValueError(f"unsupported binary operator {operator!r}")
        self.operator = operator
        self.left = as_node(left)
        self.right = as_node(right)

    @property
    def variables(self):
        return self.left.variables | self.right.variables

    def evaluate(self, values=None):
        left = self.left.evaluate(values)
        right = self.right.evaluate(values)
        operations = {
            "+": lambda: left + right,
            "-": lambda: left - right,
            "*": lambda: left * right,
            "/": lambda: left / right,
            "^": lambda: left ** right,
            "//": lambda: left // right,
            "%": lambda: left % right,
        }
        return float(operations[self.operator]())

    def differentiate(self, variable):
        u, v = self.left, self.right
        du, dv = u.differentiate(variable), v.differentiate(variable)
        op = self.operator
        if op == "+":
            return du + dv
        if op == "-":
            return du - dv
        if op == "*":
            return du * v + u * dv
        if op == "/":
            return (du * v - u * dv) / (v ^ NumberNode(2))
        if op == "^":
            if not v.variables:
                return v * (u ^ (v - NumberNode(1))) * du
            return (u ^ v) * (dv * FunctionNode("ln", [u]) + v * du / u)
        if op in ("//", "%"):
            raise NotImplementedError(
                f"symbolic differentiation of {op!r} is not defined"
            )
        raise NotImplementedError(op)

    def simplify(self):
        left, right = self.left.simplify(), self.right.simplify()
        op = self.operator
        if isinstance(left, NumberNode) and isinstance(right, NumberNode):
            try:
                return NumberNode(BinaryNode(op, left, right).evaluate())
            except (ArithmeticError, ValueError, OverflowError):
                pass
        if op == "+":
            if is_number(left, 0): return right
            if is_number(right, 0): return left
        elif op == "-":
            if is_number(right, 0): return left
            if str(left) == str(right): return NumberNode(0)
        elif op == "*":
            if is_number(left, 0) or is_number(right, 0): return NumberNode(0)
            if is_number(left, 1): return right
            if is_number(right, 1): return left
        elif op == "/":
            if is_number(left, 0): return NumberNode(0)
            if is_number(right, 1): return left
        elif op == "^":
            if is_number(right, 0): return NumberNode(1)
            if is_number(right, 1): return left
            if is_number(left, 1): return NumberNode(1)
        return BinaryNode(op, left, right)

    def __str__(self):
        return f"({self.left} {self.operator} {self.right})"


class FunctionNode(Node):
    def __init__(self, name: str, arguments: list[Node]):
        name = name.lower()
        self.name = _FUNCTION_ALIASES.get(name, name)
        self.arguments = [as_node(arg) for arg in arguments]
        allowed = {"sqrt", "cbrt", "root", "log", "abs", "binom",
                   *_UNARY_FUNCTIONS, *_VARIADIC_FUNCTIONS}
        if self.name not in allowed:
            raise ValueError(f"unknown function {name!r}")
        count = len(self.arguments)
        if self.name in _VARIADIC_FUNCTIONS:
            if count < 2:
                raise ValueError(f"{self.name}() expects at least 2 arguments")
        elif self.name in ("root", "binom"):
            if count != 2:
                raise ValueError(f"{self.name}() expects 2 argument(s)")
        elif self.name == "log":
            if count not in (1, 2):
                raise ValueError("log() expects 1 or 2 argument(s)")
        elif count != 1:
            raise ValueError(f"{self.name}() expects 1 argument(s)")

    @property
    def variables(self):
        result = set()
        for argument in self.arguments:
            result.update(argument.variables)
        return result

    def evaluate(self, values=None):
        args = [argument.evaluate(values) for argument in self.arguments]
        x = args[0]
        if self.name == "sqrt": return math.sqrt(x)
        if self.name == "cbrt": return math.copysign(abs(x) ** (1 / 3), x)
        if self.name == "root":
            degree = args[1]
            if not degree.is_integer() or degree == 0:
                raise ValueError("root degree must be a non-zero integer")
            if x < 0 and int(degree) % 2 == 0:
                raise ValueError("even root of a negative number is not real")
            return math.copysign(abs(x) ** (1 / degree), x) if x < 0 else x ** (1 / degree)
        if self.name == "log": return math.log10(x) if len(args) == 1 else math.log(x, args[1])
        if self.name == "abs": return abs(x)
        if self.name == "binom": return float(_binomial_coefficient(args[0], args[1]))
        if self.name in _VARIADIC_FUNCTIONS: return _VARIADIC_FUNCTIONS[self.name](args)
        if self.name in _UNARY_FUNCTIONS: return _UNARY_FUNCTIONS[self.name](x)
        raise NotImplementedError(self.name)

    def differentiate(self, variable):
        u = self.arguments[0]
        du = u.differentiate(variable)
        name = self.name
        if name == "sqrt":
            return du / (NumberNode(2) * FunctionNode("sqrt", [u]))
        if name == "cbrt":
            return du / (NumberNode(3) * (FunctionNode("cbrt", [u]) ^ NumberNode(2)))
        if name == "root":
            n = self.arguments[1]
            if n.variables:
                raise NotImplementedError("root degree must be constant when differentiating")
            return du / (n * (FunctionNode("root", [u, n]) ^ (n - NumberNode(1))))
        if name == "sin": return FunctionNode("cos", [u]) * du
        if name == "cos": return -FunctionNode("sin", [u]) * du
        if name == "tan": return du / (FunctionNode("cos", [u]) ^ NumberNode(2))
        if name == "ln": return du / u
        if name == "log":
            if len(self.arguments) == 1:
                return du / (u * NumberNode(math.log(10)))
            base = self.arguments[1]
            db = base.differentiate(variable)
            numerator = FunctionNode("ln", [u])
            denominator = FunctionNode("ln", [base])
            return (du / u * denominator - numerator * (db / base)) / (denominator ^ NumberNode(2))
        if name == "exp": return FunctionNode("exp", [u]) * du
        if name == "asin": return du / FunctionNode("sqrt", [NumberNode(1) - (u ^ NumberNode(2))])
        if name == "acos": return -du / FunctionNode("sqrt", [NumberNode(1) - (u ^ NumberNode(2))])
        if name == "atan": return du / (NumberNode(1) + (u ^ NumberNode(2)))
        if name == "abs":
            return FunctionNode("sign", [u]) * du
        one, two = NumberNode(1), NumberNode(2)

        def fn(function_name):
            return FunctionNode(function_name, [u])

        if name == "sec": return fn("sec") * fn("tan") * du
        if name == "csc": return -fn("csc") * fn("cot") * du
        if name == "cot": return -du / (fn("sin") ^ two)
        if name == "sinh": return fn("cosh") * du
        if name == "cosh": return fn("sinh") * du
        if name == "tanh": return du / (fn("cosh") ^ two)
        if name == "sech": return -fn("sech") * fn("tanh") * du
        if name == "csch": return -fn("csch") * fn("coth") * du
        if name == "coth": return -du / (fn("sinh") ^ two)
        if name == "asinh": return du / FunctionNode("sqrt", [(u ^ two) + one])
        if name == "acosh": return du / FunctionNode("sqrt", [(u ^ two) - one])
        if name == "atanh": return du / (one - (u ^ two))
        if name == "asec":
            return du / (fn("abs") * FunctionNode("sqrt", [(u ^ two) - one]))
        if name == "acsc":
            return -du / (fn("abs") * FunctionNode("sqrt", [(u ^ two) - one]))
        if name == "acot": return -du / (one + (u ^ two))
        if name == "log2": return du / (u * NumberNode(math.log(2)))
        if name == "log10": return du / (u * NumberNode(math.log(10)))
        if name in ("floor", "ceil", "round", "trunc", "sign"):
            return NumberNode(0)
        raise NotImplementedError(f"derivative of {name}() is not implemented")

    def simplify(self):
        args = [arg.simplify() for arg in self.arguments]
        if all(isinstance(arg, NumberNode) for arg in args):
            try:
                return NumberNode(FunctionNode(self.name, args).evaluate())
            except (ArithmeticError, ValueError, OverflowError):
                pass
        return FunctionNode(self.name, args)

    def __str__(self):
        return f"{self.name}({', '.join(map(str, self.arguments))})"


def as_node(value) -> Node:
    if isinstance(value, Node):
        return value
    if isinstance(value, Variable):
        return SymbolNode(value.variable)
    if isinstance(value, Constant):
        return NumberNode(value)
    if isinstance(value, (int, float, Decimal)):
        return NumberNode(value)
    raise TypeError(f"cannot convert {type(value).__name__} to a symbolic node")


def is_number(node: Node, value: float) -> bool:
    return isinstance(node, NumberNode) and node.evaluate() == value


class ExpressionTreeParser:
    PRECEDENCE = {"+": 10, "-": 10, "*": 20, "/": 20, "//": 20,
                  "%": 20, "**": 30, "^": 30}

    def __init__(self, code: str):
        self.tokens = tokenize(code)
        self.position = 0
        self.abs_stack = [0]

    @property
    def current(self):
        return self.tokens[self.position]

    def advance(self):
        token = self.current
        self.position += 1
        return token

    def expect(self, token):
        if self.current != token:
            raise ExpressionSyntaxError(f"Expected {token!r}, got {self.current!r}")
        return self.advance()

    def starts_atom(self, token):
        if token == "|":
            return self.abs_stack[-1] == 0
        return token == "(" or token not in {
            "+", "-", "*", "/", "//", "%", "**", "^", ")", ",", "<EOF>"
        }

    def parse(self):
        if self.current == "<EOF>":
            raise ExpressionSyntaxError("Empty expression")
        result = self.expression(0)
        if self.current != "<EOF>":
            raise ExpressionSyntaxError(f"Unexpected token {self.current!r}")
        return result.simplify()

    def expression(self, min_precedence=0):
        left = self.prefix()
        while True:
            implicit = self.starts_atom(self.current)
            operator = "*" if implicit else self.current
            if operator == "**":
                operator = "^"
            precedence = self.PRECEDENCE.get(operator, -1)
            if precedence < min_precedence:
                break
            if not implicit:
                self.advance()
            next_min = precedence if operator in ("**", "^") else precedence + 1
            right = self.expression(next_min)
            left = BinaryNode(operator, left, right)
        return left

    def prefix(self):
        token = self.advance()
        if token == "+":
            return UnaryNode("+", self.expression(25))
        if token == "-":
            return UnaryNode("-", self.expression(25))
        if token == "(":
            self.abs_stack.append(0)
            value = self.expression()
            self.expect(")")
            self.abs_stack.pop()
            return value
        if token == "|":
            self.abs_stack[-1] += 1
            inner = self.expression()
            self.expect("|")
            self.abs_stack[-1] -= 1
            return FunctionNode("abs", [inner])
        if token in ("<EOF>", ")", ","):
            raise ExpressionSyntaxError("Unexpected end of expression")
        if re.fullmatch(r"(?:\d+(?:\.\d*)?|\.\d+)", token):
            return NumberNode(token)
        if re.fullmatch(r"[^\W\d]\w*", token):
            if self.current == "(" and token.lower() in _FUNCTION_NAMES:
                name = token.lower()
                self.advance()
                self.abs_stack.append(0)
                arguments = []
                if self.current != ")":
                    arguments.append(self.expression())
                    while self.current == ",":
                        self.advance()
                        arguments.append(self.expression())
                self.expect(")")
                self.abs_stack.pop()
                try:
                    return FunctionNode(name, arguments)
                except ValueError as exc:
                    raise ExpressionSyntaxError(str(exc)) from exc
            return SymbolNode(token)
        raise ExpressionSyntaxError(f"Unexpected token {token!r}")


def parse_tree(code: str) -> Node:
    return ExpressionTreeParser(code).parse()


def differentiate(expression, variable: str) -> Node:
    tree = parse_tree(expression) if isinstance(expression, str) else as_node(expression)
    if variable not in tree.variables:
        return NumberNode(0)
    return tree.differentiate(variable).simplify()


ExpressionTree = Node
parse_expression_tree = parse_tree


# ---------------------------------------------------------------------------
# Small dependency-free matrix implementation
# ---------------------------------------------------------------------------

class Matrix:
    def __init__(self, rows, cols=None, data=None):
        if isinstance(rows, int):
            if not isinstance(cols, int):
                raise TypeError("cols must be an integer when rows is an integer")
            row_count, col_count = rows, cols
            if row_count < 1 or col_count < 1:
                raise ValueError("matrix dimensions must be positive")
            values = list(data) if data is not None else [0] * (row_count * col_count)
            if len(values) != row_count * col_count:
                raise ValueError("data length must equal rows * cols")
        else:
            if cols is not None or data is not None:
                raise TypeError("use Matrix(rows, cols, data) or Matrix(nested_rows)")
            nested = [list(row) for row in rows]
            if not nested or not nested[0]:
                raise ValueError("a matrix must have at least one row and column")
            col_count = len(nested[0])
            if any(len(row) != col_count for row in nested):
                raise ValueError("matrix rows must all have the same length")
            row_count = len(nested)
            values = [value for row in nested for value in row]

        self.rows = row_count
        self.cols = col_count
        self.data = values
        self._sync_matrix()

    def _sync_matrix(self):
        self.matrix = [
            self.data[i * self.cols:(i + 1) * self.cols]
            for i in range(self.rows)
        ]

    def _sync_data(self):
        self.data = [value for row in self.matrix for value in row]

    @property
    def dimensions(self):
        return (self.rows, self.cols)

    @property
    def shape(self):
        return self.dimensions

    @property
    def T(self):
        return self.astransposed()

    @property
    def transpose_view(self):
        return self.T

    @classmethod
    def identity(cls, size: int):
        if not isinstance(size, int) or size < 1:
            raise ValueError("matrix size must be a positive integer")
        return cls(size, size, [int(i == j) for i in range(size) for j in range(size)])

    @classmethod
    def zeros(cls, rows, columns=None):
        columns = rows if columns is None else columns
        return cls(rows, columns)

    def issquare(self):
        return self.rows == self.cols

    def __getitem__(self, key):
        if isinstance(key, tuple) and len(key) == 2:
            row, col = key
            if not (1 <= row <= self.rows and 1 <= col <= self.cols):
                raise IndexError("matrix indices are 1-based and out of range")
            return self.matrix[row - 1][col - 1]
        if isinstance(key, int):
            if not 1 <= key <= self.rows:
                raise IndexError("matrix row indices are 1-based and out of range")
            return self.matrix[key - 1][:]
        raise TypeError("matrix indices must be an integer or (row, column) tuple")

    def __setitem__(self, key, value):
        if not isinstance(key, tuple) or len(key) != 2:
            raise TypeError("matrix assignment requires a (row, column) tuple")
        row, col = key
        if not (1 <= row <= self.rows and 1 <= col <= self.cols):
            raise IndexError("matrix indices are 1-based and out of range")
        self.matrix[row - 1][col - 1] = value
        self._sync_data()

    def reshape(self, rows: int, cols: int):
        if rows < 1 or cols < 1 or rows * cols != len(self.data):
            raise ValueError("reshape must preserve the number of elements")
        self.rows, self.cols = rows, cols
        self._sync_matrix()
        return self

    def asshape(self, rows: int, cols: int):
        return Matrix(rows, cols, self.data)

    def fromskipped(self, row: int, col: int):
        if not (1 <= row <= self.rows and 1 <= col <= self.cols):
            raise IndexError("row and column must be valid 1-based indices")
        values = [
            self.matrix[r][c]
            for r in range(self.rows) if r != row - 1
            for c in range(self.cols) if c != col - 1
        ]
        return Matrix(self.rows - 1, self.cols - 1, values)

    def __add__(self, other):
        if isinstance(other, (int, float, Decimal)):
            return Matrix(self.rows, self.cols, [value + other for value in self.data])
        if not isinstance(other, Matrix):
            return NotImplemented
        if self.dimensions != other.dimensions:
            raise ValueError("matrix dimensions must match for addition")
        return Matrix(self.rows, self.cols, [a + b for a, b in zip(self.data, other.data)])

    __radd__ = __add__

    def __sub__(self, other):
        if isinstance(other, (int, float, Decimal)):
            return Matrix(self.rows, self.cols, [value - other for value in self.data])
        if not isinstance(other, Matrix):
            return NotImplemented
        if self.dimensions != other.dimensions:
            raise ValueError("matrix dimensions must match for subtraction")
        return Matrix(self.rows, self.cols, [a - b for a, b in zip(self.data, other.data)])

    def __rsub__(self, other):
        if isinstance(other, (int, float, Decimal)):
            return Matrix(self.rows, self.cols, [other - value for value in self.data])
        return NotImplemented

    def __mul__(self, other):
        if isinstance(other, Matrix):
            raise TypeError("use @ for matrix multiplication")
        if not isinstance(other, (int, float, Decimal)):
            return NotImplemented
        return Matrix(self.rows, self.cols, [value * other for value in self.data])

    def __rmul__(self, other):
        return self.__mul__(other)

    def __truediv__(self, scalar):
        if not isinstance(scalar, (int, float, Decimal)):
            return NotImplemented
        if scalar == 0:
            raise ZeroDivisionError("division by zero")
        return Matrix(self.rows, self.cols, [value / scalar for value in self.data])

    def __neg__(self):
        return self * -1

    def __pos__(self):
        return self

    def __matmul__(self, other):
        if not isinstance(other, Matrix):
            return NotImplemented
        if self.cols != other.rows:
            raise ValueError(f"cannot multiply matrix dimensions {self.dimensions} and {other.dimensions}")
        result = []
        for i in range(self.rows):
            for j in range(other.cols):
                result.append(sum(self.matrix[i][k] * other.matrix[k][j]
                                  for k in range(self.cols)))
        return Matrix(self.rows, other.cols, result)

    def determinant(self, tolerance=1e-12):
        if not self.issquare():
            raise ValueError("determinant requires a square matrix")
        work = [[float(value) for value in row] for row in self.matrix]
        determinant = 1.0
        for column in range(self.rows):
            pivot = max(range(column, self.rows), key=lambda r: abs(work[r][column]))
            if abs(work[pivot][column]) < tolerance:
                return 0.0
            if pivot != column:
                work[column], work[pivot] = work[pivot], work[column]
                determinant *= -1
            pivot_value = work[column][column]
            determinant *= pivot_value
            for row in range(column + 1, self.rows):
                factor = work[row][column] / pivot_value
                for j in range(column + 1, self.cols):
                    work[row][j] -= factor * work[column][j]
        return determinant

    def __abs__(self):
        return self.determinant()

    def inverse(self, tolerance=1e-12):
        if not self.issquare():
            raise ValueError("inverse requires a square matrix")
        size = self.rows
        augmented = [
            [float(value) for value in self.matrix[i]] + [float(i == j) for j in range(size)]
            for i in range(size)
        ]
        for column in range(size):
            pivot = max(range(column, size), key=lambda r: abs(augmented[r][column]))
            if abs(augmented[pivot][column]) < tolerance:
                raise ValueError("matrix is singular and cannot be inverted")
            augmented[column], augmented[pivot] = augmented[pivot], augmented[column]
            divisor = augmented[column][column]
            augmented[column] = [value / divisor for value in augmented[column]]
            for row in range(size):
                if row == column:
                    continue
                factor = augmented[row][column]
                augmented[row] = [a - factor * b for a, b in zip(augmented[row], augmented[column])]
        return Matrix(size, size, [value for row in augmented for value in row[size:]])

    def solve(self, vector, tolerance=1e-12):
        if not self.issquare():
            raise ValueError("linear solving requires a square coefficient matrix")
        vector = list(vector)
        if len(vector) != self.rows:
            raise ValueError("right-hand vector has the wrong length")
        size = self.rows
        augmented = [[float(value) for value in self.matrix[i]] + [float(vector[i])]
                     for i in range(size)]
        for column in range(size):
            pivot = max(range(column, size), key=lambda r: abs(augmented[r][column]))
            if abs(augmented[pivot][column]) < tolerance:
                raise ValueError("system has no unique solution")
            augmented[column], augmented[pivot] = augmented[pivot], augmented[column]
            divisor = augmented[column][column]
            augmented[column] = [value / divisor for value in augmented[column]]
            for row in range(size):
                if row == column:
                    continue
                factor = augmented[row][column]
                augmented[row] = [a - factor * b for a, b in zip(augmented[row], augmented[column])]
        return [row[-1] for row in augmented]

    def transpose(self):
        transposed = self.astransposed()
        self.rows, self.cols = transposed.rows, transposed.cols
        self.data, self.matrix = transposed.data, transposed.matrix
        return self

    def astransposed(self):
        return Matrix(self.cols, self.rows, [self.matrix[r][c]
                                             for c in range(self.cols)
                                             for r in range(self.rows)])

    def __repr__(self):
        return f"Matrix({self.rows}, {self.cols}, {self.data!r})"

    def __str__(self):
        width = max(len(str(value)) for value in self.data)
        if self.rows == 1:
            return "[" + "".join(f"{value:^{width + 2}}" for value in self.data) + "]"
        rendered = []
        for index, row in enumerate(self.matrix):
            left, right = ("┌", "┐") if index == 0 else (("└", "┘") if index == self.rows - 1 else ("│", "│"))
            rendered.append(left + "".join(f"{value:^{width + 2}}" for value in row) + right)
        return "\n".join(rendered)


def solve_system(equations, initial, tolerance=1e-10, max_iterations=100):
    trees = [parse_tree(item) if isinstance(item, str) else as_node(item)
             for item in equations]
    if not trees:
        raise ValueError("at least one equation is required")

    variables = sorted(set().union(*(tree.variables for tree in trees)))
    if not variables:
        raise ValueError("the system contains no variables")
    if len(trees) != len(variables):
        raise ValueError("Newton solving requires the same number of equations and variables")
    missing = set(variables) - set(initial)
    if missing:
        raise ValueError("missing initial value(s) for: " + ", ".join(sorted(missing)))

    point = [float(initial[name]) for name in variables]
    derivatives = [[tree.differentiate(name).simplify() for name in variables]
                   for tree in trees]

    def mapping(values):
        return dict(zip(variables, values))

    def residual(values):
        substitutions = mapping(values)
        return [tree.evaluate(substitutions) for tree in trees]

    def error(values):
        return max((abs(value) for value in values), default=0.0)

    for _ in range(max_iterations):
        current = residual(point)
        current_error = error(current)
        if current_error <= tolerance:
            return {name: _clean_number(complex(value))
                    for name, value in zip(variables, point)}

        substitutions = mapping(point)
        jacobian = Matrix([
            [derivative.evaluate(substitutions) for derivative in row]
            for row in derivatives
        ])
        step = jacobian.solve([-value for value in current])

        accepted = False
        scale = 1.0
        for _ in range(24):
            candidate = [value + scale * delta
                         for value, delta in zip(point, step)]
            try:
                candidate_error = error(residual(candidate))
            except (ArithmeticError, ValueError, OverflowError):
                candidate_error = math.inf
            if candidate_error < current_error:
                point = candidate
                accepted = True
                break
            scale *= 0.5

        if not accepted:
            raise ArithmeticError(
                "Newton iteration could not find a decreasing step; "
                "try a different initial guess"
            )

    raise ArithmeticError(
        "Newton solver did not converge within max_iterations; "
        "try a different initial guess or increase max_iterations"
    )