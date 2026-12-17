"""Phase 2: owner consent controls on the dashboard, and the observer running inside the agent loop."""
import json
import os
import sys
import threading
from unittest import mock

import httpx

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agent import dashboard  # noqa: E402
from happyai import consent, db as dbmod, migrations as mig, observer  # noqa: E402
from test_agent import GRP, Base  # noqa: E402

PN, LID = "919000000001", "111111111111111"
LID_CHAT = f"{LID}@lid"  # real WhatsApp individual chats arrive with LID JIDs


class ConsentDashboard(Base):
    def setUp(self):
        super().setUp()
        mig.migrate(self.cfg.state_db, mig.agent_state_migrations())
        self.worker._contacts = lambda: ({}, {LID: PN})  # LID <-> phone map, as whatsmeow provides
        self.srv = dashboard.make_server(self.cfg, self.state, self.worker, "tok", port=0)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.c = httpx.Client(base_url=f"http://127.0.0.1:{self.srv.server_address[1]}")
        self.h = {"X-Agent-Token": "tok"}
        self.inbox("hello there", chat=LID_CHAT)  # this person has messaged, so they are listed

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.c.close()
        super().tearDown()

    def contact(self):
        rows = self.c.get("/api/consent", headers=self.h).json()["contacts"]
        return next(r for r in rows if r["chat_jid"] == LID_CHAT)

    def test_listing_shows_terms_and_default_no_consent(self):
        r = self.c.get("/api/consent", headers=self.h).json()
        self.assertEqual(r["version"], consent.CONSENT_VERSION)
        self.assertIn("STOP", r["text"])
        self.assertEqual((self.contact()["status"], self.contact()["valid"]), ("none", False))

    def test_owner_grant_needs_a_real_note_then_revoke(self):
        r = self.c.post("/api/consent/grant", json={"chat_jid": LID_CHAT, "note": "ok"}, headers=self.h)
        self.assertEqual(r.status_code, 400)
        self.assertIn("characters", r.json()["error"])
        self.assertFalse(self.contact()["valid"])
        r = self.c.post("/api/consent/grant", json={"chat_jid": f"{PN}@s.whatsapp.net", "note": "Agreed on a call on 20 Nov"},
                        headers=self.h)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(self.contact()["valid"])  # granted on the phone form, applies to the LID chat
        conn = dbmod.connect(self.cfg.state_db)
        try:
            ev = conn.execute("SELECT event, actor, evidence FROM consent_events").fetchall()
        finally:
            conn.close()
        self.assertEqual((ev[-1][0], ev[-1][1]), ("granted", "owner"))
        self.assertIn("Agreed on a call", json.loads(ev[-1][2])["note"])
        self.assertEqual(self.c.post("/api/consent/revoke", json={"chat_jid": LID_CHAT}, headers=self.h).status_code, 200)
        self.assertEqual(self.contact()["status"], "revoked")

    def test_groups_bad_input_and_auth_are_rejected(self):
        self.assertEqual(self.c.post("/api/consent/grant", json={"chat_jid": GRP, "note": "agreed on a call today"},
                                     headers=self.h).status_code, 400)
        self.assertEqual(self.c.post("/api/consent/grant", json={"note": "agreed on a call today"}, headers=self.h).status_code, 400)
        self.assertEqual(self.c.post("/api/consent/grant", json={"chat_jid": LID_CHAT, "note": "agreed on a call today"}).status_code, 401)
        r = self.c.get("/api/consent", headers={"Host": "evil.com", "X-Agent-Token": "tok"})
        self.assertEqual(r.status_code, 403)
        self.assertFalse(self.contact()["valid"])

    def test_page_has_the_consent_tab(self):
        html = self.c.get("/").text
        self.assertIn("['consent','Consent']", html)
        self.assertIn("Record consent", html)


class ObserverInTheLoop(Base):
    def setUp(self):
        super().setUp()
        mig.migrate(self.cfg.state_db, mig.agent_state_migrations())

    def decisions(self):
        conn = dbmod.connect(self.cfg.state_db)
        try:
            return conn.execute("SELECT message_id, outcome, reasons FROM policy_decisions ORDER BY id").fetchall()
        finally:
            conn.close()

    def test_loop_records_consent_and_decisions_without_sending(self):
        self.worker.observe_once()  # first run: start from now
        self.inbox("START HAPPY AI")
        self.inbox("what does he do?")
        self.inbox("@owner hi", chat=GRP, mentioned=1, count=1)
        self.worker.observe_once()
        rows = self.decisions()
        self.assertEqual([r[1] for r in rows], ["deny", "allow", "deny"])
        self.assertIn("group_chat", json.loads(rows[2][2]))
        self.assertEqual(self.sent, [])
        self.assertEqual(self.llm_calls, 0)

    def test_loop_survives_an_unexpected_error(self):
        stop = threading.Event()
        calls = []

        def boom():
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("simulated bug")
            stop.set()
        with mock.patch.object(self.worker, "observe_once", side_effect=boom):
            self.worker.cfg.poll_seconds = 0.01
            self.worker.run(stop)
        self.assertGreaterEqual(len(calls), 2)  # the loop kept going after the error
        self.assertEqual(observer.CHECKPOINT, "observer_checkpoint_seq")
