# -*- coding: utf-8 -*-
"""
알림 이력 시험 (2026-12-01, api 0.9.14) — 통신 끊김·센서 점검·자동 제어 일시 정지·범위 이탈·플러그 에이전트 경보,
30분 반복 제한, 화면 창구(목록·확인·비우기).

    cd edgeserver-JS/api && python -m unittest -v tests.test_alerts

  · 브로커·Supabase 없이 돈다(test_api·test_autoctl 와 같은 환경변수). 작물 값은 이 파일의 가짜 값만 쓴다.
"""
import os
import sys
import time
import unittest
from datetime import datetime

for k, v in {"AUTH_MODE": "required", "SUPABASE_JWT_SECRET": "test-secret-for-unit-tests-32bytes!!",
             "SUPABASE_ISSUER": "https://test.supabase.co/auth/v1", "SUPABASE_URL": "", "SUPABASE_SERVICE_KEY": "",
             "SUPABASE_JWKS_URL": "", "INSTANCES_STATIC": "jetson-01:CUBE001;jetson-02:CUBE002", "BROKER_ADMIN": "0",
             "OPERATOR_MASTER_KEY": "test-master-key", "OPERATOR_GRANT_MINUTES": "1", "WRITER_ENABLED": "0",
             "INFLUX_TOKEN": "", "INFLUX_READ_TOKEN": "", "SNAPSHOT_TIMEOUT": "0.3", "SNAPSHOT_TIMES": "09:00,21:00",
             "BROKER_PUBLIC_HOST": "broker.example"}.items():
    os.environ.setdefault(k, v)
if "SNAPSHOT_DIR" not in os.environ:
    import tempfile
    os.environ["SNAPSHOT_DIR"] = tempfile.mkdtemp(prefix="smartcube-snap-")

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import jwt  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import alerts, autoctl, crops, main, registry  # noqa: E402

KST = autoctl.KST
FAKE = {
    "temp_day": {"min": 20, "max": 26}, "temp_night": {"min": 16, "max": 22},
    "humidity_day": {"min": 60, "max": 80}, "humidity_night": {"min": 65, "max": 85},
    "soil_moisture": {"min": 40, "max": 70},
    "photoperiod": {"on": "06:00", "off": "22:00"},
    "lux_day": {"min": 1000, "max": 2000},
}
PROF = crops.validate("fake", dict(FAKE, name="시험 작물"))
NOON = datetime(2026, 12, 1, 12, 0, tzinfo=KST).timestamp()


def tele(**kw):
    v = {"temperature": 23.0, "humidity": 70.0, "moisture_pct": 55, "lux": 1500.0}
    v.update(kw)
    return v


class Fake:
    """큐브 상태 대역: 마지막 수신 시각·값·자동 제어 켜짐."""

    def __init__(self):
        self.seen = {}
        self.values = {}
        self.auto = {}

    def bind(self):
        alerts.bind(snapshot=lambda sn: (self.values.get(sn, (None, None))[0], None, self.values.get(sn, (None, None))[1]),
                    seen=lambda sn: self.seen.get(sn), auto_mode=lambda sn: self.auto.get(sn, False))

    def feed(self, sn, now, **kw):
        self.seen[sn] = now
        self.values[sn] = (tele(**kw), now)


def items(iid="jetson-01"):
    return alerts.listing(iid)["items"]


def kinds(iid="jetson-01"):
    return [(r["cube_sn"], r["kind"], r["key"]) for r in items(iid)]


class Base(unittest.TestCase):
    def setUp(self):
        registry.set_static(os.environ["INSTANCES_STATIC"])
        registry._overrides.clear()
        crops.load()
        crops._crops["fake"] = PROF
        autoctl._states.clear()
        alerts.reset_for_tests()
        alerts._started = NOON - 3600
        self.f = Fake()
        self.f.bind()

    def assign(self, sn="CUBE001", crop="fake", auto=False):
        registry.override_local(sn, crop_id=crop, auto_mode=auto)


