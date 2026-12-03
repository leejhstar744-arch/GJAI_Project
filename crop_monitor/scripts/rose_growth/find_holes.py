"""사진에서 구멍(화분) 위치를 자동으로 찾아 확인 그림을 저장하고, 원하면 구멍 위치 파일을 갱신.

    uv run python scripts/rose_growth/find_holes.py --CL data/samples/CL1.jpg --CR data/samples/CR1.jpg
    uv run python scripts/rose_growth/find_holes.py --CL ... --CR ... --write          # 성공한 카메라 파일 갱신 (이전 파일은 백업)
    uv run python scripts/rose_growth/find_holes.py --CL ... --write                    # CL 파일(holes_CL.yaml)만 갱신
    uv run python scripts/rose_growth/find_holes.py --from-api --write                  # 카메라 API 의 최신 사진 쌍으로
    uv run python scripts/rose_growth/find_holes.py --from-api --vlm                    # Claude 로 다듬기 (점검용, 요금 발생)
    uv run python scripts/rose_growth/find_holes.py --from-api --vlm --write            # 다듬은 위치로 저장

--vlm: 밝기로 찾은 격자(실패하면 저장된 위치)에서 출발해 후보 격자 그림을 Claude 에게 보여 가장 잘 맞는 것을 고르게 함
       (rose_pipeline/hole_vlm.py, 카메라마다 요청 3번). 잎이 무성하거나 투명 컵 · 페트병이 있어 밝기 찾기가 어긋날 때.
       확인 그림 holes_<카메라>_vlm.jpg, 후보 그림 vlm_<카메라>/, 결과 vlm_<카메라>.json. 설정은 growth.yaml 의 holes_vlm

확인 그림: out/holes/<시각>/holes_<카메라>.jpg (빨강 = 트레이 테두리, 청록 = 구멍)
설정: config/rose/growth.yaml 의 holes_auto, 구멍 위치 파일은 holes_file (카메라별 holes_CL.yaml / holes_CR.yaml)
"""

from __future__ import annotations

import argparse
import shutil
import sys
from datetime import datetime
from pathlib import Path

import cv2

from crop_monitor.modules.rose_growth.rose_pipeline.config import holes_paths, load_config, resolve, save_holes
from crop_monitor.modules.rose_growth.rose_pipeline.hole_finder import HoleFinder, draw_fit
from crop_monitor.modules.rose_growth.rose_pipeline.hole_vlm import VlmHoleRefiner, draw_candidate
from crop_monitor.nodes.preprocess import read_image


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default="config/rose/growth.yaml")
    ap.add_argument("--CL", help="CL 카메라 사진")
    ap.add_argument("--CR", help="CR 카메라 사진")
    ap.add_argument("--from-api", action="store_true", help="카메라 API 에서 최신 사진 쌍을 받아 사용 (config/crops.yaml 의 camera_api)")
    ap.add_argument("--write", action="store_true", help="찾은 위치로 구멍 위치 파일 갱신 (카메라별 파일이면 성공한 카메라만)")
    ap.add_argument("--vlm", action="store_true", help="Claude 로 구멍 위치 다듬기 (점검용, 카메라마다 요청 3번 · 요금 발생)")
    ap.add_argument("--out", default="out/holes")
    a = ap.parse_args()

    cfg = load_config(a.config)
    if a.from_api:
        from crop_monitor.camera_api import latest_pairs
        pairs = latest_pairs(1)
        if not pairs:
            sys.exit("API 에서 동시 촬영 사진 쌍을 찾지 못했습니다")
        images = pairs[0]["images"]
        print("API 사진:", pairs[0]["taken_at"])
    else:
        paths = {k: v for k, v in (("CL", a.CL), ("CR", a.CR)) if v}
        if not paths:
            sys.exit("--CL/--CR 사진 또는 --from-api 가 필요합니다")
        images = {k: read_image(v) for k, v in paths.items()}

    auto = dict(cfg.get("holes_auto") or {})
    finder = HoleFinder(rows=cfg["layout"]["rows"], cols=cfg["layout"]["cols"], **auto)
    out = resolve(a.out) / datetime.now().strftime("%Y%m%d_%H%M%S")
    out.mkdir(parents=True, exist_ok=True)

    found, all_ok = {}, True
    for cam, img in images.items():
        fit = finder.find(img, prior=cfg["holes"].get(cam))
        found[cam] = fit
        all_ok &= fit.ok
        vis = draw_fit(img, fit, title=cam)
        s = 1280 / vis.shape[1]
        cv2.imwrite(str(out / f"holes_{cam}.jpg"), cv2.resize(vis, None, fx=s, fy=s, interpolation=cv2.INTER_AREA))
        shift = "-" if fit.shift_ratio is None else f"{fit.shift_ratio:.2f}"
        print(f"{cam}: {'성공' if fit.ok else '실패'}  점수 {fit.score:.2f}  간격 {fit.info['pitch_px']}px  "
              f"회전 {fit.info['rotation_deg']}°  저장된 위치(holes_{cam}.yaml) 대비 이동 {shift} 간격  {fit.reason}")
    if a.vlm:
        found = _refine_with_vlm(cfg, finder, images, found, out)
        all_ok = all(f.ok for f in found.values())
    print("확인 그림:", out)

    if a.write:
        paths = holes_paths(cfg)
        per_camera = None not in paths
        if not per_camera and not all_ok:
            sys.exit("실패한 카메라가 있어 holes.yaml 을 바꾸지 않았습니다 (카메라별 파일로 나누면 성공한 카메라만 저장)")
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backed = set()
        for cam, fit in found.items():
            if not fit.ok:
                print(f"{cam}: 찾기 실패 → 파일을 바꾸지 않음")
                continue
            path = paths.get(cam if per_camera else None)
            if path is None:
                print(f"{cam}: holes_file 에 이 카메라 파일이 없어 건너뜀")
                continue
            if path.exists() and path not in backed:
                backup = path.with_name(f"{path.stem}_{stamp}{path.suffix}.bak")
                shutil.copy2(path, backup)
                backed.add(path)
                print("이전 파일 백업:", backup)
            who = f"{cam} 카메라" if per_camera else "카메라별"
            header = (f"# {who} 구멍 중심 좌표 (scripts/rose_growth/find_holes.py 가 생성, {stamp})\n"
                      "# 이미지 크기 대비 정규화 좌표 [x, y]\n")
            print(f"{cam} 구멍 위치 갱신:", save_holes(cfg, cam, fit.holes, header=header))


