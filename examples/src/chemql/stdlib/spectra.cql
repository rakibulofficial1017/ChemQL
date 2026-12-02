// spectra — Signal and spectrum processing: FFT, smoothing, peak finding,
// integration, baselines. (ChemQL standard library)

[[[
import cmath
import math

def _sp_list(values, name="values"):
    values = list(values)
    if not values:
        raise ValueError(f"{name} must not be empty.")
    return values

def _sp_dft(values):
    """Direct discrete Fourier transform (correctness over speed; pure Python)."""
    values = _sp_list(values)
    n = len(values)
    result = []
    for k in range(n):
        total = 0j
        for t, v in enumerate(values):
            angle = -2j * math.pi * k * t / n
            total += v * cmath.exp(angle)
        result.append(total)
    return result

def _sp_idft(spectrum):
    spectrum = _sp_list(spectrum, "spectrum")
    n = len(spectrum)
    result = []
    for t in range(n):
        total = 0j
        for k, v in enumerate(spectrum):
            angle = 2j * math.pi * k * t / n
            total += v * cmath.exp(angle)
        result.append(total / n)
    return result

def _sp_fft_magnitudes(values):
    values = _sp_list(values)
    n = len(values)
    spectrum = _sp_dft(values)
    half = n // 2 + 1
    magnitudes = []
    for k in range(half):
        scale = 1.0 / n if k == 0 or (n % 2 == 0 and k == n // 2) else 2.0 / n
        magnitudes.append(abs(spectrum[k]) * scale)
    return magnitudes

def _sp_frequencies(count, sample_rate):
    count = int(count)
    half = count // 2 + 1
    return [k * sample_rate / count for k in range(half)]

def _sp_dominant_frequency(values, sample_rate):
    magnitudes = _sp_fft_magnitudes(values)
    if len(magnitudes) < 2:
        raise ValueError("Need at least 2 samples.")
    best_index = max(range(1, len(magnitudes)), key=lambda i: magnitudes[i])
    freqs = _sp_frequencies(len(list(values)), sample_rate)
    return freqs[best_index]

def _sp_power_spectrum(values):
    return [m * m for m in _sp_fft_magnitudes(values)]

def _sp_smooth_moving(values, window):
    values = _sp_list(values)
    window = int(window)
    if window < 1:
        raise ValueError("window must be at least 1.")
    n = len(values)
    half = window // 2
    result = []
    for i in range(n):
        lo = max(0, i - half)
        hi = min(n, i + half + 1)
        result.append(sum(values[lo:hi]) / (hi - lo))
    return result

def _sp_solve_linear_system(matrix, rhs):
    n = len(matrix)
    A = [row[:] + [rhs[i]] for i, row in enumerate(matrix)]
    for col in range(n):
        pivot_row = max(range(col, n), key=lambda r: abs(A[r][col]))
        if abs(A[pivot_row][col]) < 1e-14:
            raise ValueError("Singular system (try a smaller order or window).")
        A[col], A[pivot_row] = A[pivot_row], A[col]
        pivot = A[col][col]
        A[col] = [v / pivot for v in A[col]]
        for row in range(n):
            if row != col:
                factor = A[row][col]
                A[row] = [a - factor * b for a, b in zip(A[row], A[col])]
    return [A[row][n] for row in range(n)]

def _sp_savgol_fit_center(window_values, order):
    """Fit a polynomial of `order` to evenly spaced points centred at 0 and
    return the fitted value at the centre (index 0 of a symmetric offset)."""
    half = (len(window_values) - 1) // 2
    xs = list(range(-half, half + 1))
    n_terms = order + 1
    powers = list(range(order, -1, -1))
    rows = [[x ** p for p in powers] for x in xs]
    AtA = [[sum(rows[i][a] * rows[i][b] for i in range(len(xs))) for b in range(n_terms)]
           for a in range(n_terms)]
    Aty = [sum(rows[i][a] * window_values[i] for i in range(len(xs))) for a in range(n_terms)]
    coefficients = _sp_solve_linear_system(AtA, Aty)
    # Evaluate the fitted polynomial at x = 0: this is just the constant term.
    result = 0
    for c in coefficients:
        result = result * 0 + c
    return coefficients[-1]

def _sp_smooth_savgol(values, window, order):
    values = _sp_list(values)
    window = int(window)
    order = int(order)
    if window < 1 or window % 2 == 0:
        raise ValueError("window must be a positive odd number.")
    if order < 0 or order >= window:
        raise ValueError("order must be 0 or more and less than window.")
    n = len(values)
    half = window // 2
    result = []
    for i in range(n):
        lo = max(0, i - half)
        hi = min(n, i + half + 1)
        segment = values[lo:hi]
        if len(segment) < order + 1:
            result.append(values[i])
            continue
        result.append(_sp_savgol_fit_center(segment, min(order, len(segment) - 1)))
    return result

def _sp_find_peaks(values, min_height=None, min_distance=1):
    values = _sp_list(values)
    min_distance = int(min_distance)
    candidates = []
    for i in range(1, len(values) - 1):
        if values[i] > values[i - 1] and values[i] > values[i + 1]:
            if min_height is None or values[i] >= min_height:
                candidates.append(i)
    if min_distance <= 1 or len(candidates) < 2:
        return candidates
    candidates.sort(key=lambda i: -values[i])
    kept = []
    for i in candidates:
        if all(abs(i - j) >= min_distance for j in kept):
            kept.append(i)
    return sorted(kept)

def _sp_trapezoid(xs, ys):
    xs, ys = list(xs), list(ys)
    if len(xs) != len(ys) or len(xs) < 2:
        raise ValueError("xs and ys must have the same length (at least 2).")
    total = 0.0
    for i in range(len(xs) - 1):
        total += (xs[i + 1] - xs[i]) * (ys[i] + ys[i + 1]) / 2
    return total

def _sp_cumulative_trapezoid(xs, ys):
    xs, ys = list(xs), list(ys)
    if len(xs) != len(ys) or len(xs) < 2:
        raise ValueError("xs and ys must have the same length (at least 2).")
    result = [0.0]
    for i in range(len(xs) - 1):
        result.append(result[-1] + (xs[i + 1] - xs[i]) * (ys[i] + ys[i + 1]) / 2)
    return result

def _sp_derivative(xs, ys):
    xs, ys = list(xs), list(ys)
    n = len(xs)
    if n != len(ys) or n < 2:
        raise ValueError("xs and ys must have the same length (at least 2).")
    result = [0.0] * n
    result[0] = (ys[1] - ys[0]) / (xs[1] - xs[0])
    result[-1] = (ys[-1] - ys[-2]) / (xs[-1] - xs[-2])
    for i in range(1, n - 1):
        h1 = xs[i] - xs[i - 1]
        h2 = xs[i + 1] - xs[i]
        result[i] = (-h2 / (h1 * (h1 + h2))) * ys[i - 1] + ((h2 - h1) / (h1 * h2)) * ys[i] + (h1 / (h2 * (h1 + h2))) * ys[i + 1]
    return result

def _sp_baseline_linear(xs, ys):
    xs, ys = list(xs), list(ys)
    if len(xs) != len(ys) or len(xs) < 2:
        raise ValueError("xs and ys must have the same length (at least 2).")
    x0, y0, x1, y1 = xs[0], ys[0], xs[-1], ys[-1]
    span = x1 - x0
    if span == 0:
        raise ValueError("xs must not all be the same value.")
    return [y - (y0 + (y1 - y0) * (x - x0) / span) for x, y in zip(xs, ys)]

def _sp_resample(values, count):
    values = _sp_list(values)
    count = int(count)
    if count < 2:
        raise ValueError("count must be at least 2.")
    n = len(values)
    if n == 1:
        return [values[0]] * count
    result = []
    for i in range(count):
        pos = i * (n - 1) / (count - 1)
        lo = int(math.floor(pos))
        hi = min(lo + 1, n - 1)
        t = pos - lo
        result.append(values[lo] + t * (values[hi] - values[lo]))
    return result

def _sp_normalize_peak(values):
    values = _sp_list(values)
    peak = max(abs(v) for v in values)
    if peak == 0:
        raise ValueError("All values are zero; cannot normalize.")
    return [v / peak for v in values]

def _sp_peak_width(xs, ys, peak_index):
    xs, ys = list(xs), list(ys)
    i = int(peak_index)
    if not (0 <= i < len(ys)):
        raise ValueError("peak_index out of range.")
    half_height = ys[i] / 2
    # left crossing
    left = xs[0]
    for j in range(i, 0, -1):
        if ys[j] >= half_height and ys[j - 1] < half_height:
            t = (half_height - ys[j - 1]) / (ys[j] - ys[j - 1])
            left = xs[j - 1] + t * (xs[j] - xs[j - 1])
            break
    right = xs[-1]
    for j in range(i, len(ys) - 1):
        if ys[j] >= half_height and ys[j + 1] < half_height:
            t = (half_height - ys[j]) / (ys[j + 1] - ys[j])
            right = xs[j] + t * (xs[j + 1] - xs[j])
            break
    return right - left

def _sp_peak_area(xs, ys, peak_index, half_width_points):
    xs, ys = list(xs), list(ys)
    i = int(peak_index)
    w = int(half_width_points)
    if not (0 <= i < len(ys)):
        raise ValueError("peak_index out of range.")
    lo = max(0, i - w)
    hi = min(len(xs), i + w + 1)
    return _sp_trapezoid(xs[lo:hi], ys[lo:hi])
]]]

public func fft{values}
    return _sp_dft(values)
endfunc

public func ifft{spectrum}
    return _sp_idft(spectrum)
endfunc

public func fft_magnitudes{values}
    return _sp_fft_magnitudes(values)
endfunc

public func frequencies{count, sample_rate}
    return _sp_frequencies(count, sample_rate)
endfunc

public func dominant_frequency{values, sample_rate}
    return _sp_dominant_frequency(values, sample_rate)
endfunc

public func power_spectrum{values}
    return _sp_power_spectrum(values)
endfunc

public func smooth_moving{values, window}
    return _sp_smooth_moving(values, window)
endfunc

public func smooth_savgol{values, window, order}
    return _sp_smooth_savgol(values, window, order)
endfunc

public func find_peaks{values, min_height?, min_distance=1}
    return _sp_find_peaks(values, min_height, min_distance)
endfunc

public func trapezoid{xs, ys}
    return _sp_trapezoid(xs, ys)
endfunc

public func cumulative_trapezoid{xs, ys}
    return _sp_cumulative_trapezoid(xs, ys)
endfunc

public func derivative{xs, ys}
    return _sp_derivative(xs, ys)
endfunc

public func baseline_linear{xs, ys}
    return _sp_baseline_linear(xs, ys)
endfunc

public func resample{values, count}
    return _sp_resample(values, count)
endfunc

public func normalize_peak{values}
    return _sp_normalize_peak(values)
endfunc

public func peak_width{xs, ys, peak_index}
    return _sp_peak_width(xs, ys, peak_index)
endfunc

public func peak_area{xs, ys, peak_index, half_width_points}
    return _sp_peak_area(xs, ys, peak_index, half_width_points)
endfunc
