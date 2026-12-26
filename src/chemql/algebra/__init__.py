"""Symbolic algebra for ChemQL.

Two entry points share one engine and one set of variables:

* the ``algebra`` command (alias ``sym``) takes raw maths text, like ``balance`` does::

      algebra let a = 3
      algebra diff x: x^3 + a*x
      algebra solve x^2 - 4 = 0

* ``sym_*`` functions use ordinary ChemQL brace calls and return values that work
  inside ``fn{...}``, ``transform{...}`` and the rest of the language::

      sym_diff{"x^3 + 2x", "x"}            # 3x^2 + 2
      sym_solve{"x^2 - 4 = 0"}             # {'x': ['2', '-2']}
"""

from __future__ import annotations

import contextlib
import re

from . import engine, helper

__all__ = [
    "AlgebraError", "run", "run_value", "match_command", "sym_eval", "sym_diff", "sym_integrate",
    "sym_solve", "sym_factor", "sym_limit", "sym_series", "sym_partial_fractions", "sym_let",
    "sym_define", "sym_set", "sym_reset", "sym_vars", "sym_table", "snapshot", "restore",
    "set_plot_guard",
]


class AlgebraError(ValueError):
    """A symbolic-algebra input could not be understood or evaluated."""


_COMMAND_RE = re.compile(r"(?:algebra|sym)(?=\s|$)\s*(.*)", re.IGNORECASE | re.DOTALL)


def match_command(text: str):
    """The maths text after `algebra` / `sym`, or None when `text` is not that command."""
    match = _COMMAND_RE.fullmatch(text.strip())
    return match.group(1).strip() if match else None


def set_plot_guard(function) -> None:
    """Install a callable that runs before a plot opens (ChemQL checks its sandbox there)."""
    engine.before_plot = function


def _to_text(result) -> str | None:
    return None if result is None else engine._format_result(result)


def run_value(source: str):
    """Evaluate maths text and return the engine's own result object (or None)."""
    source = source.strip()
    if not source:
        raise AlgebraError("Nothing to evaluate. Try: algebra diff x: x^3")
    try:
        return engine.parse(source)
    except AlgebraError:
        raise
    except RecursionError:
        raise AlgebraError("Expression is too deeply nested") from None
    except (helper.ExpressionSyntaxError, ValueError, ArithmeticError, TypeError,
            KeyError, IndexError, AttributeError, OverflowError) as exc:
        raise AlgebraError(str(exc) or type(exc).__name__) from exc


def run(source: str) -> str | None:
    """Evaluate maths text and return its display text (None for silent statements)."""
    return _to_text(run_value(source))


# ---------------------------------------------------------------------------
# Brace-call functions
# ---------------------------------------------------------------------------

