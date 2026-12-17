"""Poller + conversation pipeline. Never opens a WhatsApp session; sends go through the existing bridge.

Direct chats:  new -> intro + consent question -> (yes / carried on) active -> replies with context
               "no" / "I want to talk to sir" / sensitive / unsure -> hand-off: reminder to the owner, bot goes quiet
               until the owner replies manually in that chat, then it resumes normally.
Group chats:   never answered (Happy AI 2.0, directive 3.4).
Happy AI 2.0 runs in Shadow Mode: the service can never be on, so this legacy pipeline is dormant; the shadow
observer (happyai.observer) records consent and policy decisions for every new message instead.
"""
import json
import os
import re
import sqlite3
import time
from datetime import datetime

import httpx

from happyai import consent, observer
from happyai.identity import Identities

from . import flow, intents, kb as kbmod, llm, policy, style


def to_epoch(ts):
    if isinstance(ts, (int, float)):
        return float(ts)
    s = str(ts).split(" m=")[0].strip()
    s = re.sub(r"(\.\d{6})\d+", r"\1", s)
    s = s.replace(" +0000 UTC", "+00:00")
    try:
        return datetime.fromisoformat(s).timestamp()
    except ValueError:
        return None


class Worker:
    def __init__(self, cfg, state, http=None, llm_client=None):
        self.cfg, self.state = cfg, state
        self.http = http or httpx.Client(timeout=30)
        self.llm_client = llm_client
        self._info, self._info_t = {}, 0.0

    # ---- messages.db access (read-only) ----
    def _ro(self):
        db = sqlite3.connect(f"file:{self.cfg.messages_db}?mode=ro", uri=True, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=10000")
        return db

    def max_seq(self):
        db = self._ro()
        try:
            return db.execute("SELECT COALESCE(MAX(seq),0) FROM agent_inbox").fetchone()[0]
        except sqlite3.OperationalError:
            return 0
        finally:
            db.close()

    def fetch_inbox(self, limit=50):
        db = self._ro()
        try:
            return db.execute(
                "SELECT * FROM agent_inbox WHERE seq > ? ORDER BY seq LIMIT ?", (self.state.checkpoint(), limit)).fetchall()
        except sqlite3.OperationalError:
            return []
        finally:
            db.close()

    def context(self, chat_jid):
        """Recent conversation of this exact chat, oldest first, as [{'role','content'}].

        role is 'contact', 'owner' (typed by you on your phone) or 'bot' (Happy Bot's own earlier replies; the bridge
        does not store messages it sends, so they come from our own send log)."""
        db = self._ro()
        try:
            rows = db.execute(
                "SELECT content, is_from_me, timestamp FROM messages WHERE chat_jid=? AND content != '' "
                "ORDER BY timestamp DESC LIMIT ?", (chat_jid, self.cfg.context_messages)).fetchall()
        finally:
            db.close()
        sent = {self._plain(t) for t in self.state.bot_texts(chat_jid)}
        events = []
        for r in rows:
            ts = to_epoch(r["timestamp"]) or 0
            if r["is_from_me"]:
                if self._plain(r["content"]) in sent:
                    continue  # echo of a bot message, added below from the send log
                events.append((ts, "owner", r["content"]))
            else:
                events.append((ts, "contact", r["content"]))
        for r in self.state.db.execute(
                "SELECT ts, text FROM bot_sent WHERE chat_jid=? ORDER BY ts DESC LIMIT ?", (chat_jid, self.cfg.context_messages)):
            events.append((r["ts"], "bot", r["text"].split("\n\n\u2014 " + self.cfg.bot_name)[0]))  # drop the signature line
        events.sort(key=lambda e: e[0])
        out, total = [], 0
        for ts, role, content in reversed(events[-self.cfg.context_messages:]):
            total += len(content)
            if total > self.cfg.context_max_chars:
                break
            out.append({"role": role, "content": content})
        return list(reversed(out))

    def manual_reply_ts(self, chat_jid):
        """Time of the owner's latest own reply in this chat, ignoring anything the bot itself sent."""
        db = self._ro()
        try:
            rows = db.execute(
                "SELECT content, timestamp FROM messages WHERE chat_jid=? AND is_from_me=1 "
                "ORDER BY timestamp DESC LIMIT 15", (chat_jid,)).fetchall()
        finally:
            db.close()
        bot = {self._plain(t) for t in self.state.bot_texts(chat_jid)}
        for r in rows:
            if self._plain(r["content"]) in bot:
                continue
            return to_epoch(r["timestamp"])
        return None

    def _plain(self, text):
        return re.sub(r"\s+", " ", (text or "").split("— " + self.cfg.bot_name)[0]).strip().lower()

    # ---- bridge ----
    def bridge_info(self):
        if time.time() - self._info_t < 20 and self._info:
            return self._info
        try:
            r = self.http.get(f"{self.cfg.bridge_url}/api/health", timeout=3)
            j = r.json()
            self._info = j if j.get("connected") and j.get("logged_in") else {}
        except (httpx.HTTPError, ValueError):
            self._info = {}
        self._info_t = time.time()
        return self._info

    def bridge_healthy(self):
        self._info_t = 0  # always a fresh answer for send decisions
        return bool(self.bridge_info())

    def is_self(self, chat_jid):
        info = self.bridge_info()
        user = chat_jid.split("@")[0]
        return any(v and v.split("@")[0] == user for v in (info.get("me_jid"), info.get("me_lid")))

    # ---- names (for reminders and the dashboard) ----
    def _contacts(self):
        if getattr(self, "_cc", None) is not None and time.time() - self._cc_t < 300:
            return self._cc
        names, lid2pn = {}, {}
        path = os.path.join(os.path.dirname(self.cfg.messages_db), "whatsapp.db")
        try:
            db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
            try:
                for jid, full, first, push, biz in db.execute(
                        "SELECT their_jid, full_name, first_name, push_name, business_name FROM whatsmeow_contacts"):
                    n = next((x.strip() for x in (full, first, push, biz) if x and x.strip()), None)
                    if n:
                        names[jid] = n
                for lid, pn in db.execute("SELECT lid, pn FROM whatsmeow_lid_map"):
                    lid2pn[lid] = pn
            finally:
                db.close()
        except sqlite3.Error:
            pass
        self._cc, self._cc_t = (names, lid2pn), time.time()
        return self._cc

    def phone_for(self, jid):
        user, _, server = jid.partition("@")
        if server == "lid":
            pn = self._contacts()[1].get(user)
            return "+" + pn if pn else None
        if server == "s.whatsapp.net":
            return "+" + user
        return None

    def resolve_name(self, jid):
        names, lid2pn = self._contacts()
        user, _, server = jid.partition("@")
        if jid in names:
            return names[jid]
        if server == "lid" and user in lid2pn:
            return names.get(lid2pn[user] + "@s.whatsapp.net") or "+" + lid2pn[user]
        if server == "s.whatsapp.net":
            return "+" + user
        return user

    def display_name(self, jid):
        db = self._ro()
        try:
            c = db.execute("SELECT name FROM chats WHERE jid=?", (jid,)).fetchone()
        except sqlite3.OperationalError:
            c = None
        finally:
            db.close()
        saved = c["name"] if c and c["name"] and c["name"] != jid.split("@")[0] else None
        return saved or self.resolve_name(jid)

    def enrich(self, items):
        """Add display info (contact name, group/individual, incoming text, recent chat) for the dashboard."""
        out = []
        db = self._ro()
        try:
            for it in items:
                d = dict(it)
                jid = d["chat_jid"]
                m = db.execute("SELECT content, media_type, timestamp, sender FROM messages WHERE id=? AND chat_jid=?",
                               (d["message_id"], jid)).fetchone() if d.get("message_id") else None
                recent = db.execute(
                    "SELECT content, is_from_me, media_type FROM messages WHERE chat_jid=? ORDER BY timestamp DESC LIMIT 4",
                    (jid,)).fetchall()
                number = jid.split("@")[0]
                d["is_group"] = jid.endswith("@g.us")
                d["is_channel"] = jid.endswith("@newsletter") or jid.endswith("@broadcast")
                d["name"] = self.display_name(jid)
                d["number"] = self.phone_for(jid) or number
                if m and m["content"]:
                    d["incoming"] = m["content"]
                elif m and m["media_type"]:
                    d["incoming"] = "[" + m["media_type"] + "]"
                else:
                    d["incoming"] = ""
                if m and m["sender"] and d["is_group"]:
                    d["incoming_sender"] = self.resolve_name(m["sender"] + ("@lid" if len(m["sender"]) > 12 else "@s.whatsapp.net"))
                else:
                    d["incoming_sender"] = None
                d["msg_time"] = str(m["timestamp"])[:16] if m else None
                d["recent"] = [{"me": bool(r["is_from_me"]), "text": r["content"] or ("[" + str(r["media_type"]) + "]")}
                               for r in reversed(recent)]
                out.append(d)
        except sqlite3.OperationalError:
            return [dict(i) for i in items]
        finally:
            db.close()
        return out

    # ---- service switch ----
    def service_on(self):
        # Shadow Mode (set by migration 3) is never "on", whatever the stored switch says.
        return self.state.get("service") == "on" and self.state.get("mode") != "shadow"

    def start_service(self):
        """Start button: begin from now, so nothing that arrived while stopped is answered."""
        if self.state.get("mode") == "shadow":
            # shortcut: legacy auto-send flow stays reachable on unmigrated test DBs, removed with the old worker (Phase 3/5)
            self.state.audit(0, "service", "refused:shadow_mode")
            return "shadow_mode"
        self.state.set_checkpoint(self.max_seq())
        self.state.set("service", "on")
        self.state.audit(0, "service", "on")
        if self.llm_client is None:
            llm.warm_async(self.cfg)  # load the model now so the first reply is fast
        return "on"

    def stop_service(self):
        self.state.set("service", "off")
        self.state.audit(0, "service", "off")

    # ---- pipeline ----
    def poll_once(self):
        if not self.service_on():
            return 0
        n = 0
        for row in self.fetch_inbox():
            if not self.service_on():
                break
            if row["chat_jid"].endswith(("@newsletter", "@broadcast")):
                self.state.set_checkpoint(row["seq"])  # channels / status: not ours to handle, not even logged
                continue
            item_id = self.state.claim(row["chat_jid"], row["message_id"], row["seq"])
            self.state.set_checkpoint(row["seq"])  # checkpoint after the atomic claim
            if item_id is not None:
                self.process(item_id, row)
                n += 1
        self.retry_failed_generation()
        return n

    def skip(self, item_id, reason):
        self.state.update(item_id, "skipped", reason)

    def process(self, item_id, row):
        jid, content, media = row["chat_jid"], row["content"] or "", row["media_type"]
        reason = policy.basic_skip(self.state, chat_jid=jid, content=content, media_type=media, is_self=self.is_self(jid))
        if reason:
            return self.skip(item_id, reason)
        if self.state.sends_last_hour(jid) >= self.cfg.rate_limit_per_hour:
            return self.skip(item_id, "rate_limited")
        if jid.endswith("@g.us"):
            return self.skip(item_id, "group_chat")  # directive 3.4: groups are never answered, mention or not
        return self._direct(item_id, row)

    # -- individual chats: consent -> chat -> hand-off --
    def _direct(self, item_id, row):
        jid, text = row["chat_jid"], row["content"]
        convo = self.state.convo(jid)
        st = convo["state"] if convo else "new"
        manual = self.manual_reply_ts(jid)
        if st == "handoff":
            if manual and manual > (convo["handoff_ts"] or 0):
                self.state.set_convo(jid, "active", "resumed_after_owner_reply")
                st = "active"
            else:
                return self.skip(item_id, "handoff_waiting")
        if manual and time.time() - manual < self.cfg.cooldown_seconds:
            return self.skip(item_id, "owner_replied_recently")

        if st == "new":
            return self._deliver(item_id, flow.say(flow.INTRO, self.cfg), post="consent_asked", reason="consent_question")
        if st == "awaiting_consent":
            verdict = flow.consent(text)
            if verdict == "no":
                reason = "asked_for_owner" if flow.wants_owner(text) else "declined_bot"
                return self._handoff(item_id, row, reason, flow.HANDOFF_MSG)
            # yes / carried on -> they agreed; fall through and answer using the conversation context
        elif flow.wants_owner(text):
            return self._handoff(item_id, row, "asked_for_owner", flow.HANDOFF_MSG)
        if policy.is_sensitive(text):
            return self._handoff(item_id, row, "sensitive", flow.SENSITIVE_MSG)
        self._generate(item_id, row)

    def _handoff(self, item_id, row, reason, message):
        jid = row["chat_jid"]
        self.state.set_convo(jid, "handoff", reason)  # stop immediately, even if the courtesy message fails
        name = self.display_name(jid)
        rid = self.state.add_reminder(jid, name, reason, flow.snippet(row["content"]))
        self._deliver(item_id, flow.say(message, self.cfg), wrap=True, reason=reason)
        self._notify_owner(rid, jid, name, reason, row["content"])

    def compose(self, text, history, is_group=False):
        """Decide what to say. Returns {'kind': 'reply'|'handoff'|'skip', 'text', 'reason', 'via', 'remind'}.

        Order: fixed intents (identity, capabilities, greeting...) -> topics you reserved for yourself -> approved FAQ
        answers -> the model with the structured knowledge base. Raises llm.LLMError if the model is needed but down."""
        kb = kbmod.load(self.state)
        language = intents.lang(text)
        intent = intents.detect(text)
        if intent:
            reply = intents.answer(intent, language, self.cfg, kb)
            if reply is None:
                return {"kind": "skip", "reason": "acknowledgement", "via": "intent"}
            return {"kind": "reply", "text": reply, "via": "intent:" + intent, "remind": intent == "where_owner",
                    "reason": "asked_about_owner" if intent == "where_owner" else "reply"}
        hit = kbmod.handoff_hit(kb, text)
        if hit:
            return {"kind": "handoff", "reason": "needs_owner", "via": "topic:" + hit}
        faq = kbmod.faq_best(kb, text)
        if faq:
            return {"kind": "reply", "text": faq["a"], "via": "faq", "reason": "reply"}
        msgs = llm.build_messages(self.cfg, kbmod.render(kb, self.cfg.owner_name),
                                  kbmod.faq_hints(kb, text) + kbmod.note_hits(kb, text), history,
                                  text, language, is_group)
        reply = llm.generate(self.cfg, msgs, self.llm_client)
        if reply is None or reply == llm.HANDOFF:
            return {"kind": "handoff", "reason": "needs_owner", "via": "model"}
        if policy.is_sensitive(reply):
            return {"kind": "handoff", "reason": "sensitive", "via": "model"}
        if llm.is_bad_reply(reply, text):
            return {"kind": "handoff", "reason": "needs_owner", "via": "model_rejected"}
        return {"kind": "reply", "text": reply, "via": "model", "reason": "reply"}

    def gaps(self):
        """Questions the bot could not answer (handed to the owner) that the owner has not taught yet."""
        taught = set(json.loads(self.state.get("taught") or "[]"))
        seen, out = set(), []
        for i in self.enrich(self.state.items(None, 200)):
            if i.get("reason") not in ("needs_owner", "ai_unavailable", "model_no_reply") or i["id"] in taught:
                continue
            q = (i.get("incoming") or "").strip()
            if not q or q.lower() in seen or i.get("is_group") and not i.get("incoming"):
                continue
            seen.add(q.lower())
            out.append({"id": i["id"], "name": i["name"], "question": q[:300], "msg_time": i.get("msg_time", "")})
        return out[:30]

    def teach(self, item_id, question, answer):
        kbmod.add_faq(self.state, question, answer)
        taught = set(json.loads(self.state.get("taught") or "[]")) | {int(item_id)}
        self.state.set("taught", json.dumps(sorted(taught)[-500:]))

    def preview(self, text):
        """Dashboard 'try the bot': what would it say to this message? Sends nothing, stores nothing."""
        try:
            c = self.compose(text, [])
        except llm.LLMError as e:
            return {"kind": "error", "text": str(e)}
        if c["kind"] == "reply":
            return {"kind": "reply", "text": flow.wrap(c["text"], self.cfg), "via": c["via"]}
        if c["kind"] == "handoff":
            return {"kind": "handoff", "text": flow.wrap(flow.say(flow.UNSURE_MSG, self.cfg), self.cfg), "via": c["via"]}
        return {"kind": "skip", "text": "(no reply: " + c["reason"] + ")", "via": c["via"]}

    def _generate(self, item_id, row, is_group=False):
        jid = row["chat_jid"]
        try:
            c = self.compose(row["content"], self.context(jid), is_group)
        except llm.LLMError as e:
            self.state.update(item_id, "received", f"gen_error:{e}", bump_attempt=True)
            if self.state.item(item_id)["attempts"] >= self.cfg.max_attempts:
                if is_group:
                    return self.skip(item_id, "ai_unavailable")
                return self._handoff(item_id, row, "ai_unavailable", flow.DOWN_MSG)
            return
        if c["kind"] == "skip":
            return self.skip(item_id, c["reason"])
        if c["kind"] == "handoff":
            if is_group:
                return self.skip(item_id, "model_no_reply")
            msg = flow.SENSITIVE_MSG if c["reason"] == "sensitive" else flow.UNSURE_MSG
            return self._handoff(item_id, row, c["reason"], msg)
        if c.get("remind") and not is_group:  # asked where/what he is doing: answer, and tell the owner, no hand-off
            name = self.display_name(jid)
            rid = self.state.add_reminder(jid, name, "asked_about_owner", flow.snippet(row["content"]))
            self._notify_owner(rid, jid, name, "asked_about_owner", row["content"])
        self._deliver(item_id, flow.wrap(c["text"], self.cfg), post=None if is_group else "active", reason=c["via"])

    def _deliver(self, item_id, text, post=None, wrap=False, reason=None):
        """Send now, or hold for approval when 'review replies first' is on."""
        if wrap:
            text = flow.wrap(text, self.cfg)
        if self.state.get("review") == "1":
            return self.state.update(item_id, "awaiting_approval", reason, draft=text, post=post)
        self.state.update(item_id, "drafted", reason, draft=text, post=post)
        self.send_item(item_id)

    def retry_failed_generation(self):
        """Items left in 'received' after a model error are retried (bounded by max_attempts)."""
        for it in self.state.items("received", limit=20):
            if it["attempts"] and it["attempts"] < self.cfg.max_attempts and time.time() - it["updated"] > self.cfg.retry_wait_seconds:
                row = self._inbox_row(it["inbox_seq"])
                if row:
                    self.process(it["id"], row)

    def _inbox_row(self, seq):
        db = self._ro()
        try:
            return db.execute("SELECT * FROM agent_inbox WHERE seq=?", (seq,)).fetchone()
        finally:
            db.close()

    # ---- reminders to the owner ----
    REASONS = {"asked_for_owner": "asked to talk to you directly", "declined_bot": "didn't want to chat with the bot",
               "sensitive": "sent something important/sensitive", "needs_owner": "needs an answer only you can give",
               "ai_unavailable": "wrote while the AI was unavailable",
               "asked_about_owner": "asked where you are / what you are doing"}

    def _notify_owner(self, rid, jid, name, reason, content):
        if not self.cfg.self_reminders or not self.service_on():
            return
        me = self.bridge_info().get("me_jid")
        if not me:
            return
        text = (f"\U0001F514 *{self.cfg.bot_name} reminder*\n{name} ({self.phone_for(jid) or jid.split('@')[0]}) "
                f"{self.REASONS.get(reason, reason)}.\nTheir message: \"{flow.snippet(content)}\"\n"
                + ("I've stopped replying in that chat until you reply there yourself." if reason != "asked_about_owner"
                   else "I told them you're unavailable and offered to pass on a message."))
        try:
            r = self.http.post(f"{self.cfg.bridge_url}/api/send", json={"recipient": me, "message": text})
            if r.status_code == 200 and r.json().get("success") is True:
                self.state.mark_reminder_sent(rid)
        except (httpx.HTTPError, ValueError):
            pass  # still visible on the dashboard

    # ---- sending ----
    def send_item(self, item_id, text=None):
        """Send once. Ambiguous outcomes become 'uncertain' and are never retried automatically."""
        if self.state.get("mode") == "shadow":
            self.state.audit(item_id, "send", "refused:shadow_mode")
            return "shadow_mode"
        it = self.state.item(item_id)
        body = text if text is not None else it["draft"]
        if not body:
            return "no_draft"
        if not self.bridge_healthy():
            return "bridge_unavailable"  # unambiguous: nothing sent, state unchanged
        if not self.state.transition(item_id, ("drafted", "awaiting_approval"), "sending"):
            return "not_sendable"
        try:
            r = self.http.post(f"{self.cfg.bridge_url}/api/send", json={"recipient": it["chat_jid"], "message": body})
        except httpx.ConnectError:
            self.state.update(item_id, "failed", "bridge_connect_error")
            return "failed"
        except httpx.HTTPError:
            self.state.update(item_id, "uncertain", "send_outcome_unknown")
            return "uncertain"
        ok = False
        try:
            ok = r.status_code == 200 and r.json().get("success") is True
        except ValueError:
            pass
        if not ok:
            self.state.update(item_id, "failed", f"bridge_rejected:{r.status_code}")
            return "failed"
        self.state.record_send(it["chat_jid"], body)
        self.state.update(item_id, "sent", "ok", draft=body)
        self._after_sent(it)
        return "sent"

    def _after_sent(self, it):
        jid = it["chat_jid"]
        cur = self.state.convo(jid)
        if it["post"] == "consent_asked":
            self.state.set_convo(jid, "awaiting_consent", "intro_sent")
        elif it["post"] == "active" and (not cur or cur["state"] != "handoff"):
            self.state.set_convo(jid, "active", "replying")

    def resume_chat(self, chat_jid):
        """Dashboard 'Resume bot': let the bot talk in this chat again."""
        self.state.set_convo(chat_jid, "active", "resumed_from_dashboard")

    def identities(self):
        return Identities(self._contacts()[1])

    # ---- consent (dashboard) ----
    def consent_overview(self, limit=150):
        """Individual contacts (most recent first, LID and phone forms merged) with their consent status."""
        ids = self.identities()
        jids = []
        db = self._ro()
        try:
            jids += [r[0] for r in db.execute(
                "SELECT chat_jid FROM agent_inbox GROUP BY chat_jid ORDER BY MAX(seq) DESC LIMIT ?", (limit,))]
            jids += [r[0] for r in db.execute(
                "SELECT jid FROM chats WHERE jid LIKE '%@lid' OR jid LIKE '%@s.whatsapp.net' "
                "ORDER BY last_message_time DESC LIMIT ?", (limit,))]
        except sqlite3.OperationalError:
            pass
        finally:
            db.close()
        conn = consent.open_db(self.cfg.state_db)
        try:
            jids += [r[0] for r in conn.execute("SELECT contact_key FROM consents ORDER BY updated_at DESC")]
            seen, out = set(), []
            for jid in jids:
                key = ids.canonical(jid)
                if not key or key in seen or self.is_self(jid):
                    continue
                seen.add(key)
                st = consent.status(conn, ids, jid)
                out.append({"chat_jid": key, "name": self.display_name(jid), "phone": ids.phone(key) or ids.phone(jid),
                            **{k: st.get(k) for k in ("status", "valid", "source", "granted_at", "revoked_at")}})
            return out
        finally:
            conn.close()

    def consent_change(self, chat_jid, grant, note=""):
        """Owner action from the dashboard. Raises ValueError with a message the owner can act on."""
        conn = consent.open_db(self.cfg.state_db)
        try:
            ids = self.identities()
            if grant:
                consent.grant_by_owner(conn, ids, chat_jid, note)
            else:
                consent.revoke_by_owner(conn, ids, chat_jid, note)
            return consent.status(conn, ids, chat_jid)
        finally:
            conn.close()

    def observe_once(self):
        """Phase 2 shadow observer: consent changes and input policy decisions for new messages. Never sends."""
        return observer.run_once(self.cfg.state_db, self.cfg.messages_db, self.identities(), is_self=self.is_self,
                                 owner_topics=kbmod.load(self.state).get("handoff_topics", ""),
                                 rate_limit=self.cfg.rate_limit_per_hour)

    def run(self, stop):
        self.state.recover_stale()
        self.stop_service()  # after any restart the owner must press Start again
        last_error = None
        while not stop.is_set():
            try:
                self.observe_once()  # runs even with the service off: a STOP must be recorded the moment it arrives
                self.poll_once()
            except sqlite3.OperationalError:
                pass  # busy DB; try next cycle
            except Exception as e:  # noqa: BLE001 - keep the loop alive, and say why once (not every second)
                if repr(e) != last_error:
                    last_error = repr(e)
                    print("worker loop error:", last_error, flush=True)
            stop.wait(self.cfg.poll_seconds)
