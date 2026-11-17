// sequences — Slicing, chunking, searching, and combinatorics for lists. (ChemQL standard library)

[[[
def _s_list(values, name="values"):
    if isinstance(values, (str, bytes)) or not hasattr(values, "__iter__"):
        raise ValueError(name + " must be a list.")
    return list(values)

def _s_count(n, name="n"):
    if int(n) != n or n < 0:
        raise ValueError(name + " must be a non-negative integer.")
    return int(n)

def _s_first(values, default=None):
    """First item, or default when empty."""
    values = _s_list(values)
    return values[0] if values else default

def _s_last(values, default=None):
    """Last item, or default when empty."""
    values = _s_list(values)
    return values[-1] if values else default

def _s_nth(values, index, default=None):
    """Item at index (negative counts from the end), or default."""
    values = _s_list(values)
    return values[index] if -len(values) <= index < len(values) else default

def _s_take(values, n):
    """First n items."""
    return _s_list(values)[:_s_count(n)]

def _s_drop(values, n):
    """Everything after the first n items."""
    return _s_list(values)[_s_count(n):]

def _s_take_last(values, n):
    """Last n items."""
    values = _s_list(values)
    n = _s_count(n)
    return values[len(values) - n:] if n else []

def _s_chunk(values, size):
    """Split into consecutive pieces of at most `size` items."""
    values, size = _s_list(values), _s_count(size, "size")
    if size < 1:
        raise ValueError("size must be at least 1.")
    return [values[i:i + size] for i in range(0, len(values), size)]

def _s_window(values, size):
    """Sliding windows of exactly `size` items."""
    values, size = _s_list(values), _s_count(size, "size")
    if size < 1:
        raise ValueError("size must be at least 1.")
    return [values[i:i + size] for i in range(len(values) - size + 1)]

def _s_rotate(values, steps):
    """Rotate left by steps (negative rotates right)."""
    values = _s_list(values)
    if not values:
        return []
    steps = int(steps) % len(values)
    return values[steps:] + values[:steps]

def _s_interleave(left, right):
    """Alternate items from two lists; leftovers are appended."""
    left, right = _s_list(left, "left"), _s_list(right, "right")
    out = []
    for i in range(max(len(left), len(right))):
        if i < len(left):
            out.append(left[i])
        if i < len(right):
            out.append(right[i])
    return out

def _s_flatten_deep(values):
    """Flatten nested lists to any depth."""
    out = []
    for item in _s_list(values):
        if isinstance(item, (list, tuple)):
            out.extend(_s_flatten_deep(item))
        else:
            out.append(item)
    return out

def _s_repeat(value, count):
    """A list holding `value` repeated `count` times."""
    return [value] * _s_count(count, "count")

def _s_index_of(values, item):
    """Index of the first match, or -1."""
    values = _s_list(values)
    return values.index(item) if item in values else -1

def _s_indices_of(values, item):
    """Every index where item occurs."""
    return [i for i, value in enumerate(_s_list(values)) if value == item]

def _s_min_index(values):
    """Index of the smallest item."""
    values = _s_list(values)
    if not values:
        raise ValueError("values must not be empty.")
    return min(range(len(values)), key=lambda i: values[i])

def _s_max_index(values):
    """Index of the largest item."""
    values = _s_list(values)
    if not values:
        raise ValueError("values must not be empty.")
    return max(range(len(values)), key=lambda i: values[i])

def _s_range_list(start, stop, step=1):
    """Numbers from start up to (not including) stop."""
    if step == 0:
        raise ValueError("step cannot be zero.")
    out, current = [], start
    while (step > 0 and current < stop) or (step < 0 and current > stop):
        out.append(current)
        current += step
    return out

def _s_linspace(start, stop, count):
    """`count` evenly spaced numbers from start to stop, inclusive."""
    count = _s_count(count, "count")
    if count == 0:
        return []
    if count == 1:
        return [start]
    step = (stop - start) / (count - 1)
    return [start + step * i for i in range(count - 1)] + [stop]

def _s_combinations(values, size):
    """All unordered selections of `size` items."""
    import itertools
    return [list(c) for c in itertools.combinations(_s_list(values), _s_count(size, "size"))]

def _s_permutations(values, size=None):
    """All ordered arrangements of `size` items (default: all of them)."""
    import itertools
    values = _s_list(values)
    return [list(p) for p in itertools.permutations(values, None if size is None else _s_count(size, "size"))]

def _s_cartesian(left, right):
    """Every [a, b] pair from two lists."""
    return [[a, b] for a in _s_list(left, "left") for b in _s_list(right, "right")]

def _s_dedupe(values):
    """Remove duplicates but keep the original order."""
    seen, out = [], []
    for value in _s_list(values):
        if value not in seen:
            seen.append(value)
            out.append(value)
    return out

def _s_split_at(values, index):
    """Split a list in two at an index."""
    values = _s_list(values)
    return [values[:index], values[index:]]
]]]

public func first{values, default?}
    return _s_first(values, default)
endfunc

public func last{values, default?}
    return _s_last(values, default)
endfunc

public func nth{values, index, default?}
    return _s_nth(values, index, default)
endfunc

public func take{values, n}
    return _s_take(values, n)
endfunc

public func drop{values, n}
    return _s_drop(values, n)
endfunc

public func take_last{values, n}
    return _s_take_last(values, n)
endfunc

public func chunk{values, size}
    return _s_chunk(values, size)
endfunc

public func window{values, size}
    return _s_window(values, size)
endfunc

public func rotate{values, steps}
    return _s_rotate(values, steps)
endfunc

public func interleave{left, right}
    return _s_interleave(left, right)
endfunc

public func flatten_deep{values}
    return _s_flatten_deep(values)
endfunc

public func repeat{value, count}
    return _s_repeat(value, count)
endfunc

public func index_of{values, item}
    return _s_index_of(values, item)
endfunc

public func indices_of{values, item}
    return _s_indices_of(values, item)
endfunc

public func min_index{values}
    return _s_min_index(values)
endfunc

public func max_index{values}
    return _s_max_index(values)
endfunc

public func range_list{start, stop, step=1}
    return _s_range_list(start, stop, step)
endfunc

public func linspace{start, stop, count}
    return _s_linspace(start, stop, count)
endfunc

public func combinations{values, size}
    return _s_combinations(values, size)
endfunc

public func permutations{values, size?}
    return _s_permutations(values, size)
endfunc

public func cartesian{left, right}
    return _s_cartesian(left, right)
endfunc

public func dedupe{values}
    return _s_dedupe(values)
endfunc

public func split_at{values, index}
    return _s_split_at(values, index)
endfunc
