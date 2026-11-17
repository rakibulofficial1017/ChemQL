// bits — Bitwise operations and binary conversion on integers. (ChemQL standard library)

[[[
def _b_int(value, name="n", minimum=0):
    if isinstance(value, bool) or int(value) != value or value < minimum:
        raise ValueError(name + " must be an integer of at least " + str(minimum) + ".")
    return int(value)

def _b_to_binary(n, width=0):
    """Binary text of a non-negative integer, zero-padded to width."""
    return format(_b_int(n), "b").zfill(_b_int(width, "width"))

def _b_from_binary(text):
    """Integer from binary text such as 1011."""
    try:
        return int(str(text).strip().replace("_", ""), 2)
    except ValueError as exc:
        raise ValueError("Invalid binary text.") from exc

def _b_popcount(n):
    """Number of 1 bits."""
    return bin(_b_int(n)).count("1")

def _b_bit_length(n):
    """Number of bits needed to write n."""
    return _b_int(n).bit_length()

def _b_get_bit(n, index):
    """The bit (0 or 1) at a position, counting from the right starting at 0."""
    return (_b_int(n) >> _b_int(index, "index")) & 1

def _b_set_bit(n, index):
    """n with the bit at index set to 1."""
    return _b_int(n) | (1 << _b_int(index, "index"))

def _b_clear_bit(n, index):
    """n with the bit at index set to 0."""
    return _b_int(n) & ~(1 << _b_int(index, "index"))

def _b_toggle_bit(n, index):
    """n with the bit at index flipped."""
    return _b_int(n) ^ (1 << _b_int(index, "index"))

def _b_bit_and(a, b):
    """Bitwise AND."""
    return _b_int(a) & _b_int(b)

def _b_bit_or(a, b):
    """Bitwise OR."""
    return _b_int(a) | _b_int(b)

def _b_bit_xor(a, b):
    """Bitwise XOR."""
    return _b_int(a) ^ _b_int(b)

def _b_bit_not(n, width):
    """Bitwise NOT within a fixed width."""
    width = _b_int(width, "width", 1)
    return (~_b_int(n)) & ((1 << width) - 1)

def _b_shift_left(n, count):
    """Shift left by count bits."""
    return _b_int(n) << _b_int(count, "count")

def _b_shift_right(n, count):
    """Shift right by count bits."""
    return _b_int(n) >> _b_int(count, "count")

def _b_rotate_left(n, count, width):
    """Rotate bits left within a fixed width."""
    width = _b_int(width, "width", 1)
    n, count = _b_int(n) & ((1 << width) - 1), _b_int(count, "count") % width
    return ((n << count) | (n >> (width - count))) & ((1 << width) - 1)

def _b_rotate_right(n, count, width):
    """Rotate bits right within a fixed width."""
    width = _b_int(width, "width", 1)
    return _b_rotate_left(n, width - (_b_int(count, "count") % width), width)

def _b_reverse_bits(n, width):
    """Reverse the order of the bits within a fixed width."""
    width = _b_int(width, "width", 1)
    return int(format(_b_int(n) & ((1 << width) - 1), "b").zfill(width)[::-1], 2)

def _b_is_power_of_two(n):
    """True if n is 1, 2, 4, 8, ..."""
    n = _b_int(n)
    return n > 0 and n & (n - 1) == 0

def _b_next_power_of_two(n):
    """Smallest power of two that is at least n."""
    n = _b_int(n)
    return 1 if n <= 1 else 1 << (n - 1).bit_length()

def _b_parity(n):
    """1 if the number of 1 bits is odd, else 0."""
    return bin(_b_int(n)).count("1") % 2

def _b_gray_code(n):
    """Gray-code value of n."""
    n = _b_int(n)
    return n ^ (n >> 1)

def _b_from_gray_code(n):
    """Integer from its Gray-code value."""
    n = _b_int(n)
    result = 0
    while n:
        result ^= n
        n >>= 1
    return result
]]]

public func to_binary{n, width=0}
    return _b_to_binary(n, width)
endfunc

public func from_binary{text}
    return _b_from_binary(text)
endfunc

public func popcount{n}
    return _b_popcount(n)
endfunc

public func bit_length{n}
    return _b_bit_length(n)
endfunc

public func get_bit{n, index}
    return _b_get_bit(n, index)
endfunc

public func set_bit{n, index}
    return _b_set_bit(n, index)
endfunc

public func clear_bit{n, index}
    return _b_clear_bit(n, index)
endfunc

public func toggle_bit{n, index}
    return _b_toggle_bit(n, index)
endfunc

public func bit_and{a, b}
    return _b_bit_and(a, b)
endfunc

public func bit_or{a, b}
    return _b_bit_or(a, b)
endfunc

public func bit_xor{a, b}
    return _b_bit_xor(a, b)
endfunc

public func bit_not{n, width}
    return _b_bit_not(n, width)
endfunc

public func shift_left{n, count}
    return _b_shift_left(n, count)
endfunc

public func shift_right{n, count}
    return _b_shift_right(n, count)
endfunc

public func rotate_left{n, count, width}
    return _b_rotate_left(n, count, width)
endfunc

public func rotate_right{n, count, width}
    return _b_rotate_right(n, count, width)
endfunc

public func reverse_bits{n, width}
    return _b_reverse_bits(n, width)
endfunc

public func is_power_of_two{n}
    return _b_is_power_of_two(n)
endfunc

public func next_power_of_two{n}
    return _b_next_power_of_two(n)
endfunc

public func parity{n}
    return _b_parity(n)
endfunc

public func gray_code{n}
    return _b_gray_code(n)
endfunc

public func from_gray_code{n}
    return _b_from_gray_code(n)
endfunc
