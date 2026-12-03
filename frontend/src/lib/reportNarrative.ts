// 생육 리포트의 사람용 글(narrative) 읽기 (2026-11-30, LLM 리포트 1단계).
// 리포트 결과(smartcube-report/v1)에 LLM 이 쓴 narrative 가 있으면 그걸 쓰고, 없거나 형식이 틀리면
// findings · recommendations 로 규칙 문장을 만든다(LLM 이 실패해도 화면은 늘 채워진다).
// 순수 함수만 두어 node:test 로 검사한다.

export interface NarrativeWatch {
  text: string;
  evidence: string;
}

export interface Narrative {
  headline: string; // 한 줄 제목
  summary: string; // 2~3문장 요약 (카드)
  good: string[]; // 잘된 점
  watch: NarrativeWatch[]; // 살펴볼 점 + 근거
  todo: string[]; // 오늘 할 일 (0~3)
  compare: string; // 어제와 비교 (없으면 '')
  speech: string; // 듣기용 문장 (기호 없이). 없으면 summary 를 듣기용으로 다듬어 쓴다
  source: 'llm' | 'rule';
}

export interface ReportStats {
  tempInRange: number | null; // 범위 안 시간 비율(%)
  soilInRange: number | null;
  ledHours: number | null;
  pumpRuns: number | null;
}

const str = (x: unknown): string => (typeof x === 'string' ? x.trim() : '');
const strs = (x: unknown, max: number): string[] => (Array.isArray(x) ? x.map(str).filter(Boolean).slice(0, max) : []);
const num = (x: unknown): number | null => (typeof x === 'number' && Number.isFinite(x) ? x : null);
const obj = (x: unknown): Record<string, unknown> => (x && typeof x === 'object' && !Array.isArray(x) ? (x as Record<string, unknown>) : {});

// 귀로 듣기 좋게: 기호를 말로 바꾸고 가운뎃점 · 괄호를 정리한다
export function toSpeech(text: string): string {
  return text
    .replace(/(\d+(?:\.\d+)?)\s*°C/g, '$1도')
    .replace(/(\d+(?:\.\d+)?)\s*%p/g, '$1퍼센트포인트')
    .replace(/(\d+(?:\.\d+)?)\s*%/g, '$1퍼센트')
    .replace(/(\d+(?:\.\d+)?)\s*klx/g, '$1킬로럭스')
    .replace(/(\d+(?:\.\d+)?)\s*cm/g, '$1센티미터')
    .replace(/(\d+)\s*~\s*(\d+)/g, '$1에서 $2')
    .replace(/\s*·\s*/g, ', ')
    .replace(/[()]/g, ' ')
    .replace(/\s{2,}/g, ' ')
    .trim();
}

// LLM 이 쓴 narrative 가 화면에 쓸 만한지 (제목 · 요약은 꼭 있어야 한다)
export function parseNarrative(x: unknown): Narrative | null {
  const o = obj(x);
  const headline = str(o.headline);
  const summary = str(o.summary);
  if (!headline || !summary) return null;
  const watch = (Array.isArray(o.watch) ? o.watch : [])
    .map((w) => (typeof w === 'string' ? { text: w.trim(), evidence: '' } : { text: str(obj(w).text), evidence: str(obj(w).evidence) }))
    .filter((w) => w.text)
    .slice(0, 3);
  const speech = str(o.speech);
  return {
    headline,
    summary,
    good: strs(o.good, 2),
    watch,
    todo: strs(o.todo, 3),
    compare: str(o.compare),
    speech: speech || toSpeech(`${headline}. ${summary}`),
    source: o.source === 'rule' ? 'rule' : 'llm',
  };
}

