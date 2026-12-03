# -*- coding: utf-8 -*-
"""
api 단위·라우트 시험 — 소유자 모델, 다중 인스턴스 (2026-09-29 오후). 브로커·InfluxDB·Supabase 없이 돈다.

    cd edgeserver-JS/api && python -m unittest -v tests.test_api

  · 등록부: INSTANCES_STATIC 으로 고정 (jetson-01: CUBE001 / jetson-02: CUBE002).
  · 인증: HS256 공유 비밀로 만든 시험용 JWT. 소유자/비소유자/운영자(마스터 키)/만료 경로.
  · 기록기: bridge 와 같은 숫자 변환, telegraf 와 같은 태그·필드 형식.
"""
import os
import sys
import time
import unittest

os.environ["AUTH_MODE"] = "required"
os.environ["SUPABASE_JWT_SECRET"] = "test-secret-for-unit-tests-32bytes!!"
os.environ["SUPABASE_ISSUER"] = "https://test.supabase.co/auth/v1"
os.environ["SUPABASE_URL"] = ""
os.environ["SUPABASE_SERVICE_KEY"] = ""
os.environ["SUPABASE_JWKS_URL"] = ""
os.environ["INSTANCES_STATIC"] = "jetson-01:CUBE001;jetson-02:CUBE002"
os.environ["BROKER_ADMIN"] = "0"
import tempfile  # noqa: E402
_SNAPDIR = tempfile.mkdtemp(prefix="smartcube-snap-")
os.environ["SNAPSHOT_DIR"] = _SNAPDIR
os.environ["SNAPSHOT_TIMEOUT"] = "0.3"
os.environ["SNAPSHOT_TIMES"] = "09:00,21:00"
os.environ["BROKER_PUBLIC_HOST"] = "broker.example"
os.environ["OPERATOR_MASTER_KEY"] = "test-master-key"
os.environ["OPERATOR_GRANT_MINUTES"] = "1"
os.environ["WRITER_ENABLED"] = "0"
os.environ["INFLUX_TOKEN"] = ""
os.environ["INFLUX_READ_TOKEN"] = ""

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import jwt  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import base64  # noqa: E402

from app import auth, camera, main, registry, writer  # noqa: E402

SECRET = os.environ["SUPABASE_JWT_SECRET"]
ISS = os.environ["SUPABASE_ISSUER"]
OWNER = "11111111-2222-3333-4444-555555555555"
OWNER2 = "22222222-3333-4444-5555-666666666666"
OTHER = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
OPER = "99999999-8888-7777-6666-555555555555"
I1, I2 = "/i/jetson-01", "/i/jetson-02"


def token(sub=OWNER, instances=(), operator=False, exp_in=3600, email="u@example.com"):
    now = int(time.time())
    claims = {"sub": sub, "email": email, "aud": "authenticated", "iss": ISS, "iat": now, "exp": now + exp_in,
              "app_metadata": {"instances": list(instances), "operator": operator}}
    return jwt.encode(claims, SECRET, algorithm="HS256")


def bearer(t):
    return {"Authorization": "Bearer " + t}


OWNER_H = bearer(token(OWNER, ["jetson-01"], email="owner@x.com"))
OWNER2_H = bearer(token(OWNER2, ["jetson-02"], email="owner2@x.com"))
OTHER_H = bearer(token(OTHER, ["someone-else"], email="other@x.com"))
OPER_H = bearer(token(OPER, [], operator=True, email="op@x.com"))


class AuthTests(unittest.TestCase):
    def test_verify_owner(self):
        u = auth.verify(token(OWNER, ["jetson-01", "x"]))
        self.assertTrue(u.is_owner("jetson-01"))
        self.assertFalse(u.is_owner("jetson-02"))
        self.assertFalse(u.operator)
        self.assertEqual(u.user_uuid(), OWNER)

    def test_verify_non_owner_and_operator_flag(self):
        self.assertFalse(auth.verify(token(OTHER, ["other"])).is_owner("jetson-01"))
        self.assertTrue(auth.verify(token(OPER, [], operator=True)).operator)
        self.assertFalse(auth.verify(token(OPER, [], operator="yes")).operator)   # 불이 아니면 운영자 아님

    def test_expired_and_bad_secret(self):
        for bad in (token(exp_in=-10),
                    jwt.encode({"sub": "x", "aud": "authenticated", "iss": ISS, "exp": int(time.time()) + 60},
                               "other-secret-that-is-long-enough-32b", algorithm="HS256")):
            with self.assertRaises(Exception) as ctx:
                auth.verify(bad)
            self.assertEqual(getattr(ctx.exception, "status_code", None), 401)

    def test_master_key_compare(self):
        self.assertTrue(auth.master_key_ok("test-master-key"))
        self.assertFalse(auth.master_key_ok("test-master-kex"))
        self.assertFalse(auth.master_key_ok(""))


class RegistryTests(unittest.TestCase):
    def test_static_registry(self):
        registry.set_static("jetson-01:CUBE001;jetson-02:CUBE002")
        self.assertEqual(registry.ids(), ["jetson-01", "jetson-02"])
        self.assertEqual(registry.instance_of("CUBE002"), "jetson-02")
        self.assertIsNone(registry.instance_of("CUBE999"))
        self.assertEqual(registry.cubes_of("jetson-01"), ["CUBE001"])


