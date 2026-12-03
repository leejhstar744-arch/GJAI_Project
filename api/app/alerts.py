# -*- coding: utf-8 -*-
"""
알림 이력 — 서버가 알림을 만들고 저장한다 (2026-12-01, api 0.9.14, SQL v10 `alerts`).

사용자 결정(2026-12-01):
  · 브라우저가 아니라 서버 api 가 알림을 만들고 Supabase 에 저장한다("방안 2"). 화면은 목록·확인·비우기만.
  · 종류
      offline       통신 끊김·복구 — 큐브 값이 60초 넘게 안 오면. 다시 오면 해소(복구)
      sensor_check  센서 점검 — 자동 제어의 "센서 점검 필요"(값 없음) + 센서·배선 이상(플러그 에이전트 경보)
      out_of_range  목표 범위 이탈 — 10분 이어지면. 작물이 배정된 큐브 전부(자동 제어가 꺼져 있어도)
      plant_state   식물 상태 — 플러그 에이전트의 식물 스트레스 경보
      auto_control  자동 제어 — 일시 정지(연속 실패)
  · 화면에는 규칙인지 모델인지 보이지 않는다("룰베이스인지 모델인지 사용자가 알 필요는 없어").
    판단 근거(확신 등)는 detail 칸에만 두고 목록 응답에서는 뺀다.
  · 같은 큐브의 같은 알림(종류·구분)은 30분 안에 다시 만들지 않는다. 이상이 풀리면 그 알림에 해소 시각을 적는다.
    30분 안에 다시 생긴 이상은 30분이 지난 뒤에도 이어지고 있으면 그때 새로 만든다.
  · 비우기 = 그 인스턴스의 알림을 서버에서 지운다. 아직 이어지는 이상은 풀렸다가 다시 생길 때 새로 기록된다.

동작
  · CHECK_S(30초)마다 check() — 큐브 수신 시각·자동 제어 상태·작물 범위를 본다. api 가 막 켜진 뒤 60초는
    통신 끊김을 판단하지 않는다(그동안 아직 값을 못 받은 것일 수 있으므로).
  · 플러그 에이전트 경보는 GET {PLUG_AGENT_URL}/alerts(X-Agent-Key) 를 읽어 새 것만 가져온다(플러그 에이전트는 고치지 않음).
    api 를 다시 켠 직후에는 10분 안에 난 경보만 가져온다(지운 경보가 되살아나지 않게).
  · Supabase 가 없으면(시험·개발) 메모리에만 둔다. 표가 없으면(SQL v10 전) 로그를 남기고 메모리에만 둔다.

환경변수
  ALERT_CHECK_SECONDS 30 · ALERT_OFFLINE_SECONDS 60 · ALERT_RANGE_SECONDS 600 · ALERT_REPEAT_SECONDS 1800
  PLUG_AGENT_URL (예: http://plug-agent:8090, 비우면 끔) · PLUG_AGENT_KEY (플러그 에이전트 AGENT_UI_KEY 와 같은 값)
"""
import asyncio
import os
import secrets
import threading
import time
from datetime import datetime
from typing import Callable, Dict, List, Optional

from . import autoctl, crops, registry, supa

KST = autoctl.KST
TABLE = "alerts"


def _env_f(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "") or default)
    except ValueError:
        return default


CHECK_S = _env_f("ALERT_CHECK_SECONDS", 30)
OFFLINE_S = _env_f("ALERT_OFFLINE_SECONDS", 60)
RANGE_S = _env_f("ALERT_RANGE_SECONDS", 600)
REPEAT_S = _env_f("ALERT_REPEAT_SECONDS", 1800)
PLUG_URL = os.environ.get("PLUG_AGENT_URL", "").strip().rstrip("/")
PLUG_KEY = os.environ.get("PLUG_AGENT_KEY", "").strip()
PLUG_BACKFILL_S = 600
KEEP_PER_INSTANCE = 2000          # 메모리에 두는 최근 알림 수(표에는 다 남는다)
LIST_MAX = 500

KINDS = ("offline", "sensor_check", "out_of_range", "plant_state", "auto_control")
PUBLIC = ("id", "cube_sn", "kind", "key", "severity", "title", "message", "started_at", "resolved_at", "ack_at", "ack_by")

# 범위 이탈 항목: (알림 구분, 텔레메트리 키, 이름+조사, 단위)
RANGE_ITEMS = (
    ("temp", "temperature", "온도가", "°C"),
    ("humidity", "humidity", "습도가", "%"),
    ("soil_moisture", "moisture_pct", "토양 수분이", "%"),
    ("lux", "lux", "조도가", " lux"),
)

