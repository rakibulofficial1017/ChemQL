// ml — Small machine-learning toolkit in plain Python: k-means, k-NN, linear
// and logistic regression, PCA, metrics. (ChemQL standard library)

[[[
import math
import random

def _ml_matrix(X, name="X"):
    X = [list(row) for row in X]
    if not X:
        raise ValueError(f"{name} must not be empty.")
    width = len(X[0])
    for row in X:
        if len(row) != width:
            raise ValueError(f"Every row of {name} must have the same length.")
    return X

def _ml_vector(y, name="y"):
    y = list(y)
    if not y:
        raise ValueError(f"{name} must not be empty.")
    return y

def _ml_require_same_length(X, y):
    if len(X) != len(y):
        raise ValueError("X and y must have the same number of rows.")

def _ml_solve_linear_system(matrix, rhs):
    n = len(matrix)
    A = [row[:] + [rhs[i]] for i, row in enumerate(matrix)]
    for col in range(n):
        pivot_row = max(range(col, n), key=lambda r: abs(A[r][col]))
        if abs(A[pivot_row][col]) < 1e-12:
            raise ValueError("The system is singular (try `ridge` or fewer columns).")
        A[col], A[pivot_row] = A[pivot_row], A[col]
        pivot = A[col][col]
        A[col] = [v / pivot for v in A[col]]
        for row in range(n):
            if row != col:
                factor = A[row][col]
                A[row] = [a - factor * b for a, b in zip(A[row], A[col])]
    return [A[row][n] for row in range(n)]

def _ml_standardize_columns(X):
    X = _ml_matrix(X)
    n_rows, n_cols = len(X), len(X[0])
    means = [sum(row[c] for row in X) / n_rows for c in range(n_cols)]
    stds = []
    for c in range(n_cols):
        variance = sum((row[c] - means[c]) ** 2 for row in X) / n_rows
        stds.append(math.sqrt(variance) or 1.0)
    new_rows = [[(row[c] - means[c]) / stds[c] for c in range(n_cols)] for row in X]
    return {"rows": new_rows, "means": means, "stds": stds}

def _ml_train_test_split(X, y, test_fraction=0.25, seed=None):
    X = _ml_matrix(X)
    y = _ml_vector(y)
    _ml_require_same_length(X, y)
    if not (0 < test_fraction < 1):
        raise ValueError("test_fraction must be between 0 and 1.")
    indices = list(range(len(X)))
    rng = random.Random(seed)
    rng.shuffle(indices)
    n_test = max(1, round(len(X) * test_fraction))
    test_idx, train_idx = indices[:n_test], indices[n_test:]
    return {
        "X_train": [X[i] for i in train_idx], "y_train": [y[i] for i in train_idx],
        "X_test": [X[i] for i in test_idx], "y_test": [y[i] for i in test_idx],
    }

def _ml_linear_regression_multi(X, y, ridge=0.0):
    X = _ml_matrix(X)
    y = _ml_vector(y)
    _ml_require_same_length(X, y)
    n_rows, n_cols = len(X), len(X[0])
    # Add intercept column.
    design = [[1.0] + list(row) for row in X]
    width = n_cols + 1
    AtA = [[sum(design[i][a] * design[i][b] for i in range(n_rows)) for b in range(width)]
           for a in range(width)]
    for i in range(1, width):  # do not regularize the intercept
        AtA[i][i] += ridge
    Aty = [sum(design[i][a] * y[i] for i in range(n_rows)) for a in range(width)]
    solved = _ml_solve_linear_system(AtA, Aty)
    intercept, coefficients = solved[0], solved[1:]
    predicted = [intercept + sum(c * v for c, v in zip(coefficients, row)) for row in X]
    mean_y = sum(y) / len(y)
    ss_tot = sum((v - mean_y) ** 2 for v in y)
    ss_res = sum((v - p) ** 2 for v, p in zip(y, predicted))
    r_squared = 1 - ss_res / ss_tot if ss_tot else (1.0 if ss_res == 0 else 0.0)
    return {"coefficients": coefficients, "intercept": intercept, "r_squared": r_squared}

def _ml_linear_predict(coefficients, intercept, X):
    X = _ml_matrix(X)
    return [intercept + sum(c * v for c, v in zip(coefficients, row)) for row in X]

def _ml_distance(a, b):
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))

def _ml_kmeans(points, k, seed=None, iterations=100):
    points = _ml_matrix(points, "points")
    k = int(k)
    if not (1 <= k <= len(points)):
        raise ValueError("k must be between 1 and the number of points.")
    rng = random.Random(seed)
    # k-means++ initialisation
    centroids = [list(rng.choice(points))]
    while len(centroids) < k:
        distances = [min(_ml_distance(p, c) ** 2 for c in centroids) for p in points]
        total = sum(distances)
        if total == 0:
            centroids.append(list(rng.choice(points)))
            continue
        target = rng.random() * total
        cumulative = 0.0
        for p, d in zip(points, distances):
            cumulative += d
            if cumulative >= target:
                centroids.append(list(p))
                break
        else:
            centroids.append(list(points[-1]))
    labels = [0] * len(points)
    used_iterations = 0
    for used_iterations in range(1, int(iterations) + 1):
        new_labels = [min(range(k), key=lambda c: _ml_distance(p, centroids[c])) for p in points]
        if new_labels == labels and used_iterations > 1:
            break
        labels = new_labels
        for c in range(k):
            members = [p for p, label in zip(points, labels) if label == c]
            if members:
                width = len(members[0])
                centroids[c] = [sum(m[d] for m in members) / len(members) for d in range(width)]
    inertia = sum(_ml_distance(p, centroids[label]) ** 2 for p, label in zip(points, labels))
    return {"centroids": centroids, "labels": labels, "inertia": inertia, "iterations": used_iterations}

def _ml_knn_classify(train_points, train_labels, query, k=3):
    train_points = _ml_matrix(train_points, "train_points")
    train_labels = _ml_vector(train_labels, "train_labels")
    _ml_require_same_length(train_points, train_labels)
    k = min(int(k), len(train_points))
    ranked = sorted(range(len(train_points)), key=lambda i: _ml_distance(train_points[i], query))
    top = [train_labels[i] for i in ranked[:k]]
    counts = {}
    for label in top:
        key = label
        counts[key] = counts.get(key, 0) + 1
    best = max(counts.items(), key=lambda kv: kv[1])
    return best[0]

def _ml_knn_regress(train_points, train_values, query, k=3):
    train_points = _ml_matrix(train_points, "train_points")
    train_values = _ml_vector(train_values, "train_values")
    _ml_require_same_length(train_points, train_values)
    k = min(int(k), len(train_points))
    ranked = sorted(range(len(train_points)), key=lambda i: _ml_distance(train_points[i], query))
    top = [train_values[i] for i in ranked[:k]]
    return sum(top) / len(top)

def _ml_sigmoid(z):
    if z >= 0:
        return 1 / (1 + math.exp(-z))
    e = math.exp(z)
    return e / (1 + e)

def _ml_logistic_fit(X, y, rate=0.1, iterations=1000, l2=0.0):
    X = _ml_matrix(X)
    y = _ml_vector(y)
    _ml_require_same_length(X, y)
    for label in y:
        if label not in (0, 1):
            raise ValueError("y must hold only 0 or 1.")
    n_rows, n_cols = len(X), len(X[0])
    weights = [0.0] * n_cols
    bias = 0.0
    for _ in range(int(iterations)):
        grad_w = [0.0] * n_cols
        grad_b = 0.0
        for row, label in zip(X, y):
            z = bias + sum(w * v for w, v in zip(weights, row))
            error = _ml_sigmoid(z) - label
            for j in range(n_cols):
                grad_w[j] += error * row[j]
            grad_b += error
        weights = [w - rate * (grad_w[j] / n_rows + l2 * w) for j, w in enumerate(weights)]
        bias -= rate * (grad_b / n_rows)
    return {"weights": weights, "bias": bias}

def _ml_logistic_probability(weights, bias, X):
    X = _ml_matrix(X)
    return [_ml_sigmoid(bias + sum(w * v for w, v in zip(weights, row))) for row in X]

def _ml_logistic_predict(weights, bias, X, threshold=0.5):
    probabilities = _ml_logistic_probability(weights, bias, X)
    return [1 if p >= threshold else 0 for p in probabilities]

def _ml_matmul_transpose(A):
    """A^T as a list of columns-as-rows."""
    return [list(col) for col in zip(*A)]

def _ml_symmetric_eigen(matrix, iterations=500):
    """Eigenvalues/eigenvectors of a small symmetric matrix via the Jacobi
    eigenvalue algorithm (robust and simple; fine for PCA-sized matrices)."""
    n = len(matrix)
    A = [row[:] for row in matrix]
    V = [[1.0 if i == j else 0.0 for j in range(n)] for i in range(n)]
    for _ in range(iterations):
        # find largest off-diagonal element
        p, q, largest = 0, 1, 0.0
        for i in range(n):
            for j in range(i + 1, n):
                if abs(A[i][j]) > largest:
                    largest = abs(A[i][j])
                    p, q = i, j
        if largest < 1e-12:
            break
        if A[p][p] == A[q][q]:
            theta = math.pi / 4 if A[p][q] > 0 else -math.pi / 4
        else:
            theta = 0.5 * math.atan2(2 * A[p][q], A[p][p] - A[q][q])
        c, s = math.cos(theta), math.sin(theta)
        for i in range(n):
            aip, aiq = A[i][p], A[i][q]
            A[i][p] = c * aip + s * aiq
            A[i][q] = -s * aip + c * aiq
        for i in range(n):
            api, aqi = A[p][i], A[q][i]
            A[p][i] = c * api + s * aqi
            A[q][i] = -s * api + c * aqi
        for i in range(n):
            vip, viq = V[i][p], V[i][q]
            V[i][p] = c * vip + s * viq
            V[i][q] = -s * vip + c * viq
    eigenvalues = [A[i][i] for i in range(n)]
    eigenvectors = [[V[i][j] for i in range(n)] for j in range(n)]  # rows = eigenvectors
    order = sorted(range(n), key=lambda i: -eigenvalues[i])
    return [eigenvalues[i] for i in order], [eigenvectors[i] for i in order]

def _ml_pca(X, components=None):
    X = _ml_matrix(X)
    n_rows, n_cols = len(X), len(X[0])
    components = n_cols if components is None else int(components)
    if not (1 <= components <= n_cols):
        raise ValueError("components must be between 1 and the number of columns.")
    means = [sum(row[c] for row in X) / n_rows for c in range(n_cols)]
    centered = [[row[c] - means[c] for c in range(n_cols)] for row in X]
    covariance = [[sum(centered[i][a] * centered[i][b] for i in range(n_rows)) / (n_rows - 1 if n_rows > 1 else 1)
                   for b in range(n_cols)] for a in range(n_cols)]
    eigenvalues, eigenvectors = _ml_symmetric_eigen(covariance)
    total_variance = sum(eigenvalues) or 1.0
    kept_values = eigenvalues[:components]
    kept_vectors = eigenvectors[:components]
    projected = [[sum(row[c] * kept_vectors[k][c] for c in range(n_cols)) for k in range(components)]
                 for row in centered]
    return {
        "components": kept_vectors,
        "explained_variance": kept_values,
        "explained_variance_ratio": [v / total_variance for v in kept_values],
        "means": means,
        "projected": projected,
    }

def _ml_confusion_matrix(actual, predicted):
    actual, predicted = list(actual), list(predicted)
    if len(actual) != len(predicted):
        raise ValueError("actual and predicted must have the same length.")
    labels = sorted(set(actual) | set(predicted), key=str)
    index = {label: i for i, label in enumerate(labels)}
    matrix = [[0] * len(labels) for _ in labels]
    for a, p in zip(actual, predicted):
        matrix[index[a]][index[p]] += 1
    return {"labels": labels, "matrix": matrix}

def _ml_accuracy(actual, predicted):
    actual, predicted = list(actual), list(predicted)
    if len(actual) != len(predicted) or not actual:
        raise ValueError("actual and predicted must be the same non-empty length.")
    correct = sum(1 for a, p in zip(actual, predicted) if a == p)
    return correct / len(actual)

def _ml_precision_recall_f1(actual, predicted, positive_label=1):
    actual, predicted = list(actual), list(predicted)
    if len(actual) != len(predicted):
        raise ValueError("actual and predicted must have the same length.")
    tp = sum(1 for a, p in zip(actual, predicted) if a == positive_label and p == positive_label)
    fp = sum(1 for a, p in zip(actual, predicted) if a != positive_label and p == positive_label)
    fn = sum(1 for a, p in zip(actual, predicted) if a == positive_label and p != positive_label)
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    return {"precision": precision, "recall": recall, "f1": f1}

def _ml_r2_score(actual, predicted):
    actual, predicted = list(actual), list(predicted)
    if len(actual) != len(predicted) or not actual:
        raise ValueError("actual and predicted must be the same non-empty length.")
    mean_a = sum(actual) / len(actual)
    ss_tot = sum((a - mean_a) ** 2 for a in actual)
    ss_res = sum((a - p) ** 2 for a, p in zip(actual, predicted))
    return 1 - ss_res / ss_tot if ss_tot else (1.0 if ss_res == 0 else 0.0)

def _ml_mean_squared_error(actual, predicted):
    actual, predicted = list(actual), list(predicted)
    if len(actual) != len(predicted) or not actual:
        raise ValueError("actual and predicted must be the same non-empty length.")
    return sum((a - p) ** 2 for a, p in zip(actual, predicted)) / len(actual)

def _ml_mean_absolute_error(actual, predicted):
    actual, predicted = list(actual), list(predicted)
    if len(actual) != len(predicted) or not actual:
        raise ValueError("actual and predicted must be the same non-empty length.")
    return sum(abs(a - p) for a, p in zip(actual, predicted)) / len(actual)
]]]

