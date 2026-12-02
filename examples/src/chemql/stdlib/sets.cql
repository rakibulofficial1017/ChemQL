// sets — Set operations on lists. Order of first appearance is kept and duplicates are removed. (ChemQL standard library)

[[[
def _st_list(values, name="values"):
    if isinstance(values, (str, bytes)) or not hasattr(values, "__iter__"):
        raise ValueError(name + " must be a list.")
    out = []
    for item in values:
        if item not in out:
            out.append(item)
    return out

def _st_unique_of(values):
    """Remove duplicates, keeping order."""
    return _st_list(values)

def _st_union(*lists):
    """Items that appear in any list."""
    out = []
    for values in lists:
        for item in _st_list(values):
            if item not in out:
                out.append(item)
    return out

def _st_intersection(*lists):
    """Items that appear in every list."""
    if not lists:
        raise ValueError("Give at least one list.")
    rest = [_st_list(v) for v in lists[1:]]
    return [item for item in _st_list(lists[0]) if all(item in other for other in rest)]

def _st_difference(first_values, second_values):
    """Items in the first list but not the second."""
    other = _st_list(second_values, "second_values")
    return [item for item in _st_list(first_values, "first_values") if item not in other]

def _st_symmetric_difference(first_values, second_values):
    """Items in exactly one of the two lists."""
    a, b = _st_list(first_values, "first_values"), _st_list(second_values, "second_values")
    return [x for x in a if x not in b] + [x for x in b if x not in a]

def _st_is_subset(candidate, whole):
    """True if every item of candidate is in whole."""
    whole_items = _st_list(whole, "whole")
    return all(item in whole_items for item in _st_list(candidate, "candidate"))

def _st_is_superset(whole, candidate):
    """True if whole contains every item of candidate."""
    return _st_is_subset(candidate, whole)

def _st_is_disjoint(first_values, second_values):
    """True if the lists share no items."""
    return not _st_intersection(first_values, second_values)

def _st_jaccard(first_values, second_values):
    """Overlap between two lists: shared items divided by all items (0 to 1)."""
    union = _st_union(first_values, second_values)
    return 1.0 if not union else len(_st_intersection(first_values, second_values)) / len(union)

def _st_powerset(values):
    """Every subset of a list (up to 16 items)."""
    import itertools
    items = _st_list(values)
    if len(items) > 16:
        raise ValueError("powerset is limited to 16 items.")
    return [list(c) for size in range(len(items) + 1) for c in itertools.combinations(items, size)]

def _st_contains_all(values, *items):
    """True if the list contains every given item."""
    collection = list(values)
    return all(item in collection for item in items)
]]]

public func unique_of{values}
    return _st_unique_of(values)
endfunc

public func union
    return _st_union(*arguments)
endfunc

public func intersection
    return _st_intersection(*arguments)
endfunc

public func difference{first_values, second_values}
    return _st_difference(first_values, second_values)
endfunc

public func symmetric_difference{first_values, second_values}
    return _st_symmetric_difference(first_values, second_values)
endfunc

public func is_subset{candidate, whole}
    return _st_is_subset(candidate, whole)
endfunc

public func is_superset{whole, candidate}
    return _st_is_superset(whole, candidate)
endfunc

public func is_disjoint{first_values, second_values}
    return _st_is_disjoint(first_values, second_values)
endfunc

public func jaccard{first_values, second_values}
    return _st_jaccard(first_values, second_values)
endfunc

public func powerset{values}
    return _st_powerset(values)
endfunc

public func contains_all
    return _st_contains_all(*arguments)
endfunc