_lock = threading.RLock()
_items: Dict[str, dict] = {}          # id → 행(표와 같은 칸)
_open: Dict[tuple, str] = {}          # (큐브, 종류, 구분) → 이어지는 알림 id
_last: Dict[tuple, float] = {}        # (큐브, 종류, 구분) → 마지막으로 만든 시각
_range: Dict[tuple, dict] = {}        # (큐브, 항목) → {"side", "since"} 지금 이어지는 범위 밖
_plug_rows: Dict[tuple, str] = {}     # (큐브, 이유, 경보 시각) → 알림 id (이미 가져온 플러그 에이전트 경보)
_plug_seen: set = set()
_deps: Dict[str, Callable] = {}
_log: Callable = print
_started = time.time()
_plug_polled = False
_writer: Optional[supa.Writer] = None
stats = {"table": None, "checks": 0, "created": 0, "resolved": 0, "plug": "off" if not PLUG_URL else None,
         "plug_error": None, "last_error": None}


def set_logger(fn):
    global _log
    _log = fn


def bind(*, snapshot: Callable, seen: Callable, auto_mode: Optional[Callable] = None):
    """snapshot(sn) -> (values, status, values_at), seen(sn) -> 마지막 수신 시각 또는 None, auto_mode(sn) -> bool."""
    _deps.update(snapshot=snapshot, seen=seen,
                 auto_mode=auto_mode or (lambda sn: bool(registry.cube_settings(sn).get("auto_mode"))))


def reset_for_tests():
    global _started, _plug_polled
    with _lock:
        _items.clear()
        _open.clear()
        _last.clear()
        _range.clear()
        _plug_rows.clear()
        _plug_seen.clear()
    _started = time.time()
    _plug_polled = False
    stats.update(table=None, checks=0, created=0, resolved=0)


def _use_table() -> bool:
    return stats["table"] is True


def _persist(label: str, fn: Callable[[], None]):
    global _writer
    if not _use_table():
        return
    if _writer is None:
        _writer = supa.Writer("alerts", log=_log)
    _writer.put(label, fn)


def flush(timeout_s: float = 5.0):
    if _writer is not None:
        _writer.flush(timeout_s)


def _hms(t: Optional[float]) -> str:
    return datetime.fromtimestamp(t, KST).strftime("%H:%M:%S") if t else "?"


def _hm(t: float) -> str:
    return datetime.fromtimestamp(t, KST).strftime("%H:%M")


def _fmt(v: float) -> str:
    if abs(v) >= 1000:
        return "{:,.0f}".format(v)
    return ("%.1f" % v).rstrip("0").rstrip(".")


# ──────────────────────────────────────────────── 불러오기

def load() -> int:
    """재시작 때 표에서 이어받는다. 표가 없으면(SQL v10 전) 메모리로만."""
    if not supa.ENABLED or registry.STATIC:
        stats["table"] = None
        return 0
    try:
        rows = supa.select_all(TABLE, {"select": "*", "order": "started_at.desc"})
    except Exception as e:   # noqa: BLE001
        stats["table"] = False
        stats["last_error"] = str(e)[:200]
        _log("[alerts] alerts 표를 읽지 못함(SQL v10 전?) — 메모리로만 동작: %s" % str(e)[:120])
        return 0
    with _lock:
        per: Dict[str, int] = {}
        for r in rows:
            if not isinstance(r.get("id"), str) or r.get("kind") not in KINDS:
                continue
            k = (r["cube_sn"], r["kind"], r["key"])
            _last[k] = max(_last.get(k, 0.0), float(r["started_at"]))
            det = r.get("detail") or {}
            if r.get("resolved_at") is None and not det.get("no_end"):
                _open.setdefault(k, r["id"])
            if det.get("plug_t") is not None:
                pk = (r["cube_sn"], det.get("reason"), det.get("plug_t"))
                _plug_seen.add(pk)
                _plug_rows[pk] = r["id"]
            iid = r["instance_id"]
            per[iid] = per.get(iid, 0) + 1
            if per[iid] <= KEEP_PER_INSTANCE:
                _items[r["id"]] = r
    stats["table"] = True
    return len(rows)


# ──────────────────────────────────────────────── 만들기·해소

def _new_id(now: float) -> str:
    return "al-%d-%s" % (int(now * 1000), secrets.token_hex(3))


