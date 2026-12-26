"""Symbolic algebra engine used by ChemQL's `algebra` command and `sym_*` functions.

The text accepted by `parse` is the same as what follows `algebra` in ChemQL.
Supported commands:
    let a = expression
    let a, b = expression
    f(x) = expression           (user-defined function)
    expression
    equation = 0
    diff x: expression          (derivative; rational functions too)
    integrate x: expression     (indefinite integral; ln/atan for rational functions)
    eval x=2, y=3: expression   (numeric value)
    set precision 300           (digits for roots/powers, 15-5000)
    set mode standard           (fractions; names sqrt(2), 3*pi/2 ... when it can)
    set mode decimal            (everything as decimals)
    set mode default            (shorter of fraction/decimal, favouring decimal)
    unset name                  (forget a variable, e.g. `unset e`)

More commands:
    diff x 2: expression        (second derivative; any order)
    integrate x from 0 to 3: expression     (definite integral; also \\int_0^3 f dx)
    limit x to 0: sin(x)/x      (limits; one-sided: `from left` / `from right`)
    series x around 0 order 5: e^x  (Taylor polynomial through degree 5)
    apart x: (2x + 3)/(x^2 - 1)   (partial-fraction decomposition)
    solve x^2 + y = 3; x - y = 1            (simultaneous equations, `;` separated)
    factor x: x^3 - x               (factor a polynomial over the rationals)
    table x=0..5 step 1: x^2        (value table)
    plot f(x)                       (interactive graph in your browser)
    plot x from -5 to 5: sin(x), x  (chosen range, several curves)
    gcd 12, 18 | lcm 4, 6 | factorint 360
    let A = \\begin{matrix}1 & 2 \\\\ 3 & 4\\end{matrix} (matrices: + - * / ^ ^T ^-1, det(A), inv(A),
                                     transpose(A), trace(A), identity(n), linsolve(A, b))
    let x = [1, 2, ... 10]          (lists; functions and expressions vectorise)
    ans                         (the previous result)
    let a = 2; let b = 3; a*b   (several statements on one line)
    vars | reset | help [topic]

Input accepts common LaTeX and Unicode maths: fractions, roots, Greek letters,
trigonometric/logarithmic functions, powers, absolute values, and finite sums/products.
Examples: \\frac{x}{y}, \\sqrt[3]{x}, \\sin{x}, \\ln{x}, \\log_{2}{8},
\\sum_{i=1}^{5}{i^2}, \\prod_{k=1}^{4}{k}, |x-1|, \\left|x-1\\right|, x², and √2.
More LaTeX (see `help latex`): \\sin^2 x, \\sin^{-1}(x), \\sinh, \\sech, \\arcsinh, \\lg, \\lb,
\\binom{n}{k}, {a \\over b}, \\lfloor x \\rfloor, \\lceil x \\rceil, \\max, \\min, \\bmod,
\\mod{a}{b} and \\operatorname{mod}(a,b),
\\leq \\geq \\neq, \\cdots, 30^\\circ, 50\\%, \\vec{v}, \\bar{x}, \\mathbb{R}, \\boxed{...}.
Environments: matrix/pmatrix/bmatrix/vmatrix/array, cases (piecewise), align/gather (systems).
Absolute values support solving, differentiation, evaluation, and supported integrals.
Limits use direct substitution where possible and symbolic L'Hopital differentiation
for supported single-quotient 0/0 forms, then sample each requested side when needed:
\\lim_{x\\to a} f(x), \\lim_{x\\to a^+} f(x), and \\lim_{x\\to\\infty} f(x).
Targets ±∞ use ±10^precision; sampled magnitudes at least 10^precision print as infinity.
Taylor polynomials support orders 0-20 and symbolic expansion points:
`series x around a order 4: sin(x)`.
Finite sums/products require integer constant bounds; their summands may contain variables.
Anything that can be a number can also be a variable: x^x, 2^x, e^(a*x), sin(x), ln(x + 1),
x!, (x + 1)^(1/2) stay symbolic and fold into numbers once the variables have values. They
can be differentiated, evaluated, and (for simple forms such as sin(2x), e^(3x), 2^x) integrated;
equations containing them are solved numerically for one variable between -10 and 10.

Division by a sum gives a rational function: (x^2-1)/(x-1) -> x + 1,
1/(x+1) + 1/(x-1) -> 2x/(x^2 - 1). Common factors are cancelled.

pi (also π) and e are predefined constants; `let e = ...` or `unset e` frees the name.
i is the imaginary unit: sqrt(-4) = 2i, i^2 = -1, 1/(1 + i), and Euler's identity
e^(i*pi) = e^(iπ) = -1; Re(z), Im(z), conj(z), abs(z). `let i = ...` (or using i as a function parameter) gives the name back to you.
`\\lambda = 4` and `let \\lambda = 4` set a Greek-letter variable; \\lambda I is λ times I.

Powers may be integers, decimals or fractions: x^0.2, x^(1/3), 2x^-0.5.
Postfix ! is factorial (real decimals use n! = Γ(n + 1)); postfix % means percentage (50% = 0.5).
Piecewise functions: f(x) = {x < 0: -x, x >= 0: x, 0}. A cases environment whose conditions
mention a variable without a value is shown as a piecewise expression
(\\begin{cases} 1 & x > 0 \\land x < 10 \\\\ -1 & \\text{otherwise} \\end{cases}).
Matrix entries may be variables ([[a, b], [c, d]]); det(A) is then an expression, and inv(A),
A*B, A^n stay symbolic. Numbers, variables and matrices multiply by juxtaposition (3M, x A, λ I).
I (or identity) is the identity matrix of any size: it prints as
    ┌ 1  0 ⋯ ┐ / │ 0  1 ⋯ │ / └ ⋮  ⋮ ⋱ ┘
and takes its size from the matrix it meets, so det(A - \\lambda I) = 0 gives the eigenvalues
of A. I_3 or identity(3) is a 3x3 identity. `let I = ...` gives the name back to you.
Matrices accept LaTeX \\begin{matrix}1 & 2 \\\\ 3 & 4\\end{matrix}.
Assignments are symbolic and are substituted when later expressions are parsed.
"""

from __future__ import annotations

import itertools
import json
import math
import operator
import os
import re
import tempfile
import webbrowser
from fractions import Fraction
from pathlib import Path

from . import helper

ENVIRONMENT: dict[str, helper.Expression | helper.Quotient] = {}
_PLOT_COUNTER = itertools.count(1)


def before_plot() -> None:
    """Hook called before a plot is written and opened (ChemQL uses it for sandbox checks)."""
MATRICES: dict = {}   # name -> helper.Matrix | SymbolicMatrix | IdentityMatrix
PIECEWISE_FUNCTIONS: dict[str, tuple[list[str], list[tuple[str, str]], str]] = {}


_NAME_PATTERN = re.compile(r"[^\W\d]\w*")

_PREDEFINED = {"pi": helper.pi_constant, "π": helper.pi_constant, "e": helper.e_constant}
_IMAGINARY_NAME = "i"
_builtin_names: set[str] = set(_PREDEFINED) | {_IMAGINARY_NAME}
helper.BUILTIN_NAMES = _builtin_names
_shadowed: set[str] = set()     # function parameters being parsed: `i` is theirs, not sqrt(-1)


def _refresh_constants() -> None:
    """(Re)compute pi and e at the current precision unless the user took the name."""
    for name in _builtin_names:
        if name in _PREDEFINED:
            ENVIRONMENT[name] = helper.Expression([helper.Term(_PREDEFINED[name]())])


_refresh_constants()

_SET_PATTERN = re.compile(r"set\s+(precision|mode)\s+(\S+)\s*(?://.*)?", re.IGNORECASE)
_UNSET_PATTERN = re.compile(r"unset\s+([^\W\d]\w*(?:\s*,\s*[^\W\d]\w*)*)")


def _power_expression(
    expression: helper.Expression,
    exponent,
) -> helper.Expression:
    """Raise an expression to a constant power (integer, decimal or fraction).

    Sums can only take non-negative integer powers.
    """
    if not isinstance(exponent, helper.Constant):
        exponent = helper.Constant(exponent)
    return expression ** exponent


_keeping_constants = False


def _set_keeping(value: bool) -> None:
    global _keeping_constants
    _keeping_constants = value


def _imaginary_free() -> bool:
    """True while `i` means sqrt(-1): nobody has assigned it or used it as a parameter."""
    return (_IMAGINARY_NAME in _builtin_names and _IMAGINARY_NAME not in ENVIRONMENT
            and _IMAGINARY_NAME not in MATRICES and _IMAGINARY_NAME not in _shadowed)


def _reduce_imaginary(expression):
    """Apply i^2 = -1: every power of i collapses to 1, i, -1 or -i."""
    if isinstance(expression, helper.Quotient):
        return _rationalize_quotient(expression.numerator, expression.denominator)
    if _IMAGINARY_NAME not in expression.variables or not _imaginary_free():
        return expression
    terms = []
    for term in expression.terms:
        power = term.variables.get(_IMAGINARY_NAME)
        if power is None:
            terms.append(term)
            continue
        if not isinstance(power, int):
            terms.append(term)
            continue
        remainder = power % 4
        variables = {k: v for k, v in term.variables.items() if k != _IMAGINARY_NAME}
        if remainder in (1, 3):
            variables[_IMAGINARY_NAME] = 1
        coefficient = -term.coefficient if remainder in (2, 3) else term.coefficient
        terms.append(helper.Term(coefficient, variables))
    return helper.Expression(terms)


def _rationalize(quotient):
    """Clear i from a denominator: n/(a + b*i) = n(a - b*i)/(a^2 + b^2)."""
    denominator = quotient.denominator
    if _IMAGINARY_NAME not in denominator.variables or not _imaginary_free():
        return helper.divide(quotient.numerator, quotient.denominator)
    real = helper.Expression([t for t in denominator.terms if _IMAGINARY_NAME not in t.variables])
    imaginary = helper.Expression([t for t in denominator.terms if _IMAGINARY_NAME in t.variables])
    conjugate = real - imaginary
    top = _reduce_imaginary(quotient.numerator * conjugate)
    bottom = _reduce_imaginary(denominator * conjugate)
    return helper.divide(top, bottom)


def _substitute(expression: helper.Expression, stack: tuple[str, ...] = ()) -> helper.Expression:
    """Expand assigned variables without mutating the stored expressions."""
    if isinstance(expression, helper.Quotient):
        return _rationalize_quotient(
            _substitute(expression.numerator, stack),
            _substitute(expression.denominator, stack),
        )

    result = helper.Expression([])

    for term in expression.terms:
        expanded = helper.Expression([helper.Term(term.coefficient, {})])
        for name, exponent in term.variables.items():
            atom_argument = helper.abs_argument(name)
            if name == _IMAGINARY_NAME and _imaginary_free():
                factor = helper.Expression([helper.Term(helper.Constant("1"), {name: exponent})])
            elif name in helper._ATOMS and name not in ENVIRONMENT:
                replacement = helper.rebuild_atom(name, lambda part: _substitute(part, stack))
                if (_free_names(replacement) - ({_IMAGINARY_NAME} if _imaginary_free() else set())
                        and not _keeping_constants):
                    # still symbolic: show e^x and sin(pi*x), not 2.71828...^x
                    _set_keeping(True)
                    try:
                        replacement = helper.rebuild_atom(name, lambda part: _substitute(part, stack))
                    finally:
                        _set_keeping(False)
                factor = _power_expression(replacement, exponent)
            elif atom_argument is not None and name not in ENVIRONMENT:
                replacement = helper.absolute_value(_substitute(atom_argument, stack))
                factor = _power_expression(replacement, exponent)
            elif _keeping_constants and name in _PREDEFINED and name in _builtin_names:
                factor = helper.Expression([helper.Term(helper.Constant("1"), {name: exponent})])
            elif name in ENVIRONMENT:
                if name in stack:
                    cycle = " -> ".join((*stack, name))
                    raise ValueError(f"cyclic variable assignment: {cycle}")
                replacement = _substitute(ENVIRONMENT[name], (*stack, name))
                factor = _power_expression(replacement, exponent)
            else:
                factor = helper.Expression([helper.Term(
                    helper.Constant("1"), {name: exponent}
                )])
            expanded = expanded * factor
        result = result + expanded

    return helper.simplify_abs(_reduce_imaginary(result))


def _rationalize_quotient(numerator, denominator):
    if isinstance(denominator, helper.Quotient) or isinstance(numerator, helper.Quotient):
        return helper.divide(numerator, denominator)
    numerator, denominator = _reduce_imaginary(numerator), _reduce_imaginary(denominator)
    if _IMAGINARY_NAME in denominator.variables and _imaginary_free() and denominator.terms:
        return _rationalize(helper.Quotient(numerator, denominator))
    return helper.divide(numerator, denominator)


def _vector_literal(source: str):
    """Parse [a, b, ... end] and [a, ..., end] into symbolic values."""
    if not (source.startswith("[") and source.endswith("]")):
        return None
    inner = source[1:-1].strip()
    if not inner:
        return []
    # Ellipsis may have optional commas on either side.
    marker = re.search(r",?\s*\.\.\.\s*,? ", inner)
    if marker is None:
        marker = re.search(r",?\s*\.\.\.\s*,?", inner)
    if marker:
        left = inner[:marker.start()].rstrip(" ,")
        right = inner[marker.end():].strip(" ,")
        starts = _split_top_level(left) if left else []
        ends = _split_top_level(right) if right else []
        if not starts or len(ends) != 1:
            raise helper.ExpressionSyntaxError("a range list needs a start and an end")
        values = [_substitute(helper.parse_expression(part)) for part in starts]
        end_expr = _substitute(helper.parse_expression(ends[0]))
        if any(v.variables for v in values) or end_expr.variables:
            raise helper.ExpressionSyntaxError("range list bounds must be numeric")
        nums = [float(v.evaluate()) for v in values]
        end = float(end_expr.evaluate())
        step = nums[-1] - nums[-2] if len(nums) >= 2 else 1.0
        if step == 0 or (end - nums[-1]) * step < 0:
            raise helper.ExpressionSyntaxError("range step must move towards the end")
        count = int(math.floor((end - nums[-1]) / step + 1e-10))
        if len(values) + count > 10000:
            raise ValueError("lists are limited to 10000 elements")
        for i in range(1, count + 1):
            values.append(_scalar_constant(nums[-1] + i * step))
        return values
    return [_substitute(helper.parse_expression(part)) for part in _split_top_level(inner)]


def _vectorized_expression(source: str):
    """Evaluate expressions element-wise for list variables and inline list literals."""
    temporary = {}
    rewritten = source
    index = 0
    pattern = re.compile(r"\[(?:[^\[\]]|\[[^\[\]]*\])*\]")
    while True:
        match = pattern.search(rewritten)
        if not match:
            break
        values = _vector_literal(match.group())
        if values is None:
            break
        key = f"__vector_arg_{index}"
        temporary[key] = values
        rewritten = rewritten[:match.start()] + key + rewritten[match.end():]
        index += 1
    saved_temp = {k: ENVIRONMENT.get(k) for k in temporary}
    ENVIRONMENT.update(temporary)
    try:
        names = {
            name for name in ENVIRONMENT
            if isinstance(ENVIRONMENT[name], list)
            and re.search(rf"(?<![\w]){re.escape(name)}(?![\w])", rewritten)
        }
        if not names:
            return None
        lengths = {len(ENVIRONMENT[name]) for name in names}
        if len(lengths) != 1:
            raise ValueError("all lists in an expression must have the same length")
        saved = {name: ENVIRONMENT[name] for name in names}
        output = []
        try:
            for lane in range(next(iter(lengths))):
                for name in names:
                    ENVIRONMENT[name] = saved[name][lane]
                output.append(_substitute(helper.parse_expression(rewritten)))
        finally:
            ENVIRONMENT.update(saved)
        return output
    finally:
        for key, old_value in saved_temp.items():
            if old_value is None:
                ENVIRONMENT.pop(key, None)
            else:
                ENVIRONMENT[key] = old_value


def _parse_assignment(source: str):
    assignment = source[4:].strip()
    if "=" not in assignment:
        raise helper.ExpressionSyntaxError("assignment must use: let name = expression")

    names_text, expression_text = assignment.split("=", 1)
    if "\\" in names_text:
        names_text = helper.translate_input(names_text)     # let \lambda = 4
    names = [name.strip() for name in names_text.split(",")]
    if not names or any(not _NAME_PATTERN.fullmatch(name) for name in names):
        raise helper.ExpressionSyntaxError("assignment contains an invalid variable name")
    if not expression_text.strip():
        raise helper.ExpressionSyntaxError("assignment expression cannot be empty")

    expression_text = expression_text.strip()
    value = _vector_literal(expression_text)
    if value is None:
        value = _vectorized_expression(expression_text)
    if value is None:
        value = _substitute(helper.parse_expression(expression_text))
    for name in names:
        MATRICES.pop(name, None)
        ENVIRONMENT[name] = (
            value if isinstance(value, (list, helper.Quotient))
            else helper.Expression(list(value.terms))
        )
    _builtin_names.difference_update(names)
    return None


