// math::linalg — Vectors and matrices as plain lists, e.g. [1, 2, 3] and [[1, 2], [3, 4]]. (ChemQL standard library)

[[[
def _la_vector(v, name="vector"):
    if not isinstance(v, (list, tuple)) or not v:
        raise ValueError(name + " must be a non-empty list of numbers.")
    return list(v)

def _la_matrix(m, name="matrix"):
    if not isinstance(m, (list, tuple)) or not m or not all(isinstance(r, (list, tuple)) and r for r in m):
        raise ValueError(name + " must be a non-empty list of rows.")
    width = len(m[0])
    if any(len(r) != width for r in m):
        raise ValueError(name + " rows must all have the same length.")
    return [list(r) for r in m]

def _la_square(m):
    m = _la_matrix(m)
    if len(m) != len(m[0]):
        raise ValueError("matrix must be square.")
    return m

def _la_dot(a, b):
    """Dot product of two vectors."""
    a, b = _la_vector(a), _la_vector(b)
    if len(a) != len(b):
        raise ValueError("vectors must have the same length.")
    return sum(x * y for x, y in zip(a, b))

def _la_cross(a, b):
    """Cross product of two 3-D vectors."""
    a, b = _la_vector(a), _la_vector(b)
    if len(a) != 3 or len(b) != 3:
        raise ValueError("cross product needs two 3-D vectors.")
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]

def _la_norm(v):
    """Euclidean length of a vector."""
    import math
    return math.sqrt(sum(x * x for x in _la_vector(v)))

def _la_vector_add(a, b):
    """Element-wise sum of two vectors."""
    a, b = _la_vector(a), _la_vector(b)
    if len(a) != len(b):
        raise ValueError("vectors must have the same length.")
    return [x + y for x, y in zip(a, b)]

def _la_vector_subtract(a, b):
    """Element-wise difference a - b."""
    a, b = _la_vector(a), _la_vector(b)
    if len(a) != len(b):
        raise ValueError("vectors must have the same length.")
    return [x - y for x, y in zip(a, b)]

def _la_vector_scale(v, factor):
    """Multiply every element of a vector by a number."""
    return [x * factor for x in _la_vector(v)]

def _la_unit_vector(v):
    """Scale a vector to length 1."""
    length = _la_norm(v)
    if length == 0:
        raise ValueError("cannot normalise the zero vector.")
    return [x / length for x in v]

def _la_angle_between(a, b):
    """Angle between two vectors in radians."""
    import math
    cosine = _la_dot(a, b) / (_la_norm(a) * _la_norm(b))
    return math.acos(max(-1.0, min(1.0, cosine)))

def _la_distance(a, b):
    """Euclidean distance between two points."""
    return _la_norm(_la_vector_subtract(a, b))

def _la_identity(n):
    """The n x n identity matrix."""
    if int(n) != n or n < 1:
        raise ValueError("n must be a positive integer.")
    return [[1 if i == j else 0 for j in range(int(n))] for i in range(int(n))]

def _la_transpose(m):
    """Swap the rows and columns of a matrix."""
    m = _la_matrix(m)
    return [list(col) for col in zip(*m)]

def _la_matrix_add(a, b):
    """Element-wise sum of two matrices."""
    a, b = _la_matrix(a, "a"), _la_matrix(b, "b")
    if len(a) != len(b) or len(a[0]) != len(b[0]):
        raise ValueError("matrices must have the same shape.")
    return [[x + y for x, y in zip(ra, rb)] for ra, rb in zip(a, b)]

def _la_matrix_scale(m, factor):
    """Multiply every element of a matrix by a number."""
    return [[x * factor for x in row] for row in _la_matrix(m)]

def _la_matrix_multiply(a, b):
    """Matrix product a x b."""
    a, b = _la_matrix(a, "a"), _la_matrix(b, "b")
    if len(a[0]) != len(b):
        raise ValueError("columns of a must equal rows of b.")
    cols = list(zip(*b))
    return [[sum(x * y for x, y in zip(row, col)) for col in cols] for row in a]

def _la_trace(m):
    """Sum of the diagonal of a square matrix."""
    m = _la_square(m)
    return sum(m[i][i] for i in range(len(m)))

def _la_determinant(m):
    """Determinant of a square matrix."""
    m = [[float(x) for x in row] for row in _la_square(m)]
    n = len(m)
    det = 1.0
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(m[r][col]))
        if abs(m[pivot][col]) < 1e-14:
            return 0.0
        if pivot != col:
            m[col], m[pivot] = m[pivot], m[col]
            det = -det
        det *= m[col][col]
        for r in range(col + 1, n):
            factor = m[r][col] / m[col][col]
            for c in range(col, n):
                m[r][c] -= factor * m[col][c]
    return det

def _la_solve_augmented(a, b_columns):
    n = len(a)
    aug = [[float(x) for x in a[i]] + [float(x) for x in b_columns[i]] for i in range(n)]
    width = len(aug[0])
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(aug[r][col]))
        if abs(aug[pivot][col]) < 1e-12:
            raise ValueError("matrix is singular.")
        aug[col], aug[pivot] = aug[pivot], aug[col]
        scale = aug[col][col]
        aug[col] = [x / scale for x in aug[col]]
        for r in range(n):
            if r != col:
                factor = aug[r][col]
                if factor:
                    aug[r] = [x - factor * y for x, y in zip(aug[r], aug[col])]
    return [row[n:width] for row in aug]

def _la_inverse(m):
    """Inverse of a square matrix."""
    m = _la_square(m)
    return _la_solve_augmented(m, _la_identity(len(m)))

def _la_solve(a, b):
    """Solve the linear system a x = b for x."""
    a = _la_square(a)
    b = _la_vector(b, "b")
    if len(b) != len(a):
        raise ValueError("b must have one entry per row of a.")
    return [row[0] for row in _la_solve_augmented(a, [[x] for x in b])]
]]]

public func dot{a, b}
    return _la_dot(a, b)
endfunc

public func cross{a, b}
    return _la_cross(a, b)
endfunc

public func norm{v}
    return _la_norm(v)
endfunc

public func vector_add{a, b}
    return _la_vector_add(a, b)
endfunc

public func vector_subtract{a, b}
    return _la_vector_subtract(a, b)
endfunc

public func vector_scale{v, factor}
    return _la_vector_scale(v, factor)
endfunc

public func unit_vector{v}
    return _la_unit_vector(v)
endfunc

public func angle_between{a, b}
    return _la_angle_between(a, b)
endfunc

public func distance{a, b}
    return _la_distance(a, b)
endfunc

public func identity{n}
    return _la_identity(n)
endfunc

public func transpose{m}
    return _la_transpose(m)
endfunc

public func matrix_add{a, b}
    return _la_matrix_add(a, b)
endfunc

public func matrix_scale{m, factor}
    return _la_matrix_scale(m, factor)
endfunc

public func matrix_multiply{a, b}
    return _la_matrix_multiply(a, b)
endfunc

public func trace{m}
    return _la_trace(m)
endfunc

public func determinant{m}
    return _la_determinant(m)
endfunc

public func inverse{m}
    return _la_inverse(m)
endfunc

public func solve{a, b}
    return _la_solve(a, b)
endfunc
