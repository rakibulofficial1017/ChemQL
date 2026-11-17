// maps — Dictionary helpers: merge, invert, pick, nested get/set, flatten. (ChemQL standard library)

[[[
def _m_dict(mapping, name="mapping"):
    if not isinstance(mapping, dict):
        raise ValueError(name + " must be a dictionary.")
    return mapping

def _m_keys(mapping):
    """List of keys."""
    return list(_m_dict(mapping).keys())

def _m_values(mapping):
    """List of values."""
    return list(_m_dict(mapping).values())

def _m_pairs(mapping):
    """List of [key, value] pairs."""
    return [[k, v] for k, v in _m_dict(mapping).items()]

def _m_from_pairs(entries):
    """Dictionary from a list of [key, value] pairs."""
    try:
        return {k: v for k, v in entries}
    except (TypeError, ValueError) as exc:
        raise ValueError("pairs must be a list of [key, value] pairs.") from exc

def _m_size(mapping):
    """Number of entries."""
    return len(_m_dict(mapping))

def _m_has_key(mapping, key):
    """True if the key exists."""
    return key in _m_dict(mapping)

def _m_get_or(mapping, key, default=None):
    """Value for key, or default if missing."""
    return _m_dict(mapping).get(key, default)

def _m_merge(*mappings):
    """Combine dictionaries; later ones win."""
    out = {}
    for mapping in mappings:
        out.update(_m_dict(mapping))
    return out

def _m_invert(mapping):
    """Swap keys and values."""
    inverted = {}
    for k, v in _m_dict(mapping).items():
        if v in inverted:
            raise ValueError("Values are not unique, cannot invert.")
        inverted[v] = k
    return inverted

def _m_pick(mapping, *names):
    """A copy with only the given keys."""
    return {k: v for k, v in _m_dict(mapping).items() if k in names}

def _m_omit(mapping, *names):
    """A copy without the given keys."""
    return {k: v for k, v in _m_dict(mapping).items() if k not in names}

def _m_sort_by_key(mapping, descending=False):
    """A copy ordered by key."""
    return dict(sorted(_m_dict(mapping).items(), key=lambda kv: kv[0], reverse=bool(descending)))

def _m_sort_by_value(mapping, descending=False):
    """A copy ordered by value."""
    return dict(sorted(_m_dict(mapping).items(), key=lambda kv: kv[1], reverse=bool(descending)))

def _m_path_parts(path):
    if isinstance(path, (list, tuple)):
        return list(path)
    if not isinstance(path, str) or not path:
        raise ValueError("path must be text such as 'a.b.0' or a list of keys.")
    return path.split(".")

def _m_step(container, part):
    if isinstance(container, dict):
        if part in container:
            return container[part]
        if isinstance(part, str) and part.lstrip("-").isdigit() and int(part) in container:
            return container[int(part)]
        raise KeyError(part)
    if isinstance(container, (list, tuple)):
        return container[int(part)]
    raise KeyError(part)

def _m_deep_get(mapping, path, default=None):
    """Read a nested value using a dotted path such as 'a.b.0'."""
    current = mapping
    for part in _m_path_parts(path):
        try:
            current = _m_step(current, part)
        except (KeyError, IndexError, ValueError, TypeError):
            return default
    return current

def _m_deep_set(mapping, path, value):
    """A copy with a nested value set by dotted path (missing levels are created)."""
    import copy
    result = copy.deepcopy(_m_dict(mapping))
    parts = _m_path_parts(path)
    current = result
    for part in parts[:-1]:
        if isinstance(current, dict):
            if part not in current or not isinstance(current[part], (dict, list)):
                current[part] = {}
            current = current[part]
        else:
            current = current[int(part)]
    last = parts[-1]
    if isinstance(current, list):
        current[int(last)] = value
    else:
        current[last] = value
    return result

def _m_flatten_keys(mapping, separator="."):
    """Turn nested dictionaries into one level with joined keys."""
    out = {}

    def walk(prefix, node):
        if isinstance(node, dict) and node:
            for k, v in node.items():
                walk(prefix + separator + str(k) if prefix else str(k), v)
        else:
            out[prefix] = node

    walk("", _m_dict(mapping))
    return out

def _m_unflatten_keys(mapping, separator="."):
    """Undo flatten_keys: split keys on the separator into nested dictionaries."""
    result = {}
    for key, value in _m_dict(mapping).items():
        parts = str(key).split(separator)
        current = result
        for part in parts[:-1]:
            current = current.setdefault(part, {})
        current[parts[-1]] = value
    return result

def _m_count_values(items):
    """Dictionary of how many times each item appears in a list."""
    out = {}
    for item in items:
        out[item] = out.get(item, 0) + 1
    return out
]]]

public func keys{mapping}
    return _m_keys(mapping)
endfunc

public func values{mapping}
    return _m_values(mapping)
endfunc

public func pairs{mapping}
    return _m_pairs(mapping)
endfunc

public func from_pairs{entries}
    return _m_from_pairs(entries)
endfunc

public func size{mapping}
    return _m_size(mapping)
endfunc

public func has_key{mapping, key}
    return _m_has_key(mapping, key)
endfunc

public func get_or{mapping, key, default?}
    return _m_get_or(mapping, key, default)
endfunc

public func merge
    return _m_merge(*arguments)
endfunc

public func invert{mapping}
    return _m_invert(mapping)
endfunc

public func pick
    return _m_pick(*arguments)
endfunc

public func omit
    return _m_omit(*arguments)
endfunc

public func sort_by_key{mapping, descending=False}
    return _m_sort_by_key(mapping, descending)
endfunc

public func sort_by_value{mapping, descending=False}
    return _m_sort_by_value(mapping, descending)
endfunc

public func deep_get{mapping, path, default?}
    return _m_deep_get(mapping, path, default)
endfunc

public func deep_set{mapping, path, value}
    return _m_deep_set(mapping, path, value)
endfunc

public func flatten_keys{mapping, separator='.'}
    return _m_flatten_keys(mapping, separator)
endfunc

public func unflatten_keys{mapping, separator='.'}
    return _m_unflatten_keys(mapping, separator)
endfunc

public func count_values{items}
    return _m_count_values(items)
endfunc