def _parse_set(match: re.Match):
    setting, value = match.group(1).lower(), match.group(2)
    if setting == "precision":
        try:
            digits = int(value)
        except ValueError:
            raise helper.ExpressionSyntaxError("precision must be a whole number")
        helper.set_precision(digits)
        _refresh_constants()
        return f"precision set to {digits}"
    helper.set_mode(value)
    return f"mode set to {helper.get_mode()}"


def _parse_unset(match: re.Match):
    for name in (n.strip() for n in match.group(1).split(",")):
        ENVIRONMENT.pop(name, None)
        MATRICES.pop(name, None)
        _builtin_names.discard(name)
    return None


_COMMAND_PATTERN = re.compile(r"(diff|integrate|eval)\s+([^:]*?)\s*:\s*(.+)", re.DOTALL)


class NotANumber(helper.ExpressionSyntaxError):
    """An expression still contains variables where a number was needed."""


def _constant_float(text: str) -> float:
    value = _substitute(helper.parse_expression(text))
    if _free_names(value):
        raise NotANumber(f"{text!r} is not a number")
    return float(value.evaluate())


def _tree_evaluator(text: str):
    """Evaluator for expressions the polynomial parser rejects (sin(x), floor(x) ...)."""
    tree = helper.parse_tree(text)
    constants = {}
    for name in tree.variables:
        if name in ENVIRONMENT or _numeric_name(name):
            try:
                constants[name] = _constant_float(name)
            except Exception:
                pass
    return lambda values: tree.evaluate({**constants, **values})


def _eval_assignments(arguments: str) -> dict:
    values = {}
    for assignment in filter(None, (a.strip() for a in arguments.split(","))):
        name, sep, value_text = assignment.partition("=")
        if not sep or not _NAME_PATTERN.fullmatch(name.strip()):
            raise helper.ExpressionSyntaxError("usage: eval x=2, y=3: expression")
        values[name.strip()] = _constant_float(value_text)
    return values


def _symbolic_assignments(arguments: str):
    """`eval x=y+1: ...` with a value that has variables: the values as expressions, else None."""
    values, symbolic = {}, False
    for assignment in filter(None, (a.strip() for a in arguments.split(","))):
        name, sep, value_text = assignment.partition("=")
        if not sep or not _NAME_PATTERN.fullmatch(name.strip()):
            raise helper.ExpressionSyntaxError("usage: eval x=2, y=3: expression")
        value = _substitute(helper.parse_expression(value_text))
        symbolic = symbolic or bool(_free_names(value))
        values[name.strip()] = value
    return values if symbolic else None


def _tree_derivative(arguments: str, expression_text: str):
    order_match = re.fullmatch(r"([^\W\d]\w*)(?:\s+(\d+))?", arguments)
    if not order_match:
        raise helper.ExpressionSyntaxError("usage: diff x: expression")
    name, order = order_match.group(1), int(order_match.group(2) or 1)
    if not 1 <= order <= 50:
        raise helper.ExpressionSyntaxError("derivative order must be 1-50")
    tree = helper.parse_tree(expression_text)
    for _ in range(order):
        tree = helper.differentiate(tree, name)
    return str(tree)


def _parse_command(match: re.Match):
    """diff x: expr | integrate x: expr | eval x=2, y=3: expr"""
    command, arguments, expression_text = match.groups()
    try:
        expression = _substitute(helper.parse_expression(expression_text))
    except helper.ExpressionSyntaxError:
        # sin(x), ln(x), sinh(x) ... with a free variable: use the expression tree.
        if command == "diff":
            return _tree_derivative(arguments, expression_text)
        if command == "eval":
            evaluate = _tree_evaluator(expression_text)
            return helper._clean_number(complex(evaluate(_eval_assignments(arguments))))
        raise

    if command == "integrate":
        bounds = _BOUNDS_PATTERN.fullmatch(arguments)
        if bounds:
            return _definite_integral(expression, *bounds.groups())

    if command in ("diff", "integrate"):
        order_match = re.fullmatch(r"([^\W\d]\w*)(?:\s+(\d+))?", arguments)
        if not order_match or (command == "integrate" and order_match.group(2)):
            raise helper.ExpressionSyntaxError(f"usage: {command} x: expression")
        name, order = order_match.group(1), int(order_match.group(2) or 1)
        if command == "diff":
            if not 1 <= order <= 50:
                raise helper.ExpressionSyntaxError("derivative order must be 1-50")
            for _ in range(order):
                expression = expression.differentiate(name)
            return expression
        return f"{expression.integrate(name)} + C"

    symbolic = _symbolic_assignments(arguments)
    if symbolic is not None:
        return _substitute(helper._substitute_variables(expression, symbolic))
    values = _eval_assignments(arguments)
    return helper._clean_number(complex(expression.evaluate(values)))


_BOUNDS_PATTERN = re.compile(
    r"([^\W\d]\w*)\s+from\s+(.+?)\s+to\s+(.+)", re.DOTALL
)


def _check_singularities(expression, name: str, low: float, high: float) -> None:
    """Refuse integrals whose integrand blows up inside [low, high]."""
    if isinstance(expression, helper.Quotient):
        try:
            roots = expression.denominator.solve()
        except Exception:
            roots = {}
        for root in next(iter(roots.values()), []):
            value = complex(root)
            if abs(value.imag) < 1e-9 and low - 1e-12 <= value.real <= high + 1e-12:
                raise ValueError(
                    f"the integrand is undefined at {name} = {helper._clean_number(value)}; "
                    "the integral diverges"
                )
        return
    for term in expression.terms:
        power = term.variables.get(name)
        if power is not None and float(power) < 0 and low <= 0 <= high:
            raise ValueError(f"the integrand is undefined at {name} = 0; the integral diverges")


def _definite_integral(expression, name: str, lower_text: str, upper_text: str):
    try:
        low, high = _constant_float(lower_text), _constant_float(upper_text)
    except NotANumber:
        # a symbolic bound: F(b) - F(a)
        antiderivative = expression.integrate(name)
        if isinstance(antiderivative, helper.Antiderivative):
            raise helper.ExpressionSyntaxError(
                "this integral needs numeric bounds (its antiderivative contains ln or atan)")
        upper = _substitute(helper.parse_expression(upper_text))
        lower = _substitute(helper.parse_expression(lower_text))
        return _substitute(helper._substitute_variables(antiderivative, {name: upper})
                           - helper._substitute_variables(antiderivative, {name: lower}))
    if low == high:
        return 0
    _check_singularities(expression, name, min(low, high), max(low, high))
    antiderivative = expression.integrate(name)
    try:
        value = (antiderivative.evaluate({name: high})
                 - antiderivative.evaluate({name: low}))
    except (KeyError, TypeError) as exc:
        raise helper.ExpressionSyntaxError(
            "definite integrals need numeric bounds and no other free variables"
        ) from exc
    except (ValueError, ZeroDivisionError) as exc:
        raise ValueError(f"the integral is not defined on this interval ({exc})") from exc
    return helper._clean_number(complex(value))


_LATEX_DEFINITE = re.compile(
    r"\\int\s*_\s*(\{[^{}]*\}|\\?\w+)\s*\^\s*(\{[^{}]*\}|\\?\w+)\s*(.+?)"
    r"\s*(?:\\[,;:!]|\\ )*\s*d\s*([^\W\d_])\s*",
    re.DOTALL,
)

_LATEX_DERIVATIVE = re.compile(
    r"\\d?frac\s*\{\s*d\s*\}\s*\{\s*d\s*([^\W\d_]\w*)\s*\}\s*(.+)", re.DOTALL
)
_LATEX_INTEGRAL = re.compile(
    r"\\int\b\s*(.+?)\s*(?:\\[,;:!]|\\ )*\s*d\s*([^\W\d_])\s*", re.DOTALL
)
_LIMIT_COMMAND = re.compile(
    r"__limit__\s+([^\W\d]\w*)\s+(both|left|right)\s+(.+?)\s*:\s*(.+)", re.DOTALL
)
_TEXT_LIMIT_COMMAND = re.compile(
    r"(?:limit|lim)\s+([^\W\d]\w*)\s+(?:to|->)\s*(.+?)"
    r"(?:\s+from\s+(left|right))?\s*:\s*(.+)",
    re.DOTALL | re.IGNORECASE,
)


def _latex_limit(source: str) -> str | None:
    prefix = re.match(r"\\lim(?![A-Za-z])(?:\s*\\limits)?\s*_\s*", source)
    if prefix is None:
        return None
    if prefix.end() >= len(source) or source[prefix.end()] != "{":
        raise helper.ExpressionSyntaxError(
            r"write limits as \lim_{x\to a} f(x)"
        )

    condition, body_start = helper._latex_group(source, prefix.end())
    arrow = re.search(r"\\to\b|->|→", condition)
    if arrow is None:
        raise helper.ExpressionSyntaxError("a limit subscript needs x\\to a")
    variable = helper.translate_input(condition[:arrow.start()]).strip()
    if not _NAME_PATTERN.fullmatch(variable):
        raise helper.ExpressionSyntaxError("a limit variable must be a single name")

    target = condition[arrow.end():].strip()
    direction = "both"
    side = re.search(r"\s*\^\s*(?:\{\s*([+-])\s*\}|([+-]))\s*$", target)
    if side:
        direction = "right" if (side.group(1) or side.group(2)) == "+" else "left"
        target = target[:side.start()].strip()

    infinity = re.fullmatch(r"([+-]?)\s*(?:\\infty|∞|infinity|inf)", target, re.IGNORECASE)
    if infinity:
        sign = "-" if infinity.group(1) == "-" else "+"
        target = sign + "infinity"
    if not target:
        raise helper.ExpressionSyntaxError("a limit target is required")

    body = source[body_start:].strip()
    if not body:
        raise helper.ExpressionSyntaxError("a limit expression is required")
    return f"__limit__ {variable} {direction} {target}: {body}"


def _format_limit_value(value) -> str:
    if isinstance(value, complex):
        if value.imag:
            return _complex_text(value)
        value = value.real
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e15:
        return str(int(value))
    return str(value)


def _single_fraction(text: str) -> tuple[str, str] | None:
    """Return numerator and denominator for one top-level quotient."""
    text = text.strip()
    while text.startswith("(") and text.endswith(")"):
        depth = 0
        wraps_all = True
        for index, char in enumerate(text):
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0 and index != len(text) - 1:
                    wraps_all = False
                    break
        if not wraps_all or depth != 0:
            break
        text = text[1:-1].strip()

    depth = 0
    division = None
    for index, char in enumerate(text):
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        elif depth == 0:
            if char == "/":
                if division is not None:
                    return None
                division = index
            elif char in "+*":
                return None
            elif char == "-" and index > 0 and text[index - 1] not in "eE^":
                return None
    if division is None:
        return None
    numerator, denominator = text[:division].strip(), text[division + 1:].strip()
    if not numerator or not denominator:
        return None
    return numerator, denominator


def _l_hopital_value(variable: str, target: float, body: str):
    parts = _single_fraction(body)
    if parts is None:
        return False, None
    try:
        numerator = _substitute(helper.parse_expression(parts[0]))
        denominator = _substitute(helper.parse_expression(parts[1]))
        if (_free_names(numerator) | _free_names(denominator)) - {variable}:
            return False, None
        for _ in range(12):
            top = numerator.evaluate({variable: target})
            bottom = denominator.evaluate({variable: target})
            if not isinstance(top, (int, float, complex)) or not isinstance(bottom, (int, float, complex)):
                return False, None
            if bottom != 0:
                return True, top / bottom
            if top != 0:
                return False, None
            numerator = numerator.differentiate(variable)
            denominator = denominator.differentiate(variable)
    except (ValueError, ArithmeticError, TypeError, ZeroDivisionError):
        return False, None
    return False, None


def _evaluate_limit(variable: str, direction: str, target_text: str, body: str) -> str:
    precision = helper.get_precision()
    magnitude = 10.0 ** min(precision, 308)
    infinity_cutoff = math.nextafter(magnitude, -math.inf)
    epsilon = 10.0 ** -min(precision, 323)
    infinity = re.fullmatch(r"([+-])infinity", target_text, re.IGNORECASE)

    had_value = variable in ENVIRONMENT
    previous_value = ENVIRONMENT.pop(variable, None)
    try:
        expression = _substitute(helper.parse_expression(body))
        free = _free_names(expression) - {variable}
        if free:
            raise helper.ExpressionSyntaxError(
                "a limit expression has unsupplied variable(s): " + ", ".join(sorted(free))
            )
    finally:
        if had_value:
            ENVIRONMENT[variable] = previous_value

    def evaluate_at(sample: float, side: str):
        try:
            value = expression.evaluate({variable: sample})
        except OverflowError:
            return math.inf
        except (ValueError, ZeroDivisionError, ArithmeticError) as exc:
            raise helper.ExpressionSyntaxError(
                f"the {side} limit is not defined at its sample point"
            ) from exc

        if isinstance(value, complex):
            if math.isnan(value.real) or math.isnan(value.imag):
                raise helper.ExpressionSyntaxError(f"the {side} limit is undefined")
            if not math.isfinite(value.real) or not math.isfinite(value.imag) or abs(value) >= infinity_cutoff:
                return -math.inf if value.real < 0 else math.inf
            return value
        if not isinstance(value, (int, float)):
            raise helper.ExpressionSyntaxError("limits require a numeric expression")
        if math.isnan(value):
            raise helper.ExpressionSyntaxError(f"the {side} limit is undefined")
        if not math.isfinite(value) or abs(value) >= infinity_cutoff:
            return math.copysign(math.inf, value)
        return value

    if infinity:
        sample = magnitude if infinity.group(1) == "+" else -magnitude
        result = evaluate_at(sample, "infinite-target")
        return "infinity" if result == math.inf else "-infinity" if result == -math.inf else _format_limit_value(result)

    try:
        target = _constant_float(target_text)
    except (NotANumber, ValueError, ArithmeticError) as exc:
        raise helper.ExpressionSyntaxError("a limit target must be a numeric value") from exc

    def offset(sign: int) -> float:
        sample = target + sign * epsilon
        if sample == target:
            sample = math.nextafter(target, math.inf if sign > 0 else -math.inf)
        return sample

    try:
        point_value = evaluate_at(target, "target")
    except helper.ExpressionSyntaxError:
        point_value = None

    if point_value is None:
        found, value = _l_hopital_value(variable, target, body)
        if found:
            return _format_limit_value(value)

    def agrees_with_point(value) -> bool:
        if point_value is None:
            return False
        if isinstance(point_value, complex):
            point_finite = math.isfinite(point_value.real) and math.isfinite(point_value.imag)
        else:
            point_finite = math.isfinite(point_value)
        if not point_finite:
            return False
        if isinstance(value, complex):
            value_finite = math.isfinite(value.real) and math.isfinite(value.imag)
        else:
            value_finite = math.isfinite(value)
        if not value_finite:
            return False
        scale = max(1.0, abs(point_value), abs(value))
        tolerance = max(epsilon * 8, math.ulp(scale) * 8)
        return abs(point_value - value) <= tolerance

    if direction == "left":
        result = evaluate_at(offset(-1), "left-hand")
        if agrees_with_point(result):
            return _format_limit_value(point_value)
        return "infinity" if result == math.inf else "-infinity" if result == -math.inf else _format_limit_value(result)
    if direction == "right":
        result = evaluate_at(offset(1), "right-hand")
        if agrees_with_point(result):
            return _format_limit_value(point_value)
        return "infinity" if result == math.inf else "-infinity" if result == -math.inf else _format_limit_value(result)

    left = evaluate_at(offset(-1), "left-hand")
    right = evaluate_at(offset(1), "right-hand")
    if agrees_with_point(left) and agrees_with_point(right):
        return _format_limit_value(point_value)
    if left == right:
        return "infinity" if left == math.inf else "-infinity" if left == -math.inf else _format_limit_value(left)
    left_text = "infinity" if left == math.inf else "-infinity" if left == -math.inf else _format_limit_value(left)
    right_text = "infinity" if right == math.inf else "-infinity" if right == -math.inf else _format_limit_value(right)
    return f"left limit: {left_text}; right limit: {right_text}"


