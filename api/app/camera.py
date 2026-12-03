# -*- coding: utf-8 -*-
"""
카메라 — 스냅샷 저장·조회, 즉시 촬영 대기, 스트리밍 프레임 중계, 12시간 주기 촬영 스케줄 (2026-09-29 오후, 사용자 결정).

  · 카메라 보드는 센서·설비 제어 보드와 별개(계획서 09-28). 한 큐브에 여러 대.
  · 카메라 SN = <큐브 SN>-C<번호> (예: CUBE001-C1). SN 만으로 큐브를 알 수 있어 연결표가 따로 없다.
    카메라 목록은 registry(Supabase cameras 표). 처음 접속(hello/업로드)하면 자동 등록, 화면에서 "카메라 추가"도 가능.
  · 장치 인증 = 인스턴스 브로커 계정(HTTP Basic, main.device_auth). 카메라는 자기 인스턴스의 큐브에만 붙는다.
  · 저장: SNAPSHOT_DIR/<iid>/<cube>/<cam>/<YYYY-MM-DD>/<HHMMSS>_<trigger>.jpg + 같은 이름 .json
    (촬영 시각·트리거·크기·카메라 status·촬영 순간 큐브 텔레메트리 = 모델 학습용 메타). 보관은 무기한(결정 대기 C3).
  · 즉시 촬영: api 가 카메라 notify/config 로 {"snap":1,"req":"<id>"} 를 보내고 업로드 도착을 SNAPSHOT_TIMEOUT 초 기다린다.
  · 주기 촬영: 서버가 SNAPSHOT_TIMES(KST, 기본 "09:00,21:00" — 실제 시각은 결정 대기 C1)마다 모든 카메라에 snap.
  · 스트리밍: 시작 명령 {"stream":1} → 카메라가 프레임마다 POST → 최신 프레임만 메모리 → 시청 라우트가 MJPEG.
    시청자 0 이 STREAM_IDLE_SECONDS(15) 지속되거나 STREAM_MAX_SECONDS(기본 300, 결정 대기 C4) 지나면 {"stream":0}.
    프레임은 저장하지 않는다.
"""
import asyncio
import json
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

SNAPSHOT_DIR = os.environ.get("SNAPSHOT_DIR", "/data/snapshots")
SNAPSHOT_TIMEOUT_S = float(os.environ.get("SNAPSHOT_TIMEOUT", "60"))   # 2026-10-12 사용자 결정: 25 → 60(안정성 우선). 펌웨어 SNAP_REQ_WAIT_MS 와 같아야 함
SNAPSHOT_TIMES = [t.strip() for t in os.environ.get("SNAPSHOT_TIMES", "09:00,21:00").split(",") if t.strip()]
# 2026-11-12 사용자 지시: 동시 촬영(snapshot-pair)도 주기 촬영과 같은 방식으로 예약. 비우면 꺼짐
PAIR_SNAPSHOT_TIMES = [t.strip() for t in os.environ.get("PAIR_SNAPSHOT_TIMES", "").split(",") if t.strip()]
PAIR_SNAPSHOT_CAMS_RAW = os.environ.get("PAIR_SNAPSHOT_CAMS", "").strip()   # "CUBE001-C1,CUBE001-C2"
SNAPSHOT_MAX_BYTES = int(os.environ.get("SNAPSHOT_MAX_BYTES", str(6 * 1024 * 1024)))
FRAME_MAX_BYTES = int(os.environ.get("FRAME_MAX_BYTES", str(1024 * 1024)))
STREAM_MAX_S = int(os.environ.get("STREAM_MAX_SECONDS", "300"))
STREAM_IDLE_S = int(os.environ.get("STREAM_IDLE_SECONDS", "15"))
KST = timezone(timedelta(hours=9))

