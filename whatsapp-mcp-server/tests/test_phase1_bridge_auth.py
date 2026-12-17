"""Phase 1: the MCP server sends the bridge secret; the Happy AI agent must never hold it."""
import json
import os
import re
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import whatsapp  # noqa: E402  (the MCP server's bridge client)

SECRET = "a" * 64


class StubBridge(BaseHTTPRequestHandler):
    seen = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        StubBridge.seen.append((self.path, self.headers.get("X-Bridge-Secret"), body))
        if self.headers.get("X-Bridge-Secret") != SECRET:
            self.send_response(401)
            self.end_headers()
            self.wfile.write(b"unauthorized")
            return
        out = json.dumps({"success": True, "message": "stub ok"}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(out)


class McpToBridge(unittest.TestCase):
    def setUp(self):
        StubBridge.seen = []
        self.srv = HTTPServer(("127.0.0.1", 0), StubBridge)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)  # cleanups run last-in-first-out: shut down, then close
        self.addCleanup(self.srv.shutdown)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/api"

    def with_secret_file(self, content):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "bridge_secret.txt")
        if content is not None:
            with open(p, "w", encoding="utf-8") as f:
                f.write(content + "\n")
        return mock.patch.multiple(whatsapp, BRIDGE_SECRET_PATH=p, WHATSAPP_API_BASE_URL=self.url)

    def test_send_message_carries_the_secret(self):
        with self.with_secret_file(SECRET):
            ok, msg = whatsapp.send_message("919999999999", "hello")
        self.assertTrue(ok, msg)
        self.assertEqual(StubBridge.seen[0][1], SECRET)
        self.assertEqual(StubBridge.seen[0][2], {"message": "hello", "recipient": "919999999999"})  # payload unchanged

    def test_download_media_carries_the_secret(self):
        with self.with_secret_file(SECRET):
            whatsapp.download_media("m1", "c1@s.whatsapp.net")
        self.assertEqual(StubBridge.seen[0][0], "/api/download")
        self.assertEqual(StubBridge.seen[0][1], SECRET)

    def test_missing_secret_file_is_reported_not_crashed(self):
        with self.with_secret_file(None):
            ok, msg = whatsapp.send_message("919999999999", "hello")
        self.assertFalse(ok)
        self.assertIsNone(StubBridge.seen[0][1])  # no header was invented


class CapabilitySeparation(unittest.TestCase):
    """Shadow Mode is structural: the agent code must not know the secret or the header name."""

    def agent_sources(self):
        base = os.path.join(ROOT, "agent")
        for dirpath, _, files in os.walk(base):
            for f in files:
                if f.endswith((".py", ".html")):
                    p = os.path.join(dirpath, f)
                    with open(p, encoding="utf-8") as fh:
                        yield p, fh.read()

    def test_agent_never_references_the_bridge_secret(self):
        for p, text in self.agent_sources():
            self.assertNotRegex(text, r"(?i)bridge[_-]secret|X-Bridge-Secret", p)

    def test_agent_config_has_no_path_to_the_secret(self):
        from agent import config
        cfg = config.Config()
        for v in vars(cfg).values():
            self.assertFalse(isinstance(v, str) and re.search(r"bridge_secret", v), v)


if __name__ == "__main__":
    unittest.main()
