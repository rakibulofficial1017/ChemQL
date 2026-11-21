// iter — Lazy-style iteration: generate, unfold, cycle, batch processing, pipeline helpers.
// All output is a plain list. Requires lambda support (fn{...}). (ChemQL standard library)

[[[
def _it_callable(value, name="f"):
    if not callable(value):
        raise ValueError(name + " must be a function.")
    return value

def _it_list(values, name="values"):
    if isinstance(values, (str, bytes)) or not hasattr(values, "__iter__"):
        raise ValueError(name + " must be a list.")
    return list(values)

def _it_count(n, name="n"):
    if int(n) != n or n < 0:
        raise ValueError(name + " must be a non-negative integer.")
    return int(n)

def _it_generate(f, seed, count):
    result, current = [], seed
    for _ in range(_it_count(count)):
        result.append(current)
        current = _it_callable(f)(current)
    return result

def _it_generate_while(f, seed, predicate):
    _it_callable(f, "f"); _it_callable(predicate, "predicate")
    result, current = [], seed
    while predicate(current) and len(result) < 100_000:
        result.append(current)
        current = f(current)
    return result

def _it_unfold(f, seed, count):
    result, _state = [], seed
    for _ in range(_it_count(count)):
        step = _it_callable(f)(_state)
        if step is None:
            break
        result.append(step[0])
        _state = step[1]
    return result

def _it_tabulate(f, count, start=0):
    return [_it_callable(f)(start + i) for i in range(_it_count(count))]

def _it_cycle(values, count):
    items = _it_list(values)
    if not items:
        raise ValueError("values must not be empty.")
    n = _it_count(count)
    return [items[i % len(items)] for i in range(n)]

def _it_enumerate_list(values, start=0):
    return [[start + i, v] for i, v in enumerate(_it_list(values))]

def _it_sliding_reduce(f, values, window):
    items = _it_list(values)
    func = _it_callable(f)
    w = _it_count(window, "window")
    if w < 1:
        raise ValueError("window must be at least 1.")
    result = []
    for i in range(len(items) - w + 1):
        acc = items[i]
        for item in items[i + 1:i + w]:
            acc = func(acc, item)
        result.append(acc)
    return result

def _it_batch_map(f, values, size):
    items = _it_list(values)
    s = _it_count(size, "size")
    if s < 1:
        raise ValueError("size must be at least 1.")
    return [_it_callable(f)(items[i:i + s]) for i in range(0, len(items), s)]

def _it_expand(f, values):
    result = []
    for item in _it_list(values):
        part = _it_callable(f)(item)
        if isinstance(part, (list, tuple)):
            result.extend(part)
        else:
            result.append(part)
    return result

def _it_run_length(values):
    items = _it_list(values)
    if not items:
        return []
    result = [[items[0], 1]]
    for item in items[1:]:
        if item == result[-1][0]:
            result[-1][1] += 1
        else:
            result.append([item, 1])
    return result

def _it_run_length_decode(runs):
    result = []
    for run in _it_list(runs, "runs"):
        result.extend([run[0]] * int(run[1]))
    return result

def _it_tee(f, values):
    items = _it_list(values)
    for item in items:
        _it_callable(f)(item)
    return items

def _it_indexed_filter(f, values):
    return [[i, v] for i, v in enumerate(_it_list(values)) if _it_callable(f)(i, v)]

def _it_apply_n(f, value, n):
    for _ in range(_it_count(n)):
        value = _it_callable(f)(value)
    return value

def _it_chain(lists):
    result = []
    for item in _it_list(lists, "lists"):
        result.extend(_it_list(item))
    return result

def _it_distinct_by(f, values):
    seen, result = [], []
    for item in _it_list(values):
        key = _it_callable(f)(item)
        if key not in seen:
            seen.append(key)
            result.append(item)
    return result

def _it_split_by(f, values):
    groups, current = [], []
    for item in _it_list(values):
        if _it_callable(f)(item):
            groups.append(current)
            current = []
        else:
            current.append(item)
    groups.append(current)
    return groups

def _it_window_map(f, values, size):
    items = _it_list(values)
    s = _it_count(size, "size")
    if s < 1:
        raise ValueError("size must be at least 1.")
    return [_it_callable(f)(items[i:i + s]) for i in range(len(items) - s + 1)]

def _it_zip_map(keys, values):
    return dict(zip(_it_list(keys, "keys"), _it_list(values, "values")))
]]]

public func generate{f, seed, count}
    return _it_generate(f, seed, count)
endfunc

public func generate_while{f, seed, predicate}
    return _it_generate_while(f, seed, predicate)
endfunc

public func unfold{f, seed, count}
    return _it_unfold(f, seed, count)
endfunc

public func tabulate{f, count, start=0}
    return _it_tabulate(f, count, start)
endfunc

public func cycle{values, count}
    return _it_cycle(values, count)
endfunc

public func zip_map{keys, values}
    return _it_zip_map(keys, values)
endfunc

public func enumerate_list{values, start=0}
    return _it_enumerate_list(values, start)
endfunc

public func sliding_reduce{f, values, window}
    return _it_sliding_reduce(f, values, window)
endfunc

public func batch_map{f, values, size}
    return _it_batch_map(f, values, size)
endfunc

public func expand{f, values}
    return _it_expand(f, values)
endfunc

public func run_length{values}
    return _it_run_length(values)
endfunc

public func run_length_decode{runs}
    return _it_run_length_decode(runs)
endfunc

public func tee{f, values}
    return _it_tee(f, values)
endfunc

public func indexed_filter{f, values}
    return _it_indexed_filter(f, values)
endfunc

public func apply_n{f, value, n}
    return _it_apply_n(f, value, n)
endfunc

public func chain{lists}
    return _it_chain(lists)
endfunc

public func distinct_by{f, values}
    return _it_distinct_by(f, values)
endfunc

public func split_by{f, values}
    return _it_split_by(f, values)
endfunc

public func window_map{f, values, size}
    return _it_window_map(f, values, size)
endfunc
