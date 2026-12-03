"""구멍(화분) 위치 계산 — 사진 · 행렬 수 · 이전 구멍 위치를 받아 결과를 돌려줌 (파일 읽기/쓰기 없음).

    find_holes      : 밝기로 트레이 격자 찾기 (요금 없음)       → 새 구멍 위치
    refine_holes    : AI 로 격자 다듬기 (요청 3번, 요금)          → 다듬은 구멍 위치
    layout_check    : 구멍 위치로 칸마다 사진 판단 점수 · 원 · 식물 표와 다른 칸
    grid_from_holes / holes_from_grid : 구멍 위치 ↔ 격자(+ 칸별 미세 이동)
    plants_dict / plants_table        : 식물 O/X 표 ↔ {칸: True/False}

사진(image)은 BGR numpy 배열 또는 JPEG/PNG 바이트 (decode_image 가 바꿈).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import cv2
import numpy as np

from crop_monitor.modules.rose_growth.rose_pipeline.hole_finder import HoleFinder
from crop_monitor.modules.rose_growth.rose_pipeline.hole_vlm import VlmHoleRefiner, client_ask, grid_holes
from crop_monitor.modules.rose_growth.rose_pipeline.layout import camera_holes, cell_id
from crop_monitor.modules.rose_growth.rose_pipeline.presence import DarkCoverPresence

__all__ = ["Grid", "cells", "decode_image", "grid_from_holes", "holes_from_grid", "grid_to_dict", "grid_from_dict",
           "find_holes", "refine_holes", "client_ask", "presence_scores", "layout_check", "plants_dict", "plants_table",
           "PITCH_RATIO"]

PITCH_RATIO = 0.42          # 화분 크기 참고 원 = 간격 × 0.42 (화면 geometry.ts 와 같음)
Ask = Callable[[str, list, dict], dict]


def decode_image(data) -> np.ndarray:
    """JPEG/PNG 바이트 → BGR 배열. 이미 배열이면 그대로."""
    if isinstance(data, np.ndarray):
        return data
    img = cv2.imdecode(np.frombuffer(bytes(data), np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("사진을 읽을 수 없습니다 (JPEG/PNG 바이트가 아님)")
    return img


def _size(image) -> tuple[int, int]:
    return int(image.shape[1]), int(image.shape[0])


# ── 격자 ↔ 구멍 위치 ───────────────────────────────────────────
@dataclass
class Grid:
    """격자 (원본 사진 px). theta = 회전(라디안). offsets = {칸: [dx, dy]} 칸별 미세 이동 px."""
    cx: float
    cy: float
    px: float
    py: float
    theta: float = 0.0
    offsets: dict = field(default_factory=dict)

    @property
    def params(self):
        return (self.cx, self.cy, self.px, self.py, self.theta)


def grid_to_dict(g: Grid) -> dict:
    return dict(cx=g.cx, cy=g.cy, px=g.px, py=g.py, theta=g.theta, offsets=dict(g.offsets or {}))


def grid_from_dict(d: dict) -> Grid:
    return Grid(float(d["cx"]), float(d["cy"]), float(d["px"]), float(d["py"]), float(d.get("theta", 0.0)),
                {k: [float(v[0]), float(v[1])] for k, v in (d.get("offsets") or {}).items()})


def cells(rows: int, cols: int) -> list[str]:
    return [cell_id(r, c) for r in range(1, rows + 1) for c in range(1, cols + 1)]


def grid_from_holes(holes_norm: dict, rows: int, cols: int, size) -> Grid:
    """정규화 구멍 좌표 → 최소제곱 격자 + 칸별 나머지(미세 이동). size = (W, H)."""
    W, H = size
    pts, uv, ids = [], [], []
    for r in range(rows):
        for c in range(cols):
            cid = cell_id(r + 1, c + 1)
            if cid in holes_norm:
                x, y = holes_norm[cid]
                pts.append([x * W, y * H])
                uv.append([c - (cols - 1) / 2, r - (rows - 1) / 2, 1.0])
                ids.append(cid)
    if len(pts) < 3:
        raise ValueError(f"격자를 만들 구멍이 부족합니다 ({len(pts)}개)")
    A, *_ = np.linalg.lstsq(np.array(uv), np.array(pts), rcond=None)
    ax, ay, o = A[0], A[1], A[2]
    g = Grid(float(o[0]), float(o[1]), float(np.linalg.norm(ax)), float(np.linalg.norm(ay)),
             float(np.arctan2(ax[1], ax[0])))
    fit = grid_holes(g.params, rows, cols, size)
    for cid, p in zip(ids, pts):
        dx, dy = p[0] - fit[cid][0] * W, p[1] - fit[cid][1] * H
        if abs(dx) > 0.5 or abs(dy) > 0.5:
            g.offsets[cid] = [round(dx, 1), round(dy, 1)]
    return g


def holes_from_grid(g: Grid | dict, rows: int, cols: int, size) -> dict:
    """격자 + 칸별 미세 이동 → {칸: [x, y] 정규화}."""
    g = grid_from_dict(g) if isinstance(g, dict) else g
    W, H = size
    out = grid_holes(g.params, rows, cols, size)
    for cid, (dx, dy) in (g.offsets or {}).items():
        if cid in out:
            out[cid] = [round(out[cid][0] + dx / W, 4), round(out[cid][1] + dy / H, 4)]
    return out


# ── 구멍 자동 찾기 · AI 다듬기 ──────────────────────────────────
def find_holes(image, rows: int, cols: int, prior: dict | None = None, settings: dict | None = None) -> dict:
    """밝기로 트레이 격자를 찾아 구멍 위치를 돌려줌 (요금 없음, 저장 안 함).
    prior: 이전 구멍 위치 {칸: [x, y]} (출발점 · 간격 기준 · 이동량 비교). settings: growth.yaml 의 holes_auto 값.
    반환: {ok, score, reason, holes, grid, corners, shift_ratio, info}."""
    image = decode_image(image)
    kw = {k: v for k, v in (settings or {}).items() if k not in ("mode", "warn_shift_ratio")}
    fit = HoleFinder(rows=rows, cols=cols, **kw).find(image, prior=prior)
    grid = Grid(*fit.params) if fit.params else None
    return dict(ok=bool(fit.ok), score=round(float(fit.score), 3), reason=fit.reason, holes=fit.holes,
                grid=grid_to_dict(grid) if grid else None, corners=fit.corners, shift_ratio=fit.shift_ratio,
                info=fit.info)


def refine_holes(image, rows: int, cols: int, ask: Ask, *, holes: dict | None = None, grid: dict | None = None,
                 settings: dict | None = None, seed: int = 0) -> dict:
    """AI 로 격자 다듬기 (요청 3번, 요금). 출발점은 grid(격자) 또는 holes(구멍 위치) 중 하나.
    ask(system, parts, schema) -> 답 dict : AI 호출 (hole_vlm 설명 참고). Claude 모양 클라이언트는 client_ask(client, model) 로.
    settings: growth.yaml 의 holes_vlm 값 (image_width 만 씀 — model · effort 는 ask 를 만들 때).
    반환: {holes, grid, picks, hints, usage}."""
    image = decode_image(image)
    if grid is None:
        if holes is None:
            raise ValueError("grid 또는 holes 중 하나가 필요합니다")
        g = grid_from_holes(holes, rows, cols, _size(image))
    else:
        g = grid_from_dict(grid)
    vc = settings or {}
    ref = VlmHoleRefiner(ask=ask, rows=rows, cols=cols, image_width=vc.get("image_width", 960), seed=seed)
    r = ref.refine(image, g.params)
    return dict(holes=r.holes, grid=grid_to_dict(Grid(*r.params)), picks=[s["pick"] for s in r.steps],
                hints=[s["answer"].get("offset_hint") for s in r.steps], usage=r.usage)


# ── 사진 판단 점수 · 식물 표 ────────────────────────────────────
def presence_scores(image, holes_norm: dict, presence_cfg: dict, radius_ratio: float) -> dict:
    """칸마다 사진 판단 점수(어두운 픽셀 비율). 파이프라인의 빈 화분 사진 판단과 같은 계산."""
    image = decode_image(image)
    det = DarkCoverPresence(**{k: v for k, v in (presence_cfg or {}).items() if k != "method"})
    holes = camera_holes(holes_norm, image.shape, radius_ratio)
    return {cid: det.score(image, h) for cid, h in holes.items()}


def layout_check(images: dict, holes: dict, rows: int, cols: int, presence_cfg: dict | None = None,
                 radius_ratio: float = 0.25, plants: dict | None = None) -> dict:
    """카메라별 구멍 위치 → 칸마다 사진 판단 점수 · 원(원본 px) · 칸별 평균 · 사진으로 본 식물 · 표와 다른 칸.
    images = {카메라: 사진}, holes = {카메라: {칸: [x, y]}}, plants = {칸: True/False} (선택)."""
    pres = presence_cfg or {}
    empty = pres.get("empty_ratio", 0.275)
    cams = {}
    for cam, hn in holes.items():
        img = decode_image(images[cam])
        hs = camera_holes(hn, img.shape, radius_ratio)
        sc = presence_scores(img, hn, pres, radius_ratio)
        cams[cam] = dict(holes=hn, scores={k: round(float(v), 4) for k, v in sc.items()},
                         circles=[dict(id=cid, x=float(h.center[0]), y=float(h.center[1]), r=float(h.radius),
                                       pr=float(PITCH_RATIO * h.spacing)) for cid, h in hs.items()])
    avg = {}
    for cid in cells(rows, cols):
        v = [cams[c]["scores"][cid] for c in cams if cid in cams[c]["scores"]]
        if v:
            avg[cid] = round(float(np.mean(v)), 4)
    photo_plant = {cid: s < empty for cid, s in avg.items()}
    out = dict(cams=cams, avg=avg, photo_plant=photo_plant, empty_ratio=empty)
    if plants is not None:
        out["mismatch"] = [cid for cid, p in photo_plant.items() if p != bool(plants.get(cid))]
    return out


def plants_dict(table: list, rows: int, cols: int) -> dict:
    """[[X, O, ...], ...] → {칸: True/False}."""
    return {cell_id(r + 1, c + 1): str(table[r][c]).strip().upper() == "O" for r in range(rows) for c in range(cols)}


def plants_table(plants: dict, rows: int, cols: int) -> list:
    """{칸: True/False} → [[X, O, ...], ...]."""
    return [["O" if plants.get(cell_id(r + 1, c + 1)) else "X" for c in range(cols)] for r in range(rows)]
