"""Regression tests for the four 1.10.1 features: version bump, the unit
system improvements, \\begin{cases} used to solve simultaneous equations,
and compound \\land/\\lor/\\neg conditions in \\forall/\\exists and in
piecewise functions."""
import pytest

import chemql
from chemql.algebra import engine as algebra_engine


def alg(source):
    result = algebra_engine.parse(source)
    return algebra_engine._format_result(result) if result is not None else None


@pytest.fixture(autouse=True)
def _fresh_algebra_state():
    algebra_engine.parse("reset")
    yield


# --- version -----------------------------------------------------------

def test_version_is_at_least_1_8_2():
    assert tuple(int(part) for part in chemql.__version__.split(".")[:3]) >= (1, 8, 2)


# --- unit system ---------------------------------------------------------

def test_luminosity_units_cd_lm_lx():
    assert str(chemql.process_inline("5 cd")) == "5 cd"
    assert str(chemql.process_inline("200 lm")) == "200 lm"
    assert str(chemql.process_inline("300 lx")) == "300 lx"


def test_new_electrical_and_magnetic_units():
    assert str(chemql.process_inline("10 pF")) == "10 pF"
    assert str(chemql.process_inline("5 mS")) == "5 mS"
    assert str(chemql.process_inline("2 mH")) == "2 mH"
    assert str(chemql.process_inline("1.5 T")) == "1.5 T"
    assert str(chemql.process_inline("1 Wb")) == "1 Wb"


def test_compound_derived_unit_conversion():
    # F * V = C, T * m^2 = Wb: dimensional analysis resolves to the named unit.
    assert str(chemql.process_inline('to{(1 F) * (5 V), "C"}')) == "5 C"
    assert str(chemql.process_inline('to{(2 T) * (3 m^2), "Wb"}')) == "6 Wb"


def test_angle_and_ratio_units_collapse_to_plain_numbers():
    import math
    assert chemql.process_inline("90 deg") == pytest.approx(math.pi / 2)
    assert chemql.process_inline("500 ppm") == pytest.approx(0.0005)
    assert chemql.process_inline("1 rad") == pytest.approx(1.0)


def test_unit_mismatch_error_names_both_dimensions():
    with pytest.raises(Exception, match="luminous intensity.*capacitance|capacitance.*luminous"):
        chemql.process_inline("(5 cd) + (3 F)")


def test_unit_typo_gets_a_did_you_mean_suggestion():
    with pytest.raises(Exception, match="Did you mean"):
        chemql.process_inline('to{5 mol, "molz"}')


def test_units_package_delegates_to_real_quantity_system():
    chemql.process_lines(["load units"])
    # Backward-compatible legacy lowercase spellings still work.
    assert chemql.process_inline('units::convert{101.325, "kpa", "atm"}') == pytest.approx(1.0, rel=1e-3)
    assert chemql.process_inline('units::convert{100, "c", "f"}') == pytest.approx(212.0)
    assert chemql.process_inline('units::convert{32, "f", "c"}') == pytest.approx(0.0)
    # New units/compound units now reachable through the same function.
    assert chemql.process_inline('units::convert{500, "mT", "T"}') == pytest.approx(0.5)
    assert chemql.process_inline('units::convert{180, "deg", "rad"}') == pytest.approx(3.14159265, rel=1e-6)
    assert chemql.process_inline('units::convert{1, "kJ/mol", "J/mol"}') == pytest.approx(1000.0)


def test_units_celsius_kelvin_fahrenheit_helpers():
    chemql.process_lines(["load units"])
    assert chemql.process_inline("units::celsius_to_kelvin{0}") == pytest.approx(273.15)
    assert chemql.process_inline("units::kelvin_to_celsius{273.15}") == pytest.approx(0.0)
    assert chemql.process_inline("units::celsius_to_fahrenheit{100}") == pytest.approx(212.0)
    assert chemql.process_inline("units::fahrenheit_to_celsius{32}") == pytest.approx(0.0)


