"""높이 보정 A (체커보드 재보정) 한 번 계산 — 보정 스튜디오가 부름 (화면과 무관).

calibration/checkerboard.py (run / run_with_tape) 를 activate=False 로 불러 이력에만 저장한다.
사람이 결과(세로 어긋남 · 간격 · 바닥 보드 거리 · 평행화 그림)를 본 뒤 '적용' 해야 지금 보정으로 바뀜 (checkerboard.apply).
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from crop_monitor.registry import PROJECT_ROOT

SRC_API, SRC_ZIP, SRC_DIR = "api", "zip", "dir"      # 카메라 서버(촬영 시작 이후) · ZIP · 폴더(L_NN · R_NN)


def _fail(reason: str, wd: Path, tape, info=None) -> dict:
    return dict(ok=False, reason=reason, report={}, id=None, info=info or {}, pairing="", log="", wd=str(wd), dist=[],
                tape=tape, applied=False)


def run_a(store, *, src: str, since=None, zip_bytes: bytes | None = None, folder: str | None = None, square: float = 24.2,
          board: str = "9x6", keep: bool = True, tape: float | None = None, base: float | None = None,
          force: bool = False, work_root: Path | None = None) -> dict:
    """A 계산 (적용하지 않음). src = "api" | "zip" | "dir".
    거리 맞추기: tape(줄자 cm) > base(간격 mm) > 사진 값 그대로(force 면 10% 넘게 바뀌어도 저장).
    반환: {ok, reason, report, id, info, pairing, log, wd, dist [(쌍, cm)], tape, applied}."""
    from crop_monitor.calibration import checkerboard as cb

    wd = (work_root or PROJECT_ROOT / "out" / "calib_A") / datetime.now().strftime("%Y%m%d_%H%M%S")
    wd.mkdir(parents=True, exist_ok=True)
    kw = dict(square_mm=float(square), keep_intrinsics=keep, work_dir=wd)
    if src == SRC_API:
        if not since:
            return _fail("촬영 시작 시각을 정하세요", wd, tape)
        kw["since"] = since
    elif src == SRC_ZIP:
        if not zip_bytes:
            return _fail("체커보드 사진 ZIP 을 올리세요", wd, tape)
        zp = wd / "upload.zip"
        zp.write_bytes(zip_bytes)
        kw["zip_path"] = str(zp)
    elif src == SRC_DIR:
        p = Path(folder or "")
        kw["pairs_dir"] = str(p if p.is_absolute() else PROJECT_ROOT / p)
    else:
        return _fail(f"사진 출처를 알 수 없습니다: {src}", wd, tape)
    info = {}
    try:
        if tape:
            r, info = cb.run_with_tape(store, float(tape), board=board, **kw)
        else:
            r = cb.run(store, board=board, baseline_mm=float(base) if base else None, activate=False,
                       max_baseline_change=1e9 if force else 0.10, **kw)
        pdir = Path(kw.get("pairs_dir") or wd / "pairs")
        dist = cb.board_distances(store.load(r.saved_id), pdir, board) if r.ok else []
        return dict(ok=r.ok, reason=r.reason, report=r.report, id=r.saved_id, info=info, pairing=r.pairing,
                    log=(r.log or "")[-4000:], wd=str(wd), dist=dist, tape=tape, applied=False)
    except Exception as e:  # 네트워크 · 파일 문제 등은 화면에 이유로
        return _fail(f"{type(e).__name__}: {e}", wd, tape, info)
