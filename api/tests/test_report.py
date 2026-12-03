# -*- coding: utf-8 -*-
"""
AI 리포트 시험 (2026-10-07 젯슨 작성 방식, app/report.py · report_graph.py · report_material.py). 가짜 LLM 으로 돈다.

    cd edgeserver-JS/api && python -m unittest -v tests.test_report

  · 일정: 다음 02:00, 02:00~02:10·02:30~02:40 1분 간격, 완성 = 성공, 시간대 끝나면 작성 중단, 한도 초과는 곧바로 실패
  · 간격: 1~30일, 1일보다 길면 하루치 회차를 따로, 못 끝낸 하루치만 다시, 변경 = 마지막 회차 + 새 간격
  · 재료 텍스트: CSV(날짜+시각), 소수 둘째 자리(0 포함), 빈 값 -, 항목 설명, 자동 제어 기록 칸 줄이기
  · 라우트: 받기(최대 24시간), 재요청(실패만, 소유자만), 이전 결과 수신 라우트 없음
"""
import asyncio
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from datetime import datetime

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
os.environ.setdefault("INFLUX_READ_TOKEN", "")
os.environ.setdefault("SNAPSHOT_DIR", tempfile.mkdtemp(prefix="smartcube-snap-"))

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import jwt  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402

from app import main, registry, report  # noqa: E402
from app import report_graph as rg  # noqa: E402
from app import report_material as rm  # noqa: E402

SECRET = os.environ["SUPABASE_JWT_SECRET"]
ISS = os.environ["SUPABASE_ISSUER"]
OWNER = "11111111-2222-3333-4444-555555555555"
OTHER = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


def token(sub, instances=(), email="u@example.com"):
    now = int(time.time())
    claims = {"sub": sub, "email": email, "aud": "authenticated", "iss": ISS, "iat": now, "exp": now + 3600,
              "app_metadata": {"instances": list(instances), "operator": False}}
    return {"Authorization": "Bearer " + jwt.encode(claims, SECRET, algorithm="HS256")}


OWNER_H = token(OWNER, ["jetson-01"], "owner@x.com")
OTHER_H = token(OTHER, ["someone-else"], "other@x.com")


def kst(y, mo, d, h=0, mi=0, s=0):
    return datetime(y, mo, d, h, mi, s, tzinfo=report.KST).timestamp()


class ContextError(Exception):
    """llama-server 의 컨텍스트 초과 400(openai.BadRequestError 와 같은 status_code·문구)."""
    status_code = 400


class FakeLLM:
    """가짜 LLM: 받은 사용자 메시지를 쌓고 mode 대로 답한다.
    mode: ok | error | context | sleep(초) | fail_if(문자열이 재료에 있으면 error)"""

    def __init__(self):
        self.mode = "ok"
        self.sleep = 0.0
        self.fail_if = None
        self.calls = []
        self.on_call = None

    async def ainvoke(self, messages):
        text = messages[-1][1]
        self.calls.append(text)
        if self.on_call:
            self.on_call()
        if self.sleep:
            await asyncio.sleep(self.sleep)
        if self.mode == "error" or (self.fail_if and self.fail_if in text):
            raise RuntimeError("connection reset by peer")
        if self.mode == "context":
            raise ContextError("Error code: 400 - request (17759 tokens) exceeds the available context size (16384 tokens)")
        return AIMessage(content="리포트 본문 %d" % len(self.calls),
                         usage_metadata={"input_tokens": 5000, "output_tokens": 300, "total_tokens": 5300},
                         response_metadata={"finish_reason": "stop"})


