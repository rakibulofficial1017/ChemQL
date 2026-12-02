// tables — Work with tables stored as lists of dictionaries (rows), e.g. from read_csv. (ChemQL standard library)

[[[
def _t_rows(rows):
    if not isinstance(rows, (list, tuple)) or not all(isinstance(r, dict) for r in rows):
        raise ValueError("rows must be a list of dictionaries.")
    return list(rows)

def _t_parse_csv(text, delimiter=","):
    """Parse CSV text (with a header row) into a list of dictionaries."""
    import csv
    import io
    if not isinstance(text, str):
        raise ValueError("text must be text.")
    return [dict(row) for row in csv.DictReader(io.StringIO(text), delimiter=delimiter)]

def _t_to_csv(rows, delimiter=","):
    """Turn rows into CSV text with a header line."""
    import csv
    import io
    rows = _t_rows(rows)
    names = []
    for row in rows:
        for name in row:
            if name not in names:
                names.append(name)
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=names, delimiter=delimiter, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()

def _t_columns(rows):
    """Column names in order of first appearance."""
    names = []
    for row in _t_rows(rows):
        for name in row:
            if name not in names:
                names.append(name)
    return names

def _t_column(rows, name):
    """All values in one column."""
    rows = _t_rows(rows)
    missing = [i for i, row in enumerate(rows) if name not in row]
    if missing:
        raise ValueError("Column " + repr(name) + " is missing from row " + str(missing[0]) + ".")
    return [row[name] for row in rows]

def _t_select(rows, *names):
    """Keep only the named columns."""
    return [{name: row[name] for name in names if name in row} for row in _t_rows(rows)]

def _t_where(rows, name, value):
    """Rows where a column equals a value."""
    return [row for row in _t_rows(rows) if row.get(name) == value]

def _t_sort_rows(rows, name, descending=False):
    """Sort rows by a column."""
    return sorted(_t_rows(rows), key=lambda row: row[name], reverse=bool(descending))

def _t_group_by(rows, name):
    """Group rows into a dictionary keyed by a column's values."""
    groups = {}
    for row in _t_rows(rows):
        groups.setdefault(row.get(name), []).append(row)
    return groups

def _t_unique_values(rows, name):
    """Distinct values in a column, in order of appearance."""
    seen = []
    for row in _t_rows(rows):
        if name in row and row[name] not in seen:
            seen.append(row[name])
    return seen

def _t_add_column(rows, name, values):
    """Return new rows with an extra column filled from a list."""
    rows = _t_rows(rows)
    if len(values) != len(rows):
        raise ValueError("values must have one entry per row.")
    return [dict(row, **{name: value}) for row, value in zip(rows, values)]

def _t_to_matrix(rows, *names):
    """Rows as lists of values (for the named columns, or all columns)."""
    rows = _t_rows(rows)
    names = list(names) or _t_columns(rows)
    return [[row.get(name) for name in names] for row in rows]
]]]

public func parse_csv{text, delimiter=','}
    return _t_parse_csv(text, delimiter)
endfunc

public func to_csv{rows, delimiter=','}
    return _t_to_csv(rows, delimiter)
endfunc

public func columns{rows}
    return _t_columns(rows)
endfunc

public func column{rows, name}
    return _t_column(rows, name)
endfunc

public func select
    return _t_select(*arguments)
endfunc

public func where{rows, name, value}
    return _t_where(rows, name, value)
endfunc

public func sort_rows{rows, name, descending=False}
    return _t_sort_rows(rows, name, descending)
endfunc

public func group_by{rows, name}
    return _t_group_by(rows, name)
endfunc

public func unique_values{rows, name}
    return _t_unique_values(rows, name)
endfunc

public func add_column{rows, name, values}
    return _t_add_column(rows, name, values)
endfunc

public func to_matrix
    return _t_to_matrix(*arguments)
endfunc
