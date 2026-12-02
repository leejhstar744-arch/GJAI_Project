"""보정 스튜디오 핵심 — 구멍 위치(격자 + 칸별 미세 이동)와 식물 위치 표(layout.plants).

화면(scripts/ui/calib_studio.py)은 이 함수들만 부른다. 화면 없이도 시험할 수 있게 계산 · 그리기 · 저장을 여기 모음.

구멍 위치 = 격자(가운데 x · y, 가로 · 세로 간격, 회전) + 칸별 미세 이동(px).
  저장할 때는 지금 파이프라인이 읽는 그대로 카메라별 파일(holes_CL.yaml 등)에 칸마다 [x, y] 정규화 좌표로 씀.
식물 위치 표는 growth.yaml 의 주석을 지우지 않도록 layout.plants 세 줄만 바꿔 씀.
"""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from crop_monitor.modules.rose_growth.rose_pipeline.config import holes_paths, resolve, save_holes
from crop_monitor.modules.rose_growth.rose_pipeline.hole_vlm import grid_holes
from crop_monitor.modules.rose_growth.rose_pipeline.layout import camera_holes, cell_id
from crop_monitor.modules.rose_growth.rose_pipeline.presence import DarkCoverPresence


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


def holes_from_grid(g: Grid, rows: int, cols: int, size) -> dict:
    """격자 + 칸별 미세 이동 → {칸: [x, y] 정규화}."""
    W, H = size
    out = grid_holes(g.params, rows, cols, size)
    for cid, (dx, dy) in (g.offsets or {}).items():
        if cid in out:
            out[cid] = [round(out[cid][0] + dx / W, 4), round(out[cid][1] + dy / H, 4)]
    return out


def presence_scores(image, holes_norm: dict, presence_cfg: dict, radius_ratio: float) -> dict:
    """칸마다 사진 판단 점수(어두운 픽셀 비율). 파이프라인의 빈 화분 사진 판단과 같은 계산."""
    det = DarkCoverPresence(**{k: v for k, v in presence_cfg.items() if k != "method"})
    holes = camera_holes(holes_norm, image.shape, radius_ratio)
    return {cid: det.score(image, h) for cid, h in holes.items()}