def _create(iid: str, sn: str, kind: str, key: str, severity: str, title: str, message: str,
            detail: dict, now: float, opens: bool = True) -> dict:
    row = {"id": _new_id(now), "instance_id": iid, "cube_sn": sn, "kind": kind, "key": key, "severity": severity,
           "title": title, "message": message, "detail": detail, "started_at": int(now),
           "resolved_at": None, "ack_at": None, "ack_by": None}
    k = (sn, kind, key)
    with _lock:
        _items[row["id"]] = row
        _last[k] = now
        if opens:
            _open[k] = row["id"]
    stats["created"] += 1
    _log("[alerts] %s %s/%s: %s — %s" % (sn, kind, key, title, message))
    data = dict(row)
    _persist("insert " + row["id"], lambda: supa.insert(TABLE, [data]))
    return row


def _patch(aid: str, fields: dict):
    _persist("patch " + aid, lambda: supa.request("PATCH", TABLE, params={"id": "eq." + aid}, body=fields,
                                                  prefer="return=minimal"))


def _resolve(k: tuple, now: float):
    with _lock:
        aid = _open.pop(k, None)
        row = _items.get(aid) if aid else None
        if row is None or row["resolved_at"] is not None:
            return
        row["resolved_at"] = int(now)
    stats["resolved"] += 1
    _log("[alerts] %s %s/%s 해소" % k)
    _patch(aid, {"resolved_at": int(now)})


def _condition(iid: str, sn: str, kind: str, key: str, active: bool, now: float, make: Callable[[], tuple]):
    """active 면 (없을 때) 알림을 만들고, 아니면 이어지는 알림을 해소한다. make() -> (심각도, 제목, 내용, 상세)."""
    k = (sn, kind, key)
    if not active:
        if k in _open:
            _resolve(k, now)
        return
    if k in _open:
        return
    if now - _last.get(k, float("-inf")) < REPEAT_S:
        return                                   # 30분 안 — 이어지면 30분 뒤에 만든다
    severity, title, message, detail = make()
    _create(iid, sn, kind, key, severity, title, message, detail, now)


def _open_keys(sn: str, kind: str) -> List[str]:
    with _lock:
        return [k[2] for k in _open if k[0] == sn and k[1] == kind]


# ──────────────────────────────────────────────── 판단

def _cubes() -> List[tuple]:
    out = []
    for iid in registry.ids():
        for sn in registry.cubes_of(iid):
            out.append((iid, sn))
    return out


def _check_offline(iid: str, sn: str, now: float) -> bool:
    """끊겼으면 True(다른 판단은 값이 없으니 건너뛴다)."""
    if now - _started < OFFLINE_S:
        return False
    seen = _deps["seen"](sn)
    active = seen is None or now - seen > OFFLINE_S

    def make():
        if seen is None:
            msg = "서버가 다시 시작된 뒤 값을 받은 적이 없습니다."
        else:
            msg = "%d초 넘게 값이 오지 않았습니다. 마지막 수신 %s." % (int(OFFLINE_S), _hms(seen))
        return "warning", "%s 통신 끊김" % sn, msg, {"last_seen": seen}

    _condition(iid, sn, "offline", "offline", active, now, make)
    return active


def _check_auto(iid: str, sn: str, now: float):
    st = autoctl.view(sn)
    reasons = {}
    if st:
        for a in st.get("alerts") or []:
            if not a.startswith("센서 점검 필요"):
                continue
            why = a.split(": ", 1)[1] if ": " in a else a
            if why.startswith("보고가"):
                continue                         # 통신 끊김 알림이 맡는다
            reasons["auto:" + why] = why
    for key in _open_keys(sn, "sensor_check"):
        if key.startswith("auto:") and key not in reasons:
            _condition(iid, sn, "sensor_check", key, False, now, None)
    for key, why in reasons.items():
        _condition(iid, sn, "sensor_check", key, True, now,
                   lambda why=why: ("warning", "%s 센서 점검 필요" % sn, "%s. 센서를 확인해 주세요." % why, {"reason": why}))

    paused = st.get("paused") if st else None
    fails = int(st.get("fails") or 0) if st else 0
    last = (st.get("last_action") or {}).get("result") if st else None
    _condition(iid, sn, "auto_control", "paused", bool(paused), now,
               lambda: ("danger", "%s 자동 제어 일시 정지" % sn,
                        "명령이 연속 %d번 실패해 자동 제어를 잠시 멈췄습니다. 자동 제어를 다시 켜면 이어서 합니다." % fails,
                        {"paused": paused, "last_result": last}))


def _side(x: Optional[float], rng: Optional[dict]) -> Optional[str]:
    if x is None or rng is None:
        return None
    if x < rng["min"]:
        return "low"
    if x > rng["max"]:
        return "high"
    return None


