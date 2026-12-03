# -*- coding: utf-8 -*-
"""
Laya 판단 읽기 (2026-12-01, 사용자 지시 "laya에 제어 권한 부여. 자동제어가 켜져있고 젯슨이 서버에 연결되어 있다면
laya가 설비를 제어할 수 있게").

  · 수집기(collector, 팀 helpai_decide)가 1분마다 젯슨 Laya 에 묻고 그 답을 shadow-YYYY-MM-DD.jsonl(KST 날짜)에
    한 줄씩 적는다. api 는 그 폴더를 읽기 전용으로 붙여(LAYA_LOG_DIR, 기본 /collector-logs) 큐브별 마지막 줄만 본다.
  · 쓸 수 있는 답 = 기록 시각이 LAYA_MAX_AGE_SECONDS(기본 90초) 안 · 모델 오류 없음 · 묶음 검사 불일치 없음.
    그 밖에는 None 과 까닭을 돌려주고, 자동 제어는 규칙으로 판단한다(젯슨 끊김·Laya 정지·폴더 없음 모두 같은 처리).
  · 확신 문턱(사용자 판정 2026-12-01 "그 항목만 규칙으로", 팀 설계 docs/01 §10 의 값):
      배기팬·LED(choice) 0.75 이상, 급수(noul) 0.9 이상 → Laya 답, 그 밖에는 그 항목만 규칙.
      데이터 이상(data_suspect) 0.8 이상 → 출력 유지(사용자 판정 "출력 유지(제어 멈춤)").
"""
import json
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional, Tuple

KST = timezone(timedelta(hours=9))

LOG_DIR = os.environ.get("LAYA_LOG_DIR", "/collector-logs").strip()
MAX_AGE_S = float(os.environ.get("LAYA_MAX_AGE_SECONDS", "90") or "90")
CHOICE_MIN = 0.75
NOUL_MIN = 0.9
SUSPECT_MIN = 0.8
TAIL_BYTES = 64 * 1024        # 처음 열 때 파일 끝에서 이만큼만 읽는다(한 줄 약 3 KB)
QUESTIONS = ("fan_action", "light_action", "irrigate_now", "plant_stress", "data_suspect")


def _kst_day(now: float) -> str:
    return datetime.fromtimestamp(now, KST).strftime("%Y-%m-%d")


def _epoch(iso) -> Optional[float]:
    try:
        return datetime.fromisoformat(str(iso)).timestamp()
    except (TypeError, ValueError):
        return None


class Reader:
    """오늘(KST) 파일을 이어서 읽고 큐브별 마지막 기록의 필요한 부분만 들고 있는다."""

    def __init__(self, log_dir: str = LOG_DIR):
        self.dir = log_dir
        self._path = None
        self._pos = 0
        self._latest: Dict[str, dict] = {}
        self.stats = {"dir": log_dir, "lines": 0, "bad_lines": 0, "last_read_error": None}

    def _keep(self, rec: dict):
        sn = rec.get("sn")
        t = _epoch(rec.get("t"))
        if not sn or t is None:
            self.stats["bad_lines"] += 1
            return
        m = rec.get("model") if isinstance(rec.get("model"), dict) else {}
        self._latest[sn] = {"t": t, "skipped": rec.get("skipped"), "error": m.get("error"),
                            "model_skipped": m.get("skipped"), "mismatch": m.get("mismatch") or [],
                            "revision": m.get("revision"), "top": m.get("top"), "confidence": m.get("confidence")}

    def poll(self, now: Optional[float] = None):
        now = now or time.time()
        if not self.dir:
            return
        path = os.path.join(self.dir, "shadow-%s.jsonl" % _kst_day(now))
        try:
            if path != self._path:
                self._path = path
                self._pos = max(0, os.path.getsize(path) - TAIL_BYTES) if os.path.exists(path) else 0
                first = True
            else:
                first = False
            if not os.path.exists(path):
                return
            size = os.path.getsize(path)
            if size < self._pos:                         # 파일이 줄었다(새로 만들어짐) → 처음부터
                self._pos, first = 0, False
            if size == self._pos:
                return
            with open(path, "rb") as f:
                f.seek(self._pos)
                chunk = f.read(size - self._pos)
            end = chunk.rfind(b"\n")
            if end < 0:
                return                                   # 아직 줄이 끝나지 않음
            body = chunk[:end]
            self._pos += end + 1
            lines = body.split(b"\n")
            if first and self._pos - (end + 1) > 0:
                lines = lines[1:]                        # 중간부터 읽었으면 첫 줄은 잘린 줄
            for raw in lines:
                if not raw.strip():
                    continue
                try:
                    rec = json.loads(raw.decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    self.stats["bad_lines"] += 1
                    continue
                self.stats["lines"] += 1
                if isinstance(rec, dict):
                    self._keep(rec)
            self.stats["last_read_error"] = None
        except OSError as e:
            self.stats["last_read_error"] = str(e)[:160]

    def latest(self, sn: str, now: Optional[float] = None) -> Tuple[Optional[dict], Optional[str]]:
        """(쓸 수 있는 답, None) 또는 (None, 까닭)."""
        now = now or time.time()
        self.poll(now)
        r = self._latest.get(sn)
        if r is None:
            return None, "Laya 기록 없음"
        age = now - r["t"]
        if age > MAX_AGE_S:
            return None, "Laya 답이 %d초 넘게 없음" % int(MAX_AGE_S)
        if r["skipped"]:
            return None, "수집기 건너뜀: %s" % str(r["skipped"])[:60]
        if r["error"]:
            return None, "Laya 오류: %s" % str(r["error"])[:80]
        if r["model_skipped"]:
            return None, "Laya 꺼짐: %s" % str(r["model_skipped"])[:60]
        if r["mismatch"]:
            return None, "묶음 검사 불일치: %s" % str(r["mismatch"][0])[:80]
        top, conf = r["top"], r["confidence"]
        if not isinstance(top, dict) or not isinstance(conf, dict):
            return None, "Laya 답 형식 이상"
        return {"t": r["t"], "age": round(age, 1), "revision": r["revision"],
                "top": {q: top.get(q) for q in QUESTIONS},
                "confidence": {q: conf.get(q) for q in QUESTIONS}}, None


_reader = Reader()


def latest(sn: str, now: Optional[float] = None):
    return _reader.latest(sn, now)


def status():
    return {"log_dir": _reader.stats["dir"], "max_age_s": MAX_AGE_S, "lines": _reader.stats["lines"],
            "bad_lines": _reader.stats["bad_lines"], "last_read_error": _reader.stats["last_read_error"],
            "thresholds": {"choice": CHOICE_MIN, "noul": NOUL_MIN, "suspect": SUSPECT_MIN}}
