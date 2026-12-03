"""보정 스튜디오 핵심 — 구멍 위치(격자 + 칸별 미세 이동) · 식물 위치 표(layout.plants) · 높이 모듈 켜기/끄기.

보정 스튜디오 서버(crop_monitor/web, 화면은 web/ 의 React)가 이 함수들만 부른다.
계산(격자 ↔ 구멍 위치, 사진 판단 점수, 식물 표 변환)은 파일과 무관한 crop_monitor.calc.holes 에 있고 여기서 다시 내보냄.
여기 남은 것은 이 PC 의 yaml 파일 읽기/쓰기(구멍 파일 · growth.yaml layout.plants · crops.yaml height.enabled).

구멍 위치 = 격자(가운데 x · y, 가로 · 세로 간격, 회전) + 칸별 미세 이동(px).
  저장할 때는 지금 파이프라인이 읽는 그대로 카메라별 파일(holes_CL.yaml 등)에 칸마다 [x, y] 정규화 좌표로 씀.
식물 위치 표는 growth.yaml 의 주석을 지우지 않도록 layout.plants 세 줄만 바꿔 씀.
"""

from __future__ import annotations

import re
import shutil
from datetime import datetime
from pathlib import Path

from crop_monitor.calc.holes import (Grid, cells, grid_from_holes, holes_from_grid, plants_dict,  # noqa: F401
                                     plants_table, presence_scores)
from crop_monitor.modules.rose_growth.rose_pipeline.config import holes_paths, resolve, save_holes
from crop_monitor.modules.rose_growth.rose_pipeline.layout import cell_id


# ── 식물 위치 표 (growth.yaml 의 layout.plants) ─────────────────────
_PLANTS_RE = re.compile(r"(^layout:\n(?:(?:[ ]{2}.*|\s*#.*|\s*)\n)*?[ ]{2}plants:[^\n]*\n)((?:[ ]{4}- \[[^\n]*\n)+)", re.M)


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
    header = (f"# {camera} 카메라 구멍 중심 좌표 (보정 스튜디오 crop-studio 로 저장, {stamp})\n"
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
