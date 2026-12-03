"""LLM 일일 생육 리포트 요약 (2026-11-30).

숫자는 코드가 계산하고, LLM 은 그 숫자를 사람이 읽기 쉬운 글로 풀기만 한다.

    입력(facts) ── 센서 하루 통계(smartcube-report/v1 의 environment · control)
                 └ 사진 분석(crop_data: 생장 단계 · 높이 · 잎 이상) · 어제 리포트 제목
    LLM(Gemini) ── 지시문 + facts → 답 JSON(narrative)
    검사        ── 형식 · 입력에 없는 숫자 · 단정 표현 → 걸리면 한 번 다시, 또 걸리면 규칙 문장

답(narrative) 형식은 웹(frontend/src/lib/reportNarrative.ts)이 읽는 것과 같다:
    headline · summary · good[] · watch[{text, evidence}] · todo[] · compare · speech · source("llm" | "rule")

쓰는 곳
    - 그래프: report 노드 뒤(state 의 sensor_report · previous_narrative 를 함께 넣으면 반영)
    - 젯슨 app/report.py: summarize(build_input(sensor_report, crop_data, previous)) 를 직접 불러
      결과를 smartcube-report/v1 의 narrative 칸에 넣는다.

키: secrets/GEMINI_API_KEY (없으면 LLM 을 부르지 않고 규칙 문장). 모델: 환경 변수 LLM_REPORT_MODEL (기본 gemini-3.5-flash-lite)

스위치: 그래프 노드는 환경 변수 LLM_REPORT=on 일 때만 동작한다(기본 꺼짐 → narrative = None, 기존 결과 그대로).
       summarize() 를 직접 부르는 곳(젯슨 app/report.py 등)은 스위치와 상관없이 쓸 수 있다.
"""

from __future__ import annotations

import json
import os
import re
from collections import Counter
from typing import Any

from crop_monitor import keys
from crop_monitor.gemini import GeminiClient, GeminiError, text_part
from crop_monitor.state import PipelineState

DEFAULT_MODEL = "gemini-3.5-flash-lite"
DRAFT_MAX_CHARS = 8000  # 젯슨 마크다운 리포트는 4~5KB. 혹시 길어도 이만큼만 넘긴다

SYSTEM_PROMPT = """너는 스마트팜 큐브 "SMART CUBE"의 생육 도우미야. 입력 JSON은 큐브가 하루 동안 잰 기록과
사진 분석 결과야. 이걸 처음 식물을 키우는 학생과 초보자가 읽을 짧은 리포트로 바꿔 줘.

지켜야 할 것
1. 숫자는 입력 JSON에 있는 값만 써. 새로 계산하거나 지어내지 마. 없는 정보는 "확인이 필요해요"라고 써.
2. 말투는 쉬운 "~요"체. 전문 용어는 쓰지 말고, 꼭 필요하면 바로 뒤에 쉬운 말로 풀어 줘.
3. 병이나 이상은 단정하지 마. 사진 분석 결과는 "~처럼 보여요", "확실하지 않아요"로 써.
4. todo 는 사용자가 지금 화면이나 손으로 할 수 있는 것만, 최대 3개. 없으면 빈 목록.
5. good 에는 잘된 점을 하나 이상 꼭 넣어. 걱정만 늘어놓지 마.
6. in_range_pct 가 90 이상이면 "괜찮았어요"로 본다.
7. speech 는 소리 내어 읽을 문장이야. 기호(°C, %, ·, 괄호)를 쓰지 말고 "도", "퍼센트"처럼 말로 쓰고, 짧은 문장으로 끊어.
8. 입력에 draft(전문가가 쓴 마크다운 리포트)가 있으면, 그 내용을 초보자용으로 쉽게 다시 써.
   - "~습니다"체, 전문 용어(근부병, 암기, 명기, 광주기, 일장 등), 영어 변수명(auto_mode, fan1 등)은 쓰지 마.
   - draft 의 권고 중 사용자가 화면에서 할 수 있는 것(조명 · 환기 · 물 주기 · 자동 돌보기 켜기 · 물통 · 화분 확인)만 todo 로 골라.
     가습기 · 난방기처럼 큐브에 없는 장치를 사라는 말은 todo 에 넣지 마.
   - 숫자는 draft 에 있는 것만 써. 반올림은 괜찮지만 새로 계산하지 마.
9. 정해진 JSON 형식으로만 답해."""

SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["headline", "summary", "good", "watch", "todo", "compare", "speech"],
    "properties": {
        "headline": {"type": "string", "description": "한 줄 제목, 30자 이내"},
        "summary": {"type": "string", "description": "2~3문장 요약"},
        "good": {"type": "array", "maxItems": 2, "items": {"type": "string"}},
        "watch": {"type": "array", "maxItems": 3, "items": {
            "type": "object", "required": ["text", "evidence"],
            "properties": {"text": {"type": "string"}, "evidence": {"type": "string", "description": "근거 숫자나 출처"}}}},
        "todo": {"type": "array", "maxItems": 3, "items": {"type": "string"}},
        "compare": {"type": "string", "description": "어제와 비교 한 문장, 없으면 빈 문자열"},
        "speech": {"type": "string", "description": "소리 내어 읽을 문장. 기호 없이"},
    },
}

BANNED = ("반드시 병", "죽었", "죽을", "확실히 병", "100% 병")
# 초보자용 글에 남으면 안 되는 말(젯슨 전문가용 리포트에 자주 나옴)
JARGON = ("근부병", "암기", "명기", "광주기", "일장", "auto_mode", "fan1", "fan2", "pump:")
_NUM = re.compile(r"\d+(?:\.\d+)?")
_FORMAL = re.compile(r"니다(?:[.!?\s]|$)|십시오")  # "~습니다 · ~합니다 · ~하십시오" 는 초보자용 말투가 아님
_LABELS = {"temperature": "온도", "humidity": "습도", "soil_moisture": "흙 촉촉함", "lux_day": "낮 빛"}


# ── 입력 정리 ────────────────────────────────────────────────────────────

def _vision(crop_data: dict | None) -> dict | None:
    """사진 분석 결과(merge_results 의 crop_data)를 LLM 에 넣을 만큼만 줄인다."""
    if not crop_data:
        return None
    cells = [c for c in crop_data.get("cells", []) if c.get("present")]
    stages = Counter(c["growth_stage_label"] for c in cells if c.get("growth_stage_label"))
    heights = [c["height"]["height_cm"] for c in cells if c.get("height") and c["height"].get("height_cm") is not None]
    suspects = [{"cell": c["cell"], "label": a["label"]}
                for c in cells for a in (c.get("leaves") or {}).get("anomalies", [])][:5]
    healthy = sum((c.get("leaves") or {}).get("counts", {}).get("healthy", 0) for c in cells)
    return {
        "status": crop_data.get("status"),
        "plants": len(cells),
        "growth_stages": dict(stages),
        "height_cm": {"avg": round(sum(heights) / len(heights), 1), "max": round(max(heights), 1)} if heights else None,
        "leaves": {"healthy": healthy, "suspect": suspects},
    }


def build_input(sensor_report: dict | None, crop_data: dict | None = None, previous: dict | None = None) -> dict:
    """LLM 에 넣을 사실(facts). 숫자는 모두 여기서 정해진다. 아무것도 없으면 빈 dict."""
    facts: dict[str, Any] = {}
    r = sensor_report or {}
    crop = r.get("crop") or ({"name": crop_data["crop_name"]} if crop_data and crop_data.get("crop_name") else None)
    if crop:
        facts["crop"] = {"name": crop.get("name")}
    if r.get("period"):
        facts["period"] = r["period"]
    if r.get("ranges"):
        facts["ranges"] = r["ranges"]
    env = {k: v for k, v in (r.get("environment") or {}).items() if v}
    if env:
        facts["environment"] = env
    if r.get("control"):
        facts["control"] = r["control"]
    if r.get("findings"):
        facts["findings"] = r["findings"]
    # 젯슨이 지금 쓰는 리포트(2026-10 ~ 11, "임시 1단계"): result.steps.draft 에 전문가용 마크다운 한 편.
    # 숫자 통계 JSON 이 없으므로 이 글 자체를 사실로 넘기고, LLM 은 쉬운 말로 다시 쓴다(숫자는 글에 있는 것만).
    draft = ((r.get("steps") or {}).get("draft") or "").strip()
    if draft:
        facts["draft"] = draft[:DRAFT_MAX_CHARS]
        if "period" not in facts and r.get("period_start") and r.get("period_end"):
            facts["period"] = {"start": r["period_start"], "end": r["period_end"]}
    vision = _vision(crop_data)
    if vision:
        facts["vision"] = vision
    if previous and previous.get("headline"):
        facts["yesterday"] = {"headline": previous["headline"]}
    if not any(k in facts for k in ("environment", "control", "vision", "draft")):
        return {}
    return facts


def _draft_only(facts: dict) -> bool:
    return "draft" in facts and not any(k in facts for k in ("environment", "control", "vision"))


# ── 검사 ────────────────────────────────────────────────────────────────

