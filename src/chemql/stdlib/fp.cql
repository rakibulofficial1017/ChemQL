// fp — Functional programming: map, filter, reduce, compose, pipe, and more.
// Requires lambda support (fn{...}). (ChemQL standard library)

[[[
def _fp_callable(value, name="f"):
    if not callable(value):
        raise ValueError(name + " must be a function.")
    return value

def _fp_list(values, name="values"):
    if isinstance(values, (str, bytes)) or not hasattr(values, "__iter__"):
        raise ValueError(name + " must be a list.")
    return list(values)

def _fp_map(f, values):
    return [_fp_callable(f)(item) for item in _fp_list(values)]

def _fp_filter(f, values):
    return [item for item in _fp_list(values) if _fp_callable(f)(item)]

def _fp_reject(f, values):
    return [item for item in _fp_list(values) if not _fp_callable(f)(item)]

def _fp_reduce(f, values, initial=None):
    items = _fp_list(values, "values")
    func = _fp_callable(f)
    if initial is None:
        if not items:
            raise ValueError("reduce on an empty list requires an initial value.")
        acc = items[0]
        for item in items[1:]:
            acc = func(acc, item)
    else:
        acc = initial
        for item in items:
            acc = func(acc, item)
    return acc

def _fp_flat_map(f, values):
    result = []
    for item in _fp_list(values):
        part = _fp_callable(f)(item)
        if isinstance(part, (list, tuple)):
            result.extend(part)
        else:
            result.append(part)
    return result

def _fp_zip_with(f, left, right):
    return [_fp_callable(f)(a, b) for a, b in zip(_fp_list(left, "left"), _fp_list(right, "right"))]

def _fp_count_by(f, values):
    counts = {}
    for item in _fp_list(values):
        key = str(_fp_callable(f)(item))
        counts[key] = counts.get(key, 0) + 1
    return counts

def _fp_group_by(f, values):
    groups = {}
    for item in _fp_list(values):
        key = str(_fp_callable(f)(item))
        groups.setdefault(key, []).append(item)
    return groups

def _fp_sort_by(f, values, descending=False):
    return sorted(_fp_list(values), key=_fp_callable(f), reverse=bool(descending))

def _fp_min_by(f, values):
    items = _fp_list(values, "values")
    if not items:
        raise ValueError("values must not be empty.")
    return min(items, key=_fp_callable(f))

def _fp_max_by(f, values):
    items = _fp_list(values, "values")
    if not items:
        raise ValueError("values must not be empty.")
    return max(items, key=_fp_callable(f))

def _fp_find(f, values, default=None):
    for item in _fp_list(values):
        if _fp_callable(f)(item):
            return item
    return default

def _fp_find_index(f, values):
    for i, item in enumerate(_fp_list(values)):
        if _fp_callable(f)(item):
            return i
    return -1

def _fp_partition(f, values):
    yes, no = [], []
    for item in _fp_list(values):
        (yes if _fp_callable(f)(item) else no).append(item)
    return [yes, no]

def _fp_all(f, values):
    _all = __builtins__["all"] if isinstance(__builtins__, dict) else __builtins__.all
    return _all(_fp_callable(f)(item) for item in _fp_list(values))

def _fp_any(f, values):
    _any = __builtins__["any"] if isinstance(__builtins__, dict) else __builtins__.any
    return _any(_fp_callable(f)(item) for item in _fp_list(values))

def _fp_none(f, values):
    _any = __builtins__["any"] if isinstance(__builtins__, dict) else __builtins__.any
    return not _any(_fp_callable(f)(item) for item in _fp_list(values))

def _fp_take_while(f, values):
    result = []
    for item in _fp_list(values):
        if not _fp_callable(f)(item):
            break
        result.append(item)
    return result

def _fp_drop_while(f, values):
    items = _fp_list(values)
    func = _fp_callable(f)
    i = 0
    while i < len(items) and func(items[i]):
        i += 1
    return items[i:]

def _fp_compose(f, g):
    _fp_callable(f, "f")
    _fp_callable(g, "g")
    return lambda *args, _f=f, _g=g, **kwargs: _f(_g(*args, **kwargs))

def _fp_pipe(value, functions):
    result = value
    for func in _fp_list(functions, "functions"):
        result = _fp_callable(func)(result)
    return result

def _fp_apply(f, args):
    return _fp_callable(f)(*_fp_list(args, "args"))

def _fp_apply_map(f, rows):
    return [_fp_callable(f)(*_fp_list(row, "row")) for row in _fp_list(rows, "rows")]

def _fp_memoize(f):
    cache = {}
    _f = _fp_callable(f)
    def memoized(*args):
        if args not in cache:
            cache[args] = _f(*args)
        return cache[args]
    return memoized

def _fp_flip(f):
    _fp_callable(f, "f")
    return lambda a, b, _f=f: _f(b, a)

def _fp_juxt(functions, value):
    return [_fp_callable(func)(value) for func in _fp_list(functions, "functions")]

def _fp_iterate(f, seed, count):
    result, current = [], seed
    for _ in range(int(count)):
        result.append(current)
        current = _fp_callable(f)(current)
    return result

def _fp_scan(f, values, initial=None):
    items = _fp_list(values, "values")
    func = _fp_callable(f)
    if initial is None:
        if not items:
            return []
        acc = items[0]
        result = [acc]
        for item in items[1:]:
            acc = func(acc, item)
            result.append(acc)
    else:
        acc = initial
        result = [acc]
        for item in items:
            acc = func(acc, item)
            result.append(acc)
    return result

def _fp_zip_into(f, lists):
    transposed = list(zip(*[_fp_list(l) for l in _fp_list(lists, "lists")]))
    return [_fp_callable(f)(*row) for row in transposed]
]]]

