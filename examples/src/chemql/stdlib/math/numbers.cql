// math::numbers — Number theory, combinatorics, base conversion, and small numeric helpers. (ChemQL standard library)

[[[
def _mn_int(value, name="value", minimum=None):
    if isinstance(value, bool) or int(value) != value:
        raise ValueError(name + " must be an integer.")
    value = int(value)
    if minimum is not None and value < minimum:
        raise ValueError(name + " must be at least " + str(minimum) + ".")
    return value

def _mn_is_prime(n):
    """True if n is a prime number."""
    n = _mn_int(n, "n")
    if n < 2:
        return False
    if n % 2 == 0:
        return n == 2
    d = 3
    while d * d <= n:
        if n % d == 0:
            return False
        d += 2
    return True

def _mn_primes_up_to(n):
    """All primes <= n (sieve of Eratosthenes)."""
    n = _mn_int(n, "n")
    if n < 2:
        return []
    sieve = bytearray([1]) * (n + 1)
    sieve[0] = sieve[1] = 0
    for i in range(2, int(n ** 0.5) + 1):
        if sieve[i]:
            sieve[i * i:n + 1:i] = bytearray(len(range(i * i, n + 1, i)))
    return [i for i, flag in enumerate(sieve) if flag]

def _mn_next_prime(n):
    """Smallest prime strictly greater than n."""
    n = _mn_int(n, "n") + 1
    while not _mn_is_prime(n):
        n += 1
    return n

def _mn_prime_factors(n):
    """Prime factors of n with multiplicity."""
    n = _mn_int(n, "n", 2)
    factors = []
    d = 2
    while d * d <= n:
        while n % d == 0:
            factors.append(d)
            n = n // d
        d += 1 if d == 2 else 2
    if n > 1:
        factors.append(n)
    return factors

def _mn_divisors(n):
    """All positive divisors of n in ascending order."""
    n = _mn_int(n, "n", 1)
    small, large = [], []
    d = 1
    while d * d <= n:
        if n % d == 0:
            small.append(d)
            if d != n // d:
                large.append(n // d)
        d += 1
    return small + large[::-1]

def _mn_is_perfect(n):
    """True if n equals the sum of its proper divisors."""
    n = _mn_int(n, "n")
    return n > 1 and sum(_mn_divisors(n)) - n == n

def _mn_is_perfect_square(n):
    """True if n is a perfect square."""
    import math
    n = _mn_int(n, "n")
    return n >= 0 and math.isqrt(n) ** 2 == n

def _mn_fibonacci(n):
    """The n-th Fibonacci number (F0 = 0, F1 = 1)."""
    n = _mn_int(n, "n", 0)
    a, b = 0, 1
    for _ in range(n):
        a, b = b, a + b
    return a

def _mn_fibonacci_sequence(count):
    """The first `count` Fibonacci numbers."""
    count = _mn_int(count, "count", 0)
    result, a, b = [], 0, 1
    for _ in range(count):
        result.append(a)
        a, b = b, a + b
    return result

def _mn_binomial(n, k):
    """Binomial coefficient: ways to choose k of n."""
    import math
    return math.comb(_mn_int(n, "n", 0), _mn_int(k, "k", 0))

def _mn_permutations_count(n, k=None):
    """Number of ordered arrangements of k out of n (k defaults to n)."""
    import math
    return math.perm(_mn_int(n, "n", 0), None if k is None else _mn_int(k, "k", 0))

def _mn_digits(n, base=10):
    """Digits of a non-negative integer, most significant first."""
    n = _mn_int(n, "n", 0)
    base = _mn_int(base, "base", 2)
    if n == 0:
        return [0]
    result = []
    while n:
        n, r = divmod(n, base)
        result.append(r)
    return result[::-1]

def _mn_digit_sum(n, base=10):
    """Sum of the digits of n."""
    return sum(_mn_digits(abs(_mn_int(n, "n")), base))

def _mn_collatz_steps(n):
    """Steps for the Collatz sequence of n to reach 1."""
    n = _mn_int(n, "n", 1)
    steps = 0
    while n != 1:
        n = n // 2 if n % 2 == 0 else 3 * n + 1
        steps += 1
    return steps

def _mn_mod_pow(base, exponent, modulus):
    """base ** exponent mod modulus."""
    return pow(_mn_int(base, "base"), _mn_int(exponent, "exponent", 0), _mn_int(modulus, "modulus", 1))

def _mn_mod_inverse(value, modulus):
    """Modular multiplicative inverse of value mod modulus."""
    return pow(_mn_int(value, "value"), -1, _mn_int(modulus, "modulus", 2))

def _mn_to_base(n, base):
    """Write an integer in base 2-36 as text."""
    n = _mn_int(n, "n")
    base = _mn_int(base, "base", 2)
    if base > 36:
        raise ValueError("base must be at most 36.")
    if n == 0:
        return "0"
    alphabet = "0123456789abcdefghijklmnopqrstuvwxyz"
    sign, n = ("-" if n < 0 else ""), abs(n)
    out = []
    while n:
        n, r = divmod(n, base)
        out.append(alphabet[r])
    return sign + "".join(reversed(out))

def _mn_from_base(text, base):
    """Parse text written in base 2-36 into an integer."""
    return int(str(text).strip(), _mn_int(base, "base", 2))

def _mn_to_roman(n):
    """Convert 1-3999 to Roman numerals."""
    n = _mn_int(n, "n", 1)
    if n > 3999:
        raise ValueError("n must be at most 3999.")
    pairs = [(1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"), (90, "XC"),
             (50, "L"), (40, "XL"), (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")]
    out = []
    for value, symbol in pairs:
        while n >= value:
            out.append(symbol)
            n -= value
    return "".join(out)

def _mn_from_roman(text):
    """Convert Roman numerals to an integer."""
    values = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}
    numeral = str(text).strip().upper()
    if not numeral or any(ch not in values for ch in numeral):
        raise ValueError("Invalid Roman numeral.")
    total = 0
    for i, ch in enumerate(numeral):
        if i + 1 < len(numeral) and values[ch] < values[numeral[i + 1]]:
            total -= values[ch]
        else:
            total += values[ch]
    if _mn_to_roman(total) != numeral:
        raise ValueError("Invalid Roman numeral.")
    return total

def _mn_is_even(n):
    """True if the integer n is even."""
    return _mn_int(n, "n") % 2 == 0

def _mn_is_odd(n):
    """True if the integer n is odd."""
    return _mn_int(n, "n") % 2 == 1

def _mn_sign(x):
    """-1, 0, or 1 according to the sign of x."""
    return (x > 0) - (x < 0)

def _mn_clamp(x, low, high):
    """Limit x to the range [low, high]."""
    if low > high:
        raise ValueError("low must not exceed high.")
    return max(low, min(high, x))

def _mn_lerp(start, end, t):
    """Linear interpolation: start + (end - start) * t."""
    return start + (end - start) * t

def _mn_round_to(x, step):
    """Round x to the nearest multiple of step."""
    if step == 0:
        raise ValueError("step cannot be zero.")
    return round(x / step) * step
]]]

public func is_prime{n}
    return _mn_is_prime(n)
endfunc

public func primes_up_to{n}
    return _mn_primes_up_to(n)
endfunc

public func next_prime{n}
    return _mn_next_prime(n)
endfunc

public func prime_factors{n}
    return _mn_prime_factors(n)
endfunc

public func divisors{n}
    return _mn_divisors(n)
endfunc

public func is_perfect{n}
    return _mn_is_perfect(n)
endfunc

public func is_perfect_square{n}
    return _mn_is_perfect_square(n)
endfunc

public func fibonacci{n}
    return _mn_fibonacci(n)
endfunc

public func fibonacci_sequence{count}
    return _mn_fibonacci_sequence(count)
endfunc

public func binomial{n, k}
    return _mn_binomial(n, k)
endfunc

public func permutations_count{n, k?}
    return _mn_permutations_count(n, k)
endfunc

public func digits{n, base=10}
    return _mn_digits(n, base)
endfunc

public func digit_sum{n, base=10}
    return _mn_digit_sum(n, base)
endfunc

public func collatz_steps{n}
    return _mn_collatz_steps(n)
endfunc

public func mod_pow{base, exponent, modulus}
    return _mn_mod_pow(base, exponent, modulus)
endfunc

public func mod_inverse{value, modulus}
    return _mn_mod_inverse(value, modulus)
endfunc

public func to_base{n, base}
    return _mn_to_base(n, base)
endfunc

public func from_base{text, base}
    return _mn_from_base(text, base)
endfunc

public func to_roman{n}
    return _mn_to_roman(n)
endfunc

public func from_roman{text}
    return _mn_from_roman(text)
endfunc

public func is_even{n}
    return _mn_is_even(n)
endfunc

public func is_odd{n}
    return _mn_is_odd(n)
endfunc

public func sign{x}
    return _mn_sign(x)
endfunc

public func clamp{x, low, high}
    return _mn_clamp(x, low, high)
endfunc

public func lerp{start, end, t}
    return _mn_lerp(start, end, t)
endfunc

public func round_to{x, step}
    return _mn_round_to(x, step)
endfunc
