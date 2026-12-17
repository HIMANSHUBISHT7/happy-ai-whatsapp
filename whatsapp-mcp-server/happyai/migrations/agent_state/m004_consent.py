"""Consent records (directive 3.3). Additive. Every legacy conversation becomes `legacy_unverified`, which is NOT
consent: the old flow inferred agreement from replies like "hi" or "ok", so none of it proves an explicit opt-in.
The legacy `convos` rows themselves are left untouched for the audit trail."""
import json
import time

VERSION = 4
NAME = "consent_records"


def up(conn):
    conn.execute(
        "CREATE TABLE IF NOT EXISTS consents ("
        " contact_key TEXT PRIMARY KEY,"
        " status TEXT NOT NULL CHECK (status IN ('granted','revoked','legacy_unverified')),"
        " version TEXT, source TEXT NOT NULL, evidence TEXT,"
        " granted_at REAL, revoked_at REAL, updated_at REAL NOT NULL)")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS consent_events ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, contact_key TEXT NOT NULL,"
        " event TEXT NOT NULL CHECK (event IN ('granted','revoked','legacy_imported')),"
        " source TEXT NOT NULL, version TEXT, chat_jid TEXT, message_id TEXT, evidence TEXT, actor TEXT NOT NULL,"
        " UNIQUE (chat_jid, message_id, event))")  # one message never records twice (restart-safe)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_consent_events_contact ON consent_events(contact_key, ts)")
    now = time.time()
    for jid, state, reason in conn.execute("SELECT chat_jid, state, reason FROM convos").fetchall():
        evidence = json.dumps({"legacy_state": state, "legacy_reason": reason})
        if conn.execute("INSERT OR IGNORE INTO consents VALUES (?, 'legacy_unverified', NULL, 'legacy_import', ?, NULL, NULL, ?)",
                        (jid, evidence, now)).rowcount:
            conn.execute("INSERT INTO consent_events (ts, contact_key, event, source, chat_jid, evidence, actor)"
                         " VALUES (?,?,?,?,?,?,?)", (now, jid, "legacy_imported", "legacy_import", jid, evidence, "system"))
