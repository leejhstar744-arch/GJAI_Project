"""젯슨 리포트(JSON)를 llm_summary 로 쉬운 말 리포트로 다시 써 보고, 전후를 나란히 비교한다 (2026-11-30).

    python scripts/narrate_reports.py <리포트 JSON 폴더> [--out 결과폴더] [--limit N] [--model 모델]

- 입력: 젯슨 api GET /cubes/<sn>/reports/<job_id> 응답을 저장한 *.json (result.steps.draft 가 있는 회차)
- 출력: <out>/<job_id>.narrative.json (narrative + meta) 와 <out>/비교.md (원문 요약 · 다시 쓴 글 · 검사 결과)
- 키: secrets/GEMINI_API_KEY (없으면 멈춘다 — 규칙 문장끼리 비교해 봐야 의미가 없으므로)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from crop_monitor.gemini import cost_usd
from crop_monitor.nodes.llm_summary import DEFAULT_MODEL, _client, build_input, summarize


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("src", type=Path)
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    a = ap.parse_args()

    client = _client()
    if client is None:
        print("secrets/GEMINI_API_KEY 가 없어 멈춥니다.", file=sys.stderr)
        return 2
    out = a.out or a.src / "narrative"
    out.mkdir(parents=True, exist_ok=True)
    files = sorted(p for p in a.src.glob("*.json") if not p.name.startswith("_") and not p.name.endswith(".narrative.json"))
    if a.limit:
        files = files[-a.limit:]

    rows = ["# 젯슨 리포트 → 쉬운 말 리포트 비교", "", f"모델: {a.model}", ""]
    total_cost, ok = 0.0, 0
    for p in files:
        job = json.loads(p.read_text(encoding="utf-8"))
        result = job.get("result") or job
        facts = build_input(result)
        if not facts:
            continue
        n, meta = summarize(facts, client, a.model)
        (out / f"{p.stem}.narrative.json").write_text(json.dumps({"narrative": n, "meta": meta}, ensure_ascii=False, indent=1), encoding="utf-8")
        u = meta.get("usage") or {}
        c = cost_usd(a.model, u.get("input_tokens", 0), u.get("output_tokens", 0), u.get("thought_tokens", 0)) or 0.0
        total_cost += c
        source = (n or {}).get("source", "없음")
        ok += source == "llm"
        rows += [f"## {p.stem}", "", f"- 결과: **{source}** · 시도 {meta['attempts']}회 · 약 ${c:.4f}"]
        if meta["problems"]:
            rows.append("- 검사에서 걸린 점: " + "; ".join(meta["problems"][:4]))
        draft = facts.get("draft", "")
        rows += ["", "<details><summary>원문(앞 600자)</summary>", "", "```", draft[:600], "```", "</details>", ""]
        if n:
            rows += [f"**{n['headline']}**", "", n["summary"], ""]
            rows += [f"- 잘된 점: {g}" for g in n["good"]]
            rows += [f"- 살펴볼 점: {w['text']} ({w['evidence']})" for w in n["watch"]]
            rows += [f"- 할 일: {t}" for t in n["todo"]]
            rows += ["", f"> 듣기용: {n['speech']}", ""]
        print(f"{p.stem}: {source} ({meta['attempts']}회)")
    rows.insert(4, f"LLM 글 사용 {ok}/{len(files)}회 · 비용 약 ${total_cost:.3f}\n")
    (out / "비교.md").write_text("\n".join(rows), encoding="utf-8")
    print(f"완료: {out / '비교.md'} (LLM {ok}/{len(files)}, 약 ${total_cost:.3f})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
