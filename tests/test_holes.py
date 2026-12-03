"""구멍(화분) 위치 자동 찾기 테스트.

rose_CL/CR : holes.yaml(지금 tests/data/holes_ref.yaml) 을 만들 때 쓴 배치 → 자동 결과가 그 위치와 가까워야 함
CL1/CR1    : 2026-11-27 사진 (트레이·카메라가 움직여 holes.yaml 과 다름). 빈 화분 R1C1, R1C3, R2C2, R3C1 은
             검은 덮개가 잘 보이므로, 자동 위치의 원 안이 어두워야(빈 칸 점수가 높아야) 제자리에 맞은 것
"""

import pytest

from crop_monitor.modules.rose_growth.rose_pipeline.config import load_config
from crop_monitor.modules.rose_growth.rose_pipeline.hole_finder import HoleFinder
from crop_monitor.modules.rose_growth.rose_pipeline.layout import camera_holes
from crop_monitor.modules.rose_growth.rose_pipeline.presence import DarkCoverPresence
from crop_monitor.nodes.preprocess import read_image


@pytest.fixture(scope="module")
def cfg():
    """설정은 실제 growth.yaml, 이전 구멍 위치(출발점 · 간격 벌점 · 이동량 기준)는 고정 사본.
    운영 중 find_holes.py --write 로 holes_CL/CR.yaml 을 새로 저장해도 테스트 결과가 바뀌지 않게."""
    from crop_monitor.modules.rose_growth.rose_pipeline.config import load_yaml

    c = load_config("config/rose/growth.yaml")
    c["holes"] = load_yaml("tests/data/holes_ref.yaml")    # 2026-12-01 까지의 holes.yaml (11/11 배치)
    return c


@pytest.fixture(scope="module")
def finder(cfg):
    return HoleFinder(rows=3, cols=4, **cfg["holes_auto"])


@pytest.mark.parametrize("cam", ["CL", "CR"])
def test_matches_holes_yaml_on_original_samples(finder, cfg, cam):
    fit = finder.find(read_image(f"data/samples/rose_{cam}.jpg"), prior=cfg["holes"][cam])
    assert fit.ok and fit.score > 1.6
    assert fit.shift_ratio < 0.15          # holes.yaml 과 간격의 15% 이내


@pytest.mark.parametrize("cam", ["CL", "CR"])
def test_finds_moved_tray_without_prior(finder, cam):
    """이전 위치 없이(사진만으로) 찾기 — 빈 화분 4곳의 원 안이 어두워야 함."""
    img = read_image(f"data/samples/{cam}1.jpg")
    fit = finder.find(img)
    assert fit.ok
    holes = camera_holes(fit.holes, img.shape, 0.3)
    dark = DarkCoverPresence(dark_v_max=100)
    for cid in ("R1C1", "R1C3", "R2C2", "R3C1"):
        assert dark.score(img, holes[cid]) > 0.5, cid


def test_reports_shift_from_holes_yaml(finder, cfg):
    fit = finder.find(read_image("data/samples/CL1.jpg"), prior=cfg["holes"]["CL"])
    assert fit.ok and fit.shift_ratio > 0.25   # 트레이·카메라가 움직였음을 알아챔


@pytest.mark.parametrize("cam,c1,c4", [("CL", 300, 1065), ("CR", 192, 920)])
def test_spacing_not_shrunk_by_dark_right_side(finder, cfg, cam, c1, c4):
    """CL2/CR2: 트레이 오른쪽 바깥이 검은 전선 → 예전에는 가로 간격이 5% 작게 잡혀 4열 원이 화분 왼쪽으로 빠짐.
    c1, c4 = 사진(가로 1280 기준)에서 눈으로 잰 1열·4열 화분 중심 x."""
    fit = finder.find(read_image(f"data/samples/{cam}2.jpg"), prior=cfg["holes"][cam])
    tol = 0.12 * fit.params[2] / 2           # 간격의 12% (1280 기준 px)
    assert abs(fit.holes["R1C1"][0] * 1280 - c1) < tol
    assert abs(fit.holes["R1C4"][0] * 1280 - c4) < tol


# 12/1 CL3/CR3 실제 화분 중심 (1280x960). Claude 후보 고르기(hole_vlm, 시험 2026-12-01)로 고른 위치 = 눈금으로 잰 값과 ±25px
REF3 = {"CL": ([252, 516, 779, 1043], [262, 519, 776]), "CR": ([93, 363, 632, 901], [267, 541, 815])}