CAM_RE = re.compile(r"^(CUBE\d{3})-C(\d{1,2})$")     # 카메라 SN → (큐브 SN, 번호)
# 2026-10-02: 카메라 status 중 InfluxDB 에 카메라별(cube=<카메라 SN>, kind=status)로 남길 값 (사용자 지시)
HISTORY_FIELDS = ("chip_temp", "rssi_dbm")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TRIGGERS = ("periodic", "request", "device", "pair")   # pair: 동시 촬영(2026-11-11)
# 파일명 = HHMMSS_<트리거>[-n].jpg|json — 트리거를 추가하면 여기와 file_path() 검사에 자동 반영된다(2026-11-11: pair 가 하드코딩 검사에 걸려 404 났던 사고)
_TRIG_ALT = "|".join(TRIGGERS)
FILE_RE = re.compile(r"^\d{6}_(%s)\.(jpg|json)$" % _TRIG_ALT)
NAME_RE = re.compile(r"^\d{6}_(%s)(-\d+)?\.(jpg|json)$" % _TRIG_ALT)

_log = print
_state: Dict[str, dict] = {}          # cam sn -> {"seen", "status", "last_file", "last_taken", "stream": {...}}
_pending: Dict[str, asyncio.Future] = {}   # req id -> Future(파일 정보)
_frames: Dict[str, dict] = {}          # cam sn -> {"data": bytes, "t": float, "seq": int, "cond": asyncio.Condition}
_viewers: Dict[str, int] = {}
stats = {"snapshots": 0, "frames": 0, "bytes": 0, "frame_bytes": 0, "last_error": None, "scheduled": 0}   # bytes=스냅샷, frame_bytes=스트리밍(2026-10-23)


def set_logger(fn):
    global _log
    _log = fn


def cube_of(cam_sn: str) -> Optional[str]:
    m = CAM_RE.match(cam_sn)
    return m.group(1) if m else None


def cam_number(cam_sn: str) -> Optional[int]:
    m = CAM_RE.match(cam_sn)
    return int(m.group(2)) if m else None


def _cam(sn: str) -> dict:
    return _state.setdefault(sn, {"seen": None, "status": None, "last_file": None, "last_taken": None,
                                  "stream": {"on": False, "since": None, "until": None, "frames": 0, "bytes": 0, "last_frame": None}})


def touch(sn: str, status: Optional[dict] = None):
    c = _cam(sn)
    c["seen"] = time.time()
    if status is not None:
        c["status"] = status


def history_values(status) -> dict:
    """카메라 status 에서 InfluxDB 에 기록할 값만 고른다."""
    if not isinstance(status, dict):
        return {}
    return {k: status[k] for k in HISTORY_FIELDS if k in status}


# 즉시 촬영 배율(2026-10-08, 펌웨어 cube-cam-0.6-zoom): 화면 값(배) → 카메라에 보내는 %(정수). 그 촬영 한 번에만 적용.
ZOOM_PCTS = {1.0: 100, 1.5: 150, 2.0: 200, 3.0: 300}


def zoom_pct(zoom) -> Optional[int]:
    """1·1.5·2·3 만 허용. 아니면 None."""
    try:
        return ZOOM_PCTS.get(float(zoom))
    except (TypeError, ValueError):
        return None


# 촬영 플래시(2026-12-02 사용자 지시, 펌웨어 cube-cam-0.7.1-captime-prov4): 큐브 LED(led1, led2 는 없다고 봄)가 꺼져 있거나
# FLASH_LED_MAX % 이하이고 조도(lux)가 FLASH_LUX_MAX 이하일 때만 촬영 명령에 flash=1. 값이 없거나 FLASH_STALE_S 넘게 오래되면 끔.
FLASH_LED_MAX = 20
FLASH_LUX_MAX = 300.0
FLASH_STALE_S = 30.0          # 자동 제어(autoctl.STALE_S)와 같은 기준
# 여러 카메라가 함께 찍을 때(동시 촬영·주기 촬영) 플래시가 겹치도록 같은 촬영 시각 at(epoch ms)을 보낸다: 지금 + SYNC_DELAY_MS.
# 카메라는 at 에 플래시를 켜고 최소 1.5초 유지(펌웨어 FLASH_HOLD_MS). 사용자 결정 2026-12-02: 3초 뒤·유지 1.5초
SYNC_DELAY_MS = 3000


