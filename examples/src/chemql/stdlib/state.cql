// state — Lightweight mutable state: atoms (single values) and stores (key-value).
// Atoms are thread-safe. Requires lambda support (fn{...}). (ChemQL standard library)

[[[
import threading as _st_threading

class _ChemQLAtom:
    def __init__(self, value, validator=None):
        self._lock = _st_threading.Lock()
        self._value = value
        self._validator = validator
        self._watchers = []

    def deref(self):
        with self._lock:
            return self._value

    def reset(self, new_value):
        with self._lock:
            if self._validator and not self._validator(new_value):
                raise ValueError("New value failed the validator.")
            old, self._value = self._value, new_value
        for w in self._watchers:
            try: w(old, new_value)
            except Exception: pass
        return new_value

    def swap(self, f, *extra):
        with self._lock:
            new_value = f(self._value, *extra)
            if self._validator and not self._validator(new_value):
                raise ValueError("New value failed the validator.")
            old, self._value = self._value, new_value
        for w in self._watchers:
            try: w(old, new_value)
            except Exception: pass
        return new_value

    def add_watcher(self, f):
        self._watchers.append(f)

    def remove_watcher(self, f):
        self._watchers = [w for w in self._watchers if w is not f]


class _ChemQLStore:
    def __init__(self, initial=None):
        self._lock = _st_threading.Lock()
        self._data = dict(initial or {})
        self._watchers = []

    def get(self, key, default=None):
        with self._lock:
            return self._data.get(key, default)

    def get_all(self):
        with self._lock:
            return dict(self._data)

    def set(self, key, value):
        with self._lock:
            old = dict(self._data)
            self._data[key] = value
            new = dict(self._data)
        for w in self._watchers:
            try: w(old, new, key)
            except Exception: pass
        return value

    def update(self, mapping):
        with self._lock:
            old = dict(self._data)
            self._data.update(mapping)
            new = dict(self._data)
        for w in self._watchers:
            try: w(old, new, None)
            except Exception: pass
        return new

    def delete(self, key):
        with self._lock:
            old = dict(self._data)
            existed = key in self._data
            self._data.pop(key, None)
            new = dict(self._data)
        if existed:
            for w in self._watchers:
                try: w(old, new, key)
                except Exception: pass
        return existed

    def add_watcher(self, f):
        self._watchers.append(f)

    def remove_watcher(self, f):
        self._watchers = [w for w in self._watchers if w is not f]


# --- helpers that the public func bodies delegate to ---
# (func bodies must not contain bare Python `if`/`for`/`while` since those
# are interpreted as ChemQL block headers when they appear inside [ ... ])

def _st_require_atom(a, fn_name):
    if not isinstance(a, _ChemQLAtom):
        raise ValueError(fn_name + ": first argument must be an atom created with state::atom{...}.")

def _st_require_store(s, fn_name):
    if not isinstance(s, _ChemQLStore):
        raise ValueError(fn_name + ": first argument must be a store created with state::store{...}.")

def _st_require_target(t, fn_name):
    if not isinstance(t, (_ChemQLAtom, _ChemQLStore)):
        raise ValueError(fn_name + ": first argument must be an atom or a store.")

def _st_deref(a):
    _st_require_atom(a, "state::deref")
    return a.deref()

def _st_reset_atom(a, value):
    _st_require_atom(a, "state::reset_atom")
    return a.reset(value)

def _st_swap(a, f):
    _st_require_atom(a, "state::swap")
    return a.swap(f)

def _st_watch(target, handler):
    _st_require_target(target, "state::watch")
    target.add_watcher(handler)
    return handler

def _st_unwatch(target, handler):
    _st_require_target(target, "state::unwatch")
    target.remove_watcher(handler)

def _st_store_get(s, key, default):
    _st_require_store(s, "state::store_get")
    return s.get(key, default)

def _st_store_set(s, key, value):
    _st_require_store(s, "state::store_set")
    return s.set(key, value)

def _st_store_update(s, mapping):
    _st_require_store(s, "state::store_update")
    return s.update(mapping)

def _st_store_delete(s, key):
    _st_require_store(s, "state::store_delete")
    return s.delete(key)

def _st_store_all(s):
    _st_require_store(s, "state::store_all")
    return s.get_all()

def _st_computed(f, atoms):
    return f(*[a.deref() for a in atoms])
]]]

public func atom{initial, validator?}
    return _ChemQLAtom(initial, validator)
endfunc

public func deref{a}
    return _st_deref(a)
endfunc

public func reset_atom{a, value}
    return _st_reset_atom(a, value)
endfunc

public func swap{a, f}
    return _st_swap(a, f)
endfunc

public func watch{target, handler}
    return _st_watch(target, handler)
endfunc

public func unwatch{target, handler}
    _st_unwatch(target, handler)
    return None
endfunc

public func store{initial?}
    return _ChemQLStore(initial)
endfunc

public func store_get{s, key, default?}
    return _st_store_get(s, key, default)
endfunc

public func store_set{s, key, value}
    return _st_store_set(s, key, value)
endfunc

public func store_update{s, mapping}
    return _st_store_update(s, mapping)
endfunc

public func store_delete{s, key}
    return _st_store_delete(s, key)
endfunc

public func store_all{s}
    return _st_store_all(s)
endfunc

public func computed{f, atoms}
    return _st_computed(f, atoms)
endfunc
