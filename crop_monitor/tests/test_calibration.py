"""보정 관리 테스트: 기하, B(자동 미세 조정), 이력 저장소, 상태 판정, A(체커보드 — 합성 사진), 파이프라인 연결.

실제 보정 파일(config/stereo)은 건드리지 않고 모두 임시 폴더에 복사해서 시험한다.
B 시험은 큐브 샘플(cube_CL = 스테레오 왼쪽)에 일부러 회전을 넣어 틀어지게 한 뒤 되돌아오는지 본다.
"""

import dataclasses
import shutil
from pathlib import Path

import cv2
import numpy as np
import pytest

from crop_monitor.calibration import checkerboard, geometry as geo, manager, refine as rf
from crop_monitor.calibration.store import CalibStore
from crop_monitor.nodes.preprocess import read_image
from crop_monitor.registry import height_config, resolve

CALIB = Path(__file__).parent / "data" / "stereo_calib_ref.npz"   # 처음 보정 (운영 중 바뀌는 실제 파일 대신)


@pytest.fixture(scope="module")
def calib():
    return geo.load(CALIB)


@pytest.fixture(scope="module")
def cube():
    return read_image("data/samples/cube_CL.jpg"), read_image("data/samples/cube_CR.jpg")


@pytest.fixture
def tmp_store(tmp_path):
    cur = tmp_path / "stereo_calib.npz"
    shutil.copy2(CALIB, cur)
    store = CalibStore(cur, tmp_path / "history")
    store.ensure_initial()
    return store


def test_pose_roundtrip(calib):
    R, T = geo.pose(calib)
    assert abs(np.linalg.norm(T) - 33.31) < 0.05            # 보고서의 간격
    assert abs(geo.rot_deg(R) - 3.643) < 0.01               # 보고서의 회전
    c2 = geo.rectify(calib, R, T)
    for k in ("R1", "R2", "P1", "P2", "Q"):
        assert np.allclose(c2[k], calib[k], atol=1e-6)


def test_refine_fixes_pitch_roll_without_changing_distance(calib, cube):
    """끄덕임·기울어짐(세로 어긋남으로 보이는 회전)을 넣으면 B 가 되돌리고, 거리는 그대로."""
    hc = height_config()
    R, T = rf.rotate_right(calib, wx=np.radians(0.6), wz=np.radians(-0.5))
    bad = geo.rectify(calib, R, T)
    r = rf.refine(bad, [cube])
    assert r.ok, r.reason
    assert r.before["dy_median"] > 3 and r.after["dy_median"] < 1.0
    R1, _ = geo.pose(r.calib)
    R0, _ = geo.pose(calib)
    assert geo.rot_deg(R1 @ R0.T) < 0.25
    d0, d1 = rf.tray_distance_cm(calib, cube, hc), rf.tray_distance_cm(r.calib, cube, hc)
    assert abs(d1 - d0) < 1.0


def test_refine_leaves_good_calibration_alone(calib, cube):
    r = rf.refine(calib, [cube])
    assert r.ok and r.rotation_change_deg < 0.3


@pytest.mark.slow
def test_refine_with_reference_fixes_yaw(calib, cube):
    """좌우 돌아감(yaw)까지 넣으면 거리 기준이 있어야 되돌릴 수 있음 (height.compute 를 몇 번 돌려 20초 안팎)."""
    hc = height_config()
    ref = rf.tray_distance_cm(calib, cube, hc)
    R, T = rf.rotate_right(calib, wx=np.radians(0.6), wy=np.radians(0.5), wz=np.radians(-0.4))
    bad = geo.rectify(calib, R, T)
    r = rf.refine(bad, [cube], reference_cm=ref, height_cfg=hc)
    assert r.ok, r.reason
    assert abs(r.distance["after_cm"] - ref) < 0.5
    R1, _ = geo.pose(r.calib)
    R0, _ = geo.pose(calib)
    assert geo.rot_deg(R1 @ R0.T) < 0.25