def _latex_calculus(source: str) -> str:
    limit = _latex_limit(source)
    if limit is not None:
        return limit
    source = re.sub(r"\\(?:mathrm|operatorname|text)\s*\{\s*d\s*\}", "d", source)
    derivative = _LATEX_DERIVATIVE.fullmatch(source)
    if derivative:
        return f"diff {derivative.group(1)}: {derivative.group(2)}"
    definite = _LATEX_DEFINITE.fullmatch(source)
    if definite:
        low, high, body, variable = definite.groups()
        low, high = low.strip("{} "), high.strip("{} ")
        return f"integrate {variable} from {low} to {high}: {body}"
    integral = _LATEX_INTEGRAL.fullmatch(source)
    if integral:
        return f"integrate {integral.group(2)}: {integral.group(1)}"
    if re.match(r"\\int", source):
        raise helper.ExpressionSyntaxError(
            "write integrals as \\int f \\, dx or \\int_a^b f \\, dx"
        )
    return source


# ---------------------------------------------------------------------------
# Extra commands: factor, table, gcd/lcm/factorint, vars, reset, help
# ---------------------------------------------------------------------------

def _number_text(value: float) -> str:
    cleaned = helper._clean_number(complex(value))
    if isinstance(cleaned, float) and helper.get_mode() == "standard":
        fraction = Fraction(cleaned).limit_denominator(1000)
        if fraction.denominator > 1 and abs(float(fraction) - cleaned) < 1e-9:
            return f"{fraction.numerator}/{fraction.denominator}"
    return str(cleaned)


def _scalar_constant(value) -> helper.Expression:
    return helper.Expression([helper.Term(helper.Constant(format(value, ".15g")
                                                          if isinstance(value, float)
                                                          else str(value)))])


def _remember(result) -> None:
    """Keep the latest result available as `ans`."""
    try:
        if isinstance(result, list):
            ENVIRONMENT["ans"] = list(result)
        elif isinstance(result, (helper.Expression, helper.Quotient)):
            ENVIRONMENT["ans"] = result
        elif isinstance(result, (PiecewiseResult, complex)):
            return
        elif isinstance(result, (int, float)) and not isinstance(result, bool):
            ENVIRONMENT["ans"] = _scalar_constant(result)
        else:
            return
    except ValueError:
        return
    MATRICES.pop("ans", None)
    _builtin_names.discard("ans")


def _integers(text: str, minimum: int = 1) -> list[int]:
    numbers = []
    for part in text.split(","):
        value = _constant_float(part.strip())
        if value != int(value) or abs(value) < minimum - 1:
            raise helper.ExpressionSyntaxError("expected whole numbers")
        numbers.append(int(value))
    return numbers


def _factorint(n: int) -> str:
    if n < 2:
        raise ValueError("factorint needs an integer of at least 2")
    if n > 10 ** 14:
        raise ValueError("factorint supports numbers up to 10^14")
    factors: dict[int, int] = {}
    divisor = 2
    while divisor * divisor <= n:
        while n % divisor == 0:
            factors[divisor] = factors.get(divisor, 0) + 1
            n //= divisor
        divisor += 1 if divisor == 2 else 2
    if n > 1:
        factors[n] = factors.get(n, 0) + 1
    return "*".join(f"{p}^{k}" if k > 1 else str(p) for p, k in factors.items())


_NUMBER_COMMAND = re.compile(r"(gcd|lcm|factorint)\s+(.+)", re.DOTALL)


def _number_command(match: re.Match):
    command, text = match.groups()
    numbers = _integers(text, minimum=1 if command == "factorint" else 0)
    if command == "factorint":
        if len(numbers) != 1:
            raise helper.ExpressionSyntaxError("usage: factorint n")
        return _factorint(numbers[0])
    if len(numbers) < 2:
        raise helper.ExpressionSyntaxError(f"usage: {command} a, b, ...")
    result = numbers[0]
    for value in numbers[1:]:
        result = math.gcd(result, value) if command == "gcd" else (
            abs(result * value) // math.gcd(result, value) if result and value else 0
        )
    return abs(result)


def _fraction_of(constant) -> Fraction:
    numerator, denominator = int(constant.numerator), int(constant.denominator)
    if denominator > 10 ** 9 or abs(numerator) > 10 ** 18:
        raise ValueError("factor only supports polynomials with rational coefficients")
    return Fraction(numerator, denominator)


def _poly_text(coefficients: list[int], variable: str) -> str:
    """Integer coefficients (low -> high) written highest power first."""
    pieces = []
    for power in range(len(coefficients) - 1, -1, -1):
        c = coefficients[power]
        if c == 0:
            continue
        body = variable if power == 1 else (f"{variable}^{power}" if power > 1 else "")
        text = ("" if abs(c) == 1 and body else str(abs(c))) + body
        if not pieces:
            pieces.append(("-" if c < 0 else "") + text)
        else:
            pieces.append(f" {'-' if c < 0 else '+'} {text}")
    return "".join(pieces) or "0"


def _divide_linear(poly: list[int], q: int, p: int) -> list[int]:
    """Divide integer polynomial (low->high) by (q*x - p); the division is exact."""
    remainder = [Fraction(c) for c in poly]
    quotient = [Fraction(0)] * (len(poly) - 1)
    for i in range(len(poly) - 1, 0, -1):
        quotient[i - 1] = remainder[i] / q
        remainder[i - 1] += quotient[i - 1] * p
        remainder[i] = Fraction(0)
    return [int(c) for c in quotient]


