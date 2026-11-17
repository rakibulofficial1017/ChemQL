// sql — SQLite made simple: connect, declare tables in one call, then insert, find, update and delete without writing SQL. (ChemQL standard library)

[[[
_SQ_CONNECTIONS = {}

_SQ_JSON_COLUMNS = {}

_SQ_IDENTIFIER = r"[A-Za-z_][A-Za-z0-9_]*"

_SQ_NOW = "(strftime('%Y-%m-%dT%H:%M:%SZ','now'))"

_SQ_TYPES = {
    "pk": "INTEGER PRIMARY KEY AUTOINCREMENT",
    "int": "INTEGER", "integer": "INTEGER", "bool": "INTEGER", "boolean": "INTEGER",
    "real": "REAL", "float": "REAL",
    "text": "TEXT", "json": "TEXT",
    "blob": "BLOB", "bytes": "BLOB",
    "timestamp": "TEXT NOT NULL DEFAULT " + _SQ_NOW,
}

_SQ_OPERATORS = {"=": "=", "==": "=", "!=": "!=", "<>": "!=", "<": "<", "<=": "<=", ">": ">", ">=": ">=",
                 "like": "LIKE", "not like": "NOT LIKE", "glob": "GLOB", "is": "IS", "is not": "IS NOT",
                 "in": "IN", "not in": "NOT IN"}

def _sq_error(exc, statement=None):
    message = str(exc)
    if statement:
        message += " (in: " + " ".join(str(statement).split())[:120] + ")"
    return ValueError("SQL error: " + message)

def _sq_ident(name, what="name"):
    import re
    if not isinstance(name, str) or not re.fullmatch(_SQ_IDENTIFIER, name):
        raise ValueError("Invalid " + what + " " + repr(name)
                         + ": use letters, digits and underscores, and do not start with a digit.")
    return '"' + name + '"'

def _sq_conn(database):
    connection = _SQ_CONNECTIONS.get(database)
    if connection is None:
        raise ValueError("No open database named " + repr(database) + ". Use sql" + "::connect{path} first.")
    return connection

def _sq_encode(value):
    import json
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value)
    return value

def _sq_params(params):
    if params is None:
        return ()
    if isinstance(params, dict):
        return {key: _sq_encode(value) for key, value in params.items()}
    if isinstance(params, (list, tuple)):
        return tuple(_sq_encode(value) for value in params)
    return (_sq_encode(params),)

def _sq_execute(connection, statement, params=()):
    import sqlite3
    if not isinstance(statement, str) or not statement.strip():
        raise ValueError("statement must be non-empty SQL text.")
    try:
        return connection.execute(statement, params)
    except (sqlite3.Error, OverflowError) as exc:
        raise _sq_error(exc, statement) from exc

def _sq_atomic(connection, work):
    if connection.in_transaction:
        return work()
    connection.execute("BEGIN")
    try:
        result = work()
    except BaseException:
        connection.execute("ROLLBACK")
        raise
    connection.execute("COMMIT")
    return result

def _sq_to_dicts(cursor, database=None, table_name=None):
    import json
    json_columns = _SQ_JSON_COLUMNS.get((database, table_name), ())
    out = []
    for row in cursor.fetchall():
        item = dict(row)
        for column in json_columns:
            value = item.get(column)
            if isinstance(value, str):
                try:
                    item[column] = json.loads(value)
                except ValueError:
                    pass
        out.append(item)
    return out

def _sq_where(where):
    if where is None or where == "*" or where == {}:
        return "", []
    if isinstance(where, (list, tuple)):
        if len(where) not in (1, 2) or not isinstance(where[0], str):
            raise ValueError('where list must be [condition, params], e.g. ["age > ? AND name LIKE ?", [18, "A%"]].')
        extra = where[1] if len(where) == 2 else []
        if not isinstance(extra, (list, tuple)):
            extra = [extra]
        return " WHERE " + where[0], [_sq_encode(p) for p in extra]
    if not isinstance(where, dict):
        raise ValueError("where must be a dictionary, a [condition, params] list, or \"*\" for all rows.")
    parts, params = [], []
    for key, value in where.items():
        column, _, operator_text = str(key).strip().partition(" ")
        quoted = _sq_ident(column, "column")
        operator_text = operator_text.strip().casefold()
        if not operator_text:
            operator_text = "in" if isinstance(value, (list, tuple)) else "="
        if operator_text not in _SQ_OPERATORS:
            raise ValueError("Unknown operator " + repr(operator_text) + ". Use one of: "
                             + ", ".join(sorted(_SQ_OPERATORS)) + ".")
        sql_operator = _SQ_OPERATORS[operator_text]
        if sql_operator in ("IN", "NOT IN"):
            if not isinstance(value, (list, tuple)):
                raise ValueError("'" + operator_text + "' needs a list of values.")
            if not value:
                parts.append("0" if sql_operator == "IN" else "1")
            else:
                parts.append(quoted + " " + sql_operator + " (" + ", ".join("?" for _ in value) + ")")
                params.extend(_sq_encode(v) for v in value)
        elif value is None and sql_operator in ("=", "IS"):
            parts.append(quoted + " IS NULL")
        elif value is None and sql_operator in ("!=", "IS NOT"):
            parts.append(quoted + " IS NOT NULL")
        else:
            parts.append(quoted + " " + sql_operator + " ?")
            params.append(_sq_encode(value))
    return " WHERE " + " AND ".join(parts), params

def _sq_require_where(where):
    if where is None or where == {}:
        raise ValueError('Refusing to change every row. Pass a where condition, or "*" to confirm you mean all rows.')
    return _sq_where(where)

def _sq_order(order_by):
    if order_by is None:
        return ""
    items = [order_by] if isinstance(order_by, str) else list(order_by)
    parts = []
    for item in items:
        label = str(item).strip()
        direction = "ASC"
        if label.startswith("-"):
            direction, label = "DESC", label[1:].strip()
        elif label.casefold().endswith(" desc"):
            direction, label = "DESC", label[:-5].strip()
        elif label.casefold().endswith(" asc"):
            label = label[:-4].strip()
        parts.append(_sq_ident(label, "column") + " " + direction)
    return " ORDER BY " + ", ".join(parts) if parts else ""

def _sq_limit(limit, offset=0):
    if limit is None:
        if offset:
            raise ValueError("offset needs a limit.")
        return ""
    for value in (limit, offset):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or int(value) != value or value < 0:
            raise ValueError("limit and offset must be non-negative integers.")
    return " LIMIT " + str(int(limit)) + (" OFFSET " + str(int(offset)) if offset else "")

def _sq_literal(token):
    import re
    value = token.strip()
    lowered = value.casefold()
    if lowered == "true":
        return "1"
    if lowered == "false":
        return "0"
    if lowered == "null":
        return "NULL"
    if lowered == "now":
        return _SQ_NOW
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return "'" + value[1:-1].replace("'", "''") + "'"
    if re.fullmatch(r"[-+]?\d+(?:\.\d*)?(?:[eE][-+]?\d+)?", value) or value.startswith("("):
        return value
    return "'" + value.replace("'", "''") + "'"

def _sq_column_sql(column, spec):
    import re
    definition = "text" if spec is None or not str(spec).strip() else str(spec).strip()
    first, _, rest = definition.partition(" ")
    base = _SQ_TYPES.get(first.casefold())
    modifiers = rest if base is not None else definition
    modifiers = re.sub(r"\brequired\b", "NOT NULL", modifiers, flags=re.IGNORECASE)
    modifiers = re.sub(
        r"\bdefault=('[^']*'|\"[^\"]*\"|\([^)]*\)|\S+)",
        lambda match: "DEFAULT " + _sq_literal(match.group(1)), modifiers, flags=re.IGNORECASE)
    sql_text = (base + " " + modifiers).strip() if base is not None else modifiers
    return sql_text, first.casefold() == "json"

def _sq_create_sql(table_name, definition):
    columns, extras, json_columns = [], [], set()
    for name, spec in definition.items():
        if name in ("_unique", "_primary_key", "_index"):
            continue
        sql_text, is_json = _sq_column_sql(name, spec)
        columns.append(_sq_ident(name, "column") + " " + sql_text)
        if is_json:
            json_columns.add(name)
    for group in definition.get("_unique", []):
        group = [group] if isinstance(group, str) else list(group)
        extras.append("UNIQUE (" + ", ".join(_sq_ident(c, "column") for c in group) + ")")
    key = definition.get("_primary_key")
    if key:
        key = [key] if isinstance(key, str) else list(key)
        extras.append("PRIMARY KEY (" + ", ".join(_sq_ident(c, "column") for c in key) + ")")
    if not columns:
        raise ValueError("Table " + repr(table_name) + " needs at least one column.")
    return "CREATE TABLE " + _sq_ident(table_name, "table") + " (" + ", ".join(columns + extras) + ")", json_columns

def _sq_add_column_sql(sql_text):
    upper = sql_text.upper()
    if "NOT NULL" in upper and "DEFAULT" not in upper and "PRIMARY KEY" not in upper:
        if upper.startswith(("INTEGER", "REAL")):
            return sql_text + " DEFAULT 0"
        if upper.startswith("BLOB"):
            return sql_text + " DEFAULT X''"
        return sql_text + " DEFAULT ''"
    return sql_text

def _sq_connect(path=":memory:", database="default", wal=False, foreign_keys=True):
    """Open (or create) a database file and name the connection; set wal to True for write-ahead logging."""
    import os
    import sqlite3
    if not isinstance(database, str) or not database:
        raise ValueError("database must be a non-empty name.")
    path = str(path)
    if path != ":memory:" and not path.startswith("file:"):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    previous = _SQ_CONNECTIONS.pop(database, None)
    if previous is not None:
        previous.close()
    try:
        connection = sqlite3.connect(path, isolation_level=None, check_same_thread=False, timeout=10)
    except sqlite3.Error as exc:
        raise _sq_error(exc) from exc
    connection.row_factory = sqlite3.Row
    if foreign_keys:
        connection.execute("PRAGMA foreign_keys = ON")
    if wal and path != ":memory:":
        try:
            connection.execute("PRAGMA journal_mode = WAL")
        except sqlite3.Error:
            pass
    _SQ_CONNECTIONS[database] = connection
    return database

def _sq_close(database="default"):
    """Close a connection; returns True if it was open."""
    connection = _SQ_CONNECTIONS.pop(database, None)
    if connection is None:
        return False
    connection.close()
    for key in [k for k in _SQ_JSON_COLUMNS if k[0] == database]:
        del _SQ_JSON_COLUMNS[key]
    return True

def _sq_close_all():
    """Close every open connection; returns how many were closed."""
    names = list(_SQ_CONNECTIONS)
    for name in names:
        _sq_close(name)
    return len(names)

def _sq_connections():
    """Names of the open connections."""
    return list(_SQ_CONNECTIONS)

def _sq_is_connected(database="default"):
    """True if a connection with this name is open."""
    return database in _SQ_CONNECTIONS

def _sq_init_schema(schema, database="default"):
    """Create missing tables, add missing columns and indexes in one call; replaces a hand-written init_db."""
    connection = _sq_conn(database)
    if isinstance(schema, str):
        import sqlite3
        try:
            connection.executescript(schema)
        except sqlite3.Error as exc:
            raise _sq_error(exc) from exc
        return {"created": [], "added_columns": [], "script": True}
    if not isinstance(schema, dict) or not schema:
        raise ValueError("schema must be a dictionary like {table: {column: spec}} or SQL script text.")
    created, added = [], []

    def work():
        existing = {row[0] for row in _sq_execute(connection, "SELECT name FROM sqlite_master WHERE type = 'table'")}
        for table_name, definition in schema.items():
            if not isinstance(definition, dict):
                raise ValueError("Table " + repr(table_name) + " must map column names to specs.")
            statement, json_columns = _sq_create_sql(table_name, definition)
            if table_name not in existing:
                _sq_execute(connection, statement)
                created.append(table_name)
            else:
                current = {row["name"] for row in
                           _sq_execute(connection, "PRAGMA table_info(" + _sq_ident(table_name, "table") + ")")}
                for column, spec in definition.items():
                    if column in ("_unique", "_primary_key", "_index") or column in current:
                        continue
                    sql_text, _ = _sq_column_sql(column, spec)
                    _sq_execute(connection, "ALTER TABLE " + _sq_ident(table_name, "table") + " ADD COLUMN "
                                + _sq_ident(column, "column") + " " + _sq_add_column_sql(sql_text))
                    added.append(table_name + "." + column)
            for group in definition.get("_index", []):
                group = [group] if isinstance(group, str) else list(group)
                index_name = "idx_" + table_name + "_" + "_".join(group)
                _sq_execute(connection, "CREATE INDEX IF NOT EXISTS " + _sq_ident(index_name, "index") + " ON "
                            + _sq_ident(table_name, "table") + " (" + ", ".join(_sq_ident(c, "column") for c in group) + ")")
            _SQ_JSON_COLUMNS[(database, table_name)] = json_columns

    _sq_atomic(connection, work)
    return {"created": created, "added_columns": added}

def _sq_run(statement, params=None, database="default"):
    """Run INSERT, UPDATE, DELETE or other SQL; returns changes and last_id."""
    cursor = _sq_execute(_sq_conn(database), statement, _sq_params(params))
    return {"changes": max(cursor.rowcount, 0), "last_id": cursor.lastrowid}

def _sq_run_many(statement, rows, database="default"):
    """Run one statement for many parameter sets, atomically; returns total changes."""
    import sqlite3
    connection = _sq_conn(database)
    if not isinstance(rows, (list, tuple)):
        raise ValueError("rows must be a list of parameter lists or dictionaries.")
    batch = [_sq_params(row) for row in rows]

    def work():
        try:
            return max(connection.executemany(statement, batch).rowcount, 0)
        except (sqlite3.Error, OverflowError) as exc:
            raise _sq_error(exc, statement) from exc

    return _sq_atomic(connection, work)

def _sq_script(statement, database="default"):
    """Run several SQL statements separated by semicolons."""
    import sqlite3
    try:
        _sq_conn(database).executescript(statement)
    except sqlite3.Error as exc:
        raise _sq_error(exc, statement) from exc
    return None

def _sq_query(statement, params=None, database="default"):
    """Run a SELECT; returns a list of dictionaries, one per row."""
    return _sq_to_dicts(_sq_execute(_sq_conn(database), statement, _sq_params(params)))

def _sq_query_one(statement, params=None, database="default"):
    """Run a SELECT; returns the first row as a dictionary, or None."""
    row = _sq_execute(_sq_conn(database), statement, _sq_params(params)).fetchone()
    return dict(row) if row is not None else None

def _sq_scalar(statement, params=None, database="default"):
    """Run a SELECT; returns the first column of the first row, or None."""
    row = _sq_execute(_sq_conn(database), statement, _sq_params(params)).fetchone()
    return row[0] if row is not None else None

def _sq_insert(table_name, row, database="default"):
    """Insert a dictionary as a row; returns the new row id."""
    connection = _sq_conn(database)
    if not isinstance(row, dict) or not row:
        raise ValueError("row must be a non-empty dictionary.")
    names = [_sq_ident(name, "column") for name in row]
    statement = ("INSERT INTO " + _sq_ident(table_name, "table") + " (" + ", ".join(names) + ") VALUES ("
                 + ", ".join("?" for _ in names) + ")")
    return _sq_execute(connection, statement, tuple(_sq_encode(v) for v in row.values())).lastrowid

def _sq_insert_many(table_name, rows, database="default"):
    """Insert a list of dictionaries atomically; returns how many rows were added."""
    if not isinstance(rows, (list, tuple)) or not rows or not all(isinstance(r, dict) and r for r in rows):
        raise ValueError("rows must be a non-empty list of non-empty dictionaries.")
    keys = list(rows[0])
    if any(set(r) != set(keys) for r in rows):
        raise ValueError("Every row must have the same keys.")
    names = [_sq_ident(name, "column") for name in keys]
    statement = ("INSERT INTO " + _sq_ident(table_name, "table") + " (" + ", ".join(names) + ") VALUES ("
                 + ", ".join("?" for _ in names) + ")")
    return _sq_run_many(statement, [[r[k] for k in keys] for r in rows], database)

def _sq_upsert(table_name, row, key, database="default"):
    """Insert a row, or update it if the key column(s) already exist (they need a UNIQUE or PRIMARY KEY)."""
    connection = _sq_conn(database)
    if not isinstance(row, dict) or not row:
        raise ValueError("row must be a non-empty dictionary.")
    key_columns = [key] if isinstance(key, str) else list(key)
    if not key_columns or any(k not in row for k in key_columns):
        raise ValueError("key must name column(s) that are present in row.")
    names = [_sq_ident(name, "column") for name in row]
    updates = [_sq_ident(c, "column") + " = excluded." + _sq_ident(c, "column") for c in row if c not in key_columns]
    statement = ("INSERT INTO " + _sq_ident(table_name, "table") + " (" + ", ".join(names) + ") VALUES ("
                 + ", ".join("?" for _ in names) + ") ON CONFLICT (" + ", ".join(_sq_ident(k, "column") for k in key_columns)
                 + ") " + ("DO UPDATE SET " + ", ".join(updates) if updates else "DO NOTHING"))
    return max(_sq_execute(connection, statement, tuple(_sq_encode(v) for v in row.values())).rowcount, 0)

def _sq_find(table_name, where=None, order_by=None, limit=None, offset=0, database="default"):
    """Rows of a table as dictionaries, filtered by a where dictionary."""
    condition, params = _sq_where(where)
    statement = ("SELECT * FROM " + _sq_ident(table_name, "table") + condition + _sq_order(order_by)
                 + _sq_limit(limit, offset))
    return _sq_to_dicts(_sq_execute(_sq_conn(database), statement, params), database, table_name)

def _sq_find_one(table_name, where=None, order_by=None, database="default"):
    """The first matching row as a dictionary, or None."""
    rows = _sq_find(table_name, where, order_by, 1, 0, database)
    return rows[0] if rows else None

def _sq_get(table_name, key_value, key_column="id", database="default"):
    """The row whose key column (default id) equals a value, or None."""
    return _sq_find_one(table_name, {key_column: key_value}, None, database)

def _sq_update(table_name, changes, where, database="default"):
    """Change matching rows; returns how many changed. Pass \"*\" as where to change every row."""
    if not isinstance(changes, dict) or not changes:
        raise ValueError("changes must be a non-empty dictionary.")
    condition, params = _sq_require_where(where)
    assignments = ", ".join(_sq_ident(name, "column") + " = ?" for name in changes)
    statement = "UPDATE " + _sq_ident(table_name, "table") + " SET " + assignments + condition
    cursor = _sq_execute(_sq_conn(database), statement, tuple([_sq_encode(v) for v in changes.values()] + params))
    return max(cursor.rowcount, 0)

def _sq_delete(table_name, where, database="default"):
    """Delete matching rows; returns how many were removed. Pass \"*\" as where to delete every row."""
    condition, params = _sq_require_where(where)
    cursor = _sq_execute(_sq_conn(database), "DELETE FROM " + _sq_ident(table_name, "table") + condition, params)
    return max(cursor.rowcount, 0)

def _sq_count(table_name, where=None, database="default"):
    """Number of matching rows."""
    condition, params = _sq_where(where)
    statement = "SELECT COUNT(*) FROM " + _sq_ident(table_name, "table") + condition
    return _sq_execute(_sq_conn(database), statement, params).fetchone()[0]

def _sq_exists(table_name, where=None, database="default"):
    """True if at least one row matches."""
    condition, params = _sq_where(where)
    statement = "SELECT 1 FROM " + _sq_ident(table_name, "table") + condition + " LIMIT 1"
    return _sq_execute(_sq_conn(database), statement, params).fetchone() is not None

def _sq_tables(database="default"):
    """Names of the tables in the database."""
    rows = _sq_execute(_sq_conn(database),
                       "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")
    return [row[0] for row in rows]

def _sq_table_exists(table_name, database="default"):
    """True if the table exists."""
    return table_name in _sq_tables(database)

def _sq_columns(table_name, database="default"):
    """Column details: name, type, not_null, default and primary_key."""
    rows = _sq_execute(_sq_conn(database), "PRAGMA table_info(" + _sq_ident(table_name, "table") + ")").fetchall()
    if not rows:
        raise ValueError("No such table: " + str(table_name))
    return [{"name": r["name"], "type": r["type"], "not_null": bool(r["notnull"]),
             "default": r["dflt_value"], "primary_key": bool(r["pk"])} for r in rows]

def _sq_drop_table(table_name, database="default"):
    """Delete a table; returns True if it existed."""
    existed = _sq_table_exists(table_name, database)
    _sq_execute(_sq_conn(database), "DROP TABLE IF EXISTS " + _sq_ident(table_name, "table"))
    _SQ_JSON_COLUMNS.pop((database, table_name), None)
    return existed

def _sq_clear_table(table_name, database="default"):
    """Remove every row from a table; returns how many were removed."""
    cursor = _sq_execute(_sq_conn(database), "DELETE FROM " + _sq_ident(table_name, "table"))
    return max(cursor.rowcount, 0)

def _sq_begin(database="default"):
    """Start a transaction; changes are kept only after commit."""
    connection = _sq_conn(database)
    if connection.in_transaction:
        raise ValueError("A transaction is already open. Use sql" + "::commit or sql" + "::rollback first.")
    connection.execute("BEGIN")
    return True

def _sq_commit(database="default"):
    """Save the open transaction; returns False if none was open."""
    connection = _sq_conn(database)
    if not connection.in_transaction:
        return False
    connection.execute("COMMIT")
    return True

def _sq_rollback(database="default"):
    """Undo the open transaction; returns False if none was open."""
    connection = _sq_conn(database)
    if not connection.in_transaction:
        return False
    connection.execute("ROLLBACK")
    return True

def _sq_pragma(pragma_name, pragma_value=None, database="default"):
    """Read or set a SQLite pragma such as foreign_keys or user_version."""
    import re
    connection = _sq_conn(database)
    _sq_ident(pragma_name, "pragma")
    if pragma_value is None:
        rows = _sq_execute(connection, "PRAGMA " + pragma_name).fetchall()
    else:
        if isinstance(pragma_value, bool):
            pragma_value = int(pragma_value)
        if not (isinstance(pragma_value, int) or (isinstance(pragma_value, str) and re.fullmatch(_SQ_IDENTIFIER, pragma_value))):
            raise ValueError("pragma_value must be an integer or a simple word.")
        rows = _sq_execute(connection, "PRAGMA " + pragma_name + " = " + str(pragma_value)).fetchall()
    if len(rows) == 1 and len(rows[0]) == 1:
        return rows[0][0]
    return [dict(r) for r in rows]

def _sq_backup(destination, database="default"):
    """Copy the database to a file; returns the destination path."""
    import os
    import sqlite3
    connection = _sq_conn(database)
    destination = str(destination)
    os.makedirs(os.path.dirname(os.path.abspath(destination)), exist_ok=True)
    target = sqlite3.connect(destination)
    try:
        connection.backup(target)
    except sqlite3.Error as exc:
        raise _sq_error(exc) from exc
    finally:
        target.close()
    return destination

def _sq_vacuum(database="default"):
    """Rebuild the file to reclaim unused space."""
    connection = _sq_conn(database)
    if connection.in_transaction:
        raise ValueError("Cannot vacuum inside a transaction.")
    _sq_execute(connection, "VACUUM")
    return None

def _sq_dump(database="default"):
    """The whole database as SQL text."""
    return "\n".join(_sq_conn(database).iterdump())

def _sq_schema_text(database="default"):
    """The CREATE statements for every table and index."""
    rows = _sq_execute(_sq_conn(database),
                       "SELECT sql FROM sqlite_master WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%' ORDER BY type DESC, name")
    return "\n".join(row[0] + ";" for row in rows)

def _sq_export_csv(table_name, where=None, database="default"):
    """A table's rows as CSV text with a header line."""
    import csv
    import io
    cursor = _sq_execute(_sq_conn(database), "SELECT * FROM " + _sq_ident(table_name, "table") + _sq_where(where)[0],
                         _sq_where(where)[1])
    names = [d[0] for d in cursor.description]
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(names)
    for row in cursor.fetchall():
        writer.writerow(list(row))
    return out.getvalue()

def _sq_import_csv(table_name, csv_text, database="default"):
    """Insert the rows of CSV text (with a header line); returns how many were added."""
    import csv
    import io
    if not isinstance(csv_text, str):
        raise ValueError("csv_text must be text.")
    rows = [dict(r) for r in csv.DictReader(io.StringIO(csv_text))]
    return _sq_insert_many(table_name, rows, database) if rows else 0
]]]