def test_store_save_activate_rollback(tmp_store, calib):
    first = tmp_store.current_id()
    assert first.endswith("_initial")
    R, T = rf.rotate_right(calib, wx=np.radians(0.3))
    new = geo.rectify(calib, R, T)
    cid = tmp_store.save(new, dict(source="B", note="시험"))
    assert tmp_store.current_id() == cid
    assert np.allclose(geo.load(tmp_store.current)["R2"], new["R2"])
    assert tmp_store.meta(cid)["parent"] == first
    assert tmp_store.rollback() == first
    assert np.allclose(geo.load(tmp_store.current)["R2"], calib["R2"])


def test_health_detects_swapped_cameras(calib):
    L, R = read_image("data/samples/rose_CR.jpg"), read_image("data/samples/rose_CL.jpg")   # 바른 순서 (CR = 왼쪽)
    cfg = manager.AutoCalibConfig()
    good = manager.health(calib, [(L, R)])
    swapped = manager.health(calib, [(R, L)])
    assert manager.classify(good, cfg) == "drift"            # 4.5px: B 로 고칠 수 있는 정도
    assert manager.classify(swapped, cfg) == "swapped"


def test_maintain_saves_new_version(tmp_store, calib, cube):
    """틀어진 보정을 넣고 maintain → B 성공 → 새 버전 저장·교체 → 이력에 parent 연결."""
    R, T = rf.rotate_right(calib, wx=np.radians(0.6), wz=np.radians(-0.5))
    bad_id = tmp_store.save(geo.rectify(calib, R, T), dict(source="test", note="일부러 틀어지게"))
    hc = dataclasses.replace(height_config(), calib=tmp_store.current, enabled=True)   # crops.yaml 의 height.enabled 와 상관없이 켬
    cfg = manager.AutoCalibConfig(history_dir=str(tmp_store.dir))
    r = manager.maintain([cube], hc, cfg)
    assert r.action == "refined", r.message
    assert tmp_store.current_id() == r.saved_id
    m = tmp_store.meta()
    assert m["source"] == "B" and m["parent"] == bad_id and m["rect_dy_median_px"] < 1.0


def test_pipeline_height_node_autocalibrates(tmp_store, calib, cube, monkeypatch):
    """높이 노드: 세로 어긋남 경고 → 같은 사진 쌍으로 B → 높이 다시 계산 (임시 보정 파일로)."""
    from crop_monitor.nodes import modules

    R, T = rf.rotate_right(calib, wx=np.radians(0.6), wz=np.radians(-0.5))
    tmp_store.save(geo.rectify(calib, R, T), dict(source="test"))
    hc = dataclasses.replace(height_config(), calib=tmp_store.current, enabled=True)   # crops.yaml 의 height.enabled 와 상관없이 켬
    monkeypatch.setattr(modules, "height_config", lambda: hc)
    monkeypatch.setattr(modules, "stereo_pair", lambda: ("L", "R"))
    monkeypatch.setattr(manager, "load_config",
                        lambda: manager.AutoCalibConfig(history_dir=str(tmp_store.dir), in_pipeline=True))
    out = modules.height({"frames": {"L": cube[0], "R": cube[1]}})
    assert out["height"] is not None
    assert any("자동 미세 조정(B) 적용" in w for w in out["warnings"]), out["warnings"]
    assert out["height"].info["align"]["rect_dy_median_px"] < 1.5
    assert tmp_store.meta()["source"] == "B"