def _factor_command(variable: str, expression) -> str:
    if isinstance(expression, helper.Quotient):
        raise ValueError("factor works on polynomials, not rational functions")
    coefficients = helper._coefficient_list(expression, variable)
    fractions = [_fraction_of(c) for c in coefficients]
    while len(fractions) > 1 and fractions[-1] == 0:
        fractions.pop()

    lcm = 1
    for f in fractions:
        lcm = lcm * f.denominator // math.gcd(lcm, f.denominator)
    integers = [int(f * lcm) for f in fractions]
    content = 0
    for c in integers:
        content = math.gcd(content, abs(c))
    if content == 0:
        return "0"
    if integers[-1] < 0:
        content = -content
    integers = [c // content for c in integers]
    scale = Fraction(content, lcm)

    factors: list[tuple[str, int]] = []
    zeros = 0
    while len(integers) > 1 and integers[0] == 0:
        integers, zeros = integers[1:], zeros + 1
    if zeros:
        factors.append((variable, zeros))

    while len(integers) > 2:
        root = helper._find_rational_root([helper.Constant(str(c)) for c in integers])
        if root is None:
            break
        p, q = int(root.numerator), int(root.denominator)
        multiplicity = 0
        while len(integers) > 1 and sum(
                c * Fraction(p, q) ** i for i, c in enumerate(integers)) == 0:
            integers = _divide_linear(integers, q, p)
            multiplicity += 1
        factors.append((_poly_text([-p, q], variable), multiplicity))

    if len(integers) >= 2:
        factors.append((_poly_text(integers, variable), 1))
    elif integers and integers[0] != 1:
        scale *= integers[0]

    parts = []
    bare = len(factors) == 1 and factors[0][1] == 1 and scale == 1
    for text, power in factors:
        wrapped = text if text == variable or bare else f"({text})"
        parts.append(wrapped + (f"^{power}" if power > 1 else ""))
    if scale == 1:
        prefix = ""
    elif scale == -1:
        prefix = "-"
    elif scale.denominator == 1:
        prefix = str(scale.numerator)
    else:
        prefix = f"({scale.numerator}/{scale.denominator})"
    return (prefix + "".join(parts)) or str(scale)


_FACTOR_PATTERN = re.compile(r"factor\s+(?:([^\W\d]\w*)\s*:\s*)?(.+)", re.DOTALL)
_PARTIAL_PATTERN = re.compile(
    r"(?:apart|partial(?:\s+fractions?)?)\s+([^\W\d]\w*)\s*:\s*(.+)",
    re.DOTALL | re.IGNORECASE,
)


def _factor_input(match: re.Match):
    variable, text = match.groups()
    expression = _substitute(helper.parse_expression(text.strip()))
    if variable is None:
        names = sorted(expression.variables)
        if len(names) != 1:
            raise helper.ExpressionSyntaxError("usage: factor x: expression")
        variable = names[0]
    return _factor_command(variable, expression)


def _partial_fractions_input(match: re.Match):
    variable, text = match.groups()
    expression = _substitute(helper.parse_expression(text.strip()))
    if expression.variables - {variable}:
        raise helper.ExpressionSyntaxError(
            f"partial fractions support only the variable {variable!r}"
        )
    return helper.partial_fractions(expression, variable)


_TABLE_PATTERN = re.compile(
    r"table\s+([^\W\d]\w*)\s*=\s*(.+?)\s*(?:\.\.|\bto\b)\s*(.+?)"
    r"(?:\s+step\s+(.+?))?\s*:\s*(.+)",
    re.DOTALL,
)


def _table_input(match: re.Match):
    name, start_text, stop_text, step_text, expression_text = match.groups()
    start, stop = _constant_float(start_text), _constant_float(stop_text)
    step = _constant_float(step_text) if step_text else 1.0
    if step == 0 or (stop - start) * step < 0:
        raise helper.ExpressionSyntaxError("step must move from the start towards the end")
    count = int(math.floor((stop - start) / step + 1e-9)) + 1
    if count > 1000:
        raise ValueError("tables are limited to 1000 rows")
    try:
        evaluate = _substitute(helper.parse_expression(expression_text.strip())).evaluate
    except helper.ExpressionSyntaxError:
        evaluate = _tree_evaluator(expression_text.strip())
    rows = []
    for i in range(count):
        x = start + i * step
        try:
            y = _number_text(complex(evaluate({name: x})))
        except Exception:
            y = "undefined"
        rows.append(f"{name} = {_number_text(x)}\t{y}")
    return "\n".join(rows)


_SERIES_PATTERN = re.compile(
    r"(?:series|taylor)\s+([^\W\d]\w*)\s+(?:around|at)\s+(.+?)"
    r"\s+order\s+([+-]?\d+)\s*:\s*(.+)",
    re.DOTALL | re.IGNORECASE,
)


def _series_input(match: re.Match):
    variable, center_text, order_text, body = match.groups()
    order = int(order_text)
    if not 0 <= order <= 20:
        raise helper.ExpressionSyntaxError("Taylor order must be between 0 and 20")

    center = _substitute(helper.parse_expression(center_text.strip()))
    if variable in _free_names(center):
        raise helper.ExpressionSyntaxError("the expansion point cannot depend on the expansion variable")
    derivative = _substitute(helper.parse_expression(body.strip()))
    variable_expression = helper.parse_expression(variable)
    displacement = variable_expression - center
    result = helper.Expression([])

    for degree in range(order + 1):
        coefficient = helper._substitute_variables(derivative, {variable: center})
        result += coefficient * displacement ** degree / helper.Constant(math.factorial(degree))
        derivative = derivative.differentiate(variable)
    return str(result)


def _display_list(values: list) -> str:
    return "[ " + ", ".join(str(value) for value in values) + " ]"


def _vars_command() -> str:
    lines = []
    for name, value in ENVIRONMENT.items():
        if name in _builtin_names:
            continue
        shown = _display_list(value) if isinstance(value, list) else str(value)
        lines.append(f"{name} = {shown}")
    for name, matrix in MATRICES.items():
        size = "identity" if isinstance(matrix, IdentityMatrix) else f"matrix {matrix.rows}x{matrix.cols}"
        lines.append(f"{name} = {size}\n{_show_matrix(matrix)}")
    for name, (params, body) in helper.FUNCTIONS.items():
        lines.append(f"{name}({', '.join(params)}) = {body}")
    for name, (params, branches, default) in PIECEWISE_FUNCTIONS.items():
        parts = [f"{condition}: {expression}" for condition, expression in branches]
        parts.append(default)
        lines.append(f"{name}({', '.join(params)}) = {{ " + ", ".join(parts) + " }")
    return "\n".join(lines) if lines else "no user-defined variables or functions"


def _reset_command() -> str:
    ENVIRONMENT.clear()
    MATRICES.clear()
    helper.FUNCTIONS.clear()
    PIECEWISE_FUNCTIONS.clear()
    _builtin_names.update(_PREDEFINED)
    _builtin_names.add(_IMAGINARY_NAME)
    _refresh_constants()
    return "all variables, functions and matrices cleared"


# ---------------------------------------------------------------------------
# plot: sample curves in Python, show them on an interactive HTML page
# ---------------------------------------------------------------------------

_PLOT_PATTERN = re.compile(
    r"plot\s+(?:([^\W\d]\w*)\s+from\s+(.+?)\s+to\s+(.+?)\s*:\s*)?(.+)", re.DOTALL
)

_PLOT_TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Plot</title>
<style>
  :root { --bg:#ffffff; --panel:#f3f4f6; --fg:#1f2328; --muted:#656d76;
          --grid:#e6e8eb; --axis:#8b949e; --accent:#2f6fed; }
  @media (prefers-color-scheme: dark) {
    :root { --bg:#16181d; --panel:#21252c; --fg:#e6e8eb; --muted:#9aa4b0;
            --grid:#2c313a; --axis:#6e7681; --accent:#6ea0ff; }
  }
  * { box-sizing: border-box; }
  html, body { margin:0; height:100%; background:var(--bg); color:var(--fg);
               font:14px/1.4 system-ui, -apple-system, "Segoe UI", sans-serif; }
  #app { display:flex; flex-direction:column; height:100%; }
  header { display:flex; flex-wrap:wrap; gap:8px 16px; align-items:center;
           padding:10px 14px; background:var(--panel); }
  .legend { display:flex; flex-wrap:wrap; gap:6px 14px; flex:1; min-width:0; }
  .legend span { display:inline-flex; align-items:center; gap:6px;
                 font-family:ui-monospace, Menlo, Consolas, monospace; }
  .legend i { width:12px; height:12px; border-radius:3px; display:inline-block; }
  .buttons { display:flex; gap:6px; }
  button { font:inherit; color:var(--fg); background:var(--bg); cursor:pointer;
           border:1px solid var(--grid); border-radius:6px; padding:4px 10px; }
  button:hover { border-color:var(--accent); color:var(--accent); }
  #stage { position:relative; flex:1; min-height:0; }
  canvas { position:absolute; inset:0; width:100%; height:100%; display:block;
           cursor:grab; touch-action:none; }
  canvas.dragging { cursor:grabbing; }
  footer { display:flex; flex-wrap:wrap; gap:4px 18px; padding:6px 14px; min-height:30px;
           background:var(--panel); color:var(--muted);
           font-family:ui-monospace, Menlo, Consolas, monospace; font-size:12.5px; }
  footer b { color:var(--fg); font-weight:600; }
  .warn { color:#d97706; }
</style>
</head>
<body>
<div id="app">
  <header>
    <div class="legend" id="legend"></div>
    <div class="buttons">
      <button id="zin" title="Zoom in">+</button>
      <button id="zout" title="Zoom out">&minus;</button>
      <button id="fit" title="Fit vertical range to the curves">Fit Y</button>
      <button id="reset" title="Reset view (or double-click the graph)">Reset</button>
    </div>
  </header>
  <div id="stage"><canvas id="c"></canvas></div>
  <footer id="readout"><span>Drag to pan &middot; wheel to zoom (Shift = x only, Alt = y only) &middot; double-click to reset</span></footer>
</div>
<script>
"use strict";
const DATA = __PAYLOAD__;
const COLORS = ["#2f6fed", "#e5484d", "#2da44e", "#d97706", "#8e4ec6", "#0e9aa7", "#c2410c", "#6b7280"];
const canvas = document.getElementById("c");
const ctx = canvas.getContext("2d");
const readout = document.getElementById("readout");
const legend = document.getElementById("legend");
const X0 = DATA.x0, STEP = DATA.step, N = DATA.n;
const XEND = X0 + (N - 1) * STEP;

DATA.series.forEach((s, i) => {
  const span = document.createElement("span");
  const swatch = document.createElement("i");
  swatch.style.background = COLORS[i % COLORS.length];
  span.append(swatch, document.createTextNode(`${DATA.yname}${DATA.series.length > 1 ? "\u2081\u2082\u2083\u2084\u2085\u2086\u2087\u2088"[i] || "" : ""} = ${s.label}`));
  legend.append(span);
});

let view = {xmin:0, xmax:1, ymin:0, ymax:1};
let hover = null;

function css(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }

function fitY() {
  const lo = Math.max(0, Math.floor((view.xmin - X0) / STEP));
  const hi = Math.min(N - 1, Math.ceil((view.xmax - X0) / STEP));
  const vals = [];
  for (const s of DATA.series) for (let i = lo; i <= hi; i++) { const v = s.y[i]; if (v !== null) vals.push(v); }
  if (!vals.length) { view.ymin = -1; view.ymax = 1; return; }
  vals.sort((a, b) => a - b);
  let a = vals[Math.floor(vals.length * 0.02)], b = vals[Math.ceil(vals.length * 0.98) - 1];
  if (!(b - a > 1e-12)) { a -= 1; b += 1; }
  const pad = (b - a) * 0.12;
  view.ymin = a - pad; view.ymax = b + pad;
}

function resetView() {
  view.xmin = DATA.view[0]; view.xmax = DATA.view[1];
  fitY(); draw();
}

function niceStep(raw) {
  const p = Math.pow(10, Math.floor(Math.log10(raw)));
  const f = raw / p;
  return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10) * p;
}

function fmt(v) {
  if (v === 0) return "0";
  const a = Math.abs(v);
  if (a >= 1e6 || a < 1e-4) return v.toExponential(2);
  return String(parseFloat(v.toPrecision(6)));
}

function tickLabel(v, step) {
  const decimals = Math.max(0, -Math.floor(Math.log10(step)) + (step < 1 ? 0 : 0));
  const a = Math.abs(v);
  if (a >= 1e6 || (a < 1e-4 && a !== 0)) return v.toExponential(1);
  return (Math.abs(v) < step * 1e-6 ? 0 : v).toFixed(Math.min(decimals, 10));
}

function size() {
  const dpr = window.devicePixelRatio || 1;
  const r = canvas.getBoundingClientRect();
  const w = Math.max(1, Math.round(r.width * dpr)), h = Math.max(1, Math.round(r.height * dpr));
  if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  return {W: r.width, H: r.height};
}

function draw() {
  const {W, H} = size();
  const sx = x => (x - view.xmin) / (view.xmax - view.xmin) * W;
  const sy = y => H - (y - view.ymin) / (view.ymax - view.ymin) * H;
  ctx.clearRect(0, 0, W, H);
  ctx.font = "12px ui-monospace, Menlo, Consolas, monospace";

  const gridColor = css("--grid"), axisColor = css("--axis"), fg = css("--muted");
  const xs = niceStep((view.xmax - view.xmin) / Math.max(3, W / 90));
  const ys = niceStep((view.ymax - view.ymin) / Math.max(3, H / 70));

  ctx.lineWidth = 1; ctx.strokeStyle = gridColor; ctx.beginPath();
  for (let v = Math.ceil(view.xmin / xs) * xs; v <= view.xmax; v += xs) { const p = Math.round(sx(v)) + 0.5; ctx.moveTo(p, 0); ctx.lineTo(p, H); }
  for (let v = Math.ceil(view.ymin / ys) * ys; v <= view.ymax; v += ys) { const p = Math.round(sy(v)) + 0.5; ctx.moveTo(0, p); ctx.lineTo(W, p); }
  ctx.stroke();

  const ax = Math.min(Math.max(sx(0), 0), W), ay = Math.min(Math.max(sy(0), 0), H);
  ctx.strokeStyle = axisColor; ctx.lineWidth = 1.5; ctx.beginPath();
  ctx.moveTo(0, ay); ctx.lineTo(W, ay); ctx.moveTo(ax, 0); ctx.lineTo(ax, H); ctx.stroke();

  ctx.fillStyle = fg;
  ctx.textAlign = "center"; ctx.textBaseline = "top";
  const labelY = ay > H - 18 ? ay - 18 : ay + 4;
  for (let v = Math.ceil(view.xmin / xs) * xs; v <= view.xmax; v += xs) {
    if (Math.abs(v) < xs * 1e-6) continue;
    ctx.fillText(tickLabel(v, xs), sx(v), labelY);
  }
  ctx.textAlign = ax < 46 ? "left" : "right"; ctx.textBaseline = "middle";
  const labelX = ax < 46 ? ax + 6 : ax - 6;
  for (let v = Math.ceil(view.ymin / ys) * ys; v <= view.ymax; v += ys) {
    if (Math.abs(v) < ys * 1e-6) continue;
    ctx.fillText(tickLabel(v, ys), labelX, sy(v));
  }

  const lo = Math.max(0, Math.floor((view.xmin - X0) / STEP) - 1);
  const hi = Math.min(N - 1, Math.ceil((view.xmax - X0) / STEP) + 1);
  const spanY = view.ymax - view.ymin;
  ctx.lineWidth = 2; ctx.lineJoin = "round";
  DATA.series.forEach((s, k) => {
    ctx.strokeStyle = COLORS[k % COLORS.length];
    ctx.beginPath();
    let pen = false, prev = null;
    for (let i = lo; i <= hi; i++) {
      const y = s.y[i];
      if (y === null) { pen = false; prev = null; continue; }
      const px = sx(X0 + i * STEP);
      const py = Math.max(-1e5, Math.min(1e5, sy(y)));
      const jump = prev !== null && prev * y < 0 && Math.abs(y - prev) > 0.5 * spanY;
      if (!pen || jump) ctx.moveTo(px, py); else ctx.lineTo(px, py);
      pen = true; prev = y;
    }
    ctx.stroke();
  });

  if (hover) {
    const x = view.xmin + hover.px / W * (view.xmax - view.xmin);
    ctx.strokeStyle = axisColor; ctx.lineWidth = 1; ctx.setLineDash([4, 4]);
    ctx.beginPath(); ctx.moveTo(hover.px, 0); ctx.lineTo(hover.px, H); ctx.stroke(); ctx.setLineDash([]);
    const parts = [`<span><b>${DATA.xname}</b> = ${fmt(x)}</span>`];
    DATA.series.forEach((s, k) => {
      const y = valueAt(s, x);
      const color = COLORS[k % COLORS.length];
      if (y !== null) {
        ctx.fillStyle = color; ctx.beginPath(); ctx.arc(hover.px, sy(y), 4, 0, 7); ctx.fill();
      }
      parts.push(`<span style="color:${color}"><b>${DATA.series.length > 1 ? "#" + (k + 1) : DATA.yname}</b> = ${y === null ? "undefined" : fmt(y)}</span>`);
    });
    readout.innerHTML = parts.join("");
  }
  if (view.xmin < X0 || view.xmax > XEND) {
    const note = `<span class="warn">Beyond the sampled range (${fmt(X0)} to ${fmt(XEND)}); run plot again with a wider range.</span>`;
    if (!hover) readout.innerHTML = note; else readout.innerHTML += note;
  } else if (!hover) {
    readout.innerHTML = "<span>Drag to pan &middot; wheel to zoom (Shift = x only, Alt = y only) &middot; double-click to reset</span>";
  }
}

function valueAt(s, x) {
  const t = (x - X0) / STEP;
  const i = Math.floor(t);
  if (i < 0 || i >= N - 1) return null;
  const a = s.y[i], b = s.y[i + 1];
  if (a === null || b === null) return null;
  if (Math.abs(b - a) > 1e6) return null;
  return a + (b - a) * (t - i);
}

function zoom(fx, fy, cx, cy, W, H) {
  const x = view.xmin + cx / W * (view.xmax - view.xmin);
  const y = view.ymax - cy / H * (view.ymax - view.ymin);
  view.xmin = x - (x - view.xmin) * fx; view.xmax = x + (view.xmax - x) * fx;
  view.ymin = y - (y - view.ymin) * fy; view.ymax = y + (view.ymax - y) * fy;
}

canvas.addEventListener("wheel", e => {
  e.preventDefault();
  const r = canvas.getBoundingClientRect();
  const f = Math.exp(e.deltaY * 0.0015);
  zoom(e.altKey ? 1 : f, e.shiftKey ? 1 : f, e.clientX - r.left, e.clientY - r.top, r.width, r.height);
  draw();
}, {passive: false});

let drag = null;
canvas.addEventListener("pointerdown", e => {
  canvas.setPointerCapture(e.pointerId); canvas.classList.add("dragging");
  drag = {x: e.clientX, y: e.clientY};
});
canvas.addEventListener("pointermove", e => {
  const r = canvas.getBoundingClientRect();
  if (drag) {
    const dx = (e.clientX - drag.x) / r.width * (view.xmax - view.xmin);
    const dy = (e.clientY - drag.y) / r.height * (view.ymax - view.ymin);
    view.xmin -= dx; view.xmax -= dx; view.ymin += dy; view.ymax += dy;
    drag = {x: e.clientX, y: e.clientY};
  }
  hover = {px: e.clientX - r.left};
  draw();
});
canvas.addEventListener("pointerup", () => { drag = null; canvas.classList.remove("dragging"); });
canvas.addEventListener("pointerleave", () => { hover = null; draw(); });
canvas.addEventListener("dblclick", resetView);

function buttonZoom(f) {
  const r = canvas.getBoundingClientRect();
  zoom(f, f, r.width / 2, r.height / 2, r.width, r.height); draw();
}
document.getElementById("zin").onclick = () => buttonZoom(0.7);
document.getElementById("zout").onclick = () => buttonZoom(1 / 0.7);
document.getElementById("fit").onclick = () => { fitY(); draw(); };
document.getElementById("reset").onclick = resetView;
window.addEventListener("resize", draw);
window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", draw);
resetView();
</script>
</body>
</html>
"""


_COMPARISON_SPLIT = re.compile(r"(<=|>=|==|!=|=|<|>)")
_COMPARISONS = {
    "=": operator.eq, "==": operator.eq, "!=": operator.ne,
    "<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge,
}


def _condition_holds(condition: str, value_of):
    """Check `a < b` or a chain such as `0 <= x < 1` (every link must hold).

    True or False, or None when a side still contains variables.
    """
    parts = _COMPARISON_SPLIT.split(condition)
    if len(parts) < 3 or any(not part.strip() for part in parts[0::2]):
        raise helper.ExpressionSyntaxError("piecewise conditions need =, <, <=, >, >= or !=")
    try:
        operands = [value_of(part.strip()) for part in parts[0::2]]
    except NotANumber:
        return None
    return all(
        _COMPARISONS[op](left, right)
        for left, op, right in zip(operands, parts[1::2], operands[1:])
    )


_LOGIC_OR = re.compile(r"\\(?:lor|vee)(?![A-Za-z])")
_LOGIC_AND = re.compile(r"\\(?:land|wedge)(?![A-Za-z])")
_LOGIC_NOT = re.compile(r"\\(?:neg|lnot)(?![A-Za-z])")


def _split_on_connective(text: str, connective: re.Pattern) -> list[str]:
    """Split `text` on `connective`, but only outside of parentheses."""
    parts, depth, start, i = [], 0, 0, 0
    while i < len(text):
        char = text[i]
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        elif depth == 0:
            match = connective.match(text, i)
            if match:
                parts.append(text[start:i])
                i = start = match.end()
                continue
        i += 1
    parts.append(text[start:])
    return parts


def _decide(condition: str, value_of):
    r"""Evaluate a condition built from one or more comparisons combined with
    \land/\wedge (and), \lor/\vee (or), \neg/\lnot (not) and parentheses for
    grouping, e.g. "x > 0 \land x < 10" or "x < 0 \lor x > 100". \lor has the
    lower precedence, matching ordinary boolean-algebra convention.

    The answer is True, False, or None when it depends on a variable that has no value
    (three-valued logic: False and anything is False, True or anything is True).
    """
    condition = condition.strip()

    or_terms = _split_on_connective(condition, _LOGIC_OR)
    if len(or_terms) > 1:
        verdicts = [_decide(term, value_of) for term in or_terms]
        return True if True in verdicts else (None if None in verdicts else False)

    and_terms = _split_on_connective(condition, _LOGIC_AND)
    if len(and_terms) > 1:
        verdicts = [_decide(term, value_of) for term in and_terms]
        return False if False in verdicts else (None if None in verdicts else True)

    term = condition.strip()
    negate = False
    while True:
        match = _LOGIC_NOT.match(term)
        if not match:
            break
        negate = not negate
        term = term[match.end():].strip()

    result = None
    if term.startswith("(") and term.endswith(")"):
        depth = 0
        wraps_whole_term = True
        for index, char in enumerate(term):
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0 and index != len(term) - 1:
                    wraps_whole_term = False
                    break
        if wraps_whole_term:
            result = _decide(term[1:-1], value_of)
            return result if (result is None or not negate) else not result

    result = _condition_holds(term, value_of)
    return result if (result is None or not negate) else not result


def _evaluate_logical_condition(condition: str, value_of) -> bool:
    """`_decide`, for callers that need a definite answer."""
    result = _decide(condition, value_of)
    if result is None:
        raise NotANumber(f"{condition.strip()!r} depends on a variable that has no value")
    return result


def _split_top_level(text: str) -> list[str]:
    """Split on commas that are not inside brackets."""
    parts, depth, start = [], 0, 0
    for i, char in enumerate(text):
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        elif char == "," and depth == 0:
            parts.append(text[start:i])
            start = i + 1
    parts.append(text[start:])
    return [p.strip() for p in parts if p.strip()]


def _free_names(expression) -> set[str]:
    if isinstance(expression, helper.Quotient):
        return _free_names(expression.numerator) | _free_names(expression.denominator)
    names: set[str] = set()
    for name in expression.variables:
        argument = helper.abs_argument(name)
        if argument is not None:
            names |= _free_names(argument)
        elif name in helper._ATOMS:
            for child in helper._atom_children(name):
                names |= _free_names(child)
        else:
            names.add(name)
    return names


def _numeric_name(name: str) -> bool:
    try:
        _constant_float(name)
        return True
    except Exception:
        return False


def _plot_value(value):
    try:
        value = complex(value)
    except (TypeError, ValueError):
        return None
    if abs(value.imag) > 1e-9 * max(1.0, abs(value.real)):
        return None
    real = value.real
    return float(f"{real:.7g}") if math.isfinite(real) else None


def _plot_series(text: str):
    """Return (free variable names, function of a dict of values) for one curve."""
    # Piecewise functions live outside helper.FUNCTIONS, so handle their calls
    # before the ordinary symbolic-expression parser sees the function name.
    call = re.fullmatch(r"([^\W\d]\w*)\s*\((.*)\)", text.strip(), re.DOTALL)
    if call and call.group(1).lower() in PIECEWISE_FUNCTIONS:
        name = call.group(1).lower()
        params, branches, default = PIECEWISE_FUNCTIONS[name]
        arguments = _split_top_level(call.group(2)) if call.group(2).strip() else []
        if len(arguments) != len(params):
            raise helper.ExpressionSyntaxError(
                f"{name} expects {len(params)} argument(s)"
            )
        argument_expressions = [
            _substitute(helper.parse_expression(argument)) for argument in arguments
        ]
        free_names = set().union(*(_free_names(expr) for expr in argument_expressions))

        def evaluate_piecewise(values):
            argument_values = {}
            for param, expression in zip(params, argument_expressions):
                numeric = expression.evaluate(values)
                numeric = complex(numeric)
                if abs(numeric.imag) > 1e-9 * max(1.0, abs(numeric.real)):
                    raise ValueError("piecewise function arguments must be real")
                argument_values[param] = numeric.real

            for condition, branch_expression in branches:
                matched = _evaluate_logical_condition(condition, lambda text: _constant_float_with_env(text, argument_values))
                if matched:
                    return _substitute_with_env(branch_expression, argument_values).evaluate()
            return _substitute_with_env(default, argument_values).evaluate()

        return free_names, evaluate_piecewise

    try:
        expression = _substitute(helper.parse_expression(text))
        return _free_names(expression), expression.evaluate
    except Exception as original:
        # sin(x), ln(x), sqrt(x+1) ... with a free variable go through the expression-tree parser
        try:
            tree = helper.parse_tree(text)
        except Exception:
            raise original from None
        constants = {}
        free = set()
        for name in tree.variables:
            if name in ENVIRONMENT or _numeric_name(name):
                try:
                    constants[name] = _constant_float(name)
                    continue
                except Exception:
                    pass
            free.add(name)
        return free, lambda values: tree.evaluate({**constants, **values})


def _plot_input(match: re.Match):
    before_plot()
    variable, low_text, high_text, body = match.groups()
    texts = [re.sub(r"^y\s*=(?!=)", "", t).strip() for t in _split_top_level(body.strip())]
    if not texts:
        raise helper.ExpressionSyntaxError("usage: plot f(x)   or   plot x from -5 to 5: f(x)")

    series = [(text, *_plot_series(text)) for text in texts]
    if variable is None:
        names = set().union(*(free for _, free, _ in series))
        if len(names) > 1:
            raise helper.ExpressionSyntaxError(
                f"more than one free variable ({', '.join(sorted(names))}); "
                "give values to all but one with `let`, or name it: plot x from -5 to 5: ..."
            )
        variable = next(iter(names), "x")
    elif variable in ENVIRONMENT and variable not in _builtin_names:
        raise helper.ExpressionSyntaxError(
            f"{variable} has a value assigned; use `unset {variable}` to plot against it")
    if variable == "x" and "x" in ENVIRONMENT and "x" not in _builtin_names \
            and any(re.search(r"\bx\b", t) for t in texts):
        raise helper.ExpressionSyntaxError("x has a value assigned; use `unset x` to plot against it")

    low = _constant_float(low_text) if low_text else -10.0
    high = _constant_float(high_text) if high_text else 10.0
    if not low < high:
        raise helper.ExpressionSyntaxError("the plot range must have start < end")

    span = high - low
    start, stop, count = low - 2 * span, high + 2 * span, 6000
    step = (stop - start) / (count - 1)
    curves = []
    for text, _free, evaluate in series:
        values = []
        for i in range(count):
            try:
                values.append(_plot_value(evaluate({variable: start + i * step})))
            except Exception:
                values.append(None)
        curves.append({"label": text, "y": values})
    if all(v is None for curve in curves for v in curve["y"]):
        raise ValueError("nothing to plot: the expression has no real values on this range")

    payload = {"x0": start, "step": step, "n": count, "view": [low, high],
               "xname": variable, "yname": "f" if len(curves) == 1 else "y", "series": curves}
    page = _PLOT_TEMPLATE.replace(
        "__PAYLOAD__", json.dumps(payload, separators=(",", ":")).replace("</", "<\\/"))
    path = Path(tempfile.gettempdir()) / f"algebra_plot_{os.getpid()}_{next(_PLOT_COUNTER)}.html"
    path.write_text(page, encoding="utf-8")
    try:
        opened = webbrowser.open(path.as_uri())
    except Exception:
        opened = False
    plural = "s" if len(curves) > 1 else ""
    if opened:
        return f"plot of {len(curves)} curve{plural} opened in your browser ({path})"
    return f"could not open a browser; open this file yourself: {path}"


_HELP = {
    "": """Commands (type `help <topic>` for details):
  expressions   x^2 + 3x, (x^2-1)/(x-1), \\frac{x}{y}, |x-1|, sqrt/trig/log
  equations     x^2 - 4 = 0           solve; also `solve a; b` for systems
  calculus      diff, integrate (indefinite, definite), limit, series, eval
  algebra       factor, apart, table, gcd, lcm, factorint
  graphs        plot f(x)   (opens an interactive page in your browser)
  matrices      let A = \\begin{matrix}1 & 2 \\\\ 3 & 4\\end{matrix}, det(A), A*B ...
  variables     let, unset, vars, reset, ans, f(x) = ...
  lists         let x = [1, 2, ... 10]; f(x) maps f over every element
  latex         \\sin^2 x, \\binom{n}{k}, \\lfloor x \\rfloor, \\begin{cases}...\\end{cases}, multi-line input
  sets          3 \\in \\mathbb{Z}, \\{1,2\\} \\cup \\{3,4\\}, \\forall x \\in \\{1,2,3\\}: x > 0
  settings      set precision N, set mode standard|decimal|default""",
    "latex": """  Functions     \\sin \\cos \\tan \\sec \\csc \\cot  \\arcsin \\arccos \\arctan \\arcsec \\arccsc \\arccot
                \\sinh \\cosh \\tanh \\sech \\csch \\coth  \\arsinh \\arcosh \\artanh (or \\arcsinh ...)
                \\ln \\log \\lg (base 10) \\lb (base 2) \\log_{b}{x} \\exp \\sgn \\max \\min \\det
                \\lfloor x \\rfloor \\lceil x \\rceil   (also \\operatorname{round}(x), trunc(x))
  Powers        \\sin^2 x = (sin x)^2      \\sin^{-1} x = arcsin x      \\sin x^2 = sin(x^2)
  Fractions     \\frac \\dfrac \\tfrac \\cfrac   {a \\over b}   \\binom{n}{k}   {n \\choose k}
  Relations     \\leq \\le \\geq \\ge \\neq \\ne \\lt \\gt    Dots: \\ldots \\cdots \\dots (for lists)
  Other         30^\\circ (degrees)  50\\% (percent)  a \\bmod b  \\{ ... \\}  \\left \\right \\displaystyle
                \\mathbb{R} \\mathcal{A} \\boldsymbol{x} \\boxed{..}  \\vec{v} -> v_vec, \\bar{x} -> x_bar
  Environments  matrix pmatrix bmatrix Bmatrix vmatrix Vmatrix smallmatrix array -> matrices
                cases   f(x) = \\begin{cases} -x & x < 0 \\\\ x & \\text{otherwise} \\end{cases}
                         (no `otherwise` row: the last row also covers everything left over)
                         rows with no `&` column are a system instead, e.g. solve
                         \\begin{cases} x + y = 3 \\\\ x - y = 1 \\end{cases}  ->  x = 2, y = 1
                align aligned gather split ... -> one statement per row; equations form a system
                equation displaymath -> just the content
  One line      write \\begin{name} ... \\end{name} on a single line""",
    "calculus": """  diff x: x^3                 derivative
  diff x 2: x^4               second derivative (any order up to 50)
  integrate x: 1/(x^2+1)      indefinite integral
  integrate x from 0 to 3: x^2    definite integral (also \\int_0^3 x^2 dx)
  limit x to 0: sin(x)/x      limit (also \\lim_{x\\to 0} \\frac{\\sin x}{x})
  limit x to 0 from right: 1/x
  series x around 0 order 5: e^x   Taylor polynomial through degree 5
  eval x=2, y=3: x^y          numeric value""",
    "equations": """  x^2 - 4 = 0                 one equation
  2x + y = 5; x - y = 1       simultaneous equations (also: solve ...)
  x^2 + y^2 = 4; x = y        nonlinear systems use Newton's method""",
    "algebra": """  factor x: x^3 - x           -> x(x - 1)(x + 1)
  apart x: (2x + 3)/(x^2 - 1) partial-fraction decomposition
  table x=0..5 step 1: x^2    values of an expression
  gcd 12, 18   lcm 4, 6   factorint 360""",
    "graphs": """  plot x^2 - 2                 graph an expression (range -10..10)
  plot f(x)                   plot a function you defined
  plot sin(x), cos(x)         several curves, separated by commas
  plot x from -5 to 5: x^3    choose the starting range
  Drag to pan, wheel to zoom (Shift = x only, Alt = y only), double-click to reset.
  Hover for values. Curves are sampled beyond the starting range, so you can pan
  and zoom out a little before needing to plot again.""",
    "matrices": """  let A = \\begin{matrix}1 & 2 \\\\ 3 & 4\\end{matrix}  store a matrix (also `matrix A = ...`)
  A + B, A - B, A*B, 2*A, A/2, A^2, A^-1, A^T
  det(A)  inv(A)  transpose(A)  trace(A)  identity(3)
  linsolve(A, [5, 6])         solve A x = b
  Entries may be expressions such as pi, 1/3 or sqrt(2).""",
    "variables": """  let a = 3                   assign (also let a, b = 3)
  f(x) = x^2 + 1              define a function
  ans                         previous result
  let a = 2; let b = 3; a*b   several statements at once
  vars                        list everything defined
  unset a / reset             forget one name / everything""",
    "sets": """  Membership
    3 \\in \\mathbb{Z}             True  (integer)
    0.5 \\in \\mathbb{Z}           False
    \\pi \\in \\mathbb{R}           True  (real)
    1/2 \\in \\mathbb{Q}           True  (rational)
    7 \\in \\mathbb{P}             True  (prime)
    2 \\in \\{1,2,3\\}             True  (explicit set)
    5 \\notin \\{1,2,3\\}          True

  Standard sets
    \\mathbb{N}  natural numbers (non-negative integers)
    \\mathbb{Z}  integers           \\mathbb{Z+}  positive integers   \\mathbb{Z-}  negative
    \\mathbb{Q}  rationals          \\mathbb{R}  reals               \\mathbb{C}  complex
    \\mathbb{P}  prime numbers

  Set operations (on explicit sets {a, b, c})
    \\{1,2,3\\} \\cup \\{3,4,5\\}      {1, 2, 3, 4, 5}
    \\{1,2,3\\} \\cap \\{2,3,4\\}      {2, 3}
    \\{1,2,3\\} \\setminus \\{2\\}     {1, 3}
    \\{1,2,3\\} \\triangle \\{2,3,4\\} {1, 4}  (symmetric difference)

  Subset / superset tests
    \\{1,2\\} \\subset \\{1,2,3\\}     True    \\{1,2\\} \\subseteq \\{1,2\\}  True
    \\{1,2,3\\} \\supset \\{1,2\\}     True    \\{1,2,3\\} \\supseteq \\{1,2,3\\}  True

  Quantifiers (over explicit sets)
    \\forall x \\in \\{1,2,3\\}: x > 0        True  (all elements satisfy)
    \\exists x \\in \\{1,4,9,16\\}: x > 10    True  (some element satisfies)
    \\forall x \\in \\{-1,0,1\\}: x^2 >= 0    True

  Combine several conditions with \\land (and), \\lor (or), \\neg (not);
  \\wedge/\\vee are accepted as aliases, and parentheses group conditions.
  \\land binds tighter than \\lor, as usual.
    \\forall x \\in \\{1,2,3,4,5\\}: x > 0 \\land x < 10   True
    \\exists x \\in \\{1,2,3\\}: x < 0 \\lor x > 2         True
    \\forall x \\in \\{1,2,3\\}: \\neg (x > 5)              True""",
    "set theory": """See `algebra help sets`""",
    "membership": """See `algebra help sets`""",
}


def _help_command(topic: str) -> str:
    topic = topic.strip().lower()
    return _HELP.get(topic) or (
        f"no help for {topic!r}; topics: " + ", ".join(t for t in _HELP if t)
        if topic else _HELP[""]
    )


# ---------------------------------------------------------------------------
# Matrices
# ---------------------------------------------------------------------------

_MATRIX_FUNCS = ("det", "inv", "transpose", "trace", "identity", "linsolve")
_MATRIX_ASSIGN = re.compile(r"(let|matrix|mat)\s+([^\W\d]\w*)\s*=\s*(.+)", re.DOTALL | re.IGNORECASE)
_SIZED_IDENTITY = re.compile(r"I_\{?(\d+)\}?")
_SYMBOLIC_DET_LIMIT = 6
_SYMBOLIC_INVERSE_LIMIT = 4


# --- values a matrix expression can take ------------------------------------
#   float                     a number
#   Expression / Quotient     a symbolic scalar (x, a + b, λ ...)
#   helper.Matrix             a matrix of numbers
#   SymbolicMatrix            a matrix with at least one variable in it
#   IdentityMatrix            the identity of whatever size the other operand has

def _is_scalar(value) -> bool:
    return isinstance(value, (int, float, helper.Expression, helper.Quotient)) \
        and not isinstance(value, bool)


def _is_symbolic(value) -> bool:
    return isinstance(value, (helper.Expression, helper.Quotient))


def _as_expression(value):
    if _is_symbolic(value):
        return value
    return _scalar_constant(value)


def _simplify_scalar(value):
    """A symbolic scalar without variables becomes a plain number again."""
    if isinstance(value, helper.Expression) and not _free_names(value) \
            and helper._IMAGINARY not in value.variables:
        try:
            return float(value.evaluate())
        except (ValueError, TypeError, KeyError):
            return value
    if isinstance(value, helper.Quotient) and not value.variables:
        return float(value.evaluate())
    return value


def _scalar_mul(a, b):
    if not (_is_symbolic(a) or _is_symbolic(b)):
        return a * b
    return _simplify_scalar(_as_expression(a) * _as_expression(b))


def _scalar_add(a, b, sign=1):
    if not (_is_symbolic(a) or _is_symbolic(b)):
        return a + sign * b
    left, right = _as_expression(a), _as_expression(b)
    return _simplify_scalar(left + right if sign == 1 else left - right)


def _scalar_div(a, b):
    if not (_is_symbolic(a) or _is_symbolic(b)):
        if b == 0:
            raise ZeroDivisionError("division by zero")
        return a / b
    return _simplify_scalar(helper.divide(_as_expression(a), _as_expression(b)))


class SymbolicMatrix:
    """A matrix whose entries are symbolic expressions (some contain variables)."""

    def __init__(self, rows):
        self.matrix = [[_as_expression(value) for value in row] for row in rows]
        self.rows, self.cols = len(self.matrix), len(self.matrix[0])
        if any(len(row) != self.cols for row in self.matrix):
            raise ValueError("matrix rows must all have the same length")

    @property
    def data(self):
        return [value for row in self.matrix for value in row]

    def issquare(self):
        return self.rows == self.cols

    def astransposed(self):
        return SymbolicMatrix([[self.matrix[r][c] for r in range(self.rows)] for c in range(self.cols)])

    def map(self, function):
        return SymbolicMatrix([[function(value) for value in row] for row in self.matrix])

    def determinant(self):
        if not self.issquare():
            raise ValueError("determinant requires a square matrix")
        if self.rows > _SYMBOLIC_DET_LIMIT:
            raise ValueError(f"symbolic determinants are limited to {_SYMBOLIC_DET_LIMIT}x{_SYMBOLIC_DET_LIMIT}")
        return _simplify_scalar(_laplace(self.matrix))

    def inverse(self):
        if not self.issquare():
            raise ValueError("inverse requires a square matrix")
        if self.rows > _SYMBOLIC_INVERSE_LIMIT:
            raise ValueError(f"symbolic inverses are limited to {_SYMBOLIC_INVERSE_LIMIT}x{_SYMBOLIC_INVERSE_LIMIT}")
        determinant = _laplace(self.matrix)
        if isinstance(determinant, helper.Expression) and not determinant.terms:
            raise ValueError("matrix is singular and cannot be inverted")
        n = self.rows
        if n == 1:
            return SymbolicMatrix([[helper.divide(_scalar_constant(1), self.matrix[0][0])]])
        cofactors = [[
            _laplace(_minor(self.matrix, r, c)) * _scalar_constant(-1 if (r + c) % 2 else 1)
            for c in range(n)] for r in range(n)]
        return SymbolicMatrix([[helper.divide(cofactors[c][r], determinant) for c in range(n)]
                               for r in range(n)])

    def trace(self):
        if not self.issquare():
            raise ValueError("trace requires a square matrix")
        total = self.matrix[0][0]
        for index in range(1, self.rows):
            total = total + self.matrix[index][index]
        return _simplify_scalar(total)


def _minor(grid, row, column):
    return [[value for c, value in enumerate(line) if c != column]
            for r, line in enumerate(grid) if r != row]


def _laplace(grid):
    """Determinant by cofactor expansion along the first row (entries are expressions)."""
    n = len(grid)
    if n == 1:
        return grid[0][0]
    if n == 2:
        return grid[0][0] * grid[1][1] - grid[0][1] * grid[1][0]
    total = _scalar_constant(0)
    for column, value in enumerate(grid[0]):
        if isinstance(value, helper.Expression) and not value.terms:
            continue
        term = value * _laplace(_minor(grid, 0, column))
        total = total - term if column % 2 else total + term
    return total


class IdentityMatrix:
    """The identity matrix of no particular size: `I`, 3I, λI ..."""

    def __init__(self, scale=1):
        self.scale = scale

    def __str__(self):
        shown = _scalar_text(self.scale)
        width = max(len(shown), 1)
        pad = lambda text: f"{text:^{width}}"
        diagonal, zero = pad(shown), pad("0")
        return "\n".join((
            f"┌ {diagonal}  {zero} ⋯ ┐",
            f"│ {zero}  {diagonal} ⋯ │",
            f"└ {pad('⋮')}  {pad('⋮')} ⋱ ┘",
        ))


def _scalar_text(value) -> str:
    if _is_symbolic(value):
        return str(value)
    if isinstance(value, complex):
        return _complex_text(value)
    return _number_text(value)


def _is_matrix(value) -> bool:
    return isinstance(value, (helper.Matrix, SymbolicMatrix, IdentityMatrix))


def _show_matrix(matrix) -> str:
    if isinstance(matrix, IdentityMatrix):
        return str(matrix)
    if isinstance(matrix, SymbolicMatrix):
        return str(helper.Matrix(matrix.rows, matrix.cols, [str(v) for v in matrix.data]))
    display = helper.Matrix(matrix.rows, matrix.cols, [_number_text(v) for v in matrix.data])
    return str(display)


def _make_matrix(rows):
    """A numeric Matrix when every entry is a number, else a SymbolicMatrix."""
    if any(_is_symbolic(value) for row in rows for value in row):
        return SymbolicMatrix(rows)
    return helper.Matrix(rows)


def _promote(matrix):
    """The symbolic version of a numeric matrix."""
    if isinstance(matrix, helper.Matrix):
        return SymbolicMatrix(matrix.matrix)
    return matrix


def _looks_like_matrix(text: str) -> bool:
    if "[" in text:
        return True
    if re.search(rf"\b(?:{'|'.join(_MATRIX_FUNCS)})\s*\(", text):
        return True
    if re.search(r"(?<![\w.])identity(?![\w(])", text) and "identity" not in ENVIRONMENT:
        return True
    names = re.findall(r"[^\W\d]\w*", text)
    if any(name in MATRICES for name in names):
        return True
    return _identity_free() and any(name == "I" or _SIZED_IDENTITY.fullmatch(name) for name in names)


def _identity_free() -> bool:
    """`I` is the identity matrix until the user gives it a value of their own."""
    return "I" not in ENVIRONMENT and "I" not in MATRICES and "I" not in _shadowed


class _MatrixParser:
    NUMBER = re.compile(r"\d+(?:\.\d+)?|\.\d+")
    NAME = re.compile(r"[^\W\d]\w*")

    def __init__(self, text: str):
        self.text, self.pos = text, 0

    def _peek(self) -> str:
        while self.pos < len(self.text) and self.text[self.pos].isspace():
            self.pos += 1
        return self.text[self.pos] if self.pos < len(self.text) else ""

    def _take(self, char: str) -> bool:
        if self._peek() == char:
            self.pos += 1
            return True
        return False

    def _expect(self, char: str) -> None:
        if not self._take(char):
            raise helper.ExpressionSyntaxError(f"expected {char!r} in matrix expression")

    def parse(self):
        value = self._sum()
        if self._peek():
            raise helper.ExpressionSyntaxError(
                f"unexpected {self.text[self.pos:self.pos + 10]!r} in matrix expression")
        return value

    # --- grammar -----------------------------------------------------------
    def _sum(self):
        left = self._product()
        while self._peek() in ("+", "-"):
            op = self.text[self.pos]
            self.pos += 1
            right = self._product()
            left = _matrix_add(left, right, op)
        return left

    def _product(self):
        left = self._power()
        while True:
            char = self._peek()
            if char in ("*", "/", "@"):
                self.pos += 1
                right = self._power()
                left = _matrix_divide(left, right) if char == "/" else _matrix_multiply(left, right)
            elif char and (char.isalnum() or char in "_([." or char.isalpha()):
                # implicit multiplication: 3M, 2(A + B), λ I, M x
                left = _matrix_multiply(left, self._power())
            else:
                return left

    def _power(self):
        base = self._unary()
        if self._take("^"):
            self._peek()
            if self.text.startswith("T", self.pos) and not (
                    self.pos + 1 < len(self.text) and self.text[self.pos + 1].isalnum()):
                self.pos += 1
                return _transpose(_expect_matrix(base, "transpose"))
            negative = self._take("-")
            exponent = self._primary()
            if _is_matrix(exponent):
                raise helper.ExpressionSyntaxError("a matrix cannot be an exponent")
            return _matrix_power(base, _scalar_mul(-1, exponent) if negative else exponent)
        return base

    def _unary(self):
        if self._take("-"):
            return _matrix_multiply(-1.0, self._unary())
        self._take("+")
        return self._primary()

    def _primary(self):
        char = self._peek()
        if char == "[":
            return self._literal()
        if char == "(":
            self.pos += 1
            value = self._sum()
            self._expect(")")
            return value
        number = self.NUMBER.match(self.text, self.pos)
        if number:
            self.pos = number.end()
            return float(number.group())
        name = self.NAME.match(self.text, self.pos)
        if not name:
            raise helper.ExpressionSyntaxError("incomplete matrix expression")
        self.pos = name.end()
        word = name.group()
        if self._peek() == "(" and word in _MATRIX_FUNCS:
            self.pos += 1
            arguments = []
            if not self._take(")"):
                while True:
                    arguments.append(self._sum())
                    if self._take(","):
                        continue
                    self._expect(")")
                    break
            return _matrix_function(word, arguments)
        if word in MATRICES:
            return MATRICES[word]
        if word == "identity" and word not in ENVIRONMENT:
            return IdentityMatrix()
        if word == "I" and _identity_free():
            return IdentityMatrix()
        sized = _SIZED_IDENTITY.fullmatch(word) if _identity_free() else None
        if sized:
            return helper.Matrix.identity(int(sized.group(1)))
        return _scalar_of(word)

    def _literal(self):
        self._expect("[")
        if self._peek() == "[":
            rows = []
            while True:
                self._expect("[")
                rows.append(self._entries())
                self._expect("]")
                if not self._take(","):
                    break
            self._expect("]")
            return _make_matrix(rows)
        row = self._entries()
        self._expect("]")
        return _make_matrix([row])

    def _entries(self) -> list:
        entries = [self._entry()]
        while self._take(","):
            entries.append(self._entry())
        return entries

    def _entry(self):
        self._peek()
        start, depth = self.pos, 0
        while self.pos < len(self.text):
            char = self.text[self.pos]
            if char in "([{":
                depth += 1
            elif char in ")}":
                depth -= 1
            elif char == "]":
                if depth == 0:
                    break
                depth -= 1
            elif char == "," and depth == 0:
                break
            self.pos += 1
        text = self.text[start:self.pos].strip()
        if not text:
            raise helper.ExpressionSyntaxError("empty matrix entry")
        return _scalar_of(text)


def _scalar_of(text: str):
    """A number when `text` is one, else the symbolic expression (x, a + b, λ^2 ...)."""
    value = _substitute(helper.parse_expression(text))
    return _simplify_scalar(value)


def _expect_matrix(value, what: str):
    if not _is_matrix(value):
        raise helper.ExpressionSyntaxError(f"{what} needs a matrix")
    return value


def _with_identity(matrix, scale, sign):
    """matrix + sign * scale * I, taking the size from `matrix`."""
    if not matrix.issquare():
        raise ValueError("an identity matrix can only be added to a square matrix")
    rows = [list(row) for row in matrix.matrix]
    for index in range(matrix.rows):
        rows[index][index] = _scalar_add(rows[index][index], scale, sign)
    return _make_matrix(rows)


def _matrix_add(a, b, op: str):
    sign = 1 if op == "+" else -1
    if _is_scalar(a) and _is_scalar(b):
        return _scalar_add(a, b, sign)
    if _is_scalar(a) or _is_scalar(b):
        raise ValueError("cannot add a number and a matrix")
    if isinstance(a, IdentityMatrix) and isinstance(b, IdentityMatrix):
        return IdentityMatrix(_scalar_add(a.scale, b.scale, sign))
    if isinstance(a, IdentityMatrix):
        return _with_identity(_negate(b) if sign == -1 else b, a.scale, 1)
    if isinstance(b, IdentityMatrix):
        return _with_identity(a, b.scale, sign)
    if isinstance(a, helper.Matrix) and isinstance(b, helper.Matrix):
        return a + b if sign == 1 else a - b
    a, b = _promote(a), _promote(b)
    if (a.rows, a.cols) != (b.rows, b.cols):
        raise ValueError("matrix dimensions must match for " + ("addition" if sign == 1 else "subtraction"))
    return _make_matrix([[_scalar_add(x, y, sign) for x, y in zip(ra, rb)]
                         for ra, rb in zip(a.matrix, b.matrix)])


def _negate(matrix):
    return _matrix_multiply(-1.0, matrix)


def _matrix_multiply(a, b):
    if _is_scalar(a) and _is_scalar(b):
        return _scalar_mul(a, b)
    if _is_scalar(a) or _is_scalar(b):
        factor, matrix = (a, b) if _is_scalar(a) else (b, a)
        if isinstance(matrix, IdentityMatrix):
            return IdentityMatrix(_scalar_mul(matrix.scale, factor))
        if isinstance(matrix, helper.Matrix) and not _is_symbolic(factor):
            return matrix * factor
        grid = _promote(matrix).matrix
        return _make_matrix([[_scalar_mul(v, factor) for v in row] for row in grid])
    if isinstance(a, IdentityMatrix) and isinstance(b, IdentityMatrix):
        return IdentityMatrix(_scalar_mul(a.scale, b.scale))
    if isinstance(a, IdentityMatrix):
        return _matrix_multiply(a.scale, b)
    if isinstance(b, IdentityMatrix):
        return _matrix_multiply(b.scale, a)
    if isinstance(a, helper.Matrix) and isinstance(b, helper.Matrix):
        return a @ b
    a, b = _promote(a), _promote(b)
    if a.cols != b.rows:
        raise ValueError(f"cannot multiply matrix dimensions {(a.rows, a.cols)} and {(b.rows, b.cols)}")
    rows = []
    for i in range(a.rows):
        row = []
        for j in range(b.cols):
            total = _scalar_constant(0)
            for k in range(a.cols):
                total = total + a.matrix[i][k] * b.matrix[k][j]
            row.append(_simplify_scalar(total))
        rows.append(row)
    return _make_matrix(rows)


def _matrix_divide(a, b):
    if _is_matrix(b):
        raise ValueError("cannot divide by a matrix; multiply by its inverse instead")
    if not _is_symbolic(b) and b == 0:
        raise ZeroDivisionError("division by zero")
    if _is_scalar(a):
        return _scalar_div(a, b)
    if isinstance(a, IdentityMatrix):
        return IdentityMatrix(_scalar_div(a.scale, b))
    if isinstance(a, helper.Matrix) and not _is_symbolic(b):
        return a / b
    return _make_matrix([[_scalar_div(v, b) for v in row] for row in _promote(a).matrix])


def _matrix_power(base, exponent):
    if not _is_matrix(base):
        if not (_is_symbolic(base) or _is_symbolic(exponent)):
            return base ** exponent
        return _simplify_scalar(helper.power(_as_expression(base), _as_expression(exponent)))
    if _is_symbolic(exponent):
        raise ValueError("matrix powers need a whole-number exponent")
    if isinstance(base, IdentityMatrix):
        return IdentityMatrix(_matrix_power(base.scale, exponent))
    if not base.issquare() or exponent != int(exponent):
        raise ValueError("matrix powers need a square matrix and a whole-number exponent")
    exponent = int(exponent)
    if isinstance(base, SymbolicMatrix) and abs(exponent) > 64:
        raise ValueError("symbolic matrix powers are limited to exponents up to 64")
    if exponent < 0:
        base, exponent = _inverse(base), -exponent
    result = helper.Matrix.identity(base.rows)
    for _ in range(exponent):
        result = _matrix_multiply(result, base)
    return result


def _transpose(matrix):
    return matrix if isinstance(matrix, IdentityMatrix) else matrix.astransposed()


def _inverse(matrix):
    if isinstance(matrix, IdentityMatrix):
        return IdentityMatrix(_scalar_div(1, matrix.scale))
    return matrix.inverse()


def _need_size(name: str):
    return ValueError(f"{name} of a bare identity matrix depends on its size; write identity(n)")


def _matrix_function(name: str, arguments: list):
    if name == "identity":
        if not arguments:
            return IdentityMatrix()
        if len(arguments) != 1 or _is_matrix(arguments[0]) or _is_symbolic(arguments[0]) \
                or arguments[0] != int(arguments[0]) or arguments[0] < 1:
            raise helper.ExpressionSyntaxError("usage: identity(n)")
        return helper.Matrix.identity(int(arguments[0]))
    if name == "linsolve":
        if len(arguments) != 2:
            raise helper.ExpressionSyntaxError("usage: linsolve(A, b)")
        matrix, vector = _expect_matrix(arguments[0], name), _expect_matrix(arguments[1], name)
        if not (isinstance(matrix, helper.Matrix) and isinstance(vector, helper.Matrix)):
            raise ValueError("linsolve works on matrices of numbers only")
        solution = matrix.solve(vector.data)
        return helper.Matrix(len(solution), 1, solution)
    if len(arguments) != 1:
        raise helper.ExpressionSyntaxError(f"usage: {name}(A)")
    matrix = _expect_matrix(arguments[0], name)
    if name == "det":
        if isinstance(matrix, IdentityMatrix):
            raise _need_size("the determinant")
        return matrix.determinant()
    if name == "inv":
        return _inverse(matrix)
    if name == "transpose":
        return _transpose(matrix)
    if isinstance(matrix, IdentityMatrix):
        raise _need_size("the trace")
    if isinstance(matrix, SymbolicMatrix):
        return matrix.trace()
    if not matrix.issquare():
        raise ValueError("trace requires a square matrix")
    return sum(matrix.matrix[i][i] for i in range(matrix.rows))


def _plain_math(text: str) -> str:
    """\\lambda, \\pi ... inside a matrix expression become plain symbols."""
    return helper.translate_input(text) if "\\" in text else text


def _scalar_side(text: str):
    """One side of an equation that uses matrices (det(A - λI) = 0) as an Expression."""
    value = _MatrixParser(_plain_math(text.strip())).parse()
    if _is_matrix(value):
        raise helper.ExpressionSyntaxError("an equation needs numbers on both sides, not a matrix")
    return _as_expression(value)


def _matrix_input(source: str):
    """Handle matrix assignments and expressions; return (handled, result)."""
    assignment = _MATRIX_ASSIGN.fullmatch(source)
    if assignment:
        keyword, name, text = assignment.groups()
        explicit = keyword.lower() in ("matrix", "mat")
        if "=" in text or not (explicit or _looks_like_matrix(text)):
            return False, None
        value = _MatrixParser(_plain_math(text)).parse()
        if _is_matrix(value):
            MATRICES[name] = value
            ENVIRONMENT.pop(name, None)
            _builtin_names.discard(name)
        elif explicit:
            raise helper.ExpressionSyntaxError("matrix assignment needs a matrix value")
        else:
            ENVIRONMENT[name] = (value if _is_symbolic(value)
                                 else _scalar_constant(helper._clean_number(complex(value))))
            MATRICES.pop(name, None)
            _builtin_names.discard(name)
        return True, None
    first = source.split(None, 1)[0].lower()
    if "=" not in source and first not in _RESERVED and _looks_like_matrix(source):
        value = _MatrixParser(_plain_math(source)).parse()
        if _is_matrix(value):
            MATRICES["ans"] = value
            ENVIRONMENT.pop("ans", None)
            return True, _show_matrix(value)
        if _is_symbolic(value):
            _remember(value)
            return True, str(value)
        _remember(helper._clean_number(complex(value)))
        return True, _number_text(value)
    return False, None


_FUNC_DEF_PATTERN = re.compile(r"^(?:let\s+)?([^\W\d]\w*)\s*\(([^)]*)\)\s*=\s*(.+)$")


_STATEMENT_SPLIT = re.compile(r"(?<!\\);")
_RESERVED = {"let", "set", "unset", "diff", "integrate", "eval", "table", "matrix", "mat",
             "factor", "apart", "partial", "fractions", "gcd", "lcm", "factorint",
             "help", "vars", "reset", "plot"}
_SOLVE_PREFIX = re.compile(
    r"solve\s+(?:[^\W\d]\w*(?:\s*,\s*[^\W\d]\w*)*\s*:\s*)?(.+)", re.DOTALL | re.IGNORECASE)


def _is_system(pieces: list[str]) -> bool:
    for piece in pieces:
        words = piece.split(None, 1)
        if piece.count("=") != 1 or _FUNC_DEF_PATTERN.fullmatch(piece):
            return False
        if words and words[0].lower() in _RESERVED:
            return False
    return True


def _solve_system(pieces: list[str]):
    expressions = []
    for piece in pieces:
        left, right = helper.translate_input(piece).split("=", 1)
        if not left.strip() or not right.strip():
            raise helper.ExpressionSyntaxError("both sides of an equation are required")
        difference = (_substitute(helper.parse_expression(left.strip()))
                      - _substitute(helper.parse_expression(right.strip())))
        if isinstance(difference, helper.Quotient):
            difference = difference.numerator
        expressions.append(difference)
    return expressions[0].solve(*expressions[1:])


def parse(input_: str):
    source = re.sub(r"\s*\n\s*", " ", input_.strip())
    if not source:
        return None
    source = _normalize_latex_layout(source)

    prefixed = _SOLVE_PREFIX.fullmatch(source)
    if prefixed:
        source = prefixed.group(1).strip()

    pieces = [p.strip() for p in _STATEMENT_SPLIT.split(source) if p.strip()]
    if len(pieces) > 1:
        if _is_system(pieces):
            result = _solve_system(pieces)
        else:
            outputs = [r for r in (parse(piece) for piece in pieces) if r is not None]
            return "\n".join(_format_result(r) for r in outputs) or None
    else:
        result = _parse_single(source)
    _remember(result)
    return result



def _split_piecewise_items(text: str) -> list[str]:
    return _split_top_level(text)


def _parse_piecewise_definition(match: re.Match):
    name, params_text, body = match.groups()
    params = [p.strip() for p in params_text.split(",") if p.strip()]
    body = body.strip()
    if not (body.startswith("{") and body.endswith("}")):
        return False
    branches, default = [], None
    for item in _split_piecewise_items(body[1:-1]):
        if ":" in item:
            condition, expression = item.split(":", 1)
            if not condition.strip() or not expression.strip():
                raise helper.ExpressionSyntaxError("piecewise branches use condition: expression")
            branches.append((condition.strip(), expression.strip()))
        else:
            if default is not None:
                raise helper.ExpressionSyntaxError("piecewise functions allow only one default branch")
            default = item.strip()
    if default is None:
        raise helper.ExpressionSyntaxError("piecewise function needs a final default expression")
    if not params:
        raise helper.ExpressionSyntaxError("piecewise function needs at least one parameter")
    PIECEWISE_FUNCTIONS[name.lower()] = (params, branches, default)
    helper.FUNCTIONS.pop(name.lower(), None)
    return True


def _constant_float_with_env(text: str, values: dict[str, float]) -> float:
    saved = {name: ENVIRONMENT.get(name) for name in values}
    try:
        ENVIRONMENT.update({name: _scalar_constant(value) for name, value in values.items()})
        return _constant_float(text)
    finally:
        for name, value in saved.items():
            if value is None:
                ENVIRONMENT.pop(name, None)
            else:
                ENVIRONMENT[name] = value


def _substitute_with_env(text: str, values: dict[str, float]):
    saved = {name: ENVIRONMENT.get(name) for name in values}
    try:
        ENVIRONMENT.update({name: _scalar_constant(value) for name, value in values.items()})
        return _substitute(helper.parse_expression(text))
    finally:
        for name, value in saved.items():
            if value is None:
                ENVIRONMENT.pop(name, None)
            else:
                ENVIRONMENT[name] = value


def _with_parameters(text: str, values: dict):
    """Parse `text` with each parameter replaced by its value (a symbolic expression)."""
    parsed = helper.parse_expression(text)
    if values:
        parsed = helper._substitute_variables(parsed, values)
    return _substitute(parsed)


def _float_with_parameters(text: str, values: dict) -> float:
    value = _with_parameters(text, values)
    if _free_names(value):
        raise NotANumber(f"{text!r} is not a number")
    return float(value.evaluate())


_LOGIC_SYMBOLS = (
    (re.compile(r"\\(?:land|wedge)(?![A-Za-z])"), " ∧ "),
    (re.compile(r"\\(?:lor|vee)(?![A-Za-z])"), " ∨ "),
    (re.compile(r"\\(?:neg|lnot)(?![A-Za-z])"), "¬"),
    (re.compile(r"<="), "≤"), (re.compile(r">="), "≥"), (re.compile(r"!="), "≠"),
)


def _condition_text(condition: str) -> str:
    for pattern, symbol in _LOGIC_SYMBOLS:
        condition = pattern.sub(symbol, condition)
    if "\\" in condition:
        try:
            condition = helper.translate_input(condition)
        except helper.ExpressionSyntaxError:
            pass
    return re.sub(r"\s+", " ", condition).strip()


class PiecewiseResult:
    """A piecewise value that could not be decided yet: rows of (expression, condition)."""

    def __init__(self, rows):
        self.rows = rows        # [(Expression | Quotient, condition text or None for "otherwise")]

    def __str__(self):
        values = [str(value) for value, _ in self.rows]
        width = max(len(v) for v in values)
        count = len(self.rows)
        if count == 1:
            braces = ["{"]
        elif count == 2:
            braces = ["⎧", "⎩"]
        elif count % 2:
            braces = ["⎧"] + ["⎪"] * (count // 2 - 1) + ["⎨"] + ["⎪"] * (count // 2 - 1) + ["⎩"]
        else:
            braces = ["⎧"] + ["⎪"] * (count - 2) + ["⎩"]
        lines = []
        for brace, value, (_, condition) in zip(braces, values, self.rows):
            when = "otherwise" if condition is None else "if " + _condition_text(condition)
            lines.append(f"{brace} {value:<{width}}  {when}")
        return "\n".join(lines)

    __repr__ = __str__


def _name_arguments(condition: str, values: dict) -> str:
    """Show a kept condition in terms of the call's arguments: x < 0 for f(y) reads y < 0."""
    def argument(match):
        value = values.get(match.group(0))
        if value is None:
            return match.group(0)
        text = str(value)
        return text if re.fullmatch(r"[^\W\d]\w*|\d+(?:\.\d+)?", text) else f"({text})"
    return re.sub(r"(?<![\\\w])[^\W\d]\w*", argument, condition) if values else condition


def _piecewise_value(branches, default, values=None):
    """Pick the branch that applies; keep undecided ones as a PiecewiseResult."""
    values = values or {}
    value_of = lambda text: _float_with_parameters(text, values)
    rows = []
    for condition, expression in branches:
        verdict = _decide(condition, value_of)
        if verdict is False:
            continue
        value = _with_parameters(expression, values)
        if verdict is True:
            if not rows:
                return value
            rows.append((value, None))      # nothing after a certain branch is reachable
            return PiecewiseResult(rows)
        rows.append((value, _name_arguments(condition, values)))
    rows.append((_with_parameters(default, values), None))
    return rows[0][0] if len(rows) == 1 else PiecewiseResult(rows)


def _eval_piecewise_expression(source: str):
    """Evaluate a standalone piecewise expression using the current environment.

    Syntax: {condition: expression, condition: expression, default}
    Conditions are checked from left to right; the final item is the default.
    When a condition depends on a variable without a value, the result is the
    piecewise expression itself, shown with its conditions.
    """
    text = source.strip()
    if not (text.startswith("{") and text.endswith("}")):
        return None

    items = _split_piecewise_items(text[1:-1])
    if len(items) < 2:
        raise helper.ExpressionSyntaxError(
            "a piecewise expression needs at least one condition and a default"
        )

    branches = []
    default = None
    for index, item in enumerate(items):
        if ":" in item:
            if default is not None:
                raise helper.ExpressionSyntaxError(
                    "the default expression must be the final piecewise item"
                )
            condition, expression = item.split(":", 1)
            if not condition.strip() or not expression.strip():
                raise helper.ExpressionSyntaxError(
                    "piecewise branches use condition: expression"
                )
            branches.append((condition.strip(), expression.strip()))
        else:
            if default is not None or index != len(items) - 1:
                raise helper.ExpressionSyntaxError(
                    "piecewise expressions need one final default expression"
                )
            default = item.strip()

    if not default:
        raise helper.ExpressionSyntaxError(
            "piecewise expression needs a final default expression"
        )
    return _piecewise_value(branches, default)


def _eval_piecewise_call(source: str):
    match = re.fullmatch(r"([^\W\d]\w*)\s*\((.*)\)", source, re.DOTALL)
    if not match or match.group(1).lower() not in PIECEWISE_FUNCTIONS:
        return None
    name, args_text = match.groups()
    params, branches, default = PIECEWISE_FUNCTIONS[name.lower()]
    args = _split_top_level(args_text)
    if len(args) != len(params):
        raise helper.ExpressionSyntaxError(f"{name} expects {len(params)} argument(s)")
    values = {param: _substitute(helper.parse_expression(arg)) for param, arg in zip(params, args)}
    return _piecewise_value(branches, default, values)


_ROW_BREAK = re.compile(r"\\\\(?:\s*\[[^\]]*\])?")
_MATRIX_ENVIRONMENT = re.compile(
    r"(?:\\left\s*[(\[|.]\s*)?"
    r"\\begin\{(?:(?:[pbBvV]?matrix\*?|smallmatrix)\}(?:\[[lcr]\])?|array\}\{[^{}]*\})"
    r"(.*?)\\end\{(?:[pbBvV]?matrix\*?|smallmatrix|array)\}"
    r"(?:\s*\\right\s*[)\]|.])?",
    re.DOTALL,
)


def _latex_matrix_to_internal(text: str) -> str:
    """Convert LaTeX matrix/array environments to the nested-list matrix syntax."""
    def convert(match):
        body = re.sub(r"\\hline", " ", match.group(1))
        rows = [row for row in _ROW_BREAK.split(body) if row.strip()]
        return "[" + ",".join(
            "[" + ",".join(helper.translate_input(cell.strip()) for cell in row.split("&")) + "]"
            for row in rows
        ) + "]"
    return _MATRIX_ENVIRONMENT.sub(convert, text)


# ---------------------------------------------------------------------------
# LaTeX layout: symbols, cases/align/gather environments, multi-line input
# ---------------------------------------------------------------------------

_LATEX_REWRITES = [
    (re.compile(r"\\left\s*\\\{|\\lbrace(?![A-Za-z])|\\\{"), "{"),
    (re.compile(r"\\right\s*\\\}|\\rbrace(?![A-Za-z])|\\\}"), "}"),
    (re.compile(r"\\right\s*\.(?![0-9])"), ""),
    (re.compile(r"\\(?:leqslant|leq|le)(?![A-Za-z])"), "<="),
    (re.compile(r"\\(?:geqslant|geq|ge)(?![A-Za-z])"), ">="),
    (re.compile(r"\\(?:neq|ne)(?![A-Za-z])"), "!="),
    (re.compile(r"\\lt(?![A-Za-z])"), "<"),
    (re.compile(r"\\gt(?![A-Za-z])"), ">"),
    (re.compile(r"\\(?:cdots|ldots|dots[bc]?|hdots|mathellipsis)(?![A-Za-z])"), "..."),
    (re.compile(r"\\(?:cdot|times)(?![A-Za-z])"), "*"),
    (re.compile(r"\\(?:operatorname|mathrm)\s*\{\s*(det|inv|trace|tr|transpose|identity|linsolve)\s*\}"),
     lambda m: "trace" if m.group(1) == "tr" else m.group(1)),
    (re.compile(r"\\det(?![A-Za-z])"), "det"),
    (re.compile(r"\^\s*(?:\{\s*)?\\(?:top|intercal)(?![A-Za-z])(?:\s*\})?"), "^T"),
]
# ---------------------------------------------------------------------------
# Set theory — LaTeX set notation, membership tests, and quantifiers
# ---------------------------------------------------------------------------

# Standard number sets (mathbb).  Evaluated numerically when tested against.
_MATHBB = {
    "N": "mathbb_N", "Z": "mathbb_Z", "Q": "mathbb_Q",
    "R": "mathbb_R", "C": "mathbb_C", "P": "mathbb_P",
    "Z+": "mathbb_Zpos", "Z-": "mathbb_Zneg",
}
# Keep the recognised set tokens so we can detect them later.
_MATHBB_TOKENS = frozenset(_MATHBB.values())

# Pre-compiled patterns for the set-theory pre-pass.
_SET_MEMBERSHIP  = re.compile(
    r"^(.+?)\s*\\(?:in|notin|not\\s*\\in)\s+(.+)$", re.DOTALL
)
_SET_IN_NOTIN    = re.compile(r"\\(notin|in)(?![A-Za-z])")
_SET_SUBSET      = re.compile(r"\\(subseteq?|supseteq?|subset|supset)(?![A-Za-z])")
_SET_BINOP       = re.compile(r"\\(cup|cap|setminus|triangle|symdiff)(?![A-Za-z])")
_MATHBB_PATTERN  = re.compile(r"\\mathbb\s*\{\s*([A-Za-z][^{}]*?)\s*\}")
_SET_LITERAL     = re.compile(r"^\{(.*)\}$", re.DOTALL)
_QUANTIFIER      = re.compile(
    r"^\\(forall|exists)\s+([^\W\d]\w*)\s+\\in\s+(.+?)\s*:\s*(.+)$", re.DOTALL
)

# Rewrite \mathbb{X} to a placeholder token early so the LaTeX parser does not
# choke.  We do this in the LaTeX-layout normaliser.
def _expand_mathbb(source: str) -> str:
    def _repl(m: re.Match) -> str:
        key = re.sub(r"\s+", "", m.group(1))
        return _MATHBB.get(key, f"mathbb_{key}")
    return _MATHBB_PATTERN.sub(_repl, source)


def _parse_set_literal(text: str) -> list | None:
    """Return the elements of a {a,b,c} literal, or None."""
    text = text.strip()
    m = _SET_LITERAL.fullmatch(text)
    if not m:
        return None
    items = _split_top_level(m.group(1))
    result = []
    for item in items:
        try:
            result.append(_constant_float(item.strip()))
        except Exception:
            return None   # symbolic elements not supported in set ops
    return result


def _membership_test(value_text: str, set_text: str, negated: bool) -> bool | None:
    """Test value ∈ / ∉ set.  Returns bool or None if the set is not recognised."""
    set_text = set_text.strip()

    # --- Standard number sets ---
    if set_text in _MATHBB_TOKENS or set_text in _MATHBB.values():
        try:
            value = _constant_float(value_text)
        except Exception:
            return None   # symbolic — cannot decide
        name = set_text
        if name in ("mathbb_N",):
            result = float(value).is_integer() and value >= 0
        elif name in ("mathbb_Zpos",):
            result = float(value).is_integer() and value > 0
        elif name in ("mathbb_Zneg",):
            result = float(value).is_integer() and value < 0
        elif name in ("mathbb_Z",):
            result = float(value).is_integer()
        elif name in ("mathbb_Q",):
            # Heuristic: if the decimal expansion within our precision looks rational
            from fractions import Fraction
            try:
                f = Fraction(value).limit_denominator(10 ** 9)
                result = abs(float(f) - float(value)) < 1e-9
            except Exception:
                result = True  # treat as rational when uncertain
        elif name in ("mathbb_R",):
            result = math.isfinite(float(value))
        elif name in ("mathbb_C",):
            result = True   # every real number is complex
        elif name in ("mathbb_P",):  # primes
            n = int(value)
            if not float(value).is_integer() or n < 2:
                result = False
            else:
                result = all(n % i for i in range(2, int(n ** 0.5) + 1))
        else:
            return None
        return (not result) if negated else result

    # --- Explicit set literal: {1, 2, 3} ---
    elements = _parse_set_literal(set_text)
    if elements is not None:
        try:
            value = _constant_float(value_text)
        except Exception:
            return None
        result = any(math.isclose(value, e, rel_tol=1e-9, abs_tol=1e-12) for e in elements)
        return (not result) if negated else result

    return None


def _set_binop(left_text: str, op: str, right_text: str):
    """Evaluate set ∪ / ∩ / \\ on literal sets."""
    left = _parse_set_literal(left_text)
    right = _parse_set_literal(right_text)
    if left is None or right is None:
        raise helper.ExpressionSyntaxError(
            f"set {op} requires explicit sets like {{1, 2, 3}}"
        )
    if op in ("cup", "union"):
        seen = set()
        result = []
        for x in left + right:
            key = round(x, 12)
            if key not in seen:
                seen.add(key)
                result.append(x)
        return result
    if op in ("cap", "intersection"):
        return [x for x in left if any(math.isclose(x, y, rel_tol=1e-9) for y in right)]
    if op in ("setminus", "minus"):
        return [x for x in left if not any(math.isclose(x, y, rel_tol=1e-9) for y in right)]
    if op in ("triangle", "symdiff"):
        only_left  = [x for x in left  if not any(math.isclose(x, y, rel_tol=1e-9) for y in right)]
        only_right = [x for x in right if not any(math.isclose(x, y, rel_tol=1e-9) for y in left)]
        return only_left + only_right
    raise helper.ExpressionSyntaxError(f"unknown set operation: {op}")


def _subset_test(left_text: str, op: str, right_text: str) -> bool:
    left = _parse_set_literal(left_text)
    right = _parse_set_literal(right_text)
    if left is None or right is None:
        raise helper.ExpressionSyntaxError(
            "subset tests require explicit sets like {1, 2, 3}"
        )
    def contained(a, b):
        return all(any(math.isclose(x, y, rel_tol=1e-9) for y in b) for x in a)
    if op in ("subset", "subsetneq"):
        return contained(left, right) and (op == "subseteq" or left != right)
    if op in ("subseteq", "subseteqq"):
        return contained(left, right)
    if op in ("supset", "supsetneq"):
        return contained(right, left) and (op == "supseteq" or left != right)
    if op in ("supseteq", "supseteqq"):
        return contained(right, left)
    raise helper.ExpressionSyntaxError(f"unknown subset operator: {op}")


def _quantifier_test(quantifier: str, var: str, set_text: str, condition: str) -> bool:
    """Evaluate ∀x∈S: cond(x) or ∃x∈S: cond(x) for explicit sets."""
    elements = _parse_set_literal(set_text)
    if elements is None:
        raise helper.ExpressionSyntaxError(
            "quantifiers require an explicit set like {1, 2, 3}"
        )
    results = []
    for elem in elements:
        saved = ENVIRONMENT.get(var)
        try:
            ENVIRONMENT[var] = _scalar_constant(elem)
            cond_stripped = condition.strip()
            try:
                # A comparison, or several combined with \land/\lor/\neg.
                result = _evaluate_logical_condition(cond_stripped, _constant_float)
                results.append(result)
                continue
            except helper.ExpressionSyntaxError:
                pass
            # Fall back: evaluate as a plain numeric expression (truthy).
            val = _constant_float(cond_stripped)
            results.append(bool(val))
        except Exception:
            raise helper.ExpressionSyntaxError(
                f"quantifier condition {condition!r} could not be evaluated at {var}={elem}"
            )
        finally:
            if saved is None:
                ENVIRONMENT.pop(var, None)
            else:
                ENVIRONMENT[var] = saved
    if quantifier == "forall":
        return all(results)
    if quantifier == "exists":
        return any(results)
    raise helper.ExpressionSyntaxError(f"unknown quantifier: {quantifier}")


def _try_set_theory(source: str):
    """Return a set-theory result if `source` is a set-theory expression, else None."""
    # Normalise \mathbb{X} -> token before anything else
    source = _expand_mathbb(source)

    # ∀ / ∃ quantifiers
    q = _QUANTIFIER.fullmatch(source)
    if q:
        quantifier, var, set_text, condition = q.groups()
        set_text = _expand_mathbb(set_text).strip()
        return _quantifier_test(quantifier, var, set_text, condition)

    # Set binary operations: left \cup/\cap/\setminus right
    # Scan for a binary op at the top level (outside braces)
    binop_match = _find_set_binop(source)
    if binop_match:
        left, op, right = binop_match
        return _set_binop(left, op, right)

    # Subset / superset test
    subset_match = _find_set_subset(source)
    if subset_match:
        left, op, right = subset_match
        return _subset_test(left, op, right)

    # Membership: value \in set  or  value \notin set
    mem = _find_membership(source)
    if mem:
        value_text, op, set_text = mem
        negated = "notin" in op
        result = _membership_test(value_text, set_text, negated)
        if result is not None:
            return result

    return None   # not a set-theory expression


def _find_membership(source: str):
    """Find `value \\in set` or `value \\notin set` at the top level."""
    # Scan for \in or \notin not inside braces
    depth = 0
    i = 0
    while i < len(source):
        c = source[i]
        if c in "({[":
            depth += 1; i += 1; continue
        if c in ")}]":
            depth -= 1; i += 1; continue
        if depth == 0 and c == "\\":
            tail = source[i:]
            m = re.match(r"\\(notin|not\s*\\in|in)(?![A-Za-z])", tail)
            if m:
                op = m.group(1)
                left = source[:i].strip()
                right = source[i + m.end():].strip()
                if left and right:
                    return left, op, right
        i += 1
    return None


def _find_set_binop(source: str):
    """Find \\cup / \\cap / \\setminus at the top level."""
    depth = 0
    i = 0
    while i < len(source):
        c = source[i]
        if c in "({[":
            depth += 1; i += 1; continue
        if c in ")}]":
            depth -= 1; i += 1; continue
        if depth == 0 and c == "\\":
            tail = source[i:]
            m = re.match(r"\\(cup|cap|setminus|triangle|symdiff)(?![A-Za-z])", tail)
            if m:
                op = m.group(1)
                left = source[:i].strip()
                right = source[i + m.end():].strip()
                if left and right:
                    return left, op, right
        i += 1
    return None


def _find_set_subset(source: str):
    """Find \\subset / \\subseteq / \\supset / \\supseteq at the top level."""
    depth = 0
    i = 0
    while i < len(source):
        c = source[i]
        if c in "({[":
            depth += 1; i += 1; continue
        if c in ")}]":
            depth -= 1; i += 1; continue
        if depth == 0 and c == "\\":
            tail = source[i:]
            m = re.match(r"\\(subseteqq?|supseteqq?|subsetneq|supsetneq|subset|supset)(?![A-Za-z])", tail)
            if m:
                op = m.group(1)
                left = source[:i].strip()
                right = source[i + m.end():].strip()
                if left and right:
                    return left, op, right
        i += 1
    return None

# ---------------------------------------------------------------------------

_MATRIX_POWER = re.compile(r"([^\W\d]\w*)\s*\^\s*\{\s*(T|-1)\s*\}")
_CASES_ENVIRONMENTS = {"cases", "dcases", "rcases"}
_PASSTHROUGH_ENVIRONMENTS = {"equation", "displaymath", "math", "subequations"}
_LAYOUT_ENVIRONMENTS = {
    "align", "alignat", "aligned", "alignedat", "flalign", "gather", "gathered",
    "split", "multline", "eqnarray",
}
_ANY_ENVIRONMENT = re.compile(
    r"\\begin\{([A-Za-z]+)(\*?)\}(?:\{\d+\})?(.*?)\\end\{\1\2\}", re.DOTALL
)
_TYPESETTING_NOISE = re.compile(
    r"\\(?:label|tag|hspace\*?|vspace\*?)\s*\{[^{}]*\}"
    r"|\\(?:nonumber|notag|displaystyle|qquad|quad|hfill|hline)(?![A-Za-z])"
    r"|\\[,;:! ]"
)
_KEYWORD_TEXT = re.compile(
    r"\\(?:text|mbox|textrm|textit|mathrm)\s*\{\s*([A-Za-z ]*?)\s*\}"
)


def _clean_cell(text: str) -> str:
    return _TYPESETTING_NOISE.sub(" ", text).strip().rstrip(",;").strip()


def _clean_condition(text: str) -> str:
    text = _KEYWORD_TEXT.sub(lambda m: f" {m.group(1)} ", _TYPESETTING_NOISE.sub(" ", text))
    text = re.sub(r"^\s*(?:if|when|for|where|on)\b", "", text, flags=re.IGNORECASE)
    return text.strip().rstrip(",.;").strip()


def _cases_rows(body: str) -> list[str]:
    return [row for row in _ROW_BREAK.split(body) if row.strip()]


def _cases_is_system(rows: list[str]) -> bool:
    r"""True when \begin{cases} is being used for a system of simultaneous
    equations (\begin{cases} x+y=3 \\ x-y=1 \end{cases}) rather than its
    other, older use as a piecewise function (\begin{cases} a & x<0 \\ b &
    \text{otherwise} \end{cases}). A piecewise row always has a "&"-separated
    condition column; a system of equations never does, so the presence of
    any "&" anywhere in the block distinguishes the two."""
    return bool(rows) and "&" not in "".join(rows)


def _cases_to_system(rows: list[str]) -> str:
    r"""\begin{cases} x+y=3 \\ x-y=1 \end{cases} -> "x+y=3; x-y=1", the same
    semicolon-joined form `solve` already accepts from a plain line."""
    statements = [_clean_cell(row) for row in rows]
    statements = [s.rstrip(".") for s in statements if s]
    if not statements:
        raise helper.ExpressionSyntaxError("empty cases environment")
    return "; ".join(statements)


def _cases_to_piecewise(body: str) -> str:
    r"""\begin{cases} a & x<0 \\ b & \text{otherwise} \end{cases} -> {x<0: a, b}."""
    branches: list[tuple[str, str]] = []
    default = None
    for row in _cases_rows(body):
        cells = row.split("&", 1)
        expression = _clean_cell(cells[0])
        condition = _clean_condition(cells[1]) if len(cells) > 1 else ""
        if not expression:
            raise helper.ExpressionSyntaxError("every row of cases needs an expression")
        if condition.lower() in ("", "otherwise", "else", "elsewhere"):
            if default is not None:
                raise helper.ExpressionSyntaxError("cases allows only one `otherwise` row")
            default = expression
        else:
            branches.append((condition, expression))
    if not branches and default is None:
        raise helper.ExpressionSyntaxError("empty cases environment")
    if default is None:  # no `otherwise` row: the last row also covers everything left over
        default = branches[-1][1]
    return "{" + ", ".join([*(f"{c}: {e}" for c, e in branches), default]) + "}"


def _layout_to_statements(body: str) -> str:
    """align/gather/...: one statement per row, joined with `;` (so equations form a system)."""
    # Nested environments (a matrix, say) keep their own `&` and `\\`: set them aside.
    nested: list[str] = []

    def stash(match):
        nested.append(match.group(0))
        return f"\x00{len(nested) - 1}\x00"

    body = _ANY_ENVIRONMENT.sub(stash, body)
    statements = []
    for row in _ROW_BREAK.split(body):
        row = _clean_cell(row.replace("&", " "))
        row = row.rstrip(".").strip()
        if row:
            statements.append(re.sub(r"\x00(\d+)\x00", lambda m: nested[int(m.group(1))], row))
    return "; ".join(statements)


def _normalize_environments(text: str) -> str:
    def convert(match):
        name, star, body = match.groups()
        if name in _CASES_ENVIRONMENTS:
            normalized_body = _normalize_environments(body)
            rows = _cases_rows(normalized_body)
            if _cases_is_system(rows):
                return _cases_to_system(rows)
            return _cases_to_piecewise(normalized_body)
        if name in _PASSTHROUGH_ENVIRONMENTS:  # no rows or columns, just a wrapper
            return _clean_cell(_normalize_environments(body))
        if name in _LAYOUT_ENVIRONMENTS:
            return _layout_to_statements(_normalize_environments(body))
        return match.group(0)  # matrices etc. are converted later
    return _ANY_ENVIRONMENT.sub(convert, text)


def _normalize_latex_layout(source: str) -> str:
    # A^{T} and A^{-1} on a stored matrix use the plain matrix-power spelling.
    source = _MATRIX_POWER.sub(
        lambda m: f"{m.group(1)}^{m.group(2)}" if m.group(1) in MATRICES else m.group(0), source
    )
    if "\\" not in source:
        return source
    # Expand \mathbb{X} tokens before the main LaTeX rewrites.
    source = _expand_mathbb(source)
    for pattern, replacement in _LATEX_REWRITES:
        source = pattern.sub(replacement, source)
    return _normalize_environments(source)


_ENVIRONMENT_TOKEN = re.compile(r"\\(begin|end)\s*\{([^{}]*)\}")


def _open_environments(text: str) -> list[str]:
    r"""Names of \begin{...} environments that have not been closed by \end{...} yet."""
    stack: list[str] = []
    for token in _ENVIRONMENT_TOKEN.finditer(text):
        kind, name = token.groups()
        if kind == "begin":
            stack.append(name)
        elif name in stack:
            while stack.pop() != name:  # close it, and anything left open inside it
                pass
    return stack


_GREEK_ASSIGNMENT = re.compile(r"\\([A-Za-z]+)\s*=\s*([^=].*)", re.DOTALL)


def _parse_single(source: str):
    # `\lambda = 4` sets the Greek letter the way `let \lambda = 4` does, and shows it.
    greek = _GREEK_ASSIGNMENT.fullmatch(source)
    if greek and greek.group(1) in helper._GREEK:
        symbol = helper._GREEK[greek.group(1)]
        _parse_single(f"let {symbol} = {greek.group(2).strip()}")
        shown = (_show_matrix(MATRICES[symbol]) if symbol in MATRICES
                 else _text_of_value(ENVIRONMENT[symbol]))
        return f"{symbol} =\n{shown}" if symbol in MATRICES else f"{symbol} = {shown}"

    # Set-theory expressions (membership, subsets, unions, quantifiers).
    # These are tried before the symbolic algebra parser so that \in, \cup, etc.
    # do not cause "Unsupported LaTeX command" errors.
    if "\\" in source:
        set_result = _try_set_theory(source)
        if set_result is not None:
            return set_result

    # Standalone piecewise expressions use the current variable environment.
    if source.startswith("{") and source.endswith("}") and not helper._LATEX_INFIX.search(source):
        return _eval_piecewise_expression(source)

    # Handle list assignments and list-valued expressions before the matrix
    # parser, whose bracket syntax is reserved for matrices.
    if source.startswith("let ") and (r"\begin{" in source or re.match(r"let\s+[^=]+=\s*\[\s*\[", source)):
        source = _latex_matrix_to_internal(source)
        handled, matrix_result = _matrix_input(source)
        if handled:
            return matrix_result
    if source.startswith("let "):
        return _parse_assignment(source)
    if not _FUNC_DEF_PATTERN.fullmatch(source):
        vector_result = _vectorized_expression(source)
        if vector_result is not None:
            return vector_result

    source = _latex_matrix_to_internal(source)
    handled, matrix_result = _matrix_input(source)
    if handled:
        return matrix_result

    func_match = _FUNC_DEF_PATTERN.fullmatch(source)
    if func_match and not source.startswith("let ") \
            and func_match.group(1).lower() in (helper._FUNCTION_NAMES | set(_MATRIX_FUNCS)):
        func_match = None   # `sin(x) = 0` is an equation, not a new function called sin
    if func_match and func_match.group(3).strip().startswith("{"):
        if _parse_piecewise_definition(func_match):
            return None
    if func_match:
        name = func_match.group(1).lower()
        PIECEWISE_FUNCTIONS.pop(name, None)
        params = [p.strip() for p in func_match.group(2).split(",") if p.strip()]
        body_text = func_match.group(3).strip()
        if not body_text:
            raise helper.ExpressionSyntaxError("function body cannot be empty")
        saved_params = {param: ENVIRONMENT.pop(param, None) for param in params}
        newly_shadowed = set(params) - _shadowed
        _shadowed.update(newly_shadowed)
        try:
            body_expr = _substitute(helper.parse_expression(body_text))
        finally:
            _shadowed.difference_update(newly_shadowed)
            for param, previous in saved_params.items():
                if previous is not None:
                    ENVIRONMENT[param] = previous
        helper.FUNCTIONS[name] = (params, body_expr)
        return None

    piecewise_result = _eval_piecewise_call(source)
    if piecewise_result is not None:
        return piecewise_result

    source = _latex_matrix_to_internal(source)
    source = helper.translate_input(_latex_calculus(source)).strip()

    limit = _LIMIT_COMMAND.fullmatch(source)
    if limit:
        variable, direction, target, body = limit.groups()
        return _evaluate_limit(variable, direction, target.strip(), body.strip())

    text_limit = _TEXT_LIMIT_COMMAND.fullmatch(source)
    if text_limit:
        variable, target, direction, body = text_limit.groups()
        return _evaluate_limit(variable, direction or "both", target.strip(), body.strip())

    series = _SERIES_PATTERN.fullmatch(source)
    if series:
        return _series_input(series)

    word = source.lower()
    if word == "plot":
        raise helper.ExpressionSyntaxError("usage: plot f(x)   or   plot x from -5 to 5: f(x)")
    if word == "vars":
        return _vars_command()
    if word == "reset":
        return _reset_command()
    if word == "help" or word.startswith("help "):
        return _help_command(source[4:])

    for pattern, handler in (
        (_FACTOR_PATTERN, _factor_input),
        (_PARTIAL_PATTERN, _partial_fractions_input),
        (_TABLE_PATTERN, _table_input),
        (_PLOT_PATTERN, _plot_input),
        (_NUMBER_COMMAND, _number_command),
    ):
        extra = pattern.fullmatch(source)
        if extra:
            return handler(extra)

    if source.startswith("let "):
        return _parse_assignment(source)

    set_command = _SET_PATTERN.fullmatch(source)
    if set_command:
        return _parse_set(set_command)

    unset_command = _UNSET_PATTERN.fullmatch(source)
    if unset_command:
        return _parse_unset(unset_command)

    command = _COMMAND_PATTERN.fullmatch(source)
    if command:
        return _parse_command(command)

    vector_result = _vectorized_expression(source)
    if vector_result is not None:
        return vector_result

    if source.count("=") == 1:
        left_text, right_text = source.split("=", 1)
        if not left_text.strip() or not right_text.strip():
            raise helper.ExpressionSyntaxError("both sides of an equation are required")
        if _looks_like_matrix(left_text) or _looks_like_matrix(right_text):
            left, right = (_scalar_side(text) for text in (left_text, right_text))
        else:
            left = _substitute(helper.parse_expression(left_text.strip()))
            right = _substitute(helper.parse_expression(right_text.strip()))
        return (left - right).solve()

    if "=" in source:
        raise helper.ExpressionSyntaxError("only one equals sign is allowed")

    return _substitute(helper.parse_expression(source))


def _complex_text(value: complex) -> str:
    """1+2j -> "1 + 2i" (the algebra command writes the imaginary unit as i)."""
    real, imaginary = value.real, value.imag
    def number(x):
        return str(int(x)) if float(x).is_integer() else str(x)
    if imaginary == 0:
        return number(real)
    magnitude = abs(imaginary)
    imaginary_text = "i" if magnitude == 1 else f"{number(magnitude)}i"
    if real == 0:
        return ("-" if imaginary < 0 else "") + imaginary_text
    return f"{number(real)} {'-' if imaginary < 0 else '+'} {imaginary_text}"


def _text_of_value(value) -> str:
    return _complex_text(value) if isinstance(value, complex) else str(value)


def _format_result(result) -> str:
    if isinstance(result, complex):
        return _complex_text(result)
    if isinstance(result, bool):
        return "True" if result else "False"
    if isinstance(result, list):
        # A list returned by a set operation is displayed as {a, b, c}
        # only when every element is numeric; otherwise use the normal display.
        if all(isinstance(x, (int, float)) for x in result):
            def _fmt(x):
                if isinstance(x, float) and x.is_integer():
                    return str(int(x))
                return str(x)
            return "{" + ", ".join(_fmt(x) for x in result) + "}"
        return _display_list(result)
    if not isinstance(result, dict):
        return str(result)
    lines = []
    for name, value in result.items():
        values = value if isinstance(value, list) else [value]
        lines.append(f"{name} = " + " or ".join(_text_of_value(v) for v in values))
    return "\n".join(lines)
