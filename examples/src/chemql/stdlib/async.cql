// async — Concurrent execution with threads: map a function over a list in parallel,
// race functions to completion, and run tasks with timeouts.
// Requires lambda support (fn{...}). (ChemQL standard library)

[[[
def _as_callable(value, name="f"):
    if not callable(value):
        raise ValueError(name + " must be a function.")
    return value

def _as_list(values, name="values"):
    if isinstance(values, (str, bytes)) or not hasattr(values, "__iter__"):
        raise ValueError(name + " must be a list.")
    return list(values)

def _as_parallel_map(f, values, workers=None):
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(f, values))

def _as_parallel_filter(f, values, workers=None):
    from concurrent.futures import ThreadPoolExecutor
    items = _as_list(values)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        flags = list(pool.map(f, items))
    return [item for item, flag in zip(items, flags) if flag]

def _as_run_all(functions):
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=len(functions)) as pool:
        futures = [pool.submit(func) for func in functions]
        return [f.result() for f in futures]

def _as_race(functions, timeout=None):
    from concurrent.futures import ThreadPoolExecutor, FIRST_COMPLETED, wait
    with ThreadPoolExecutor(max_workers=len(functions)) as pool:
        futures = {pool.submit(func): func for func in functions}
        done, _ = wait(futures.keys(), timeout=timeout, return_when=FIRST_COMPLETED)
        if not done:
            raise TimeoutError("No function finished within the timeout.")
        return next(iter(done)).result()

def _as_with_timeout(f, timeout):
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(f)
        try:
            return future.result(timeout=timeout)
        except Exception:
            raise TimeoutError("Function did not finish within " + str(timeout) + " seconds.")

def _as_parallel_map_indexed(f, values, workers=None):
    from concurrent.futures import ThreadPoolExecutor
    items = _as_list(values)
    pairs = list(enumerate(items))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(lambda p: f(p[0], p[1]), pairs))

def _as_timed(f):
    import time
    start = time.perf_counter()
    result = _as_callable(f)()
    return [result, time.perf_counter() - start]
]]]

public func parallel_map{f, values, workers=None}
    return _as_parallel_map(_as_callable(f), _as_list(values), workers)
endfunc

public func parallel_filter{f, values, workers=None}
    return _as_parallel_filter(_as_callable(f), _as_list(values), workers)
endfunc

public func run_all{functions}
    return _as_run_all([_as_callable(f) for f in _as_list(functions, "functions")])
endfunc

public func race{functions, timeout=None}
    return _as_race([_as_callable(f) for f in _as_list(functions, "functions")], timeout)
endfunc

public func with_timeout{f, timeout}
    return _as_with_timeout(_as_callable(f), timeout)
endfunc

public func parallel_map_indexed{f, values, workers=None}
    return _as_parallel_map_indexed(_as_callable(f), _as_list(values), workers)
endfunc

public func timed{f}
    return _as_timed(f)
endfunc

public func parallel_all{f, values, workers=None}
    return all(_as_parallel_map(_as_callable(f), _as_list(values), workers))
endfunc

public func parallel_any{f, values, workers=None}
    return any(_as_parallel_map(_as_callable(f), _as_list(values), workers))
endfunc
