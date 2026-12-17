"""Auditable policy decisions (directive 8): every decision the engine makes is stored with all its reasons."""
VERSION = 5
NAME = "policy_decisions"


def up(conn):
    conn.execute(
        "CREATE TABLE IF NOT EXISTS policy_decisions ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL,"
        " stage TEXT NOT NULL CHECK (stage IN ('input','output')),"
        " chat_jid TEXT NOT NULL, contact_key TEXT, message_id TEXT, inbox_seq INTEGER,"
        " outcome TEXT NOT NULL CHECK (outcome IN ('allow','deny','handoff')),"
        " reasons TEXT NOT NULL, rules_version TEXT NOT NULL, correlation_id TEXT)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_policy_contact_ts ON policy_decisions(contact_key, ts)")
    # an input decision is made once per message, so re-running after a restart cannot double-count
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_policy_input_message"
                 " ON policy_decisions(chat_jid, message_id) WHERE stage='input'")