def flash_needed(values: Optional[dict], values_at: Optional[float], now: Optional[float] = None) -> bool:
    """큐브 최신 텔레메트리로 플래시가 필요한지. 판단할 값이 없으면 False."""
    if not values or not values_at:
        return False
    if (now if now is not None else time.time()) - values_at > FLASH_STALE_S:
        return False
    led, lux = values.get("led1"), values.get("lux")
    if isinstance(led, bool) or isinstance(lux, bool) or not isinstance(led, (int, float)) or not isinstance(lux, (int, float)):
        return False
    return led <= FLASH_LED_MAX and lux <= FLASH_LUX_MAX


def sync_at_ms(now: Optional[float] = None) -> int:
    """함께 찍는 카메라들에 보낼 공통 촬영 시각(epoch ms)."""
    return int((now if now is not None else time.time()) * 1000) + SYNC_DELAY_MS


def info(sn: str) -> dict:
    c = _cam(sn)
    return {"sn": sn, "cube": cube_of(sn), "number": cam_number(sn), "seen": c["seen"], "status": c["status"],
            "last_file": c["last_file"], "last_taken": c["last_taken"],
            "stream": dict(c["stream"], viewers=_viewers.get(sn, 0))}


# ──────────────────────────────────────────────── 스냅샷 저장·조회

def _dir(iid: str, cube: str, cam: str, day: Optional[str] = None) -> str:
    p = os.path.join(SNAPSHOT_DIR, iid, cube, cam)
    return os.path.join(p, day) if day else p


def store(iid: str, cam: str, data: bytes, trigger: str, meta: dict) -> dict:
    """JPEG 와 사이드카 json 을 저장하고 파일 정보를 돌려준다. 같은 초에 두 장이면 뒤에 -2, -3 …"""
    cube = cube_of(cam)
    if not cube:
        raise ValueError("bad camera sn")
    if trigger not in TRIGGERS:
        trigger = "device"
    now = datetime.now(KST)
    day = now.strftime("%Y-%m-%d")
    d = _dir(iid, cube, cam, day)
    os.makedirs(d, exist_ok=True)
    base = now.strftime("%H%M%S") + "_" + trigger
    name = base + ".jpg"
    n = 1
    while os.path.exists(os.path.join(d, name)):
        n += 1
        name = "%s-%d.jpg" % (base, n)
    path = os.path.join(d, name)
    with open(path, "wb") as f:
        f.write(data)
    side = dict(meta)
    side.update({"instance_id": iid, "cube": cube, "camera": cam, "camera_number": cam_number(cam),
                 "taken_at": now.isoformat(), "trigger": trigger, "bytes": len(data), "file": name, "date": day})
    with open(path[:-4] + ".json", "w", encoding="utf-8") as f:
        json.dump(side, f, ensure_ascii=False, indent=1)
    c = _cam(cam)
    c["seen"] = time.time()
    c["last_file"] = "%s/%s" % (day, name)
    c["last_taken"] = now.isoformat()
    stats["snapshots"] += 1
    stats["bytes"] += len(data)
    return {"camera": cam, "cube": cube, "date": day, "file": name, "path": c["last_file"],
            "taken_at": side["taken_at"], "trigger": trigger, "bytes": len(data), "zoom_pct": side.get("zoom_pct"),
            # 펌웨어 0.7.1-captime 부터: 카메라가 보낸 촬영 시각(NTP epoch ms)·명령→촬영 ms·촬영 소요 ms (2026-11-11)
            "cap_at": side.get("cap_at"), "cmd_ms": side.get("cmd_ms"), "cap_ms": side.get("cap_ms"),
            # 펌웨어 prov4 부터: 플래시를 켠 시각·끈 시각(NTP epoch ms). 플래시를 안 쓰면 없음 (2026-12-02)
            "flash_on_at": side.get("flash_on_at"), "flash_off_at": side.get("flash_off_at")}