# ── A: 체커보드 (합성 사진) ───────────────────────────────────
def _render_pairs(out: Path, n=14, square=24.2, board=(9, 6), size=(640, 480), seed=0):
    """핀홀 카메라 2대(간격 33.3mm)로 체커보드를 여러 자세에서 찍은 합성 사진 L_NN / R_NN."""
    rng = np.random.default_rng(seed)
    K = np.array([[600.0, 0, 320], [0, 600.0, 240], [0, 0, 1]])
    Rlr = cv2.Rodrigues(np.array([0.01, 0.03, 0.02]))[0]
    Tlr = np.array([-33.3, 0.4, 0.8])
    ppm = 4.0                                                    # 텍스처: mm 당 4px
    nx, ny = board[0] + 3, board[1] + 3                          # 흰 테두리 포함 칸 수
    tex = np.full((int(ny * square * ppm), int(nx * square * ppm)), 255, np.uint8)
    for j in range(-1, board[1]):
        for i in range(-1, board[0]):
            if (i + j) % 2 == 0:
                x0, y0 = int((i + 2) * square * ppm), int((j + 2) * square * ppm)
                tex[y0:y0 + int(square * ppm), x0:x0 + int(square * ppm)] = 0
    S = np.array([[1 / ppm, 0, -2 * square], [0, 1 / ppm, -2 * square], [0, 0, 1]])   # 텍스처 px → 보드 mm
    out.mkdir(parents=True, exist_ok=True)
    k = 0
    while k < n:
        rb = cv2.Rodrigues(np.radians(rng.uniform([-25, -25, -15], [25, 25, 15])))[0]
        tb = np.array([rng.uniform(-120, 0), rng.uniform(-90, 0), rng.uniform(330, 480)])
        imgs = []
        for Rc, Tc in ((np.eye(3), np.zeros(3)), (Rlr, Tlr)):
            Rw, tw = Rc @ rb, Rc @ tb + Tc
            H = K @ np.column_stack([Rw[:, 0], Rw[:, 1], tw]) @ S
            imgs.append(cv2.warpPerspective(tex, H, size, borderValue=128))
        if all(cv2.findChessboardCorners(im, board)[0] for im in imgs):
            k += 1
            cv2.imwrite(str(out / f"L_{k:02d}.jpg"), imgs[0], [cv2.IMWRITE_JPEG_QUALITY, 95])
            cv2.imwrite(str(out / f"R_{k:02d}.jpg"), imgs[1], [cv2.IMWRITE_JPEG_QUALITY, 95])


def test_checkerboard_synthetic(tmp_store, tmp_path):
    pairs = tmp_path / "pairs"
    _render_pairs(pairs)
    r = checkerboard.run(tmp_store, 24.2, "9x6", 640, pairs_dir=str(pairs), min_pairs=6)
    assert r.ok, r.reason + "\n" + r.log[-1500:]
    assert abs(r.report["baseline_mm"] - 33.3) < 0.7
    assert r.report["rect_dy_median_px"] < 0.5
    m = tmp_store.meta()
    assert m["source"] == "A" and tmp_store.current_id() == r.saved_id


def test_checkerboard_rejects_too_few_pairs(tmp_store, tmp_path):
    pairs = tmp_path / "few"
    _render_pairs(pairs, n=3)
    r = checkerboard.run(tmp_store, 24.2, pairs_dir=str(pairs), min_pairs=6)
    assert not r.ok and "3개" in r.reason
    assert tmp_store.current_id().endswith("_initial")


# ── A: 체커보드 사진 ZIP (--zip) ──────────────────────────────
from crop_monitor.calibration import zip_pairs as zpm   # noqa: E402

SERIALS = {"CL": "CUBE001-C1", "CR": "CUBE001-C2"}


def _zip(path: Path, files: dict[str, bytes]) -> Path:
    import zipfile
    with zipfile.ZipFile(path, "w") as z:
        for n, b in files.items():
            z.writestr(n, b)
    return path


def _pairs_of(zp):
    return [(Path(a).name, Path(b).name, m) for _, a, b, m in zp.pairs]