def series(cube, start, stop, fields, every):
    # 범위 끝 10분 전 값 하나(항목마다). 시각은 KST ISO(실제 _report_series 와 같은 모양)
    t = datetime.fromisoformat(stop.replace("Z", "+00:00")).astimezone(report.KST)
    return {f: [[t.replace(minute=50, hour=(t.hour - 1) % 24).isoformat(), 23.4566]] for f in fields}


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="smartcube-report-")
        report.REPORT_DIR = self.dir
        rg.LLM_URL, rg.LLM_KEY = "http://llm.example/v1", "test-key"
        self.llm = FakeLLM()
        rg.set_llm(lambda: self.llm)
        report._run_lock = None
        report._inputs.clear()
        report.load()
        registry.set_static("jetson-01:CUBE001;jetson-02:CUBE002")
        report.settings("jetson-02", "CUBE002", kst(2027, 1, 1))   # 다른 인스턴스 큐브는 시험 기간에 회차가 없게
        report.bind(series=series, crop=lambda sn: {"crop_id": "rose", "profile": None, "auto_mode": True})

    def tearDown(self):
        rg.set_llm(None)
        shutil.rmtree(self.dir, ignore_errors=True)

    def tick(self, t):
        return asyncio.run(report.tick(t))

    def run_until(self, start, stop, step=15):
        t = start
        while t <= stop:
            self.tick(t)
            t += step

    def jobs(self, cube="CUBE001"):
        return sorted((j for j in report._jobs.values() if j["cube"] == cube),
                      key=lambda j: (j["anchor_ts"], j["period_end_ts"]))

    def files(self, job):
        d, jp, rp, ip = report._job_paths(job)
        return jp, rp, ip