public func connect{path=':memory:', database='default', wal=False, foreign_keys=True}
    return _sq_connect(path, database, wal, foreign_keys)
endfunc

public func close{database='default'}
    return _sq_close(database)
endfunc

public func close_all{}
    return _sq_close_all()
endfunc

public func connections{}
    return _sq_connections()
endfunc

public func is_connected{database='default'}
    return _sq_is_connected(database)
endfunc

public func init_schema{schema, database='default'}
    return _sq_init_schema(schema, database)
endfunc

public func run{statement, params?, database='default'}
    return _sq_run(statement, params, database)
endfunc

public func run_many{statement, rows, database='default'}
    return _sq_run_many(statement, rows, database)
endfunc

public func script{statement, database='default'}
    return _sq_script(statement, database)
endfunc

public func query{statement, params?, database='default'}
    return _sq_query(statement, params, database)
endfunc

public func query_one{statement, params?, database='default'}
    return _sq_query_one(statement, params, database)
endfunc

public func scalar{statement, params?, database='default'}
    return _sq_scalar(statement, params, database)
endfunc

public func insert{table_name, row, database='default'}
    return _sq_insert(table_name, row, database)
endfunc

public func insert_many{table_name, rows, database='default'}
    return _sq_insert_many(table_name, rows, database)
