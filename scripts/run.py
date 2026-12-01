"""파이프라인 실행.

사용 예:
  uv run python scripts/run.py --crop A --CL data/samples/rose_CL.jpg --CR data/samples/rose_CR.jpg
  uv run python scripts/run.py --crop A --CL ... --CR ... --out out/run1   # 시각화·JSON·보고서 저장
  uv run python scripts/run.py --crop A --from-api --out out/run           # 카메라 API 의 최신 동시 촬영 쌍
  uv run python scripts/run.py --crop A --from-api --since 2026-11-29T10:00
  uv run python scripts/run.py --crop A --from-api --no-height             # 이번만 높이 모듈 끄기 (기본은 height.enabled)

카메라 이름은 생장 단계 모듈(config/rose/growth.yaml 의 holes_file)과 같음. 스테레오 좌우는 config/crops.yaml 의 cameras 에서 정함
--from-api 는 config/crops.yaml 의 camera_api(서버 주소, 큐브, 카메라 SN ↔ CL/CR)를 쓰고,
받은 사진은 결과 폴더(--out 이 없으면 out/api_inputs/)에 input_CL.jpg / input_CR.jpg 로 남김
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from crop_monitor import build_graph
from crop_monitor.registry import PROJECT_ROOT


def _jsonable(o):
    import numpy as np

    if isinstance(o, np.ndarray):
        return None  # 마스크 등 배열은 JSON 에서 뺌
    if isinstance(o, (np.integer, np.floating)):
        return o.item()
    if isinstance(o, tuple):
        return list(o)
    raise TypeError(type(o))


def _images_from_api(since: str, save_dir: Path) -> dict[str, str]:
    """API 에서 최신 동시 촬영 쌍을 받아 save_dir 에 저장하고 {카메라 이름: 경로} 반환."""
    import cv2

    from crop_monitor.camera_api import latest_pairs

    try:
        pairs = latest_pairs(1, since=since or "")
    except Exception as e:  # 네트워크·인증 오류
        sys.exit(f"카메라 API 에서 사진을 받지 못했습니다: {e}")
    if not pairs:
        sys.exit("카메라 API 에서 동시 촬영 사진 쌍을 찾지 못했습니다" + (f" ({since} 이후)" if since else " (최근 3일)"))
    p = pairs[0]
    save_dir.mkdir(parents=True, exist_ok=True)
    paths = {}
    for cam, img in p["images"].items():
        path = save_dir / f"input_{cam}.jpg"
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 95])
        if not ok:
            sys.exit(f"{cam} 사진을 저장하지 못했습니다")
        buf.tofile(str(path))  # 한글 경로도 저장되도록
        paths[cam] = str(path)
    (save_dir / "input_api.json").write_text(
        json.dumps({"pair_id": p["pair_id"], "taken_at": p["taken_at"]}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"API 사진: {p['taken_at']} (쌍 {p['pair_id']}) → {save_dir}")
    return paths


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--crop", required=True, help="작물 ID (config/crops.yaml)")
    ap.add_argument("--CL", help="CL 카메라 이미지")
    ap.add_argument("--CR", help="CR 카메라 이미지")
    ap.add_argument("--from-api", action="store_true",
                    help="카메라 API 에서 최신 동시 촬영 사진 쌍을 받아 사용 (config/crops.yaml 의 camera_api)")
    ap.add_argument("--since", default="", help="--from-api 일 때 이 시각 이후 사진만 (예 2026-11-29T10:00)")
    ap.add_argument("--out", type=Path, help="결과 폴더 (생략하면 저장 안 함)")
    hg = ap.add_mutually_exclusive_group()
    hg.add_argument("--no-height", dest="height", action="store_false", default=None,
                    help="이번 실행만 높이 모듈 끄기 (기본: config/crops.yaml 의 height.enabled)")
    hg.add_argument("--height", dest="height", action="store_true", help="이번 실행만 높이 모듈 켜기")
    args = ap.parse_args()

    if args.from_api and (args.CL or args.CR):
        ap.error("--from-api 와 --CL/--CR 는 함께 쓸 수 없습니다")
    if not args.from_api and not (args.CL and args.CR):
        ap.error("--CL 과 --CR 사진, 또는 --from-api 가 필요합니다")
    if args.since and not args.from_api:
        ap.error("--since 는 --from-api 와 함께 씁니다")

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out = None
    if args.out:
        out = args.out / stamp
        out.mkdir(parents=True, exist_ok=True)

    if args.from_api:
        images = _images_from_api(args.since, out or PROJECT_ROOT / "out" / "api_inputs" / stamp)
    else:
        images = {"CL": args.CL, "CR": args.CR}

    result = build_graph().invoke({
        "crop_id": args.crop,
        "images": images,
        "out_dir": str(out) if out else None,
        "height_enabled": args.height,
    })
    print(result["report"])

    if out:
        (out / "report.md").write_text(result["report"], encoding="utf-8")
        if "crop_data" in result:
            (out / "crop_data.json").write_text(
                json.dumps(result["crop_data"], ensure_ascii=False, indent=1, default=_jsonable), encoding="utf-8")
        print(f"\n저장: {out}")


if __name__ == "__main__":
    main()