class ScheduleTests(Base):
    def test_next_anchor(self):
        self.assertEqual(report.next_anchor_after(kst(2026, 10, 6, 15)), kst(2026, 10, 7, 2))
        self.assertEqual(report.next_anchor_after(kst(2026, 10, 6, 1, 59)), kst(2026, 10, 6, 2))
        self.assertEqual(report.next_anchor_after(kst(2026, 10, 6, 2)), kst(2026, 10, 6, 2))

    def test_first_job_written_with_result_and_input(self):
        report.settings("jetson-01", "CUBE001", kst(2026, 10, 6, 15))
        self.tick(kst(2026, 10, 6, 23))
        self.assertEqual(self.jobs(), [])
        self.tick(kst(2026, 10, 7, 2, 0, 5))
        (job,) = self.jobs()
        self.assertEqual(job["job_id"], "jetson-01.CUBE001.20261007T0200")
        self.assertEqual(job["status"], "done")
        self.assertEqual(job["period_start"], "2026-10-06T02:00:00+09:00")
        self.assertEqual(job["period_end"], "2026-10-07T02:00:00+09:00")
        self.assertEqual(job["part"], [1, 1])
        self.assertIsNone(job["progress"])
        jp, rp, ip = self.files(job)
        self.assertTrue(jp.endswith(os.path.join("jetson-01", "CUBE001", "2026-10-07", job["job_id"] + ".job.json")))
        with open(rp, encoding="utf-8") as f:
            result = json.load(f)
        self.assertEqual(result["steps"]["draft"], "리포트 본문 1")
        self.assertEqual(result["graph"], rg.GRAPH_NAME)
        self.assertEqual(result["llm"]["calls"][0]["prompt_tokens"], 5000)
        with open(ip, encoding="utf-8") as f:
            material = f.read()
        self.assertTrue(material.startswith("기간 2026-10-06 02:00 ~ 2026-10-07 02:00 (KST), 10m 평균"))
        self.assertIn("[센서]\ntime,temperature,humidity,lux,moisture_pct,fan1,led1,pump\n10-07 01:50,23.46,", material)
        self.assertIn(material, self.llm.calls[0])          # 보낸 재료 = 남긴 재료
        self.assertEqual(job["attempts"][-1]["calls"][0]["finish_reason"], "stop")

    def test_windows_every_minute_then_failed(self):
        self.llm.mode = "error"
        report.settings("jetson-01", "CUBE001", kst(2026, 10, 6, 15))
        self.run_until(kst(2026, 10, 7, 2), kst(2026, 10, 7, 2, 45))
        (job,) = self.jobs()
        wins = [a["window"] for a in job["attempts"]]
        self.assertEqual(wins.count("main"), 10)
        self.assertEqual(wins.count("retry"), 10)
        mins = [datetime.fromtimestamp(a["ts"], report.KST).strftime("%H:%M") for a in job["attempts"]]
        self.assertEqual(mins[:2], ["02:00", "02:01"])
        self.assertEqual(mins[9:12], ["02:09", "02:30", "02:31"])
        self.assertEqual(job["status"], "failed")
        self.assertIn("시간대", job["reason"])

    def test_done_is_not_written_again(self):
        report.settings("jetson-01", "CUBE001", kst(2026, 10, 6, 15))
        self.run_until(kst(2026, 10, 7, 2), kst(2026, 10, 7, 2, 45))
        self.assertEqual(len(self.llm.calls), 1)
        self.assertEqual(self.jobs()[0]["status"], "done")

    def test_window_end_stops_writing_then_retry_window(self):
        report.settings("jetson-01", "CUBE001", kst(2026, 10, 6, 15))
        self.llm.sleep = 2.0
        self.tick(kst(2026, 10, 7, 2, 9, 59))              # 02:10 까지 1초 남음 → 작성 중 중단
        (job,) = self.jobs()
        self.assertEqual(job["status"], "pending")
        self.assertEqual(job["attempts"][-1]["kind"], "window_end")
        self.assertIn("02:10", job["attempts"][-1]["error"])
        self.assertIsNone(job["progress"])
        self.llm.sleep = 0
        self.tick(kst(2026, 10, 7, 2, 30))                 # 재시도 시간대에 처음부터
        self.assertEqual(self.jobs()[0]["status"], "done")
        self.assertEqual(self.jobs()[0]["attempts"][-1]["window"], "retry")

    def test_context_overflow_fails_at_once(self):
        self.llm.mode = "context"
        report.settings("jetson-01", "CUBE001", kst(2026, 10, 6, 15))
        self.run_until(kst(2026, 10, 7, 2), kst(2026, 10, 7, 2, 45))
        (job,) = self.jobs()
        self.assertEqual(job["status"], "failed")
        self.assertEqual(len(job["attempts"]), 1)
        self.assertEqual(job["attempts"][0]["kind"], "context")
        self.assertTrue(job["reason"].startswith("컨텍스트 한도 초과"))

    def test_interval_3_makes_three_daily_jobs_in_order(self):
        report.set_interval("jetson-01", "CUBE001", 3, kst(2026, 10, 6, 15))
        self.tick(kst(2026, 10, 7, 2))
        jobs = self.jobs()
        self.assertEqual([j["job_id"] for j in jobs], ["jetson-01.CUBE001.20261005T0200", "jetson-01.CUBE001.20261006T0200",
                                                       "jetson-01.CUBE001.20261007T0200"])
        self.assertEqual([j["part"] for j in jobs], [[1, 3], [2, 3], [3, 3]])
        self.assertEqual([report.job_date(j) for j in jobs], ["2026-10-05", "2026-10-06", "2026-10-07"])
        self.assertEqual([report.public_job(j)["date"] for j in jobs], ["2026-10-05", "2026-10-06", "2026-10-07"])
        for j in jobs:
            self.assertEqual(j["status"], "done")
            self.assertEqual(j["period_end_ts"] - j["period_start_ts"], 86400)
            self.assertEqual(j["part"][1], 3)                     # 간격 = 순번의 전체 수(SQL v9 에서 간격 칸을 뺌)
            for k in report.DROPPED_KEYS:
                self.assertNotIn(k, j)
        self.assertIn("기간 2026-10-04 02:00", self.llm.calls[0])     # 오래된 날부터 차례로
        self.assertIn("기간 2026-10-06 02:00", self.llm.calls[2])
        self.assertEqual(report.settings("jetson-01", "CUBE001")["next_anchor"], kst(2026, 10, 10, 2))

    def test_only_unfinished_day_is_retried(self):
        report.set_interval("jetson-01", "CUBE001", 3, kst(2026, 10, 6, 15))
        self.llm.fail_if = "기간 2026-10-05 02:00"          # 가운데 하루치만 실패
        self.run_until(kst(2026, 10, 7, 2), kst(2026, 10, 7, 2, 15))
        st = [j["status"] for j in self.jobs()]
        self.assertEqual(st, ["done", "pending", "done"])
        self.llm.fail_if = None
        n = len(self.llm.calls)
        self.tick(kst(2026, 10, 7, 2, 30))
        self.assertEqual([j["status"] for j in self.jobs()], ["done", "done", "done"])
        self.assertEqual(len(self.llm.calls), n + 1)

    def test_interval_change_from_last_anchor(self):
        report.settings("jetson-01", "CUBE001", kst(2026, 10, 6, 15))
        self.tick(kst(2026, 10, 7, 2))
        report.set_interval("jetson-01", "CUBE001", 3, kst(2026, 10, 7, 12))
        self.tick(kst(2026, 10, 9, 2, 5))
        self.assertEqual(len(self.jobs()), 1)
        self.tick(kst(2026, 10, 10, 2))
        self.assertEqual([j["period_start"] for j in self.jobs()[1:]],
                         ["2026-10-07T02:00:00+09:00", "2026-10-08T02:00:00+09:00", "2026-10-09T02:00:00+09:00"])

    def test_interval_change_into_past_makes_failed_rounds(self):
        report.settings("jetson-01", "CUBE001", kst(2026, 9, 30, 15))
        self.tick(kst(2026, 10, 1, 2))                      # 10-01 회차(1일)
        report.set_interval("jetson-01", "CUBE001", 1, kst(2026, 10, 6, 15))
        self.tick(kst(2026, 10, 6, 15, 0, 10))              # 10-02~10-06 은 지난 회차 → 회차별 실패
        jobs = self.jobs()
        self.assertEqual([report.job_date(j) for j in jobs], ["2026-10-01", "2026-10-02", "2026-10-03", "2026-10-04",
                                                     "2026-10-05", "2026-10-06"])
        for j in jobs[1:]:
            self.assertEqual(j["status"], "failed")
            self.assertEqual(j["attempts"], [])
        self.assertEqual(report.settings("jetson-01", "CUBE001")["next_anchor"], kst(2026, 10, 7, 2))

    def test_missing_llm_config(self):
        rg.LLM_KEY = ""
        report.settings("jetson-01", "CUBE001", kst(2026, 10, 6, 15))
        self.tick(kst(2026, 10, 7, 2))
        job = self.jobs()[0]
        self.assertEqual(job["status"], "pending")
        self.assertIn("미설정", job["attempts"][0]["error"])
        self.assertEqual(self.llm.calls, [])

    def test_series_failure_is_attempt_failure(self):
        def broken(*a):
            raise RuntimeError("Read timed out")
        report.bind(series=broken)
        report.settings("jetson-01", "CUBE001", kst(2026, 10, 6, 15))
        self.tick(kst(2026, 10, 7, 2))
        job = self.jobs()[0]
        self.assertEqual(job["status"], "pending")
        self.assertIn("센서 값 조회 실패", job["attempts"][0]["error"])
        self.assertEqual(self.llm.calls, [])

    def test_progress_while_writing(self):
        seen = []
        self.llm.on_call = lambda: seen.append(dict(report._jobs["jetson-01.CUBE001.20261007T0200"]))
        report.settings("jetson-01", "CUBE001", kst(2026, 10, 6, 15))
        self.tick(kst(2026, 10, 7, 2))
        self.assertEqual(seen[0]["status"], "writing")
        self.assertEqual(seen[0]["progress"], {"step": 1, "total": 1, "name": "draft", "label": "초안"})
        with open(self.files(seen[0])[0], encoding="utf-8") as f:   # 진행 단계는 메모리에만(저장하지 않음)
            self.assertNotIn("progress", json.load(f))

    def test_reload_and_legacy_statuses(self):
        report.settings("jetson-01", "CUBE001", kst(2026, 10, 6, 15))
        self.tick(kst(2026, 10, 7, 2))
        legacy = dict(self.jobs()[0], job_id="jetson-01.CUBE001.20261006T0200", status="accepted", date="2026-10-06")
        report._save_job(legacy)
        sending = dict(legacy, job_id="jetson-01.CUBE001.20261005T0200", status="sending", date="2026-10-05")
        report._save_job(sending)
        report._jobs.clear()
        report._settings.clear()
        self.assertEqual(report.load(), 3)
        by = {j["job_id"]: j for j in self.jobs()}
        self.assertEqual(by["jetson-01.CUBE001.20261007T0200"]["status"], "done")
        self.assertEqual(by["jetson-01.CUBE001.20261006T0200"]["status"], "failed")
        self.assertIn("이전 방식", by["jetson-01.CUBE001.20261006T0200"]["reason"])
        self.assertEqual(by["jetson-01.CUBE001.20261005T0200"]["status"], "pending")
        self.assertEqual(report.settings("jetson-01", "CUBE001")["next_anchor"], kst(2026, 10, 8, 2))