public func map{f, values}
    return _fp_map(f, values)
endfunc

public func filter{f, values}
    return _fp_filter(f, values)
endfunc

public func reject{f, values}
    return _fp_reject(f, values)
endfunc

public func reduce{f, values, initial?}
    return _fp_reduce(f, values, initial)
endfunc

public func each{f, values}
    for item in _fp_list(values):
        _fp_callable(f)(item)
    return None
endfunc

public func flat_map{f, values}
    return _fp_flat_map(f, values)
endfunc

public func zip_with{f, left, right}
    return _fp_zip_with(f, left, right)
endfunc

public func count_by{f, values}
    return _fp_count_by(f, values)
endfunc

public func group_by{f, values}
    return _fp_group_by(f, values)
endfunc

public func sort_by{f, values, descending=False}
    return _fp_sort_by(f, values, descending)
endfunc

public func min_by{f, values}
    return _fp_min_by(f, values)
endfunc

public func max_by{f, values}
    return _fp_max_by(f, values)
endfunc

public func find{f, values, default?}
    return _fp_find(f, values, default)
endfunc

public func find_index{f, values}
    return _fp_find_index(f, values)
endfunc

public func partition{f, values}
    return _fp_partition(f, values)
endfunc

public func all{f, values}
    return _fp_all(f, values)
endfunc

public func any{f, values}
    return _fp_any(f, values)
endfunc

public func none{f, values}
    return _fp_none(f, values)
endfunc

public func take_while{f, values}
    return _fp_take_while(f, values)
endfunc

public func drop_while{f, values}
    return _fp_drop_while(f, values)
endfunc

public func compose{f, g}
    return _fp_compose(f, g)
endfunc

public func pipe{value, functions}
    return _fp_pipe(value, functions)
endfunc

public func apply{f, args}
    return _fp_apply(f, args)
endfunc

public func apply_map{f, rows}
    return _fp_apply_map(f, rows)
endfunc

public func memoize{f}
    return _fp_memoize(f)
endfunc

public func constantly{value}
    return (lambda _v: lambda *args, **kwargs: _v)(value)
endfunc

public func identity{v}
    return v
endfunc

public func flip{f}
    return _fp_flip(f)
endfunc

public func juxt{functions, value}
    return _fp_juxt(functions, value)
endfunc

public func iterate{f, seed, count}
    return _fp_iterate(f, seed, count)
endfunc

public func scan{f, values, initial?}
    return _fp_scan(f, values, initial)
endfunc

public func zip_into{f, lists}
    return _fp_zip_into(f, lists)
endfunc