class _Fit:
    def __init__(self, holes):
        self.ok, self.holes = True, holes


def _refine_with_vlm(cfg, finder, images, found, out):
    import json

    from crop_monitor import anthropic_gemini as anthropic  # [AWS 자동 반영] Claude → Gemini

    from crop_monitor.keys import read_key

    key = read_key()
    if key is None:
        sys.exit("--vlm 에는 Claude API 키가 필요합니다 (secrets/GEMINI_API_KEY)")
    vc = dict(cfg.get("holes_vlm") or {})
    ref = VlmHoleRefiner(anthropic.Anthropic(api_key=key), model=vc.get("model", "claude-opus-5-5"),
                         effort=vc.get("effort", "medium"), rows=cfg["layout"]["rows"], cols=cfg["layout"]["cols"],
                         image_width=vc.get("image_width", 960), max_tokens=vc.get("max_tokens", 1500))
    result, total = {}, {"requests": 0, "input_tokens": 0, "output_tokens": 0}
    for cam, img in images.items():
        fit = found[cam]
        H, W = img.shape[:2]
        if fit.ok:
            start, src = fit.params, "밝기로 찾은 격자"
        else:
            start = finder._params_from_holes(cfg["holes"].get(cam), W, H)
            src = "저장된 위치"
            if start is None:
                print(f"{cam}: 출발 격자가 없어 --vlm 을 건너뜀")
                result[cam] = fit
                continue
        d = out / f"vlm_{cam}"
        d.mkdir(exist_ok=True)
        try:
            r = ref.refine(img, start, save=lambda n, im: cv2.imwrite(str(d / f"{n}.jpg"), im))
        except Exception as e:  # 요청 실패 · 거절이면 밝기 결과 그대로
            print(f"{cam}: Claude 다듬기 실패 ({type(e).__name__}: {e}) → 밝기 결과 그대로")
            result[cam] = fit
            continue
        for k in total:
            total[k] += r.usage[k]
        cv2.imwrite(str(out / f"holes_{cam}_vlm.jpg"), draw_candidate(img, r.params, ref.rows, ref.cols, "VLM", 1280))
        (out / f"vlm_{cam}.json").write_text(json.dumps(
            {"start": src, "start_params": [float(v) for v in start], "params": [float(v) for v in r.params],
             "holes": r.holes, "steps": r.steps, "usage": r.usage}, ensure_ascii=False, indent=1), encoding="utf-8")
        hints = " / ".join(s["answer"]["offset_hint"] for s in r.steps)
        print(f"{cam}: Claude 다듬기 ({src}에서 출발) — 고른 후보 {[s['pick'] for s in r.steps]}, "
              f"남은 어긋남 의견: {hints}")
        result[cam] = _Fit(r.holes)
    print(f"Claude 요청 {total['requests']}번, 입력 토큰 {total['input_tokens']}, 출력 토큰 {total['output_tokens']}")
    return result


if __name__ == "__main__":
    main()
