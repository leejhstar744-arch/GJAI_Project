# -*- coding: utf-8 -*-
"""
설정 보드 장치 등록 — 일회용 등록 코드 (2026-11-18, api 0.9.7).
계획서: edgeserver-JS/2026-11-16_설정보드장치등록_계획서_랩탑ClaudeCode.md (§2·§6·§7·§8·§9)

  · 소유자가 큐브 시리얼로 코드를 발급한다(24시간 유효). 같은 큐브에 새 코드를 발급하면 앞 코드는 'replaced'.
  · 설정 보드(<큐브>-AP)가 코드로 POST /dev/provision/register 하면(check → mark_registered) 'registered' — api 는 인스턴스 ID·브로커
    비밀번호를 돌려주고, 설정 보드는 같은 큐브 보드들에 그 값을 나눠 준다.
  · 기본 구성(큐브 제어기 + 카메라 2, §7 5-5)이 모두 등록 뒤에 붙으면 'done' → 설정 보드에
    device/<앱>/<설정 보드>/notify/ap_stop 발행(놓칠 수 있어 2분 동안 10초마다 다시 보낸다. 설정 보드는
    등록 대기 중에만 받아들인다). 등록 뒤 TIMEOUT_S(기본 600초 = 10분, §7 5-6) 안에 다 붙지 않으면 'failed'.
  · 저장: 메모리가 기준이고 Supabase 표 provision_codes(SQL v7)에 같이 쓴다(재시작 뒤 이어받기용).
    표가 없거나 쓰기에 실패해도 메모리로 동작한다(로그만).

환경변수
  PROVISION_CODE_TTL_SECONDS  86400   코드 유효 시간(§7 5-8: 24시간)
  PROVISION_TIMEOUT_SECONDS   600     등록 뒤 완료 제한 시간
  PROVISION_AP_ADDR           192.168.4.1   QR 링크에 넣는 설정 보드 AP 주소
"""
import asyncio
import os
import re
import secrets
import time
from typing import Callable, Dict, List, Optional

from . import registry

CODE_TTL_S = int(os.environ.get("PROVISION_CODE_TTL_SECONDS", "86400") or "86400")
TIMEOUT_S = int(os.environ.get("PROVISION_TIMEOUT_SECONDS", "600") or "600")
AP_ADDR = os.environ.get("PROVISION_AP_ADDR", "192.168.4.1").strip() or "192.168.4.1"
CODE_CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # 헷갈리는 0·O·1·I 제외(32자)
SETUP_SN_RE = re.compile(r"^(CUBE\d{3})-AP$")
TICK_S = 3
AP_REPEAT_S = 120   # 완료 뒤 AP 정지 명령을 다시 보내는 기간
AP_EVERY_S = 10
TABLE = "/rest/v1/provision_codes"

_codes: Dict[str, dict] = {}          # code -> 기록
_last_ap: Dict[str, float] = {}       # code -> 마지막 AP 정지 발행 시각
stats = {"issued": 0, "registered": 0, "done": 0, "failed": 0, "table": None, "last_error": None}
_log = print
_seen_of: Callable[[str], Optional[float]] = lambda sn: None
_publish: Callable[[str, str], bool] = lambda sn, cmd: False


class ProvisionError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def set_logger(fn):
    global _log
    _log = fn


def norm(code) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(code or "").upper())


def _new_code() -> str:
    while True:
        raw = "".join(secrets.choice(CODE_CHARS) for _ in range(8))
        code = raw[:4] + "-" + raw[4:]
        if code not in _codes:
            return code


def expected(cube: str) -> List[str]:
    """기본 구성: 큐브 제어기 + 카메라 2 (§7 5-5)."""
    return [cube, cube + "-C1", cube + "-C2"]


def _status(rec: dict) -> str:
    if rec["status"] == "waiting" and time.time() > rec["expires_at"]:
        return "expired"
    return rec["status"]


def _connected_now(rec: dict) -> List[str]:
    since = rec.get("registered_at")
    if not since:
        return []
    out = []
    for sn in expected(rec["cube_sn"]):
        seen = _seen_of(sn)
        if seen is not None and seen >= since:
            out.append(sn)
    return out


