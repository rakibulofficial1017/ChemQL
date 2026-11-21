// predicates — Predicate builders and combinators. All return functions that
// accept one argument. Requires lambda support (fn{...}). (ChemQL standard library)

[[[
import re as _pd_re

def _pd_callable(value, name="f"):
    if not callable(value):
        raise ValueError(name + " must be a function (a predicate).")
    return value

# Every builder uses a default-argument to bake the captured value into the lambda,
# since ChemQL function bodies are re-evaluated without the outer parameter scope.

def _pd_equals(expected):
    return lambda value, _e=expected: value == _e

def _pd_not_equals(expected):
    return lambda value, _e=expected: value != _e

def _pd_greater_than(threshold):
    return lambda value, _t=threshold: value > _t

def _pd_greater_or_equal(threshold):
    return lambda value, _t=threshold: value >= _t

def _pd_less_than(threshold):
    return lambda value, _t=threshold: value < _t

def _pd_less_or_equal(threshold):
    return lambda value, _t=threshold: value <= _t

def _pd_between(low, high):
    return lambda value, _lo=low, _hi=high: _lo <= value <= _hi

def _pd_is_in(collection):
    _c = list(collection) if not isinstance(collection, (set, frozenset, dict)) else collection
    return lambda value, _c=_c: value in _c

def _pd_not_in(collection):
    _c = list(collection) if not isinstance(collection, (set, frozenset, dict)) else collection
    return lambda value, _c=_c: value not in _c

def _pd_has_prefix(prefix):
    _p = str(prefix)
    return lambda value, _p=_p: isinstance(value, str) and value.startswith(_p)

def _pd_has_suffix(suffix):
    _s = str(suffix)
    return lambda value, _s=_s: isinstance(value, str) and value.endswith(_s)

def _pd_contains(substring):
    _sub = str(substring)
    return lambda value, _sub=_sub: _sub in str(value)

def _pd_matches(pattern):
    _pat = _pd_re.compile(str(pattern))
    return lambda value, _p=_pat: _p.fullmatch(str(value)) is not None

def _pd_is_type(type_name):
    _t = str(type_name)
    return lambda value, _t=_t: type(value).__name__ == _t

def _pd_key_satisfies(key, predicate):
    _pd_callable(predicate, "predicate")
    _k = key
    _p = predicate
    return lambda d, _k=_k, _p=_p: _p(d[_k]) if isinstance(d, dict) and _k in d else False

def _pd_has_key(key):
    _k = key
    return lambda value, _k=_k: isinstance(value, dict) and _k in value

def _pd_length_equals(n):
    _n = int(n)
    return lambda value, _n=_n: len(value) == _n

def _pd_length_at_least(n):
    _n = int(n)
    return lambda value, _n=_n: len(value) >= _n

def _pd_length_at_most(n):
    _n = int(n)
    return lambda value, _n=_n: len(value) <= _n

def _pd_not_pred(f):
    _pd_callable(f, "f")
    return lambda value, _f=f: not _f(value)

def _pd_and_pred(f, g):
    _pd_callable(f, "f"); _pd_callable(g, "g")
    return lambda value, _f=f, _g=g: _f(value) and _g(value)

def _pd_or_pred(f, g):
    _pd_callable(f, "f"); _pd_callable(g, "g")
    return lambda value, _f=f, _g=g: _f(value) or _g(value)

def _pd_all_pred(predicates):
    preds = [_pd_callable(p) for p in predicates]
    return lambda value, _ps=preds: all(p(value) for p in _ps)

def _pd_any_pred(predicates):
    preds = [_pd_callable(p) for p in predicates]
    return lambda value, _ps=preds: any(p(value) for p in _ps)
]]]

public func equals{expected}
    return _pd_equals(expected)
endfunc

public func not_equals{expected}
    return _pd_not_equals(expected)
endfunc

public func greater_than{threshold}
    return _pd_greater_than(threshold)
endfunc

public func greater_or_equal{threshold}
    return _pd_greater_or_equal(threshold)
endfunc

public func less_than{threshold}
    return _pd_less_than(threshold)
endfunc

public func less_or_equal{threshold}
    return _pd_less_or_equal(threshold)
endfunc

public func between{low, high}
    return _pd_between(low, high)
endfunc

public func is_in{collection}
    return _pd_is_in(collection)
endfunc

public func not_in{collection}
    return _pd_not_in(collection)
endfunc

public func has_prefix{prefix}
    return _pd_has_prefix(prefix)
endfunc

public func has_suffix{suffix}
    return _pd_has_suffix(suffix)
endfunc

public func contains{substring}
    return _pd_contains(substring)
endfunc

public func matches{pattern}
    return _pd_matches(pattern)
endfunc

public func is_type{type_name}
    return _pd_is_type(type_name)
endfunc

public func is_none{}
    return lambda value: value is None
endfunc

public func is_not_none{}
    return lambda value: value is not None
endfunc

public func is_truthy{}
    return lambda value: bool(value)
endfunc

public func is_falsy{}
    return lambda value: not bool(value)
endfunc

public func not_pred{f}
    return _pd_not_pred(f)
endfunc

public func and_pred{f, g}
    return _pd_and_pred(f, g)
endfunc

public func or_pred{f, g}
    return _pd_or_pred(f, g)
endfunc

public func all_pred{predicates}
    return _pd_all_pred(predicates)
endfunc

public func any_pred{predicates}
    return _pd_any_pred(predicates)
endfunc

public func key_satisfies{key, predicate}
    return _pd_key_satisfies(key, predicate)
endfunc

public func has_key{key}
    return _pd_has_key(key)
endfunc

public func length_equals{n}
    return _pd_length_equals(n)
endfunc

public func length_at_least{n}
    return _pd_length_at_least(n)
endfunc

public func length_at_most{n}
    return _pd_length_at_most(n)
endfunc
