"""Shadow observer (Phase 2): for every new inbox message, in order, record any consent change it carries and then
the input policy decision for it. No model call, no proposal, nothing sent. The Phase 3 conversation orchestrator
replaces this loop; until then it keeps consent current (a STOP is recorded the moment it arrives) and proves the
policy engine on real traffic.

Restart-safe: consent events and input decisions are unique per message, so re-reading a row after a crash records
nothing twice. History is never used: the first run starts at the newest inbox row.
"""
import sqlite3

from . import consent, db as dbmod, policy

CHECKPOINT = "observer_checkpoint_seq"
LEGACY_CONVERSATION = {"handoff": "handoff", "active": "active", "awaiting_consent": None}


def _setting(conn, key):
    row = conn.execute("SELECT v FROM settings WHERE k=?", (key,)).fetchone()
    return row[0] if row else None


def _contact_policy(conn, keys):
    if not keys:
        return None
    q = ",".join("?" * len(keys))
    found = {r[0] for r in conn.execute(f"SELECT policy FROM contacts WHERE chat_jid IN ({q})", keys)}
    return "block" if "block" in found else "manual" if "manual" in found else next(iter(found), None)


def _conversation(conn, jid):
    row = conn.execute("SELECT state FROM convos WHERE chat_jid=?", (jid,)).fetchone()
    if row is None:
        return None
    return LEGACY_CONVERSATION.get(row[0], row[0])  # unknown states reach the policy, which denies them


def evaluate_row(conn, ids, row, *, is_self, owner_topics="", rate_limit=12):
    """Consent first, then policy, for one inbox row. Returns (consent_event, Decision)."""
    jid, text = row["chat_jid"], row["content"] or ""
    me = bool(is_self(jid))
    event = consent.observe(conn, ids, chat_jid=jid, message_id=row["message_id"], text=text,
                            ts=row["msg_timestamp"], is_self=me)
    cs = consent.status(conn, ids, jid)
    key = cs["key"]
    ctx = policy.InputContext(
        chat_jid=jid, contact_key=key, text=text, media_type=row["media_type"] or "",
        mode=_setting(conn, "mode"), is_self=me,
        consent="valid" if cs["valid"] else cs["status"],
        consent_command=consent.classify(text) is not None,
        contact_policy=_contact_policy(conn, ids.aliases(jid)),
        conversation=_conversation(conn, jid),
        paused=_setting(conn, "paused") == "1",
        recent_allows=policy.recent_allows(conn, key),
        rate_limit=rate_limit, owner_topics=owner_topics)
    decision = policy.evaluate_input(ctx)
    policy.record(conn, decision, stage="input", chat_jid=jid, contact_key=key, message_id=row["message_id"],
                  inbox_seq=row["seq"])
    return event, decision


def run_once(state_db, messages_db, ids, *, is_self, owner_topics="", rate_limit=12, limit=200):
    """Process the inbox rows after the checkpoint, oldest first. Returns how many rows were processed."""
    conn = dbmod.connect(state_db)
    try:
        m = sqlite3.connect(f"file:{messages_db}?mode=ro", uri=True, timeout=10)
        m.row_factory = sqlite3.Row
        try:
            cp = _setting(conn, CHECKPOINT)
            if cp is None:  # first run ever: start from now, never from history
                top = m.execute("SELECT COALESCE(MAX(seq), 0) FROM agent_inbox").fetchone()[0]
                conn.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (CHECKPOINT, str(top)))
                return 0
            rows = m.execute(
                "SELECT seq, chat_jid, message_id, content, media_type, msg_timestamp FROM agent_inbox "
                "WHERE seq > ? ORDER BY seq LIMIT ?", (int(cp), limit)).fetchall()
        finally:
            m.close()
        for row in rows:
            evaluate_row(conn, ids, row, is_self=is_self, owner_topics=owner_topics, rate_limit=rate_limit)
            conn.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (CHECKPOINT, str(row["seq"])))
        return len(rows)
    finally:
        conn.close()
