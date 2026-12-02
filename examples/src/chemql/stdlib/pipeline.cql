// pipeline — Build and run data-transformation pipelines from named steps.
// A pipeline is a list of [name, function] pairs processed in sequence.
// Requires lambda support (fn{...}). (ChemQL standard library)

[[[
def _pl_callable(value, name="f"):
    if not callable(value):
        raise ValueError(name + " must be a function.")
    return value

def _pl_list(values, name="values"):
    if isinstance(values, (str, bytes)) or not hasattr(values, "__iter__"):
        raise ValueError(name + " must be a list.")
    return list(values)

def _pl_pipeline(steps):
    if not isinstance(steps, (list, tuple)) or not all(
        isinstance(s, (list, tuple)) and len(s) == 2 for s in steps
    ):
        raise ValueError("pipeline must be a list of [name, function] pairs.")
    return [(str(s[0]), s[1]) for s in steps]

def _pl_run(steps, data):
    result = data
    for name, func in _pl_pipeline(steps):
        try:
            result = _pl_callable(func, name)(result)
        except Exception as exc:
            raise ValueError("Step '" + name + "' failed: " + str(exc)) from exc
    return result

def _pl_run_traced(steps, data):
    result = data
    trace = []
    for name, func in _pl_pipeline(steps):
        try:
            result = _pl_callable(func, name)(result)
            trace.append({"step": name, "output": result})
        except Exception as exc:
            trace.append({"step": name, "error": str(exc)})
            break
    return {"result": result, "trace": trace}

def _pl_run_each(steps, data_list):
    return [_pl_run(steps, item) for item in _pl_list(data_list, "data_list")]

def _pl_run_parallel(pipelines, data):
    return [_pl_run(_pl_pipeline(steps), data) for steps in _pl_list(pipelines, "pipelines")]

def _pl_run_conditional(condition, if_true_steps, if_false_steps, data):
    if _pl_callable(condition)(data):
        return _pl_run(if_true_steps, data)
    return _pl_run(if_false_steps, data)

def _pl_run_while(condition, steps, data, max_iterations):
    _pl_callable(condition, "condition")
    result = data
    for _ in range(int(max_iterations)):
        if not condition(result):
            break
        result = _pl_run(steps, result)
    return result

def _pl_run_until(condition, steps, data, max_iterations):
    _pl_callable(condition, "condition")
    result = data
    for _ in range(int(max_iterations)):
        result = _pl_run(steps, result)
        if condition(result):
            break
    return result

def _pl_append_step(steps, name, f):
    return list(_pl_pipeline(steps)) + [[name, f]]

def _pl_prepend_step(steps, name, f):
    return [[name, f]] + list(_pl_pipeline(steps))

def _pl_concat(a, b):
    return list(_pl_pipeline(a)) + list(_pl_pipeline(b))

def _pl_step_names(steps):
    return [name for name, _ in _pl_pipeline(steps)]
]]]

public func step{name, f}
    return [name, f]
endfunc

public func run{steps, data}
    return _pl_run(steps, data)
endfunc

public func run_traced{steps, data}
    return _pl_run_traced(steps, data)
endfunc

public func run_each{steps, data_list}
    return _pl_run_each(steps, data_list)
endfunc

public func run_parallel{pipelines, data}
    return _pl_run_parallel(pipelines, data)
endfunc

public func run_conditional{condition, if_true_steps, if_false_steps, data}
    return _pl_run_conditional(condition, if_true_steps, if_false_steps, data)
endfunc

public func run_while{condition, steps, data, max_iterations=100}
    return _pl_run_while(condition, steps, data, max_iterations)
endfunc

public func append_step{steps, name, f}
    return _pl_append_step(steps, name, f)
endfunc

public func prepend_step{steps, name, f}
    return _pl_prepend_step(steps, name, f)
endfunc

public func concat_pipelines{a, b}
    return _pl_concat(a, b)
endfunc

public func step_names{steps}
    return _pl_step_names(steps)
endfunc

public func run_until{condition, steps, data, max_iterations=1000}
    return _pl_run_until(condition, steps, data, max_iterations)
endfunc
