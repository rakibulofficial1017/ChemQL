// math::inference — Statistical inference: t distribution, confidence intervals, t tests, chi-square tests. (ChemQL standard library)

[[[
def _in_numbers(values, name="values", minimum=2):
    if not isinstance(values, (list, tuple)) or len(values) < minimum:
        raise ValueError(name + " must be a list of at least " + str(minimum) + " numbers.")
    return [float(v) for v in values]

def _in_mean(values):
    return sum(values) / len(values)

def _in_sd(values):
    mean = _in_mean(values)
    return (sum((v - mean) ** 2 for v in values) / (len(values) - 1)) ** 0.5

def _in_betacf(a, b, x):
    tiny = 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 400):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-15:
            break
    return h

def _in_betainc(a, b, x):
    import math
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1 - x))
    if x < (a + 1) / (a + b + 2):
        return front * _in_betacf(a, b, x) / a
    return 1.0 - front * _in_betacf(b, a, 1 - x) / b

def _in_gammainc_upper(a, x):
    import math
    if x <= 0:
        return 1.0
    if x < a + 1:
        term = total = 1.0 / a
        n = a
        for _ in range(1000):
            n += 1
            term *= x / n
            total += term
            if abs(term) < abs(total) * 1e-16:
                break
        return 1.0 - total * math.exp(-x + a * math.log(x) - math.lgamma(a))
    tiny = 1e-300
    b = x + 1 - a
    c, d = 1 / tiny, 1 / b
    h = d
    for i in range(1, 1000):
        an = -i * (i - a)
        b += 2
        d = an * d + b
        d = d if abs(d) > tiny else tiny
        c = b + an / c
        c = c if abs(c) > tiny else tiny
        d = 1 / d
        delta = d * c
        h *= delta
        if abs(delta - 1) < 1e-15:
            break
    return math.exp(-x + a * math.log(x) - math.lgamma(a)) * h

def _in_t_cdf(x, df):
    """Probability that a Student t variable is at most x."""
    if df <= 0:
        raise ValueError("df must be greater than zero.")
    tail = 0.5 * _in_betainc(df / 2.0, 0.5, df / (df + x * x))
    return 1.0 - tail if x > 0 else tail

def _in_t_pdf(x, df):
    """Student t probability density at x."""
    import math
    if df <= 0:
        raise ValueError("df must be greater than zero.")
    return math.exp(math.lgamma((df + 1) / 2) - math.lgamma(df / 2)) / math.sqrt(df * math.pi) * (1 + x * x / df) ** (-(df + 1) / 2)

def _in_t_critical(confidence, df):
    """Two-sided critical t value, e.g. 0.95 with df = 10 gives 2.228."""
    if not 0 < confidence < 1:
        raise ValueError("confidence must be between 0 and 1.")
    target = 1 - (1 - confidence) / 2
    low, high = 0.0, 1.0
    while _in_t_cdf(high, df) < target:
        high *= 2
        if high > 1e12:
            raise ValueError("Could not find the critical value.")
    for _ in range(200):
        mid = (low + high) / 2
        if _in_t_cdf(mid, df) < target:
            low = mid
        else:
            high = mid
    return (low + high) / 2

def _in_standard_error(values):
    """Standard error of the mean."""
    values = _in_numbers(values)
    return _in_sd(values) / len(values) ** 0.5

def _in_confidence_interval(values, confidence=0.95):
    """Confidence interval for the mean: mean, lower, upper, margin."""
    values = _in_numbers(values)
    mean = _in_mean(values)
    margin = _in_t_critical(confidence, len(values) - 1) * _in_sd(values) / len(values) ** 0.5
    return {"mean": mean, "lower": mean - margin, "upper": mean + margin, "margin": margin}

def _in_t_test_one_sample(values, hypothesized_mean):
    """One-sample t test against a hypothesised mean: t, df, p_value (two-sided)."""
    values = _in_numbers(values)
    sd = _in_sd(values)
    if sd == 0:
        raise ValueError("values have no variation.")
    t = (_in_mean(values) - hypothesized_mean) / (sd / len(values) ** 0.5)
    df = len(values) - 1
    return {"t": t, "df": df, "p_value": 2 * (1 - _in_t_cdf(abs(t), df))}

