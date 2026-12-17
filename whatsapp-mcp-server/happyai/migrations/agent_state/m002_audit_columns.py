"""Audit trail: record who did it and which request it belongs to. Nullable, so all 253+ old rows stay valid."""
VERSION = 2
NAME = "audit_actor_and_correlation"


def up(conn):
    cols = {r[1] for r in conn.execute("PRAGMA table_info(audit)")}
    if "actor" not in cols:
        conn.execute("ALTER TABLE audit ADD COLUMN actor TEXT")  # system | owner | contact | model | policy
    if "correlation_id" not in cols:
        conn.execute("ALTER TABLE audit ADD COLUMN correlation_id TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_item ON audit(item_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit(ts)")
