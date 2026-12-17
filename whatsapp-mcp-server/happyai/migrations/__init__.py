"""Versioned, transactional, checksummed schema migrations for SQLite.

Guarantees
- Each migration runs inside ONE transaction together with its ledger row and the user_version bump. If the process is
  killed or the migration raises, SQLite rolls the whole thing back: the database is at version N or N-1, never between.
- Applied migrations are checksummed. Editing an applied migration is detected and refused.
- A database newer than this code is refused (never downgrade silently).
- A backup hook runs once before the first pending migration is applied.
- Migrations are additive in this release: no table is dropped and no existing column is changed.
"""
import hashlib
import importlib
import inspect
import os
import pkgutil
import time
from dataclasses import dataclass
from typing import Callable, List, Optional

from .. import db as dbmod


class MigrationError(RuntimeError):
    pass


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    up: Callable
    checksum: str


def _normalized_digest(data: bytes) -> str:
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()  # CRLF/LF must not change the checksum


def discover(package: str) -> List[Migration]:
    """Load every module named m<version>_<name> from a package; each defines VERSION, NAME and up(conn)."""
    pkg = importlib.import_module(package)
    found = []
    for info in pkgutil.iter_modules(pkg.__path__):
        if not (info.name.startswith("m") and info.name[1:4].isdigit()):
            continue
        mod = importlib.import_module(f"{package}.{info.name}")
        with open(inspect.getsourcefile(mod), "rb") as f:
            digest = _normalized_digest(f.read())
        found.append(Migration(int(mod.VERSION), str(mod.NAME), mod.up, digest))
    found.sort(key=lambda m: m.version)
    versions = [m.version for m in found]
    if versions != list(range(1, len(versions) + 1)):
        raise MigrationError(f"migration versions must be 1..N without gaps, found {versions}")
    return found


LEDGER = ("CREATE TABLE IF NOT EXISTS schema_migrations ("
          "version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at REAL NOT NULL, checksum TEXT NOT NULL)")


def _applied(conn, create: bool = False) -> dict:
    exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'").fetchone()
    if not exists:
        if not create:
            return {}  # read-only inspection must not modify the database
        conn.execute(LEDGER)
    return {r[0]: (r[1], r[2]) for r in conn.execute("SELECT version, name, checksum FROM schema_migrations")}


def status(path: str, migrations: List[Migration]) -> dict:
    applied, uv = {}, 0
    if os.path.exists(path):  # never create a database just to look at it
        conn = dbmod.connect(path, readonly=True)
        try:
            applied = _applied(conn)
            uv = conn.execute("PRAGMA user_version").fetchone()[0]
        finally:
            conn.close()
    latest = migrations[-1].version if migrations else 0
    return {"user_version": uv, "latest": latest, "applied": sorted(applied),
            "pending": [m.version for m in migrations if m.version not in applied]}


def migrate(path: str, migrations: List[Migration], *, backup: Optional[Callable[[str], None]] = None,
            dry_run: bool = False) -> List[int]:
    """Apply pending migrations in order. Returns the versions applied (or that WOULD be applied if dry_run)."""
    existed = os.path.exists(path) and os.path.getsize(path) > 0
    if dry_run and not os.path.exists(path):
        return [m.version for m in migrations]  # a dry run must not create the file
    conn = dbmod.connect(path)
    try:
        applied = _applied(conn)
        latest = migrations[-1].version if migrations else 0
        newest_db = max(applied) if applied else 0
        if newest_db > latest:
            raise MigrationError(f"database is at version {newest_db} but this program only knows up to {latest}; refusing")
        known = {m.version: m for m in migrations}
        for v, (name, checksum) in applied.items():
            if v not in known:
                raise MigrationError(f"database has unknown migration {v} ({name})")
            if known[v].checksum != checksum:
                raise MigrationError(f"migration {v} ({name}) was modified after it was applied; refusing")
        pending = [m for m in migrations if m.version not in applied]
        if dry_run or not pending:
            return [m.version for m in pending]
        if backup and existed:
            backup(path)  # must raise on failure: no backup, no migration
        _applied(conn, create=True)
        done = []
        for m in pending:
            conn.execute("BEGIN IMMEDIATE")
            try:
                m.up(conn)
                conn.execute("INSERT INTO schema_migrations VALUES (?,?,?,?)", (m.version, m.name, time.time(), m.checksum))
                conn.execute(f"PRAGMA user_version={int(m.version)}")
                conn.execute("COMMIT")
            except BaseException as e:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise MigrationError(f"migration {m.version} ({m.name}) failed and was rolled back: {e}") from e
            done.append(m.version)
        return done
    finally:
        conn.close()


def agent_state_migrations() -> List[Migration]:
    return discover("happyai.migrations.agent_state")


def startup_check(path: str) -> Optional[str]:
    """None if the agent may start; otherwise the reason it must not.

    A missing database is created at the latest version (fresh install: nothing to back up). An existing database
    with pending migrations is refused, because migrating real data needs a backup and the agent stopped.
    Raises MigrationError if the database is newer than this program or an applied migration was edited."""
    migrations = agent_state_migrations()
    if not os.path.exists(path):
        migrate(path, migrations)
        return None
    pending = migrate(path, migrations, dry_run=True)
    if pending:
        return f"database needs migration {pending}: stop the agent and run  uv run python -m happyai migrate"
    return None