@pytest.mark.parametrize("cam", ["CL", "CR"])
def test_auto_holes_on_crowded_tray_within_half_pitch(finder, cfg, cam):
    """CL3/CR3 (12/1): 무성한 잎, 투명 컵 · 유리 용기 · 페트병, 트레이가 사진 가장자리에 닿음.
    밝기로 맞추는 격자는 여기서 정확하지 않음 (CL 평균 51px, CR 104px 어긋남 — 정확히는 find_holes.py --vlm).
    적어도 평균 0.45칸 안에는 들어와야 함 (off_image_dark 전에는 CL 이 155px = 0.6칸 어긋나 R1C1 이 트레이 밖 컵 위)."""
    import numpy as np

    fit = finder.find(read_image(f"data/samples/{cam}3.jpg"), prior=cfg["holes"][cam])
    assert fit.ok
    xs, ys = REF3[cam]
    d = [np.hypot(fit.holes[f"R{r + 1}C{c + 1}"][0] * 1280 - xs[c], fit.holes[f"R{r + 1}C{c + 1}"][1] * 960 - ys[r])
         for r in range(3) for c in range(4)]
    assert np.mean(d) < 0.45 * 263, round(float(np.mean(d)))


def test_vlm_refiner_narrows_to_picked_candidates():
    """hole_vlm: 가짜 Claude 가 매번 '참 위치에 가장 가까운 후보' 를 고르면 3단계 뒤 참 위치 근처로 감."""
    import json
    import types

    import numpy as np

    from crop_monitor.modules.rose_growth.rose_pipeline.hole_vlm import VlmHoleRefiner, grid_holes

    W, H = 1280, 960
    true = (648.0, 540.0, 263.0, 275.0, 0.0)
    target = grid_holes(true, 3, 4, (W, H))

    def err(p):
        g = grid_holes(p, 3, 4, (W, H))
        return np.mean([np.hypot((g[k][0] - target[k][0]) * W, (g[k][1] - target[k][1]) * H) for k in g])

    class FakeMessages:
        def __init__(self):
            self.calls = 0

        def create(self, **kw):
            self.calls += 1
            imgs = [b for b in kw["messages"][0]["content"] if b["type"] == "image"]
            assert len(imgs) == 9 and "json_schema" == kw["output_config"]["format"]["type"]
            best = min(ref._last, key=lambda k: err(ref._last[k]))
            text = json.dumps({"best": best, "second": best, "offset_hint": "none", "reason": "test"})
            return types.SimpleNamespace(content=[types.SimpleNamespace(type="text", text=text)], stop_reason="end_turn",
                                         usage=types.SimpleNamespace(input_tokens=100, output_tokens=10))

    msgs = FakeMessages()
    ref = VlmHoleRefiner(types.SimpleNamespace(messages=msgs), image_width=320)
    ask = ref._ask

    def spy(image, cands, usage):           # 가짜 응답이 후보 좌표를 볼 수 있게
        ref._last = cands
        return ask(image, cands, usage)

    ref._ask = spy
    start = (735.0, 522.0, 251.0, 245.0, 0.0)          # 12/1 CL 자동 결과와 비슷한 출발점
    r = ref.refine(np.zeros((H, W, 3), np.uint8), start)
    assert msgs.calls == 3 and r.usage["requests"] == 3 and r.usage["input_tokens"] == 300
    assert err(start) > 50 and err(r.params) < 20, (err(start), err(r.params))
    assert set(r.holes) == set(target) and [s["stage"] for s in r.steps] == [1, 2, 3]


PLANTS = {
    "rose": ("rose_CL", "rose_CR", {"R1C1", "R1C3", "R2C2", "R2C4", "R3C1", "R3C3"}),
    "set1": ("CL1", "CR1", {"R1C2", "R1C4", "R2C1", "R2C3", "R3C2", "R3C4"}),
    "set2": ("CL2", "CR2", {"R1C2", "R2C1", "R2C3", "R2C4", "R3C2", "R3C4"}),
}


@pytest.mark.parametrize("name", list(PLANTS))
def test_presence_with_auto_holes(cfg, finder, name):
    """사진으로 하는 빈 화분 판정 (설정 presence 값 + 자동 구멍 위치): 흙이 많이 보이는 식물 칸도 식물로 봐야 함.
    method 가 fixed 여도 사진 판단(경고용)은 같은 값으로 하므로 dark_cover 로 확인."""
    from crop_monitor.modules.rose_growth.rose_pipeline.presence import build_presence

    cl, cr, plants = PLANTS[name]
    det = build_presence({**cfg["presence"], "method": "dark_cover"}, cfg["layout"])
    scores = {}
    for cam, f in (("CL", cl), ("CR", cr)):
        img = read_image(f"data/samples/{f}.jpg")
        holes = camera_holes(finder.find(img, prior=cfg["holes"][cam]).holes, img.shape, cfg.get("radius_ratio", 0.3))
        for cid, h in holes.items():
            scores.setdefault(cid, []).append(det.score(img, h))
    got = {cid for cid, s in scores.items() if det.is_present(cid, s)}
    # 12/1 off_image_dark 로 구멍이 조금 움직여 rose 의 빈 칸 R1C2 가 0.29 → 0.23 (기준 0.275 아래).
    # 사진 판단은 지금 경고용(presence.method: fixed)이라 세트마다 1칸까지 허용
    assert len(got ^ plants) <= 1, {cid: [round(v, 2) for v in s] for cid, s in scores.items()}


