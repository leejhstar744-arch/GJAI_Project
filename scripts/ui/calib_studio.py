"""보정 스튜디오 — 구멍 위치(원 끌기 · 격자 값)와 식물 위치 표(O/X)를 사진 위에서 고치고 저장.

    uv run --extra ui streamlit run scripts/ui/calib_studio.py

    브라우저 http://localhost:8501 (이 PC 에서만). 저장하면 다음 실행부터 파이프라인이 그 값을 씀
    - 구멍 위치 : config/rose/holes_CL.yaml · holes_CR.yaml (growth.yaml 의 holes_file)
    - 식물 위치 : config/rose/growth.yaml 의 layout.plants (다른 줄 · 주석은 그대로)
    이전 파일은 .bak 으로 백업. Claude 로 다듬기는 카메라마다 요청 3번 (요금).
"""

from __future__ import annotations

import base64
import time
from pathlib import Path

import cv2
import numpy as np
import streamlit as st
import streamlit.components.v1 as components

from crop_monitor.modules.rose_growth.rose_pipeline.config import load_config
from crop_monitor.modules.rose_growth.rose_pipeline.hole_finder import HoleFinder
from crop_monitor.nodes.preprocess import read_image
from crop_monitor.registry import PROJECT_ROOT
from crop_monitor.ui import cell_editor as ce

CONFIG = "config/rose/growth.yaml"
SHOW_W = 960
_drag = components.declare_component("drag_holes", path=str(Path(ce.__file__).with_name("drag_holes")))
_grid = components.declare_component("plant_grid", path=str(Path(ce.__file__).with_name("plant_grid")))

st.set_page_config(page_title="보정 스튜디오", layout="wide")


# ── 데이터 ───────────────────────────────────────────────────
def load_cfg():
    return load_config(CONFIG)


def photo_sources() -> dict:
    """{보여 줄 이름: {카메라: 경로}}"""
    out = {}
    runs = sorted((PROJECT_ROOT / "out" / "run").glob("*/input_CL.jpg"), reverse=True)
    for p in runs:
        if p.with_name("input_CR.jpg").exists():
            out[f"실행 결과 {p.parent.name}"] = {"CL": p, "CR": p.with_name("input_CR.jpg")}
    s = PROJECT_ROOT / "data" / "samples"
    for name, pat in (("샘플 12/1 (CL3 · CR3)", "{}3.jpg"), ("샘플 11/27 (CL2 · CR2)", "{}2.jpg"),
                      ("샘플 11/27 (CL1 · CR1)", "{}1.jpg"), ("샘플 rose", "rose_{}.jpg")):
        if (s / pat.format("CL")).exists():
            out[name] = {"CL": s / pat.format("CL"), "CR": s / pat.format("CR")}
    return out


def init_state(images: dict, cfg: dict, key: str):
    """사진(또는 설정)이 바뀌면 편집 상태를 저장된 값으로 다시 시작."""
    if st.session_state.get("src_key") == key:
        return
    rows, cols = cfg["layout"]["rows"], cfg["layout"]["cols"]
    st.session_state.src_key = key
    st.session_state.images = images
    st.session_state.grids = {cam: ce.grid_from_holes(cfg["holes"][cam], rows, cols, img.shape[1::-1])
                              for cam, img in images.items() if cam in cfg["holes"]}
    st.session_state.plants = ce.plants_dict(cfg["layout"]["plants"], rows, cols)
    st.session_state.saved_plants = dict(st.session_state.plants)
    st.session_state.saved_holes = {cam: dict(cfg["holes"][cam]) for cam in st.session_state.grids}
    st.session_state.setdefault("gver", {})
    st.session_state.setdefault("last_seq", {})   # 지우지 않음: 끌기 부품이 마지막 사건을 계속 돌려주므로 다시 적용되지 않게
    for c in st.session_state.grids:
        bump(c)                                    # 격자 숫자 칸도 저장된 값으로
    st.session_state.msg = []


