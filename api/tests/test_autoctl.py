# -*- coding: utf-8 -*-
"""
자동 제어 시험 (2026-10-06) — 작물표 검사, 판정 함수(evaluate), 루프(tick)·급수 펄스·실패 정지, 라우트.

    cd edgeserver-JS/api && python -m unittest -v tests.test_autoctl

  · 판정 함수 시험의 작물 값은 이 파일 안의 가짜 값(FAKE)만 쓴다. 실제 app/crops.json 은 형식 검사만 한다.
  · 브로커·Supabase 없이 돈다(test_api 와 같은 환경변수).
"""
import asyncio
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
             "BROKER_PUBLIC_HOST": "broker.example"}.items():   # test_api 와 같은 값(어느 쪽이 먼저 import 돼도 같게)
    os.environ.setdefault(k, v)
if "SNAPSHOT_DIR" not in os.environ:
    import tempfile
    os.environ["SNAPSHOT_DIR"] = tempfile.mkdtemp(prefix="smartcube-snap-")

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import jwt  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import autoctl, crops, main, registry  # noqa: E402

KST = autoctl.KST
FAKE = {
    "temp_day": {"min": 20, "max": 26}, "temp_night": {"min": 16, "max": 22},
    "humidity_day": {"min": 60, "max": 80}, "humidity_night": {"min": 65, "max": 85},
    "soil_moisture": {"min": 40, "max": 70},
    "photoperiod": {"on": "06:00", "off": "22:00"},
    "lux_day": {"min": 1000, "max": 2000},
}
PROF = crops.validate("fake", dict(FAKE, name="시험 작물"))
NOON = datetime(2026, 10, 6, 12, 0, tzinfo=KST).timestamp()
NIGHT = datetime(2026, 10, 6, 23, 30, tzinfo=KST).timestamp()
CAL_OK = {"air": 22000, "water": 11000}
CAL_DEFAULT = {"air": 22520, "water": 11100}


def tele(**kw):
    v = {"session": "s1", "temperature": 23.0, "humidity": 70.0, "moisture_pct": 55, "lux": 1500.0,
         "ads1115_ok": True, "fan1": 33, "fan2": 100, "led1": 50, "led2": 0, "pump": False, "diag_mode": False}
    v.update(kw)
    return v


def ev(values, st, now=NOON, status=CAL_OK, age=1.0, irrigation=False, prof=PROF):
    return autoctl.evaluate(prof, values, status, age, st, now, irrigation)


class CropTableTests(unittest.TestCase):
    def test_repo_crops_json_is_valid(self):
        self.assertTrue(crops.load())
        listing = crops.listing()
        self.assertEqual(listing["invalid"], {})
        self.assertIn("rose", [c["id"] for c in listing["crops"]])

    def test_validation_errors(self):
        bad = [dict(FAKE, temp_day={"min": 26, "max": 20}),
               dict(FAKE, humidity_day={"min": 60, "max": 120}),
               dict(FAKE, photoperiod={"on": "06:00", "off": "06:00"}),
               dict(FAKE, photoperiod={"on": "6시", "off": "22:00"}),
               {k: v for k, v in FAKE.items() if k != "lux_day"}]
        for d in bad:
            with self.assertRaises(ValueError):
                crops.validate("x", d)
        with self.assertRaises(ValueError):
            crops.validate("공백 있는 ID", FAKE)
        crops.set_table({"ok": FAKE, "broken": dict(FAKE, soil_moisture={"min": 70, "max": 40})})
        self.assertIsNotNone(crops.profile("ok"))
        self.assertIsNone(crops.profile("broken"))
        self.assertIn("soil_moisture", crops.invalid_reason("broken"))
        crops.load()

    def test_day_night_by_photoperiod(self):
        p = crops.validate("r", dict(FAKE, photoperiod={"on": "01:00", "off": "23:00"}))
        for hm, day in (("00:30", False), ("01:00", True), ("22:59", True), ("23:00", False)):
            h, m = map(int, hm.split(":"))
            self.assertEqual(autoctl.is_day(p, h * 60 + m), day, hm)
        wrap = crops.validate("w", dict(FAKE, photoperiod={"on": "22:00", "off": "06:00"}))   # 자정을 넘김
        self.assertTrue(autoctl.is_day(wrap, 23 * 60))
        self.assertTrue(autoctl.is_day(wrap, 5 * 60))
        self.assertFalse(autoctl.is_day(wrap, 12 * 60))


