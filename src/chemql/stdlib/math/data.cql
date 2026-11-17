// math::data — Data analysis helpers. Functions take a list of numbers, e.g. [1, 2, 3]. (ChemQL standard library)

[[[
def _md_numbers(values, name="values", minimum=1):
    if not isinstance(values, (list, tuple)):
        raise ValueError(name + " must be a list of numbers.")
    if len(values) < minimum:
        raise ValueError(name + " needs at least " + str(minimum) + " value(s).")
    return list(values)

def _md_value_range(values):
    """Largest value minus smallest value."""
    values = _md_numbers(values)
    return max(values) - min(values)

def _md_percentile(values, percent):
    """The p-th percentile (0-100) using linear interpolation."""
    values = sorted(_md_numbers(values))
    if not 0 <= percent <= 100:
        raise ValueError("percent must be between 0 and 100.")
    position = (len(values) - 1) * percent / 100.0
    low = int(position)
    high = min(low + 1, len(values) - 1)
    return values[low] + (values[high] - values[low]) * (position - low)

def _md_iqr(values):
    """Interquartile range (75th minus 25th percentile)."""
    return _md_percentile(values, 75) - _md_percentile(values, 25)

def _md_outliers(values):
    """Values beyond 1.5 x IQR from the quartiles."""
    values = _md_numbers(values)
    q1, q3 = _md_percentile(values, 25), _md_percentile(values, 75)
    spread = 1.5 * (q3 - q1)
    return [v for v in values if v < q1 - spread or v > q3 + spread]

def _md_weighted_mean(values, weights):
    """Mean of values using the given weights."""
    values, weights = _md_numbers(values), _md_numbers(weights, "weights")
    if len(values) != len(weights):
        raise ValueError("values and weights must have the same length.")
    total = sum(weights)
    if total == 0:
        raise ValueError("weights must not sum to zero.")
    return sum(v * w for v, w in zip(values, weights)) / total

def _md_rms(values):
    """Root mean square."""
    values = _md_numbers(values)
    return (sum(v * v for v in values) / len(values)) ** 0.5

def _md_covariance(xs, ys):
    """Sample covariance of two equally long lists."""
    xs, ys = _md_numbers(xs, "xs", 2), _md_numbers(ys, "ys", 2)
    if len(xs) != len(ys):
        raise ValueError("xs and ys must have the same length.")
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (len(xs) - 1)

def _md_correlation(xs, ys):
    """Pearson correlation coefficient of two equally long lists."""
    cov = _md_covariance(xs, ys)
    sx = _md_covariance(xs, xs) ** 0.5
    sy = _md_covariance(ys, ys) ** 0.5
    if sx == 0 or sy == 0:
        raise ValueError("correlation is undefined for constant data.")
    return cov / (sx * sy)

def _md_zscores(values):
    """Standard scores (value - mean) / sample standard deviation."""
    values = _md_numbers(values, minimum=2)
    mean = sum(values) / len(values)
    sd = (sum((v - mean) ** 2 for v in values) / (len(values) - 1)) ** 0.5
    if sd == 0:
        raise ValueError("z-scores are undefined for constant data.")
    return [(v - mean) / sd for v in values]

def _md_normalize(values):
    """Rescale values to the range 0-1 (min-max)."""
    values = _md_numbers(values)
    low, high = min(values), max(values)
    if high == low:
        raise ValueError("cannot normalise constant data.")
    return [(v - low) / (high - low) for v in values]

def _md_cumulative_sum(values):
    """Running totals."""
    total, out = 0, []
    for v in _md_numbers(values):
        total += v
        out.append(total)
    return out

def _md_moving_average(values, window):
    """Simple moving average over a window of the given size."""
    values = _md_numbers(values)
    if int(window) != window or window < 1 or window > len(values):
        raise ValueError("window must be an integer between 1 and the number of values.")
    window = int(window)
    return [sum(values[i:i + window]) / window for i in range(len(values) - window + 1)]

def _md_differences(values):
    """Differences between consecutive values."""
    values = _md_numbers(values)
    return [b - a for a, b in zip(values, values[1:])]

def _md_linear_regression(xs, ys):
    """Least-squares line through points: returns slope, intercept, r_squared."""
    xs, ys = _md_numbers(xs, "xs", 2), _md_numbers(ys, "ys", 2)
    if len(xs) != len(ys):
        raise ValueError("xs and ys must have the same length.")
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        raise ValueError("xs must not all be equal.")
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    slope = sxy / sxx
    intercept = my - slope * mx
    ss_tot = sum((y - my) ** 2 for y in ys)
    ss_res = sum((y - (slope * x + intercept)) ** 2 for x, y in zip(xs, ys))
    r_squared = 1.0 if ss_tot == 0 else 1 - ss_res / ss_tot
    return {"slope": slope, "intercept": intercept, "r_squared": r_squared}

def _md_histogram_counts(values, bins):
    """Count values in equal-width bins between the minimum and maximum."""
    values = _md_numbers(values)
    if int(bins) != bins or bins < 1:
        raise ValueError("bins must be a positive integer.")
    bins = int(bins)
    low, high = min(values), max(values)
    counts = [0] * bins
    width = (high - low) / bins
    for v in values:
        index = bins - 1 if width == 0 or v == high else int((v - low) / width)
        counts[index] += 1
    return counts
]]]

public func value_range{values}
    return _md_value_range(values)
endfunc

public func percentile{values, percent}
    return _md_percentile(values, percent)
endfunc

public func iqr{values}
    return _md_iqr(values)
endfunc

public func outliers{values}
    return _md_outliers(values)
endfunc

public func weighted_mean{values, weights}
    return _md_weighted_mean(values, weights)
endfunc

public func rms{values}
    return _md_rms(values)
endfunc

public func covariance{xs, ys}
    return _md_covariance(xs, ys)
endfunc

public func correlation{xs, ys}
    return _md_correlation(xs, ys)
endfunc

public func zscores{values}
    return _md_zscores(values)
endfunc

public func normalize{values}
    return _md_normalize(values)
endfunc

public func cumulative_sum{values}
    return _md_cumulative_sum(values)
endfunc

public func moving_average{values, window}
    return _md_moving_average(values, window)
endfunc

public func differences{values}
    return _md_differences(values)
endfunc

public func linear_regression{xs, ys}
    return _md_linear_regression(xs, ys)
endfunc

public func histogram_counts{values, bins}
    return _md_histogram_counts(values, bins)
endfunc