class WriterTests(unittest.TestCase):
    def test_numeric_only_matches_bridge(self):
        out = writer.numeric_only({"a": 1, "b": 2.5, "c": True, "d": False, "e": None, "f": "str", "g": [1]})
        self.assertEqual(out, {"a": 1.0, "b": 2.5, "c": 1.0, "d": 0.0})

    def test_point_schema_like_telegraf(self):
        p = writer.build_point("CUBE001", "public", {"moisture_raw": 18450, "pump": False, "session": "abc"}, t=1700000000.0)
        line = p.to_line_protocol()
        for part in ("mqtt,", "cube=CUBE001", "kind=data", "moisture_raw=18450", "pump=0"):
            self.assertIn(part, line)
        self.assertNotIn("topic=", line)        # 2026-11-28: topic·host 태그를 쓰지 않음
        self.assertNotIn("host=", line)
        self.assertNotIn("session", line)
        self.assertTrue(line.endswith(" 1700000000000000000"))

    def test_success_callback_counts_bytes_and_str(self):
        self.assertEqual(writer.count_lines(b"a\nb\nc"), 3)
        self.assertEqual(writer.count_lines("a\nb"), 2)
        self.assertEqual(writer.count_lines(None), 0)

    def test_camera_status_records_only_chip_temp_and_rssi(self):
        # 2026-10-02: 카메라 status 는 칩 온도·신호 세기만 카메라 SN 으로 기록, 큐브 상태에는 섞이지 않는다
        from types import SimpleNamespace
        from app import agframe
        calls = []
        orig = writer.record
        writer.record = lambda sn, kind, obj, t=None: calls.append((sn, kind, obj)) or True
        try:
            status = {"sn": "CUBE001-C2", "fw": "cube-cam-0.5", "stream": 0, "heap": 138644,
                      "ip": "192.168.0.9", "rssi_dbm": -61, "chip_temp": 47.5, "ota": "ready"}
            main._on_message(None, None, SimpleNamespace(topic="device/helpai.cube/CUBE001-C2/status",
                                                         payload=agframe.encode(status)))
            main._on_message(None, None, SimpleNamespace(topic="device/helpai.cube/CUBE001-C2/status",
                                                         payload=agframe.encode({"sn": "CUBE001-C2", "chip_temp": None})))
            main._on_message(None, None, SimpleNamespace(topic="device/helpai.cube/CUBE001-C2/status",
                                                         payload=agframe.encode({"sn": "CUBE001-C2", "chip_temp": 53.3, "rssi_dbm": -60})))
        finally:
            writer.record = orig
        self.assertEqual(calls[0], ("CUBE001-C2", "status", {"chip_temp": 47.5, "rssi_dbm": -61}))
        self.assertEqual(calls[1], ("CUBE001-C2", "status", {"chip_temp": None}))   # null 은 build_point 가 버린다
        self.assertEqual(calls[2], ("CUBE001-C2", "status", {"chip_temp": None, "rssi_dbm": -60}))   # 53.3 → null (2026-11-06)
        self.assertEqual(camera.info("CUBE001-C2")["status"]["chip_temp"], None)
        self.assertIsNone(writer.build_point("CUBE001-C2", "status", calls[1][2]))
        line = writer.build_point("CUBE001-C2", "status", calls[0][2], t=1700000000.0).to_line_protocol()
        for part in ("cube=CUBE001-C2", "kind=status", "chip_temp=47.5", "rssi_dbm=-61"):
            self.assertIn(part, line)
        self.assertNotIn("heap", line)
        self.assertNotIn("CUBE001-C2", main._state)


class RouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)   # lifespan 은 with 문에서만 돈다 → 브로커 없이 라우트만
        with main._state_lock:
            main._state.clear()
            c = main._cube("CUBE001")
            c["session"] = "s1"
            c["values"] = {"session": "s1", "pump": False, "led1": 0, "led2": 0, "fan1": 100, "fan2": 100}
            c["status"] = {"fw": "cube-cam-node-1.0.2"}
            c["seen"] = time.time()

    def setUp(self):
        auth._grants.clear()
        registry.set_static(os.environ["INSTANCES_STATIC"])

    def test_health_public_and_has_no_cube_values(self):
        r = self.client.get("/health")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["instances"], 2)
        self.assertNotIn("instance_id", r.json())

    def test_login_required(self):
        self.assertEqual(self.client.get(I1 + "/cubes").status_code, 401)
        self.assertEqual(self.client.get("/me").status_code, 401)
        self.assertEqual(self.client.get(I1 + "/me").status_code, 401)
        self.assertEqual(self.client.post("/claim", json={"sn": "CUBE002"}).status_code, 401)

    def test_unknown_instance_is_404(self):
        self.assertEqual(self.client.get("/i/nope/me", headers=OWNER_H).status_code, 404)
        self.assertEqual(self.client.get("/i/nope/cubes", headers=OWNER_H).status_code, 404)

    def test_owner_full_access_on_own_instance_only(self):
        self.assertEqual(self.client.get(I1 + "/cubes", headers=OWNER_H).status_code, 200)
        self.assertEqual([c["sn"] for c in self.client.get(I1 + "/cubes", headers=OWNER_H).json()], ["CUBE001"])
        self.assertEqual(self.client.get(I1 + "/cubes/CUBE001/values", headers=OWNER_H).status_code, 200)
        self.assertEqual(self.client.get(I1 + "/instance/status", headers=OWNER_H).status_code, 200)
        me = self.client.get("/me", headers=OWNER_H).json()
        self.assertEqual((me["instances"], me["operator"]), (["jetson-01"], False))
        ime = self.client.get(I1 + "/me", headers=OWNER_H).json()
        self.assertEqual((ime["access"], ime["is_owner"], ime["cubes"]), ("owner", True, ["CUBE001"]))
        # 제어는 인증·권한 통과 뒤 브로커 없음(503)까지 간다
        for path, body in ((I1 + "/cubes/CUBE001/control", {"led1": 10}), (I1 + "/cubes/CUBE001/config", {"cal": "air"})):
            self.assertEqual(self.client.post(path, json=body, headers=OWNER_H).status_code, 503)
        self.assertEqual(self.client.post(I1 + "/cubes/CUBE001/refresh", headers=OWNER_H).status_code, 503)
        # 다른 인스턴스는 403
        self.assertEqual(self.client.get(I2 + "/cubes", headers=OWNER_H).status_code, 403)
        self.assertEqual(self.client.get(I2 + "/me", headers=OWNER_H).json()["access"], "none")
        # 내 인스턴스 경로로 남의 큐브를 부르면 404 (존재를 알리지 않음)
        self.assertEqual(self.client.get(I1 + "/cubes/CUBE002/values", headers=OWNER_H).status_code, 404)
        self.assertEqual(self.client.post(I1 + "/cubes/CUBE002/control", json={"led1": 1}, headers=OWNER_H).status_code, 404)

    def test_second_owner_sees_registered_but_silent_cube(self):
        cubes = self.client.get(I2 + "/cubes", headers=OWNER2_H).json()
        self.assertEqual([(c["sn"], c["seen"], c["has_values"]) for c in cubes], [("CUBE002", None, False)])
        self.assertEqual(self.client.get(I2 + "/cubes/CUBE002/values", headers=OWNER2_H).status_code, 404)
        st = self.client.get(I2 + "/instance/status", headers=OWNER2_H).json()
        self.assertEqual(list(st["cubes"]), ["CUBE002"])

    def test_non_owner_sees_nothing(self):
        for path in ("/cubes", "/cubes/CUBE001/values", "/cubes/CUBE001/status", "/cubes/CUBE001/stream",
                     "/instance/status", "/cubes/CUBE001/history?field=led1"):
            r = self.client.get(I1 + path, headers=OTHER_H)
            self.assertEqual(r.status_code, 403, path)
        self.assertEqual(self.client.post(I1 + "/cubes/CUBE001/control", json={"led1": 1}, headers=OTHER_H).status_code, 403)
        me = self.client.get("/me", headers=OTHER_H).json()      # /me 는 누구나 (내가 왜 못 보는지 알아야 함)
        self.assertEqual(me["instances"], [])                   # 등록부에 없는 인스턴스는 목록에서 빠진다
        self.assertEqual(self.client.get(I1 + "/me", headers=OTHER_H).json()["access"], "none")
        # 비운영자는 마스터 키가 맞아도 접근 불가
        r = self.client.post(I1 + "/operator/access", json={"master_key": "test-master-key", "reason": "점검"}, headers=OTHER_H)
        self.assertEqual(r.status_code, 403)

    def test_operator_needs_master_key_then_read_only_per_instance(self):
        self.assertEqual(self.client.get(I1 + "/cubes", headers=OPER_H).status_code, 403)       # 발급 전
        r = self.client.post(I1 + "/operator/access", json={"master_key": "wrong", "reason": "점검"}, headers=OPER_H)
        self.assertEqual(r.status_code, 403)
        r = self.client.post(I1 + "/operator/access", json={"master_key": "test-master-key", "reason": "x"}, headers=OPER_H)
        self.assertEqual(r.status_code, 422)                                                     # 사유 2자 미만
        r = self.client.post(I1 + "/operator/access", json={"master_key": "test-master-key", "reason": "고객 요청 점검"}, headers=OPER_H)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["access"], "operator")
        self.assertIsNotNone(r.json()["grant"])
        self.assertEqual(self.client.get(I1 + "/cubes", headers=OPER_H).status_code, 200)       # 읽기 됨
        self.assertEqual(self.client.get(I1 + "/instance/status", headers=OPER_H).status_code, 200)
        self.assertEqual(self.client.get(I2 + "/cubes", headers=OPER_H).status_code, 403)       # 다른 인스턴스는 별도 발급
        self.assertEqual(list(self.client.get("/me", headers=OPER_H).json()["grants"]), ["jetson-01"])
        r = self.client.post(I1 + "/cubes/CUBE001/control", json={"led1": 1}, headers=OPER_H)   # 제어는 안 됨
        self.assertEqual(r.status_code, 403)
        self.assertIn("읽기 전용", r.json()["detail"])
        self.assertEqual(self.client.post(I1 + "/cubes/CUBE001/config", json={"cal": "air"}, headers=OPER_H).status_code, 403)
        self.assertEqual(self.client.delete(I1 + "/operator/access", headers=OPER_H).status_code, 200)
        self.assertEqual(self.client.get(I1 + "/cubes", headers=OPER_H).status_code, 403)       # 반납 뒤

    def test_operator_grant_expires(self):
        auth.issue_grant(auth.verify(token(OPER, [], operator=True)), "jetson-01", "만료 시험")
        auth._grants[(OPER, "jetson-01")]["until"] = time.time() - 1
        self.assertIsNone(auth.grant_for(OPER, "jetson-01"))
        self.assertEqual(self.client.get(I1 + "/cubes", headers=OPER_H).status_code, 403)

    def test_claim_preregistered_cube_once(self):
        # 형식 아님 → 400
        for bad in ("CUBE99", "cube-x", "ABC001", "CUBE0001"):
            self.assertEqual(self.client.post("/claim", json={"sn": bad}, headers=OTHER_H).status_code, 400, bad)
        # 사전 등록된 SN, 소유자 비어 있음 → 넘겨받음 (소문자도 받는다)
        r = self.client.post("/claim", json={"sn": "cube002"}, headers=OTHER_H)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"instance_id": "jetson-02", "sn": "CUBE002", "already": False})
        self.assertEqual(registry.instance("jetson-02")["owner_id"], OTHER)
        # 같은 사람이 또 → already
        self.assertTrue(self.client.post("/claim", json={"sn": "CUBE002"}, headers=OTHER_H).json()["already"])
        # 다른 사람 → 409
        self.assertEqual(self.client.post("/claim", json={"sn": "CUBE002"}, headers=OWNER_H).status_code, 409)

    def test_claim_auto_creates_instance(self):
        # 모르는 SN → 게이트웨이가 새 인스턴스(i-xxxxxxxx)·큐브를 만든다
        r = self.client.post("/claim", json={"sn": "CUBE777"}, headers=OTHER_H)
        self.assertEqual(r.status_code, 200, r.text)
        iid = r.json()["instance_id"]
        self.assertRegex(iid, r"^i-[0-9a-f]{8}$")
        self.assertEqual(registry.instance(iid)["owner_id"], OTHER)
        self.assertEqual(registry.cubes_of(iid), ["CUBE777"])
        # 새 인스턴스 경로는 그 토큰에 인스턴스가 실려야 열린다(토큰 재발급 전이면 403)
        self.assertEqual(self.client.get("/i/%s/cubes" % iid, headers=OTHER_H).status_code, 403)
        new_h = bearer(token(OTHER, [iid], email="other@x.com"))
        self.assertEqual([c["sn"] for c in self.client.get("/i/%s/cubes" % iid, headers=new_h).json()], ["CUBE777"])
        # 같은 SN 을 다른 사람이 → 409
        self.assertEqual(self.client.post("/claim", json={"sn": "CUBE777"}, headers=OWNER_H).status_code, 409)

    def test_add_cube_and_broker_account(self):
        # 장치 추가: 소유자만, 형식 검사, 중복 거절
        self.assertEqual(self.client.post(I1 + "/cubes", json={"sn": "CUBE010"}, headers=OTHER_H).status_code, 403)
        self.assertEqual(self.client.post(I1 + "/cubes", json={"sn": "bad"}, headers=OWNER_H).status_code, 400)
        r = self.client.post(I1 + "/cubes", json={"sn": "cube010"}, headers=OWNER_H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["cubes"], ["CUBE001", "CUBE010"])
        self.assertTrue(self.client.post(I1 + "/cubes", json={"sn": "CUBE010"}, headers=OWNER_H).json()["already"])
        self.assertEqual(self.client.post(I2 + "/cubes", json={"sn": "CUBE010"}, headers=OWNER2_H).status_code, 409)
        self.assertEqual(self.client.get(I1 + "/cubes/CUBE010/values", headers=OWNER_H).status_code, 404)  # 등록됐지만 아직 무응답
        # 브로커 계정: 소유자만. 처음 보면 비밀번호가 만들어지고, 재발급하면 바뀐다
        self.assertEqual(self.client.get(I1 + "/broker", headers=OTHER_H).status_code, 403)
        b = self.client.get(I1 + "/broker", headers=OWNER_H).json()
        self.assertEqual((b["username"], b["host"], b["port"], b["tls"]), ("jetson-01", "broker.example", 8443, True))
        self.assertTrue(len(b["password"]) >= 20 and "$" not in b["password"])
        self.assertEqual(self.client.get(I1 + "/broker", headers=OWNER_H).json()["password"], b["password"])
        b2 = self.client.post(I1 + "/broker/rotate", headers=OWNER_H).json()
        self.assertNotEqual(b2["password"], b["password"])
        self.assertEqual(self.client.get(I1 + "/broker", headers=OWNER_H).json()["password"], b2["password"])

    def test_history_field_validation(self):
        self.assertEqual(self.client.get(I1 + "/cubes/CUBE001/history?field=bad-name", headers=OWNER_H).status_code, 400)
        self.assertEqual(self.client.get(I1 + "/cubes/CUBE001/history?start=yesterday", headers=OWNER_H).status_code, 400)
        self.assertEqual(self.client.get(I1 + "/cubes/CUBE001/history?field=moisture_raw,led1", headers=OWNER_H).status_code, 503)

    def test_plug_setup(self):
        """2026-11-30 플러그 첫 설정: 추가 명령은 브로커 없으면 503, 결과는 설정 보드 토픽(평문 JSON)에서 받아 정해 둔 칸만 보관."""
        from types import SimpleNamespace
        main._plug_setup.clear()
        p = I1 + "/cubes/CUBE001/plug-setup"
        self.assertEqual(self.client.post(p).status_code, 401)
        self.assertEqual(self.client.post(p, headers=OWNER_H).status_code, 503)
        self.assertEqual(self.client.post(I1 + "/cubes/CUBE002/plug-setup", headers=OWNER_H).status_code, 404)
        self.assertEqual(self.client.post(I2 + "/cubes/CUBE002/plug-setup", headers=OWNER_H).status_code, 403)
        v = self.client.get(p, headers=OWNER_H).json()
        self.assertEqual((v["setup_board"], v["result"], v["requested_at"]), ("CUBE001-AP", None, None))
        msg = b'{"result":"many","reason":"server","found":2,"device":"","detail":"x","fw":"setup-board-0.1.6","pass":"secret"}'
        main._on_message(None, None, SimpleNamespace(topic="device/helpai.cube/CUBE001-AP/plug_setup", payload=msg))
        r = self.client.get(p, headers=OWNER_H).json()["result"]
        self.assertEqual((r["result"], r["found"], r["reason"]), ("many", 2, "server"))
        self.assertNotIn("pass", r)
        bad = main._rx_count["bad"]
        main._on_message(None, None, SimpleNamespace(topic="device/helpai.cube/CUBE001/plug_setup", payload=msg))
        main._on_message(None, None, SimpleNamespace(topic="device/helpai.cube/CUBE001-AP/plug_setup", payload=b"{bad"))
        self.assertEqual(main._rx_count["bad"], bad + 2)
        main._plug_setup.clear()

    def test_plug_to_influx(self):
        """2026-11-30 (0.9.11 → 0.9.12): 큐브 전원 플러그 토픽 → InfluxDB 숫자 필드(kind=data, plug_<이름>). 실제 플러그 메시지 모양."""
        import json as _json
        from types import SimpleNamespace
        got = []
        orig = main.writer.record
        main.writer.record = lambda sn, kind, obj, t=None: got.append((sn, kind, obj)) or True
        try:
            def send(rest, payload):
                main._on_message(None, None, SimpleNamespace(topic="device/helpai.cube/CUBE001/plug/" + rest, payload=payload))
            send("online", b"true")
            sw = {"id": 0, "source": "button", "output": True, "apower": 70.2, "voltage": 227.4, "freq": 60.2,
                  "current": 0.574, "aenergy": {"total": 67.096, "by_minute": [0, 843.9, 1054.9], "minute_ts": 1},
                  "ret_aenergy": {"total": 0}, "temperature": {"tC": 46.8, "tF": 116.3}, "tag": None, "counts": {}}
            send("status/switch:0", _json.dumps(sw).encode())
            send("events/rpc", _json.dumps({"src": "shellyplugmg3-x", "method": "NotifyStatus",
                                            "params": {"ts": 1, "switch:0": {"output": False, "apower": 0}}}).encode())
            send("events/rpc", _json.dumps({"src": "shellyplugmg3-x", "method": "NotifyEvent", "params": {"ts": 1, "events": [
                {"component": "script:1", "event": "estop", "data": {"latched": True}},
                {"component": "script:1", "event": "estop_enforced", "data": {"source": "button"}},
                {"component": "script:1", "event": "ap_reset", "data": {"start": True, "pulses": 4}}]}}).encode())
            send("events/rpc", _json.dumps({"method": "NotifyEvent", "params": {"events": [
                {"event": "ap_reset", "data": {"done": True}}, {"event": "estop", "data": {"latched": False}}]}}).encode())
            send("rpc", b'{"id":1,"src":"x","method":"Switch.GetStatus"}')                # plug-agent 의 질문 — 넣지 않음
            send("events/rpc", b'{"method":"NotifyStatus","params":{"sys":{"uptime":5}}}')  # 스위치가 아닌 알림 — 넣지 않음
            bad = main._rx_count["bad"]
            send("status/switch:0", b"{bad")
            send("online", b"maybe")
            main._on_message(None, None, SimpleNamespace(topic="device/helpai.cube/CUBE001-C1/plug/online", payload=b"true"))
            self.assertEqual(main._rx_count["bad"], bad + 3)
        finally:
            main.writer.record = orig
        self.assertTrue(all(sn == "CUBE001" and kind == "plug" for sn, kind, _ in got))
        objs = [o for _, _, o in got]
        # 0.9.12: 필드 이름 앞에 plug_ (kind=data 로 쓰므로 큐브 값과 이름이 겹치지 않게)
        self.assertEqual(objs[0], {"plug_online": True})
        self.assertEqual(objs[1], {"plug_output": True, "plug_apower": 70.2, "plug_voltage": 227.4, "plug_current": 0.574,
                                   "plug_freq": 60.2, "plug_temperature": 46.8, "plug_aenergy": 67.096})
        self.assertEqual(objs[2], {"plug_output": False, "plug_apower": 0})
        self.assertEqual(objs[3], {"plug_estop": True, "plug_estop_enforced": 1, "plug_ap_reset": 1})
        self.assertEqual(objs[4], {"plug_ap_reset": 0, "plug_estop": False})
        self.assertEqual(len(got), 5)
        # 기록 형식: measurement mqtt, cube·kind=data 태그(장치 대시보드 '자동 추가 필드' 행이 kind=data 만 본다), 값은 모두 float
        line = main.writer.build_point("CUBE001", "plug", objs[1], 1.0).to_line_protocol()
        self.assertTrue(line.startswith("mqtt,cube=CUBE001,kind=data "), line)
        self.assertIn("plug_output=1", line)
        self.assertIn("plug_apower=70.2", line)
        self.assertNotIn(" temperature=", line)



