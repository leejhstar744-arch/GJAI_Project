# -*- coding: utf-8 -*-
"""
잎 판정·높이 결과 — Supabase 표 leaf_results·height_results (2026-11-27, SQL v8, 사용자 결정).

  · 서버 도구(tools/leafdx_request.py·cube_analyze.py)가 젯슨에서 받은 결과를 api 로 보내고, api 가 서비스 키로 쓴다
    (Supabase 쓰기는 api 만 — 사용자 판정 11-27). 도구 인증은 카메라 업로드와 같은 인스턴스 장치 계정(HTTP Basic).
  · 잎 판정의 잎별 목록은 leaves 한 칸(JSON)에 통째로. 높이의 깊이 배열(.npy 를 gzip 한 그대로)은 depth_npy_gz(bytea).
    시각화 이미지(_vis.jpg·_align.png·_depth.png)는 지금처럼 서버 파일(/data/leafdx).
  · 사진 경로 = /data/snapshots 기준 상대 경로 <iid>/<큐브>/<카메라>/<YYYY-MM-DD>/<HHMMSS>_<트리거>[-n].jpg.
    사진 시각 = 날짜 폴더 + 파일 이름 앞 6자리(한국 시간, camera.store 와 같은 규칙).
  · 리포트 재료(report.build_input)는 load_images() 로 기간 안의 결과를 읽는다.
  · 다른 값에서 나오는 칸은 저장하지 않는다(2026-11-28 사용자 판정 "모두 빼기", SQL v9):
    촬영 계기·원본 경로 = 사진 경로에 들어 있음, 꼭대기·중앙 높이 = 높이 상세(height) 안의 값.
"""
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Dict, Iterable, List, Optional

from . import supa

KST = timezone(timedelta(hours=9))
ENABLED = supa.ENABLED and os.environ.get("LEAFDX_STORE", "supabase").strip().lower() != "file"
SNAP_PREFIX = os.environ.get("SNAPSHOT_DIR", "/data/snapshots").rstrip("/") + "/"

PHOTO_RE = re.compile(r"^([a-z0-9][a-z0-9_-]{0,63})/(CUBE[0-9]{3})/(CUBE[0-9]{3}-C[0-9]{1,2})/"
                      r"(\d{4}-\d{2}-\d{2})/(\d{6})_([a-z]+)(?:-\d+)?\.jpg$")
PAIR_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,80}$")
CHUNK = 80
DEPTH_MAX_BYTES = int(os.environ.get("LEAFDX_DEPTH_MAX_BYTES", str(6 * 1024 * 1024)))

stats = {"enabled": ENABLED, "leaf": 0, "height": 0, "last_error": None}


def rel_photo(p: str) -> str:
    """절대 경로(/data/snapshots/…)도 받아 상대 경로로."""
    p = str(p or "").strip()
    if p.startswith(SNAP_PREFIX):
        p = p[len(SNAP_PREFIX):]
    elif p.startswith("/data/snapshots/"):
        p = p[len("/data/snapshots/"):]
    return p


def parse_photo(p: str) -> dict:
    rel = rel_photo(p)
    m = PHOTO_RE.match(rel)
    if not m:
        raise ValueError("사진 경로 형식이 아님: %s" % rel[:120])
    iid, cube, cam, day, hms, trigger = m.groups()
    if cam.split("-")[0] != cube:
        raise ValueError("카메라와 큐브가 맞지 않음: %s" % rel[:120])
    at = datetime.strptime(day + hms, "%Y-%m-%d%H%M%S").replace(tzinfo=KST)
    return {"photo": rel, "instance_id": iid, "cube_sn": cube, "camera_sn": cam, "taken_at": at, "trigger": trigger}


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def leaf_row(iid: str, photo: str, record: dict) -> dict:
    """잎 판정 결과(도구가 파일로 쓰던 것과 같은 모양) → leaf_results 행."""
    if not isinstance(record, dict):
        raise ValueError("record 가 객체가 아님")
    info = parse_photo(photo or record.get("source") or "")
    if info["instance_id"] != iid:
        raise ValueError("다른 인스턴스의 사진")
    size = record.get("size")
    return {"instance_id": iid, "cube_sn": info["cube_sn"], "camera_sn": info["camera_sn"], "photo": info["photo"],
            "taken_at": info["taken_at"].isoformat(),
            "requested_at": record.get("requested_at"), "elapsed_s": _num(record.get("elapsed_s")),
            "l": _num(record.get("L")),
            "size": size if isinstance(size, list) else None, "counts": record.get("counts"),
            "timing": record.get("timing"), "leaves": record.get("leaves")}