class MaterialTests(unittest.TestCase):
    def test_series_csv(self):
        s = {"temperature": [["2026-10-05T17:10:00Z", 23.4566], ["2026-10-06T02:20:00+09:00", 23.5]],
             "fan1": [["2026-10-06T02:10:00+09:00", 33]],
             "moisture_pct": [["2026-10-06T02:10:00+09:00", 43.1]]}
        text, n = rm.series_csv(s, ["temperature", "moisture_pct", "fan1"])
        self.assertEqual(n, 2)
        self.assertEqual(text.split("\n"), ["time,temperature,moisture_pct,fan1",
                                            "10-06 02:10,23.46,43.10,33.00",
                                            "10-06 02:20,23.50,-,-"])

    def test_records_trimmed(self):
        recs = [
            {"at": "2026-10-05T23:00:00+00:00", "action": "auto_control", "email": "auto",
             "payload": {"requested": {"fan1": 66}, "sent": {"fan1": 66, "led1": 50, "pump": False}, "crop": "rose",
                         "phase": "day", "rules": ["배기팬: 온도 높음", "LED: 조도 낮음"],
                         "readings": {"temperature": 31.2}, "ranges": {"temp": [20, 28]}}, "result": "ok"},
            {"at": "2026-10-06T04:12:00+00:00", "action": "auto_off_manual", "email": "owner@x.com", "payload": {},
             "result": "ok"},
            {"at": "2026-10-06T05:00:00+00:00", "action": "crop_set", "email": "owner@x.com",
             "payload": {"crop_id": "rose"}, "result": "ok"},
        ]
        text = rm.records_csv(recs)
        lines = text.split("\n")
        self.assertEqual(lines[0], "time,action,sent,rules,phase,result")
        self.assertEqual(lines[1], "10-06 08:00,auto_control,fan1=66 led1=50 pump=0,배기팬: 온도 높음; LED: 조도 낮음,day,ok")
        self.assertEqual(lines[2], "10-06 13:12,auto_off_manual(사람),-,-,-,ok")
        self.assertEqual(lines[3], "10-06 14:00,crop_set(사람),crop_id=rose,-,-,ok")
        for gone in ("owner@x.com", "31.2", "requested", "readings", "ranges", "20, 28"):
            self.assertNotIn(gone, text)

    def test_build_sections(self):
        m = rm.build(period_start=kst(2026, 10, 6, 2), period_end=kst(2026, 10, 7, 2), every="10m",
                     fields=["temperature", "pump", "new_field"], series={}, crop={"crop_id": "rose"},
                     records=None, records_error="HTTP 500")
        parts = m["text"].split("\n\n")
        self.assertEqual(parts[0], "기간 2026-10-06 02:00 ~ 2026-10-07 02:00 (KST), 10m 평균, 시각 = 집계 창 끝")
        self.assertEqual(parts[1], "temperature: 온도(°C)\npump: 10분 중 급수가 켜져 있던 비율(0~1)\nnew_field")
        self.assertEqual(parts[2], "[센서]\ntime,temperature,pump,new_field")
        self.assertEqual(parts[3], '[작물]\n{"crop_id":"rose"}')
        self.assertEqual(parts[4], "[자동 제어 기록]\n자동 제어 기록을 가져오지 못함: HTTP 500")
        self.assertEqual(m["rows"], 0)
        self.assertEqual(m["bytes"], len(m["text"].encode("utf-8")))