FAKE_JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 200 + b"\xff\xd9"


def basic(user, pw):
    return {"Authorization": "Basic " + base64.b64encode(("%s:%s" % (user, pw)).encode()).decode()}


class CameraTests(unittest.TestCase):
    """카메라: 장치 인증(Basic = 인스턴스 계정), 자동 등록, 스냅샷 저장·목록·조회, 즉시 촬영 대기, 프레임·MJPEG, 스케줄."""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        registry.set_static(os.environ["INSTANCES_STATIC"])
        import asyncio
        asyncio.run(registry.set_secret("jetson-01", "devpass-01"))
        cls.dev = basic("jetson-01", "devpass-01")
        with main._state_lock:
            c = main._cube("CUBE001")
            c["session"] = "s1"
            c["values"] = {"session": "s1", "pump": False, "led1": 40, "led2": 0, "fan1": 100, "fan2": 100, "moisture_raw": 12345}
            c["seen"] = time.time()

    def setUp(self):
        # 시험마다 등록부·비밀·카메라 상태를 초기화한다(시험 순서에 따라 결과가 달라지지 않게)
        import asyncio
        registry.set_static(os.environ["INSTANCES_STATIC"])
        asyncio.run(registry.set_secret("jetson-01", "devpass-01"))
        camera._state.clear()
        camera._frames.clear()
        camera._viewers.clear()

    def test_camera_sn_rules(self):
        self.assertEqual(camera.cube_of("CUBE001-C1"), "CUBE001")
        self.assertEqual(camera.cam_number("CUBE001-C12"), 12)
        self.assertIsNone(camera.cube_of("CUBE001"))
        self.assertIsNone(camera.cube_of("CAM001"))

    def test_device_auth(self):
        r = self.client.post("/dev/cameras/hello", json={"sn": "CUBE001-C1"})
        self.assertEqual(r.status_code, 401)
        self.assertIn("Basic", r.headers.get("www-authenticate", ""))
        self.assertEqual(self.client.post("/dev/cameras/hello", json={"sn": "CUBE001-C1"}, headers=basic("jetson-01", "wrong")).status_code, 401)
        self.assertEqual(self.client.post("/dev/cameras/hello", json={"sn": "CUBE001-C1"}, headers=basic("nope", "x")).status_code, 401)
        # 사람 토큰으로는 장치 라우트 불가
        self.assertEqual(self.client.post("/dev/cameras/hello", json={"sn": "CUBE001-C1"}, headers=OWNER_H).status_code, 401)

    def test_hello_auto_registers_and_upload_flow(self):
        r = self.client.post("/dev/cameras/hello", json={"sn": "cube001-c1", "model": "AI-Thinker", "sensor": "OV3660", "fw": "cam-0.1"}, headers=self.dev)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["camera"], r.json()["cube"], r.json()["registered"]), ("CUBE001-C1", "CUBE001", True))
        self.assertFalse(self.client.post("/dev/cameras/hello", json={"sn": "CUBE001-C1"}, headers=self.dev).json()["registered"])
        # 다른 인스턴스 큐브의 카메라는 이 계정으로 못 붙는다
        self.assertEqual(self.client.post("/dev/cameras/hello", json={"sn": "CUBE002-C1"}, headers=self.dev).status_code, 404)
        # 목록(소유자·운영자 읽기), 비소유자 403
        cams = self.client.get(I1 + "/cameras", headers=OWNER_H).json()
        self.assertEqual([c["sn"] for c in cams], ["CUBE001-C1"])
        self.assertEqual(cams[0]["status"]["sensor"], "OV3660")
        self.assertEqual(self.client.get(I1 + "/cameras", headers=OTHER_H).status_code, 403)
        # 업로드: JPEG 아님 400, 정상 저장, 목록·파일·사이드카
        self.assertEqual(self.client.post("/dev/snapshots?cam=CUBE001-C1", content=b"not jpeg" * 20, headers=self.dev).status_code, 400)
        r = self.client.post("/dev/snapshots?cam=CUBE001-C1&trigger=periodic", content=FAKE_JPEG,
                             headers={**self.dev, "Content-Type": "image/jpeg"})
        self.assertEqual(r.status_code, 200, r.text)
        info = r.json()
        self.assertEqual((info["camera"], info["cube"], info["trigger"], info["bytes"]), ("CUBE001-C1", "CUBE001", "periodic", len(FAKE_JPEG)))
        lst = self.client.get(I1 + "/cubes/CUBE001/snapshots", headers=OWNER_H).json()
        self.assertEqual(lst["count"], 1)
        self.assertEqual(lst["rows"][0]["file"], info["file"])
        self.assertEqual(lst["cameras"], ["CUBE001-C1"])
        url = I1 + "/cubes/CUBE001/snapshots/CUBE001-C1/%s/%s" % (info["date"], info["file"])
        r = self.client.get(url, headers=OWNER_H)
        self.assertEqual((r.status_code, r.headers["content-type"], r.content), (200, "image/jpeg", FAKE_JPEG))
        side = self.client.get(url[:-4] + ".json", headers=OWNER_H).json()
        self.assertEqual(side["cube_telemetry"]["values"]["moisture_raw"], 12345)   # 촬영 순간 텔레메트리
        self.assertEqual(side["camera_status"]["sensor"], "OV3660")
        self.assertEqual(self.client.get(url, headers=OTHER_H).status_code, 403)
        # 경로 조작
        self.assertEqual(self.client.get(I1 + "/cubes/CUBE001/snapshots/CUBE001-C1/2026-09-29/..%2F..%2Fx.jpg", headers=OWNER_H).status_code, 404)
        # 큐브 목록·이력에는 카메라가 섞이지 않는다
        self.assertEqual([c["sn"] for c in self.client.get(I1 + "/cubes", headers=OWNER_H).json()], ["CUBE001", "CUBE010"] if registry.instance_of("CUBE010") else ["CUBE001"])

    def test_snapshot_zoom(self):
        # 2026-10-08 즉시 촬영 배율: 1·1.5·2·3 만(아니면 400). 유효하면 명령 단계로 가서 브로커 없음 503.
        self.client.post("/dev/cameras/hello", json={"sn": "CUBE001-C1"}, headers=self.dev)
        self.assertEqual(self.client.post(I1 + "/cubes/CUBE001/snapshot", json={"cam": "CUBE001-C1", "zoom": 1.7}, headers=OWNER_H).status_code, 400)
        self.assertEqual(self.client.post(I1 + "/cubes/CUBE001/snapshot", json={"cam": "CUBE001-C1", "zoom": 2}, headers=OWNER_H).status_code, 503)
        self.assertEqual((camera.zoom_pct(1), camera.zoom_pct(1.5), camera.zoom_pct("3"), camera.zoom_pct(4), camera.zoom_pct("x")),
                         (100, 150, 300, None, None))
        # 카메라가 올린 zoom(%) 은 사이드카 json 과 목록 행에 zoom_pct 로 남는다. 범위 밖은 422
        r = self.client.post("/dev/snapshots?cam=CUBE001-C1&trigger=request&zoom=200", content=FAKE_JPEG,
                             headers={**self.dev, "Content-Type": "image/jpeg"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["zoom_pct"], 200)
        rows = self.client.get(I1 + "/cubes/CUBE001/snapshots?cam=CUBE001-C1", headers=OWNER_H).json()["rows"]
        self.assertEqual(rows[0]["zoom_pct"], 200)
        r = self.client.post("/dev/snapshots?cam=CUBE001-C1", content=FAKE_JPEG, headers={**self.dev, "Content-Type": "image/jpeg"})
        self.assertIsNone(r.json()["zoom_pct"])
        self.assertEqual(self.client.post("/dev/snapshots?cam=CUBE001-C1&zoom=50", content=FAKE_JPEG,
                                          headers={**self.dev, "Content-Type": "image/jpeg"}).status_code, 422)

    def test_add_camera_from_screen_and_snapshot_request_timeout(self):
        r = self.client.post(I1 + "/cameras", json={"cube": "CUBE001", "number": 2, "name": "위쪽"}, headers=OWNER_H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["camera"], "CUBE001-C2")
        self.assertTrue(self.client.post(I1 + "/cameras", json={"cube": "CUBE001", "number": 2}, headers=OWNER_H).json()["already"])
        self.assertEqual(self.client.post(I1 + "/cameras", json={"cube": "CUBE002", "number": 1}, headers=OWNER_H).status_code, 404)
        self.assertEqual(self.client.post(I1 + "/cameras", json={"cube": "CUBE001", "number": 3}, headers=OTHER_H).status_code, 403)
        # 즉시 촬영: 카메라 한 대면 자동 선택 → 브로커 없음(503). 여러 대면 cam 지정 필요(400)
        self.assertEqual(self.client.post(I1 + "/cubes/CUBE001/snapshot", json={}, headers=OWNER_H).status_code, 503)
        self.client.post("/dev/cameras/hello", json={"sn": "CUBE001-C1"}, headers=self.dev)
        self.assertEqual(self.client.post(I1 + "/cubes/CUBE001/snapshot", json={}, headers=OWNER_H).status_code, 400)
        self.assertEqual(self.client.post(I1 + "/cubes/CUBE001/snapshot", json={"cam": "CUBE001-C2"}, headers=OWNER_H).status_code, 503)
        self.assertEqual(self.client.post(I1 + "/cubes/CUBE001/snapshot", json={"cam": "CUBE001-C2"}, headers=OTHER_H).status_code, 403)
        # 즉시 촬영 대기 → 업로드가 req 로 깨운다 (라우트 대신 모듈 함수로)
        import asyncio

        async def flow():
            loop = asyncio.get_running_loop()
            req = camera.new_request_id()
            fut = camera.wait_for(req, loop)
            self.assertTrue(camera.resolve(req, {"file": "x"}))
            self.assertEqual((await fut)["file"], "x")
            self.assertFalse(camera.resolve(req, {}))     # 두 번은 없음
        asyncio.run(flow())

    def test_frames_and_mjpeg(self):
        self.client.post("/dev/cameras/hello", json={"sn": "CUBE001-C1"}, headers=self.dev)
        # 스트리밍 꺼진 상태에서 프레임을 올리면 stop=true 를 돌려준다
        r = self.client.post("/dev/frames?cam=CUBE001-C1", content=FAKE_JPEG, headers=self.dev)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["stop"])
        # 시작 명령은 브로커가 없어 503, 대신 표시만 켜서 프레임 흐름을 본다
        self.assertEqual(self.client.post(I1 + "/cameras/CUBE001-C1/stream/start", headers=OWNER_H).status_code, 503)
        camera.stream_mark("CUBE001-C1", True)
        r = self.client.post("/dev/frames?cam=CUBE001-C1", content=FAKE_JPEG, headers=self.dev)
        self.assertFalse(r.json()["stop"])
        info = self.client.get(I1 + "/cameras", headers=OWNER_H).json()[0]
        self.assertTrue(info["stream"]["on"])
        self.assertGreaterEqual(info["stream"]["frames"], 1)
        # MJPEG 시청: 첫 경계에 최신 프레임이 온다
        # frames=1 로 첫 프레임만 받고 끝낸다(무한 스트림은 TestClient 가 닫을 때 끝까지 읽으려 해 멈춘다)
        r = self.client.get(I1 + "/cameras/CUBE001-C1/stream?frames=1", headers=OWNER_H)
        self.assertEqual(r.status_code, 200)
        # 2026-09-30 부터 iOS 대응으로 application/octet-stream + X-Mjpeg-Boundary 헤더(main.stream_view). 2026-12-02 시험을 코드에 맞춤
        self.assertIn("application/octet-stream", r.headers["content-type"])
        self.assertEqual(r.headers["x-mjpeg-boundary"], "smartcubeframe")
        self.assertIn(b"--smartcubeframe", r.content)
        self.assertIn(b"Content-Type: image/jpeg", r.content)
        self.assertIn(FAKE_JPEG, r.content)
        self.assertEqual(self.client.get(I1 + "/cameras/CUBE001-C1/stream", headers=OTHER_H).status_code, 403)
        camera.stream_mark("CUBE001-C1", False)

    def test_mqtt_frame(self):
        """MQTT 프레임(2026-10-23, 펌웨어 cube-cam-0.7.2, api 0.9.3): device/<앱>/<카메라 SN>/frame 에 JPEG 그대로 → 최신 한 장.
        등록 안 된 카메라·JPEG 아님은 버리고 bad 만 센다. 수신은 paho 스레드 → 이벤트 루프로 넘기므로 루프 안에서 확인한다."""
        from types import SimpleNamespace
        import asyncio
        sn = "CUBE001-C2"
        self.client.post("/dev/cameras/hello", json={"sn": sn}, headers=self.dev)
        camera._frames.pop(sn, None)             # 이 시험의 이벤트 루프에서 새 허브(asyncio.Condition)를 만들게
        topic = "device/helpai.cube/%s/frame" % sn
        bad0, n0 = main._rx_count["bad"], main._rx_count["frame"]

        async def flow():
            main._loop = asyncio.get_running_loop()
            main._on_message(None, None, SimpleNamespace(topic=topic, payload=b"not a jpeg"))
            main._on_message(None, None, SimpleNamespace(topic="device/helpai.cube/CUBE009-C1/frame", payload=FAKE_JPEG))
            self.assertEqual(main._rx_count["bad"], bad0 + 2)
            self.assertEqual(main._rx_count["frame"], n0)
            camera.stream_mark(sn, True)
            main._on_message(None, None, SimpleNamespace(topic=topic, payload=FAKE_JPEG))
            self.assertEqual(main._rx_count["frame"], n0 + 1)
            got = await camera.next_frame(sn, 0, timeout=2.0)   # 루프로 넘긴 push_frame 이 여기서 돈다
            self.assertIsNotNone(got)
            self.assertEqual(got[1], FAKE_JPEG)
            st = camera.info(sn)["stream"]
            self.assertEqual(st["frames"], 1)
            self.assertEqual(st["bytes"], len(FAKE_JPEG))
            camera.stream_mark(sn, False)
            # 꺼진 스트림에 온 프레임도 최신 한 장으로는 둔다(정지 명령은 60초에 한 번, 브로커 없으면 발행만 생략)
            main._on_message(None, None, SimpleNamespace(topic=topic, payload=FAKE_JPEG))
            got2 = await camera.next_frame(sn, got[0], timeout=2.0)
            self.assertIsNotNone(got2)
            self.assertEqual(got2[0], got[0] + 1)
        try:
            asyncio.run(flow())
        finally:
            main._loop = None
            camera._frames.pop(sn, None)

    def test_schedule_due(self):
        from datetime import datetime
        t = datetime(2026, 9, 29, 9, 0, 30, tzinfo=camera.KST)
        self.assertEqual(camera.due_now(t, None), "2026-09-29 09:00")
        self.assertIsNone(camera.due_now(t, "2026-09-29 09:00"))          # 같은 분에 두 번 안 쏨
        self.assertIsNone(camera.due_now(datetime(2026, 9, 29, 9, 1, tzinfo=camera.KST), None))
        self.assertEqual(camera.due_now(datetime(2026, 9, 29, 21, 0, tzinfo=camera.KST), "2026-09-29 09:00"), "2026-09-29 21:00")