def flash_overlap_ms(a: dict, b: dict) -> Optional[int]:
    """두 사진의 플래시 켜짐 구간이 겹친 시간(ms). 한쪽이라도 플래시 기록이 없으면 None, 겹치지 않으면 0."""
    try:
        lo = max(a["flash_on_at"], b["flash_on_at"])
        hi = min(a["flash_off_at"], b["flash_off_at"])
    except (KeyError, TypeError):
        return None
    if None in (lo, hi):
        return None
    return max(0, int(hi - lo))


def list_snapshots(iid: str, cube: str, cam: Optional[str] = None, limit: int = 50, date: Optional[str] = None) -> List[dict]:
    """최신순. cam 이 없으면 큐브의 모든 카메라."""
    out = []
    root = os.path.join(SNAPSHOT_DIR, iid, cube)
    if not os.path.isdir(root):
        return out
    cams = [cam] if cam else sorted(os.listdir(root))
    for c in cams:
        cdir = os.path.join(root, c)
        if not os.path.isdir(cdir):
            continue
        days = [date] if date else sorted(os.listdir(cdir), reverse=True)
        for day in days:
            ddir = os.path.join(cdir, day)
            if not DATE_RE.match(day) or not os.path.isdir(ddir):
                continue
            for name in sorted(os.listdir(ddir), reverse=True):
                if not name.endswith(".jpg"):
                    continue
                st = os.stat(os.path.join(ddir, name))
                taken = None
                zoom = None
                cap_at = None
                jp = os.path.join(ddir, name[:-4] + ".json")
                if os.path.exists(jp):
                    try:
                        with open(jp, encoding="utf-8") as f:
                            side = json.load(f)
                        taken = side.get("taken_at")
                        zoom = side.get("zoom_pct")
                        cap_at = side.get("cap_at")
                    except Exception:   # noqa: BLE001
                        taken = None
                out.append({"camera": c, "cube": cube, "date": day, "file": name, "path": "%s/%s" % (day, name),
                            "bytes": st.st_size, "taken_at": taken, "zoom_pct": zoom, "cap_at": cap_at,
                            "trigger": name.split("_", 1)[1].split(".")[0].split("-")[0] if "_" in name else None})
    out.sort(key=lambda r: (r["date"], r["file"]), reverse=True)
    return out[:limit]


def file_path(iid: str, cube: str, cam: str, day: str, name: str) -> Optional[str]:
    """경로 조작 방지: 조각 하나하나 모양을 검사한다."""
    if not (CAM_RE.match(cam) and cube_of(cam) == cube and DATE_RE.match(day)):
        return None
    if not NAME_RE.match(name):
        return None
    p = os.path.join(_dir(iid, cube, cam, day), name)
    return p if os.path.isfile(p) else None


# ──────────────────────────────────────────────── 즉시 촬영 대기

def new_request_id() -> str:
    return secrets.token_hex(6)


def wait_for(req: str, loop: asyncio.AbstractEventLoop) -> asyncio.Future:
    fut = loop.create_future()
    _pending[req] = fut
    return fut


def resolve(req: Optional[str], result: dict) -> bool:
    if not req:
        return False
    fut = _pending.pop(req, None)
    if fut is None or fut.done():
        return False
    fut.set_result(result)
    return True


def drop(req: str):
    _pending.pop(req, None)


# ──────────────────────────────────────────────── 스트리밍 프레임 중계

def _hub(sn: str) -> dict:
    h = _frames.get(sn)
    if h is None:
        h = {"data": None, "t": None, "seq": 0, "cond": asyncio.Condition()}
        _frames[sn] = h
    return h


async def push_frame(sn: str, data: bytes):
    h = _hub(sn)
    async with h["cond"]:
        h["data"] = data
        h["t"] = time.time()
        h["seq"] += 1
        h["cond"].notify_all()
    c = _cam(sn)
    c["seen"] = h["t"]
    c["stream"]["frames"] += 1
    c["stream"]["bytes"] = c["stream"].get("bytes", 0) + len(data)   # 세션 누적 용량(2026-10-23). nginx 로그 대신 여기서 센다
    c["stream"]["last_frame"] = h["t"]
    stats["frames"] += 1
    stats["frame_bytes"] += len(data)


