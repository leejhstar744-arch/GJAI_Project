"""보정 스튜디오 핵심 함수 (crop_monitor/ui/cell_editor.py) — 화면 없이."""

import shutil

import numpy as np

from crop_monitor.modules.rose_growth.rose_pipeline.config import load_config, load_yaml, save_yaml
from crop_monitor.nodes.preprocess import read_image
from crop_monitor.ui import cell_editor as ce


def test_grid_round_trip_and_offsets():
    """저장된 구멍 위치 → 격자 → 구멍 위치가 같고, 한 칸만 옮긴 것은 칸별 미세 이동으로 남음."""
    holes = load_yaml("tests/data/holes_ref.yaml")["CL"]
    size = (1280, 960)
    g = ce.grid_from_holes(holes, 3, 4, size)
    back = ce.holes_from_grid(g, 3, 4, size)
    for c in holes:                                  # holes_ref 는 손으로 찍은 위치라 격자와 조금 다름 → 미세 이동으로 보존
        assert abs(back[c][0] - holes[c][0]) * 1280 < 1.5 and abs(back[c][1] - holes[c][1]) * 960 < 1.5
    g2 = ce.Grid(*g.params)                          # 미세 이동 없이 순수 격자
    pure = ce.holes_from_grid(g2, 3, 4, size)
    g2.offsets = {"R2C3": [10.0, -5.0]}
    moved = ce.holes_from_grid(g2, 3, 4, size)
    assert moved["R2C3"] == [round(pure["R2C3"][0] + 10 / 1280, 4), round(pure["R2C3"][1] - 5 / 960, 4)]
    assert all(moved[c] == pure[c] for c in pure if c != "R2C3")


def test_write_plants_keeps_comments(tmp_path):
    """layout.plants 세 줄만 바뀌고 주석 · 다른 줄은 그대로, 백업 생성, 다시 읽으면 새 표."""
    f = tmp_path / "growth.yaml"
    shutil.copy("config/rose/growth.yaml", f)
    before = f.read_text(encoding="utf-8").splitlines()
    plants = ce.plants_dict(load_config(str(f))["layout"]["plants"], 3, 4)
    plants["R2C2"] = not plants["R2C2"]
    bak = ce.write_plants(f, plants, 3, 4)
    after = f.read_text(encoding="utf-8").splitlines()
    diff = [(a, b) for a, b in zip(before, after) if a != b]
    assert len(before) == len(after) and len(diff) == 1 and diff[0][1].strip().startswith("- [")
    assert bak is not None and bak.exists()
    assert ce.plants_dict(load_config(str(f))["layout"]["plants"], 3, 4) == plants
    assert ce.write_plants(f, plants, 3, 4) is None             # 바뀐 것이 없으면 쓰지 않음


def test_write_holes_per_camera(tmp_path):
    """카메라 하나만 저장, 이전 파일 백업, 다른 카메라 파일은 그대로."""
    a, b = {"R1C1": [0.1, 0.2]}, {"R1C1": [0.3, 0.4]}
    save_yaml(a, tmp_path / "CL.yaml")
    save_yaml(b, tmp_path / "CR.yaml")
    cfg = {"holes_file": {"CL": str(tmp_path / "CL.yaml"), "CR": str(tmp_path / "CR.yaml")}}
    path, bak = ce.write_holes(cfg, "CL", {"R1C1": [0.5, 0.6]}, note="test")
    assert load_yaml(path) == {"R1C1": [0.5, 0.6]} and bak.exists() and load_yaml(bak) == a
    assert load_yaml(tmp_path / "CR.yaml") == b


def test_presence_scores_and_draw():
    """사진 판단 점수는 파이프라인과 같은 계산, 그림은 지정한 폭으로."""
    cfg = load_config("config/rose/growth.yaml")
    img = read_image("data/samples/CL2.jpg")
    holes = load_yaml("tests/data/holes_ref.yaml")["CL"]
    sc = ce.presence_scores(img, holes, cfg["presence"], cfg["radius_ratio"])
    assert set(sc) == set(holes) and all(0 <= v <= 1 for v in sc.values())
    plants = {c: True for c in holes}
    vis = ce.draw(img, holes, plants, sc, cfg["presence"]["empty_ratio"], cfg["radius_ratio"], selected="R1C1", width=640)
    assert vis.shape[1] == 640 and vis.dtype == np.uint8


def test_height_enabled_toggle(tmp_path):
    """crops.yaml 의 height.enabled 만 바뀌고 다른 줄 · 주석은 그대로, 다시 읽으면 바뀐 값, 줄이 없으면 추가."""
    import yaml

    f = tmp_path / "crops.yaml"
    shutil.copy("config/crops.yaml", f)
    now = ce.read_height_enabled(f)
    before = f.read_text(encoding="utf-8").splitlines()
    bak = ce.write_height_enabled(f, not now)
    after = f.read_text(encoding="utf-8").splitlines()
    diff = [(a, b) for a, b in zip(before, after) if a != b]
    assert len(before) == len(after) and len(diff) == 1 and "enabled:" in diff[0][1] and "#" in diff[0][1]
    assert bak.exists() and ce.read_height_enabled(f) is (not now)
    assert yaml.safe_load(f.read_text(encoding="utf-8"))["height"]["enabled"] is (not now)
    assert ce.write_height_enabled(f, not now) is None                # 같은 값이면 쓰지 않음

    g = tmp_path / "c2.yaml"
    g.write_text("cameras: {}\nheight:\n  calib: x.npz\n", encoding="utf-8")
    assert ce.read_height_enabled(g) is True                          # 줄이 없으면 기본 켜짐
    ce.write_height_enabled(g, False, backup=False)
    assert yaml.safe_load(g.read_text(encoding="utf-8"))["height"] == {"enabled": False, "calib": "x.npz"}