class RouteTests(Base):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)

    def setUp(self):
        super().setUp()
        report.settings("jetson-01", "CUBE001", kst(2026, 10, 6, 15))
        self.llm.mode = "context"
        self.tick(kst(2026, 10, 7, 2))                     # 실패 회차 하나
        self.llm.mode = "ok"
        self.job = self.jobs()[0]["job_id"]

    def test_settings_routes(self):
        base = "/i/jetson-01/cubes/CUBE001/report-settings"
        g = self.client.get(base, headers=OWNER_H).json()
        self.assertEqual(g["interval_days"], 1)
        self.assertEqual(g["next_anchor"], "2026-10-08T02:00:00+09:00")
        self.assertTrue(g["llm_ready"])
        self.assertEqual(g["now_max_hours"], 24)
        for bad in (0, 31, "x"):
            self.assertEqual(self.client.put(base, json={"interval_days": bad}, headers=OWNER_H).status_code, 422)
        self.assertEqual(self.client.put(base, json={"interval_days": 3}, headers=OTHER_H).status_code, 403)
        p = self.client.put(base, json={"interval_days": 3}, headers=OWNER_H).json()
        self.assertEqual(p["interval_days"], 3)
        self.assertEqual(p["next_anchor"], "2026-10-10T02:00:00+09:00")
        self.assertEqual(p["next_period_start"], "2026-10-07T02:00:00+09:00")
        self.assertEqual(self.client.get("/i/jetson-01/cubes/CUBE002/report-settings",
                                         headers=OWNER_H).status_code, 404)

    def test_now_request_queued_then_written(self):
        base = "/i/jetson-01/cubes/CUBE001/reports/now"
        before = report.settings("jetson-01", "CUBE001")["next_anchor"]
        r = self.client.post(base, json={"start": "2026-10-05T12:00:00+09:00", "end": "2026-10-06T12:00:00+09:00"},
                             headers=OWNER_H)
        self.assertEqual(r.status_code, 200, r.text)
        j = r.json()
        self.assertEqual((j["kind"], j["status"]), ("now", "pending"))
        self.assertRegex(j["job_id"], r"^jetson-01\.CUBE001\.\d{8}T\d{6}$")
        self.tick(kst(2026, 10, 7, 12))                     # 시간대와 무관하게 곧바로
        done = report._jobs[j["job_id"]]
        self.assertEqual(done["status"], "done")
        self.assertEqual(done["attempts"][-1]["window"], "now")
        self.assertIn("기간 2026-10-05 12:00 ~ 2026-10-06 12:00", self.llm.calls[-1])
        self.assertEqual(report.settings("jetson-01", "CUBE001")["next_anchor"], before)   # 정기 일정 무영향
        g = self.client.get("/i/jetson-01/cubes/CUBE001/reports/" + j["job_id"], headers=OWNER_H).json()
        self.assertEqual(g["result"]["steps"]["draft"], "리포트 본문 %d" % len(self.llm.calls))
        kinds = {x["kind"] for x in self.client.get("/i/jetson-01/cubes/CUBE001/reports", headers=OWNER_H).json()["reports"]}
        self.assertEqual(kinds, {"now", "scheduled"})

    def test_now_validation(self):
        base = "/i/jetson-01/cubes/CUBE001/reports/now"
        post = lambda body, h=OWNER_H: self.client.post(base, json=body, headers=h)   # noqa: E731
        self.assertEqual(post({"start": "2026-10-06T12:00:00+09:00", "end": "2026-10-06T12:00:00+09:00"}).status_code, 400)
        self.assertEqual(post({"start": "2026-10-06T12:00:00+09:00", "end": "2099-01-01T00:00:00+09:00"}).status_code, 400)
        r = post({"start": "2026-10-05T12:00:00+09:00", "end": "2026-10-06T12:00:01+09:00"})       # 24시간 초과
        self.assertEqual(r.status_code, 400)
        self.assertIn("24시간", r.json()["detail"])
        self.assertEqual(post({"start": "2026-10-05T12:00:00+09:00", "end": "2026-10-06T12:00:00+09:00"}).status_code, 200)
        self.assertEqual(post({"start": "2026-10-05T12:00", "end": "2026-10-05T13:00"}, OTHER_H).status_code, 403)
        r = post({"start": "2026-10-05T12:00", "end": "2026-10-05T13:00"})          # 시간대 없으면 한국 시간
        self.assertEqual(r.json()["period_start"], "2026-10-05T12:00:00+09:00")

    def test_retry_only_failed_and_owner(self):
        retry = "/i/jetson-01/cubes/CUBE001/reports/%s/retry" % self.job
        self.assertEqual(report._jobs[self.job]["status"], "failed")
        self.assertEqual(self.client.post(retry, headers=OTHER_H).status_code, 403)
        r = self.client.post(retry, headers=OWNER_H)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["status"], "pending")
        self.assertEqual(self.client.post(retry, headers=OWNER_H).status_code, 409)   # 대기 중
        self.tick(kst(2026, 10, 7, 12))
        job = report._jobs[self.job]
        self.assertEqual(job["status"], "done")
        self.assertEqual(job["attempts"][-1]["window"], "manual")
        self.assertEqual(self.client.post(retry, headers=OWNER_H).status_code, 409)   # 완료

    def test_retry_failure_reason(self):
        self.llm.mode = "error"
        self.client.post("/i/jetson-01/cubes/CUBE001/reports/%s/retry" % self.job, headers=OWNER_H)
        self.tick(kst(2026, 10, 7, 12))
        job = report._jobs[self.job]
        self.assertEqual(job["status"], "failed")
        self.assertTrue(job["reason"].startswith("재요청 실패"))

    def test_old_result_routes_gone(self):
        for what in ("result", "fail"):
            self.assertEqual(self.client.post("/report/jobs/%s/%s" % (self.job, what), json={"a": 1}).status_code, 404)

    def test_list_reports(self):
        r = self.client.get("/i/jetson-01/cubes/CUBE001/reports", headers=OWNER_H).json()
        self.assertEqual(r["total"], 1)
        self.assertEqual(r["reports"][0]["job_id"], self.job)
        self.assertNotIn("attempts", r["reports"][0])
        self.assertNotIn("queued_ts", r["reports"][0])
        self.assertEqual(self.client.get("/i/jetson-01/cubes/CUBE001/reports", headers=OTHER_H).status_code, 403)


