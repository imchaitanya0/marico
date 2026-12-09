"""PostgreSQL connection wrapper (psycopg 3). One shared connection guarded by a lock: FastAPI runs sync endpoints in a
thread pool, and a prototype does not need more. Production swaps this class for a pooled connection (psycopg_pool); every
caller already goes through `query` / `one` / `execute` / `executemany` / `transaction`.

SQL in this code base uses `?` placeholders; they are converted to psycopg's `%s` here.

`schema` selects a PostgreSQL schema (namespace). Production uses the default `public`; tests and the scenario runner use a
throw-away schema each, so they are isolated yet exercise the same engine."""
from __future__ import annotations

import re
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg.adapt import Loader
from psycopg.rows import dict_row

SCHEMA_VERSION = "2"
SCHEMA_FILE = Path(__file__).with_name("schema.sql")
_PLACEHOLDER = re.compile(r"\?")


class _NumericAsFloat(Loader):
    """NUMERIC columns come back as float, matching the dataclasses (money stays exact in storage at 2 decimals)."""

    def load(self, data):
        return float(bytes(data))


class Database:
    def __init__(self, url: str, schema: str | None = None):
        self.url, self.schema = url, schema
        self._conn = psycopg.connect(url, autocommit=True, row_factory=dict_row)
        self._conn.adapters.register_loader("numeric", _NumericAsFloat)
        self._lock = threading.RLock()
        if schema:
            self._conn.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
            self._conn.execute(f'SET search_path TO "{schema}", public')
        self.init_schema()

    @classmethod
    def temporary(cls, url: str) -> "Database":
        """A fresh, empty, uniquely named schema. Call `drop()` when done."""
        return cls(url, f"t_{uuid.uuid4().hex[:12]}")

    def init_schema(self) -> None:
        with self._lock:
            self._conn.execute(SCHEMA_FILE.read_text(encoding="utf-8"))
            self._conn.execute("INSERT INTO meta(key, value) VALUES ('schema_version', %s) ON CONFLICT (key) DO NOTHING", (SCHEMA_VERSION,))

    @staticmethod
    def _sql(sql: str) -> str:
        return _PLACEHOLDER.sub("%s", sql.replace("%", "%%"))  # literal % must be doubled for psycopg

    def query(self, sql: str, params: tuple | list = ()) -> list[dict]:
        with self._lock:
            return self._conn.execute(self._sql(sql), params).fetchall()

    def one(self, sql: str, params: tuple | list = ()) -> dict | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def execute(self, sql: str, params: tuple | list = ()) -> int:
        with self._lock:
            return self._conn.execute(self._sql(sql), params).rowcount

    def executemany(self, sql: str, rows: list) -> None:
        if not rows:
            return
        with self._lock, self._conn.cursor() as cur:
            cur.executemany(self._sql(sql), rows)

    @contextmanager
    def transaction(self):
        """All-or-nothing block; nested use becomes a savepoint."""
        with self._lock, self._conn.transaction():
            yield

    def table_counts(self) -> dict[str, int]:
        names = [r["tablename"] for r in self.query("SELECT tablename FROM pg_tables WHERE schemaname = COALESCE(?, 'public') ORDER BY 1",
                                                    (self.schema,))]
        return {n: self.query(f'SELECT COUNT(*) AS c FROM "{n}"')[0]["c"] for n in names}  # noqa: S608 - names come from pg_tables

    def server_version(self) -> str:
        return self.query("SHOW server_version")[0]["server_version"]

    def drop(self) -> None:
        """Drop the whole schema (temporary databases only) and close."""
        with self._lock:
            if self._conn.closed:  # e.g. a test simulated a restart by closing this handle
                self._conn = psycopg.connect(self.url, autocommit=True, row_factory=dict_row)
            if self.schema:
                self._conn.execute(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE')
            self._conn.close()

    def close(self) -> None:
        with self._lock:
            self._conn.close()
