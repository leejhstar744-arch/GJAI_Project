"""높이 보정 A (체커보드) 계산 — 사진 쌍 바이트와 설정값을 받아 보정 결과를 바이트로 돌려줌.

    calibrate_checkerboard       : 사진 쌍 → {ok, reason, npz(바이트), report, meta, rectified_jpg, distances, log}
    calibrate_checkerboard_tape  : 줄자로 잰 카메라 → 바닥 거리에 맞춰 두 번 계산
    pairs_from_zip               : 체커보드 사진 ZIP 바이트 → 사진 쌍 (카메라 · 짝 자동 판정)
    board_distances              : 보정 + 사진 쌍 → 쌍마다 보드까지 거리(cm)
    history_entry                : 보정 + meta → 보정 이력 항목 (config/stereo/history/<id>.json 과 같은 형식)
    npz_bytes / npz_dict         : 보정 dict ↔ npz 바이트

계산은 원본 도구 scripts/height/stereo_calibrate.py 를 그대로 실행한다 (임시 폴더 안에서만, 끝나면 지움).
api 에 넣을 때 이 파일도 같이 두고 script= 또는 환경 변수 CROP_MONITOR_STEREO_CALIBRATE 로 위치를 알려 주면 된다.
보정 저장소(이력 · 지금 보정 교체)는 다루지 않는다 — 이 PC 는 calibration.store, 서버는 Supabase.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from crop_monitor.calibration import geometry as geo

DEFAULT_SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "height" / "stereo_calibrate.py"


def _script(script=None) -> Path:
    return Path(script or os.environ.get("CROP_MONITOR_STEREO_CALIBRATE") or DEFAULT_SCRIPT)


# ── 보정 dict ↔ 바이트 · 이력 항목 ───────────────────────────────
def npz_bytes(c: dict) -> bytes:
    buf = io.BytesIO()
    np.savez(buf, **{k: c[k] for k in geo.ARRAY_KEYS})
    return buf.getvalue()


def npz_dict(data) -> dict:
    """npz 바이트 (또는 이미 dict) → 보정 dict."""
    if isinstance(data, dict):
        return data
    d = np.load(io.BytesIO(bytes(data)))
    return {k: d[k] for k in d.files}


def history_entry(calib, meta: dict, stamp: datetime | None = None, parent: str | None = None) -> dict:
    """보정 이력 항목 — CalibStore.save 가 <id>.json 에 쓰는 것과 같은 형식 (id · created · parent · baseline_mm · rot_deg · size)."""
    c = npz_dict(calib)
    stamp = stamp or datetime.now()
    R, T = geo.pose(c)
    info = dict(meta)
    info.update(id=f"{stamp.strftime('%Y%m%dT%H%M%S')}_{meta.get('source', 'X')}", created=stamp.isoformat(timespec="seconds"),
                parent=parent, baseline_mm=round(float(np.linalg.norm(T)), 2), rot_deg=round(geo.rot_deg(R), 3),
                size=[int(v) for v in c["size"]])
    return info


# ── 결과 ────────────────────────────────────────────────────────
@dataclass
class CalibResult:
    ok: bool
    reason: str
    npz: bytes | None = None                     # 새 보정 (np.savez 형식). 실패면 None
    report: dict = field(default_factory=dict)   # 원본 도구 보고서 (stereo_calib_report.json)
    meta: dict = field(default_factory=dict)     # 이력에 남길 정보 (source=A, method, rect_dy_median_px, baseline_mm …)
    rectified_jpg: bytes | None = None           # 평행화 확인 그림
    distances: list = field(default_factory=list)   # [(쌍 이름, 보드까지 cm)]
    log: str = ""

    def as_dict(self) -> dict:
        return dict(ok=self.ok, reason=self.reason, npz=self.npz, report=self.report, meta=self.meta,
                    rectified_jpg=self.rectified_jpg, distances=self.distances, log=self.log)


def _run(args: list[str], cwd: Path) -> str:
    p = subprocess.run([sys.executable, *args], cwd=str(cwd), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    out = (p.stdout or "") + (p.stderr or "")
    if p.returncode != 0:
        raise RuntimeError(f"{Path(args[0]).name} 실패 (종료 코드 {p.returncode})\n{out[-2000:]}")
    return out


def _focal_change(current: dict | None, report: dict) -> float:
    try:
        f0 = float(current["K1"][0, 0])
        return abs(float(report["fx_left"]) - f0) / f0
    except (KeyError, TypeError, ValueError):
        return 0.0


def calibrate_dir(pairs_dir, *, square_mm: float, board: str = "9x6", width: int = 640, current=None,
                  keep_intrinsics: bool = False, baseline_mm: float | None = None, prev_baseline_mm: float | None = None,
                  min_pairs: int = 6, max_dy_px: float = 1.5, max_baseline_change: float = 0.10,
                  max_focal_change: float = 0.20, input_note: str = "data", script=None, work_dir=None) -> CalibResult:
    """L_NN.jpg / R_NN.jpg 가 있는 폴더로 계산 (calibration.checkerboard 와 calibrate_checkerboard 가 같이 씀).
    current: 지금 보정 (npz 바이트 또는 dict) — keep_intrinsics 일 때 렌즈 값, 초점거리 비교에 씀.
    prev_baseline_mm: 지금 보정의 카메라 간격 — 10% 넘게 바뀌면 실패 (baseline_mm 를 주면 비교 안 함)."""
    cur = npz_dict(current) if current is not None else None
    pairs_dir = Path(pairs_dir).resolve()
    log = []
    n = len(list(pairs_dir.glob("L_*.jpg")))
    if n < min_pairs:
        return CalibResult(False, f"체커보드가 잡힌 사진 쌍이 {n}개뿐 (필요 {min_pairs}개). 보드를 여러 위치·각도로 더 찍으세요")
    with (tempfile.TemporaryDirectory() if work_dir is None else _keep(work_dir)) as tmp:
        tmp = Path(tmp)
        out = tmp / "stereo_calib.npz"
        args = [str(_script(script)), "--dir", str(pairs_dir), "--board", board, "--square", str(square_mm),
                "--width", str(width), "--out", str(out), "--min-pairs", str(min_pairs)]
        if keep_intrinsics:
            if cur is None:
                return CalibResult(False, "렌즈 값 고정(keep_intrinsics)에는 지금 보정(current)이 필요합니다")
            ip = tmp / "current_intrinsics.npz"
            ip.write_bytes(npz_bytes(cur))
            args += ["--intrinsics", str(ip)]
        try:
            log.append(_run(args, tmp))
        except RuntimeError as e:
            msg = str(e)
            reason = "보정 계산(stereo_calibrate.py) 실패"
            if "일관된 쌍이 부족" in msg:
                reason = "평행화했을 때 일관된 사진 쌍이 6개 미만"
                if not keep_intrinsics:
                    reason += (" — 보드를 기울이지 않고 찍으면 렌즈 특성(초점거리)이 틀리게 계산됩니다. "
                               "보드를 30° 정도 앞뒤·좌우로 기울여 더 찍거나, --keep-intrinsics 로 지금 렌즈 값을 고정하세요")
            elif "해상도" in msg:
                reason = [ln for ln in msg.splitlines() if "해상도" in ln][0]
            return CalibResult(False, reason, log="\n".join(log + [msg]))
        report = json.loads((tmp / "stereo_calib_report.json").read_text(encoding="utf-8"))
        measured_baseline = report.get("baseline_mm")
        eff_square = square_mm
        if baseline_mm and measured_baseline:
            eff_square = round(square_mm * baseline_mm / measured_baseline, 4)
            i = args.index("--square")
            args[i + 1] = str(eff_square)
            try:
                log.append(_run(args, tmp))
            except RuntimeError as e:
                return CalibResult(False, "간격을 맞춘 두 번째 계산 실패", log="\n".join(log + [str(e)]))
            report = json.loads((tmp / "stereo_calib_report.json").read_text(encoding="utf-8"))
            report["baseline_from_photos_mm"] = measured_baseline
            report["baseline_forced_mm"] = baseline_mm
            report["square_effective_mm"] = eff_square
        npz = out.read_bytes()
        rect = tmp / "stereo_calib_rectified.jpg"
        rectified = rect.read_bytes() if rect.exists() else None

    dy = report.get("rect_dy_median_px")
    used = len(report.get("pairs_used") or [])
    reason = ""
    if dy is None or dy > max_dy_px:
        reason = f"평행화 세로 어긋남 {dy}px 가 기준 {max_dy_px}px 보다 큼 → 보드가 흔들렸거나 초점이 안 맞음. 다시 촬영"
    elif used < min_pairs:
        reason = f"쓸 수 있는 쌍이 {used}개 (필요 {min_pairs}개)"
    elif not keep_intrinsics and _focal_change(cur, report) > max_focal_change:
        reason = (f"새로 계산한 초점거리 {report.get('fx_left')}px 가 지금 보정과 {_focal_change(cur, report):.0%} 다름 → "
                  f"보드를 기울여 찍지 않아 렌즈 특성이 틀렸을 가능성. 기울인 사진을 더 찍거나 --keep-intrinsics 를 쓰세요")
    elif baseline_mm is None and prev_baseline_mm:
        pb = prev_baseline_mm
        if abs(report["baseline_mm"] - pb) / pb > max_baseline_change:
            reason = (f"카메라 간격이 {pb}mm → {report['baseline_mm']}mm 로 {max_baseline_change:.0%} 넘게 바뀜. "
                      f"카메라를 옮겼다면 맞는 값이니 --force 로 저장하세요")
    meta = dict(source="A", method=report.get("method"), rect_dy_median_px=dy, pairs_used=used,
                stereo_rms_px=report.get("stereo_rms_px"), square_mm=square_mm, board=board,
                baseline_mm=report.get("baseline_mm"),
                **({"baseline_from_photos_mm": measured_baseline, "baseline_forced_mm": baseline_mm,
                    "square_effective_mm": eff_square} if baseline_mm else {}),
                swapped_lr=report.get("swapped_lr"), note="체커보드 재보정",
                intrinsics="지금 보정 값 고정" if keep_intrinsics else "새로 계산", input=input_note)
    if reason:
        return CalibResult(False, reason, None, report, meta, rectified, log="\n".join(log))
    return CalibResult(True, "성공", npz, report, meta, rectified, log="\n".join(log))


class _keep:
    """work_dir 를 주면 지우지 않고 그 폴더를 씀 (이 PC 화면에서 결과 폴더 확인용)."""

    def __init__(self, d):
        self.d = Path(d)

    def __enter__(self):
        self.d.mkdir(parents=True, exist_ok=True)
        return str(self.d)

    def __exit__(self, *a):
        return False


def _write_pairs(pairs, folder: Path) -> list[str]:
    """[(L, R)] 또는 [(이름, L, R)] (바이트 또는 BGR 배열) → L_NN.jpg / R_NN.jpg. 반환: 쌍 이름."""
    folder.mkdir(parents=True, exist_ok=True)
    names = []
    for i, p in enumerate(pairs, 1):
        name, L, R = (p if len(p) == 3 else (f"{i:02d}", *p))
        for side, im in (("L", L), ("R", R)):
            dst = folder / f"{side}_{i:02d}.jpg"
            if isinstance(im, np.ndarray):
                dst.write_bytes(cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tobytes())
            else:
                dst.write_bytes(bytes(im))
        names.append(str(name))
    return names


def calibrate_checkerboard(pairs, *, square_mm: float, board: str = "9x6", width: int = 640, current=None,
                           keep_intrinsics: bool = False, baseline_mm: float | None = None,
                           prev_baseline_mm: float | None = None, min_pairs: int = 6, max_dy_px: float = 1.5,
                           max_baseline_change: float = 0.10, max_focal_change: float = 0.20,
                           with_distances: bool = True, input_note: str = "data", script=None) -> CalibResult:
    """체커보드 사진 쌍 → 보정 결과 (저장하지 않음).
    pairs: [(L, R)] 또는 [(이름, L, R)], 사진은 JPEG/PNG 바이트 또는 BGR 배열. L = 스테레오 왼쪽 카메라
           (좌우가 반대여도 원본 도구가 간격 부호로 알아서 바꿈).
    current: 지금 보정 npz 바이트 (렌즈 값 고정 · 초점거리 비교). prev_baseline_mm: 지금 보정 카메라 간격.
    baseline_mm: 자로 잰 카메라 간격(mm)을 주면 그 값이 되도록 칸 크기를 비례로 바꿔 한 번 더 계산.
    반환 CalibResult — 성공이면 npz(바이트) · meta 를 저장소에 넣으면 됨 (history_entry 로 이력 항목)."""
    with tempfile.TemporaryDirectory() as tmp:
        pdir = Path(tmp) / "pairs"
        _write_pairs(pairs, pdir)
        r = calibrate_dir(pdir, square_mm=square_mm, board=board, width=width, current=current,
                          keep_intrinsics=keep_intrinsics, baseline_mm=baseline_mm, prev_baseline_mm=prev_baseline_mm,
                          min_pairs=min_pairs, max_dy_px=max_dy_px, max_baseline_change=max_baseline_change,
                          max_focal_change=max_focal_change, input_note=input_note, script=script)
        if r.npz is not None and with_distances:
            r.distances = board_distances_dir(npz_dict(r.npz), pdir, board)
    return r


def calibrate_checkerboard_tape(pairs, tape_cm: float, **kw) -> tuple[CalibResult, dict]:
    """줄자로 잰 카메라 → 바닥 거리에 맞춰 A: 1차 계산(사진 간격) → 바닥 보드(가장 먼 보드) 거리 → 간격을 비례로 정해 2차 계산.
    kw 는 calibrate_checkerboard 와 같음 (baseline_mm 제외). 반환: (2차 결과, {first_npz, baseline_photo_mm, floor_cm_photo, baseline_mm})."""
    kw = {k: v for k, v in kw.items() if k not in ("baseline_mm", "with_distances")}
    first = dict(kw, max_baseline_change=1e9)
    r1 = calibrate_checkerboard(pairs, baseline_mm=None, with_distances=True, **first)
    if not r1.ok:
        return r1, {}
    if not r1.distances:
        return CalibResult(False, "1차 보정으로 보드 거리를 잴 수 없습니다 (보드가 잡힌 쌍이 없음)", None, r1.report,
                           log=r1.log), {}
    floor = max(d for _, d in r1.distances)
    b0 = float(r1.report["baseline_mm"])
    target = round(b0 * tape_cm / floor, 2)
    r2 = calibrate_checkerboard(pairs, baseline_mm=target, with_distances=True, **kw)
    return r2, dict(first_npz=r1.npz, baseline_photo_mm=b0, floor_cm_photo=floor, baseline_mm=target)


def pairs_from_zip(zip_bytes: bytes, serials: dict | None = None, left: str = "CL", right: str = "CR") -> tuple[list, dict]:
    """체커보드 사진 ZIP 바이트 → ([(이름, L 바이트, R 바이트)], {summary, n, unmatched, unknown}).
    serials = {카메라 이름: SN} (예 {"CL": "CUBE001-C1", "CR": "CUBE001-C2"}), left/right = 스테레오 왼쪽/오른쪽 카메라 이름."""
    from crop_monitor.calibration.zip_pairs import extract

    with tempfile.TemporaryDirectory() as tmp:
        zp = Path(tmp) / "upload.zip"
        zp.write_bytes(bytes(zip_bytes))
        res = extract(zp, Path(tmp) / "pairs", serials=serials or {"CL": "CUBE001-C1", "CR": "CUBE001-C2"},
                      left=left, right=right)
        out = []
        for k, a, b, _m in res.pairs:
            L = (Path(tmp) / "pairs" / f"L_{k:02d}.jpg").read_bytes()
            R = (Path(tmp) / "pairs" / f"R_{k:02d}.jpg").read_bytes()
            out.append((f"{a} | {b}", L, R))
    return out, dict(summary=res.summary(), n=res.n, unmatched=list(res.unmatched), unknown=list(res.unknown))


# ── 보드까지 거리 ──────────────────────────────────────────────
def _board_distance(c: dict, L, R, board: str) -> float | None:
    bw, bh = (int(v) for v in board.lower().split("x"))
    size = tuple(int(v) for v in c["size"])
    pts = []
    for im in (L, R):
        if not isinstance(im, np.ndarray):
            im = cv2.imdecode(np.frombuffer(bytes(im), np.uint8), cv2.IMREAD_GRAYSCALE)
        elif im.ndim == 3:
            im = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
        im = cv2.resize(im, size, interpolation=cv2.INTER_AREA)
        ok, cr = cv2.findChessboardCorners(im, (bw, bh))
        if not ok:
            return None
        pts.append(cv2.cornerSubPix(im, cr, (5, 5), (-1, -1), (3, 30, 1e-3)))
    uL = cv2.undistortPoints(pts[0], c["K1"], c["D1"], R=c["R1"], P=c["P1"]).reshape(-1, 2)
    uR = cv2.undistortPoints(pts[1], c["K2"], c["D2"], R=c["R2"], P=c["P2"]).reshape(-1, 2)
    X = cv2.triangulatePoints(c["P1"], c["P2"], uL.T, uR.T)
    X = (X[:3] / X[3]).T
    Xc = (np.asarray(c["R1"]).T @ X.T).T                 # 정렬 회전을 되돌려 왼쪽 카메라 좌표로
    return round(float(np.median(Xc[:, 2])) / 10, 1)


def board_distances(calib, pairs, board: str = "9x6") -> list[tuple[str, float]]:
    """쌍마다 체커보드까지의 거리(cm, 왼쪽 카메라 기준, 코너 중앙값). 보드가 안 잡힌 쌍은 뺌.
    calib: npz 바이트 또는 dict. pairs: [(L, R)] 또는 [(이름, L, R)]. 바닥에 놓은 보드 = 가장 먼 값."""
    c = npz_dict(calib)
    out = []
    for i, p in enumerate(pairs, 1):
        name, L, R = (p if len(p) == 3 else (f"{i:02d}", *p))
        d = _board_distance(c, L, R, board)
        if d is not None:
            out.append((str(name), d))
    return out


def board_distances_dir(c: dict, pairs_dir, board: str = "9x6", limit: int | None = None) -> list[tuple[str, float]]:
    """L_NN.jpg / R_NN.jpg 폴더 버전 (쌍 이름 = NN)."""
    out = []
    for lp in sorted(Path(pairs_dir).glob("L_*.jpg"))[:limit]:
        rp = lp.with_name("R" + lp.name[1:])
        if not rp.exists():
            continue
        d = _board_distance(c, np.fromfile(str(lp), np.uint8).tobytes(), np.fromfile(str(rp), np.uint8).tobytes(), board)
        if d is not None:
            out.append((lp.stem[2:], d))
    return out