class OfflineTests(Base):
    def test_no_offline_during_startup_grace(self):
        alerts._started = NOON - 10
        alerts.check(NOON)
        self.assertEqual(items(), [])

    def test_offline_then_recovered(self):
        self.f.feed("CUBE001", NOON - 30)
        alerts.check(NOON)
        self.assertEqual(items(), [])                             # 30초 전 수신 → 아직 아님
        alerts.check(NOON + 40)                                   # 70초 → 끊김
        r = items()[0]
        self.assertEqual((r["kind"], r["severity"], r["title"]), ("offline", "warning", "CUBE001 통신 끊김"))
        self.assertIn("60초 넘게", r["message"])
        self.assertIn("11:59:30", r["message"])                   # 마지막 수신 시각(KST)
        self.assertIsNone(r["resolved_at"])
        alerts.check(NOON + 70)
        self.assertEqual(len(items()), 1)                         # 이어지는 동안 하나만
        self.f.feed("CUBE001", NOON + 95)
        alerts.check(NOON + 100)
        self.assertEqual(items()[0]["resolved_at"], int(NOON + 100))

    def test_never_seen_after_restart(self):
        alerts.check(NOON)
        r = items()[0]
        self.assertEqual(r["kind"], "offline")
        self.assertIn("값을 받은 적이 없습니다", r["message"])
        self.assertIn(("CUBE002", "offline", "offline"), kinds("jetson-02"))   # 인스턴스별로 따로

    def test_repeat_limit_30_minutes(self):
        self.f.feed("CUBE001", NOON - 100)
        alerts.check(NOON)                                        # 끊김 1
        self.f.feed("CUBE001", NOON + 10)
        alerts.check(NOON + 20)                                   # 복구
        alerts.check(NOON + 200)                                  # 다시 끊김(190초) — 30분 안이라 새로 안 만듦
        self.assertEqual(len(items()), 1)
        alerts.check(NOON + 1800)                                 # 30분 지나도 끊겨 있음 → 새로 만듦
        self.assertEqual(len(items()), 2)
        self.assertIsNone(items()[0]["resolved_at"])


class AutoStateTests(Base):
    def setUp(self):
        super().setUp()
        self.f.feed("CUBE001", NOON)

    def test_sensor_check_from_auto_control(self):
        st = autoctl.state("CUBE001")
        st["alerts"] = ["센서 점검 필요: 온습도 값 없음", "급수 안 함: 토양 보정값이 공장 기본값"]
        alerts.check(NOON)
        r = items()[0]
        self.assertEqual((r["kind"], r["key"], r["title"]), ("sensor_check", "auto:온습도 값 없음", "CUBE001 센서 점검 필요"))
        self.assertEqual(r["message"], "온습도 값 없음. 센서를 확인해 주세요.")
        self.assertEqual(len(items()), 1)                         # 급수 안 함 문구는 알림이 아님
        st["alerts"] = []
        alerts.check(NOON + 30)
        self.assertEqual(items()[0]["resolved_at"], int(NOON + 30))

    def test_report_missing_is_left_to_offline(self):
        autoctl.state("CUBE001")["alerts"] = ["센서 점검 필요: 보고가 30초 넘게 없음"]
        alerts.check(NOON)
        self.assertEqual(items(), [])

    def test_auto_off_resolves_sensor_check(self):
        autoctl.state("CUBE001")["alerts"] = ["센서 점검 필요: 조도 값 없음"]
        alerts.check(NOON)
        autoctl.reset("CUBE001")                                  # 자동 제어를 끄면 상태가 사라진다
        alerts.check(NOON + 30)
        self.assertIsNotNone(items()[0]["resolved_at"])

    def test_paused(self):
        st = autoctl.state("CUBE001")
        st.update(paused="연속 5회 실패(마지막: error: 응답(ack) 없음) — 자동 제어를 다시 켜면 재개", fails=5,
                  last_action={"result": "error: 응답(ack) 없음"})
        alerts.check(NOON)
        r = items()[0]
        self.assertEqual((r["kind"], r["severity"]), ("auto_control", "danger"))
        self.assertIn("연속 5번 실패", r["message"])
        self.assertNotIn("Laya", r["message"])
        autoctl.reset("CUBE001")
        alerts.check(NOON + 30)
        self.assertIsNotNone(items()[0]["resolved_at"])