def _check_range(iid: str, sn: str, now: float):
    prof = crops.profile(registry.cube_settings(sn).get("crop_id"))
    if prof is None:                             # 작물 없음 → 범위가 없으니 이어지던 이탈도 끝
        for item, *_ in RANGE_ITEMS:
            _range.pop((sn, item), None)
            _condition(iid, sn, "out_of_range", item, False, now, None)
        return
    values, _status, values_at = _deps["snapshot"](sn)
    if not values or not values_at or now - values_at > autoctl.STALE_S:
        for item, *_ in RANGE_ITEMS:
            _range.pop((sn, item), None)         # 값이 끊긴 동안은 세지 않는다(이어지던 알림은 그대로)
        return
    day = autoctl.is_day(prof, autoctl.kst_minutes(now))
    ranges = {"temp": prof["temp_day"] if day else prof["temp_night"],
              "humidity": prof["humidity_day"] if day else prof["humidity_night"],
              "soil_moisture": prof["soil_moisture"],
              "lux": prof["lux_day"] if day else None}
    for item, field, name, unit in RANGE_ITEMS:
        rng = ranges[item]
        x = autoctl._num(values.get(field))
        side = _side(x, rng)
        if side is None:
            _range.pop((sn, item), None)
            if x is not None or rng is None:     # 값이 범위 안이거나(밤의 조도처럼) 범위가 없어짐 → 해소
                _condition(iid, sn, "out_of_range", item, False, now, None)
            continue
        tr = _range.get((sn, item))
        if tr is None or tr["side"] != side:
            tr = _range[(sn, item)] = {"side": side, "since": now}
        if now - tr["since"] < RANGE_S:
            continue
        label = "%s 범위" % ("낮" if day else "밤") if item in ("temp", "humidity", "lux") else "범위"

        def make(name=name, unit=unit, x=x, rng=rng, tr=tr, label=label, item=item, side=side):
            mins = int(RANGE_S // 60)
            msg = "%s%s · %s %s~%s%s · %s부터" % (_fmt(x), unit, label, _fmt(rng["min"]), _fmt(rng["max"]), unit, _hm(tr["since"]))
            title = "%s %s %d분째 범위 밖" % (sn, name, mins)
            return "warning", title, msg, {"item": item, "side": side, "value": x, "min": rng["min"], "max": rng["max"],
                                           "phase": "day" if day else "night", "since": tr["since"]}

        _condition(iid, sn, "out_of_range", item, True, now, make)


def check(now: Optional[float] = None):
    now = now or time.time()
    stats["checks"] += 1
    for iid, sn in _cubes():
        try:
            offline = _check_offline(iid, sn, now)
            _check_auto(iid, sn, now)
            if not offline:
                _check_range(iid, sn, now)
        except Exception as e:   # noqa: BLE001
            stats["last_error"] = "%s: %s" % (sn, str(e)[:200])
            _log("[alerts] %s 판단 오류: %s" % (sn, str(e)[:160]))


# ──────────────────────────────────────────────── 플러그 에이전트 경보

PLUG_KIND = {"data_suspect": ("sensor_check", "wiring", "danger"),
             "plant_stress_severe": ("plant_state", "stress", "warning")}


def _plug_text(sn: str, reason: str, action: Optional[dict], auto_on: bool) -> tuple:
    if reason == "data_suspect":
        msg = "센서 값이 이상합니다. 센서와 배선을 확인해 주세요."
        done = (action or {}).get("auto_off")
        if done == "ok":
            msg += (" 자동 제어가 큐브 전원을 껐습니다." if auto_on else " 이상이 있어 큐브 전원을 자동으로 껐습니다.")
            msg += " 확인한 뒤 전원을 다시 켜 주세요."
        elif done == "fail":
            msg += " 큐브 전원을 자동으로 끄지 못했습니다."
        return "%s 센서·배선 점검 필요" % sn, msg
    return "%s 식물 상태 점검 필요" % sn, "식물이 스트레스를 받는 것 같습니다. 큐브 안을 확인해 주세요."


def feed_plug(items: List[dict], now: Optional[float] = None):
    """플러그 에이전트 /alerts 의 alerts 목록(최신 먼저)을 반영한다."""
    global _plug_polled
    now = now or time.time()
    first = not _plug_polled
    _plug_polled = True
    for a in reversed(items or []):
        sn, reason, t = a.get("cube"), a.get("reason"), a.get("t")
        if not sn or reason not in PLUG_KIND or not isinstance(t, (int, float)):
            continue
        pk = (sn, reason, t)
        kind, key, severity = PLUG_KIND[reason]
        action = a.get("action")
        if pk in _plug_seen:
            aid = _plug_rows.get(pk)
            row = _items.get(aid) if aid else None
            if row is not None and action and (row.get("detail") or {}).get("action") != action:
                auto_on = (row.get("detail") or {}).get("auto_mode", False)
                _title, msg = _plug_text(sn, reason, action, auto_on)
                with _lock:
                    row["message"] = msg
                    row["detail"] = dict(row.get("detail") or {}, action=action)
                _patch(aid, {"message": msg, "detail": row["detail"]})
            continue
        _plug_seen.add(pk)
        if first and t < now - PLUG_BACKFILL_S:
            continue                             # 재시작 전에 난 오래된 경보(지운 것일 수 있음)
        iid = registry.instance_of(sn)
        if not iid:
            continue
        k = (sn, kind, key)
        if now - _last.get(k, float("-inf")) < REPEAT_S:
            continue
        auto_on = bool(_deps["auto_mode"](sn)) if "auto_mode" in _deps else False
        title, msg = _plug_text(sn, reason, action, auto_on)
        detail = {"source": "plug-agent", "reason": reason, "plug_t": t, "confidence": a.get("confidence"),
                  "revision": a.get("revision"), "action": action, "auto_mode": auto_on, "no_end": True}
        row = _create(iid, sn, kind, key, severity, title, msg, detail, now, opens=False)
        _plug_rows[pk] = row["id"]


async def poll_plug():
    if not PLUG_URL:
        return
    try:
        import httpx
        async with httpx.AsyncClient(timeout=5.0) as c:
            r = await c.get(PLUG_URL + "/alerts", headers={"X-Agent-Key": PLUG_KEY})
        if r.status_code != 200:
            raise RuntimeError("HTTP %d" % r.status_code)
        feed_plug(r.json().get("alerts") or [])
        stats["plug"] = "ok"
        stats["plug_error"] = None
    except Exception as e:   # noqa: BLE001
        if stats["plug_error"] is None:
            _log("[alerts] 플러그 에이전트 경보를 읽지 못함: %s" % str(e)[:160])
        stats["plug"] = "error"
        stats["plug_error"] = str(e)[:200]


async def run():
    global _started
    _started = time.time()                       # 통신 끊김 판단은 이 시각부터 OFFLINE_S 뒤에
    _log("[alerts] 알림 판단 시작: %.0f초마다, 끊김 %.0f초, 범위 이탈 %.0f초, 반복 제한 %.0f초, 플러그 경보 %s" % (
        CHECK_S, OFFLINE_S, RANGE_S, REPEAT_S, PLUG_URL or "끔"))
    try:
        while True:
            await asyncio.sleep(CHECK_S)
            check()
            await poll_plug()
    except asyncio.CancelledError:
        return


# ──────────────────────────────────────────────── 화면 창구

def _public(row: dict) -> dict:
    out = {k: row.get(k) for k in PUBLIC}
    out["has_end"] = not (row.get("detail") or {}).get("no_end")   # False = 끝난 시각을 알 수 없는 알림(화면 "—")
    return out


def listing(iid: str, limit: int = 200) -> dict:
    limit = max(1, min(int(limit), LIST_MAX))
    with _lock:
        rows = sorted((r for r in _items.values() if r["instance_id"] == iid),
                      key=lambda r: (r["started_at"], r["id"]), reverse=True)
        unacked = sum(1 for r in rows if r["ack_at"] is None)
    return {"items": [_public(r) for r in rows[:limit]], "total": len(rows), "unacked": unacked,
            "stored": _use_table()}


def ack(iid: str, aid: str, who: str, now: Optional[float] = None) -> Optional[dict]:
    now = now or time.time()
    with _lock:
        row = _items.get(aid)
        if row is None or row["instance_id"] != iid:
            return None
        if row["ack_at"] is None:
            row["ack_at"] = int(now)
            row["ack_by"] = (who or "")[:120] or None
            fields = {"ack_at": row["ack_at"], "ack_by": row["ack_by"]}
        else:
            fields = None
    if fields:
        _patch(aid, fields)
    return _public(row)


def clear(iid: str) -> int:
    with _lock:
        ids = [aid for aid, r in _items.items() if r["instance_id"] == iid]
        for aid in ids:
            _items.pop(aid, None)
    _persist("clear " + iid, lambda: supa.request("DELETE", TABLE, params={"instance_id": "eq." + iid},
                                                  prefer="return=minimal"))
    _log("[alerts] %s 알림 %d건 비움" % (iid, len(ids)))
    return len(ids)


def status() -> dict:
    with _lock:
        n, opened = len(_items), len(_open)
    return dict(stats, items=n, open=opened, check_s=CHECK_S, offline_s=OFFLINE_S, range_s=RANGE_S, repeat_s=REPEAT_S)
