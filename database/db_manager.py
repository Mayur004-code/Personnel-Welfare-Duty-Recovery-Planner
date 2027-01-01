"""SQLite connection wrapper.

All SQL in the application goes through this class with ``?`` placeholders, so
user input is always passed as data and is never part of the SQL text.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path

from core.errors import AppError
from database import schema


class Database:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self._conn: sqlite3.Connection | None = None
        self._in_transaction = False
        self.open()

    def open(self) -> None:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        # Overwrite deleted content instead of leaving it recoverable in free pages.
        conn.execute("PRAGMA secure_delete = ON")
        try:
            from database.welfare_migration import backup_before_upgrade
            backup_before_upgrade(conn, self.path)
            schema.initialize(conn)
        except Exception:
            conn.close()
            raise
        self._conn = conn

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            raise AppError("The database is not open.")
        return self._conn

    def query(self, sql: str, params: Sequence = ()) -> list[sqlite3.Row]:
        return self.conn.execute(sql, params).fetchall()

    def query_one(self, sql: str, params: Sequence = ()) -> sqlite3.Row | None:
        return self.conn.execute(sql, params).fetchone()

    def scalar(self, sql: str, params: Sequence = ()):
        row = self.conn.execute(sql, params).fetchone()
        return row[0] if row else None

    def execute(self, sql: str, params: Sequence = ()) -> sqlite3.Cursor:
        """Run one write statement. Commits unless inside ``transaction()``."""
        if self._in_transaction:
            return self.conn.execute(sql, params)
        try:
            cursor = self.conn.execute(sql, params)
        except Exception:
            self.conn.rollback()
            raise
        self.conn.commit()
        return cursor

    @contextmanager
    def transaction(self, immediate: bool = False) -> Iterator[None]:
        """Group writes so they all succeed or all roll back."""
        if self._in_transaction:
            yield
            return
        self._in_transaction = True
        try:
            self.conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
            yield
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise
        finally:
            self._in_transaction = False