def height_row(iid: str, record: dict, depth_npy_gz: Optional[bytes] = None) -> dict:
    """높이 결과(도구가 파일로 쓰던 것과 같은 모양) → height_results 행."""
    if not isinstance(record, dict):
        raise ValueError("record 가 객체가 아님")
    pid = str(record.get("pair_id") or "")
    if not PAIR_RE.match(pid):
        raise ValueError("pair_id 형식이 아님")
    left, right = parse_photo(record.get("left") or ""), parse_photo(record.get("right") or "")
    if left["instance_id"] != iid or right["instance_id"] != iid:
        raise ValueError("다른 인스턴스의 사진")
    if left["cube_sn"] != right["cube_sn"]:
        raise ValueError("왼쪽·오른쪽 사진의 큐브가 다름")
    if depth_npy_gz is not None and len(depth_npy_gz) > DEPTH_MAX_BYTES:
        raise ValueError("깊이 배열이 너무 큼(%d바이트)" % len(depth_npy_gz))
    h = record.get("height") if isinstance(record.get("height"), dict) else None
    size = record.get("size")
    return {"instance_id": iid, "cube_sn": left["cube_sn"], "pair_id": pid, "left_photo": left["photo"],
            "right_photo": right["photo"], "taken_at": left["taken_at"].isoformat(),
            "requested_at": record.get("requested_at"), "elapsed_s": _num(record.get("elapsed_s")),
            "height": h, "depth": record.get("depth"), "disparity": record.get("disparity"),
            "align": record.get("align"), "settings": record.get("settings"),
            "disease_results": record.get("disease_results"), "points": record.get("points"),
            "size": size if isinstance(size, list) else None,
            "depth_npy_gz": supa.bytea_hex(depth_npy_gz) if depth_npy_gz else None}


def put_leaf(row: dict):
    supa.upsert("leaf_results", [row], "photo")
    stats["leaf"] += 1


def put_height(row: dict):
    supa.upsert("height_results", [row], "pair_id")
    stats["height"] += 1


def _in(values: Iterable[str]) -> str:
    return "in.(%s)" % ",".join('"%s"' % v for v in values)


def done(iid: str, photos: List[str], pairs: List[str]) -> dict:
    """도구의 '아직 안 한 것' 판단용: 이미 결과가 있는 사진·쌍 번호."""
    rels = []
    for p in photos:
        try:
            info = parse_photo(p)
        except ValueError:
            continue
        if info["instance_id"] == iid:
            rels.append(info["photo"])
    pids = [p for p in pairs if PAIR_RE.match(str(p))]
    have_p, have_q = set(), set()
    for i in range(0, len(rels), CHUNK):
        for r in supa.select("leaf_results", {"select": "photo", "instance_id": "eq." + iid,
                                              "photo": _in(rels[i:i + CHUNK])}):
            have_p.add(r["photo"])
    for i in range(0, len(pids), CHUNK):
        for r in supa.select("height_results", {"select": "pair_id", "instance_id": "eq." + iid,
                                                "pair_id": _in(pids[i:i + CHUNK])}):
            have_q.add(r["pair_id"])
    return {"photos": sorted(have_p), "pairs": sorted(have_q)}


def _utc(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def _stem(rel: str) -> str:
    return rel[:-4] if rel.endswith(".jpg") else rel


def load_images(iid: str, cube: str, start_ts: float, end_ts: float) -> List[dict]:
    """기간 [start, end) 안의 사진별 결과. [{"at", "cam", "leaf", "height"}] 시각순(report_material.load_images 와 같은 모양)."""
    rng = [("instance_id", "eq." + iid), ("cube_sn", "eq." + cube),
           ("taken_at", "gte." + _utc(start_ts)), ("taken_at", "lt." + _utc(end_ts))]
    leaves = supa.select_all("leaf_results", [("select", "camera_sn,photo,taken_at,counts")] + rng)
    heights = supa.select_all("height_results", [("select", "left_photo,taken_at,height")] + rng)
    found: Dict[tuple, dict] = {}
    for r in leaves:
        at = datetime.fromisoformat(str(r["taken_at"]).replace("Z", "+00:00")).astimezone(KST)
        e = found.setdefault((r["camera_sn"], _stem(r["photo"])), {"at": at, "cam": r["camera_sn"], "leaf": None, "height": None})
        e["leaf"] = {"counts": r.get("counts")}
    for r in heights:
        try:
            info = parse_photo(r["left_photo"])
        except ValueError:
            continue
        e = found.setdefault((info["camera_sn"], _stem(info["photo"])),
                             {"at": info["taken_at"], "cam": info["camera_sn"], "leaf": None, "height": None})
        e["height"] = {"height": r.get("height")}
    return sorted(found.values(), key=lambda e: (e["at"], e["cam"]))
