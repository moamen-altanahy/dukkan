"""One small database seam so the same SQL runs on SQLite (local dev) and Postgres (hosted).

The books and the account tables are written with SQLite's `?` placeholders. On Postgres a
thin connection wrapper translates them to `%s`, keeps each shop in its own schema, and turns
`INTEGER PRIMARY KEY AUTOINCREMENT` into `SERIAL PRIMARY KEY`. Nothing else changes: the same
CREATE/INSERT/SELECT text and the same transaction behaviour.
"""
from __future__ import annotations

import re
import sqlite3
import threading

AUTOINC = re.compile(r"INTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT", re.I)

# One connection pool per (database, schema): opening a fresh Postgres connection per request
# costs a full TLS handshake, which is most of a second on a hosted database.
_POOLS: dict = {}
_POOL_LOCK = threading.Lock()
_SCHEMAS_READY: set = set()


def _to_pg(sql: str) -> str:
    return AUTOINC.sub("SERIAL PRIMARY KEY", sql).replace("?", "%s")


class Db:
    """A database target: a SQLite file path, or a Postgres DSN plus a schema."""

    def __init__(self, path: str | None = None, dsn: str | None = None, schema: str = "public"):
        self.path = path
        self.dsn = dsn
        self.schema = schema
        if dsn:
            self._ensure_schema()

    @classmethod
    def from_url(cls, url: str | None, sqlite_path: str, schema: str = "public") -> "Db":
        if url and url.startswith(("postgres://", "postgresql://")):
            return cls(dsn=url, schema=schema)
        return cls(path=sqlite_path)

    def __str__(self):
        return f"postgres:{self.schema}" if self.dsn else str(self.path)

    def _ensure_schema(self):
        key = (self.dsn, self.schema)
        if key in _SCHEMAS_READY:
            return
        con = self.connect()
        try:
            with con:
                con.execute(f'CREATE SCHEMA IF NOT EXISTS "{self.schema}"')
            _SCHEMAS_READY.add(key)
        finally:
            con.close()

    def _pool(self):
        key = (self.dsn, self.schema)
        pool = _POOLS.get(key)
        if pool is not None:
            return pool
        with _POOL_LOCK:
            pool = _POOLS.get(key)
            if pool is None:
                from psycopg_pool import ConnectionPool  # imported only for a Postgres database

                def configure(con):
                    con.execute(f'SET search_path TO "{self.schema}"')
                    con.commit()

                pool = ConnectionPool(self.dsn, min_size=0, max_size=8, timeout=20,
                                      kwargs={"autocommit": False, "connect_timeout": 4}, configure=configure, open=True)
                _POOLS[key] = pool
        return pool

    def connect(self):
        if not self.dsn:
            return sqlite3.connect(str(self.path))
        # close() on a pooled connection hands it back to the pool, so callers stay unchanged
        pool = self._pool()
        return PgConnection(pool.getconn(), pool)


class PgCursor:
    def __init__(self, cur):
        self._cur = cur

    @property
    def rowcount(self):
        return self._cur.rowcount

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()

    def __iter__(self):
        return iter(self._cur.fetchall())


class PgConnection:
    """Looks enough like a sqlite3.Connection for db.py and auth.py.

    close() hands the connection back to the pool instead of dropping the socket: on a hosted
    database a fresh connection costs a TLS handshake, and the app opens several per request.
    """

    multi_statement = True

    def __init__(self, con, pool=None):
        self._con = con
        self._pool = pool

    def execute(self, sql: str, params=()):
        cur = self._con.cursor()
        cur.execute(_to_pg(sql), tuple(params) if params else None)
        return PgCursor(cur)

    def executemany(self, sql: str, seq):
        cur = self._con.cursor()
        cur.executemany(_to_pg(sql), list(seq))
        return PgCursor(cur)

    def executescript(self, script: str):
        cur = self._con.cursor()
        for stmt in [s.strip() for s in script.split(";")]:
            if stmt:
                cur.execute(_to_pg(stmt))
        return PgCursor(cur)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self._con.commit()
        else:
            self._con.rollback()
        return False

    def close(self):
        if self._pool is not None:
            self._pool.putconn(self._con)
            self._con = None
            return
        self._con.close()