class FanRuleTests(unittest.TestCase):
    def test_hot_steps_up_once_then_holds(self):
        st = autoctl.new_state()
        r = ev(tele(temperature=27.0, fan1=33), st)
        self.assertEqual(r["desired"]["fan1"], 66)
        self.assertIn("배기팬: 온도 높음", r["rules"])
        # 장치가 아직 66 을 적용 안 했으면 다음 단계로 안 간다
        self.assertEqual(ev(tele(temperature=27.0, fan1=33), st, now=NOON + 200)["desired"]["fan1"], 66)
        # 적용했어도 2분 안에는 그대로
        self.assertEqual(ev(tele(temperature=27.0, fan1=66), st, now=NOON + 60)["desired"]["fan1"], 66)
        # 2분 뒤 한 단계 더
        self.assertEqual(ev(tele(temperature=27.0, fan1=66), st, now=NOON + 121)["desired"]["fan1"], 100)

    def test_hysteresis_band_and_step_down(self):
        st = autoctl.new_state()
        st["fan_idx"] = 2                         # 66
        self.assertEqual(ev(tele(temperature=25.5, fan1=66), st)["desired"]["fan1"], 66)   # 상한−1 위 = 유지
        r = ev(tele(temperature=25.0, humidity=75.0, fan1=66), st, now=NOON + 1)
        self.assertEqual(r["desired"]["fan1"], 33)                                         # 상한−1 이하 + 습도 상한−5 이하
        st2 = autoctl.new_state()
        st2["fan_idx"] = 2
        self.assertEqual(ev(tele(temperature=25.0, humidity=76.0, fan1=66), st2)["desired"]["fan1"], 66)   # 습도 폭 안

    def test_low_goes_to_zero_and_temperature_has_priority(self):
        for t, h, want, why in ((19.0, 70.0, 0, "온도 낮음"), (23.0, 55.0, 0, "습도 낮음"),
                                (19.0, 90.0, 0, "온도 낮음"),       # 온도 낮음 + 습도 높음 → 온도 우선(내림)
                                (27.0, 50.0, 100, "온도 높음"),     # 온도 높음 + 습도 낮음 → 온도 우선(올림)
                                (23.0, 85.0, 100, "습도 높음")):
            st = autoctl.new_state()
            st["fan_idx"] = 2
            r = ev(tele(temperature=t, humidity=h, fan1=66), st)
            self.assertEqual(r["desired"]["fan1"], want, (t, h))
            self.assertIn("배기팬: " + why, r["rules"])

    def test_night_uses_night_range(self):
        st = autoctl.new_state()
        r = ev(tele(temperature=23.0, fan1=33, led1=0), st, now=NIGHT)        # 야간 상한 22
        self.assertEqual(r["phase"], "night")
        self.assertEqual(r["desired"]["fan1"], 66)

    def test_missing_or_stale_sensors_hold_outputs(self):
        st = autoctl.new_state()
        r = ev(tele(fan1=50), st, age=31.0)
        self.assertIsNone(r["desired"])
        self.assertTrue(any("센서 점검 필요" in a for a in r["alerts"]))
        r = ev(tele(temperature=None, fan1=50), autoctl.new_state())
        self.assertEqual(r["desired"]["fan1"], 50)                             # 출력 유지(단계로 맞추지 않음)
        self.assertTrue(any("온습도" in a for a in r["alerts"]))
        self.assertIsNone(ev(tele(diag_mode=True), autoctl.new_state())["desired"])


class LedRuleTests(unittest.TestCase):
    def test_night_off_and_day_start_50(self):
        st = autoctl.new_state()
        self.assertEqual(ev(tele(led1=40), st, now=NIGHT)["desired"]["led1"], 0)
        self.assertEqual(ev(tele(led1=0, lux=10.0), st, now=NOON)["desired"]["led1"], 50)   # 야간 → 주간

    def test_mid_day_start_continues_from_reported(self):
        st = autoctl.new_state()
        self.assertEqual(ev(tele(led1=70, lux=1500.0), st)["desired"]["led1"], 70)

    def test_lux_steps_only_after_applied(self):
        st = autoctl.new_state()
        ev(tele(led1=50), st)
        r = ev(tele(led1=50, lux=500.0), st, now=NOON + 10)
        self.assertEqual(r["desired"]["led1"], 60)
        self.assertIn("LED: 조도 낮음", r["rules"])
        self.assertEqual(ev(tele(led1=50, lux=500.0), st, now=NOON + 20)["desired"]["led1"], 60)   # 아직 적용 전
        self.assertEqual(ev(tele(led1=60, lux=2500.0), st, now=NOON + 30)["desired"]["led1"], 50)
        st["led"] = 100
        self.assertEqual(ev(tele(led1=100, lux=10.0), st, now=NOON + 40)["desired"]["led1"], 100)   # 상한

    def test_lux_missing_keeps_brightness(self):
        st = autoctl.new_state()
        ev(tele(led1=50), st)
        r = ev(tele(led1=50, lux=None), st, now=NOON + 10)
        self.assertEqual(r["desired"]["led1"], 50)
        self.assertTrue(any("조도" in a for a in r["alerts"]))


