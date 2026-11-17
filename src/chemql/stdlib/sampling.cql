// sampling — Random sampling helpers. Pass an integer seed to get repeatable results. (ChemQL standard library)

[[[
def _sm_rng(seed):
    import random
    return random.Random(seed) if seed is not None else random.SystemRandom()

def _sm_roll_dice(notation, seed=None):
    """Roll dice written like 3d6+2 and return the total."""
    import re
    match = re.fullmatch(r"\s*(\d*)d(\d+)\s*([+-]\s*\d+)?\s*", str(notation).casefold())
    if not match:
        raise ValueError("Use dice notation such as 2d6 or 1d20+5.")
    count, sides = int(match.group(1) or 1), int(match.group(2))
    if not 1 <= count <= 1000 or not 2 <= sides <= 1000000:
        raise ValueError("Use 1-1000 dice with 2-1000000 sides.")
    modifier = int(match.group(3).replace(" ", "")) if match.group(3) else 0
    rng = _sm_rng(seed)
    return sum(rng.randint(1, sides) for _ in range(count)) + modifier

def _sm_coin_flip(seed=None):
    """heads or tails."""
    return "heads" if _sm_rng(seed).random() < 0.5 else "tails"

def _sm_weighted_choice(values, weights, seed=None):
    """Pick one item with the given relative weights."""
    if len(values) != len(weights) or not values:
        raise ValueError("values and weights must be non-empty lists of equal length.")
    if any(w < 0 for w in weights) or sum(weights) <= 0:
        raise ValueError("weights must be non-negative with a positive sum.")
    return _sm_rng(seed).choices(list(values), weights=list(weights), k=1)[0]

def _sm_normal(mean=0.0, sd=1.0, seed=None):
    """A random number from a normal distribution."""
    if sd < 0:
        raise ValueError("sd must not be negative.")
    return _sm_rng(seed).gauss(mean, sd)

def _sm_random_ints(count, low, high, seed=None):
    """A list of random integers between low and high inclusive."""
    if int(count) != count or not 0 <= count <= 1000000:
        raise ValueError("count must be an integer between 0 and 1000000.")
    rng = _sm_rng(seed)
    return [rng.randint(int(low), int(high)) for _ in range(int(count))]

def _sm_shuffled(values, seed=None):
    """A shuffled copy of a list."""
    items = list(values)
    _sm_rng(seed).shuffle(items)
    return items

def _sm_random_string(length=12, alphabet=None, seed=None):
    """Random text from letters and digits (or your own alphabet)."""
    import string
    chars = alphabet if alphabet else string.ascii_letters + string.digits
    if int(length) != length or not 0 <= length <= 100000:
        raise ValueError("length must be an integer between 0 and 100000.")
    rng = _sm_rng(seed)
    return "".join(rng.choice(chars) for _ in range(int(length)))

def _sm_random_hex_color(seed=None):
    """A random colour such as #3fa9c2."""
    return "#%06x" % _sm_rng(seed).randrange(0x1000000)

def _sm_bootstrap_resample(values, seed=None):
    """A same-size sample drawn with replacement."""
    items = list(values)
    if not items:
        raise ValueError("values must not be empty.")
    rng = _sm_rng(seed)
    return [rng.choice(items) for _ in items]

def _sm_bootstrap_mean_interval(values, confidence=0.95, resamples=2000, seed=None):
    """Bootstrap confidence interval for the mean: lower, upper."""
    items = list(values)
    if len(items) < 2 or not 0 < confidence < 1 or not 10 <= resamples <= 100000:
        raise ValueError("Need 2+ values, confidence in (0, 1), and 10-100000 resamples.")
    rng = _sm_rng(seed)
    means = sorted(sum(rng.choice(items) for _ in items) / len(items) for _ in range(int(resamples)))
    low_index = int((1 - confidence) / 2 * (len(means) - 1))
    high_index = int((1 + confidence) / 2 * (len(means) - 1))
    return [means[low_index], means[high_index]]
]]]

public func roll_dice{notation, seed?}
    return _sm_roll_dice(notation, seed)
endfunc

public func coin_flip{seed?}
    return _sm_coin_flip(seed)
endfunc

public func weighted_choice{values, weights, seed?}
    return _sm_weighted_choice(values, weights, seed)
endfunc

public func normal{mean=0.0, sd=1.0, seed?}
    return _sm_normal(mean, sd, seed)
endfunc

public func random_ints{count, low, high, seed?}
    return _sm_random_ints(count, low, high, seed)
endfunc

public func shuffled{values, seed?}
    return _sm_shuffled(values, seed)
endfunc

public func random_string{length=12, alphabet?, seed?}
    return _sm_random_string(length, alphabet, seed)
endfunc

public func random_hex_color{seed?}
    return _sm_random_hex_color(seed)
endfunc

public func bootstrap_resample{values, seed?}
    return _sm_bootstrap_resample(values, seed)
endfunc

public func bootstrap_mean_interval{values, confidence=0.95, resamples=2000, seed?}
    return _sm_bootstrap_mean_interval(values, confidence, resamples, seed)
endfunc