def view(rec: dict) -> dict:
    st = _status(rec)
    connected = _connected_now(rec) if st == "registered" else list(rec.get("connected") or [])
    return {"code": rec["code"], "sn": rec["cube_sn"], "link": "http://%s/register?code=%s" % (AP_ADDR, rec["code"]),
            "issued_at": rec["issued_at"], "expires_at": rec["expires_at"], "status": st,
            "registered_at": rec.get("registered_at"), "done_at": rec.get("done_at"), "failed_at": rec.get("failed_at"),
            "setup_sn": rec.get("setup_sn"), "expected": expected(rec["cube_sn"]), "connected": connected,
            "timeout_s": TIMEOUT_S}


# ──────────────────────────────────────────────── Supabase (있으면)

def _db() -> bool:
    return registry.ENABLED and not registry.STATIC and stats["table"] is not False


async def _insert(rec: dict):
    if not _db():
        return
    try:
        r = await registry._http().post(registry.SUPABASE_URL + TABLE, json=rec,
                                        headers={"Prefer": "return=minimal", "Content-Type": "application/json"})
        registry._raise(r)
    except Exception as e:   # noqa: BLE001
        stats["last_error"] = str(e)[:200]
        _log("[provision] 코드 저장 실패(메모리로 계속): %s" % str(e)[:120])


async def _patch(code: str, fields: dict):
    if not _db():
        return
    try:
        r = await registry._http().patch(registry.SUPABASE_URL + TABLE, params={"code": "eq." + code}, json=fields,
                                         headers={"Prefer": "return=minimal", "Content-Type": "application/json"})
        registry._raise(r)
    except Exception as e:   # noqa: BLE001
        stats["last_error"] = str(e)[:200]
        _log("[provision] 코드 %s 갱신 실패(메모리로 계속): %s" % (code, str(e)[:120]))


async def load():
    """재시작 때 이틀 안의 코드를 이어받는다. 표가 없으면(SQL v7 전) 메모리로만 동작."""
    if not (registry.ENABLED and not registry.STATIC):
        stats["table"] = None
        return 0
    try:
        r = await registry._http().get(registry.SUPABASE_URL + TABLE,
                                       params={"select": "*", "expires_at": "gt.%d" % int(time.time() - CODE_TTL_S)})
        registry._raise(r)
        rows = r.json()
        for row in rows:
            if isinstance(row.get("code"), str):
                row["connected"] = list(row.get("connected") or [])
                _codes[row["code"]] = row
        stats["table"] = True
        return len(rows)
    except Exception as e:   # noqa: BLE001
        stats["table"] = False
        stats["last_error"] = str(e)[:200]
        _log("[provision] provision_codes 표를 읽지 못함(SQL v7 전?) — 메모리로만 동작: %s" % str(e)[:120])
        return 0


# ──────────────────────────────────────────────── 발급·목록·등록

async def issue(iid: str, cube: str) -> dict:
    now = int(time.time())
    for rec in _codes.values():
        if rec["cube_sn"] == cube and rec["status"] in ("waiting", "registered"):
            rec["status"] = "replaced"
            await _patch(rec["code"], {"status": "replaced"})
    rec = {"code": _new_code(), "instance_id": iid, "cube_sn": cube, "status": "waiting",
           "issued_at": now, "expires_at": now + CODE_TTL_S, "registered_at": None, "done_at": None,
           "failed_at": None, "setup_sn": None, "connected": []}
    _codes[rec["code"]] = rec
    stats["issued"] += 1
    await _insert(rec)
    _log("[provision] %s 등록 코드 발급 %s (인스턴스 %s)" % (cube, rec["code"], iid))
    return rec


def list_for(iid: str, limit: int = 20) -> List[dict]:
    rows = [r for r in _codes.values() if r["instance_id"] == iid]
    rows.sort(key=lambda r: r["issued_at"], reverse=True)
    return [view(r) for r in rows[:limit]]