def bump(cam: str):
    """코드가 격자를 바꿨을 때 숫자 칸을 새로 만들게 판 번호를 올림 (Streamlit 은 같은 키의 숫자 칸 값을 기억함)."""
    gv = st.session_state.setdefault("gver", {})
    gv[cam] = gv.get(cam, 0) + 1


def b64jpg(img) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])[1]).decode()


# ── 화면 ─────────────────────────────────────────────────────
cfg = load_cfg()
rows, cols = cfg["layout"]["rows"], cfg["layout"]["cols"]
radius_ratio = cfg.get("radius_ratio", 0.25)
pres = cfg.get("presence", {})
empty_ratio = pres.get("empty_ratio", 0.275)

st.title("보정 스튜디오")
st.markdown("**트레이 칸 · 카메라 · 높이** — 구멍 위치 맞추기, 식물 O/X, 높이 모듈 켜기 · 끄기, 높이 보정 A")
st.caption(f"구멍 위치 모드: holes_auto.mode = {cfg.get('holes_auto', {}).get('mode')} · "
           f"식물 위치: presence.method = {pres.get('method')} · 저장하면 다음 실행부터 적용")

with st.sidebar:
    st.header("사진")
    srcs = photo_sources()
    choice = st.selectbox("사진 고르기", list(srcs) + ["카메라 서버 최신 사진"])
    if choice == "카메라 서버 최신 사진":
        if st.button("최신 사진 받기") or not st.session_state.get("api_tried"):
            try:
                from crop_monitor.camera_api import latest_pairs
                p = latest_pairs(1)[0]
                st.session_state.api_images = p["images"]
                st.session_state.api_key = f"api {p['pair_id']}"
                st.session_state.api_taken = p["taken_at"]
            except Exception as e:  # 토큰 · 네트워크 문제는 화면에 알림
                st.error(f"사진을 받지 못했습니다: {type(e).__name__}: {e}")
            st.session_state.api_tried = True
        if "api_images" not in st.session_state:
            st.info("왼쪽 '최신 사진 받기' 를 누르거나 다른 사진을 고르세요")
            st.stop()
        images, key = st.session_state.api_images, st.session_state.api_key
        st.caption(f"촬영 {st.session_state.api_taken}")
    else:
        images = {cam: read_image(str(p)) for cam, p in srcs[choice].items()}
        key = choice
    if st.button("저장된 값으로 다시 시작"):
        st.session_state.src_key = None
    init_state(images, cfg, key)

    st.header("편집할 카메라")
    cam = st.radio("카메라", list(st.session_state.grids), horizontal=True, label_visibility="collapsed")
    g = st.session_state.grids[cam]
    img = st.session_state.images[cam]
    H, W = img.shape[:2]

    st.header("격자")
    gv = st.session_state.gver.setdefault(cam, 0)
    c1, c2 = st.columns(2)
    g.cx = c1.number_input("가운데 x (px)", value=float(g.cx), step=2.0, format="%.1f", key=f"cx_{cam}_{key}_{gv}")
    g.cy = c2.number_input("가운데 y (px)", value=float(g.cy), step=2.0, format="%.1f", key=f"cy_{cam}_{key}_{gv}")
    g.px = c1.number_input("가로 간격 (px)", value=float(g.px), step=1.0, format="%.1f", key=f"px_{cam}_{key}_{gv}")
    g.py = c2.number_input("세로 간격 (px)", value=float(g.py), step=1.0, format="%.1f", key=f"py_{cam}_{key}_{gv}")
    rot = st.number_input("회전 (°)", value=float(np.degrees(g.theta)), step=0.2, format="%.2f", key=f"rot_{cam}_{key}_{gv}")
    g.theta = float(np.radians(rot))
    if g.offsets:
        st.caption(f"칸별 미세 이동 {len(g.offsets)}칸: " + ", ".join(g.offsets))
    b1, b2 = st.columns(2)
    if b1.button("칸별 이동 지우기"):
        g.offsets = {}
        st.rerun()
    if b2.button("저장된 위치로"):
        st.session_state.grids[cam] = ce.grid_from_holes(st.session_state.saved_holes[cam], rows, cols, (W, H))
        bump(cam)
        st.rerun()

    st.header("자동으로 맞추기")
    if st.button("밝기로 자동 찾기 (요금 없음)"):
        fit = HoleFinder(rows=rows, cols=cols, **(cfg.get("holes_auto") or {})).find(img, prior=st.session_state.saved_holes[cam])
        st.session_state.grids[cam] = ce.Grid(*fit.params)
        bump(cam)
        st.session_state.msg = [f"{cam} 밝기 찾기: 점수 {fit.score:.2f} {'성공' if fit.ok else '실패 (기준 미만)'} — 확인 후 저장하세요"]
        st.rerun()
    ok_cost = st.checkbox("Claude 요금 확인 (카메라마다 요청 3번)")
    if st.button("Claude 로 다듬기 (find_holes --vlm)"):
        if not ok_cost:
            st.warning("요금이 드는 작업입니다. 위 확인을 체크하세요")
        else:
            import anthropic

            from crop_monitor.keys import read_key
            from crop_monitor.modules.rose_growth.rose_pipeline.hole_vlm import VlmHoleRefiner
            k = read_key()
            if k is None:
                st.error("Claude API 키가 없습니다 (secrets/ANTHROPIC_API_KEY)")
            else:
                vc = dict(cfg.get("holes_vlm") or {})
                ref = VlmHoleRefiner(anthropic.Anthropic(api_key=k), model=vc.get("model", "claude-opus-5-5"),
                                     effort=vc.get("effort", "medium"), rows=rows, cols=cols,
                                     image_width=vc.get("image_width", 960), max_tokens=vc.get("max_tokens", 1500))
                with st.spinner(f"{cam}: Claude 가 후보를 고르는 중 (3단계)…"):
                    try:
                        start = ce.Grid(g.cx, g.cy, g.px, g.py, g.theta)
                        r = ref.refine(img, start.params)
                        st.session_state.grids[cam] = ce.Grid(*r.params)
                        bump(cam)
                        hints = " / ".join(s["answer"]["offset_hint"] for s in r.steps)
                        st.session_state.msg = [f"{cam} Claude 다듬기: 고른 후보 {[s['pick'] for s in r.steps]}, "
                                                f"요청 {r.usage['requests']}번 · 입력 토큰 {r.usage['input_tokens']} · "
                                                f"남은 어긋남 의견: {hints} — 확인 후 저장하세요"]
                    except Exception as e:
                        st.session_state.msg = [f"Claude 다듬기 실패: {type(e).__name__}: {e}"]
                st.rerun()