def _in_t_test_paired(first_values, second_values):
    """Paired t test on the differences: t, df, p_value (two-sided)."""
    a = _in_numbers(first_values, "first_values")
    b = _in_numbers(second_values, "second_values")
    if len(a) != len(b):
        raise ValueError("Both lists must have the same length.")
    return _in_t_test_one_sample([x - y for x, y in zip(a, b)], 0.0)

def _in_t_test_welch(first_values, second_values):
    """Welch two-sample t test (unequal variances): t, df, p_value (two-sided)."""
    a = _in_numbers(first_values, "first_values")
    b = _in_numbers(second_values, "second_values")
    va, vb = _in_sd(a) ** 2 / len(a), _in_sd(b) ** 2 / len(b)
    if va + vb == 0:
        raise ValueError("Both samples have no variation.")
    t = (_in_mean(a) - _in_mean(b)) / (va + vb) ** 0.5
    df = (va + vb) ** 2 / (va ** 2 / (len(a) - 1) + vb ** 2 / (len(b) - 1))
    return {"t": t, "df": df, "p_value": 2 * (1 - _in_t_cdf(abs(t), df))}

def _in_cohens_d(first_values, second_values):
    """Effect size: difference of means in pooled standard deviations."""
    a = _in_numbers(first_values, "first_values")
    b = _in_numbers(second_values, "second_values")
    pooled = (((len(a) - 1) * _in_sd(a) ** 2 + (len(b) - 1) * _in_sd(b) ** 2) / (len(a) + len(b) - 2)) ** 0.5
    if pooled == 0:
        raise ValueError("Both samples have no variation.")
    return (_in_mean(a) - _in_mean(b)) / pooled

def _in_z_score(value, mean, sd):
    """How many standard deviations a value is from the mean."""
    if sd <= 0:
        raise ValueError("sd must be greater than zero.")
    return (value - mean) / sd

def _in_chi_square_p(statistic, df):
    """Upper-tail probability of a chi-square statistic."""
    if df <= 0 or statistic < 0:
        raise ValueError("df must be positive and statistic non-negative.")
    return _in_gammainc_upper(df / 2.0, statistic / 2.0)

def _in_chi_square_test(observed, expected):
    """Chi-square goodness-of-fit test: statistic, df, p_value."""
    observed = _in_numbers(observed, "observed", 2)
    expected = _in_numbers(expected, "expected", 2)
    if len(observed) != len(expected) or any(e <= 0 for e in expected):
        raise ValueError("observed and expected need equal lengths and positive expected counts.")
    statistic = sum((o - e) ** 2 / e for o, e in zip(observed, expected))
    df = len(observed) - 1
    return {"statistic": statistic, "df": df, "p_value": _in_chi_square_p(statistic, df)}

def _in_sample_size_mean(sd, margin, confidence=0.95):
    """Sample size needed to estimate a mean within a margin of error."""
    import math
    import statistics
    if sd <= 0 or margin <= 0:
        raise ValueError("sd and margin must be greater than zero.")
    z = statistics.NormalDist().inv_cdf(1 - (1 - confidence) / 2)
    return int(math.ceil((z * sd / margin) ** 2))
]]]

public func t_cdf{x, df}
    return _in_t_cdf(x, df)
endfunc

public func t_pdf{x, df}
    return _in_t_pdf(x, df)
endfunc

public func t_critical{confidence, df}
    return _in_t_critical(confidence, df)
endfunc

public func standard_error{values}
    return _in_standard_error(values)
endfunc

public func confidence_interval{values, confidence=0.95}
    return _in_confidence_interval(values, confidence)
endfunc

public func t_test_one_sample{values, hypothesized_mean}
    return _in_t_test_one_sample(values, hypothesized_mean)
endfunc

public func t_test_paired{first_values, second_values}
    return _in_t_test_paired(first_values, second_values)
endfunc

public func t_test_welch{first_values, second_values}
    return _in_t_test_welch(first_values, second_values)
endfunc

public func cohens_d{first_values, second_values}
    return _in_cohens_d(first_values, second_values)
endfunc

public func z_score{value, mean, sd}
    return _in_z_score(value, mean, sd)
endfunc

public func chi_square_p{statistic, df}
    return _in_chi_square_p(statistic, df)
endfunc

public func chi_square_test{observed, expected}
    return _in_chi_square_test(observed, expected)
endfunc

public func sample_size_mean{sd, margin, confidence=0.95}
    return _in_sample_size_mean(sd, margin, confidence)
endfunc
