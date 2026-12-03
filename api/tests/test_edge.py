# -*- coding: utf-8 -*-
"""
젯슨 엣지 서버 연동 시험 (2026-12-02, api 0.9.16) — 가짜 에이전트(HTTP)를 띄워 확인한다.

    cd api && python -m unittest -v tests.test_edge
"""
import asyncio
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ.setdefault("AUTH_MODE", "required")
os.environ.setdefault("SUPABASE_JWT_SECRET", "test-secret-for-unit-tests-32bytes!!")
os.environ.setdefault("SUPABASE_ISSUER", "https://test.supabase.co/auth/v1")
os.environ.setdefault("SUPABASE_URL", "")
os.environ.setdefault("SUPABASE_SERVICE_KEY", "")
os.environ.setdefault("SUPABASE_JWKS_URL", "")
os.environ.setdefault("INSTANCES_STATIC", "jetson-01:CUBE001;jetson-02:CUBE002")
os.environ.setdefault("BROKER_ADMIN", "0")
os.environ.setdefault("WRITER_ENABLED", "0")
os.environ.setdefault("INFLUX_TOKEN", "")
os.environ.setdefault("SNAPSHOT_DIR", tempfile.mkdtemp(prefix="smartcube-snap-"))

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import jwt  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import edge, main  # noqa: E402

KEY = "edge-test-key"
received = []


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        d = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(d)))
        self.end_headers()
        self.wfile.write(d)

    def do_GET(self):
        if self.headers.get("X-Edge-Key") != KEY:
            return self._send(401, {"detail": "키"})
        self._send(200, {"mode": True, "phase": "watch", "wifi": {"ssid": "site"}})

    def do_POST(self):
        if self.headers.get("X-Edge-Key") != KEY:
            return self._send(401, {"detail": "키"})
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        received.append((self.path, body))
        self._send(200, {"ok": True, "mode": body.get("on"), "phase": "watch"})


def token(sub, instances=()):
    now = int(time.time())
    claims = {"sub": sub, "email": "u@example.com", "aud": "authenticated", "iss": os.environ["SUPABASE_ISSUER"],
              "iat": now, "exp": now + 3600, "app_metadata": {"instances": list(instances), "operator": False}}
    return jwt.encode(claims, os.environ["SUPABASE_JWT_SECRET"], algorithm="HS256")


class EdgeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = "http://127.0.0.1:%d" % cls.srv.server_address[1]
        cls.tmp = tempfile.mkdtemp(prefix="edge-")

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        received.clear()
        edge.URL, edge.KEY, edge.ENABLED = self.url, KEY, True
        edge.PENDING_FILE = os.path.join(self.tmp, "pending.json")
        if os.path.exists(edge.PENDING_FILE):
            os.remove(edge.PENDING_FILE)

    def test_forward_wifi_sends_and_clears(self):
        async def go():
            edge.forward_wifi("site", "password1", "CUBE001")
            for _ in range(50):
                await asyncio.sleep(0.05)
                if received:
                    break
            await asyncio.sleep(0.1)
        asyncio.run(go())
        self.assertEqual(received, [("/wifi", {"ssid": "site", "psk": "password1", "cube": "CUBE001"})])
        self.assertFalse(os.path.exists(edge.PENDING_FILE))

    def test_forward_wifi_keeps_pending_when_down(self):
        edge.URL = "http://127.0.0.1:9"   # 닫힌 포트

        async def go():
            edge.forward_wifi("site", "password1", "CUBE001")
            await asyncio.sleep(0.5)
        asyncio.run(go())
        self.assertTrue(os.path.exists(edge.PENDING_FILE))
        if os.name == "posix":
            self.assertEqual(os.stat(edge.PENDING_FILE).st_mode & 0o777, 0o600)
        edge.URL = self.url
        rec = edge._load_pending()
        self.assertTrue(asyncio.run(edge._send_wifi(rec)))
        self.assertEqual(received[-1][1]["ssid"], "site")

    def test_routes_owner_only(self):
        owner = "11111111-2222-3333-4444-555555555555"
        with TestClient(main.app) as c:
            h = {"Authorization": "Bearer " + token(owner, ["jetson-01"])}
            r = c.get("/i/jetson-01/edge", headers=h)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json()["phase"], "watch")
            r = c.post("/i/jetson-01/edge/mode", json={"on": False}, headers=h)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(received[-1], ("/mode", {"on": False, "by": "u@example.com"}))
            other = {"Authorization": "Bearer " + token("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")}
            self.assertEqual(c.get("/i/jetson-01/edge", headers=other).status_code, 403)
            self.assertIn("edge", c.get("/health").json())

    def test_wrong_key_is_502(self):
        edge.KEY = "wrong"
        with self.assertRaises(edge.EdgeError) as cm:
            asyncio.run(edge.status())
        self.assertEqual(cm.exception.status, 502)

    def test_disabled_is_503(self):
        edge.ENABLED = False
        with self.assertRaises(edge.EdgeError) as cm:
            asyncio.run(edge.status())
        self.assertEqual(cm.exception.status, 503)


if __name__ == "__main__":
    unittest.main()
