"""One way to open SQLite databases, with the same safety settings everywhere.

WAL lets the Go bridge write while Python reads. busy_timeout makes a contended writer wait instead of failing with
"database is locked". synchronous=NORMAL is the recommended pairing with WAL (durable across application crashes;
the last transactions can be lost only on an operating-system crash or power cut, never corrupting the file).
"""
import sqlite3

BUSY_TIMEOUT_MS = 10_000


def connect(path: str, *, readonly: bool = False) -> sqlite3.Connection:
    """Open a database in autocommit mode (we manage transactions explicitly)."""
    if readonly:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=BUSY_TIMEOUT_MS / 1000,
                               isolation_level=None, check_same_thread=False)
    else:
        conn = sqlite3.connect(path, timeout=BUSY_TIMEOUT_MS / 1000, isolation_level=None, check_same_thread=False)
    conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
    if not readonly:
        conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def enable_wal(path: str) -> str:
    """Switch a database to WAL (persistent, stored in the file). Needs exclusive access for the switch itself;
    returns the resulting mode. Raises sqlite3.OperationalError if another process holds the database."""
    conn = connect(path)
    try:
        mode = conn.execute("PRAGMA journal_mode=WAL").fetchone()[0]
    finally:
        conn.close()
    return str(mode).lower()


def journal_mode(path: str) -> str:
    conn = connect(path, readonly=True)
    try:
        return str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()
    finally:
        conn.close()


def integrity(path: str) -> str:
    """'ok' or the first problem SQLite reports."""
    conn = connect(path, readonly=True)
    try:
        return str(conn.execute("PRAGMA integrity_check").fetchone()[0])
    finally:
        conn.close()


def table_counts(path: str) -> dict:
    conn = connect(path, readonly=True)
    try:
        names = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return {n: conn.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0] for n in names}
    finally:
        conn.close()
