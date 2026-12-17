"""Baseline: the Happy Bot schema exactly as it exists today. Idempotent, so it is a no-op on the live database
(it only records that the baseline is in place) and builds the full schema on a fresh one."""
VERSION = 1
NAME = "baseline_happy_bot_schema"


def up(conn):
    from agent.state import SCHEMA  # single source of truth for the baseline DDL
    for stmt in (s.strip() for s in SCHEMA.split(";")):
        body = "\n".join(line for line in stmt.splitlines() if not line.strip().startswith("--")).strip()
        if body:
            conn.execute(body)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(items)")}
    if "post" not in cols:  # column added in an earlier Happy Bot release
        conn.execute("ALTER TABLE items ADD COLUMN post TEXT")