if __name__ == "__main__":
    unittest.main()


class SnapshotPairTests(unittest.TestCase):
    """동시 촬영(2026-11-11, 스테레오 시험용): 두 카메라에 연달아 명령 → 두 업로드를 함께 기다림 → 촬영 시각 차이."""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)

    def setUp(self):
        auth._grants.clear()
        registry.set_static(os.environ["INSTANCES_STATIC"])
        for n in (1, 2):
            self.client.post(I1 + "/cameras", json={"cube": "CUBE001", "number": n}, headers=OWNER_H)

    def test_store_keeps_capture_time_and_pair_trigger(self):
        info = camera.store("jetson-01", "CUBE001-C1", FAKE_JPEG, "pair", {"cap_at": 1762800000123, "cmd_ms": 80, "cap_ms": 250})
        self.assertIn("_pair", info["file"])
        self.assertEqual((info["cap_at"], info["cmd_ms"], info["cap_ms"]), (1762800000123, 80, 250))
        rows = self.client.get(I1 + "/cubes/CUBE001/snapshots?cam=CUBE001-C1", headers=OWNER_H).json()["rows"]
        row = next(r for r in rows if r["file"] == info["file"])   # 같은 초에 다른 시험의 _request 파일이 있을 수 있어 이름으로 찾음
        self.assertEqual(row["trigger"], "pair")
        self.assertEqual(row["cap_at"], 1762800000123)
        # 사진 파일 라우트가 _pair 이름도 내려줘야 한다 (2026-11-11 사고: 하드코딩 검사에 걸려 404 → 화면이 "불러오는 중")
        url = I1 + "/cubes/CUBE001/snapshots/CUBE001-C1/%s/%s" % (info["date"], info["file"])
        self.assertEqual(self.client.get(url, headers=OWNER_H).status_code, 200)
        self.assertEqual(self.client.get(url[:-4] + ".json", headers=OWNER_H).status_code, 200)
        # 촬영 시각을 안 보내는 펌웨어(0.7.1 이하)면 없음
        self.assertIsNone(camera.store("jetson-01", "CUBE001-C1", FAKE_JPEG, "request", {})["cap_at"])

    def test_pair_route_validation(self):
        pair = I1 + "/cubes/CUBE001/snapshot-pair"
        self.assertEqual(self.client.post(pair, json={"cam_a": "CUBE001-C1", "cam_b": "CUBE001-C1"}, headers=OWNER_H).status_code, 400)
        self.assertEqual(self.client.post(pair, json={"cam_a": "CUBE001-C1", "cam_b": "CUBE001-C2", "zoom": 1.7}, headers=OWNER_H).status_code, 400)
        self.assertEqual(self.client.post(pair, json={"cam_a": "CUBE001-C1", "cam_b": "CUBE001-C2"}, headers=OTHER_H).status_code, 403)
        self.assertEqual(self.client.post(pair, json={"cam_a": "CUBE001-C1", "cam_b": "CUBE001-C2"}, headers=OWNER_H).status_code, 503)   # 브로커 없음

    def test_pair_route_waits_for_both_uploads(self):
        import asyncio
        from unittest import mock
        pair = I1 + "/cubes/CUBE001/snapshot-pair"
        published = []

        def fake_info(cam, cap_at):
            return {"camera": cam, "cube": "CUBE001", "date": "2026-11-11", "file": "x_pair.jpg", "path": "2026-11-11/x_pair.jpg",
                    "taken_at": "2026-11-11T10:00:00+09:00", "trigger": "pair", "bytes": 1, "zoom_pct": None,
                    "cap_at": cap_at, "cmd_ms": 120, "cap_ms": 300}

        def fake_publish(cam, payload):
            # 명령을 받자마자 업로드가 온 것처럼: C1 은 cap_at 기준, C2 는 37ms 뒤에 찍은 것으로
            published.append((cam, dict(payload)))
            cap_at = 1762800000000 + (0 if cam.endswith("C1") else 37)
            asyncio.get_running_loop().call_later(0.02, camera.resolve, payload["req"], fake_info(cam, cap_at))
            return True

        with mock.patch.object(main, "_cam_publish", fake_publish):
            r = self.client.post(pair, json={"cam_a": "CUBE001-C1", "cam_b": "CUBE001-C2", "zoom": 2}, headers=OWNER_H)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["capture_skew_ms"], 37)
        self.assertEqual((body["a"]["camera"], body["b"]["camera"]), ("CUBE001-C1", "CUBE001-C2"))
        self.assertEqual([c for c, _ in published], ["CUBE001-C1", "CUBE001-C2"])
        reqs = [p["req"] for _, p in published]
        self.assertEqual((reqs[0][:-1], reqs[0][-1], reqs[1][-1]), (body["pair_id"], "a", "b"))   # <pair_id>a / <pair_id>b
        self.assertTrue(all(p["trigger"] == "pair" and p["zoom"] == 200 for _, p in published))

        # 한쪽만 오면 504 + 안 온 카메라 이름 (SNAPSHOT_TIMEOUT 0.3초)
        def half_publish(cam, payload):
            return fake_publish(cam, payload) if cam.endswith("C1") else True

        with mock.patch.object(main, "_cam_publish", half_publish):
            r = self.client.post(pair, json={"cam_a": "CUBE001-C1", "cam_b": "CUBE001-C2"}, headers=OWNER_H)
        self.assertEqual(r.status_code, 504, r.text)
        self.assertIn("CUBE001-C2", r.json()["detail"])

        # 촬영 시각이 없는 펌웨어면 capture_skew_ms 는 null, 도착 시각 차이만
        def no_cap(cam, payload):
            asyncio.get_running_loop().call_later(0.01, camera.resolve, payload["req"], fake_info(cam, None))
            return True

        with mock.patch.object(main, "_cam_publish", no_cap):
            r = self.client.post(pair, json={"cam_a": "CUBE001-C1", "cam_b": "CUBE001-C2"}, headers=OWNER_H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIsNone(r.json()["capture_skew_ms"])
        self.assertGreaterEqual(r.json()["arrival_skew_ms"], 0)

    # ── 예약 동시 촬영(2026-11-12 사용자 지시: 매일 PAIR_SNAPSHOT_TIMES 에 기존 주기 촬영과 같은 방식) ──
    def test_pair_schedule_times_and_cams_parse(self):
        from datetime import datetime
        t = datetime(2026, 11, 13, 6, 30, 10, tzinfo=camera.KST)
        self.assertEqual(camera.due_now(t, None, times=["06:30"]), "2026-11-13 06:30")
        self.assertIsNone(camera.due_now(t, "2026-11-13 06:30", times=["06:30"]))   # 같은 분에 두 번 안 쏨
        self.assertIsNone(camera.due_now(t, None, times=[]))                          # 비우면 꺼짐
        self.assertEqual(camera.parse_pair_cams(""), (None, None, None))
        self.assertEqual(camera.parse_pair_cams(" CUBE001-C1 , CUBE001-C2 "), ("CUBE001-C1", "CUBE001-C2", None))
        for bad in ("CUBE001-C1", "CUBE001-C1,CUBE001-C1", "CUBE001-C1,CUBE002-C2", "C1,C2", "CUBE001-C1,CUBE001-C2,CUBE001-C3"):
            a, b, err = camera.parse_pair_cams(bad)
            self.assertIsNone(a)
            self.assertTrue(err, bad)

    def test_scheduled_pair_logs_result_without_retry(self):
        import asyncio
        from unittest import mock
        published = []

        def fake_publish(cam, payload):
            published.append((cam, dict(payload)))
            cap_at = 1762800000000 + (0 if cam.endswith("C1") else 25)
            info = {"camera": cam, "file": "063000_pair.jpg", "cap_at": cap_at}
            asyncio.get_running_loop().call_later(0.02, camera.resolve, payload["req"], info)
            return True

        with mock.patch.object(main, "_cam_publish", fake_publish):
            asyncio.run(main._scheduled_pair("2026-11-13 06:30", "CUBE001-C1", "CUBE001-C2"))
        last = camera.stats["pair_last"]
        self.assertEqual((last["result"], last["capture_skew_ms"]), ("ok", 25))
        self.assertEqual([c for c, _ in published], ["CUBE001-C1", "CUBE001-C2"])
        self.assertTrue(all(p["trigger"] == "pair" and "zoom" not in p for _, p in published))
        self.assertEqual([p["req"][-1] for _, p in published], ["a", "b"])

        # 한쪽이 안 오면 timeout 기록, 다시 쏘지 않음
        published.clear()
        with mock.patch.object(main, "_cam_publish", lambda c, p: fake_publish(c, p) if c.endswith("C1") else (published.append((c, p)) or True)):
            asyncio.run(main._scheduled_pair("2026-11-14 06:30", "CUBE001-C1", "CUBE001-C2"))
        self.assertEqual((camera.stats["pair_last"]["result"], camera.stats["pair_last"]["missing"]), ("timeout", ["CUBE001-C2"]))
        self.assertEqual(len(published), 2)

        # 브로커 미접속
        with mock.patch.object(main, "_cam_publish", lambda c, p: False):
            asyncio.run(main._scheduled_pair("2026-11-15 06:30", "CUBE001-C1", "CUBE001-C2"))
        self.assertEqual(camera.stats["pair_last"]["result"], "broker")

        # 등록 안 된 카메라면 명령을 보내지 않음
        published.clear()
        with mock.patch.object(main, "_cam_publish", fake_publish):
            asyncio.run(main._scheduled_pair("2026-11-16 06:30", "CUBE001-C1", "CUBE001-C9"))
        self.assertEqual(camera.stats["pair_last"]["result"], "unregistered")
        self.assertEqual(published, [])
