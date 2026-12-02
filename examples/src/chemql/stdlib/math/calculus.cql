// math::calculus — Numeric calculus on expressions written as text such as "x**2 + 1", and polynomial helpers. (ChemQL standard library)

[[[
def _ca_functions():
    import math
    return {"sin": math.sin, "cos": math.cos, "tan": math.tan, "asin": math.asin, "acos": math.acos,
            "atan": math.atan, "sinh": math.sinh, "cosh": math.cosh, "tanh": math.tanh, "exp": math.exp,
            "log": math.log, "log10": math.log10, "log2": math.log2, "sqrt": math.sqrt, "abs": abs,
            "floor": math.floor, "ceil": math.ceil, "min": min, "max": max, "pow": pow, "radians": math.radians,
            "degrees": math.degrees, "factorial": math.factorial, "erf": math.erf}

def _ca_compile(expression):
    # Turn text such as 'x**2 + sin(x)' into a safe one-variable function.
    import ast
    import math
    import operator
    if not isinstance(expression, str) or not expression.strip():
        raise ValueError("expression must be non-empty text, e.g. \"x**2 + 1\".")
    try:
        tree = ast.parse(expression.strip().replace("^", "**"), mode="eval")
    except SyntaxError as exc:
        raise ValueError("Invalid expression: " + expression) from exc
    binary = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
              ast.Mod: operator.mod, ast.FloorDiv: operator.floordiv, ast.Pow: operator.pow}
    unary = {ast.USub: operator.neg, ast.UAdd: operator.pos}
    named_values = {"pi": math.pi, "e": math.e, "tau": math.tau}
    functions = _ca_functions()

    def evaluate(node, x):
        if isinstance(node, ast.Expression):
            return evaluate(node.body, x)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return node.value
        if isinstance(node, ast.Name):
            if node.id == "x":
                return x
            if node.id in named_values:
                return named_values[node.id]
            raise ValueError("Unknown name in expression: " + node.id)
        if isinstance(node, ast.BinOp) and type(node.op) in binary:
            left, right = evaluate(node.left, x), evaluate(node.right, x)
            if isinstance(node.op, ast.Pow) and abs(right) > 10000:
                raise ValueError("Exponent too large.")
            return binary[type(node.op)](left, right)
        if isinstance(node, ast.UnaryOp) and type(node.op) in unary:
            return unary[type(node.op)](evaluate(node.operand, x))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in functions and not node.keywords:
            return functions[node.func.id](*[evaluate(arg, x) for arg in node.args])
        raise ValueError("Unsupported syntax in expression: " + expression)

    return lambda x: evaluate(tree, x)

def _ca_evaluate(expression, x):
    """Evaluate an expression in x at a value."""
    return _ca_compile(expression)(x)

def _ca_table(expression, start, stop, count):
    """[x, f(x)] pairs at `count` evenly spaced points."""
    f = _ca_compile(expression)
    if int(count) != count or count < 2:
        raise ValueError("count must be an integer of at least 2.")
    step = (stop - start) / (count - 1)
    return [[start + step * i, f(start + step * i)] for i in range(int(count))]

def _ca_derivative_at(expression, x, step=1e-3):
    """Numeric derivative at a point (five-point formula)."""
    f = _ca_compile(expression)
    h = step
    return (-f(x + 2 * h) + 8 * f(x + h) - 8 * f(x - h) + f(x - 2 * h)) / (12 * h)

def _ca_second_derivative_at(expression, x, step=1e-2):
    """Numeric second derivative at a point."""
    f = _ca_compile(expression)
    h = step
    return (-f(x + 2 * h) + 16 * f(x + h) - 30 * f(x) + 16 * f(x - h) - f(x - 2 * h)) / (12 * h * h)

def _ca_integrate(expression, start, stop, intervals=1000):
    """Definite integral by Simpson's rule."""
    f = _ca_compile(expression)
    n = int(intervals)
    if n < 2:
        raise ValueError("intervals must be at least 2.")
    if n % 2:
        n += 1
    h = (stop - start) / n
    total = f(start) + f(stop)
    for i in range(1, n):
        total += (4 if i % 2 else 2) * f(start + i * h)
    return total * h / 3

def _ca_find_root(expression, low, high, tolerance=1e-12):
    """A root between low and high found by bisection (needs a sign change)."""
    f = _ca_compile(expression)
    flow, fhigh = f(low), f(high)
    if flow == 0:
        return low
    if fhigh == 0:
        return high
    if flow * fhigh > 0:
        raise ValueError("f(low) and f(high) must have opposite signs.")
    for _ in range(500):
        mid = (low + high) / 2
        fmid = f(mid)
        if fmid == 0 or (high - low) / 2 < tolerance:
            return mid
        if flow * fmid < 0:
            high = mid
        else:
            low, flow = mid, fmid
    return (low + high) / 2

def _ca_newton_root(expression, guess, tolerance=1e-12, max_steps=100):
    """A root found by Newton's method from a starting guess."""
    f = _ca_compile(expression)
    x = float(guess)
    for _ in range(int(max_steps)):
        fx = f(x)
        slope = (-f(x + 2e-6) + 8 * f(x + 1e-6) - 8 * f(x - 1e-6) + f(x - 2e-6)) / 12e-6
        if slope == 0:
            raise ValueError("Zero slope; try another guess.")
        step = fx / slope
        x -= step
        if abs(step) < tolerance:
            return x
    raise ValueError("Newton's method did not converge.")

def _ca_minimize(expression, low, high, tolerance=1e-9):
    """x in [low, high] that minimises the expression (golden-section search)."""
    f = _ca_compile(expression)
    ratio = (5 ** 0.5 - 1) / 2
    a, b = float(low), float(high)
    c, d = b - ratio * (b - a), a + ratio * (b - a)
    while abs(b - a) > tolerance:
        if f(c) < f(d):
            b = d
        else:
            a = c
        c, d = b - ratio * (b - a), a + ratio * (b - a)
    return (a + b) / 2

def _ca_poly_eval(coefficients, x):
    """Evaluate a polynomial; coefficients run from the highest power down."""
    result = 0
    for c in coefficients:
        result = result * x + c
    return result

def _ca_poly_derivative(coefficients):
    """Derivative of a polynomial (highest power first)."""
    n = len(coefficients) - 1
    return [c * (n - i) for i, c in enumerate(coefficients[:-1])] or [0]

def _ca_poly_integral(coefficients, constant=0):
    """Antiderivative of a polynomial (highest power first)."""
    n = len(coefficients)
    return [c / (n - i) for i, c in enumerate(coefficients)] + [constant]

def _ca_poly_add(first_poly, second_poly):
    """Sum of two polynomials."""
    size = max(len(first_poly), len(second_poly))
    a = [0] * (size - len(first_poly)) + list(first_poly)
    b = [0] * (size - len(second_poly)) + list(second_poly)
    return [x + y for x, y in zip(a, b)]

def _ca_poly_multiply(first_poly, second_poly):
    """Product of two polynomials."""
    result = [0] * (len(first_poly) + len(second_poly) - 1)
    for i, a in enumerate(first_poly):
        for j, b in enumerate(second_poly):
            result[i + j] += a * b
    return result

def _ca_quadratic_roots(a, b, c):
    """Roots of a x^2 + b x + c (complex numbers when there are no real roots)."""
    import cmath
    import math
    if a == 0:
        raise ValueError("a must not be zero.")
    disc = b * b - 4 * a * c
    if disc >= 0:
        root = math.sqrt(disc)
        return sorted([(-b - root) / (2 * a), (-b + root) / (2 * a)])
    root = cmath.sqrt(disc)
    return [(-b - root) / (2 * a), (-b + root) / (2 * a)]

def _ca_poly_roots(coefficients):
    """All roots of a polynomial (real roots as numbers, others complex)."""
    coeffs = list(coefficients)
    while coeffs and coeffs[0] == 0:
        coeffs.pop(0)
    if len(coeffs) < 2:
        raise ValueError("Need a polynomial of degree 1 or higher.")
    n = len(coeffs) - 1
    lead = coeffs[0]
    monic = [c / lead for c in coeffs]
    roots = [(0.4 + 0.9j) ** k for k in range(n)]
    for _ in range(1000):
        biggest = 0.0
        for i in range(n):
            value = 0
            for c in monic:
                value = value * roots[i] + c
            denominator = 1
            for j in range(n):
                if i != j:
                    denominator *= roots[i] - roots[j]
            change = value / denominator
            roots[i] -= change
            biggest = max(biggest, abs(change))
        if biggest < 1e-14:
            break
    cleaned = []
    for r in roots:
        cleaned.append(r.real if abs(r.imag) < 1e-7 else r)
    return sorted(cleaned, key=lambda r: (r.real if isinstance(r, complex) else r, r.imag if isinstance(r, complex) else 0))
]]]

