"""Symbolic atoms (x^x, sin(x)), the imaginary unit, symbolic matrices, the generic
identity, symbolic piecewise values, Greek assignments, derived-unit simplification,
macros in expressions and the algebra syntax classifier."""
import cmath
import math
import warnings

import pytest

import chemql
from chemql.algebra import engine as algebra_engine, syntax
from chemql.quantity import Quantity, UncertainValue, UnitError


def alg(source):
    result = algebra_engine.parse(source)
    return algebra_engine._format_result(result) if result is not None else None


@pytest.fixture(autouse=True)
def _fresh_algebra_state():
    algebra_engine.parse("reset")
    yield


# --- units -----------------------------------------------------------------

def test_watts_times_seconds_is_joules():
    assert str(Quantity(3, "W") * Quantity(4, "s")) == "12 J"


@pytest.mark.parametrize("left,right,expected", [
    ((3, "kW"), (4, "s"), "12 kJ"),
    ((2, "V"), (3, "A"), "6 W"),
])
def test_products_collapse_to_derived_units(left, right, expected):
    assert str(Quantity(*left) * Quantity(*right)) == expected


def test_quotients_and_scales_that_do_not_collapse_are_untouched():
    assert str(Quantity(6, "J") / Quantity(2, "s")) == "3 W"
    assert str(Quantity(3, "W") * Quantity(4, "h")) == "12 W*h"
    assert str(Quantity(5, "mol") / Quantity(2, "L")) == "2.5 mol/L"


def test_uncertainty_literals_propagate_through_unit_arithmetic():
    mass = chemql.process_inline("10.42 ± 0.03 g")
    volume = chemql.process_inline("25.0 ± 0.1 mL")
    ascii_mass = chemql.process_inline("10.42 +/- 0.03 g")

    assert isinstance(mass, UncertainValue)
    assert isinstance(ascii_mass, UncertainValue)
    assert str(ascii_mass) == str(mass)
    assert str(mass) == "10.42 ± 0.03 g"
    density = mass / volume
    assert density.nominal.value_in("g/mL") == pytest.approx(0.4168)
    assert density.uncertainty.value_in("g/mL") == pytest.approx(0.00205415575)


def test_uncertainty_rejects_incompatible_units():
    with pytest.raises(UnitError, match="compatible units"):
        UncertainValue(Quantity(1, "g"), Quantity(0.1, "m"))


@pytest.mark.parametrize("notation", ("+/-", "±"))
def test_parenthesized_uncertainty_accepts_a_shared_unit(notation):
    value = chemql.evaluate_python(f"(10 {notation} 0.5) g")

    assert isinstance(value, UncertainValue)
    assert str(value) == "10 ± 0.5 g"


def test_numpy_array_uncertainty_formats_without_scalar_format_spec():
    np = pytest.importorskip("numpy")
    previous = chemql.python_globals.get("v")
    had_previous = "v" in chemql.python_globals
    was_variable = "v" in chemql.CHEMQL_VARIABLES
    chemql.python_globals["v"] = np.array(
        [UncertainValue(10, 1), UncertainValue(20, 2)],
        dtype=object,
    )
    chemql.CHEMQL_VARIABLES.add("v")
    try:
        result = chemql.evaluate_python("v + 5 +/- 0.5")
    finally:
        if had_previous:
            chemql.python_globals["v"] = previous
        else:
            chemql.python_globals.pop("v", None)
        if not was_variable:
            chemql.CHEMQL_VARIABLES.discard("v")

    assert isinstance(result, UncertainValue)
    assert "15 ± 1" in str(result)
    assert "25 ± 2" in str(result)


# --- symbolic powers and functions -------------------------------------------------

def test_variable_exponents():
    assert alg("x^x") == "x^x"
    assert alg("2^x") == "2^x"
    assert alg("x^x * x") == "x*x^x"
    alg("let x = 3")
    assert alg("x^x") == "27"


@pytest.mark.parametrize("expression", ["e^pi", "e^π"])
def test_e_to_the_power_of_pi(expression):
    assert float(alg(expression)) == pytest.approx(math.exp(math.pi))