class RangeTests(Base):
    def test_ten_minutes_then_resolved(self):
        self.assign(auto=False)                                   # 자동 제어가 꺼져 있어도 본다
        for i in range(0, 600, 30):
            self.f.feed("CUBE001", NOON + i, temperature=27.8)
            alerts.check(NOON + i)
        self.assertEqual([k for k in kinds() if k[1] == "out_of_range"], [])   # 9분 30초 → 아직
        self.f.feed("CUBE001", NOON + 600, temperature=27.8)
        alerts.check(NOON + 600)
        r = [x for x in items() if x["kind"] == "out_of_range"][0]
        self.assertEqual((r["key"], r["title"]), ("temp", "CUBE001 온도가 10분째 범위 밖"))
        self.assertEqual(r["message"], "27.8°C · 낮 범위 20~26°C · 12:00부터")
        self.f.feed("CUBE001", NOON + 630, temperature=25.0)
        alerts.check(NOON + 630)
        r = [x for x in items() if x["kind"] == "out_of_range"][0]
        self.assertEqual(r["resolved_at"], int(NOON + 630))

    def test_no_crop_no_range_alert(self):
        for i in range(0, 700, 30):
            self.f.feed("CUBE001", NOON + i, temperature=40)
            alerts.check(NOON + i)
        self.assertEqual([k for k in kinds() if k[1] == "out_of_range"], [])

    def test_stale_values_restart_count(self):
        self.assign()
        self.f.feed("CUBE001", NOON, humidity=90)
        alerts.check(NOON)
        self.f.values["CUBE001"] = (tele(humidity=90), NOON)      # 값이 멈춤(수신 시각은 계속 갱신 안 됨)
        self.f.seen["CUBE001"] = NOON + 290
        alerts.check(NOON + 300)                                  # 값이 낡음 → 세던 것 버림
        for i in range(330, 900, 30):
            self.f.feed("CUBE001", NOON + i, humidity=90)
            alerts.check(NOON + i)
        self.assertEqual([k for k in kinds() if k[1] == "out_of_range"], [])   # 330초부터 다시 세서 아직 10분 안 됨
        self.f.feed("CUBE001", NOON + 930, humidity=90)
        alerts.check(NOON + 930)
        r = [x for x in items() if x["kind"] == "out_of_range"][0]
        self.assertEqual(r["title"], "CUBE001 습도가 10분째 범위 밖")

    def test_soil_and_lux_wording(self):
        self.assign()
        for i in range(0, 630, 30):
            self.f.feed("CUBE001", NOON + i, moisture_pct=25, lux=4200)
            alerts.check(NOON + i)
        got = {x["key"]: x for x in items() if x["kind"] == "out_of_range"}
        self.assertEqual(got["soil_moisture"]["title"], "CUBE001 토양 수분이 10분째 범위 밖")
        self.assertEqual(got["soil_moisture"]["message"], "25% · 범위 40~70% · 12:00부터")
        self.assertEqual(got["lux"]["message"], "4,200 lux · 낮 범위 1,000~2,000 lux · 12:00부터")


class PlugTests(Base):
    def alert(self, t, reason="data_suspect", cube="CUBE001", action=None):
        a = {"t": t, "cube": cube, "reason": reason, "kind": alerts.PLUG_KIND[reason][0], "confidence": 0.86,
             "revision": "r3"}
        if action is not None:
            a["action"] = action
        return a

    def test_wiring_with_auto_off_and_auto_on(self):
        self.f.auto["CUBE001"] = True
        alerts.feed_plug([self.alert(NOON, action={"auto_off": "ok"})], NOON + 5)
        r = items()[0]
        self.assertEqual((r["kind"], r["key"], r["severity"]), ("sensor_check", "wiring", "danger"))
        self.assertEqual(r["title"], "CUBE001 센서·배선 점검 필요")
        self.assertIn("자동 제어가 큐브 전원을 껐습니다", r["message"])
        self.assertNotIn("Laya", r["message"] + r["title"])
        self.assertNotIn("0.86", r["message"])
        self.assertNotIn("detail", r)                             # 근거는 목록에 안 나감
        self.assertIsNone(r["resolved_at"])
        self.assertFalse(r["has_end"])                            # 끝을 알 수 없는 알림

    def test_auto_off_while_auto_control_off(self):
        alerts.feed_plug([self.alert(NOON, action={"auto_off": "ok"})], NOON + 5)
        msg = items()[0]["message"]
        self.assertIn("이상이 있어 큐브 전원을 자동으로 껐습니다", msg)
        self.assertNotIn("자동 제어가", msg)

    def test_dedupe_and_action_arrives_later(self):
        alerts.feed_plug([self.alert(NOON)], NOON + 1)
        self.assertEqual(items()[0]["message"], "센서 값이 이상합니다. 센서와 배선을 확인해 주세요.")
        alerts.feed_plug([self.alert(NOON, action={"auto_off": "fail", "error": "x"})], NOON + 31)
        self.assertEqual(len(items()), 1)
        self.assertIn("끄지 못했습니다", items()[0]["message"])

    def test_old_alerts_skipped_after_restart(self):
        alerts.feed_plug([self.alert(NOON - 3000), self.alert(NOON - 60, reason="plant_stress_severe")], NOON)
        r = items()
        self.assertEqual(len(r), 1)
        self.assertEqual((r[0]["kind"], r[0]["title"]), ("plant_state", "CUBE001 식물 상태 점검 필요"))
        self.assertEqual(r[0]["message"], "식물이 스트레스를 받는 것 같습니다. 큐브 안을 확인해 주세요.")

    def test_repeat_limit_and_unknown_cube(self):
        alerts.feed_plug([self.alert(NOON)], NOON)
        alerts.feed_plug([self.alert(NOON + 600), self.alert(NOON)], NOON + 600)     # 30분 안
        alerts.feed_plug([self.alert(NOON + 700, cube="CUBE999")], NOON + 700)      # 등록 안 된 큐브
        self.assertEqual(len(items()), 1)
        alerts.feed_plug([self.alert(NOON + 1900), self.alert(NOON + 600)], NOON + 1900)
        self.assertEqual(len(items()), 2)


