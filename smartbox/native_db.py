"""Compatibility for the subset of sqlite3.Row and cursors used by SmartBox."""


class Row:
    __slots__ = ('columns', 'values')

    def __init__(self, columns, values):
        self.columns, self.values = columns, values

    def keys(self):
        return self.columns.keys()

    def __getitem__(self, key):
        return self.values[self.columns[key] if isinstance(key, str) else key]

    def __iter__(self):
        return iter(self.values)

    def __len__(self):
        return len(self.values)


class Cursor:
    def __init__(self, names, rows, count, last_id):
        columns = {key: i for i, key in enumerate(names)}
        self.rows = (Row(columns, values) for values in rows)
        self.rowcount, self.lastrowid = count, last_id

    def __iter__(self):
        return self.rows

    def fetchone(self):
        return next(self.rows, None)

    def fetchall(self):
        return list(self.rows)


class Index:
    def __init__(self, native):
        self.native = native

    def execute(self, sql, params=()):
        return Cursor(*self.native.execute(sql, params))

    def executemany(self, sql, params):
        return Cursor([], [], self.native.many(sql, list(params)), None)

    def executescript(self, sql):
        self.native.script(sql)

    @property
    def total_changes(self):
        return self.native.total_changes

    @property
    def in_transaction(self):
        return self.native.in_transaction

    def close(self):
        self.native.close()

    def commit(self):
        self.native.commit()

    def rollback(self):
        self.native.rollback()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is not None:
            self.rollback()
        else:
            try:
                self.commit()
            except Exception:
                self.rollback()
                raise
