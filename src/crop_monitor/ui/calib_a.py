"""보정 스튜디오 화면의 '높이 보정 A (체커보드 재보정)' 영역 — 계산 → 확인 → 적용 · 이력 · 되돌리기.

계산은 calibration/checkerboard.py (run / run_with_tape) 를 activate=False 로 불러 이력에만 저장하고,
사람이 결과(세로 어긋남 · 간격 · 바닥 보드 거리 · 평행화 그림)를 본 뒤 '적용' 을 눌러야 지금 보정으로 바뀐다.
streamlit 은 이 함수 안에서만 import (화면 없이 쓰는 코드 · 테스트에 영향 없게).
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from crop_monitor.registry import PROJECT_ROOT

SRC_API, SRC_ZIP, SRC_DIR = "카메라 서버 (촬영 시작 이후)", "ZIP 올리기", "폴더 (L_NN · R_NN)"
M_TAPE, M_BASE, M_PHOTO = "줄자 카메라 → 바닥 거리 (cm)", "카메라 간격 지정 (mm)", "사진 값 그대로"


def run_a(store, *, src: str, since=None, zip_bytes: bytes | None = None, folder: str | None = None, square: float = 24.2,
          board: str = "9x6", keep: bool = True, tape: float | None = None, base: float | None = None,
          force: bool = False, work_root: Path | None = None) -> dict:
    """A 계산 (적용하지 않음). 반환: 화면에 보일 결과 dict (ok, reason, report, id, info, dist, wd ...)."""
    from crop_monitor.calibration import checkerboard as cb

    wd = (work_root or PROJECT_ROOT / "out" / "calib_A") / datetime.now().strftime("%Y%m%d_%H%M%S")
    wd.mkdir(parents=True, exist_ok=True)
    kw = dict(square_mm=float(square), keep_intrinsics=keep, work_dir=wd)
    if src == SRC_API:
        if not since:
            return dict(ok=False, reason="촬영 시작 시각을 정하세요", report={}, id=None, info={}, dist=[], wd=str(wd), log="",
                        pairing="", tape=tape, applied=False)
        kw["since"] = since
    elif src == SRC_ZIP:
        if not zip_bytes:
            return dict(ok=False, reason="체커보드 사진 ZIP 을 올리세요", report={}, id=None, info={}, dist=[], wd=str(wd), log="",
                        pairing="", tape=tape, applied=False)
        zp = wd / "upload.zip"
        zp.write_bytes(zip_bytes)
        kw["zip_path"] = str(zp)
    else:
        p = Path(folder or "")
        kw["pairs_dir"] = str(p if p.is_absolute() else PROJECT_ROOT / p)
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
        return dict(ok=False, reason=f"{type(e).__name__}: {e}", report={}, id=None, info=info, pairing="", log="",
                    wd=str(wd), dist=[], tape=tape, applied=False)


def render(height_on: bool) -> None:
    import streamlit as st

    from crop_monitor.calibration import checkerboard as cb
    from crop_monitor.calibration.manager import get_store, set_reference
    from crop_monitor.registry import height_config, stereo_pair

    hcfg = height_config()
    store = get_store(hcfg)
    cur = store.meta() or {}
    res = st.session_state.get("a_result")
    with st.expander("높이 보정 A — 체커보드 재보정 (계산 → 확인 → 적용)", expanded=bool(res)):
        st.caption(f"지금 보정: {store.current_id()} · 간격 {cur.get('baseline_mm')}mm · 세로 어긋남 {cur.get('rect_dy_median_px')}px"
                   + ("" if height_on else " · 높이 모듈이 꺼져 있어 새 보정은 켤 때부터 쓰임"))
        a1, a2 = st.columns([1, 1])
        with a1:
            src = st.radio("체커보드 사진", [SRC_API, SRC_ZIP, SRC_DIR], key="a_src")
            since = zip_up = folder = None
            if src == SRC_API:
                if st.button("촬영 시작 — 지금 시각 기록"):
                    st.session_state.a_since = datetime.now().strftime("%Y-%m-%dT%H:%M")
                since = st.text_input("이 시각 이후 동시 촬영 사진",
                                      value=st.session_state.get("a_since", datetime.now().strftime("%Y-%m-%dT00:00")))
                st.caption("체커보드를 트레이에 놓고 위치 · 높이를 바꾸며, 30° 정도 기울인 사진도 섞어 대시보드에서 동시 촬영 15~30쌍")
            elif src == SRC_ZIP:
                zip_up = st.file_uploader("체커보드 사진 ZIP (파일 · 폴더 이름에 CL/CR · C1/C2 · L/R 표시)", type=["zip"])
            else:
                folder = st.text_input("사진 폴더 (프로젝트 폴더 기준)", value="out/calib_20261130")
            b1, b2 = st.columns(2)
            square = b1.number_input("칸 크기 (mm)", value=24.2, step=0.1, format="%.1f")
            board = b2.text_input("내부 코너 수", value="9x6")
            keep = st.checkbox("렌즈 값 고정 (보드를 기울여 찍지 않았으면 켜기)", value=True)
            mode = st.radio("거리 맞추기", [M_TAPE, M_BASE, M_PHOTO], key="a_mode")
            tape = base = None
            force = False
            if mode == M_TAPE:
                tape = st.number_input("줄자 거리 (cm)", value=58.0, step=0.5, format="%.1f",
                                       help="카메라 렌즈 → 트레이 바닥(보드를 놓은 면). 가장 먼 보드를 바닥 보드로 보고 간격을 맞춤")
            elif mode == M_BASE:
                base = st.number_input("카메라 간격 (mm)", value=float(cur.get("baseline_mm") or 36.5), step=0.1, format="%.2f")
            else:
                force = st.checkbox("간격이 이전보다 10% 넘게 바뀌어도 저장 (카메라를 옮겼을 때)")
            if st.button("A 실행 (적용 전 확인)", type="primary"):
                with st.spinner("A 계산 중 — 사진 받기 · 보드 찾기 · 보정 계산 (1~몇 분)…"):
                    st.session_state.a_result = run_a(store, src=src, since=since,
                                                      zip_bytes=zip_up.getvalue() if zip_up is not None else None,
                                                      folder=folder, square=square, board=board, keep=keep, tape=tape,
                                                      base=base, force=force)
                st.rerun()
        with a2:
            if not res:
                st.info("왼쪽에서 사진과 값을 정하고 'A 실행' 을 누르세요. 결과는 바로 적용되지 않고 여기서 확인한 뒤 적용합니다.")
            elif not res["ok"]:
                st.error("A 실패 — " + res["reason"] + " (지금 보정은 그대로)")
                if res.get("pairing"):
                    st.caption(res["pairing"])
                if res.get("log"):
                    with st.expander("계산 기록"):
                        st.code(res["log"])
            else:
                rep = res["report"]
                st.success(f"A 계산 성공 — 보정 {res['id']}" + (" (적용됨)" if res.get("applied") else " (아직 적용 전)"))
                m1, m2, m3 = st.columns(3)
                m1.metric("세로 어긋남", f"{rep.get('rect_dy_median_px')} px", help="1.5px 이하면 통과")
                photo_b = res["info"].get("baseline_photo_mm", rep.get("baseline_from_photos_mm"))
                m2.metric("카메라 간격", f"{rep.get('baseline_mm')} mm", help=f"사진 값 {photo_b}mm" if photo_b else None)
                m3.metric("사용한 쌍", len(rep.get("pairs_used") or []))
                floor = max((d for _, d in res["dist"]), default=None)
                n1, n2 = st.columns(2)
                n1.metric("바닥 보드 거리 (가장 먼 보드)", f"{floor} cm" if floor else "-",
                          delta=f"{floor - res['tape']:+.1f} cm (줄자 {res['tape']})" if floor and res.get("tape") else None,
                          delta_color="off")
                n2.metric("초점거리", f"{rep.get('fx_left')} px", help="렌즈 값 고정이면 지금 보정과 같음")
                if res["dist"]:
                    st.caption("보드 거리(cm): " + " · ".join(f"{k} {v}" for k, v in res["dist"]))
                rect = Path(res["wd"]) / "stereo_calib_rectified.jpg"
                if rect.exists():
                    st.image(str(rect), caption="평행화 확인 (가로선과 같은 높이에 같은 코너가 와야 함)")
                if res.get("applied"):
                    if st.button("거리 기준 기록 (카메라 서버 최신 사진)",
                                 help="B(자동 미세 조정)가 좌우 돌아감까지 맞추게 지금 트레이 거리를 기준으로 기록"):
                        try:
                            from crop_monitor.camera_api import latest_pairs
                            left, right = stereo_pair()
                            p = latest_pairs(1)[0]
                            cid, cm = set_reference((p["images"][left], p["images"][right]), hcfg)
                            st.session_state.msg = [f"거리 기준 {cm}cm 를 보정 {cid} 에 기록"]
                        except Exception as e:
                            st.session_state.msg = [f"거리 기준 기록 실패: {type(e).__name__}: {e}"]
                        st.rerun()
                else:
                    c1, c2 = st.columns(2)
                    if c1.button("적용 — 지금 보정으로", type="primary"):
                        cb.apply(store, res["id"], rep)
                        res["applied"] = True
                        st.session_state.msg = [f"높이 보정 A 적용: {res['id']} (이전 보정은 아래 이력에서 되돌릴 수 있음)"]
                        st.rerun()
                    if c2.button("버리기"):
                        st.session_state.a_result = None
                        st.session_state.msg = [f"A 결과를 적용하지 않았습니다 ({res['id']} 는 이력에만 남음)"]
                        st.rerun()

        st.markdown("**보정 이력 · 되돌리기**")
        hist = store.list()
        curid = store.current_id()
        st.dataframe([{"": "▶" if m["id"] == curid else "", "버전": m["id"], "출처": m.get("source"),
                       "간격(mm)": m.get("baseline_mm"), "세로 어긋남(px)": m.get("rect_dy_median_px"),
                       "거리 기준(cm)": m.get("reference_cm"), "설명": m.get("note", "")} for m in reversed(hist)],
                     hide_index=True, width="stretch")
        r1, r2 = st.columns([3, 1])
        opts = [m["id"] for m in reversed(hist) if m["id"] != curid]
        to = r1.selectbox("되돌릴 버전", opts, label_visibility="collapsed") if opts else None
        if r2.button("이 버전으로 되돌리기", disabled=not to):
            store.rollback(to)
            st.session_state.msg = [f"높이 보정을 {to} 로 되돌림"]
            st.rerun()