SECRET = os.environ["SUPABASE_JWT_SECRET"]
ISS = os.environ["SUPABASE_ISSUER"]
OWNER = "11111111-2222-3333-4444-555555555555"
OTHER = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


def bearer(sub, instances):
    now = int(time.time())
    t = jwt.encode({"sub": sub, "email": "u@x.com", "aud": "authenticated", "iss": ISS, "iat": now, "exp": now + 3600,
                    "app_metadata": {"instances": list(instances), "operator": False}}, SECRET, algorithm="HS256")
    return {"Authorization": "Bearer " + t}


class RouteTests(Base):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        cls.owner = bearer(OWNER, ["jetson-01"])
        cls.other = bearer(OTHER, ["x"])

    def test_list_ack_clear(self):
        alerts.check(NOON)                                        # 두 인스턴스 모두 끊김
        r = self.client.get("/i/jetson-01/alerts", headers=self.owner)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual((body["total"], body["unacked"], body["stored"]), (1, 1, False))
        a = body["items"][0]
        self.assertEqual(a["cube_sn"], "CUBE001")
        self.assertNotIn("detail", a)
        self.assertTrue(a["has_end"])
        self.assertEqual(self.client.get("/i/jetson-01/alerts", headers=self.other).status_code, 403)
        self.assertEqual(self.client.post("/i/jetson-01/alerts/%s/ack" % a["id"], headers=self.other).status_code, 403)
        self.assertEqual(self.client.post("/i/jetson-01/alerts/al-1-zz/ack", headers=self.owner).status_code, 404)
        # 다른 인스턴스의 알림은 확인할 수 없다
        other_id = alerts.listing("jetson-02")["items"][0]["id"]
        self.assertEqual(self.client.post("/i/jetson-01/alerts/%s/ack" % other_id, headers=self.owner).status_code, 404)
        r = self.client.post("/i/jetson-01/alerts/%s/ack" % a["id"], headers=self.owner)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["ack_by"], "u@x.com")
        self.assertIsNotNone(r.json()["ack_at"])
        self.assertEqual(self.client.get("/i/jetson-01/alerts", headers=self.owner).json()["unacked"], 0)
        self.assertEqual(self.client.delete("/i/jetson-01/alerts", headers=self.other).status_code, 403)
        r = self.client.delete("/i/jetson-01/alerts", headers=self.owner)
        self.assertEqual(r.json(), {"deleted": 1})
        self.assertEqual(self.client.get("/i/jetson-01/alerts", headers=self.owner).json()["items"], [])
        self.assertEqual(alerts.listing("jetson-02")["total"], 1)  # 다른 인스턴스는 그대로
        alerts.check(NOON + 30)                                   # 아직 끊겨 있어도 지운 뒤 바로 다시 만들지 않는다
        self.assertEqual(items(), [])

    def test_health_has_alerts(self):
        h = self.client.get("/health").json()
        self.assertIn("alerts", h)
        self.assertIn("open", h["alerts"])


if __name__ == "__main__":
    unittest.main()