# --- \begin{cases} for simultaneous equations -----------------------------

def test_cases_block_solves_a_two_equation_system():
    result = alg(r"solve \begin{cases} x + y = 3 \\ x - y = 1 \end{cases}")
    assert "x = 2" in result
    assert "y = 1" in result


def test_cases_block_solves_without_explicit_solve_prefix():
    result = alg(r"\begin{cases} x + y = 3 \\ x - y = 1 \end{cases}")
    assert "x = 2" in result
    assert "y = 1" in result


def test_cases_block_solves_a_three_equation_system():
    result = alg(r"\begin{cases} 2x + y = 5 \\ x - y = 1 \\ x + 2y = 4 \end{cases}")
    assert "x = 2" in result
    assert "y = 1" in result


def test_cases_block_with_single_equation_still_solves():
    result = alg(r"solve \begin{cases} x^2 - 4 = 0 \end{cases}")
    assert "2" in result and "-2" in result


def test_cases_block_piecewise_use_still_works():
    """The older cases-as-piecewise-function meaning (with "&" condition
    columns) must be unaffected by the new system-detection."""
    alg(r"f(x) = \begin{cases} -x + 100 & x < 0 \\ x + 10 & \text{otherwise} \end{cases}")
    assert alg("f(-3)") == "103"
    assert alg("f(3)") == "13"


# --- compound \land/\lor/\neg conditions -----------------------------------

def test_forall_with_land():
    assert alg(r"\forall x \in \{1,2,3,4,5\}: x > 0 \land x < 10") == "True"
    assert alg(r"\forall x \in \{1,2,3,4,5\}: x > 0 \land x < 4") == "False"


def test_exists_with_land():
    assert alg(r"\exists x \in \{1,2,3,4,5\}: x > 2 \land x < 4") == "True"


def test_forall_with_lor():
    assert alg(r"\forall x \in \{-5,-3,8,10\}: x < 0 \lor x > 5") == "True"
    assert alg(r"\forall x \in \{1,2,3\}: x < 0 \lor x > 5") == "False"


def test_exists_with_lor():
    assert alg(r"\exists x \in \{1,2,3\}: x < 0 \lor x > 2") == "True"


def test_quantifier_with_neg_and_parentheses():
    assert alg(r"\forall x \in \{1,2,3\}: \neg (x > 5)") == "True"
    assert alg(r"\exists x \in \{1,2,3\}: \neg (x = 2)") == "True"


def test_quantifier_land_binds_tighter_than_lor():
    # x < 2 OR (x > 3 AND x < 20): true for 1 (first disjunct) and 5, 10
    # (second disjunct); would be false for 10 if \land bound looser.
    assert alg(r"\forall x \in \{1,5,10\}: x < 2 \lor x > 3 \land x < 20") == "True"


def test_quantifier_wedge_and_vee_aliases():
    assert alg(r"\forall x \in \{1,2,3\}: x > 0 \wedge x < 10") == "True"
    assert alg(r"\exists x \in \{1,2,3\}: x < 0 \vee x > 2") == "True"


def test_quantifier_three_way_and():
    assert alg(r"\forall x \in \{2,4,6\}: x > 0 \land x < 10 \land x != 5") == "True"


def test_piecewise_function_with_compound_condition():
    alg(r"f(x) = \begin{cases} 1 & x > 0 \land x < 10 \\ -1 & \text{otherwise} \end{cases}")
    assert alg("f(5)") == "1"
    assert alg("f(50)") == "-1"
    assert alg("f(-5)") == "-1"

    alg(r"g(x) = \begin{cases} 1 & x < 0 \lor x > 100 \\ 0 & \text{otherwise} \end{cases}")
    assert alg("g(-5)") == "1"
    assert alg("g(200)") == "1"
    assert alg("g(50)") == "0"