// narrative 가 없을 때: findings · recommendations 로 규칙 문장
export function ruleNarrative(result: unknown): Narrative | null {
  const o = obj(result);
  const findings = strs(o.findings, 3);
  const recs = strs(o.recommendations, 3);
  if (findings.length === 0 && recs.length === 0) {
    const s = str(o.summary) || str(o.headline);
    if (!s) return null;
    return { headline: '오늘의 생육 리포트', summary: s, good: [], watch: [], todo: [], compare: '', speech: toSpeech(s), source: 'rule' };
  }
  const allOk = findings.length === 1 && /모든 항목/.test(findings[0]);
  const headline = allOk ? '어제는 모든 항목이 알맞았어요' : `어제 살펴볼 점이 ${findings.length}개 있었어요`;
  const summary = allOk ? '온도 · 습도 · 빛 · 흙이 모두 작물이 좋아하는 범위 안에 있었어요.' : findings.slice(0, 2).join('. ') + '.';
  return {
    headline,
    summary,
    good: allOk ? ['모든 항목이 범위 안에 있었어요'] : [],
    watch: allOk ? [] : findings.map((f) => ({ text: f, evidence: '센서 기록' })),
    todo: recs,
    compare: '',
    speech: toSpeech(`${headline}. ${summary}`),
    source: 'rule',
  };
}