for m in st.session_state.get("msg", []):
    st.info(m)

# 지금 위치 · 점수
holes = {c: ce.holes_from_grid(gr, rows, cols, st.session_state.images[c].shape[1::-1])
         for c, gr in st.session_state.grids.items()}
scores = {c: ce.presence_scores(st.session_state.images[c], holes[c], pres, radius_ratio) for c in holes}
avg = {cid: float(np.mean([scores[c][cid] for c in scores if cid in scores[c]])) for cid in ce.cells(rows, cols)}
plants = st.session_state.plants

left, right = st.columns([3, 2])
with left:
    s = SHOW_W / W
    from crop_monitor.modules.rose_growth.rose_pipeline.layout import camera_holes
    hs = camera_holes(holes[cam], img.shape, radius_ratio)
    pts = [dict(id=cid, x=float(h.center[0] * s), y=float(h.center[1] * s), r=float(h.radius * s),
                pr=float(0.42 * h.spacing * s),
                plant=bool(plants.get(cid)), warn=bool((avg[cid] < empty_ratio) != bool(plants.get(cid))),
                label=f"{cid} {'O' if plants.get(cid) else 'X'} {scores[cam][cid]:.2f}") for cid, h in hs.items()]
    show = cv2.resize(img, (SHOW_W, int(H * s)), interpolation=cv2.INTER_AREA)
    nonce = f"{key}|{cam}"
    ev = _drag(image=b64jpg(show), width=SHOW_W, height=int(H * s), points=pts, selected=None, nonce=nonce,
               key=f"drag_{nonce}", default=None)
    if ev and ev.get("nonce") == nonce and ev.get("seq", 0) > st.session_state.last_seq.get(nonce, 0):
        st.session_state.last_seq[nonce] = ev["seq"]
        if ev["kind"] == "toggle":
            plants[ev["cell"]] = not plants.get(ev["cell"])
        elif ev["kind"] == "move":
            o = g.offsets.get(ev["cell"], [0.0, 0.0])
            g.offsets[ev["cell"]] = [round(o[0] + ev["dx"] / s, 1), round(o[1] + ev["dy"] / s, 1)]
        elif ev["kind"] == "grid":
            g.cx += ev["dx"] / s
            g.cy += ev["dy"] / s
            bump(cam)
        st.rerun()
    st.caption("큰 얇은 원 = 화분 크기 참고 · 작은 원 = 빈 화분 사진 판단 영역 · 주황 테두리 = 사진 판단과 표가 다름 · "
               "숫자 = 어두운 픽셀 비율 (기준 " + f"{empty_ratio})")
    other = [c for c in holes if c != cam]
    if other:
        o = other[0]
        st.image(cv2.cvtColor(ce.draw(st.session_state.images[o], holes[o], plants, scores[o], empty_ratio, radius_ratio,
                                      width=SHOW_W), cv2.COLOR_BGR2RGB), caption=f"{o} (보기만 — 편집하려면 왼쪽에서 카메라를 바꾸세요)")