def _text_of(value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        raise AlgebraError("Expected an expression, not a boolean")
    if isinstance(value, (int, float)):
        return repr(value)
    return str(value)


def _name(value, what="variable") -> str:
    text = _text_of(value).strip()
    if not re.fullmatch(r"[^\W\d]\w*", text):
        raise AlgebraError(f"{what.capitalize()} must be a name such as \"x\", got {text!r}")
    return text


def _plain(result):
    """Python values for ChemQL: text for expressions, dict/list of text for solutions."""
    if result is None:
        return None
    if isinstance(result, dict):
        return {name: ([str(v) for v in value] if isinstance(value, list) else str(value))
                for name, value in result.items()}
    if isinstance(result, list):
        return [str(item) for item in result]
    return str(result)


def sym_eval(expression, values=None, **named):
    """Simplify an expression, or evaluate it at values: sym_eval{"x^2 + 1", {"x": 3}}."""
    text = _text_of(expression)
    values = {**(values or {}), **named}
    if values:
        assignments = ", ".join(f"{_name(k)}={_text_of(v)}" for k, v in values.items())
        return _plain(run_value(f"eval {assignments}: {text}"))
    return _plain(run_value(text))


def sym_diff(expression, variable="x", order=1):
    """Derivative: sym_diff{"x^3", "x"}; the third argument is the order."""
    order = int(order)
    if order < 1:
        raise AlgebraError("Order must be 1 or more")
    marker = f"{_name(variable)} {order}" if order > 1 else _name(variable)
    return _plain(run_value(f"diff {marker}: {_text_of(expression)}"))


def sym_integrate(expression, variable="x", lower=None, upper=None):
    """Indefinite integral, or definite with bounds: sym_integrate{"x^2", "x", 0, 3}."""
    if (lower is None) != (upper is None):
        raise AlgebraError("Give both bounds or neither")
    name = _name(variable)
    if lower is None:
        return _plain(run_value(f"integrate {name}: {_text_of(expression)}"))
    return _plain(run_value(
        f"integrate {name} from {_text_of(lower)} to {_text_of(upper)}: {_text_of(expression)}"))


def sym_solve(*equations):
    """Solve an equation or a system: sym_solve{"x^2 - 4 = 0"}, sym_solve{"x + y = 3", "x - y = 1"}."""
    if not equations:
        raise AlgebraError("sym_solve needs at least one equation")
    flat = []
    for equation in equations:
        flat.extend(equation if isinstance(equation, (list, tuple)) else [equation])
    return _plain(run_value("solve " + "; ".join(_text_of(e) for e in flat)))


def sym_factor(expression, variable="x"):
    """Factor a polynomial over the rationals: sym_factor{"x^3 - x", "x"}."""
    return _plain(run_value(f"factor {_name(variable)}: {_text_of(expression)}"))


def sym_limit(expression, variable="x", target=0, direction="both"):
    """Limit from both sides, left, or right: sym_limit{"sin(x)/x", "x", 0}."""
    side = _text_of(direction).strip().lower()
    if side not in {"both", "left", "right"}:
        raise AlgebraError('Limit direction must be "both", "left", or "right"')
    target_text = _text_of(target).strip()
    if target_text.casefold() in {"inf", "infinity", "+inf", "+infinity", "∞"}:
        target_text = "+infinity"
    elif target_text.casefold() in {"-inf", "-infinity", "-∞"}:
        target_text = "-infinity"
    return _plain(run_value(
        f"__limit__ {_name(variable)} {side} {target_text}: {_text_of(expression)}"
    ))


def sym_series(expression, variable="x", center=0, order=5):
    """Return the Taylor polynomial through `order` at `center`."""
    return _plain(run_value(
        f"series {_name(variable)} around {_text_of(center)} order {int(order)}: "
        f"{_text_of(expression)}"
    ))


def sym_partial_fractions(expression, variable="x"):
    """Decompose a supported rational function into partial fractions."""
    return _plain(run_value(f"apart {_name(variable)}: {_text_of(expression)}"))


def sym_let(name, expression):
    """Bind a symbolic variable: sym_let{"a", "2x + 1"}."""
    run_value(f"let {_name(name)} = {_text_of(expression)}")
    return None


def sym_define(signature, body):
    """Define a symbolic function: sym_define{"f(x)", "x^2 + 1"}, then sym_eval{"f(3)"}."""
    run_value(f"{_text_of(signature).strip()} = {_text_of(body)}")
    return None


def sym_table(expression, variable, start, stop, step=1):
    """Value table: sym_table{"x^2", "x", 0, 5}."""
    text = f"table {_name(variable)}={_text_of(start)}..{_text_of(stop)} step {_text_of(step)}: {_text_of(expression)}"
    return _plain(run_value(text))


def sym_set(setting, value):
    """Change precision or mode: sym_set{"precision", 30}, sym_set{"mode", "decimal"}."""
    setting = _text_of(setting).lower()
    if setting not in ("precision", "mode"):
        raise AlgebraError('Setting must be "precision" or "mode"')
    return run(f"set {setting} {_text_of(value)}")


def sym_reset():
    """Forget every symbolic variable, function and matrix."""
    return run("reset")


def sym_vars():
    """List the symbolic variables, functions and matrices that are defined."""
    return run("vars")


# ---------------------------------------------------------------------------
# State handling (used by ChemQL's isolated test blocks)
# ---------------------------------------------------------------------------

def snapshot():
    """Capture everything a symbolic session can change."""
    return {
        "environment": dict(engine.ENVIRONMENT),
        "matrices": dict(engine.MATRICES),
        "piecewise": dict(engine.PIECEWISE_FUNCTIONS),
        "functions": dict(helper.FUNCTIONS),
        "builtin_names": set(engine._builtin_names),
        "precision": helper.PRECISION,
        "mode": helper.MODE,
    }


def restore(state) -> None:
    """Put back what `snapshot` captured."""
    for target, saved in ((engine.ENVIRONMENT, state["environment"]),
                          (engine.MATRICES, state["matrices"]),
                          (engine.PIECEWISE_FUNCTIONS, state["piecewise"]),
                          (helper.FUNCTIONS, state["functions"])):
        target.clear()
        target.update(saved)
    engine._builtin_names.clear()
    engine._builtin_names.update(state["builtin_names"])
    with contextlib.suppress(ValueError):
        helper.set_precision(state["precision"])
    with contextlib.suppress(ValueError):
        helper.set_mode(state["mode"])
