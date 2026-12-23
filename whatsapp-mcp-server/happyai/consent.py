"""Contact consent (directive 3.3): explicit opt-in, evidence, timestamp, version, revocation, default deny.

Rules
- Consent is valid only when the latest record for the person (across their LID and phone keys) is `granted` with
  the CURRENT `CONSENT_VERSION`. Everything else (no record, revoked, legacy_unverified, older version) is no consent.
- A contact grants only by sending one of the exact `OPT_IN` phrases as the whole message, in their own individual
  chat. "yes", "ok", "hi", silence, history and the legacy conversation states never grant.
- The owner can record consent from the dashboard with a written evidence note.
- Revocation is liberal (when in doubt, stop): a whole-message STOP/NO word, or an explicit AI opt-out phrase
  anywhere in the message. The owner can also revoke.
- Every change is an append-only `consent_events` row plus the current state in `consents`, written in one
  transaction on its own connection (never on a connection another thread is using).
Evidence stores the message id, chat and a sha256 of the text, not the text itself.
"""
import hashlib
import json
import re
import time
import unicodedata

from . import db as dbmod

CONSENT_VERSION = "2026-11-20.v1"
CONSENT_TEXT = (
    "Happy AI is an AI assistant made for Himanshu. If you agree, it may read the messages you send him and prepare "
    "replies for him. It always says it is an AI, never pretends to be Himanshu, and you can stop it at any time by "
    "sending STOP.")
OPT_IN_HELP = 'To agree, the contact sends exactly: "START HAPPY AI" (or "YES HAPPY AI", "HAAN HAPPY AI").'

OPT_IN = {"start happy ai", "happy ai start", "yes happy ai", "happy ai yes", "haan happy ai", "happy ai haan",
          "i agree happy ai"}
REVOKE_EXACT = {"stop", "no", "nahi", "nahin", "na", "unsubscribe", "opt out", "stop ai", "stop happy ai",
                "happy ai stop", "no ai", "band karo", "mat bhejo", "ai band karo",
                "स्टॉप", "नहीं", "ना", "बंद करो", "मत भेजो"}
REVOKE_CONTAINS = ("stop happy ai", "happy ai stop", "dont want ai", "no ai please", "ai nahi chahiye",
                   "bot nahi chahiye", "stop the bot")

NOTE_MIN, NOTE_MAX = 10, 500


def normalize(text: str) -> str:
    """Lowercase, fold look-alike forms (NFKC: fullwidth letters etc.), drop invisible format characters, turn
    punctuation, symbols and emoji into spaces, collapse whitespace. Letters and marks of every script are kept,
    so Devanagari vowel signs survive."""
    out = []
    for ch in unicodedata.normalize("NFKC", text or "").lower():
        cat = unicodedata.category(ch)
        if ch in "'’":
            continue  # don't -> dont
        if cat == "Cf" or "︀" <= ch <= "️":
            continue  # zero-width characters, direction marks, emoji variation selectors
        out.append(" " if ch.isspace() or cat[0] in "PSC" else ch)
    return " ".join("".join(out).split())


OPT_IN = {normalize(p) for p in OPT_IN}  # phrases go through the same normalization as incoming text
REVOKE_EXACT = {normalize(p) for p in REVOKE_EXACT}
REVOKE_CONTAINS = tuple(normalize(p) for p in REVOKE_CONTAINS)


# "ye AI wala reply band kar", "bot ko band karo", "stop this ai": the AI itself + a stop verb, anywhere
_REVOKE_AI = re.compile(r"(?<!\w)(happy ai|ai|bot|chatbot|robot|assistant)(?!\w).{0,25}(?<!\w)(band kar|band karo|bandh karo|band kr|stop|mat bhejo|nahi chahiye|nahin chahiye|off kar|hatao)(?!\w)"
                        r"|(?<!\w)(stop|band karo|band kar|hatao)(?!\w).{0,10}(?<!\w)(this|ye|yeh|is)\s+(ai|bot)(?!\w)")

# "I don't want to talk to an AI", "not comfy with a machine", "ai se nahi", "bot ke saath convo nahi karni":
# the person refuses the AI itself. Asking for the real Himanshu without refusing the AI is NOT revocation.
_AI = r"(ai|bot|chatbot|machine|robot|assistant|auto ?repl\w*|मशीन|बॉट|एआई)"
_AI_ITSELF = r"(ai|bot|chatbot|machine|robot|मशीन|बॉट|एआई)"  # "assistant se nahi" can mean "I want Himanshu instead": not a refusal
_REVOKE_REFUSES_AI = re.compile(
    r"(?<!\w)(dont|do not|nahi|nahin|nai|not|no)\s+(\w+\s+){0,2}(talk|chat|speak|baat|deal|convo|conversation|interested|comfy|comfortable|reply|replies|replying)\w*"
    r"(\s+\w+){0,6}?\s+" + _AI + r"(?!\w)"
    r"|(?<!\w)" + _AI_ITSELF + r"(?!\w)\s*(se|ke saath|ke sath|से)\s+(\w+\s+){0,4}(nahi|nahin|nai|na|नहीं|बात नहीं)(?!\w)"
    r"|(?<!\w)" + _AI_ITSELF + r"\s*(से|ke saath|ke sath)\s+(\w+\s+){0,4}(बात|baat|convo)\s+(nahi|nahin|नहीं)")


