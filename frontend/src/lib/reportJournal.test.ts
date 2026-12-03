import { test } from 'node:test';
import assert from 'node:assert/strict';
import { averageMetric, buildJournal, metricsFromDraft, metricsOfReport, parseNum, shortSummary } from './reportJournal';
import type { Narrative } from './reportNarrative';

const DRAFT = `## 2. 주요 센서 지표 요약

| 항목 | 센서 최소값 | 센서 최대값 | 센서 평균(대략) | 적정 생육 범위 | 상태 판정 |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **온도 (°C)** | 18.80 | 21.79 | 약 19.6 | 22.0 ~ 30.0 | **저온 지속** |
| **습도 (%)** | 37.99 | 44.26 | 약 41.2 | 60.0 ~ 70.0 | **심각한 건조** |
| **토양 수분 (%)** | 86.00 | 87.00 | 약 86.1 | 30.0 ~ 60.0 | **과습 지속** |
| **조도 (lx)** | 6,432 | 6,568 | 약 6,485 | 6,000 ~ 12,000 | **정상 범위** |
`;

const N: Narrative = { headline: '어제 살펴볼 점이 3개 있었어요', summary: '해당 기간 동안 LED 조명은 24시간 켜져 있었습니다. 온도와 습도가 낮았습니다. 흙은 너무 젖어 있었습니다.', good: [], watch: [], todo: [], compare: '', speech: '', source: 'llm' };

test('parseNum: 쉼표 · "약" 을 떼고 숫자', () => {
  assert.equal(parseNum('약 6,485'), 6485);
  assert.equal(parseNum('19.6'), 19.6);
  assert.equal(parseNum('—'), null);
});

test('젯슨 draft 표에서 평균 · 범위 · 상태', () => {
  const m = metricsFromDraft(DRAFT);
  assert.deepEqual(m.temp, { avg: 19.6, range: [22, 30], level: 'low' });
  assert.deepEqual(m.humidity, { avg: 41.2, range: [60, 70], level: 'low' });
  assert.deepEqual(m.soil, { avg: 86.1, range: [30, 60], level: 'high' });
  assert.deepEqual(m.light, { avg: 6485, range: [6000, 12000], level: 'ok' });
});

test('smartcube-report/v1 environment 에서 평균', () => {
  const m = metricsOfReport({ environment: { temperature: { avg: 22.9, in_range_pct: 97 }, humidity: { avg: 60, in_range_pct: 70 }, lux_day: { avg: 8200, in_range_pct: 100 }, soil_moisture: { avg: 50, in_range_pct: 100 } } });
  assert.equal(m.temp.avg, 22.9);
  assert.equal(m.temp.level, 'ok');
  assert.equal(m.humidity.level, 'off');
  assert.equal(m.light.avg, 8200);
});

test('관찰 노트: 날짜는 기간이 끝나기 전날, 질문 3개(빛 · 흙 · 공기)', () => {
  const j = buildJournal({ result: { steps: { draft: DRAFT } }, n: N, plant: '미니 장미', plantSub: 'CUBE001', periodEnd: '2026-11-29T17:00:00Z', period: '' });
  assert.equal(j.monthDay, '11.29');
  assert.equal(j.year, '2026');
  assert.deepEqual(j.questions.map((q) => q.topic), ['light', 'soil', 'air']);
  assert.match(j.questions[0].a, /6,485lx/);
  assert.match(j.questions[1].a, /86\.1%.*높았어요/);
  assert.match(j.questions[2].a, /조금 추웠고 공기가 건조했어요/);
  assert.ok(j.summary.length <= 90);
});

test('요약 줄이기: 문장 단위로 90자 안쪽', () => {
  assert.equal(shortSummary('첫 문장이에요. 둘째 문장이에요.'), '첫 문장이에요. 둘째 문장이에요.');
  const long = shortSummary('가'.repeat(200));
  assert.ok(long.length <= 92 && long.endsWith('…'));
});

test('관찰 노트 제목은 고정: 식물 이름 + 관찰 기록', () => {
  const j = buildJournal({ result: { steps: { draft: DRAFT } }, n: N, plant: '미니 장미', plantSub: '', periodEnd: null, period: '' });
  assert.equal(j.title, '미니 장미 관찰 기록');
  assert.equal(buildJournal({ result: {}, n: N, plant: '', plantSub: '', periodEnd: null, period: '' }).title, '내 식물 관찰 기록');
});

test('센서 기록 평균: 기간 안 값만, 빛은 켜진 동안만, 범위로 낮음 · 높음', () => {
  const pts = [{ t: 0, v: 10 }, { t: 5, v: 20 }, { t: 10, v: 30 }, { t: 20, v: 99 }];
  assert.deepEqual(averageMetric(pts, 0, 10, [22, 30]), { avg: 20, range: [22, 30], level: 'low' });
  assert.equal(averageMetric([{ t: 1, v: 0 }, { t: 2, v: 8000 }], 0, 10, null, true).avg, 8000);
  assert.equal(averageMetric([], 0, 10, null).level, 'none');
});

test('관찰 노트: 리포트에 표가 없으면 센서 기록 평균을 쓴다', () => {
  const j = buildJournal({ result: { steps: { draft: '## 1. 종합 요약\n- 표 없음' } }, n: N, plant: '미니 장미', plantSub: '', periodEnd: null, period: '',
    measured: { temp: { avg: 21.2, range: [22, 30], level: 'low' } } });
  assert.equal(j.metrics.temp.avg, 21.2);
  assert.equal(j.metrics.soil.avg, null);
});

test('AI의 생각: 데이터 결측 문장은 건너뛴다', () => {
  assert.equal(shortSummary('13:30~15:30 사이 센서 데이터 수집이 중단된 결측 구간이 존재합니다. 새벽에는 기온이 낮았습니다.'), '새벽에는 기온이 낮았습니다.');
});