def test_functions_of_variables_fold_when_assigned():
    assert alg("sin(x)") == "sin(x)"
    alg("let a = sin(y)")
    alg("let y = 0")
    assert alg("a") == "0"


def test_modulo_function_and_latex_forms():
    assert alg(r"\mod{10}{3}") == "1"
    assert alg(r"\mod(x, 3)") == "mod(x, 3)"
    assert alg(r"\operatorname{mod}\left(10,3\right)") == "1"
    assert isinstance(alg(r"\operatorname{mod}\left(x,1\right)=0"), str)
    alg("let x = 10")
    assert alg("mod(x, 3)") == "1"
    assert alg("10 \\bmod 3") == "1"


def test_derivatives_and_integrals_of_atoms():
    assert alg("diff x: x^x") == "ln(x)*x^x + x^x"
    assert alg("diff x: e^x") == "e^x"
    assert alg("integrate x: e^(3x)") == "(1/3)e^(3x) + C"


def test_latex_limits_use_configured_precision_and_both_sides():
    precision = algebra_engine.helper.get_precision()
    try:
        alg("set precision 15")
        assert alg(r"\lim_{x\to 0} x") == "0"
        assert alg(r"\lim_{x\to 4} \frac{1}{x}") == "0.25"
        assert alg(r"\lim_{x\to 0} x^2") == "0"
        assert alg(r"\lim_{x\to 0} \frac{\sin x}{x}") == "1"
        assert alg(r"\lim_{x\to 0} \frac{1-\cos x}{x^2}") == "0.5"
        assert alg(r"\lim_{x\to 0} \frac{|x|}{x}") == "left limit: -1; right limit: 1"
        assert alg(r"\lim_{x\to 0^+} \frac{1}{x}") == "infinity"
        assert alg(r"\lim_{x\to 0^-} \frac{1}{x}") == "-infinity"
        assert alg(r"\lim_{x\to \infty} x") == "infinity"
        assert alg(r"\lim_{x\to -\infty} x") == "-infinity"
        assert alg(r"\lim_{x\to \infty} \frac{1}{x}") == "1e-15"
    finally:
        alg(f"set precision {precision}")


def test_text_limits_and_taylor_series():
    assert alg("limit x to 1: (x^2 - 1)/(x - 1)") == "2"
    assert alg("limit x to 0 from right: 1/x") == "infinity"
    assert alg("series x around 0 order 4: e^x") == "1 + x + 0.5x^2 + (1/6)x^3 + (1/24)x^4"
    assert alg("taylor x at 0 order 2: sin(x)") == "x"


def test_partial_fraction_decomposition():
    assert alg("apart x: 1/(x^2 - 1)") == "(-0.5)/(x + 1) + (0.5)/(x - 1)"
    assert alg("partial fractions x: (2x + 3)/(x^2 - 1)") == (
        "(-0.5)/(x + 1) + (2.5)/(x - 1)"
    )
    assert alg(alg("apart x: 1/(x^2 - 1)")) == "1/(x^2 - 1)"
    assert alg("apart x: 1/(x*(x^2 + 1))") == "(1)/(x) + (-x)/(x^2 + 1)"


def test_taylor_series_rejects_orders_outside_supported_range():
    for order in (-1, 21):
        with pytest.raises(algebra_engine.helper.ExpressionSyntaxError, match="between 0 and 20"):
            alg(f"series x around 0 order {order}: e^x")
    with pytest.raises(algebra_engine.helper.ExpressionSyntaxError, match="cannot depend"):
        alg("series x around x order 2: e^x")


def test_decimal_factorial_uses_gamma_extension():
    assert alg("0.5!") == "0.886226925452758"
    assert alg("1.5!") == "1.32934038817914"
    assert alg("(-0.5)!") == "1.77245385090552"
    assert alg("factorial(0.5)") == "0.886226925452758"
    assert alg("5!") == "120"


def test_equation_with_atoms_is_solved_numerically():
    assert alg("solve 2^x = 8") == "x = 3"


def test_algebra_semicolon_systems_survive_cli_statement_splitting(capsys):
    chemql.process_lines(["algebra solve x + y = 3; x - y = 1"])
    assert capsys.readouterr().out.strip() == "x = 2\ny = 1"