public func standardize_columns{X}
    return _ml_standardize_columns(X)
endfunc

public func train_test_split{X, y, test_fraction=0.25, seed?}
    return _ml_train_test_split(X, y, test_fraction, seed)
endfunc

public func linear_regression_multi{X, y, ridge=0.0}
    return _ml_linear_regression_multi(X, y, ridge)
endfunc

public func linear_predict{coefficients, intercept, X}
    return _ml_linear_predict(coefficients, intercept, X)
endfunc

public func kmeans{points, k, seed?, iterations=100}
    return _ml_kmeans(points, k, seed, iterations)
endfunc

public func knn_classify{train_points, train_labels, query, k=3}
    return _ml_knn_classify(train_points, train_labels, query, k)
endfunc

public func knn_regress{train_points, train_values, query, k=3}
    return _ml_knn_regress(train_points, train_values, query, k)
endfunc

public func logistic_fit{X, y, rate=0.1, iterations=1000, l2=0.0}
    return _ml_logistic_fit(X, y, rate, iterations, l2)
endfunc

public func logistic_probability{weights, bias, X}
    return _ml_logistic_probability(weights, bias, X)
endfunc

public func logistic_predict{weights, bias, X, threshold=0.5}
    return _ml_logistic_predict(weights, bias, X, threshold)
endfunc

public func pca{X, components?}
    return _ml_pca(X, components)
endfunc

public func confusion_matrix{actual, predicted}
    return _ml_confusion_matrix(actual, predicted)
endfunc

public func accuracy{actual, predicted}
    return _ml_accuracy(actual, predicted)
endfunc

public func precision_recall_f1{actual, predicted, positive_label=1}
    return _ml_precision_recall_f1(actual, predicted, positive_label)
endfunc

public func r2_score{actual, predicted}
    return _ml_r2_score(actual, predicted)
endfunc

public func mean_squared_error{actual, predicted}
    return _ml_mean_squared_error(actual, predicted)
endfunc

public func mean_absolute_error{actual, predicted}
    return _ml_mean_absolute_error(actual, predicted)
endfunc
