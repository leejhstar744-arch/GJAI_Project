"""crop_monitor.calc — 파일을 읽고 쓰지 않는 보정 계산 (api 가 가져다 쓰는 함수).

확인하는 것
  - 무거운 패키지(ultralytics · torch · FastAPI · langgraph · anthropic)를 불러오지 않음
  - 입력은 사진 바이트 · 값, 출력은 값 · 바이트 (설정 파일 · 보정 저장소를 건드리지 않음)
  - 값 형식: 구멍 위치 {"R1C1": [x, y]} 정규화, 식물 O/X 표, 보정 이력 항목 (CalibStore 와 같은 키)
  - AI 호출은 ask 함수로 바꿔 끼움 (Claude 모양 클라이언트 없이)
"""

import io
import json
import subprocess
import sys
import zipfile
from pathlib import Path

import numpy as np
import pytest

from crop_monitor.calc import calib as cc
from crop_monitor.calc import holes as ch

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "data" / "samples"


def test_calc_imports_only_light_packages():
    code = ("import sys, crop_monitor.calc.holes, crop_monitor.calc.calib; "
            "print([m for m in ('ultralytics','torch','fastapi','langgraph','anthropic','transformers','google') "
            "if m in sys.modules])")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=str(ROOT), check=True)
    assert out.stdout.strip() == "[]", out.stdout + out.stderr


# ── 구멍 ─────────────────────────────────────────────────────
def test_find_holes_from_jpeg_bytes():
    data = (SAMPLES / "CL1.jpg").read_bytes()
    r = ch.find_holes(data, 3, 4, settings={"min_score": 1.25, "mode": "auto", "warn_shift_ratio": 0.25})
    assert r["ok"], r["reason"]
    assert sorted(r["holes"]) == sorted(ch.cells(3, 4))
    for x, y in r["holes"].values():
        assert 0 < x < 1 and 0 < y < 1 and round(x, 4) == x
    assert set(r["grid"]) == {"cx", "cy", "px", "py", "theta", "offsets"}
    json.dumps(r)                                         # 그대로 JSON 으로 보낼 수 있음


def test_find_holes_uses_prior_for_shift():
    data = (SAMPLES / "CL1.jpg").read_bytes()
    r0 = ch.find_holes(data, 3, 4)
    r = ch.find_holes(data, 3, 4, prior=r0["holes"])
    assert r["shift_ratio"] is not None and r["shift_ratio"] < 0.05


def test_grid_holes_roundtrip_keeps_offsets():
    size = (1280, 960)
    g = ch.Grid(640, 480, 260, 270, 0.02, {"R2C3": [6.0, -4.0]})
    holes = ch.holes_from_grid(ch.grid_to_dict(g), 3, 4, size)
    g2 = ch.grid_from_holes(holes, 3, 4, size)
    back = ch.holes_from_grid(g2, 3, 4, size)
    # 0.5px 미만 칸별 나머지는 버리므로 (studio 와 같은 규칙) 1px 안으로 돌아오면 됨
    W, H = size
    assert max(np.hypot((back[k][0] - holes[k][0]) * W, (back[k][1] - holes[k][1]) * H) for k in holes) < 1.0
    assert "R2C3" in g2.offsets


def test_plants_table_roundtrip():
    table = [["X", "O", "X", "O"], ["O", "X", "O", "X"], ["X", "O", "X", "O"]]
    d = ch.plants_dict(table, 3, 4)
    assert d["R1C2"] is True and d["R1C1"] is False and sum(d.values()) == 6
    assert ch.plants_table(d, 3, 4) == table


def test_layout_check_reports_scores_and_mismatch():
    img = (SAMPLES / "rose_CL.jpg").read_bytes()
    r = ch.find_holes(img, 3, 4)
    plants = {c: True for c in ch.cells(3, 4)}
    out = ch.layout_check({"CL": img}, {"CL": r["holes"]}, 3, 4, {"empty_ratio": 0.275}, 0.25, plants)
    assert set(out["avg"]) == set(plants) and len(out["cams"]["CL"]["circles"]) == 12
    assert set(out["mismatch"]) == {c for c, p in out["photo_plant"].items() if not p}