class PumpRuleTests(unittest.TestCase):
    def test_irrigation_switch_and_calibration(self):
        dry = tele(moisture_pct=30)
        self.assertFalse(ev(dry, autoctl.new_state())["pump_start"])                             # 급수 규칙 꺼짐
        r = ev(dry, autoctl.new_state(), irrigation=True, status=CAL_DEFAULT)
        self.assertFalse(r["pump_start"])
        self.assertTrue(any("공장 기본값" in a for a in r["alerts"]))
        self.assertFalse(ev(dry, autoctl.new_state(), irrigation=True, status=None)["pump_start"])
        self.assertFalse(ev(tele(moisture_pct=30, ads1115_ok=False), autoctl.new_state(), irrigation=True)["pump_start"])
        r = ev(dry, autoctl.new_state(), irrigation=True)
        self.assertTrue(r["pump_start"])
        self.assertTrue(r["desired"]["pump"])
        self.assertFalse(ev(tele(moisture_pct=45), autoctl.new_state(), irrigation=True)["pump_start"])

    def test_wait_and_daily_limit(self):
        st = autoctl.new_state()
        st["pump_day"] = autoctl.kst_day(NOON)
        st["pump_last_at"] = NOON - 1800
        r = ev(tele(moisture_pct=30), st, irrigation=True)
        self.assertFalse(r["pump_start"])
        self.assertIn("급수: 재급수 대기 중", r["rules"])
        st["pump_last_at"] = NOON - 3601
        self.assertTrue(ev(tele(moisture_pct=30), st, irrigation=True)["pump_start"])
        st["pump_count"] = 4
        self.assertFalse(ev(tele(moisture_pct=30), st, irrigation=True)["pump_start"])
        self.assertTrue(ev(tele(moisture_pct=30), st, irrigation=True, now=NOON + 86400)["pump_start"])   # 다음 날 초기화

    def test_diff_only_changed(self):
        self.assertEqual(autoctl.diff({"fan1": 33, "led1": 50, "pump": False}, {"fan1": 33, "led1": 50, "pump": False}), {})
        self.assertEqual(autoctl.diff({"fan1": 66, "led1": 50, "pump": True}, {"fan1": 33, "led1": 50, "pump": False}),
                         {"fan1": 66, "pump": True})