def _numbers_in(obj: Any) -> set[float]:
    out: set[float] = set()
    if isinstance(obj, bool):
        return out
    if isinstance(obj, (int, float)):
        out.add(float(obj))
    elif isinstance(obj, str):
        for m in _NUM.findall(obj):
            v = float(m)
            out.add(v)
            if v.is_integer() and 13 <= v <= 23:  # "14:00" → "오후 2시"
                out.add(v - 12)
    elif isinstance(obj, dict):
        for v in obj.values():
            out |= _numbers_in(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            out |= _numbers_in(v)
    return out


def _allowed(x: float, known: set[float]) -> bool:
    if x <= 3 and x.is_integer():  # 개수 · 순서(할 일 2개, 1번째 …)
        return True
    for k in known:
        if abs(x - k) < 0.051 or round(k) == x or round(k, 1) == x:
            return True
    return False


def _texts(n: dict) -> list[str]:
    out = [n.get("headline", ""), n.get("summary", ""), n.get("compare", ""), n.get("speech", "")]
    out += list(n.get("good") or []) + list(n.get("todo") or [])
    for w in n.get("watch") or []:
        out += [w.get("text", ""), w.get("evidence", "")] if isinstance(w, dict) else [str(w)]
    return [t for t in out if isinstance(t, str)]


def check_narrative(n: Any, facts: dict) -> list[str]:
    """문제 목록. 비어 있으면 화면에 써도 된다."""
    if not isinstance(n, dict):
        return ["답이 JSON 객체가 아님"]
    problems = [f"'{k}' 가 비어 있음" for k in ("headline", "summary") if not str(n.get(k) or "").strip()]
    for k in ("good", "watch", "todo"):
        if not isinstance(n.get(k, []), list):
            problems.append(f"'{k}' 가 목록이 아님")
    known = _numbers_in(facts)
    for t in _texts(n):
        for m in _NUM.findall(t):
            if not _allowed(float(m), known):
                problems.append(f"입력에 없는 숫자 {m}: {t[:40]}")
        for b in BANNED:
            if b in t:
                problems.append(f"단정 표현 '{b}'")
        for j in JARGON:
            if j in t:
                problems.append(f"어려운 말 '{j}'")
    if _FORMAL.search(str(n.get("summary") or "") + " " + str(n.get("headline") or "")):
        problems.append("말투가 ~니다 · ~십시오체")
    return problems


# ── 규칙 문장 (LLM 이 없거나 실패할 때) ─────────────────────────────────────

def rule_narrative(facts: dict) -> dict:
    env = facts.get("environment") or {}
    ctl = facts.get("control") or {}
    off = [(k, s) for k, s in env.items() if isinstance(s, dict) and s.get("in_range_pct") is not None and s["in_range_pct"] < 90]
    name = (facts.get("crop") or {}).get("name") or "식물"
    if off:
        headline = f"어제는 {', '.join(_LABELS.get(k, k) for k, _ in off[:2])}을(를) 살펴봐야 했어요"
    else:
        headline = f"어제 {name}는 편안한 하루를 보냈어요"
    parts = []
    t = env.get("temperature")
    if t and t.get("avg") is not None:
        parts.append(f"큐브 안 온도는 평균 {t['avg']}°C였어요.")
    m = env.get("soil_moisture")
    if m and m.get("min") is not None and m.get("max") is not None:
        parts.append(f"흙은 {m['min']}%에서 {m['max']}% 사이였어요.")
    if ctl.get("led_on_hours") is not None:
        parts.append(f"조명은 {ctl['led_on_hours']}시간 켜졌어요.")
    summary = " ".join(parts) or "어제 기록을 정리했어요."
    good = [f"{_LABELS.get(k, k)}은(는) 괜찮았어요" for k, s in env.items()
            if isinstance(s, dict) and (s.get("in_range_pct") or 0) >= 90][:2] or ["큐브가 하루 동안 기록을 잘 남겼어요"]
    watch = [{"text": f"{_LABELS.get(k, k)}이(가) 좋아하는 범위를 벗어난 때가 있었어요", "evidence": f"범위 안 시간 {s['in_range_pct']}%"}
             for k, s in off[:3]]
    vision = facts.get("vision") or {}
    for s in (vision.get("leaves") or {}).get("suspect", [])[:1]:
        watch.append({"text": f"{s['cell']} 칸 잎에 {s['label']}처럼 보이는 곳이 있어요", "evidence": "사진 분석, 확실하지 않아요"})
    return {
        "headline": headline, "summary": summary, "good": good, "watch": watch[:3], "todo": [],
        "compare": "", "speech": _to_speech(f"{headline}. {summary}"), "source": "rule",
    }


def _to_speech(text: str) -> str:
    text = re.sub(r"(\d+(?:\.\d+)?)\s*°C", r"\1도", text)
    text = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"\1퍼센트", text)
    text = re.sub(r"\s*·\s*", ", ", text).replace("(", " ").replace(")", " ")
    return re.sub(r"\s{2,}", " ", text).strip()


