"""SQLite WAL connection manager, ordered migrations, and conditional sqlite-vec loader."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"


def _default_sqlite_vec_loader(conn: sqlite3.Connection) -> None:
    import sqlite_vec

    conn.enable_load_extension(True)
    try:
        sqlite_vec.load(conn)
    finally:
        conn.enable_load_extension(False)


class Database:
    """Multi-process WAL SQLite handle with explicit BEGIN IMMEDIATE writes and query_only reads."""

    def __init__(
        self,
        db_path: Path | str,
        *,
        busy_timeout_ms: int = 5000,
        vec_loader: Callable[[sqlite3.Connection], None] | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.busy_timeout_ms = busy_timeout_ms
        self._vec_loader: Callable[[sqlite3.Connection], None] = (
            vec_loader if vec_loader is not None else _default_sqlite_vec_loader
        )

    def _open_connection(self, *, read_only: bool) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=self.busy_timeout_ms / 1000.0,
            isolation_level=None,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout = {int(self.busy_timeout_ms)}")
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA temp_store = MEMORY")
        if read_only:
            conn.execute("PRAGMA query_only = ON")
        else:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            conn.execute("PRAGMA wal_autocheckpoint = 1000")
        return conn

    @contextmanager
    def write_transaction(self) -> Iterator[sqlite3.Connection]:
        """Open a WAL connection and guard writes in an explicit BEGIN IMMEDIATE transaction."""
        conn = self._open_connection(read_only=False)
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    @contextmanager
    def read_connection(self) -> Iterator[sqlite3.Connection]:
        """Open a dedicated read-only connection (PRAGMA query_only=ON)."""
        conn = self._open_connection(read_only=True)
        try:
            yield conn
        finally:
            conn.close()

    def load_sqlite_vec(self, conn: sqlite3.Connection) -> bool:
        """Attempt to load sqlite-vec on an open connection; return False on fallback."""
        try:
            self._vec_loader(conn)
            return True
        except Exception:
            return False

    def init_vector_table(self, conn: sqlite3.Connection) -> bool:
        """Conditionally load sqlite-vec and create chunks_vec (FLOAT[1024] cosine)."""
        if not self.load_sqlite_vec(conn):
            conn.execute(
                """
                UPDATE db_meta
                SET vector_enabled = 0,
                    updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                WHERE singleton_id = 1
                """
            )
            return False

        conn.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS chunks_vec USING vec0(
                file_id TEXT PRIMARY KEY,
                embedding FLOAT[1024] distance_metric=cosine
            )
            """
        )
        conn.execute(
            """
            UPDATE db_meta
            SET vector_enabled = 1,
                updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            WHERE singleton_id = 1
            """
        )
        return True

    def apply_migrations(self) -> list[str]:
        """Apply all pending SQL migrations in numeric order and return applied filenames."""
        migration_files = sorted(MIGRATIONS_DIR.glob("[0-9][0-9][0-9][0-9]_*.sql"))
        applied_now: list[str] = []

        with self.write_transaction() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
                )
                """
            )
            existing_versions = {
                int(row[0])
                for row in conn.execute("SELECT version FROM schema_migrations").fetchall()
            }

            for sql_file in migration_files:
                version = int(sql_file.name.split("_", 1)[0])
                if version in existing_versions:
                    continue
                sql_script = sql_file.read_text(encoding="utf-8")
                # executescript issues an implicit COMMIT in Python sqlite3, so run statement-by-statement
                # inside the active BEGIN IMMEDIATE transaction when possible, or split cleanly.
                for statement in _split_sql_statements(sql_script):
                    conn.execute(statement)
                conn.execute(
                    "INSERT INTO schema_migrations(version, name) VALUES (?, ?)",
                    (version, sql_file.name),
                )
                applied_now.append(sql_file.name)

        return applied_now


def _split_sql_statements(script: str) -> list[str]:
    statements: list[str] = []
    buffer: list[str] = []
    for line in script.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("--"):
            continue
        buffer.append(line)
        joined = "\n".join(buffer)
        if sqlite3.complete_statement(joined):
            statements.append(joined.strip())
            buffer.clear()
    remainder = "\n".join(buffer).strip()
    if remainder:
        statements.append(remainder)
    return statements


__all__ = ["Database", "MIGRATIONS_DIR"]