public func evaluate{expression, x}
    return _ca_evaluate(expression, x)
endfunc

public func table{expression, start, stop, count}
    return _ca_table(expression, start, stop, count)
endfunc

public func derivative_at{expression, x, step=0.001}
    return _ca_derivative_at(expression, x, step)
endfunc

public func second_derivative_at{expression, x, step=0.01}
    return _ca_second_derivative_at(expression, x, step)
endfunc

public func integrate{expression, start, stop, intervals=1000}
    return _ca_integrate(expression, start, stop, intervals)
endfunc

public func find_root{expression, low, high, tolerance=1e-12}
    return _ca_find_root(expression, low, high, tolerance)
endfunc

public func newton_root{expression, guess, tolerance=1e-12, max_steps=100}
    return _ca_newton_root(expression, guess, tolerance, max_steps)
endfunc

public func minimize{expression, low, high, tolerance=1e-09}
    return _ca_minimize(expression, low, high, tolerance)
endfunc

public func poly_eval{coefficients, x}
    return _ca_poly_eval(coefficients, x)
endfunc

public func poly_derivative{coefficients}
    return _ca_poly_derivative(coefficients)
endfunc

public func poly_integral{coefficients, constant=0}
    return _ca_poly_integral(coefficients, constant)
endfunc

public func poly_add{first_poly, second_poly}
    return _ca_poly_add(first_poly, second_poly)
endfunc

public func poly_multiply{first_poly, second_poly}
    return _ca_poly_multiply(first_poly, second_poly)
endfunc

public func quadratic_roots{a, b, c}
    return _ca_quadratic_roots(a, b, c)
endfunc

public func poly_roots{coefficients}
    return _ca_poly_roots(coefficients)
endfunc