def _clean(n: dict) -> dict:
    """화면이 읽는 형태로 다듬는다(개수 자르기 · 빈 값 채우기)."""
    watch = []
    for w in (n.get("watch") or [])[:3]:
        if isinstance(w, dict) and str(w.get("text") or "").strip():
            watch.append({"text": str(w["text"]).strip(), "evidence": str(w.get("evidence") or "").strip()})
    out = {
        "headline": str(n["headline"]).strip(),
        "summary": str(n["summary"]).strip(),
        "good": [str(x).strip() for x in (n.get("good") or []) if str(x).strip()][:2],
        "watch": watch,
        "todo": [str(x).strip() for x in (n.get("todo") or []) if str(x).strip()][:3],
        "compare": str(n.get("compare") or "").strip(),
        "speech": str(n.get("speech") or "").strip(),
        "source": "llm",
    }
    if not out["speech"]:
        out["speech"] = _to_speech(f"{out['headline']}. {out['summary']}")
    return out


# ── LLM 호출 ─────────────────────────────────────────────────────────────

def summarize(facts: dict, client: Any | None = None, model: str | None = None) -> tuple[dict | None, dict]:
    """(narrative, meta). facts 가 비면 (None, …). client 가 없으면 규칙 문장."""
    meta: dict[str, Any] = {"model": None, "attempts": 0, "problems": [], "usage": None}
    if not facts:
        return None, meta
    if client is None:
        meta["problems"].append("LLM 키 없음 → 규칙 문장")
        return _fallback(facts), meta
    model = model or os.environ.get("LLM_REPORT_MODEL") or DEFAULT_MODEL
    meta["model"] = model
    prompt = "입력 JSON:\n" + json.dumps(facts, ensure_ascii=False)
    for attempt in range(2):
        meta["attempts"] = attempt + 1
        try:
            n, usage = client.generate_json(model, SYSTEM_PROMPT, [text_part(prompt)], SCHEMA, thinking="low", max_tokens=2000)
        except GeminiError as e:
            meta["problems"].append(f"Gemini 실패: {e}")
            break
        meta["usage"] = usage
        problems = check_narrative(n, facts)
        if not problems:
            return _clean(n), meta
        meta["problems"] += problems
        prompt += "\n\n앞 답에서 고칠 점: " + "; ".join(problems[:5]) + "\n입력 JSON의 숫자만 써서 다시 답해."
    return _fallback(facts), meta


def _fallback(facts: dict) -> dict | None:
    """LLM 을 못 쓸 때. 젯슨 마크다운만 있는 회차는 None — 웹(reportNarrative.draftNarrative)이 글을 직접 읽는다."""
    return None if _draft_only(facts) else rule_narrative(facts)


def narrate_report(result: dict, crop_data: dict | None = None, previous: dict | None = None,
                   client: Any | None = None, model: str | None = None) -> dict:
    """젯슨 app/report.py 에서 쓰는 한 줄짜리: 리포트 결과에 narrative(+ narrative_meta)를 붙인 새 dict.

    client 를 안 주면 secrets/GEMINI_API_KEY 로 만든다. 쓸 글이 없으면 결과를 그대로 돌려준다.
    """
    facts = build_input(result, crop_data, previous)
    narrative, meta = summarize(facts, client if client is not None else _client(), model)
    if narrative is None:
        return dict(result)
    return {**result, "narrative": narrative, "narrative_meta": meta}


def _client() -> GeminiClient | None:
    key = keys.read_key("GEMINI_API_KEY")
    return GeminiClient(key) if key else None


def enabled() -> bool:
    """그래프 노드 스위치. LLM_REPORT=on (또는 1 · true · yes) 일 때만 켜진다. 기본 꺼짐."""
    return os.environ.get("LLM_REPORT", "").strip().lower() in ("on", "1", "true", "yes")


def llm_summary(state: PipelineState) -> PipelineState:
    """그래프 노드: 사진 분석 결과 + (있으면) 센서 하루 통계 → narrative. 스위치가 꺼져 있으면 아무것도 하지 않는다."""
    if not enabled():
        return {"narrative": None}
    facts = build_input(state.get("sensor_report"), state.get("crop_data"), state.get("previous_narrative"))
    if not facts:
        return {"narrative": None}
    narrative, meta = summarize(facts, _client())
    out: PipelineState = {"narrative": narrative, "llm_meta": meta}
    if narrative and narrative.get("source") == "rule" and meta["problems"]:
        out["warnings"] = [f"LLM 요약 대신 규칙 문장: {meta['problems'][0]}"]
    return out