def check(code: str, setup_sn: str) -> dict:
    """등록할 수 있는 코드인지 확인만 한다(기록은 안 바꾼다). 안 되면 ProvisionError."""
    key = norm(code)
    rec = next((r for r in _codes.values() if norm(r["code"]) == key), None)
    if rec is None:
        raise ProvisionError(404, "없는 등록 코드")
    st = _status(rec)
    why = {"expired": "유효 시간(24시간)이 지난 코드", "replaced": "새 코드가 발급되어 무효가 된 코드",
           "done": "이미 등록이 끝난 코드", "failed": "등록에 실패한 코드 — 새로 발급하세요", "registered": "이미 등록 중인 코드"}
    if st != "waiting":
        raise ProvisionError(409, why.get(st, st))
    m = SETUP_SN_RE.match(setup_sn)
    if not m:
        raise ProvisionError(422, "설정 보드 시리얼 형식이 아님(<큐브>-AP)")
    if m.group(1) != rec["cube_sn"]:
        raise ProvisionError(403, "이 코드는 %s 큐브용입니다(설정 보드 %s)" % (rec["cube_sn"], setup_sn))
    if registry.instance_of(rec["cube_sn"]) != rec["instance_id"]:
        raise ProvisionError(409, "이 큐브가 더 이상 이 인스턴스에 없습니다")
    return rec


async def mark_registered(rec: dict, setup_sn: str) -> dict:
    """check 를 통과하고 api 가 돌려줄 값을 준비한 뒤 부른다. 이때부터 제한 시간을 센다."""
    if rec["status"] != "waiting":
        raise ProvisionError(409, "이미 등록 중인 코드")
    rec["status"] = "registered"
    rec["registered_at"] = int(time.time())
    rec["setup_sn"] = setup_sn
    stats["registered"] += 1
    await _patch(rec["code"], {"status": "registered", "registered_at": rec["registered_at"], "setup_sn": setup_sn})
    _log("[provision] 설정 보드 %s 등록 (코드 %s, 인스턴스 %s)" % (setup_sn, rec["code"], rec["instance_id"]))
    return rec


async def forget_cube(cube: str):
    """큐브를 제거할 때: 그 큐브의 대기·진행 중 코드를 무효로."""
    for rec in _codes.values():
        if rec["cube_sn"] == cube and rec["status"] in ("waiting", "registered"):
            rec["status"] = "replaced"
            await _patch(rec["code"], {"status": "replaced"})


# ──────────────────────────────────────────────── 완료 감시

async def _tick():
    now = time.time()
    for rec in list(_codes.values()):
        if rec["status"] == "registered":
            connected = _connected_now(rec)
            if set(connected) >= set(expected(rec["cube_sn"])):
                rec["status"] = "done"
                rec["done_at"] = int(now)
                rec["connected"] = connected
                stats["done"] += 1
                _log("[provision] %s 기본 구성 모두 연결 → %s 에 AP 정지 명령" % (rec["cube_sn"], rec["setup_sn"]))
                await _patch(rec["code"], {"status": "done", "done_at": rec["done_at"], "connected": connected})
            elif now - rec["registered_at"] >= TIMEOUT_S:
                rec["status"] = "failed"
                rec["failed_at"] = int(now)
                rec["connected"] = connected
                stats["failed"] += 1
                _log("[provision] %s 등록 시간 초과(%d초) — 붙은 장치 %s" % (rec["cube_sn"], TIMEOUT_S, ",".join(connected) or "없음"))
                await _patch(rec["code"], {"status": "failed", "failed_at": rec["failed_at"], "connected": connected})
        if rec["status"] == "done" and rec.get("setup_sn") and now - (rec.get("done_at") or 0) < AP_REPEAT_S:
            if now - _last_ap.get(rec["code"], 0) >= AP_EVERY_S:
                if _publish(rec["setup_sn"], "ap_stop"):
                    _last_ap[rec["code"]] = now


async def run(seen_of: Callable[[str], Optional[float]], publish: Callable[[str, str], bool]):
    """main 의 lifespan 에서 태스크로 돈다. seen_of(sn) = 그 장치를 마지막으로 받은 시각, publish(sn, cmd) = 명령 발행."""
    global _seen_of, _publish
    _seen_of, _publish = seen_of, publish
    while True:
        try:
            await _tick()
        except Exception as e:   # noqa: BLE001
            stats["last_error"] = str(e)[:200]
            _log("[provision] 감시 오류: %s" % str(e)[:160])
        await asyncio.sleep(TICK_S)


def status() -> dict:
    d = dict(stats)
    d.update(timeout_s=TIMEOUT_S, code_ttl_s=CODE_TTL_S, codes=len(_codes),
             active=sum(1 for r in _codes.values() if _status(r) in ("waiting", "registered")))
    return d