def draw(image, holes_norm: dict, plants: dict, scores: dict | None = None, empty_ratio: float | None = None,
         radius_ratio: float = 0.25, selected: str | None = None, width: int = 1280, show_pitch_circle: bool = True):
    """편집 그림. 식물 칸 = 초록 원, 빈 칸 = 회색 원, 사진 판단과 표가 다르면 주황 두 줄, 고른 칸 = 굵게.
    큰 얇은 원 = 화분 크기 참고(간격 × 0.42), 작은 원 = 빈 화분 판단 영역(간격 × radius_ratio)."""
    H, W = image.shape[:2]
    s = width / W
    vis = cv2.resize(image, (width, int(H * s)), interpolation=cv2.INTER_AREA)
    holes = camera_holes(holes_norm, image.shape, radius_ratio)
    t = max(2, width // 640)
    for cid, h in holes.items():
        x, y = int(h.center[0] * s), int(h.center[1] * s)
        plant = plants.get(cid, False)
        col = (80, 200, 80) if plant else (170, 170, 170)
        if show_pitch_circle:
            cv2.circle(vis, (x, y), int(0.42 * h.spacing * s), col, 1)
        cv2.circle(vis, (x, y), int(h.radius * s), col, t + (2 if cid == selected else 0))
        cv2.drawMarker(vis, (x, y), (0, 0, 255), cv2.MARKER_CROSS, max(10, int(0.08 * h.spacing * s)), t)
        if scores is not None and empty_ratio is not None and cid in scores:
            photo_plant = scores[cid] < empty_ratio
            if photo_plant != plant:
                cv2.circle(vis, (x, y), int(h.radius * s) + 3 * t, (0, 140, 255), t)
        label = f"{cid} {'O' if plant else 'X'}"
        if scores is not None and cid in scores:
            label += f" {scores[cid]:.2f}"
        fs = width / 1600
        (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, fs, t)
        org = (x - tw // 2, y - int(h.radius * s) - 6)
        cv2.rectangle(vis, (org[0] - 3, org[1] - th - 3), (org[0] + tw + 3, org[1] + 4), (255, 255, 255), -1)
        cv2.putText(vis, label, org, cv2.FONT_HERSHEY_SIMPLEX, fs, (0, 0, 0), t)
    return vis


# ── 식물 위치 표 (growth.yaml 의 layout.plants) ─────────────────────
_PLANTS_RE = re.compile(r"(^layout:\n(?:(?:[ ]{2}.*|\s*#.*|\s*)\n)*?[ ]{2}plants:[^\n]*\n)((?:[ ]{4}- \[[^\n]*\n)+)", re.M)


def plants_dict(table: list, rows: int, cols: int) -> dict:
    """[[X, O, ...], ...] → {칸: True/False}."""
    return {cell_id(r + 1, c + 1): str(table[r][c]).strip().upper() == "O" for r in range(rows) for c in range(cols)}


def plants_table(plants: dict, rows: int, cols: int) -> list:
    return [["O" if plants.get(cell_id(r + 1, c + 1)) else "X" for c in range(cols)] for r in range(rows)]


def write_plants(growth_yaml: str | Path, plants: dict, rows: int, cols: int, backup: bool = True) -> Path | None:
    """growth.yaml 의 layout.plants 줄만 바꿔 씀 (다른 줄 · 주석 그대로). 반환: 백업 파일 경로."""
    p = Path(growth_yaml)
    text = p.read_text(encoding="utf-8")
    m = _PLANTS_RE.search(text)
    if not m:
        raise ValueError(f"{p} 에서 layout.plants 표를 찾지 못했습니다")
    old_lines = m.group(2).splitlines()
    if len(old_lines) != rows:
        raise ValueError(f"layout.plants 표가 {len(old_lines)}줄인데 행은 {rows}개입니다")
    new = []
    for r, line in enumerate(old_lines):
        comment = line[line.index("]") + 1:] if "]" in line else ""
        row = ", ".join("O" if plants.get(cell_id(r + 1, c + 1)) else "X" for c in range(cols))
        new.append(f"    - [{row}]{comment}")
    text2 = text[:m.start(2)] + "\n".join(new) + "\n" + text[m.end(2):]
    bak = None
    if text2 != text:
        if backup:
            bak = p.with_name(f"{p.stem}_{datetime.now():%Y%m%d_%H%M%S}{p.suffix}.bak")
            shutil.copy2(p, bak)
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_text(text2, encoding="utf-8")
        tmp.replace(p)                       # 실행 중인 파이프라인이 반쯤 쓴 파일을 읽지 않게 바꿔치기
    return bak


def write_holes(cfg: dict, camera: str, holes_norm: dict, note: str = "", backup: bool = True) -> tuple[Path, Path | None]:
    """카메라 하나의 구멍 위치 저장 (이전 파일 .bak). 반환: (저장한 파일, 백업)."""
    paths = holes_paths(cfg)
    path = paths.get(camera, paths.get(None))
    if path is None:
        raise KeyError(f"holes_file 에 카메라 {camera} 파일이 없습니다")
    bak = None
    if backup and path.exists():
        bak = path.with_name(f"{path.stem}_{datetime.now():%Y%m%d_%H%M%S}{path.suffix}.bak")
        shutil.copy2(path, bak)
    stamp = f"{datetime.now():%Y-%m-%d %H:%M}"
    header = (f"# {camera} 카메라 구멍 중심 좌표 (보정 스튜디오 scripts/ui/calib_studio.py 로 저장, {stamp})\n"
              f"# 이미지 크기 대비 정규화 좌표 [x, y]{'. ' + note if note else ''}\n")
    return save_holes(cfg, camera, holes_norm, header=header), bak


def growth_yaml_path(config_path="config/rose/growth.yaml") -> Path:
    return resolve(config_path)


# ── 높이 모듈 켜기 · 끄기 (config/crops.yaml 의 height.enabled) ────────
_HEIGHT_RE = re.compile(r"(^height:[^\n]*\n(?:(?:[ ]{2}.*|\s*#.*|\s*)\n)*?[ ]{2}enabled:[ ]*)(true|false)\b", re.M | re.I)


def crops_yaml_path(path="config/crops.yaml") -> Path:
    return resolve(path)


def read_height_enabled(crops_yaml: str | Path) -> bool:
    m = _HEIGHT_RE.search(Path(crops_yaml).read_text(encoding="utf-8"))
    return True if m is None else m.group(2).lower() == "true"     # 줄이 없으면 기본값 true (HeightConfig.enabled)


def write_height_enabled(crops_yaml: str | Path, enabled: bool, backup: bool = True) -> Path | None:
    """crops.yaml 의 height.enabled 값만 바꿔 씀 (주석 · 다른 줄 그대로). 줄이 없으면 height: 바로 아래에 추가.
    반환: 백업 파일 경로 (바뀐 것이 없으면 None)."""
    p = Path(crops_yaml)
    text = p.read_text(encoding="utf-8")
    val = "true" if enabled else "false"
    m = _HEIGHT_RE.search(text)
    if m:
        text2 = text[:m.start(2)] + val + text[m.end(2):]
    else:
        h = re.search(r"^height:[^\n]*\n", text, re.M)
        if not h:
            raise ValueError(f"{p} 에서 height: 를 찾지 못했습니다")
        text2 = text[:h.end()] + f"  enabled: {val}\n" + text[h.end():]
    if text2 == text:
        return None
    bak = None
    if backup:
        bak = p.with_name(f"{p.stem}_{datetime.now():%Y%m%d_%H%M%S}{p.suffix}.bak")
        shutil.copy2(p, bak)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(text2, encoding="utf-8")
    tmp.replace(p)
    return bak
