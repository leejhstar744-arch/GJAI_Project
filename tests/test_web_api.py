"""보정 스튜디오 API (crop_monitor/web) 1단계 — 읽기 · 계산. 파일을 바꾸지 않는지도 확인."""

import hashlib

import numpy as np
import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from crop_monitor.registry import PROJECT_ROOT  # noqa: E402
from crop_monitor.studio import core as ce  # noqa: E402
from crop_monitor.web import service  # noqa: E402
from crop_monitor.web.app import create_app  # noqa: E402

WATCH = ["config/rose/growth.yaml", "config/rose/holes_CL.yaml", "config/rose/holes_CR.yaml", "config/crops.yaml",
         "config/stereo/history/current.json"]


def _digest():
    return {p: hashlib.md5((PROJECT_ROOT / p).read_bytes()).hexdigest() for p in WATCH}


@pytest.fixture(scope="module")
def client():
    before = _digest()
    with TestClient(create_app()) as c:
        yield c
    assert _digest() == before, "읽기 API 가 설정 파일을 바꿨습니다"


def test_summary_and_photos(client):
    s = client.get("/api/studio").json()
    assert s["rows"] * s["cols"] == len(s["cells"]) == len(s["plants"])
    assert s["cameras"] == ["CL", "CR"] and isinstance(s["height_enabled"], bool)
    ids = [p["id"] for p in client.get("/api/photos").json()]
    assert "sample:2" in ids
    info = client.get("/api/photo/info", params={"id": "sample:2"}).json()
    assert set(info["cams"]) == {"CL", "CR"} and info["cams"]["CL"]["w"] > 0


def test_photo_image_and_unknown_ids(client):
    r = client.get("/api/photo/image", params={"id": "sample:2", "cam": "CL", "w": 480})
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content[:2] == b"\xff\xd8"
    import cv2
    img = cv2.imdecode(np.frombuffer(r.content, np.uint8), cv2.IMREAD_COLOR)
    assert img.shape[1] == 480
    for pid in ("nope", "../config/crops.yaml", "run:../../secrets"):       # 경로를 직접 받지 않음
        assert client.get("/api/photo/info", params={"id": pid}).status_code == 404
    assert client.get("/api/photo/image", params={"id": "sample:2", "cam": "XX"}).status_code == 404
    assert client.get("/api/does-not-exist").status_code == 404


def test_holes_and_layout_match_studio_core(client):
    """저장된 위치 → 격자 → layout 이 원래 위치로 돌아오고, 점수는 studio.core.presence_scores 와 같음."""
    saved = client.get("/api/holes", params={"photo": "sample:2"}).json()
    cfg = service.growth_cfg()
    for cam in ("CL", "CR"):
        assert saved[cam]["holes"] == cfg["holes"][cam]
    s = client.get("/api/studio").json()
    out = client.post("/api/layout", json={"photo": "sample:2", "grids": {c: saved[c]["grid"] for c in saved},
                                           "plants": s["plants"]}).json()
    imgs = service.Photos().images("sample:2")
    for cam in ("CL", "CR"):
        W, H = imgs[cam].shape[1::-1]
        for cid, (x, y) in cfg["holes"][cam].items():
            hx, hy = out["cams"][cam]["holes"][cid]
            assert abs(hx - x) * W < 1.5 and abs(hy - y) * H < 1.5
        ref = ce.presence_scores(imgs[cam], out["cams"][cam]["holes"], cfg["presence"], cfg["radius_ratio"])
        assert all(abs(out["cams"][cam]["scores"][k] - v) < 1e-3 for k, v in ref.items())
        assert len(out["cams"][cam]["circles"]) == len(s["cells"])
    assert set(out["avg"]) == set(s["cells"])
    assert out["mismatch"] == [c for c in s["cells"] if out["photo_plant"][c] != s["plants"][c]]


def test_layout_moves_one_cell(client):
    saved = client.get("/api/holes", params={"photo": "sample:2"}).json()
    g = dict(saved["CL"]["grid"])
    base = client.post("/api/layout", json={"photo": "sample:2", "grids": {"CL": g}}).json()["cams"]["CL"]["holes"]
    off = dict(g["offsets"])
    o = off.get("R1C1", [0.0, 0.0])
    off["R1C1"] = [o[0] + 20.0, o[1]]
    moved = client.post("/api/layout", json={"photo": "sample:2", "grids": {"CL": g | {"offsets": off}}}).json()
    moved = moved["cams"]["CL"]["holes"]
    W = service.Photos().images("sample:2")["CL"].shape[1]
    assert abs((moved["R1C1"][0] - base["R1C1"][0]) * W - 20) < 1
    assert all(moved[c] == base[c] for c in base if c != "R1C1")
    assert client.post("/api/layout", json={"photo": "sample:2", "grids": {"ZZ": g}}).status_code == 404


def test_latest_photo_kept_in_memory():
    img = np.full((480, 640, 3), 128, np.uint8)
    ph = service.Photos()
    info = ph.fetch_latest(fetch=lambda n: [dict(pair_id="P1", taken_at="2026-12-02T10:00", images={"CL": img, "CR": img})])
    assert info["id"] == "api:P1" and info["cams"]["CL"] == {"w": 640, "h": 480}
    assert ph.list()[0]["id"] == "api:P1"


def test_height_and_calib(client):
    assert client.get("/api/height").json()["enabled"] == ce.read_height_enabled(ce.crops_yaml_path())
    c = client.get("/api/calib").json()
    assert c["current"] and sum(h["current"] for h in c["history"]) == 1
    assert c["history"][0]["id"] >= c["history"][-1]["id"]                 # 새로운 순