// ── 젯슨이 지금 쓰는 형식(2026-10 ~ 11, "임시 1단계"): result.steps.draft 에 LLM 이 쓴 마크다운 한 편 ──
// 제목 · 표 · 목록 모양이 회차마다 조금씩 다르므로 느슨하게 읽는다.
//   요약: '요약'이 들어간 절의 첫 문단(없으면 처음 나오는 문단) · 살펴볼 점/잘된 점: 표 각 줄의 마지막 칸(상태)
//   할 일: '권고 · 권장 · 조치'가 들어간 절의 번호 · 글머리 항목
const stripInline = (s: string): string => s.replace(/\*\*|__|`/g, '').replace(/\s+/g, ' ').trim();
// 목록 표시(-, *, 1., ①)는 뒤에 빈칸이 있을 때만 뗀다("18.80" 같은 숫자는 그대로)
const stripMd = (s: string): string => stripInline(s.replace(/^\s*(?:[-*•]|\d+[.)]|[①-⑳])\s+/, ''));
const GOOD_STATUS = /정상|적정|양호|안정|문제\s*없/;
const firstSentences = (s: string, n: number): string => {
  const parts = s.split(/(?<=[.!?다요])\s+/).filter(Boolean);
  return parts.slice(0, n).join(' ');
};
// 받침이 있으면 '은', 없으면 '는'
const eunNeun = (w: string): string => {
  const c = w.charCodeAt(w.length - 1);
  if (c < 0xac00 || c > 0xd7a3) return `${w}은(는)`;
  return (c - 0xac00) % 28 ? `${w}은` : `${w}는`;
};

export function draftNarrative(result: unknown): Narrative | null {
  const draft = str(obj(obj(result).steps).draft);
  if (!draft) return null;
  const lines = draft.split(/\r?\n/);
  type Sec = { title: string; body: string[] };
  const secs: Sec[] = [{ title: '', body: [] }];
  for (const l of lines) {
    // '## 제목' 과 '**2. 제목**' 처럼 굵은 글씨 한 줄짜리 제목을 모두 절로 본다
    if (/^#{1,4}\s/.test(l) || /^\s*\*\*[^*]{2,40}\*\*\s*$/.test(l)) secs.push({ title: stripMd(l.replace(/^#+\s*/, '')), body: [] });
    else secs[secs.length - 1].body.push(l);
  }
  const paragraph = (body: string[]): string => {
    const out: string[] = [];
    for (const l of body) {
      const t = l.trim();
      if (!t) { if (out.length) break; continue; }
      if (t.startsWith('|') || /^-{3,}$/.test(t) || /^\*\*[^*]+:\*\*/.test(t) || /^[^:]{1,12}:\s/.test(stripMd(t))) { if (out.length) break; continue; }
      out.push(stripMd(t));
    }
    return out.join(' ');
  };
  const sumSec = secs.find((s) => /요약/.test(s.title));
  let summary = sumSec ? paragraph(sumSec.body) : '';
  if (summary.length < 40) {
    // 요약 절이 표뿐이면: 글 전체에서 처음 나오는 문장 두 개('항목:' 꼬리표는 뗀다)
    const prose: string[] = [];
    for (const l of lines) {
      const t = l.trim();
      if (!t || t.startsWith('|') || /^#/.test(t) || /^\*\*[^*]+\*\*$/.test(t)) continue;
      const s = stripMd(t).replace(/^[^:：]{1,24}[:：]\s*/, '');
      if (s.length >= 40 && /[다요음]\.?$|[다요]\./.test(s)) prose.push(s);
      if (prose.join(' ').length > 120) break;
    }
    if (prose.length) summary = prose.join(' ');
  }
  summary = firstSentences(summary, 3);

  const watch: NarrativeWatch[] = [];
  const good: string[] = [];
  let tableRows = 0;
  for (const l of lines) {
    const t = l.trim();
    if (!t.startsWith('|') || /^\|\s*:?-{2,}/.test(t)) continue;
    const cells = t.split('|').slice(1, -1).map((c) => stripInline(c));
    if (cells.length < 3 || /항목|지표|구분/.test(cells[0])) continue;
    const item = cells[0].replace(/\s*\(.*?\)\s*/g, '').trim();
    const status = cells[cells.length - 1];
    if (!item || !status) continue;
    tableRows += 1;
    if (GOOD_STATUS.test(status) && !/낮|높|부족|과|주의|미달|초과/.test(status)) good.push(`${eunNeun(item)} 알맞았어요`);
    else watch.push({ text: `${item}: ${status.replace(/\s*\(.*?\)\s*/g, ' ').trim()}`, evidence: cells.slice(1, -1).filter(Boolean).join(' · ') });
  }

  const todo: string[] = [];
  const todoSec = secs.filter((s) => /권고|권장|조치|개선/.test(s.title));
  for (const s of todoSec) {
    for (const l of s.body) {
      const t = l.trim();
      if (!/^(?:\d+[.)]|[-*•]|[①-⑳])\s+/.test(t)) continue;
      if (/^\s{2,}/.test(l) && todo.length) continue; // 들여쓴 하위 항목은 건너뜀
      const item = stripMd(t).replace(/:$/, '');
      if (item) todo.push(firstSentences(item, 1));
      if (todo.length >= 3) break;
    }
    if (todo.length >= 3) break;
  }

  if (!summary && watch.length === 0) return null;
  // 표가 없는 회차(글머리 목록만)는 좋고 나쁨을 가를 수 없으므로 중립 제목
  const headline = tableRows === 0 ? '어제 하루를 정리했어요'
    : watch.length > 0 ? `어제 살펴볼 점이 ${watch.length}개 있었어요` : '어제는 모든 항목이 알맞았어요';
  return {
    headline,
    summary: summary || '어제 큐브 기록을 정리했어요.',
    good: good.slice(0, 2),
    watch: watch.slice(0, 3),
    todo,
    compare: '',
    speech: toSpeech(`${headline}. ${summary}`),
    source: 'llm',
  };
}

export function narrativeOf(result: unknown): Narrative | null {
  const o = obj(result);
  return parseNarrative(o.narrative) ?? draftNarrative(result) ?? ruleNarrative(result);
}

// 자세히 보기의 숫자 4칸 (environment · control 에서 그대로)
export function reportStats(result: unknown): ReportStats {
  const o = obj(result);
  const env = obj(o.environment);
  const ctl = obj(o.control);
  return {
    tempInRange: num(obj(env.temperature).in_range_pct),
    soilInRange: num(obj(env.soil_moisture).in_range_pct),
    ledHours: num(ctl.led_on_hours),
    pumpRuns: num(ctl.pump_runs),
  };
}