def test_zip_pairs_by_camera_name(tmp_path):
    # stereo_left = CR → L 은 CR 사진
    z = _zip(tmp_path / "a.zip", {f"board/CL_{k:02d}.jpg": b"l" for k in (1, 2)} | {f"board/CR_{k:02d}.jpg": b"r" for k in (1, 2)})
    zp = zpm.extract(z, tmp_path / "o", SERIALS, left="CR", right="CL")
    assert zp.n == 2 and zp.methods["name"] == 2
    assert {a for a, _, _ in _pairs_of(zp)} == {"CR_01.jpg", "CR_02.jpg"}
    assert (tmp_path / "o" / "L_01.jpg").read_bytes() == b"r"


def test_zip_pairs_by_folder_and_time_and_sidecar(tmp_path):
    files = {"left/01.jpg": b"1", "right/01.jpg": b"2",                                 # 폴더 이름
             "CUBE001-C2_20261129_163544_120.jpg": b"3", "CUBE001-C1_20261129_163545_010.jpg": b"4",   # 촬영 시각 0.9초 차
             "CUBE001-C2_20261129_170000.jpg": b"5", "CUBE001-C1_20261129_170010.jpg": b"6",          # 10초 차 → 짝 아님
             "snap/C2_x.jpg": b"7", "snap/C2_x.json": b'{"request_id": "abc123a"}',            # 사이드카
             "snap/C1_y.jpg": b"8", "snap/C1_y.json": b'{"request_id": "abc123b"}',
             "IMG_0001.jpg": b"9", "__MACOSX/._x.jpg": b"", "readme.txt": b""}
    zp = zpm.extract(_zip(tmp_path / "b.zip", files), tmp_path / "o", SERIALS, left="CR", right="CL")
    got = {(a, b): m for a, b, m in _pairs_of(zp)}
    assert got == {("01.jpg", "01.jpg"): "name",
                   ("CUBE001-C2_20261129_163544_120.jpg", "CUBE001-C1_20261129_163545_010.jpg"): "time",
                   ("C2_x.jpg", "C1_y.jpg"): "sidecar"}
    assert len(zp.unmatched) == 2 and zp.unknown == ["IMG_0001.jpg"]


def test_checkerboard_from_zip(tmp_store, tmp_path):
    src = tmp_path / "render"
    _render_pairs(src, n=10)
    from crop_monitor.registry import stereo_pair
    left, right = stereo_pair()                                       # 합성 L = 설정의 스테레오 왼쪽 카메라
    files = {}
    for k, p in enumerate(sorted(src.glob("L_*.jpg")), 1):
        files[f"체커보드/{left}_{k}.jpg"] = p.read_bytes()
        files[f"체커보드/{right}_{k}.jpg"] = (src / ("R_" + p.name[2:])).read_bytes()
    r = checkerboard.run(tmp_store, 24.2, "9x6", 640, zip_path=str(_zip(tmp_path / "board.zip", files)), min_pairs=6)
    assert r.ok, r.reason + "\n" + r.log[-1500:]
    assert "10쌍" in r.pairing and not r.report["swapped_lr"]
    assert abs(r.report["baseline_mm"] - 33.3) < 0.7
    assert tmp_store.meta()["input"] == "zip: board.zip"


def test_checkerboard_zip_explains_unknown_names(tmp_store, tmp_path):
    z = _zip(tmp_path / "bad.zip", {f"IMG_{k}.jpg": b"x" for k in range(12)})
    r = checkerboard.run(tmp_store, 24.2, zip_path=str(z))
    assert not r.ok and "0개" in r.reason and "CL/CR" in r.reason
    assert tmp_store.current_id().endswith("_initial")


