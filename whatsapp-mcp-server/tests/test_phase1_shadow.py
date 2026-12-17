"""Phase 1: once the database is migrated (mode=shadow) nothing in the agent can start sending or send."""
import os
import sys
import threading

import httpx

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agent import dashboard  # noqa: E402
from happyai import migrations as mig  # noqa: E402
from test_agent import JID, Base  # noqa: E402


class ShadowMode(Base):
    def setUp(self):
        super().setUp()
        mig.migrate(self.cfg.state_db, mig.agent_state_migrations())  # what the real cutover does
        self.srv = dashboard.make_server(self.cfg, self.state, self.worker, "tok", port=0)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.c = httpx.Client(base_url=f"http://127.0.0.1:{self.srv.server_address[1]}")
        self.h = {"X-Agent-Token": "tok"}

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.c.close()
        super().tearDown()

    def test_service_cannot_start_and_nothing_is_processed(self):
        self.assertEqual(self.c.get("/api/status", headers=self.h).json()["mode"], "shadow")
        r = self.c.post("/api/service", json={"on": True}, headers=self.h)
        self.assertEqual((r.status_code, r.json()), (409, {"error": "shadow_mode"}))
        self.assertEqual(self.state.get("service"), "off")
        self.state.set("service", "on")  # even a forced switch in the database is ignored
        self.assertFalse(self.worker.service_on())
        self.inbox("hello")
        self.assertEqual(self.worker.poll_once(), 0)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.c.post("/api/service", json={"on": False}, headers=self.h).status_code, 200)  # stop still works

    def test_approve_is_refused_without_any_bridge_call(self):
        calls = []
        self.worker.http = httpx.Client(transport=httpx.MockTransport(lambda req: calls.append(req.url.path)))
        item_id = self.state.claim(JID, "m1", 1)
        self.state.update(item_id, "awaiting_approval", "reply", draft="a proposal")
        r = self.c.post("/api/approve", json={"id": item_id, "text": "edited"}, headers=self.h)
        self.assertEqual((r.status_code, r.json()), (409, {"result": "shadow_mode"}))
        self.assertEqual(self.worker.send_item(item_id), "shadow_mode")
        self.assertEqual(calls, [])  # not even a health check
        self.assertEqual(self.state.item(item_id)["status"], "awaiting_approval")
        self.assertEqual(self.state.item(item_id)["draft"], "a proposal")

    def test_page_has_the_shadow_mode_view(self):
        html = self.c.get("/").text
        self.assertIn("SHADOW MODE · SENDING OFF", html)
        self.assertIn("Proposal · not sent (Shadow Mode)", html)