# --- imaginary unit ------------------------------------------------------------------

def test_imaginary_unit():
    assert alg("sqrt(-4)") == "2i"
    assert alg("i^2") == "-1"
    assert alg("i^3") == "-i"
    assert alg("e^{i\\pi}") == "-1"
    assert alg("e^(iπ)") == "-1"
    assert alg("e^(πi)") == "-1"
    assert alg("abs(3+4i)") == "5"
    assert alg("conj(3+4i)") == "3 - 4i"
    assert alg("solve x^2 + 1 = 0") == "x = i or -i"


def test_i_can_be_taken_by_the_user():
    alg("let i = 5")
    assert alg("i^2") == "25"


# --- Greek letters -------------------------------------------------------------------

def test_greek_assignment_forms():
    assert alg("\\lambda = 4") == "λ = 4"
    assert alg("2\\lambda") == "8"
    alg("let \\mu = 3")
    assert alg("\\mu^2") == "9"


# --- matrices ------------------------------------------------------------------------

def test_scalar_times_named_matrix():
    alg("let M = \\begin{matrix}1&2\\\\3&4\\end{matrix}")
    assert alg("3M") == "┌ 3   6  ┐\n└ 9   12 ┘"
    assert alg("det(3M)") == "-18"


def test_symbolic_matrix_determinant_is_an_expression():
    alg("let A = \\begin{matrix}a&b\\\\c&d\\end{matrix}")
    assert alg("det(A)") == "a*d - b*c"
    assert alg("trace(A)") == "a + d"


def test_identity_matrix_display():
    expected = "┌ 1  0 ⋯ ┐\n│ 0  1 ⋯ │\n└ ⋮  ⋮ ⋱ ┘"
    assert alg("I") == expected
    assert alg("identity") == expected


def test_identity_takes_the_size_of_its_neighbour():
    alg("let M = [[1,2],[3,4]]")
    assert alg("det(M - \\lambda I)") == "-2 - 5λ + λ^2"
    assert alg("2M + I") == "┌ 3  4 ┐\n└ 6  9 ┘"
    assert alg("det(M - x I) = 0").startswith("x = ")


def test_identity_name_can_be_taken():
    alg("let I = 5")
    assert alg("I") == "5"


# --- cases ---------------------------------------------------------------------------

def test_cases_with_unknown_variable_is_shown_not_rejected():
    source = "\\begin{cases} 1 & x > 0 \\land x < 10 \\\\ -1 & \\text{otherwise} \\end{cases}"
    assert alg(source) == "⎧ 1   if x > 0 ∧ x < 10\n⎩ -1  otherwise"
    alg("let x = 5")
    assert alg(source) == "1"


def test_piecewise_function_called_with_a_symbol():
    alg("f(x) = {x < 0: -x, x}")
    assert alg("f(-3)") == "3"
    assert alg("f(y)") == "⎧ -y  if y < 0\n⎩ y   otherwise"


# --- eval and bounds -------------------------------------------------------------------

def test_symbolic_eval_and_bounds():
    assert alg("eval x=y+1: x^2") == "y^2 + 2y + 1"
    assert alg("integrate x from 0 to a: x^2") == "(1/3)a^3"


# --- macros with $...$ -------------------------------------------------------------------

def test_macro_inside_algebra_with_inline_math():
    chemql.process_lines(["define half{}", "\\1 / 2", "enddefine"])
    chemql.process_inline("algebra let v = @half{$\\frac{3}{4}$}")
    assert chemql.process_inline("algebra v") == "3/8"


def test_macro_in_let_uses_last_line_value():
    chemql.process_lines(["define frac{}", "algebra \\1", "enddefine"])
    chemql.process_inline("let w = @frac{$\\frac{3}{4}$}")
    assert chemql.process_inline("w") == "3/4"


# --- syntax classifier -----------------------------------------------------------------