def test_refine_holes_with_plain_ask_function():
    """Claude 클라이언트 없이 ask 함수 하나로: 답 형식 · 요청 수 · 사용량 · 결과 정확도."""
    from crop_monitor.modules.rose_growth.rose_pipeline.hole_vlm import grid_holes

    W, H = 1280, 960
    true = (648.0, 540.0, 263.0, 275.0, 0.0)
    target = grid_holes(true, 3, 4, (W, H))

    def err(h):
        return np.mean([np.hypot((h[k][0] - target[k][0]) * W, (h[k][1] - target[k][1]) * H) for k in h])

    calls = []

    def ask(system, parts, schema):
        imgs = [p for p in parts if p["type"] == "image"]
        assert len(imgs) == 9 and all(isinstance(p["jpeg"], bytes) for p in imgs)
        assert "pot" in system and schema["required"][0] == "best"
        calls.append(1)
        # 가짜 AI: 그림 순서를 모르니 ask 는 후보 좌표를 볼 수 없음 → 답은 refine 결과로 확인 (아래 spy)
        return {"best": ask.best, "second": ask.best, "offset_hint": "none", "reason": "test",
                "_usage": {"input_tokens": 100, "output_tokens": 10}}

    from crop_monitor.modules.rose_growth.rose_pipeline import hole_vlm as hv
    real = hv.VlmHoleRefiner._ask

    def spy(self, image, cands, usage):              # 후보 중 정답에 가장 가까운 번호를 고르게
        ask.best = min(cands, key=lambda k: err(grid_holes(cands[k], 3, 4, (W, H))))
        return real(self, image, cands, usage)

    hv.VlmHoleRefiner._ask = spy
    try:
        start = {"cx": 735.0, "cy": 522.0, "px": 251.0, "py": 245.0, "theta": 0.0, "offsets": {}}
        r = ch.refine_holes(np.zeros((H, W, 3), np.uint8), 3, 4, ask, grid=start, settings={"image_width": 320})
    finally:
        hv.VlmHoleRefiner._ask = real
    assert len(calls) == 3 and r["usage"] == {"requests": 3, "input_tokens": 300, "output_tokens": 30}
    assert err(r["holes"]) < 20 and len(r["picks"]) == 3
    assert sorted(r["holes"]) == sorted(target)


def test_refine_holes_needs_start():
    with pytest.raises(ValueError):
        ch.refine_holes(np.zeros((10, 10, 3), np.uint8), 3, 4, lambda *a: {})


def test_client_ask_builds_claude_message():
    import types

    seen = {}

    class Msgs:
        def create(self, **kw):
            seen.update(kw)
            return types.SimpleNamespace(content=[types.SimpleNamespace(type="text", text='{"best": 2}')],
                                         stop_reason="end_turn",
                                         usage=types.SimpleNamespace(input_tokens=5, output_tokens=1))

    ask = ch.client_ask(types.SimpleNamespace(messages=Msgs()), model="gemini-x", effort="low")
    ans = ask("sys", [{"type": "text", "text": "hi"}, {"type": "image", "jpeg": b"\xff\xd8abc"}], {"type": "object"})
    assert ans["best"] == 2 and ans["_usage"] == {"input_tokens": 5, "output_tokens": 1}
    assert seen["model"] == "gemini-x" and seen["output_config"]["effort"] == "low"
    img = seen["messages"][0]["content"][1]
    assert img["type"] == "image" and img["source"]["media_type"] == "image/jpeg"


# ── 체커보드 보정 ──────────────────────────────────────────────
def _pairs(tmp_path, n=10):
    from tests.test_calibration import _render_pairs
    d = tmp_path / "render"
    _render_pairs(d, n=n)
    return [(lp.stem[2:], lp.read_bytes(), (d / ("R_" + lp.name[2:])).read_bytes()) for lp in sorted(d.glob("L_*.jpg"))]


@pytest.fixture
def synth_current():
    """합성 카메라 렌즈(K f=600, 왜곡 0)를 '지금 보정' 으로 (npz 바이트)."""
    from crop_monitor.calibration import geometry as geo
    c = geo.load(Path(__file__).parent / "data" / "stereo_calib_ref.npz")
    K = np.array([[600.0, 0, 320], [0, 600.0, 240], [0, 0, 1]])
    c.update(K1=K, K2=K, D1=np.zeros((1, 5)), D2=np.zeros((1, 5)))
    return cc.npz_bytes(c)