endfunc

public func upsert{table_name, row, key, database='default'}
    return _sq_upsert(table_name, row, key, database)
endfunc

public func find{table_name, where?, order_by?, limit?, offset=0, database='default'}
    return _sq_find(table_name, where, order_by, limit, offset, database)
endfunc

public func find_one{table_name, where?, order_by?, database='default'}
    return _sq_find_one(table_name, where, order_by, database)
endfunc

public func get{table_name, key_value, key_column='id', database='default'}
    return _sq_get(table_name, key_value, key_column, database)
endfunc

public func update{table_name, changes, where, database='default'}
    return _sq_update(table_name, changes, where, database)
endfunc

public func delete{table_name, where, database='default'}
    return _sq_delete(table_name, where, database)
endfunc

public func count{table_name, where?, database='default'}
    return _sq_count(table_name, where, database)
endfunc

public func exists{table_name, where?, database='default'}
    return _sq_exists(table_name, where, database)
endfunc

public func tables{database='default'}
    return _sq_tables(database)
endfunc

public func table_exists{table_name, database='default'}
    return _sq_table_exists(table_name, database)
endfunc

public func columns{table_name, database='default'}
    return _sq_columns(table_name, database)
endfunc

public func drop_table{table_name, database='default'}
    return _sq_drop_table(table_name, database)
endfunc

public func clear_table{table_name, database='default'}
    return _sq_clear_table(table_name, database)
endfunc

public func begin{database='default'}
    return _sq_begin(database)
endfunc

public func commit{database='default'}
    return _sq_commit(database)
endfunc

public func rollback{database='default'}
    return _sq_rollback(database)
endfunc

public func pragma{pragma_name, pragma_value?, database='default'}
    return _sq_pragma(pragma_name, pragma_value, database)
endfunc

public func backup{destination, database='default'}
    return _sq_backup(destination, database)
endfunc

public func vacuum{database='default'}
    return _sq_vacuum(database)
endfunc

public func dump{database='default'}
    return _sq_dump(database)
endfunc

public func schema_text{database='default'}
    return _sq_schema_text(database)
endfunc

public func export_csv{table_name, where?, database='default'}
    return _sq_export_csv(table_name, where, database)
endfunc

public func import_csv{table_name, csv_text, database='default'}
    return _sq_import_csv(table_name, csv_text, database)
endfunc