class ProviderTests(unittest.TestCase):
    """LLM 제공자 전환(2026-11-04 사용자 지시): 환경변수만으로 gemini ↔ local(코드 변경 없이 되돌림)."""

    ENV = ("REPORT_LLM_PROVIDER", "GEMINI_API_KEY", "REPORT_LLM_MODEL", "REPORT_LLM_URL", "HELPAI_LLM_KEY",
           "REPORT_LLM_MAX_TOKENS", "REPORT_LLM_REASONING", "REPORT_LLM_TIMEOUT")

    def setUp(self):
        self.saved = {k: os.environ.get(k) for k in self.ENV}

    def tearDown(self):
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        rg.reload_config()
        rg.set_llm(None)

    def reload(self, **env):
        for k in self.ENV:
            os.environ.pop(k, None)
        os.environ.update(env)
        rg.reload_config()
        rg.set_llm(None)

    def test_default_is_local(self):
        # REPORT_LLM_PROVIDER 미설정 = 기존 배포(젯슨 등) 그대로 local
        self.reload(REPORT_LLM_URL="http://llm.example/v1", HELPAI_LLM_KEY="k")
        self.assertEqual(rg.PROVIDER, "local")
        self.assertTrue(rg.ready())
        self.assertEqual(rg.LLM_MODEL, "local")
        self.assertEqual(rg.LLM_MAX_TOKENS, 1500)
        self.reload()
        self.assertFalse(rg.ready())
        self.assertEqual(rg.missing_env(), "REPORT_LLM_URL, HELPAI_LLM_KEY")

    def test_gemini_ready_needs_key_only(self):
        self.reload(REPORT_LLM_PROVIDER="gemini")
        self.assertFalse(rg.ready())
        self.assertEqual(rg.missing_env(), "GEMINI_API_KEY")
        self.reload(REPORT_LLM_PROVIDER="gemini", GEMINI_API_KEY="g-key")
        self.assertTrue(rg.ready())
        self.assertEqual(rg.LLM_MODEL, "gemini-3.8-flash")
        self.assertEqual(rg.LLM_MAX_TOKENS, 4096)
        self.assertEqual(rg.describe(), "gemini gemini-3.8-flash")

    def test_gemini_model_build(self):
        self.reload(REPORT_LLM_PROVIDER="gemini", GEMINI_API_KEY="g-key", REPORT_LLM_MODEL="gemini-x")
        m = rg._model()
        self.assertEqual(m.model_name, "gemini-x")
        self.assertEqual(m.openai_api_base, rg.GEMINI_URL)
        self.assertEqual(m.openai_api_key.get_secret_value(), "g-key")
        self.assertEqual(m.reasoning_effort, "low")
        self.assertIsNone(m.extra_body)          # llama 전용 chat_template_kwargs 를 Gemini 에 보내지 않는다

    def test_local_model_build(self):
        self.reload(REPORT_LLM_URL="http://llm.example/v1", HELPAI_LLM_KEY="k")
        m = rg._model()
        self.assertEqual(m.model_name, "local")
        self.assertEqual(m.openai_api_base, "http://llm.example/v1")
        self.assertEqual(m.openai_api_key.get_secret_value(), "k")
        self.assertEqual(m.extra_body, {"chat_template_kwargs": {"enable_thinking": False}})
        self.assertIsNone(m.reasoning_effort)


if __name__ == "__main__":
    unittest.main()