# ── A: 렌즈 값 고정 · 간격 지정 (11/30) ───────────────────────
def test_checkerboard_keep_intrinsics_and_baseline(tmp_store, tmp_path):
    pairs = tmp_path / "pairs"
    _render_pairs(pairs, n=10)
    # 합성 카메라 렌즈(K f=600, 왜곡 0)를 지금 보정 값으로 넣어 둠 → 고정 계산이 같은 답을 내는지
    c = geo.load(tmp_store.current)
    K = np.array([[600.0, 0, 320], [0, 600.0, 240], [0, 0, 1]])
    c.update(K1=K, K2=K, D1=np.zeros((1, 5)), D2=np.zeros((1, 5)))
    geo.save(tmp_store.current, c)
    r = checkerboard.run(tmp_store, 24.2, pairs_dir=str(pairs), keep_intrinsics=True)
    assert r.ok, r.reason + "\n" + r.log[-1500:]
    assert r.report["intrinsics"].startswith("fixed") and abs(r.report["baseline_mm"] - 33.3) < 0.5
    r = checkerboard.run(tmp_store, 24.2, pairs_dir=str(pairs), keep_intrinsics=True, baseline_mm=40.0)
    assert r.ok, r.reason
    assert abs(r.report["baseline_mm"] - 40.0) < 0.1 and abs(r.report["baseline_from_photos_mm"] - 33.3) < 0.5
    m = tmp_store.meta()
    assert m["baseline_forced_mm"] == 40.0 and abs(m["square_effective_mm"] - 24.2 * 40 / 33.3) < 0.4


def test_checkerboard_tape_match_and_apply(tmp_store, tmp_path):
    """줄자 거리에 맞춰 A (1차 사진 간격 → 바닥 보드 거리 → 간격 비례) — 적용 전에는 지금 보정 그대로, apply 로 교체."""
    pairs = tmp_path / "pairs"
    _render_pairs(pairs, n=10)
    c = geo.load(tmp_store.current)
    K = np.array([[600.0, 0, 320], [0, 600.0, 240], [0, 0, 1]])
    c.update(K1=K, K2=K, D1=np.zeros((1, 5)), D2=np.zeros((1, 5)))
    geo.save(tmp_store.current, c)
    before = tmp_store.current_id()
    r0 = checkerboard.run(tmp_store, 24.2, pairs_dir=str(pairs), keep_intrinsics=True, activate=False)
    floor0 = max(d for _, d in checkerboard.board_distances(tmp_store.load(r0.saved_id), pairs))
    tape = round(floor0 * 1.2, 1)                                   # 줄자가 사진보다 20% 멀다고 함 → 간격도 약 20% 커져야
    r, info = checkerboard.run_with_tape(tmp_store, tape, square_mm=24.2, pairs_dir=str(pairs), keep_intrinsics=True,
                                         work_dir=tmp_path / "work")
    assert r.ok, r.reason
    assert abs(info["baseline_mm"] / info["baseline_photo_mm"] - tape / info["floor_cm_photo"]) < 1e-3
    assert abs(r.report["baseline_mm"] - 33.3 * 1.2) < 0.8
    assert tmp_store.current_id() == before                         # 적용 전에는 그대로
    floor = max(d for _, d in checkerboard.board_distances(tmp_store.load(r.saved_id), pairs))
    assert abs(floor - tape) < 0.5
    checkerboard.apply(tmp_store, r.saved_id, r.report)
    assert tmp_store.current_id() == r.saved_id
    assert tmp_store.current.with_name(tmp_store.current.stem + "_report.json").exists()


def test_calib_a_runner(tmp_store, tmp_path):
    """보정 스튜디오의 A 계산 run_a: 폴더 입력 · 사진 값 그대로 → 성공 결과 dict, 적용 안 함 / 입력이 없으면 이유와 함께 실패."""
    from crop_monitor.studio import calib_a

    pairs = tmp_path / "pairs"
    _render_pairs(pairs, n=8)
    before = tmp_store.current_id()
    res = calib_a.run_a(tmp_store, src="dir", folder=str(pairs), keep=False, force=True, work_root=tmp_path / "w")
    assert res["ok"], res["reason"]
    assert res["id"] and res["dist"] and not res["applied"] and tmp_store.current_id() == before
    bad = calib_a.run_a(tmp_store, src="zip", zip_bytes=None, work_root=tmp_path / "w")
    assert not bad["ok"] and "ZIP" in bad["reason"]
