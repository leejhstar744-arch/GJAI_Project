"""구멍(화분) 위치를 AI(Claude · Gemini 등, ask 로 바꿔 끼움)로 다듬기 — 점검용 (scripts/rose_growth/find_holes.py --vlm).

밝기로 맞춘 격자(hole_finder)는 잎이 무성하거나 트레이 위에 투명 컵 · 페트병이 있으면 0.3~0.4칸 어긋날 수 있음
(2026-12-01 CL3/CR3). 좌표는 코드가 만들고, Claude 는 "어느 그림이 화분에 가장 잘 맞나" 만 고르게 함:

    1단계: 출발 격자에서 좌우 이동 × 간격 배율 후보 9개 → 하나 고름
    2단계: 고른 것 근처 좌우 × 위아래 이동 후보 9개 → 하나 고름
    3단계: 고른 것 근처 위아래 미세 이동 × 간격 미세 배율 후보 9개 → 하나 고름

후보는 같은 사진에 12개 원(간격 × 0.25) + 중심 십자를 그린 그림. 번호 순서는 섞어서 보냄.
카메라마다 요청 3번 (2026-12-01 CL3/CR3 시험: 평균 오차 62~89px → 17~18px, 화분 간격 약 260px).
매 실행이 아니라 처음 설치 · '트레이·카메라 이동' 경고 때 돌려서, 확인 그림을 보고 구멍 위치 파일에 저장하는 용도.
"""

from __future__ import annotations

import base64
import json
import random
from dataclasses import dataclass, field

import cv2
import numpy as np

SYSTEM = (
    "You check where a grid of plant-pot positions sits on an overhead photo of a seedling tray. "
    "The tray is a dark plastic tray with round black pots in {rows} rows and {cols} columns. Plants overhang the pots, "
    "and some pots may be covered by transparent plastic cups, a glass jar or an upside-down plastic bottle; those still "
    "count as pots. Extra transparent cups may stand outside the tray; those are NOT pots. "
    "Each candidate image shows the same photo with {n} cyan circles and red crosses marking proposed pot centers. "
    "Pick the candidate whose crosses sit closest to the centers of the {n} real pots (check the outer columns and the "
    "top and bottom rows carefully). Judge only alignment, not plant health.")

SCHEMA = {"type": "object", "properties": {
    "best": {"type": "integer"}, "second": {"type": "integer"},
    "offset_hint": {"type": "string"}, "reason": {"type": "string"}},
    "required": ["best", "second", "offset_hint", "reason"], "additionalProperties": False}

# 단계마다 (이름, [(dx, dy, sx, sy) ...]) — dx, dy 는 간격 배수, sx, sy 는 간격 배율
STAGES = [
    ("이동 · 간격", [(dx, 0.0, s, s) for dx in (-0.3, 0.0, 0.3) for s in (0.95, 1.03, 1.10)]),
    ("좌우 · 위아래", [(dx, dy, 1.0, 1.0) for dx in (-0.12, 0.0, 0.12) for dy in (-0.12, 0.0, 0.12)]),
    ("위아래 · 간격 미세", [(0.0, dy, s, sy) for dy in (-0.06, 0.0, 0.06) for s, sy in ((0.98, 0.98), (1.0, 1.0), (1.02, 1.04))]),
]


@dataclass
class VlmHoleResult:
    params: tuple                      # 원본 px (cx, cy, pitch_x, pitch_y, theta)
    holes: dict                        # {칸: [x, y] 정규화}
    steps: list = field(default_factory=list)    # 단계별 {stage, pick, answer}
    usage: dict = field(default_factory=lambda: {"requests": 0, "input_tokens": 0, "output_tokens": 0})


def grid_holes(params, rows: int, cols: int, size) -> dict:
    """격자 파라미터(원본 px) → {칸: [x, y] 정규화}. size = (W, H)."""
    cx, cy, px, py, th = params
    c, s = np.cos(th), np.sin(th)
    ax, ay = np.array([c, s]) * px, np.array([-s, c]) * py
    W, H = size
    out = {}
    for r in range(rows):
        for k in range(cols):
            x, y = np.array([cx, cy]) + (k - (cols - 1) / 2) * ax + (r - (rows - 1) / 2) * ay
            out[f"R{r + 1}C{k + 1}"] = [round(float(x / W), 4), round(float(y / H), 4)]
    return out


def draw_candidate(image, params, rows, cols, label, width=960):
    vis = image.copy()
    H, W = vis.shape[:2]
    rad = max(int(0.25 * params[2]), 4)
    thick = max(int(round(W / 400)), 2)
    for x, y in (np.array(v) * [W, H] for v in grid_holes(params, rows, cols, (W, H)).values()):
        cv2.circle(vis, (int(x), int(y)), rad, (255, 255, 0), thick)
        cv2.drawMarker(vis, (int(x), int(y)), (0, 0, 255), cv2.MARKER_CROSS, rad // 2, thick)
    s = width / W
    vis = cv2.resize(vis, (width, int(H * s)), interpolation=cv2.INTER_AREA)
    cv2.rectangle(vis, (0, 0), (150, 64), (255, 255, 255), -1)
    cv2.putText(vis, f"#{label}", (8, 50), cv2.FONT_HERSHEY_SIMPLEX, 1.6, (0, 0, 0), 4)
    return vis


def _b64(im):
    return base64.standard_b64encode(_jpeg(im)).decode()


def _jpeg(im) -> bytes:
    return cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, 88])[1].tobytes()


