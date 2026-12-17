"""Agent state DB (separate from messages.db). Atomic claims and audit; no message bodies in audit."""
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS contacts (chat_jid TEXT PRIMARY KEY, policy TEXT NOT NULL, style TEXT);
CREATE TABLE IF NOT EXISTS styles (category TEXT PRIMARY KEY, examples TEXT, profile TEXT);
CREATE TABLE IF NOT EXISTS items (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  chat_jid TEXT NOT NULL, message_id TEXT NOT NULL, inbox_seq INTEGER,
  status TEXT NOT NULL, reason TEXT, draft TEXT, attempts INTEGER DEFAULT 0,
  created REAL, updated REAL, UNIQUE (chat_jid, message_id));
CREATE INDEX IF NOT EXISTS idx_items_status ON items(status);
CREATE TABLE IF NOT EXISTS sends (chat_jid TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, item_id INTEGER, event TEXT, detail TEXT);
-- per-chat conversation state: awaiting_consent | active | handoff
CREATE TABLE IF NOT EXISTS convos (chat_jid TEXT PRIMARY KEY, state TEXT NOT NULL, reason TEXT, handoff_ts REAL, updated REAL);
CREATE TABLE IF NOT EXISTS reminders (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, chat_jid TEXT, name TEXT, reason TEXT, snippet TEXT,
  done INTEGER DEFAULT 0, sent INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS bot_sent (chat_jid TEXT, ts REAL, text TEXT);
CREATE INDEX IF NOT EXISTS idx_bot_sent_chat ON bot_sent(chat_jid, ts);
"""

STATUSES = {"received", "skipped", "drafted", "awaiting_approval", "sending", "sent", "failed", "uncertain", "rejected"}
# service: master on/off switch (the dashboard Start button). review: 1 = drafts need approval before sending.
DEFAULTS = {"service": "off", "review": "0", "knowledge": ""}


class State:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path, timeout=10, isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA busy_timeout=10000")
        self.db.execute("PRAGMA synchronous=NORMAL")  # safe with WAL; far fewer disk syncs
        self.db.executescript(SCHEMA)
        try:  # additive migration
            self.db.execute("ALTER TABLE items ADD COLUMN post TEXT")
        except sqlite3.OperationalError:
            pass

    # settings
    def get(self, k):
        r = self.db.execute("SELECT v FROM settings WHERE k=?", (k,)).fetchone()
        return r["v"] if r else DEFAULTS.get(k)

    def set(self, k, v):
        self.db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (k, str(v)))

    # contacts: block | manual
    def policy(self, chat_jid):
        r = self.db.execute("SELECT policy FROM contacts WHERE chat_jid=?", (chat_jid,)).fetchone()
        return r["policy"] if r else None

    def set_policy(self, chat_jid, policy, style=None):
        if policy is None:
            self.db.execute("DELETE FROM contacts WHERE chat_jid=?", (chat_jid,))
        else:
            self.db.execute("INSERT OR REPLACE INTO contacts VALUES (?,?,?)", (chat_jid, policy, style))

    def contact_style(self, chat_jid):
        r = self.db.execute("SELECT style FROM contacts WHERE chat_jid=?", (chat_jid,)).fetchone()
        return r["style"] if r else None

    # items
    def claim(self, chat_jid, message_id, seq):
        """Atomically create the item; returns its id, or None if already claimed (dedupe)."""
        now = time.time()
        cur = self.db.execute(
            "INSERT OR IGNORE INTO items (chat_jid,message_id,inbox_seq,status,created,updated) VALUES (?,?,?,?,?,?)",
            (chat_jid, message_id, seq, "received", now, now))
        return cur.lastrowid if cur.rowcount else None

    def update(self, item_id, status, reason=None, draft=None, bump_attempt=False, post=None):
        assert status in STATUSES, status
        self.db.execute(
            "UPDATE items SET status=?, reason=COALESCE(?,reason), draft=COALESCE(?,draft), post=COALESCE(?,post),"
            " attempts=attempts+?, updated=? WHERE id=?",
            (status, reason, draft, post, 1 if bump_attempt else 0, time.time(), item_id))
        self.audit(item_id, status, reason or "")

    def transition(self, item_id, from_statuses, to_status):
        """Compare-and-set status; True if this caller won the transition."""
        q = ",".join("?" * len(from_statuses))
        cur = self.db.execute(
            f"UPDATE items SET status=?, updated=? WHERE id=? AND status IN ({q})",
            (to_status, time.time(), item_id, *from_statuses))
        if cur.rowcount == 1:
            self.audit(item_id, to_status, "transition")
        return cur.rowcount == 1

    def item(self, item_id):
        return self.db.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()

    def items(self, status=None, limit=100):
        quiet = "COALESCE(reason,'') NOT IN ('unsupported_chat','own_chat')"  # channels etc. never shown
        if status:
            return self.db.execute(f"SELECT * FROM items WHERE status=? AND {quiet} ORDER BY id DESC LIMIT ?", (status, limit)).fetchall()
        return self.db.execute(f"SELECT * FROM items WHERE {quiet} ORDER BY id DESC LIMIT ?", (limit,)).fetchall()

    def counts(self):
        return {r["status"]: r["n"] for r in self.db.execute("SELECT status, COUNT(*) n FROM items WHERE COALESCE(reason,'') NOT IN ('unsupported_chat','own_chat') GROUP BY status")}

    # checkpoint
    def checkpoint(self):
        return int(self.get("checkpoint_seq") or 0)

    def set_checkpoint(self, seq):
        self.set("checkpoint_seq", seq)

    # conversations
    def convo(self, chat_jid):
        return self.db.execute("SELECT * FROM convos WHERE chat_jid=?", (chat_jid,)).fetchone()

    def set_convo(self, chat_jid, state, reason=None):
        now = time.time()
        self.db.execute(
            "INSERT INTO convos (chat_jid,state,reason,handoff_ts,updated) VALUES (?,?,?,?,?) "
            "ON CONFLICT(chat_jid) DO UPDATE SET state=excluded.state, reason=excluded.reason, "
            "handoff_ts=CASE WHEN excluded.state='handoff' THEN excluded.handoff_ts ELSE convos.handoff_ts END, updated=excluded.updated",
            (chat_jid, state, reason, now if state == "handoff" else None, now))
        self.audit(0, "convo:" + state, reason or "")

    def convos(self, state=None):
        if state:
            return self.db.execute("SELECT * FROM convos WHERE state=? ORDER BY updated DESC", (state,)).fetchall()
        return self.db.execute("SELECT * FROM convos ORDER BY updated DESC LIMIT 200").fetchall()

    # reminders
    def add_reminder(self, chat_jid, name, reason, snippet):
        cur = self.db.execute("INSERT INTO reminders (ts,chat_jid,name,reason,snippet) VALUES (?,?,?,?,?)",
                              (time.time(), chat_jid, name, reason, snippet))
        return cur.lastrowid

    def reminders(self, open_only=True, limit=100):
        q = "SELECT * FROM reminders" + (" WHERE done=0" if open_only else "") + " ORDER BY id DESC LIMIT ?"
        return self.db.execute(q, (limit,)).fetchall()

    def dismiss_reminder(self, rid):
        self.db.execute("UPDATE reminders SET done=1 WHERE id=?", (rid,))

    def mark_reminder_sent(self, rid):
        self.db.execute("UPDATE reminders SET sent=1 WHERE id=?", (rid,))

    # bot sends (rate limit + telling bot messages apart from your own manual replies)
    def record_send(self, chat_jid, text=""):
        self.db.execute("INSERT INTO sends VALUES (?,?)", (chat_jid, time.time()))
        if text:
            self.db.execute("INSERT INTO bot_sent VALUES (?,?,?)", (chat_jid, time.time(), text))

    def sends_last_hour(self, chat_jid):
        return self.db.execute("SELECT COUNT(*) FROM sends WHERE chat_jid=? AND ts>?", (chat_jid, time.time() - 3600)).fetchone()[0]

    def bot_texts(self, chat_jid, n=60):
        return [r["text"] for r in self.db.execute(
            "SELECT text FROM bot_sent WHERE chat_jid=? ORDER BY ts DESC LIMIT ?", (chat_jid, n))]

    def audit(self, item_id, event, detail=""):
        self.db.execute("INSERT INTO audit (ts,item_id,event,detail) VALUES (?,?,?,?)", (time.time(), item_id, event, detail))

    def recover_stale(self):
        """On startup: items stuck in 'sending' have an unknown outcome -> never resend blindly."""
        for r in self.db.execute("SELECT id FROM items WHERE status='sending'").fetchall():
            self.update(r["id"], "uncertain", "crash_during_send")