with right:
    changed_plants = [cid for cid in plants if plants[cid] != st.session_state.saved_plants.get(cid)]
    with st.container(border=True):
        st.markdown("**트레이 칸 — 누르면 식물 O/X, 원은 끌어서 이동**")
        tiles = [dict(id=cid, plant=bool(plants.get(cid)), warn=bool((avg[cid] < empty_ratio) != bool(plants.get(cid))),
                      changed=cid in changed_plants,
                      tip=f"사진 판단 점수 평균 {avg[cid]:.2f} (기준 {empty_ratio} 이상이면 빈 칸)") for cid in ce.cells(rows, cols)]
        gnonce = f"grid|{key}"
        gev = _grid(cells=tiles, cols=cols, nonce=gnonce, key=f"grid_{key}", default=None)
        if gev and gev.get("nonce") == gnonce and gev.get("seq", 0) > st.session_state.last_seq.get(gnonce, 0):
            st.session_state.last_seq[gnonce] = gev["seq"]
            plants[gev["cell"]] = not plants.get(gev["cell"])
            st.rerun()
        st.divider()
        st.markdown("**변경 결과 미리보기**")
        status = "-"
        if key.startswith("실행 결과"):
            cd = srcs[key]["CL"].with_name("crop_data.json")
            if cd.exists():
                import json
                status = {"ok": "정상", "warning": "주의", "critical": "위험"}.get(
                    json.loads(cd.read_text(encoding="utf-8")).get("status"), "-")
        m1, m2, m3 = st.columns(3)
        m1.metric("식물 칸", sum(bool(v) for v in plants.values()))
        m2.metric("바뀐 칸 판정", len(changed_plants))
        m3.metric("종합 상태", status, help="고른 실행 결과의 종합 상태 (표를 바꾼 결과는 저장 뒤 다음 실행에서 반영)")

    st.subheader("바뀐 것")
    moved = {}
    for c, hn in holes.items():
        img_c = st.session_state.images[c]
        Hc, Wc = img_c.shape[:2]
        d = [np.hypot((hn[k][0] - st.session_state.saved_holes[c][k][0]) * Wc,
                      (hn[k][1] - st.session_state.saved_holes[c][k][1]) * Hc) for k in hn if k in st.session_state.saved_holes[c]]
        moved[c] = (float(np.mean(d)), float(np.max(d))) if d else (0.0, 0.0)
    for c, (mean_d, max_d) in moved.items():
        st.write(f"구멍 위치 {c}: 평균 {mean_d:.0f}px · 최대 {max_d:.0f}px 이동" if max_d >= 1 else f"구멍 위치 {c}: 그대로")
    st.write("식물 위치: " + (", ".join(f"{cid} {'X→O' if plants[cid] else 'O→X'}" for cid in changed_plants)
                              if changed_plants else "그대로"))
    st.table({"칸": list(avg), "표": ["O" if plants[c] else "X" for c in avg],
              "사진 판단": ["식물" if avg[c] < empty_ratio else "빈 칸" for c in avg],
              **{f"점수 {c}": [round(scores[c][k], 2) for k in avg] for c in scores}})

    st.subheader("저장")
    st.caption("이전 파일은 .bak 으로 백업. 다음 파이프라인 실행부터 적용")
    s1, s2 = st.columns(2)
    if s1.button("구멍 위치 저장", type="primary", disabled=all(v[1] < 1 for v in moved.values())):
        msgs = []
        for c, (mean_d, max_d) in moved.items():
            if max_d >= 1:
                path, bak = ce.write_holes(cfg, c, holes[c], note=f"사진 {key}")
                st.session_state.saved_holes[c] = dict(holes[c])
                msgs.append(f"{c} → {path.name}" + (f" (백업 {bak.name})" if bak else ""))
        st.session_state.msg = ["구멍 위치 저장: " + " · ".join(msgs)]
        st.rerun()
    if s2.button("식물 위치 표 저장", type="primary", disabled=not changed_plants):
        bak = ce.write_plants(ce.growth_yaml_path(CONFIG), plants, rows, cols)
        st.session_state.saved_plants = dict(plants)
        st.session_state.msg = [f"식물 위치 표 저장: {', '.join(changed_plants)}" + (f" (백업 {bak.name})" if bak else "")]
        st.rerun()

    st.subheader("높이 모듈")
    with st.container(border=True):
        h_saved = ce.read_height_enabled(ce.crops_yaml_path())
        h_on = st.toggle("높이 계산 켜기 (config/crops.yaml 의 height.enabled)", value=h_saved, key=f"height_on_{h_saved}")
        st.caption("끄면 파이프라인이 높이 계산 · 보정 확인 · 자동 보정(B)을 건너뛰고 보고서에 '높이 끔' 으로 나옵니다. "
                   "한 번만 바꾸려면 run.py --no-height / --height")
        if h_on != h_saved:
            st.warning(f"저장하면 다음 실행부터 높이 모듈이 {'켜집니다' if h_on else '꺼집니다'}")
        if st.button("높이 설정 저장", type="primary", disabled=h_on == h_saved):
            bak = ce.write_height_enabled(ce.crops_yaml_path(), h_on)
            st.session_state.msg = [f"높이 모듈 {'켬' if h_on else '끔'} 저장 (config/crops.yaml)" + (f", 백업 {bak.name}" if bak else "")]
            st.rerun()

# ── 높이 보정 A (체커보드 재보정): 계산 → 확인 → 적용 · 이력 · 되돌리기 (crop_monitor/ui/calib_a.py) ──
st.divider()
from crop_monitor.ui import calib_a  # noqa: E402

calib_a.render(height_on=ce.read_height_enabled(ce.crops_yaml_path()))
