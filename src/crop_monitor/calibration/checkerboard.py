"""A — 체커보드 재보정. 원본 도구(scripts/height/collect_pairs.py, stereo_calibrate.py)를 그대로 실행하고
결과를 보정 이력에 넣는다.

    1) (API) collect_pairs.py --since <시각> → 체커보드가 두 사진 모두에서 잡힌 쌍만 L_NN/R_NN 으로 저장
       또는 이미 모아 둔 폴더(--dir)를 그대로 사용
       또는 체커보드 사진 ZIP(--zip) → zip_pairs.extract 로 카메라·짝을 알아내 L_NN/R_NN 으로 풀기
    2) stereo_calibrate.py → 임시 npz + _report.json (좌우 자동 교정, 불량 쌍 제외, 교차검증 포함)
       baseline_mm 를 주면 계산된 간격이 그 값이 되도록 칸 크기를 비례로 바꿔 한 번 더 계산 (자로 잰 카메라 간격을 쓸 때)
       keep_intrinsics=True 면 --intrinsics <지금 보정> 으로 렌즈 특성을 고정하고 자세만 계산 (보드를 기울여 찍지 않았을 때)
    3) 검증: 평행화 세로 어긋남 중앙값 ≤ max_dy, 사용한 쌍 수 ≥ min_pairs, 간격이 이전과 비슷한지,
       렌즈를 새로 계산했으면 초점거리가 지금 보정과 max_focal_change(20%) 넘게 다르지 않은지
    4) 통과하면 이력에 source=A 로 저장하고 지금 보정으로 교체
"""

from __future__ import annotations

import contextlib
import json
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from crop_monitor.registry import PROJECT_ROOT

from . import geometry as geo
from .store import CalibStore

SCRIPTS = PROJECT_ROOT / "scripts" / "height"


@dataclass
class CheckerboardResult:
    ok: bool
    reason: str
    report: dict = field(default_factory=dict)
    saved_id: str | None = None
    log: str = ""
    pairing: str = ""                            # --zip 일 때 짝 맞추기 요약