async def next_frame(sn: str, after_seq: int, timeout: float = 10.0):
    """after_seq 보다 새 프레임을 기다린다. 없으면 None (keepalive 용)."""
    h = _hub(sn)
    async with h["cond"]:
        if h["seq"] > after_seq and h["data"] is not None:
            return h["seq"], h["data"]
        try:
            await asyncio.wait_for(h["cond"].wait_for(lambda: h["seq"] > after_seq), timeout)
        except asyncio.TimeoutError:
            return None
        return h["seq"], h["data"]


def viewer_enter(sn: str) -> int:
    _viewers[sn] = _viewers.get(sn, 0) + 1
    return _viewers[sn]


def viewer_leave(sn: str) -> int:
    _viewers[sn] = max(0, _viewers.get(sn, 0) - 1)
    return _viewers[sn]


def stream_mark(sn: str, on: bool):
    s = _cam(sn)["stream"]
    now = time.time()
    if on:
        s.update({"on": True, "since": now, "until": now + STREAM_MAX_S, "frames": 0, "bytes": 0})
    else:
        s.update({"on": False, "until": None})


def stream_should_stop(sn: str) -> Optional[str]:
    """켜져 있는데 끌 이유가 있으면 그 이유. 없으면 None."""
    s = _cam(sn)["stream"]
    if not s["on"]:
        return None
    now = time.time()
    if s["until"] and now >= s["until"]:
        return "max_time"
    if _viewers.get(sn, 0) == 0 and s["since"] and now - s["since"] > STREAM_IDLE_S:
        last = s.get("_viewer_left_at") or s["since"]
        if now - last > STREAM_IDLE_S:
            return "no_viewers"
    return None


def note_viewer_left(sn: str):
    _cam(sn)["stream"]["_viewer_left_at"] = time.time()


# ──────────────────────────────────────────────── 주기 촬영 스케줄

def due_now(now: Optional[datetime] = None, last_fired: Optional[str] = None,
            times: Optional[List[str]] = None) -> Optional[str]:
    """이번 분이 times(기본 SNAPSHOT_TIMES) 중 하나면 그 시각 키('2026-09-29 09:00'), 이미 쐈으면 None."""
    now = now or datetime.now(KST)
    hm = now.strftime("%H:%M")
    if hm not in (SNAPSHOT_TIMES if times is None else times):
        return None
    key = now.strftime("%Y-%m-%d ") + hm
    return None if key == last_fired else key


def parse_pair_cams(raw: str):
    """PAIR_SNAPSHOT_CAMS → (cam_a, cam_b, None) 또는 (None, None, 오류 문구). 빈 값이면 (None, None, None)."""
    if not raw:
        return None, None, None
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    if len(parts) != 2:
        return None, None, "카메라 두 대를 쉼표로 지정해야 함: %r" % raw
    a, b = parts
    ma, mb = CAM_RE.match(a), CAM_RE.match(b)
    if not ma or not mb:
        return None, None, "카메라 SN 형식이 아님: %r" % raw
    if a == b:
        return None, None, "같은 카메라를 두 번 지정함: %r" % raw
    if ma.group(1) != mb.group(1):
        return None, None, "두 카메라의 큐브가 다름: %r" % raw
    return a, b, None


PAIR_CAM_A, PAIR_CAM_B, PAIR_CAMS_ERROR = parse_pair_cams(PAIR_SNAPSHOT_CAMS_RAW)
stats.update(pair_scheduled=0, pair_ok=0, pair_fail=0, pair_last=None)


def status():
    return dict(stats, cameras=len(_state), streaming=[sn for sn, c in _state.items() if c["stream"]["on"]],
                snapshot_dir=SNAPSHOT_DIR, times=SNAPSHOT_TIMES, timeout_s=SNAPSHOT_TIMEOUT_S,
                stream_max_s=STREAM_MAX_S, pending=len(_pending),
                pair_times=PAIR_SNAPSHOT_TIMES, pair_cams=[c for c in (PAIR_CAM_A, PAIR_CAM_B) if c],
                pair_cams_error=PAIR_CAMS_ERROR)