def test_syntax_kinds():
    line = "algebra \\frac{1}{2} + \\alpha \\leq \\foo"
    kinds = {line[a:b]: k for a, b, k in syntax.line_spans(line)}
    assert kinds["\\frac"] == "math_command"
    assert kinds["\\alpha"] == "math_symbol"
    assert kinds["\\foo"] == "math_unknown"
    assert syntax.line_spans("let x = 3") is None
    source = "algebra limit x to 0: sin(x)"
    command_kinds = {source[a:b]: k for a, b, k in syntax.line_spans(source)}
    assert command_kinds["limit"] == "math_keyword"
    source = "algebra series x around 0 order 3: x"
    command_kinds = {source[a:b]: k for a, b, k in syntax.line_spans(source)}
    assert command_kinds["series"] == "math_keyword"
    source = "algebra apart x: 1/(x^2 - 1)"
    command_kinds = {source[a:b]: k for a, b, k in syntax.line_spans(source)}
    assert command_kinds["apart"] == "math_keyword"
    inline = syntax.inline_math_spans("let v = @m{$\\frac{3}{4}$}")
    assert inline[0][2] == "math_dollar"


# --- nested risk blocks ------------------------------------------------------------------

def _run_lines(lines, capsys=None):
    import io, contextlib
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        chemql.process_lines(lines)
    return out.getvalue().strip()


def test_nested_risk_in_a_fix_section_keeps_its_own_fix():
    lines = ["risk", "1/0", "fix", "risk", "1/0", "fix", 'print("Yay")', "endrisk", "endrisk"]
    assert _run_lines(lines) == "Yay"


def test_nested_risk_with_an_unknown_command_is_caught_by_the_inner_fix():
    lines = ["risk", "1/0", "fix", "risk", ">", "fix", 'print("Yay")', "endrisk", "endrisk"]
    assert _run_lines(lines) == "Yay"


def test_nested_risk_in_the_risk_section_and_cleanups():
    lines = ["risk", "risk", "1/0", "fix", 'print("inner fix")', "cleanup", 'print("inner cleanup")',
             "endrisk", 'print("after inner")', "fix", 'print("outer fix")', "cleanup",
             'print("outer cleanup")', "endrisk"]
    assert _run_lines(lines).splitlines() == ["inner fix", "inner cleanup", "after inner", "outer cleanup"]


# --- $...$ inline maths in ChemQL --------------------------------------------------------------

def test_inline_math_is_a_number_when_it_can_be():
    assert chemql.process_inline("$\\frac{3}{4}$") == 0.75
    chemql.process_inline("let v = $\\frac{3}{4}$")
    assert chemql.process_inline("v * 4") == 3
    assert chemql.process_inline("$\\sqrt{16}$") == 4
    assert chemql.process_inline("$$\\int_0^1 x^2 dx$$") == pytest.approx(1 / 3)


def test_inline_math_euler_identity_and_latex_exponents():
    assert chemql.process_inline(r"$e ^ \pi$") == pytest.approx(math.exp(math.pi))
    unbracketed = chemql.process_inline(r"$e ^ i\pi$")
    numeric = complex(str(unbracketed).replace("i", "j").replace(" ", ""))
    assert numeric == pytest.approx(math.pi * cmath.exp(1j))
    assert chemql.process_inline(r"$e ^ (i\pi)$") == -1


def test_inline_math_stays_symbolic_and_shares_algebra_variables():
    assert str(chemql.process_inline("$x^2 + 1$")) == "x^2 + 1"
    chemql.process_inline("algebra let a = 5")
    assert chemql.process_inline("$a^2$") == 25


def test_inline_math_inside_expressions_and_not_inside_strings():
    assert chemql.process_inline("$\\frac{1}{2}$ + $\\frac{1}{4}$") == 0.75
    assert chemql.process_inline('"a $ b $ c"') == "a $ b $ c"
    assert chemql.process_inline('"sum: ${1+1}"') == "sum: 2"


def test_inline_math_in_string_interpolation():
    source = r'"${$\pi$} is approximately ${$\frac{355}{113}$}"'
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", SyntaxWarning)
        result = chemql.process_inline(source)
    assert result == "3.141592653589793 is approximately 3.1415929203539825"
    assert not caught


def test_inline_math_errors_are_chemql_errors():
    with pytest.raises(chemql.ChemQLError):
        chemql.process_inline("$\\frac{1}{$")
