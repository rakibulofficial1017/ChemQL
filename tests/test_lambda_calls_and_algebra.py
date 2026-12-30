import pytest

import chemql


@pytest.fixture(autouse=True)
def _clean_algebra():
    chemql.process_inline("algebra reset")
    yield
    chemql.process_inline("algebra reset")


# --- fn{...} literals ------------------------------------------------------------

def test_function_literal_can_be_called_immediately():
    assert chemql.process_inline('fn{name -> "Hello "+name}{2}') == "Hello 2"
    assert chemql.process_inline('fn{a, b -> a + b}{3, 4}') == 7


def test_juxtaposed_string_and_name_concatenate():
    assert chemql.process_inline('fn{name -> "Hello "name}{20}') == "Hello 20"
    chemql.process_inline('let who = "Bob"')
    assert chemql.process_inline('"Hi "who') == "Hi Bob"


def test_juxtaposition_leaves_keywords_alone():
    assert chemql.process_inline('"a" if 1 else "b"') == "a"
    assert chemql.process_inline('"x" in "xyz"') is True


def test_let_binds_result_of_immediate_call():
    chemql.process_inline('let greeting = fn{name -> "Hello "name}{2}')
    assert chemql.process_inline("greeting") == "Hello 2"


def test_curried_and_nested_immediate_calls():
    assert chemql.process_inline("fn{a -> fn{b -> a + b}}{1}{2}") == 3
    assert chemql.process_inline("fn{x -> x * 2}{ fn{y -> y + 1}{4} }") == 10


def test_function_parameter_can_be_called_as_a_lambda(monkeypatch):
    monkeypatch.delitem(chemql.FUNCTIONS, "apply_to_three", raising=False)
    chemql.process_lines([
        "func apply_to_three{x}",
        "return x{3}",
        "endfunc",
    ])

    assert chemql.process_inline("apply_to_three{fn{x -> x**2}}") == 9


def test_lambda_written_without_fn_gets_a_hint():
    with pytest.raises(chemql.ChemQLError, match="fn"):
        chemql.process_inline('greet_unknown{name -> "Hello "name}')


# --- symbolic algebra ----------------------------------------------------------

def test_algebra_command_and_alias():
    assert chemql.process_inline("algebra diff x: x^3 + 2x") == "3x^2 + 2"
    assert chemql.process_inline("sym solve x^2 - 4 = 0") == "x = 2 or -2"


def test_algebra_state_persists_between_lines():
    assert chemql.process_inline("algebra let a = 3") is None
    assert chemql.process_inline("algebra f(x) = x^2 + a") is None
    assert chemql.process_inline("algebra f(2)") == "7"


def test_algebra_accepts_latex_without_chemql_rewriting():
    assert chemql.process_inline(r"algebra \sum_{i=1}^{5}{i^2}") == "55"


def test_algebra_reports_errors_as_chemql_errors():
    with pytest.raises(chemql.ChemQLError):
        chemql.process_inline("algebra solve x^2 + = 0")


def test_algebra_without_arguments_shows_usage():
    assert "Usage: algebra" in chemql.process_inline("algebra")


def test_variable_named_sym_still_works():
    chemql.process_inline("let sym = 10")
    try:
        assert chemql.process_inline("sym + 1") == 11
    finally:
        chemql.process_inline("unset sym")


def test_sym_functions():
    assert chemql.process_inline('sym_diff{"x^4", "x", 2}') == "12x^2"
    assert chemql.process_inline('sym_integrate{"x^2", "x", 0, 3}') == "9"
    assert chemql.process_inline('sym_limit{"sin(x)/x", "x", 0}') == "1"
    assert chemql.process_inline('sym_limit{"1/x", "x", 0, "right"}') == "infinity"
    assert chemql.process_inline('sym_series{"e^x", "x", 0, 3}') == "1 + x + 0.5x^2 + (1/6)x^3"
    assert chemql.process_inline('sym_partial_fractions{"1/(x^2-1)", "x"}') == (
        "(-0.5)/(x + 1) + (0.5)/(x - 1)"
    )
    assert chemql.process_inline('sym_factor{"x^3 - x", "x"}') == "x(x - 1)(x + 1)"
    assert chemql.process_inline('sym_solve{"x + y = 3", "x - y = 1"}') == {"x": "2", "y": "1"}
    assert chemql.process_inline('sym_eval{"x^2 + y", {"x": 3, "y": 1}}') == "10"


def test_sym_functions_work_inside_lambdas():
    chemql.process_inline('let slope = fn{f -> sym_diff{f, "x"}}')
    assert chemql.process_inline('slope{"x^2"}') == "2x"
    assert chemql.process_inline('fn{f -> sym_diff{f, "x"}}{"x^5"}') == "5x^4"


def test_chemql_values_flow_in_through_interpolation():
    chemql.process_inline("let n = 5")
    assert chemql.process_inline('sym_eval{"x^2 + ${n}"}') == "x^2 + 5"


def test_isolated_state_restores_symbolic_variables():
    chemql.process_inline("algebra let kept = 1")
    with chemql._isolated_state():
        chemql.process_inline("algebra let temp = 2")
    assert "temp" not in chemql.process_inline("algebra vars")
    assert "kept" in chemql.process_inline("algebra vars")


def test_plot_is_blocked_in_the_sandbox(monkeypatch):
    monkeypatch.setattr(chemql, "SANDBOX_ENABLED", True)
    monkeypatch.setattr(chemql, "_sandbox_trusted", lambda: False)
    with pytest.raises(PermissionError):
        chemql.process_inline("algebra plot x^2")
