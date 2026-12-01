from pathlib import Path

import yaml

# crop_monitor 에 포함하면서 프로젝트 루트(Image_Langgraph)를 기준으로 바꿈
# rose_pipeline → rose_growth → modules → crop_monitor → src → 프로젝트 루트
PROJECT_ROOT = Path(__file__).resolve().parents[5]


def load_yaml(path):
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def save_yaml(data, path, header=""):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        if header:
            f.write(header)
        yaml.safe_dump(data, f, allow_unicode=True, sort_keys=False, default_flow_style=None)


def resolve(path, root=PROJECT_ROOT):
    """설정 파일의 상대 경로를 프로젝트 루트 기준 절대 경로로 변환."""
    p = Path(path)
    return p if p.is_absolute() else (Path(root) / p).resolve()


def holes_paths(cfg) -> dict:
    """구멍 위치 파일 {카메라: 경로}. holes_file 이 문자열(한 파일에 카메라별 칸)이면 {None: 경로}."""
    hf = cfg["holes_file"]
    if isinstance(hf, dict):
        return {cam: resolve(p) for cam, p in hf.items()}
    return {None: resolve(hf)}


def _load_holes(cfg) -> dict:
    holes = {}
    for cam, path in holes_paths(cfg).items():
        data = load_yaml(path) if path.exists() else {}
        if cam is None:                      # 한 파일: {CL: {R1C1: ..}, CR: {..}}
            holes.update(data)
        else:                                # 카메라별 파일: {R1C1: ..} (예전 모양 {CL: {..}} 도 받음)
            holes[cam] = data.get(cam, data) if isinstance(data.get(cam), dict) else data
    return holes


def save_holes(cfg, cam: str, holes: dict, header: str = "") -> Path:
    """한 카메라의 구멍 위치 저장 → 저장한 파일 경로. 카메라별 파일이면 그 파일만, 한 파일이면 그 칸만 바꿈."""
    paths = holes_paths(cfg)
    if cam in paths:
        save_yaml(holes, paths[cam], header=header)
        return paths[cam]
    if None not in paths:
        raise KeyError(f"holes_file 에 카메라 {cam} 파일이 없습니다: {list(paths)}")
    path = paths[None]
    data = load_yaml(path) if path.exists() else {}
    data[cam] = holes
    save_yaml(data, path, header=header)
    return path


def load_config(path="config/rose/growth.yaml"):
    cfg = load_yaml(resolve(path))
    cfg["holes"] = _load_holes(cfg)
    return cfg