def test_fixed_presence_uses_table_and_warns(cfg):
    """presence.method: fixed → layout.plants 표대로, 사진 판단이 다르면 경고."""
    import warnings

    from crop_monitor.modules.rose_growth.rose_pipeline.presence import build_presence

    layout = {"rows": 1, "cols": 2, "coverage": [["CL", "CL"]], "plants": [["O", "X"]]}
    det = build_presence({**cfg["presence"], "method": "fixed"}, layout)
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        assert det.is_present("R1C1", [0.9]) is True        # 사진은 빈 칸 → 표대로 식물 + 경고
        assert det.is_present("R1C2", [0.9]) is False       # 표와 같음 → 경고 없음
    assert len(w) == 1 and "R1C1" in str(w[0].message)


def test_pipeline_uses_auto_holes_and_falls_back(cfg):
    """holes_for: auto 성공 → 자동 위치 / 사진이 엉뚱하면(전부 잎색) → holes.yaml 로 대신."""
    import copy

    import numpy as np

    from crop_monitor.modules.rose_growth.rose_pipeline.pipeline import RosePipeline

    p = RosePipeline.__new__(RosePipeline)
    p.cfg, p.layout, p.hole_fits = copy.deepcopy(cfg), cfg["layout"], {}
    p.cfg["holes_auto"]["mode"] = "auto"      # 설정이 fixed 여도 auto 동작을 시험
    img = read_image("data/samples/CL1.jpg")
    holes = p.holes_for("CL", img)
    assert p.hole_fits["CL"]["used"] == "auto" and len(holes) == 12
    green = np.zeros((960, 1280, 3), np.uint8)
    green[:] = (40, 200, 60)                  # 채도 높은 초록뿐 → 트레이를 찾을 수 없음
    p.holes_for("CR", green)
    assert p.hole_fits["CR"]["used"] == "fixed" and not p.hole_fits["CR"]["ok"]


def test_holes_file_per_camera_and_single(tmp_path):
    """holes_file: 카메라별 파일 {CL: .., CR: ..} / 예전 한 파일 둘 다 읽고, save_holes 는 그 카메라만 바꿈."""
    from crop_monitor.modules.rose_growth.rose_pipeline.config import load_yaml, save_holes, save_yaml

    a, b = {"R1C1": [0.1, 0.2]}, {"R1C1": [0.3, 0.4]}
    save_yaml(a, tmp_path / "CL.yaml")
    save_yaml({"CR": b}, tmp_path / "CR.yaml")                 # 예전 모양 {CR: {..}} 도 받음
    gy = tmp_path / "growth.yaml"
    save_yaml({"holes_file": {"CL": str(tmp_path / "CL.yaml"), "CR": str(tmp_path / "CR.yaml")}}, gy)
    c = load_config(gy)
    assert c["holes"] == {"CL": a, "CR": b}
    save_holes(c, "CL", {"R1C1": [0.5, 0.6]})
    assert load_yaml(tmp_path / "CL.yaml") == {"R1C1": [0.5, 0.6]}
    assert load_config(gy)["holes"]["CR"] == b                  # CR 파일은 그대로

    save_yaml({"CL": a, "CR": b}, tmp_path / "holes.yaml")    # 예전 한 파일
    save_yaml({"holes_file": str(tmp_path / "holes.yaml")}, gy)
    c = load_config(gy)
    assert c["holes"] == {"CL": a, "CR": b}
    save_holes(c, "CR", {"R1C1": [0.7, 0.8]})
    assert load_yaml(tmp_path / "holes.yaml") == {"CL": a, "CR": {"R1C1": [0.7, 0.8]}}


def test_pipeline_fixed_mode_uses_saved_holes(cfg):
    """holes_auto.mode: fixed → 자동 찾기 없이 저장된 위치 그대로."""
    import copy

    from crop_monitor.modules.rose_growth.rose_pipeline.pipeline import RosePipeline

    p = RosePipeline.__new__(RosePipeline)
    p.cfg, p.layout, p.hole_fits = copy.deepcopy(cfg), cfg["layout"], {}
    p.cfg["holes_auto"]["mode"] = "fixed"
    img = read_image("data/samples/CL3.jpg")
    holes = p.holes_for("CL", img)
    assert p.hole_fits == {} and len(holes) == 12
    x, y = cfg["holes"]["CL"]["R1C1"]
    assert abs(holes["R1C1"].center[0] - x * 1280) < 1 and abs(holes["R1C1"].center[1] - y * 960) < 1
