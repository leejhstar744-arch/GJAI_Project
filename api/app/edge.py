# -*- coding: utf-8 -*-
"""
젯슨 엣지 서버 연동 (2026-12-02, api 0.9.16)

사용자 결정(2026-12-02):
  · 젯슨을 엣지 서버로 — 평소에는 추론 머신, "엣지 서버 모드"를 켜면 현장 와이파이가 끊겨도 젯슨이 같은 이름·비밀번호로
    AP 를 열어 장치를 받는다. 유선 인터넷까지 끊기면 젯슨이 화면·제어를 이어받는다.
  · 현장 와이파이 이름·비밀번호는 설정 보드가 장치에 나눠 줄 때 서버가 젯슨에 넘긴다 → POST /dev/provision/register 의
    wifi_ssid·wifi_pass 를 젯슨 에이전트 POST /wifi 로 보낸다. 젯슨에 못 닿으면 PENDING_FILE 에 두고 RETRY_S 마다 다시.
  · 켜기·끄기 = 젯슨 명령(edge-mode)과 대시보드 버튼 → GET /i/{iid}/edge · POST /i/{iid}/edge/mode 가 에이전트에 묻는다.

환경변수
  EDGE_AGENT_URL  예: http://100.96.221.46:8010 (젯슨 테일스케일). 비우면 이 기능 끔
  EDGE_AGENT_KEY  젯슨 /data/edge/agent.env 의 EDGE_AGENT_KEY 와 같은 값
  EDGE_PENDING_FILE  못 보낸 와이파이 값을 둘 곳(기본 /data/reports/.edge-wifi-pending.json, 권한 600)
와이파이 비밀번호는 로그·감사 기록에 남기지 않는다.
"""
import asyncio
import json
import os
import time
from typing import Optional

URL = os.environ.get("EDGE_AGENT_URL", "").strip().rstrip("/")
KEY = os.environ.get("EDGE_AGENT_KEY", "").strip()
PENDING_FILE = os.environ.get("EDGE_PENDING_FILE", "/data/reports/.edge-wifi-pending.json")
ENABLED = bool(URL and KEY)
TIMEOUT_S = 10.0
RETRY_S = 60.0

stats = {"enabled": ENABLED, "wifi_sent": 0, "wifi_pending": False, "last_error": None, "last_error_at": None}
_log = print
_task: Optional[asyncio.Task] = None


def set_logger(fn):
    global _log
    _log = fn


class EdgeError(RuntimeError):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


async def _call(method: str, path: str, body: Optional[dict] = None, timeout: float = TIMEOUT_S) -> dict:
    if not ENABLED:
        raise EdgeError(503, "젯슨 엣지 서버가 설정되지 않았습니다(EDGE_AGENT_URL·EDGE_AGENT_KEY)")
    import httpx
    try:
        async with httpx.AsyncClient(timeout=timeout) as c:
            r = await c.request(method, URL + path, json=body, headers={"X-Edge-Key": KEY})
    except Exception as e:   # noqa: BLE001 — 연결 실패·시간 초과
        stats["last_error"], stats["last_error_at"] = "젯슨에 닿지 않음: %s" % str(e)[:120], time.time()
        raise EdgeError(502, "젯슨에 닿지 않습니다") from e
    try:
        data = r.json()
    except ValueError:
        data = {}
    if r.status_code >= 300:
        raise EdgeError(502, "젯슨 응답 %d: %s" % (r.status_code, str(data.get("detail") or "")[:160]))
    return data


async def status() -> dict:
    return await _call("GET", "/status")


async def set_mode(on: bool, by: str) -> dict:
    return await _call("POST", "/mode", {"on": bool(on), "by": by})


def _save_pending(rec: Optional[dict]):
    try:
        if rec is None:
            if os.path.exists(PENDING_FILE):
                os.remove(PENDING_FILE)
        else:
            os.makedirs(os.path.dirname(PENDING_FILE), exist_ok=True)
            fd = os.open(PENDING_FILE + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(rec, f, ensure_ascii=False)
            os.replace(PENDING_FILE + ".tmp", PENDING_FILE)
    except OSError as e:
        _log("[edge] 와이파이 값 임시 저장 실패: %s" % e)
    stats["wifi_pending"] = rec is not None


def _load_pending() -> Optional[dict]:
    try:
        with open(PENDING_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


async def _send_wifi(rec: dict) -> bool:
    try:
        await _call("POST", "/wifi", {"ssid": rec["ssid"], "psk": rec.get("psk") or "", "cube": rec.get("cube")})
    except EdgeError as e:
        _log("[edge] 현장 와이파이 값을 젯슨에 못 넘김(다시 시도): %s" % e.detail)
        return False
    stats["wifi_sent"] += 1
    _log("[edge] 현장 와이파이 값 '%s' (큐브 %s) 젯슨에 넘김" % (rec["ssid"], rec.get("cube") or "-"))
    return True


def forward_wifi(ssid: str, psk: str, cube: str):
    """설정 보드 등록 직후 부른다(기다리지 않음). 실패하면 파일에 두고 다시 시도."""
    if not ENABLED or not ssid:
        return
    rec = {"ssid": ssid, "psk": psk or "", "cube": cube, "at": time.time()}
    _save_pending(rec)

    async def go():
        if await _send_wifi(rec) and _load_pending() == rec:
            _save_pending(None)

    try:
        asyncio.get_running_loop().create_task(go())
    except RuntimeError:
        pass


async def _retry_loop():
    while True:
        await asyncio.sleep(RETRY_S)
        rec = _load_pending()
        if rec and await _send_wifi(rec) and _load_pending() == rec:
            _save_pending(None)


def start(log=None):
    global _task
    if log:
        set_logger(log)
    stats["wifi_pending"] = _load_pending() is not None
    if ENABLED:
        _task = asyncio.get_running_loop().create_task(_retry_loop())


def stop():
    if _task is not None:
        _task.cancel()


def public() -> dict:
    return {"enabled": ENABLED, "wifi_pending": stats["wifi_pending"]}
