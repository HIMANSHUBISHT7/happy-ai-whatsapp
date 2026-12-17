"""Loopback-only dashboard (stdlib). State-changing calls need the local token in a header
(header tokens are not sent by browsers cross-site, so CSRF-safe); Host header is checked against rebinding."""
import json
import os
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from happyai import consent

from . import kb as kbmod, style

HTML = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui.html"), encoding="utf-8").read()


def load_token(path):
    if os.path.exists(path):
        return open(path).read().strip()
    tok = secrets.token_urlsafe(24)
    with open(path, "w") as f:
        f.write(tok)
    return tok


def make_server(cfg, state, worker, token, port=None):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):  # no request logging (no content)
            pass

        def _json(self, obj, code=200):
            b = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def _host_ok(self):
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
            return host in ("127.0.0.1", "localhost")

        def _authed(self):
            return secrets.compare_digest(self.headers.get("X-Agent-Token", ""), token)

        def do_GET(self):
            if not self._host_ok():
                return self._json({"error": "bad host"}, 403)
            u = urlparse(self.path)
            path, qs = u.path, parse_qs(u.query)
            if path == "/":
                b = HTML.replace("__TOKEN__", token).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                return self.wfile.write(b)
            if not self._authed():
                return self._json({"error": "unauthorized"}, 401)
            if path == "/api/status":
                return self._json({
                    "service": state.get("service"), "mode": state.get("mode"), "review": state.get("review"),
                    "counts": state.counts(),
                    "bridge": "up" if worker.bridge_healthy() else "down", "model": cfg.model or None,
                    "reminders_open": len(state.reminders()), "handoffs": len(state.convos("handoff")),
                    "gaps": len(worker.gaps()), "owner": cfg.owner_name, "bot": cfg.bot_name})
            if path == "/api/items":
                st = qs.get("status", [None])[0]
                st = None if st in (None, "", "all") else st
                return self._json({"items": worker.enrich(state.items(st, 60))})
            if path == "/api/reminders":
                out = []
                for r in state.reminders():
                    d = dict(r)
                    d["number"] = worker.phone_for(d["chat_jid"])
                    d["when"] = __import__("time").strftime("%Y-%m-%d %H:%M", __import__("time").localtime(d["ts"]))
                    out.append(d)
                return self._json({"reminders": out})
            if path == "/api/convos":
                out = []
                for c in state.convos(qs.get("state", [None])[0]):
                    d = dict(c)
                    d["name"] = worker.display_name(d["chat_jid"])
                    d["number"] = worker.phone_for(d["chat_jid"])
                    out.append(d)
                return self._json({"convos": out})
            if path == "/api/kb":
                k = kbmod.load(state)
                k["score"], k["missing"] = kbmod.completeness(k)
                return self._json(k)
            if path == "/api/gaps":
                return self._json({"gaps": worker.gaps()})
            if path == "/api/consent":
                return self._json({"version": consent.CONSENT_VERSION, "text": consent.CONSENT_TEXT,
                                   "how_to_opt_in": consent.OPT_IN_HELP, "contacts": worker.consent_overview()})
            self._json({"error": "not found"}, 404)

        def do_POST(self):
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = -1
            if not 0 <= n <= 100_000:
                self.close_connection = True
                return self._json({"error": "too large"}, 413)
            raw = self.rfile.read(n)  # always drain first: replying with unread data makes Windows reset the socket
            if not self._host_ok():
                return self._json({"error": "bad host"}, 403)
            if not self._authed():
                return self._json({"error": "unauthorized"}, 401)
            try:
                body = json.loads(raw or b"{}")
                if not isinstance(body, dict):
                    raise ValueError
            except ValueError:
                return self._json({"error": "bad json"}, 400)
            p = self.path
            if p == "/api/service":
                if not body.get("on"):
                    worker.stop_service()
                elif worker.start_service() == "shadow_mode":
                    return self._json({"error": "shadow_mode"}, 409)
            elif p == "/api/review":
                state.set("review", "1" if body.get("on") else "0")
            elif p == "/api/contact":
                if body.get("policy") not in ("block", "manual", None):
                    return self._json({"error": "bad policy"}, 400)
                state.set_policy(body["chat_jid"], body.get("policy"), body.get("style"))
            elif p == "/api/style":
                return self._json({"profile": style.save_style(state, body["category"], body.get("examples", []))})
            elif p == "/api/kb":
                kbmod.save(state, body)
            elif p in ("/api/consent/grant", "/api/consent/revoke"):
                if not isinstance(body.get("chat_jid"), str):
                    return self._json({"error": "chat_jid is required"}, 400)
                try:
                    st = worker.consent_change(body["chat_jid"], p.endswith("/grant"), str(body.get("note", ""))[:1000])
                except ValueError as e:
                    return self._json({"error": str(e)}, 400)
                return self._json({"status": st})
            elif p == "/api/teach":
                worker.teach(int(body["id"]), str(body.get("question", "")), str(body.get("answer", "")))
            elif p == "/api/preview":
                return self._json(worker.preview(str(body.get("text", ""))[:1000]))
            elif p == "/api/dismiss":
                state.dismiss_reminder(int(body["id"]))
            elif p == "/api/resume":
                worker.resume_chat(body["chat_jid"])
            elif p == "/api/reject":
                state.transition(int(body["id"]), ("awaiting_approval", "drafted"), "rejected")
            elif p == "/api/approve":
                result = worker.send_item(int(body["id"]), body.get("text"))
                return self._json({"result": result}, 409 if result == "shadow_mode" else 200)
            else:
                return self._json({"error": "not found"}, 404)
            self._json({"ok": True})

    return ThreadingHTTPServer(("127.0.0.1", port if port is not None else cfg.dashboard_port), H)