def classify(text: str):
    """'grant', 'revoke' or None for one message. Revocation wins over everything else."""
    t = normalize(text)
    if not t:
        return None
    padded = f" {t} "
    if t in REVOKE_EXACT or any(f" {p} " in padded for p in REVOKE_CONTAINS) or _REVOKE_AI.search(t) or _REVOKE_REFUSES_AI.search(t):
        return "revoke"
    if t in OPT_IN:
        return "grant"
    return None


def _latest(conn, keys):
    if not keys:
        return None
    q = ",".join("?" * len(keys))
    return conn.execute(
        f"SELECT contact_key, status, version, source, granted_at, revoked_at, updated_at FROM consents "
        f"WHERE contact_key IN ({q}) ORDER BY updated_at DESC, status = 'revoked' DESC LIMIT 1", keys).fetchone()


def status(conn, ids, jid) -> dict:
    """{'valid': bool, 'status': none|granted|revoked|legacy_unverified|outdated|not_a_contact, ...} for a chat."""
    keys = ids.aliases(jid)
    if not keys:
        return {"valid": False, "status": "not_a_contact", "key": None}
    row = _latest(conn, keys)
    if row is None:
        return {"valid": False, "status": "none", "key": keys[0]}
    key, st, version, source, granted_at, revoked_at, updated_at = row
    if st == "granted" and version != CONSENT_VERSION:
        st = "outdated"
    return {"valid": st == "granted", "status": st, "key": keys[0], "version": version, "source": source,
            "granted_at": granted_at, "revoked_at": revoked_at, "updated_at": updated_at}


def _record(conn, *, key, event, source, actor, chat_jid=None, message_id=None, evidence=None, ts=None) -> bool:
    """One consent change, atomically: event row, current state, audit row. False if this message was already
    recorded (restart or duplicate delivery)."""
    ts = ts or time.time()
    ev = json.dumps(evidence or {}, ensure_ascii=False, sort_keys=True)
    version = CONSENT_VERSION if event == "granted" else None
    conn.execute("BEGIN IMMEDIATE")
    try:
        cur = conn.execute(
            "INSERT OR IGNORE INTO consent_events (ts, contact_key, event, source, version, chat_jid, message_id, "
            "evidence, actor) VALUES (?,?,?,?,?,?,?,?,?)",
            (ts, key, event, source, version, chat_jid, message_id, ev, actor))
        if cur.rowcount == 0:
            conn.execute("ROLLBACK")
            return False
        if event == "granted":
            conn.execute(
                "INSERT INTO consents (contact_key, status, version, source, evidence, granted_at, revoked_at, updated_at) "
                "VALUES (?, 'granted', ?, ?, ?, ?, NULL, ?) ON CONFLICT(contact_key) DO UPDATE SET status='granted', "
                "version=excluded.version, source=excluded.source, evidence=excluded.evidence, "
                "granted_at=excluded.granted_at, updated_at=excluded.updated_at",
                (key, version, source, ev, ts, ts))
        else:
            conn.execute(
                "INSERT INTO consents (contact_key, status, version, source, evidence, granted_at, revoked_at, updated_at) "
                "VALUES (?, 'revoked', NULL, ?, ?, NULL, ?, ?) ON CONFLICT(contact_key) DO UPDATE SET status='revoked', "
                "source=excluded.source, evidence=excluded.evidence, revoked_at=excluded.revoked_at, "
                "updated_at=excluded.updated_at",
                (key, source, ev, ts, ts))
        conn.execute("INSERT INTO audit (ts, item_id, event, detail, actor) VALUES (?,?,?,?,?)",
                     (ts, 0, f"consent:{event}", f"{key} via {source}", actor))
        conn.execute("COMMIT")
        return True
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def observe(conn, ids, *, chat_jid, message_id, text, ts=None, is_self=False):
    """Record a grant or revocation carried by one inbound message. Returns 'grant'/'revoke' if recorded, else None.
    Only individual chats count; groups, channels, broadcasts, status and the owner's own chat never do."""
    key = ids.canonical(chat_jid)
    if key is None or is_self:
        return None
    kind = classify(text)
    if kind is None:
        return None
    evidence = {"message_id": message_id, "chat_jid": chat_jid, "ts": ts,
                "text_sha256": hashlib.sha256((text or "").encode("utf-8")).hexdigest()}
    event = "granted" if kind == "grant" else "revoked"
    recorded = _record(conn, key=key, event=event, source="contact_message", actor="contact",
                       chat_jid=chat_jid, message_id=message_id, evidence=evidence, ts=ts)
    return kind if recorded else None


def grant_by_owner(conn, ids, jid, note):
    """The owner records that this contact agreed (e.g. on a call). A written evidence note is required."""
    key = ids.canonical(jid)
    if key is None:
        raise ValueError("consent can only be recorded for an individual contact")
    note = " ".join((note or "").split())
    if not NOTE_MIN <= len(note) <= NOTE_MAX:
        raise ValueError(f"describe how the contact agreed ({NOTE_MIN}-{NOTE_MAX} characters)")
    return _record(conn, key=key, event="granted", source="owner_recorded", actor="owner",
                   evidence={"note": note, "chat_jid": jid})


def revoke_by_owner(conn, ids, jid, reason=""):
    key = ids.canonical(jid)
    if key is None:
        raise ValueError("not an individual contact")
    return _record(conn, key=key, event="revoked", source="owner_revoked", actor="owner",
                   evidence={"reason": " ".join((reason or "").split())[:NOTE_MAX], "chat_jid": jid})


def open_db(path):
    """A dedicated connection for consent writes (see the module docstring)."""
    return dbmod.connect(path)
