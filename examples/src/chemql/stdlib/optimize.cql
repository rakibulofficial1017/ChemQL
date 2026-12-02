// optimize — Curve fitting and optimisation: polynomial and exponential fits,
// nonlinear model fitting, Nelder-Mead, interpolation. (ChemQL standard library)

[[[
import ast
import math
import operator

def _op_require_same_length(xs, ys):
    xs, ys = list(xs), list(ys)
    if len(xs) != len(ys):
        raise ValueError("xs and ys must have the same length.")
    if len(xs) < 2:
        raise ValueError("Need at least two points.")
    return xs, ys

def _op_require_positive(values, name):
    for v in values:
        if v <= 0:
            raise ValueError(f"Every value in {name} must be greater than zero.")
    return list(values)

def _op_r_squared(ys, predicted):
    mean_y = sum(ys) / len(ys)
    ss_tot = sum((y - mean_y) ** 2 for y in ys)
    ss_res = sum((y - p) ** 2 for y, p in zip(ys, predicted))
    if ss_tot == 0:
        return 1.0 if ss_res == 0 else 0.0
    return 1 - ss_res / ss_tot

def _op_solve_linear_system(matrix, rhs):
    """Solve A x = b by Gaussian elimination with partial pivoting."""
    n = len(matrix)
    A = [row[:] + [rhs[i]] for i, row in enumerate(matrix)]
    for col in range(n):
        pivot_row = max(range(col, n), key=lambda r: abs(A[r][col]))
        if abs(A[pivot_row][col]) < 1e-14:
            raise ValueError("The system is singular (data may be degenerate).")
        A[col], A[pivot_row] = A[pivot_row], A[col]
        pivot = A[col][col]
        A[col] = [v / pivot for v in A[col]]
        for row in range(n):
            if row != col:
                factor = A[row][col]
                A[row] = [a - factor * b for a, b in zip(A[row], A[col])]
    return [A[row][n] for row in range(n)]

def _op_polyfit(xs, ys, degree):
    xs, ys = _op_require_same_length(xs, ys)
    degree = int(degree)
    if degree < 0:
        raise ValueError("degree must be 0 or more.")
    if len(xs) < degree + 1:
        raise ValueError("Need at least degree + 1 points.")
    # Normal equations for least squares: (V^T V) c = V^T y, V = Vandermonde.
    powers = list(range(degree, -1, -1))
    rows = [[x ** p for p in powers] for x in xs]
    n_terms = degree + 1
    AtA = [[sum(rows[i][a] * rows[i][b] for i in range(len(xs))) for b in range(n_terms)]
           for a in range(n_terms)]
    Aty = [sum(rows[i][a] * ys[i] for i in range(len(xs))) for a in range(n_terms)]
    coefficients = _op_solve_linear_system(AtA, Aty)
    predicted = [_op_poly_eval(coefficients, x) for x in xs]
    return {"coefficients": coefficients, "r_squared": _op_r_squared(ys, predicted)}

def _op_poly_eval(coefficients, x):
    result = 0
    for c in coefficients:
        result = result * x + c
    return result

def _op_linear_fit(xs, ys):
    xs, ys = _op_require_same_length(xs, ys)
    n = len(xs)
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    sxx = sum((x - mean_x) ** 2 for x in xs)
    if sxx == 0:
        raise ValueError("All x values are identical; cannot fit a line.")
    sxy = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    slope = sxy / sxx
    intercept = mean_y - slope * mean_x
    predicted = [slope * x + intercept for x in xs]
    return {"slope": slope, "intercept": intercept, "r_squared": _op_r_squared(ys, predicted)}

def _op_exp_fit(xs, ys):
    xs, ys = _op_require_same_length(xs, ys)
    ys = _op_require_positive(ys, "ys")
    log_ys = [math.log(y) for y in ys]
    fit = _op_linear_fit(xs, log_ys)
    a, b = math.exp(fit["intercept"]), fit["slope"]
    predicted = [a * math.exp(b * x) for x in xs]
    return {"a": a, "b": b, "r_squared": _op_r_squared(ys, predicted)}

def _op_power_fit(xs, ys):
    xs, ys = _op_require_same_length(xs, ys)
    xs = _op_require_positive(xs, "xs")
    ys = _op_require_positive(ys, "ys")
    log_xs = [math.log(x) for x in xs]
    log_ys = [math.log(y) for y in ys]
    fit = _op_linear_fit(log_xs, log_ys)
    a, b = math.exp(fit["intercept"]), fit["slope"]
    predicted = [a * (x ** b) for x in xs]
    return {"a": a, "b": b, "r_squared": _op_r_squared(ys, predicted)}

def _op_log_fit(xs, ys):
    xs, ys = _op_require_same_length(xs, ys)
    xs = _op_require_positive(xs, "xs")
    log_xs = [math.log(x) for x in xs]
    fit = _op_linear_fit(log_xs, ys)
    a, b = fit["intercept"], fit["slope"]
    predicted = [a + b * math.log(x) for x in xs]
    return {"a": a, "b": b, "r_squared": _op_r_squared(ys, predicted)}

# --- restricted expression evaluator (multiple named variables) -----------

_OP_FUNCTIONS = {
    "sin": math.sin, "cos": math.cos, "tan": math.tan, "asin": math.asin,
    "acos": math.acos, "atan": math.atan, "atan2": math.atan2,
    "sinh": math.sinh, "cosh": math.cosh, "tanh": math.tanh,
    "exp": math.exp, "log": math.log, "log10": math.log10, "log2": math.log2,
    "sqrt": math.sqrt, "abs": abs, "floor": math.floor, "ceil": math.ceil,
    "min": min, "max": max, "pow": pow,
}
_OP_CONSTANTS = {"pi": math.pi, "e": math.e, "tau": math.tau}
_OP_BINARY = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
              ast.Div: operator.truediv, ast.Mod: operator.mod,
              ast.FloorDiv: operator.floordiv, ast.Pow: operator.pow}
_OP_UNARY = {ast.USub: operator.neg, ast.UAdd: operator.pos}

def _op_compile(expression):
    if not isinstance(expression, str) or not expression.strip():
        raise ValueError('expression must be non-empty text, e.g. "a*exp(-k*x)".')
    try:
        tree = ast.parse(expression.strip().replace("^", "**"), mode="eval")
    except SyntaxError as exc:
        raise ValueError("Invalid expression: " + expression) from exc

    def evaluate(node, variables):
        if isinstance(node, ast.Expression):
            return evaluate(node.body, variables)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return node.value
        if isinstance(node, ast.Name):
            if node.id in variables:
                return variables[node.id]
            if node.id in _OP_CONSTANTS:
                return _OP_CONSTANTS[node.id]
            raise ValueError("Unknown name in expression: " + node.id)
        if isinstance(node, ast.BinOp) and type(node.op) in _OP_BINARY:
            left, right = evaluate(node.left, variables), evaluate(node.right, variables)
            if isinstance(node.op, ast.Pow) and isinstance(right, (int, float)) and abs(right) > 10000:
                raise ValueError("Exponent too large.")
            return _OP_BINARY[type(node.op)](left, right)
        if isinstance(node, ast.UnaryOp) and type(node.op) in _OP_UNARY:
            return _OP_UNARY[type(node.op)](evaluate(node.operand, variables))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _OP_FUNCTIONS and not node.keywords:
            return _OP_FUNCTIONS[node.func.id](*[evaluate(arg, variables) for arg in node.args])
        raise ValueError("Unsupported syntax in expression: " + expression)

    return lambda variables: evaluate(tree, variables)

def _op_safe_value(value):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 1e18
    if not math.isfinite(v):
        return 1e18
    return v

def _op_nelder_mead(expression, start, tolerance=1e-8, max_iterations=500):
    if not isinstance(start, dict) or not start:
        raise ValueError("start must be a non-empty dictionary of variable: value.")
    names = list(start.keys())
    f_raw = _op_compile(expression)

    def f(point):
        return _op_safe_value(f_raw(dict(zip(names, point))))

    n = len(names)
    base = [float(start[name]) for name in names]
    simplex = [base[:]]
    for i in range(n):
        point = base[:]
        step = 0.05 if base[i] == 0 else 0.05 * abs(base[i])
        point[i] += step
        simplex.append(point)
    values = [f(p) for p in simplex]

    for iteration in range(int(max_iterations)):
        order = sorted(range(len(simplex)), key=lambda i: values[i])
        simplex = [simplex[i] for i in order]
        values = [values[i] for i in order]
        if abs(values[-1] - values[0]) < tolerance:
            break
        centroid = [sum(p[d] for p in simplex[:-1]) / n for d in range(n)]
        worst = simplex[-1]
        reflected = [centroid[d] + 1.0 * (centroid[d] - worst[d]) for d in range(n)]
        f_reflected = f(reflected)
        if values[0] <= f_reflected < values[-2]:
            simplex[-1], values[-1] = reflected, f_reflected
        elif f_reflected < values[0]:
            expanded = [centroid[d] + 2.0 * (centroid[d] - worst[d]) for d in range(n)]
            f_expanded = f(expanded)
            if f_expanded < f_reflected:
                simplex[-1], values[-1] = expanded, f_expanded
            else:
                simplex[-1], values[-1] = reflected, f_reflected
        else:
            contracted = [centroid[d] + 0.5 * (worst[d] - centroid[d]) for d in range(n)]
            f_contracted = f(contracted)
            if f_contracted < values[-1]:
                simplex[-1], values[-1] = contracted, f_contracted
            else:
                best = simplex[0]
                simplex = [best] + [[best[d] + 0.5 * (p[d] - best[d]) for d in range(n)] for p in simplex[1:]]
                values = [f(p) for p in simplex]
    order = sorted(range(len(simplex)), key=lambda i: values[i])
    best_point, best_value = simplex[order[0]], values[order[0]]
    return {
        "parameters": dict(zip(names, best_point)),
        "value": best_value,
        "iterations": iteration + 1,
    }

def _op_fit_model(expression, start, xs, ys, max_iterations=500):
    xs, ys = _op_require_same_length(xs, ys)
    if not isinstance(start, dict) or not start:
        raise ValueError("start must be a non-empty dictionary of parameter: value.")
    param_names = list(start.keys())
    f_raw = _op_compile(expression)

    def predict(params, x):
        variables = dict(zip(param_names, params))
        variables["x"] = x
        return f_raw(variables)

    def loss(params):
        total = 0.0
        for x, y in zip(xs, ys):
            residual = _op_safe_value(predict(params, x)) - y
            total += residual * residual
        return total

    result = _op_nelder_mead_raw(loss, [float(start[name]) for name in param_names], max_iterations)
    best_params = dict(zip(param_names, result["point"]))
    predicted = [predict(result["point"], x) for x in xs]
    return {"parameters": best_params, "r_squared": _op_r_squared(ys, predicted)}

def _op_nelder_mead_raw(f, base, max_iterations):
    """Nelder-Mead on a plain Python function f(list) -> number."""
    n = len(base)
    simplex = [base[:]]
    for i in range(n):
        point = base[:]
        step = 0.05 if base[i] == 0 else 0.05 * abs(base[i])
        point[i] += step
        simplex.append(point)
    values = [_op_safe_value(f(p)) for p in simplex]
    iteration = 0
    for iteration in range(int(max_iterations)):
        order = sorted(range(len(simplex)), key=lambda i: values[i])
        simplex = [simplex[i] for i in order]
        values = [values[i] for i in order]
        if abs(values[-1] - values[0]) < 1e-10:
            break
        centroid = [sum(p[d] for p in simplex[:-1]) / n for d in range(n)]
        worst = simplex[-1]
        reflected = [centroid[d] + (centroid[d] - worst[d]) for d in range(n)]
        f_reflected = _op_safe_value(f(reflected))
        if values[0] <= f_reflected < values[-2]:
            simplex[-1], values[-1] = reflected, f_reflected
        elif f_reflected < values[0]:
            expanded = [centroid[d] + 2.0 * (centroid[d] - worst[d]) for d in range(n)]
            f_expanded = _op_safe_value(f(expanded))
            if f_expanded < f_reflected:
                simplex[-1], values[-1] = expanded, f_expanded
            else:
                simplex[-1], values[-1] = reflected, f_reflected
        else:
            contracted = [centroid[d] + 0.5 * (worst[d] - centroid[d]) for d in range(n)]
            f_contracted = _op_safe_value(f(contracted))
            if f_contracted < values[-1]:
                simplex[-1], values[-1] = contracted, f_contracted
            else:
                best = simplex[0]
                simplex = [best] + [[best[d] + 0.5 * (p[d] - best[d]) for d in range(n)] for p in simplex[1:]]
                values = [_op_safe_value(f(p)) for p in simplex]
    order = sorted(range(len(simplex)), key=lambda i: values[i])
    return {"point": simplex[order[0]], "value": values[order[0]]}

def _op_gradient_descent(expression, start, learning_rate=0.01, steps=200):
    if not isinstance(start, dict) or not start:
        raise ValueError("start must be a non-empty dictionary of variable: value.")
    names = list(start.keys())
    f_raw = _op_compile(expression)

    def f(point):
        return _op_safe_value(f_raw(dict(zip(names, point))))

    point = [float(start[name]) for name in names]
    h = 1e-6
    for _ in range(int(steps)):
        gradient = []
        for i in range(len(point)):
            forward = point[:]; forward[i] += h
            backward = point[:]; backward[i] -= h
            gradient.append((f(forward) - f(backward)) / (2 * h))
        point = [p - learning_rate * g for p, g in zip(point, gradient)]
    return {"parameters": dict(zip(names, point)), "value": f(point)}

def _op_interpolate(xs, ys, x):
    xs, ys = _op_require_same_length(xs, ys)
    if any(b <= a for a, b in zip(xs, xs[1:])):
        raise ValueError("xs must be strictly increasing.")
    if not (xs[0] <= x <= xs[-1]):
        raise ValueError(f"x must lie within [{xs[0]}, {xs[-1]}].")
    for i in range(len(xs) - 1):
        if xs[i] <= x <= xs[i + 1]:
            t = (x - xs[i]) / (xs[i + 1] - xs[i])
            return ys[i] + t * (ys[i + 1] - ys[i])
    return ys[-1]

def _op_lagrange(xs, ys, x):
    xs, ys = _op_require_same_length(xs, ys)
    total = 0.0
    n = len(xs)
    for i in range(n):
        term = ys[i]
        for j in range(n):
            if i != j:
                term *= (x - xs[j]) / (xs[i] - xs[j])
        total += term
    return total
]]]

public func polyfit{xs, ys, degree}
    return _op_polyfit(xs, ys, degree)
endfunc

public func linear_fit{xs, ys}
    return _op_linear_fit(xs, ys)
endfunc

public func exp_fit{xs, ys}
    return _op_exp_fit(xs, ys)
endfunc

public func power_fit{xs, ys}
    return _op_power_fit(xs, ys)
endfunc

public func log_fit{xs, ys}
    return _op_log_fit(xs, ys)
endfunc

public func nelder_mead{expression, start, tolerance=1e-08, max_iterations=500}
    return _op_nelder_mead(expression, start, tolerance, max_iterations)
endfunc

public func fit_model{expression, start, xs, ys, max_iterations=500}
    return _op_fit_model(expression, start, xs, ys, max_iterations)
endfunc

public func gradient_descent{expression, start, learning_rate=0.01, steps=200}
    return _op_gradient_descent(expression, start, learning_rate, steps)
endfunc

public func interpolate{xs, ys, x}
    return _op_interpolate(xs, ys, x)
endfunc

public func lagrange{xs, ys, x}
    return _op_lagrange(xs, ys, x)
endfunc