def _run(args: list[str]) -> str:
    p = subprocess.run([sys.executable, *args], cwd=str(PROJECT_ROOT), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8"})
    out = (p.stdout or "") + (p.stderr or "")
    if p.returncode != 0:
        raise RuntimeError(f"{Path(args[0]).name} 실패 (종료 코드 {p.returncode})\n{out[-2000:]}")
    return out


def run(store: CalibStore, square_mm: float, board: str = "9x6", width: int = 640, pairs_dir: str | None = None,
        since: str | None = None, zip_path: str | None = None, min_pairs: int = 6, max_dy_px: float = 1.5, max_baseline_change: float = 0.10,
        activate: bool = True, keep_intrinsics: bool = False, max_focal_change: float = 0.20,
        baseline_mm: float | None = None, work_dir: str | Path | None = None) -> CheckerboardResult:
    """work_dir: 사진 쌍(pairs/) · 계산 결과를 남길 폴더 (화면에서 바닥 거리 확인용). None 이면 임시 폴더."""
    log = []
    with (contextlib.nullcontext(str(work_dir)) if work_dir else tempfile.TemporaryDirectory()) as tmp:
        tmp = Path(tmp)
        tmp.mkdir(parents=True, exist_ok=True)
        pairing = ""
        if sum(x is not None for x in (pairs_dir, since, zip_path)) > 1:
            return CheckerboardResult(False, "--dir, --since, --zip 중 하나만 쓰세요")
        if zip_path is not None:
            import zipfile
            if not Path(zip_path).is_file() or not zipfile.is_zipfile(zip_path):
                return CheckerboardResult(False, f"ZIP 파일이 없거나 ZIP 이 아닙니다: {zip_path}")
            zp = _unzip(zip_path, tmp / "pairs")
            pairing = zp.summary()
            log.append(pairing + "".join(f"\n  {k:02d} [{m}] L={a}  R={b}" for k, a, b, m in zp.pairs)
                       + "".join(f"\n  짝 없음: {n}" for n in zp.unmatched)
                       + "".join(f"\n  카메라 모름: {n}" for n in zp.unknown))
            if zp.n < min_pairs:
                hint = ""
                if zp.unknown:
                    hint = (f" 카메라를 알 수 없는 사진 {len(zp.unknown)}장 (예: {zp.unknown[0]}) — 파일·폴더 이름에 "
                            f"CL/CR, C1/C2, L/R, left/right 중 하나를 넣으세요")
                elif zp.unmatched:
                    hint = (f" 짝을 못 찾은 사진 {len(zp.unmatched)}장 (예: {zp.unmatched[0]}) — 같은 순간 사진은 카메라 표시만 "
                            f"다르고 나머지 이름이 같거나, 촬영 시각이 2초 안이어야 합니다")
                return CheckerboardResult(False, f"ZIP 에서 짝지은 사진 쌍이 {zp.n}개뿐 (필요 {min_pairs}개).{hint}",
                                          log="\n".join(log), pairing=pairing)
            pairs_dir = str(tmp / "pairs")
        elif pairs_dir is None:
            if not since:
                return CheckerboardResult(False, "--dir(체커보드 사진 폴더), --zip(사진 ZIP) 또는 --since(API 촬영 시각)가 필요합니다")
            pairs_dir = str(tmp / "pairs")
            try:
                log.append(_run([str(SCRIPTS / "collect_pairs.py"), "--since", since, "--out", pairs_dir,
                                 "--board", board, "--width", str(width)]))
            except RuntimeError as e:
                return CheckerboardResult(False, f"카메라 API 에서 사진 쌍을 모으지 못했습니다: {str(e).splitlines()[0]}",
                                          log="\n".join(log + [str(e)]), pairing=pairing)
        n = len(list(Path(pairs_dir).glob("L_*.jpg")))
        if n < min_pairs:
            return CheckerboardResult(False, f"체커보드가 잡힌 사진 쌍이 {n}개뿐 (필요 {min_pairs}개). 보드를 여러 위치·각도로 더 찍으세요",
                                      log="\n".join(log), pairing=pairing)
        out = tmp / "stereo_calib.npz"
        args = [str(SCRIPTS / "stereo_calibrate.py"), "--dir", pairs_dir, "--board", board,
                "--square", str(square_mm), "--width", str(width), "--out", str(out), "--min-pairs", str(min_pairs)]
        if keep_intrinsics:
            args += ["--intrinsics", str(store.current)]
        try:
            log.append(_run(args))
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
            return CheckerboardResult(False, reason, log="\n".join(log + [msg]), pairing=pairing)
        report = json.loads((tmp / "stereo_calib_report.json").read_text(encoding="utf-8"))
        measured_baseline = report.get("baseline_mm")
        eff_square = square_mm
        if baseline_mm and measured_baseline:
            eff_square = round(square_mm * baseline_mm / measured_baseline, 4)
            i = args.index("--square")
            args[i + 1] = str(eff_square)
            try:
                log.append(_run(args))
            except RuntimeError as e:
                return CheckerboardResult(False, "간격을 맞춘 두 번째 계산 실패", log="\n".join(log + [str(e)]), pairing=pairing)
            report = json.loads((tmp / "stereo_calib_report.json").read_text(encoding="utf-8"))
            report["baseline_from_photos_mm"] = measured_baseline
            report["baseline_forced_mm"] = baseline_mm
            report["square_effective_mm"] = eff_square
        c = geo.load(out)

        dy = report.get("rect_dy_median_px")
        used = len(report.get("pairs_used") or [])
        reason = ""
        if dy is None or dy > max_dy_px:
            reason = f"평행화 세로 어긋남 {dy}px 가 기준 {max_dy_px}px 보다 큼 → 보드가 흔들렸거나 초점이 안 맞음. 다시 촬영"
        elif used < min_pairs:
            reason = f"쓸 수 있는 쌍이 {used}개 (필요 {min_pairs}개)"
        elif not keep_intrinsics and _focal_change(store, report) > max_focal_change:
            reason = (f"새로 계산한 초점거리 {report.get('fx_left')}px 가 지금 보정과 {_focal_change(store, report):.0%} 다름 → "
                      f"보드를 기울여 찍지 않아 렌즈 특성이 틀렸을 가능성. 기울인 사진을 더 찍거나 --keep-intrinsics 를 쓰세요")
        elif baseline_mm is None:
            prev = store.meta() or {}
            pb = prev.get("baseline_mm")
            if pb and abs(report["baseline_mm"] - pb) / pb > max_baseline_change:
                reason = (f"카메라 간격이 {pb}mm → {report['baseline_mm']}mm 로 {max_baseline_change:.0%} 넘게 바뀜. "
                          f"카메라를 옮겼다면 맞는 값이니 --force 로 저장하세요")
        if reason:
            return CheckerboardResult(False, reason, report, log="\n".join(log), pairing=pairing)

        meta = dict(source="A", method=report.get("method"), rect_dy_median_px=dy, pairs_used=used,
                    stereo_rms_px=report.get("stereo_rms_px"), square_mm=square_mm, board=board,
                    baseline_mm=report.get("baseline_mm"),
                    **({"baseline_from_photos_mm": measured_baseline, "baseline_forced_mm": baseline_mm,
                        "square_effective_mm": eff_square} if baseline_mm else {}),
                    swapped_lr=report.get("swapped_lr"), note="체커보드 재보정",
                    intrinsics="지금 보정 값 고정" if keep_intrinsics else "새로 계산",
                    input=("zip: " + Path(zip_path).name) if zip_path else ("api since " + since) if since else "dir")
        cid = store.save(c, meta, activate=activate)
        # 원본 도구 보고서도 지금 보정 옆에 둠 (사용 설명서·진행정리와 같은 위치)
        if activate:
            (store.current.with_name(store.current.stem + "_report.json")).write_text(
                json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        return CheckerboardResult(True, "성공", report, cid, "\n".join(log), pairing)


def _focal_change(store: CalibStore, report: dict) -> float:
    try:
        f0 = float(geo.load(store.current)["K1"][0, 0])
        return abs(float(report["fx_left"]) - f0) / f0
    except (KeyError, TypeError, ValueError, OSError):
        return 0.0


def _unzip(zip_path: str, out: Path):
    from crop_monitor.registry import _raw, stereo_pair

    from .zip_pairs import extract

    left, right = stereo_pair()
    serials = dict((_raw().get("camera_api") or {}).get("serials") or {"CL": "CUBE001-C1", "CR": "CUBE001-C2"})
    return extract(zip_path, out, serials=serials, left=left, right=right)


def baseline_mm(c: dict) -> float:
    return float(np.linalg.norm(geo.pose(c)[1]))


def board_distances(c: dict, pairs_dir: str | Path, board: str = "9x6", limit: int | None = None) -> list[tuple[str, float]]:
    """사진 쌍마다 체커보드까지의 거리(cm, 왼쪽 카메라 기준, 코너 중앙값). 보드가 안 잡힌 쌍은 뺌.
    바닥에 놓은 보드 = 가장 먼 값 → 줄자로 잰 카메라 → 바닥 거리와 비교."""
    import cv2

    bw, bh = (int(v) for v in board.lower().split("x"))
    size = tuple(int(v) for v in c["size"])
    out = []
    for lp in sorted(Path(pairs_dir).glob("L_*.jpg"))[:limit]:
        rp = lp.with_name("R" + lp.name[1:])
        if not rp.exists():
            continue
        pts = []
        for p in (lp, rp):
            im = cv2.imdecode(np.fromfile(str(p), np.uint8), cv2.IMREAD_GRAYSCALE)
            im = cv2.resize(im, size, interpolation=cv2.INTER_AREA)
            ok, cr = cv2.findChessboardCorners(im, (bw, bh))
            if not ok:
                break
            pts.append(cv2.cornerSubPix(im, cr, (5, 5), (-1, -1), (3, 30, 1e-3)))
        if len(pts) < 2:
            continue
        uL = cv2.undistortPoints(pts[0], c["K1"], c["D1"], R=c["R1"], P=c["P1"]).reshape(-1, 2)
        uR = cv2.undistortPoints(pts[1], c["K2"], c["D2"], R=c["R2"], P=c["P2"]).reshape(-1, 2)
        X = cv2.triangulatePoints(c["P1"], c["P2"], uL.T, uR.T)
        X = (X[:3] / X[3]).T
        Xc = (np.asarray(c["R1"]).T @ X.T).T                 # 정렬 회전을 되돌려 왼쪽 카메라 좌표로
        out.append((lp.stem[2:], round(float(np.median(Xc[:, 2])) / 10, 1)))
    return out


def run_with_tape(store: CalibStore, tape_cm: float, board: str = "9x6", **kw) -> tuple[CheckerboardResult, dict]:
    """줄자로 잰 카메라 → 바닥 거리에 맞춰 A: 1차 계산(사진 간격) → 바닥 보드(가장 먼 보드) 거리 → 간격을 비례로 정해 2차 계산.
    반환: (2차 결과, 정보 {first_id, baseline_photo_mm, floor_cm_photo, baseline_mm}). 1차가 실패하면 1차 결과."""
    kw = dict(kw, activate=False, baseline_mm=None)
    r1 = run(store, board=board, max_baseline_change=1e9, **kw)
    if not r1.ok:
        return r1, {}
    pairs = Path(kw["work_dir"]) / "pairs" if kw.get("work_dir") and not kw.get("pairs_dir") else Path(kw.get("pairs_dir") or "")
    dist = board_distances(store.load(r1.saved_id), pairs, board)
    store.update_meta(r1.saved_id, note="줄자 맞춤 1차 계산 (사진 간격, 사용 안 함)")
    if not dist:
        return CheckerboardResult(False, "1차 보정으로 보드 거리를 잴 수 없습니다 (보드가 잡힌 쌍이 없음)", r1.report,
                                  log=r1.log, pairing=r1.pairing), {}
    floor = max(d for _, d in dist)
    b0 = float(r1.report["baseline_mm"])
    target = round(b0 * tape_cm / floor, 2)
    kw2 = {k: v for k, v in kw.items() if k not in ("baseline_mm", "since", "zip_path", "pairs_dir")}
    r2 = run(store, board=board, baseline_mm=target, pairs_dir=str(pairs), **kw2)   # 1차에서 모은 사진을 그대로 (다시 받지 않음)
    return r2, dict(first_id=r1.saved_id, baseline_photo_mm=b0, floor_cm_photo=floor, baseline_mm=target)


def apply(store: CalibStore, cid: str, report: dict | None = None) -> None:
    """이력의 보정을 지금 보정으로 교체 (+ 원본 도구 보고서를 지금 보정 옆에)."""
    store.activate(cid)
    if report:
        (store.current.with_name(store.current.stem + "_report.json")).write_text(
            json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