def test_calibrate_checkerboard_bytes_in_bytes_out(tmp_path, synth_current):
    pairs = _pairs(tmp_path)
    r = cc.calibrate_checkerboard(pairs, square_mm=24.2, current=synth_current, keep_intrinsics=True)
    assert r.ok, r.reason + "\n" + r.log[-1500:]
    c = cc.npz_dict(r.npz)
    assert set(c) >= {"K1", "D1", "K2", "D2", "R1", "R2", "P1", "P2", "Q", "size"}
    assert abs(r.report["baseline_mm"] - 33.3) < 0.5 and r.meta["source"] == "A"
    assert r.rectified_jpg[:2] == b"\xff\xd8"                       # JPEG
    assert len(r.distances) >= 6 and all(isinstance(d, float) for _, d in r.distances)
    # 보정 이력 항목: CalibStore.save 가 쓰는 것과 같은 키
    e = cc.history_entry(r.npz, r.meta, parent="20261130T130852_A")
    for k in ("id", "created", "parent", "source", "method", "baseline_mm", "rect_dy_median_px", "rot_deg", "size"):
        assert k in e, k
    assert e["id"].endswith("_A") and abs(e["baseline_mm"] - 33.3) < 0.5
    json.dumps(e)


def test_calibrate_checkerboard_matches_store_version(tmp_path, synth_current):
    """파일 쪽(calibration.checkerboard.run)과 같은 계산 → 같은 간격 · 세로 어긋남."""
    from crop_monitor.calibration import checkerboard
    from crop_monitor.calibration.store import CalibStore

    pairs = _pairs(tmp_path)
    cur = tmp_path / "stereo" / "stereo_calib.npz"
    cur.parent.mkdir()
    cur.write_bytes(synth_current)
    store = CalibStore(cur)
    r_file = checkerboard.run(store, 24.2, pairs_dir=str(tmp_path / "render"), keep_intrinsics=True)
    r_data = cc.calibrate_checkerboard(pairs, square_mm=24.2, current=synth_current, keep_intrinsics=True)
    assert r_file.ok and r_data.ok
    assert r_file.report["baseline_mm"] == r_data.report["baseline_mm"]
    assert r_file.report["rect_dy_median_px"] == r_data.report["rect_dy_median_px"]


def test_calibrate_checkerboard_rejects_and_baseline_change(tmp_path, synth_current):
    pairs = _pairs(tmp_path)
    r = cc.calibrate_checkerboard(pairs[:3], square_mm=24.2)
    assert not r.ok and "3개" in r.reason and r.npz is None
    r = cc.calibrate_checkerboard(pairs, square_mm=24.2, current=synth_current, keep_intrinsics=True, prev_baseline_mm=50.0)
    assert not r.ok and "간격" in r.reason and r.npz is None
    r = cc.calibrate_checkerboard(pairs, square_mm=24.2, keep_intrinsics=True)
    assert not r.ok and "current" in r.reason


def test_calibrate_checkerboard_tape(tmp_path, synth_current):
    pairs = _pairs(tmp_path)
    r0 = cc.calibrate_checkerboard(pairs, square_mm=24.2, current=synth_current, keep_intrinsics=True)
    tape = round(max(d for _, d in r0.distances) * 1.2, 1)
    r, info = cc.calibrate_checkerboard_tape(pairs, tape, square_mm=24.2, current=synth_current, keep_intrinsics=True)
    assert r.ok, r.reason
    assert abs(r.report["baseline_mm"] - 33.3 * 1.2) < 0.8 and info["first_npz"]
    assert abs(max(d for _, d in r.distances) - tape) < 0.5


def test_pairs_from_zip_bytes(tmp_path):
    pairs = _pairs(tmp_path, n=6)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, L, R in pairs:
            zf.writestr(f"board/CL_{name}.jpg", L)
            zf.writestr(f"board/CR_{name}.jpg", R)
    out, info = cc.pairs_from_zip(buf.getvalue(), left="CL", right="CR")
    assert info["n"] == 6 and not info["unknown"] and len(out) == 6
    assert out[0][1] == pairs[0][1] and out[0][2] == pairs[0][2]       # L = CL, R = CR 그대로