# ── AI 호출 (바꿔 끼울 수 있게) ─────────────────────────────────────
# ask(system, parts, schema) -> 답 dict
#   parts : [{"type": "text", "text": str} | {"type": "image", "jpeg": bytes}, ...]  (어느 AI 회사 형식도 아님)
#   schema: 답 JSON 형식 (SCHEMA). 답 dict 에는 best · second · offset_hint · reason 이 있어야 함
#   답 dict 에 "_usage": {"input_tokens": n, "output_tokens": n} 를 넣으면 사용량에 더함 (선택)
# 서버(api)는 Gemini 등 자기 클라이언트로 ask 를 만들어 넘기면 된다. Claude 모양 클라이언트(anthropic SDK,
# crop_monitor.anthropic_gemini)는 client_ask 로 감싸면 됨.
def client_ask(client, model="claude-opus-5-5", effort="medium", max_tokens=1500):
    """Claude 모양 클라이언트(client.messages.create) → ask 함수."""
    def ask(system: str, parts: list, schema: dict) -> dict:
        content = []
        for p in parts:
            if p["type"] == "image":
                content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                            "data": base64.standard_b64encode(p["jpeg"]).decode()}})
            else:
                content.append({"type": "text", "text": p["text"]})
        resp = client.messages.create(
            model=model, max_tokens=max_tokens, system=system,
            messages=[{"role": "user", "content": content}],
            output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}})
        if getattr(resp, "stop_reason", None) == "refusal":
            raise RuntimeError("AI 가 요청을 거절했습니다")
        ans = json.loads(next(b.text for b in resp.content if b.type == "text"))
        u = getattr(resp, "usage", None)
        ans["_usage"] = {"input_tokens": int(getattr(u, "input_tokens", 0) or 0),
                         "output_tokens": int(getattr(u, "output_tokens", 0) or 0)}
        return ans
    return ask


class VlmHoleRefiner:
    """client: Claude 모양 클라이언트 (예전 방식) 또는 ask: AI 호출 함수 (위 설명). 둘 중 하나."""

    def __init__(self, client=None, model="claude-opus-5-5", effort="medium", rows=3, cols=4, image_width=960,
                 max_tokens=1500, seed=0, stages=None, ask=None):
        if ask is None:
            if client is None:
                raise ValueError("client 또는 ask 중 하나가 필요합니다")
            ask = client_ask(client, model=model, effort=effort, max_tokens=max_tokens)
        self.ask = ask
        self.client, self.model, self.effort = client, model, effort
        self.rows, self.cols, self.image_width = int(rows), int(cols), int(image_width)
        self.max_tokens, self.seed = int(max_tokens), seed
        self.stages = stages or STAGES

    def _ask(self, image, cands, usage):
        n = self.rows * self.cols
        parts = [{"type": "text", "text": f"{len(cands)} candidates follow."}]
        imgs = {}
        for k, p in cands.items():
            im = draw_candidate(image, p, self.rows, self.cols, k, self.image_width)
            imgs[k] = im
            parts += [{"type": "text", "text": f"Candidate #{k}:"}, {"type": "image", "jpeg": _jpeg(im)}]
        parts.append({"type": "text", "text": "Which candidate number fits best? In offset_hint say if the best one is "
                                              "still off (e.g. 'columns slightly left', 'bottom row too high') or 'none'."})
        ans = dict(self.ask(SYSTEM.format(rows=self.rows, cols=self.cols, n=n), parts, SCHEMA))
        usage["requests"] += 1
        u = ans.pop("_usage", None) or {}
        usage["input_tokens"] += int(u.get("input_tokens", 0) or 0)
        usage["output_tokens"] += int(u.get("output_tokens", 0) or 0)
        if ans.get("best") not in cands:
            raise RuntimeError(f"AI 가 없는 후보 번호를 골랐습니다: {ans.get('best')}")
        return ans, imgs

    def refine(self, image, start_params, save=None) -> VlmHoleResult:
        """image: BGR 원본, start_params: 출발 격자 (원본 px). save(name, img): 후보 그림 저장 콜백 (선택)."""
        H, W = image.shape[:2]
        rng = random.Random(self.seed)
        p = tuple(float(v) for v in start_params)
        res = VlmHoleResult(p, {})
        for si, (name, moves) in enumerate(self.stages, 1):
            moves = list(moves)
            rng.shuffle(moves)
            cands = {i + 1: (p[0] + dx * p[2], p[1] + dy * p[3], p[2] * sx, p[3] * sy, p[4])
                     for i, (dx, dy, sx, sy) in enumerate(moves)}
            ans, imgs = self._ask(image, cands, res.usage)
            if save is not None:
                for k, im in imgs.items():
                    save(f"stage{si}_cand{k}{'_pick' if k == ans['best'] else ''}", im)
            p = cands[ans["best"]]
            res.steps.append({"stage": si, "name": name, "pick": ans["best"], "answer": ans,
                              "move": dict(zip(("dx", "dy", "sx", "sy"), moves[ans["best"] - 1]))})
        res.params = p
        res.holes = grid_holes(p, self.rows, self.cols, (W, H))
        return res