class LoopTests(unittest.TestCase):
    """tick(): 가짜 송신으로 보낸 명령·실패 정지·급수 펄스 끄기."""

    def setUp(self):
        crops.set_table({"fake": FAKE})
        autoctl._states.clear()
        autoctl._locks.clear()
        self.sent = []
        self.results = []
        self.values = tele(temperature=27.0, fan1=33)
        self.status = dict(CAL_OK)
        autoctl.bind(enabled=lambda: [("jetson-01", "CUBE001", {"crop_id": "fake", "auto_mode": True})],
                     snapshot=lambda sn: (self.values, self.status, time.time()),
                     send=self._send)

    def tearDown(self):
        crops.load()
        autoctl._states.clear()
        autoctl.bind(enabled=registry.auto_cubes, snapshot=main._auto_snapshot, send=main._auto_send)

    async def _send(self, iid, sn, body, extra):
        self.sent.append(dict(body))
        return self.results.pop(0) if self.results else "ok"

    def _run(self, coro):
        return asyncio.run(coro)

    def test_tick_sends_full_body_with_explicit_pump(self):
        async def go():
            tasks = autoctl.tick(NOON)
            await asyncio.gather(*tasks)
        self._run(go())
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(set(self.sent[0]), {"fan1", "led1", "pump"})
        self.assertIs(self.sent[0]["pump"], False)
        self.assertEqual(self.sent[0]["fan1"], 66)

    def test_five_failures_pause_until_reenabled(self):
        self.results = ["denied"] * 10

        async def go():
            for i in range(8):
                await asyncio.gather(*autoctl.tick(NOON + i * 31))   # 재전송 최소 30초 간격을 넘겨 가며
        self._run(go())
        self.assertEqual(len(self.sent), autoctl.FAIL_PAUSE_AFTER)
        self.assertIn("연속 5회 실패", autoctl.view("CUBE001")["paused"])
        autoctl.reset("CUBE001")                                        # 다시 켜면(라우트가 reset) 재개
        self.assertIsNone(autoctl._states.get("CUBE001"))

    def test_pump_pulse_turns_off(self):
        # 급수는 자동 제어에 포함(별도 스위치 없음, 2026-10-06 저녁 정정) — 켜진 큐브는 건조하면 급수
        self.values = tele(moisture_pct=30)
        old = autoctl.PUMP_PULSE_S
        autoctl.PUMP_PULSE_S = 0.05

        async def go():
            await asyncio.gather(*autoctl.tick(NOON))
            await asyncio.sleep(0.2)
        try:
            self._run(go())
        finally:
            autoctl.PUMP_PULSE_S = old
        self.assertTrue(self.sent[0]["pump"])
        self.assertIs(self.sent[-1]["pump"], False)
        self.assertEqual(autoctl._states["CUBE001"]["pump_count"], 1)


# ══════════════════════════════════════════════ Laya 제어 (2026-12-01)

def lay(t=NOON - 10, conf=0.98, fan="hold", light="hold", irrigate="false", suspect="false", stress="none", **cf):
    """쓸 수 있는 Laya 답(app/laya.latest 의 모양). cf 로 질문별 확신을 따로 줄 수 있다."""
    c = {q: cf.get(q, conf) for q in ("fan_action", "light_action", "irrigate_now", "plant_stress", "data_suspect")}
    return {"t": t, "age": 10.0, "revision": "test-r", "confidence": c,
            "top": {"fan_action": fan, "light_action": light, "irrigate_now": irrigate,
                    "plant_stress": stress, "data_suspect": suspect}}


def evl(values, st, ans, now=NOON, status=CAL_OK, irrigation=False):
    return autoctl.evaluate(PROF, values, status, 1.0, st, now, irrigation, ans, None if ans else "없음")


class LayaReaderTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from app import laya
        self.laya = laya
        self.dir = tempfile.mkdtemp(prefix="laya-log-")
        self.now = NOON
        self.path = os.path.join(self.dir, "shadow-%s.jsonl" % autoctl.kst_day(self.now))

    def _rec(self, t, model=None, sn="CUBE001", **kw):
        import json
        from datetime import timezone
        r = {"t": datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds"), "sn": sn}
        if model is not None:
            r["model"] = model
        r.update(kw)
        return json.dumps(r, ensure_ascii=False) + "\n"

    def _model(self, **kw):
        m = {"revision": "r3", "mismatch": [], "top": {"fan_action": "up", "data_suspect": "false"},
             "confidence": {"fan_action": 0.97, "data_suspect": 0.99}}
        m.update(kw)
        return m

    def test_fresh_answer_and_reasons(self):
        rd = self.laya.Reader(self.dir)
        self.assertEqual(rd.latest("CUBE001", self.now)[1], "Laya 기록 없음")
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(self._rec(self.now - 20, self._model()))
        ans, why = rd.latest("CUBE001", self.now)
        self.assertIsNone(why)
        self.assertEqual(ans["top"]["fan_action"], "up")
        self.assertEqual(ans["revision"], "r3")
        self.assertIsNone(rd.latest("CUBE001", self.now + 80)[0])                    # 90초 넘으면 못 씀
        self.assertIn("90초", rd.latest("CUBE001", self.now + 80)[1])
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(self._rec(self.now + 70, {"error": "URLError: refused", "revision": "r3"}))
        self.assertIn("Laya 오류", rd.latest("CUBE001", self.now + 80)[1])           # 젯슨 끊김 → 규칙
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(self._rec(self.now + 75, self._model(mismatch=["feature_version 3 ≠ 4"])))
        self.assertIn("묶음 검사", rd.latest("CUBE001", self.now + 80)[1])
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(self._rec(self.now + 78, skipped="values 없음"))
        self.assertIn("건너뜀", rd.latest("CUBE001", self.now + 80)[1])

    def test_partial_line_and_other_cube(self):
        rd = self.laya.Reader(self.dir)
        line = self._rec(self.now - 5, self._model())
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(self._rec(self.now - 5, self._model(), sn="CUBE002"))
            f.write(line[:40])                                                       # 아직 쓰는 중인 줄
        self.assertIsNone(rd.latest("CUBE001", self.now)[0])
        self.assertIsNotNone(rd.latest("CUBE002", self.now)[0])
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(line[40:])
        self.assertIsNotNone(rd.latest("CUBE001", self.now)[0])

    def test_missing_dir_is_rules(self):
        rd = self.laya.Reader(os.path.join(self.dir, "없음"))
        self.assertEqual(rd.latest("CUBE001", self.now), (None, "Laya 기록 없음"))


class LayaControlTests(unittest.TestCase):
    def test_no_answer_is_rules(self):
        r = evl(tele(temperature=27.0, fan1=33), autoctl.new_state(), None)
        self.assertEqual(r["desired"]["fan1"], 66)
        self.assertEqual(r["source"]["fan"], "rules")
        self.assertFalse(r["laya"]["connected"])

    def test_fan_follows_laya_once_per_answer(self):
        st = autoctl.new_state()
        a = lay(fan="up")
        r = evl(tele(fan1=33), st, a)                                  # 규칙이면 유지할 값(범위 안)
        self.assertEqual(r["desired"]["fan1"], 66)
        self.assertEqual(r["source"]["fan"], "laya")
        self.assertTrue(any(x.startswith("배기팬: Laya 올림") for x in r["rules"]))
        # 같은 답은 2분이 지나도 다시 올리지 않는다
        self.assertEqual(evl(tele(fan1=66), st, a, now=NOON + 130)["desired"]["fan1"], 66)
        # 새 답이면 한 칸 더
        self.assertEqual(evl(tele(fan1=66), st, lay(t=NOON + 125, fan="up"), now=NOON + 135)["desired"]["fan1"], 100)
        # 바꾼 뒤 2분 유지는 Laya 답에도 그대로
        self.assertEqual(evl(tele(fan1=100), st, lay(t=NOON + 140, fan="down"), now=NOON + 150)["desired"]["fan1"], 100)
        self.assertEqual(evl(tele(fan1=100), st, lay(t=NOON + 250, fan="down"), now=NOON + 260)["desired"]["fan1"], 66)

    def test_fan_laya_hold_beats_rule_and_off(self):
        st = autoctl.new_state()
        r = evl(tele(temperature=27.0, fan1=33), st, lay(fan="hold"))  # 규칙이면 올릴 값
        self.assertEqual(r["desired"]["fan1"], 33)
        st = autoctl.new_state()
        st["fan_idx"] = 2
        self.assertEqual(evl(tele(fan1=66), st, lay(fan="off"))["desired"]["fan1"], 0)
        st = autoctl.new_state()
        st["fan_idx"] = 2
        self.assertEqual(evl(tele(fan1=66), st, lay(fan="down"))["desired"]["fan1"], 33)

    def test_low_confidence_item_uses_rules(self):
        st = autoctl.new_state()
        r = evl(tele(temperature=27.0, fan1=33), st, lay(fan="hold", fan_action=0.6))
        self.assertEqual(r["desired"]["fan1"], 66)                       # 규칙: 온도 높음
        self.assertEqual(r["source"]["fan"], "rules")
        self.assertEqual(r["laya"]["low_confidence"], {"fan_action": 0.6})
        self.assertIn("배기팬: 온도 높음", r["rules"])

    def test_led_follows_laya_once_and_night_is_zero(self):
        st = autoctl.new_state()
        evl(tele(led1=50), st, None)
        a = lay(light="increase")
        r = evl(tele(led1=50, lux=1500.0), st, a, now=NOON + 10)        # 규칙이면 유지할 조도
        self.assertEqual(r["desired"]["led1"], 60)
        self.assertEqual(r["source"]["led"], "laya")
        self.assertEqual(evl(tele(led1=60, lux=1500.0), st, a, now=NOON + 20)["desired"]["led1"], 60)   # 같은 답 한 번
        self.assertEqual(evl(tele(led1=60, lux=1500.0), st, lay(t=NOON + 30, light="decrease"),
                             now=NOON + 40)["desired"]["led1"], 50)
        self.assertEqual(evl(tele(led1=40), autoctl.new_state(), lay(light="increase"), now=NIGHT)["desired"]["led1"], 0)

    def test_led_daytime_off_answer_uses_rules(self):
        st = autoctl.new_state()
        evl(tele(led1=50), st, None)
        r = evl(tele(led1=50, lux=500.0), st, lay(light="off"), now=NOON + 10)
        self.assertEqual(r["desired"]["led1"], 60)                       # 규칙: 조도 낮음
        self.assertEqual(r["source"]["led"], "rules")

    def test_pump_follows_laya_within_safety_limits(self):
        r = evl(tele(moisture_pct=55), autoctl.new_state(), lay(irrigate="true", irrigate_now=0.95), irrigation=True)
        self.assertTrue(r["pump_start"])                                 # 규칙이면 안 할 수분
        self.assertEqual(r["source"]["pump"], "laya")
        r = evl(tele(moisture_pct=30), autoctl.new_state(), lay(irrigate="false", irrigate_now=0.95), irrigation=True)
        self.assertFalse(r["pump_start"])                                # Laya 가 안 한다면 안 함
        r = evl(tele(moisture_pct=30), autoctl.new_state(), lay(irrigate="false", irrigate_now=0.85), irrigation=True)
        self.assertTrue(r["pump_start"])                                 # 확신 0.9 미만 → 규칙
        r = evl(tele(moisture_pct=55), autoctl.new_state(), lay(irrigate="true"), irrigation=True, status=CAL_DEFAULT)
        self.assertFalse(r["pump_start"])                                # 보정 안 된 센서
        st = autoctl.new_state()
        st["pump_day"], st["pump_count"] = autoctl.kst_day(NOON), 4
        self.assertFalse(evl(tele(moisture_pct=55), st, lay(irrigate="true"), irrigation=True)["pump_start"])   # 하루 4회
        st = autoctl.new_state()
        st["pump_day"], st["pump_last_at"] = autoctl.kst_day(NOON), NOON - 600
        self.assertFalse(evl(tele(moisture_pct=55), st, lay(irrigate="true"), irrigation=True)["pump_start"])   # 60분 대기
        st = autoctl.new_state()
        a = lay(irrigate="true")
        self.assertTrue(evl(tele(moisture_pct=55), st, a, irrigation=True)["pump_start"])
        st["pump_last_at"], st["pump_until"] = 0.0, 0.0                 # 대기 조건을 빼도 같은 답으로 두 번은 안 함
        self.assertFalse(evl(tele(moisture_pct=55), st, a, now=NOON + 10, irrigation=True)["pump_start"])

    def test_data_suspect_holds_outputs(self):
        st = autoctl.new_state()
        a = lay(fan="up", light="increase", irrigate="true", suspect="true")
        evl(tele(led1=50), st, None)
        r = evl(tele(temperature=27.0, fan1=33, led1=50, lux=500.0, moisture_pct=30), st, a, now=NOON + 10,
                irrigation=True)
        self.assertEqual(r["desired"], {"fan1": 33, "led1": 50, "pump": False})   # 앞 판정이 0 으로 내렸어도 보고값 유지
        self.assertEqual(r["source"], {"fan": "laya-hold", "led": "laya-hold", "pump": "laya-hold"})
        self.assertEqual(autoctl.diff(r["desired"], r["readings"]), {})          # 보낼 명령 없음
        self.assertTrue(r["laya"]["suspect"])
        self.assertTrue(any("출력 유지" in x for x in r["rules"]))
        st2 = autoctl.new_state()
        self.assertEqual(evl(tele(led1=50), st2, a, now=NIGHT)["desired"]["led1"], 0)          # 야간 0
        self.assertEqual(evl(tele(led1=0), st2, a, now=NOON)["desired"]["led1"], 50)           # 광주기 시작 50 %
        self.assertEqual(evl(tele(led1=50), st2, a, now=NOON + 10)["desired"]["led1"], 50)     # 그 뒤로는 유지
        r = evl(tele(temperature=27.0, fan1=33), autoctl.new_state(), lay(suspect="true", data_suspect=0.7))
        self.assertFalse(r["laya"]["suspect"])                           # 확신 0.8 미만이면 유지하지 않음
        self.assertEqual(r["desired"]["fan1"], 33)                       # (fan=hold 확신 0.98 → Laya 유지)

    def test_suspect_keeps_running_pulse_end(self):
        st = autoctl.new_state()
        st["pump_until"] = NOON + 3
        r = evl(tele(pump=True), st, lay(suspect="true"), irrigation=True)
        self.assertTrue(r["desired"]["pump"])                            # 펄스 중이면 켜진 채(끄기는 _pulse_off 가)


class LayaLoopTests(LoopTests):
    """tick() 이 Laya 답을 읽어 보내고 audit 에 출처를 남긴다."""

    def setUp(self):
        super().setUp()
        self.extras = []
        self._orig_latest = autoctl.laya.latest
        self.answer = (lay(fan="hold"), None)
        autoctl.laya.latest = lambda sn, now=None: self.answer

    def tearDown(self):
        autoctl.laya.latest = self._orig_latest
        super().tearDown()

    async def _send(self, iid, sn, body, extra):
        self.extras.append(extra)
        return await super()._send(iid, sn, body, extra)

    def test_tick_uses_laya_and_records_source(self):
        self.values = tele(temperature=27.0, fan1=33, led1=50)
        self.answer = (lay(t=NOON - 5, fan="hold", light="increase"), None)

        async def go():
            autoctl.tick(NOON - 20)                                      # LED 기억 시작
            await asyncio.gather(*autoctl.tick(NOON))
        self._run(go())
        self.assertEqual(self.sent[-1]["fan1"], 33)                      # 규칙이면 66
        self.assertEqual(self.sent[-1]["led1"], 60)
        self.assertEqual(self.extras[-1]["source"]["led"], "laya")
        self.assertEqual(self.extras[-1]["laya"]["revision"], "test-r")
        self.assertTrue(autoctl.view("CUBE001")["laya"]["connected"])

    def test_tick_falls_back_to_rules_when_disconnected(self):
        self.answer = (None, "Laya 답이 90초 넘게 없음")

        async def go():
            await asyncio.gather(*autoctl.tick(NOON))
        self._run(go())
        self.assertEqual(self.sent[0]["fan1"], 66)
        self.assertEqual(self.extras[0]["source"]["fan"], "rules")
        self.assertEqual(autoctl.view("CUBE001")["laya"]["reason"], "Laya 답이 90초 넘게 없음")

    test_tick_sends_full_body_with_explicit_pump = None                 # 부모 시험은 LoopTests 에서만
    test_five_failures_pause_until_reenabled = None
    test_pump_pulse_turns_off = None


SECRET = os.environ["SUPABASE_JWT_SECRET"]
ISS = os.environ["SUPABASE_ISSUER"]
OWNER = "11111111-2222-3333-4444-555555555555"
OTHER = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


def bearer(sub, instances):
    now = int(time.time())
    t = jwt.encode({"sub": sub, "email": "u@x.com", "aud": "authenticated", "iss": ISS, "iat": now, "exp": now + 3600,
                    "app_metadata": {"instances": list(instances), "operator": False}}, SECRET, algorithm="HS256")
    return {"Authorization": "Bearer " + t}


class AutoRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)
        cls.owner = bearer(OWNER, ["jetson-01"])
        cls.other = bearer(OTHER, ["x"])

    def setUp(self):
        registry.set_static(os.environ["INSTANCES_STATIC"])
        crops.load()
        autoctl._states.clear()

    def test_crops_and_assign_then_enable(self):
        r = self.client.get("/i/jetson-01/crops", headers=self.owner)
        self.assertEqual(r.status_code, 200)
        self.assertIn("rose", [c["id"] for c in r.json()["crops"]])
        self.assertEqual(self.client.get("/i/jetson-01/crops", headers=self.other).status_code, 403)
        # 작물 없이 켜기 → 409
        self.assertEqual(self.client.put("/i/jetson-01/cubes/CUBE001/auto", json={"enabled": True}, headers=self.owner).status_code, 409)
        self.assertEqual(self.client.put("/i/jetson-01/cubes/CUBE001/crop", json={"crop_id": "nope"}, headers=self.owner).status_code, 400)
        self.assertEqual(self.client.put("/i/jetson-01/cubes/CUBE001/crop", json={"crop_id": "rose"}, headers=self.other).status_code, 403)
        r = self.client.put("/i/jetson-01/cubes/CUBE001/crop", json={"crop_id": "rose"}, headers=self.owner)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["crop_id"], r.json()["enabled"]), ("rose", False))
        r = self.client.put("/i/jetson-01/cubes/CUBE001/auto", json={"enabled": True}, headers=self.owner)
        self.assertEqual((r.status_code, r.json()["enabled"]), (200, True))
        self.assertNotIn("irrigation", r.json())                     # 급수 규칙 별도 스위치 없음
        self.assertEqual(self.client.put("/i/jetson-01/cubes/CUBE001/auto", json={}, headers=self.owner).status_code, 422)
        self.assertEqual([sn for _, sn, _ in registry.auto_cubes()], ["CUBE001"])
        cubes = self.client.get("/i/jetson-01/cubes", headers=self.owner).json()
        self.assertEqual((cubes[0]["crop_id"], cubes[0]["auto_mode"]), ("rose", True))
        g = self.client.get("/i/jetson-01/cubes/CUBE001/auto", headers=self.owner).json()
        self.assertEqual((g["crop"]["name"], g["interval_s"]), ("미니 장미", autoctl.INTERVAL_S))
        # 작물 해제 → 자동도 꺼짐
        r = self.client.put("/i/jetson-01/cubes/CUBE001/crop", json={"crop_id": None}, headers=self.owner)
        self.assertEqual((r.json()["crop_id"], r.json()["enabled"]), (None, False))
        # 남의 인스턴스 큐브는 404
        self.assertEqual(self.client.get("/i/jetson-01/cubes/CUBE002/auto", headers=self.owner).status_code, 404)

    def test_manual_control_turns_auto_off(self):
        self.client.put("/i/jetson-01/cubes/CUBE001/crop", json={"crop_id": "rose"}, headers=self.owner)
        self.client.put("/i/jetson-01/cubes/CUBE001/auto", json={"enabled": True}, headers=self.owner)
        self.assertTrue(registry.cube_settings("CUBE001")["auto_mode"])
        r = self.client.post("/i/jetson-01/cubes/CUBE001/control", json={"fan1": 0}, headers=self.owner)
        self.assertEqual(r.status_code, 503)                 # 브로커 없음 — 그래도 사람 조작이므로 자동은 꺼진다
        self.assertFalse(registry.cube_settings("CUBE001")["auto_mode"])

    def test_auto_send_skips_when_auto_was_turned_off(self):
        class FakeMqtt:
            published = []

            def publish(self, *a, **k):
                FakeMqtt.published.append(a)
        old_mqtt, old_conn = main._mqtt, main._mqtt_connected
        main._mqtt, main._mqtt_connected = FakeMqtt(), True
        try:
            r = asyncio.run(main._send_control("jetson-01", "CUBE001", {"fan1": 33}, autoctl.ACTOR,
                                               action="auto_control", require_auto=True))
        finally:
            main._mqtt, main._mqtt_connected = old_mqtt, old_conn
        self.assertEqual(r["result"], "skipped")
        self.assertEqual(FakeMqtt.published, [])

    def test_auto_send_real_path_frame_and_ack(self):
        """실제 송신 경로: 7개 키 프레임, fan2·led2 는 장치 보고값(가상 고정값)으로, 순번 +1, ack 로 깨어남."""
        from app import agframe
        asyncio.run(registry.update_cube_settings("CUBE001", crop_id="rose", auto_mode=True))
        with main._state_lock:
            main._state.pop("CUBE001", None)
            c = main._cube("CUBE001")
            c.update(session="s9", last_seq=7, values=tele(session="s9", fan2=100, led2=0), seen=time.time(),
                     values_at=time.time())
        frames = []

        class FakeMqtt:
            def publish(self, topic, data, **k):
                obj, _ = agframe.decode(data)
                frames.append((topic, obj))
                main._resolve_ack("CUBE001", obj["seq"], "ok")
        old = (main._mqtt, main._mqtt_connected, main._loop)

        async def go():
            main._loop = asyncio.get_running_loop()
            return await main._auto_send("jetson-01", "CUBE001", {"fan1": 66, "led1": 40, "pump": False}, {"rules": ["시험"]})
        main._mqtt, main._mqtt_connected = FakeMqtt(), True
        try:
            result = asyncio.run(go())
        finally:
            main._mqtt, main._mqtt_connected, main._loop = old
        self.assertEqual(result, "ok")
        topic, obj = frames[0]
        self.assertTrue(topic.endswith("/CUBE001/notify/control"))
        self.assertEqual(obj, {"session": "s9", "seq": 8, "pump": False, "led1": 40, "led2": 0, "fan1": 66, "fan2": 100})


if __name__ == "__main__":
    unittest.main()
