// math::probability — Probability distributions and Bayes' rule. (ChemQL standard library)

[[[
def _pr_positive(value, name):
    if value <= 0:
        raise ValueError(name + " must be greater than zero.")
    return value

def _pr_unit(value, name):
    if not 0 <= value <= 1:
        raise ValueError(name + " must be between 0 and 1.")
    return value

def _pr_normal_pdf(x, mean=0.0, sd=1.0):
    """Normal probability density at x."""
    import math
    _pr_positive(sd, "sd")
    return math.exp(-0.5 * ((x - mean) / sd) ** 2) / (sd * math.sqrt(2 * math.pi))

def _pr_normal_cdf(x, mean=0.0, sd=1.0):
    """Probability that a normal variable is at most x."""
    import math
    return 0.5 * (1 + math.erf((x - mean) / (_pr_positive(sd, "sd") * math.sqrt(2))))

def _pr_normal_inverse(p, mean=0.0, sd=1.0):
    """The x where the normal cumulative probability equals p."""
    import statistics
    if not 0 < p < 1:
        raise ValueError("p must be between 0 and 1 (exclusive).")
    return statistics.NormalDist(mean, _pr_positive(sd, "sd")).inv_cdf(p)

def _pr_normal_between(low, high, mean=0.0, sd=1.0):
    """Probability that a normal variable falls between low and high."""
    return _pr_normal_cdf(high, mean, sd) - _pr_normal_cdf(low, mean, sd)

def _pr_binomial_pmf(k, n, p):
    """Probability of exactly k successes in n trials."""
    import math
    _pr_unit(p, "p")
    if int(k) != k or int(n) != n or n < 0:
        raise ValueError("k and n must be integers.")
    return math.comb(int(n), int(k)) * p ** k * (1 - p) ** (n - k) if 0 <= k <= n else 0.0

def _pr_binomial_cdf(k, n, p):
    """Probability of at most k successes in n trials."""
    return sum(_pr_binomial_pmf(i, n, p) for i in range(0, int(min(k, n)) + 1)) if k >= 0 else 0.0

def _pr_poisson_pmf(k, rate):
    """Probability of exactly k events when the average is rate."""
    import math
    _pr_positive(rate, "rate")
    if int(k) != k or k < 0:
        return 0.0
    return math.exp(-rate + k * math.log(rate) - math.lgamma(k + 1))

def _pr_poisson_cdf(k, rate):
    """Probability of at most k events when the average is rate."""
    return sum(_pr_poisson_pmf(i, rate) for i in range(0, int(k) + 1)) if k >= 0 else 0.0

def _pr_geometric_pmf(k, p):
    """Probability that the first success happens on trial k (k = 1, 2, ...)."""
    _pr_unit(p, "p")
    return (1 - p) ** (k - 1) * p if k >= 1 and int(k) == k else 0.0

def _pr_exponential_pdf(x, rate):
    """Exponential probability density."""
    import math
    return _pr_positive(rate, "rate") * math.exp(-rate * x) if x >= 0 else 0.0

def _pr_exponential_cdf(x, rate):
    """Probability that an exponential variable is at most x."""
    import math
    return 1 - math.exp(-_pr_positive(rate, "rate") * x) if x >= 0 else 0.0

def _pr_uniform_cdf(x, low, high):
    """Probability that a uniform variable on [low, high] is at most x."""
    if high <= low:
        raise ValueError("high must exceed low.")
    return 0.0 if x <= low else 1.0 if x >= high else (x - low) / (high - low)

def _pr_expected_value(values, probabilities):
    """Probability-weighted average of values."""
    if len(values) != len(probabilities):
        raise ValueError("values and probabilities must have the same length.")
    if abs(sum(probabilities) - 1.0) > 1e-9:
        raise ValueError("probabilities must sum to 1.")
    return sum(v * p for v, p in zip(values, probabilities))

def _pr_variance_discrete(values, probabilities):
    """Variance of a discrete distribution."""
    mean = _pr_expected_value(values, probabilities)
    return sum(p * (v - mean) ** 2 for v, p in zip(values, probabilities))

def _pr_entropy(probabilities, base=2):
    """Shannon entropy of a probability distribution."""
    import math
    if abs(sum(probabilities) - 1.0) > 1e-9 or any(p < 0 for p in probabilities):
        raise ValueError("probabilities must be non-negative and sum to 1.")
    return -sum(p * math.log(p, base) for p in probabilities if p > 0)

def _pr_bayes(prior, true_positive_rate, false_positive_rate):
    """P(condition | positive test) from the prior and the test's error rates."""
    _pr_unit(prior, "prior")
    _pr_unit(true_positive_rate, "true_positive_rate")
    _pr_unit(false_positive_rate, "false_positive_rate")
    evidence = true_positive_rate * prior + false_positive_rate * (1 - prior)
    if evidence == 0:
        raise ValueError("A positive test is impossible with these rates.")
    return true_positive_rate * prior / evidence

def _pr_birthday_probability(people, days=365):
    """Probability that at least two of `people` share a birthday."""
    if int(people) != people or people < 0:
        raise ValueError("people must be a non-negative integer.")
    if people > days:
        return 1.0
    none_shared = 1.0
    for i in range(int(people)):
        none_shared *= (days - i) / days
    return 1.0 - none_shared
]]]

public func normal_pdf{x, mean=0.0, sd=1.0}
    return _pr_normal_pdf(x, mean, sd)
endfunc

public func normal_cdf{x, mean=0.0, sd=1.0}
    return _pr_normal_cdf(x, mean, sd)
endfunc

public func normal_inverse{p, mean=0.0, sd=1.0}
    return _pr_normal_inverse(p, mean, sd)
endfunc

public func normal_between{low, high, mean=0.0, sd=1.0}
    return _pr_normal_between(low, high, mean, sd)
endfunc

public func binomial_pmf{k, n, p}
    return _pr_binomial_pmf(k, n, p)
endfunc

public func binomial_cdf{k, n, p}
    return _pr_binomial_cdf(k, n, p)
endfunc

public func poisson_pmf{k, rate}
    return _pr_poisson_pmf(k, rate)
endfunc

public func poisson_cdf{k, rate}
    return _pr_poisson_cdf(k, rate)
endfunc

public func geometric_pmf{k, p}
    return _pr_geometric_pmf(k, p)
endfunc

public func exponential_pdf{x, rate}
    return _pr_exponential_pdf(x, rate)
endfunc

public func exponential_cdf{x, rate}
    return _pr_exponential_cdf(x, rate)
endfunc

public func uniform_cdf{x, low, high}
    return _pr_uniform_cdf(x, low, high)
endfunc

public func expected_value{values, probabilities}
    return _pr_expected_value(values, probabilities)
endfunc

public func variance_discrete{values, probabilities}
    return _pr_variance_discrete(values, probabilities)
endfunc

public func entropy{probabilities, base=2}
    return _pr_entropy(probabilities, base)
endfunc

public func bayes{prior, true_positive_rate, false_positive_rate}
    return _pr_bayes(prior, true_positive_rate, false_positive_rate)
endfunc

public func birthday_probability{people, days=365}
    return _pr_birthday_probability(people, days)
endfunc
