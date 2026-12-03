// 생육 리포트 출력: 첨부 양식 '초록 관찰 노트'(A4 한 장)에 LLM 리포트 내용을 채워 새 창으로 연다 (2026-11-30 사용자 결정)
// 새 창의 'PDF로 저장 · 인쇄' 버튼 → 브라우저 인쇄 창에서 'PDF로 저장'을 고르면 파일이 된다.
// 양식 모양(CSS)은 green-journal-blank.html 그대로. 손으로 쓰는 '내가 관찰할 차례' 칸은 빈 줄로 둔다.
import type { Journal, JournalMetric } from '../lib/reportJournal';

const STYLE = `:root {color-scheme:light;--ink:#274235;--sub:#687c6e;--green:#2c664b;--line:#d9e2d7;--paper:#fffef9}
* {box-sizing:border-box}
body {margin:0;background:#edf1ec;color:var(--ink);font-family:'Segoe UI','Apple SD Gothic Neo','Malgun Gothic',sans-serif;-webkit-font-smoothing:antialiased}
button,input,textarea {font:inherit}
button {cursor:pointer}
button:focus-visible,input:focus-visible,textarea:focus-visible {outline:3px solid #438360;outline-offset:4px}
.app-shell {max-width:874px;margin:0 auto;padding:24px 40px 30px}
.toolbar {display:flex;justify-content:space-between;align-items:center;gap:18px;margin-bottom:13px}
.toolbar-label {display:flex;flex-direction:column;gap:4px}
.toolbar-brand {font-size:11px;letter-spacing:1.8px;font-weight:750;color:var(--green)}
.toolbar-format {font-size:15px;font-weight:650}
.download-button {border:0;border-radius:11px;display:flex;align-items:center;justify-content:center;gap:9px;background:#2c664b;color:white;padding:14px 18px;min-height:46px;font-size:14px;font-weight:650;box-shadow:0 3px 8px #22473113}
.download-button:hover {background:#21543c}
.download-button:disabled {cursor:progress;background:#577763}
.screen-help {font-size:12px;line-height:1.7;color:#586b5f;margin:0 0 17px}
.screen-help p {margin:0}
#download-status {display:block;min-height:20px;color:#2c664b}
#download-status.error {color:#a33d31}
.paper-viewport {width:100%;position:relative;margin:0 auto}
.paper {width:210mm;height:297mm;padding:11.5mm 12.5mm 10mm;position:relative;transform-origin:top left;background:var(--paper);box-shadow:0 8px 28px #25483214,0 0 0 1px #dce3d8;display:flex;flex-direction:column;overflow:hidden}
.paper h1,.paper h2,.paper h3,.paper p,.paper figure {margin:0}
.paper>header,.paper>section,.paper>footer {flex-shrink:0}
.report-header {display:flex;align-items:center;justify-content:space-between;gap:20px;padding-bottom:14px;border-bottom:1.5px solid #2e694e}
.eyebrow {font-size:12px;line-height:1.7;font-weight:650;letter-spacing:.4px;color:var(--green);display:flex;align-items:center;gap:7px}
.tiny-leaf {font-size:18px}
.paper h1 {font-size:35px;letter-spacing:-1.5px;line-height:1.4;font-weight:750;margin:5px 0 5px}
.report-subtitle {font-size:14px;line-height:1.65;color:var(--sub)}
.date-stamp {padding-left:20px;border-left:1px solid var(--line);display:flex;flex-direction:column;align-items:center;min-width:133px;gap:2px;flex-shrink:0}
.date-stamp span {font-size:11px;line-height:1.6;color:var(--sub)}
.date-stamp strong {font-family:Georgia,serif;font-size:40px;line-height:1.2;font-weight:400;letter-spacing:-1px;color:var(--green)}
.plant-story {display:flex;align-items:center;justify-content:space-between;gap:6px;border-radius:16px;background:#eef3e7;margin-top:16px;padding:15px 23px;height:174px;flex:none;position:relative}
.plant-copy {width:438px;position:relative;z-index:1}
.story-label {font-size:11px;letter-spacing:.5px;color:#587b4e;font-weight:650}
.plant-story h2 {font-size:23px;line-height:1.6;letter-spacing:-.5px;margin:3px 0 9px}
.plant-story h2 span {font-size:11px;font-weight:400;letter-spacing:0;margin-left:7px;color:#74856b}
.ai-note {display:flex;align-items:flex-start;gap:9px}
.ai-tag {border:1px solid #b8cbb0;border-radius:5px;font-size:10px;padding:2px 5px;white-space:nowrap;line-height:1.8;margin-top:1px;color:#4d7045}
.ai-note p {font-size:15px;line-height:1.7;letter-spacing:-.2px}
.plant-figure {width:168px;height:170px;flex-shrink:0;display:flex;flex-direction:column;align-items:center;position:relative}
.plant-figure img {width:168px;height:168px;object-fit:contain;display:block;margin-top:-8px}
.plant-figure figcaption {font-size:9px;color:#76876d;margin-top:-1px;line-height:1.2}
.section-heading {display:flex;justify-content:space-between;align-items:center;margin-bottom:10px}
.section-heading h2,.observation-header h2 {font-size:17px;line-height:1.5;letter-spacing:-.45px;font-weight:750}
.section-heading>span {font-size:11px;color:var(--sub)}
.environment {margin-top:16px}
.metric-grid {display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px}
.metric {border-radius:10px;padding:12px 14px 11px;min-height:94px}
.temperature {background:#fbf0e4;color:#91632a}
.humidity {background:#eaf3f7;color:#3f788b}
.light {background:#fbf5dc;color:#8a7129}
.soil {background:#edf3e9;color:#52744d}
.metric-name {display:flex;align-items:center;gap:5px;font-size:12px;font-weight:650;line-height:1.4}
.metric strong {font-size:25px;line-height:1.5;display:block;font-weight:700;letter-spacing:-.8px;color:#2d4537;font-variant-numeric:tabular-nums}
.metric strong span {font-size:11px;margin-left:3px;font-weight:400;letter-spacing:0}
.metric p {font-size:11px;line-height:1.5;color:#617362}
.paper .metric-footnote {font-size:10px;line-height:1.65;margin-top:8px;color:#788375}
.questions {margin-top:15px}
.question {display:flex;align-items:flex-start;gap:12px;padding:10px 0;border-top:1px solid #e1e6db;position:relative}
.question-number {margin-top:2px;width:27px;height:27px;display:flex;align-items:center;justify-content:center;background:#eaf0e3;border-radius:50%;font-size:11px;color:#4e7148;font-weight:650;flex-shrink:0}
.question-content {min-width:0;flex:1}
.question h3 {font-size:17px;line-height:1.5;letter-spacing:-.4px;font-weight:750}
.question p {font-size:15px;line-height:1.65;margin:3px 0 5px;letter-spacing:-.15px}
.wonder {font-size:12px;line-height:1.65;color:#62715f}
.wonder span {font-size:10px;padding:2px 6px;border-radius:4px;background:#f3f1e7;color:#727342;margin-right:7px;white-space:nowrap}
.question-symbol {font-family:Georgia,serif;font-size:35px;line-height:1.2;margin:13px 5px 0 0;width:35px;flex-shrink:0;text-align:center}
.sun-symbol {color:#d2b266}.soil-symbol {color:#7c9a63;font-size:30px}.wind-symbol {color:#83a4ae;font-size:45px;margin-top:2px}
.my-observation {margin-top:11px;padding:15px 19px 12px;border:1px solid #d5dfcc;border-radius:12px;background:#f6f8ef}
.observation-header {display:flex;align-items:center;justify-content:space-between;gap:15px;margin-bottom:11px}
.name-label {font-size:11px;display:flex;align-items:center;gap:7px;color:#61735c}
.name-label input {width:96px;border:0;border-bottom:1px solid #b6c5ac;background:transparent;border-radius:0;color:var(--ink);font-size:12px;padding:3px 2px;outline-offset:2px}
.name-label input::placeholder {color:#8e9b87}
.observation-grid {display:grid;grid-template-columns:1fr 1fr;gap:22px}
.observation-grid label {min-width:0;display:flex;flex-direction:column;gap:5px}
.observation-grid label>span {font-size:12px;font-weight:650;color:#566d4e}
.writing-field {height:70px;position:relative}
.writing-lines {position:absolute;inset:0;pointer-events:none}
.writing-lines span {display:block;height:23px;border-bottom:1px solid #dce4d1}
.observation-grid textarea {position:relative;display:block;width:100%;height:70px;border:0;background:transparent;padding:1px 0 0;resize:none;color:var(--ink);font-size:13px;line-height:23px;border-radius:0;overflow:hidden;letter-spacing:0}
.observation-grid textarea::placeholder {color:#8a9981;font-size:11px}
.pdf-field {position:relative;white-space:pre-wrap;overflow-wrap:anywhere;color:var(--ink)}
.paper .report-footer {display:flex;justify-content:space-between;align-items:center;gap:12px;margin-top:auto;padding-top:13px;border-top:1px solid #e0e5da;font-size:9px;line-height:1.6;color:#788574}
.report-footer b {font-size:9px;letter-spacing:1px;font-weight:650}
.screen-footer {font-size:11px;line-height:1.8;text-align:center;color:#71816e;margin:18px 0 0}
.pdf-export {box-shadow:none!important;transform:none!important}
@page {size:A4 portrait;margin:0}
@media print {
 html,body {width:210mm;margin:0!important;padding:0!important;background:white!important}
 .app-shell {max-width:none;margin:0;padding:0}
 .toolbar,.screen-help,.screen-footer {display:none!important}
 .paper-viewport {width:210mm!important;height:297mm!important}
 .paper {transform:none!important;box-shadow:none!important;break-inside:avoid;print-color-adjust:exact;-webkit-print-color-adjust:exact}
 input::placeholder,textarea::placeholder {color:transparent!important}
}
@media(max-width:620px) {
 .app-shell {padding:18px 14px 24px}
 .toolbar {gap:10px;align-items:flex-start}
 .toolbar-format {font-size:13px}
 .download-button {padding:12px;font-size:12px;gap:6px}
 .toolbar-brand {font-size:10px}
 .screen-help {font-size:11px}
 .screen-footer {font-size:10px}
}
@media(prefers-reduced-motion:no-preference) {.download-button {transition:background .15s ease}}
/* 스마트큐브 출력용 보탬 */
.toolbar {justify-content:flex-end}
.paper h1.report-title {font-size:31px;letter-spacing:-1.1px;line-height:1.45}
.plant-story h2 small {font-size:11px;font-weight:400;letter-spacing:0;margin-left:8px;color:#74856b}
.ai-note p {display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden;max-width:360px}
.image-slot {width:140px;height:126px;border-radius:8px;overflow:hidden;display:flex;align-items:center;justify-content:center;background:#e3ebdb;color:#607851;font-size:12px}
.image-slot img {width:100%;height:100%;object-fit:cover;display:block}
.plant-figure figcaption {margin-top:6px}
.metric-entry {display:flex;align-items:baseline;gap:3px}
.metric-entry strong {display:inline}
.metric .level {font-size:11px;font-weight:650;margin-left:6px;color:#617362}
.question p {white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.writing-field {height:70px}
.writing-lines span {display:block;height:23px;border-bottom:1px solid #dce4d1}
.name-line {display:inline-block;width:96px;border-bottom:1px solid #b6c5ac;height:16px}
/* 2026-12-01 사진이 위로 붙어 보이던 것 정리: 사진 칸을 식물 칸 세로 가운데에, 글과 사진 사이 간격 맞춤 */
.plant-story {padding:16px 22px 16px 26px}
.plant-figure {height:auto;align-self:center;justify-content:center;gap:6px;width:176px}
.image-slot {width:176px;height:124px;border-radius:10px;box-shadow:0 2px 8px #2a4a3214}
.plant-figure figcaption {margin-top:0;font-size:9.5px}
.plant-copy {width:auto;flex:1;min-width:0;padding-right:18px}
.ai-note p {max-width:none}
.paper {word-break:keep-all;overflow-wrap:anywhere}
/* 2026-12-01 사용자 피드백: 날짜는 본문과 같은 글씨체로, 식물 친구 칸은 이름 · 큐브 번호 · AI의 생각을 위아래로 정돈 */
.date-stamp strong {font-family:inherit;font-size:34px;font-weight:750;letter-spacing:-1px;line-height:1.25;font-variant-numeric:tabular-nums}
.plant-story h2 {display:flex;align-items:center;gap:8px;font-size:22px;line-height:1.4;margin:2px 0 10px}
.plant-story h2 small {margin-left:0;padding:2px 8px;border-radius:999px;background:#dde8d3;color:#4f6b47;font-size:10.5px;font-weight:650;letter-spacing:.2px}
.ai-note {display:block;padding:2px 0 2px 12px;border-left:3px solid #a9c79c}
.ai-note .ai-tag {display:block;border:0;padding:0;margin:0 0 3px;font-size:10.5px;font-weight:700;line-height:1.4;color:#4d7045;letter-spacing:.3px}
.ai-note p {font-size:14px;line-height:1.6;letter-spacing:-.15px;color:#33473b}
.image-slot {box-shadow:none;border:1px solid #d5dfcc}
`;

const esc = (s: string) => s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c] as string);

const LEVEL: Record<JournalMetric['level'], string> = { ok: '알맞음', low: '낮음', high: '높음', off: '살펴봐요', none: '' };

const metric = (cls: string, name: string, m: JournalMetric, unit: string, note: string, d: number) => {
  const v = m.avg === null ? '—' : Math.abs(m.avg) >= 1000 ? Math.round(m.avg).toLocaleString('en-US') : String(Math.round(m.avg * 10 ** d) / 10 ** d);
  return `<article class="metric ${cls}"><span class="metric-name">${name}${LEVEL[m.level] ? `<span class="level">· ${LEVEL[m.level]}</span>` : ''}</span><div class="metric-entry"><strong>${esc(v)}<span>${unit}</span></strong></div><p>${note}</p></article>`;
};

const SYMBOL = { light: '<span class="question-symbol sun-symbol" aria-hidden="true">☀</span>', soil: '<span class="question-symbol soil-symbol" aria-hidden="true">❦</span>', air: '<span class="question-symbol wind-symbol" aria-hidden="true">≈</span>' };

export function journalHtml(j: Journal, image: string | null): string {
  const q = j.questions.map((x, i) => `<article class="question"><span class="question-number">0${i + 1}</span><div class="question-content"><h3>${esc(x.q)}</h3><p>${esc(x.a)}</p><div class="wonder"><span>생각해요</span>${esc(x.think)}</div></div>${SYMBOL[x.topic]}</article>`).join('');
  return `<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>초록 관찰 노트 · ${esc(j.plant)} ${esc(j.year)}.${esc(j.monthDay)}</title><style>${STYLE}</style></head><body>
<div class="app-shell">
  <header class="toolbar"><button class="download-button" type="button" onclick="window.print()">PDF로 저장 · 인쇄</button></header>
  <p class="screen-help">인쇄 창에서 대상(프린터)을 <b>PDF로 저장</b>으로 고르면 파일로 저장돼요. 용지 A4 · 여백 없음 · 배경 그래픽 켜기를 권해요.</p>
  <div class="paper-viewport" id="vp"><main class="paper" id="report">
    <header class="report-header"><div class="report-heading"><div class="eyebrow"><span class="tiny-leaf" aria-hidden="true">✳</span> AI와 함께하는 초록 관찰 노트</div><h1 class="report-title">${esc(j.title)}</h1><p class="report-subtitle">숫자를 읽고, 질문하고, 직접 관찰해요.</p></div>
      <div class="date-stamp"><span>관찰한 날</span><strong>${esc(j.monthDay || '—')}</strong><span>${esc(j.year)}년 · 하루의 기록</span></div></header>
    <section class="plant-story"><div class="plant-copy"><span class="story-label">오늘의 식물 친구</span><h2>${esc(j.plant)}${j.plantSub ? `<small>${esc(j.plantSub)}</small>` : ''}</h2>
      <div class="ai-note"><span class="ai-tag">AI의 생각</span><p>${esc(j.summary)}</p></div></div>
      <figure class="plant-figure"><div class="image-slot">${image ? `<img src="${image}" alt="큐브 카메라가 찍은 사진">` : '사진 없음'}</div><figcaption>${image ? '큐브 카메라가 찍은 사진' : ''}</figcaption></figure></section>
    <section class="environment"><div class="section-heading"><h2>숫자로 살펴본 오늘</h2><span>하루 평균</span></div><div class="metric-grid">
      ${metric('temperature', '온도', j.metrics.temp, '°C', '공기의 따뜻함', 1)}
      ${metric('humidity', '습도', j.metrics.humidity, '%', '공기 속 수분', 1)}
      ${metric('light', '빛의 밝기', j.metrics.light, 'lx', '센서에 닿은 빛', 0)}
      ${metric('soil', '흙의 수분', j.metrics.soil, '%', '흙의 젖은 정도', 1)}
    </div><p class="metric-footnote">lx(럭스)는 빛의 밝기를 나타내는 단위예요. 흙의 수분은 센서가 알려 준 값이에요.</p></section>
    <section class="questions"><div class="section-heading"><h2>궁금한 것, 함께 알아볼까?</h2><span>질문 3가지</span></div>${q}</section>
    <section class="my-observation"><div class="observation-header"><h2>이제, 내가 관찰할 차례!</h2><span class="name-label">이름 <span class="name-line"></span></span></div>
      <div class="observation-grid"><label><span>잎과 흙에서 발견한 것</span><div class="writing-field"><div class="writing-lines"><span></span><span></span><span></span></div></div></label>
      <label><span>내일 더 알아보고 싶은 것</span><div class="writing-field"><div class="writing-lines"><span></span><span></span><span></span></div></div></label></div></section>
    <footer class="report-footer"><span><b>SMART CUBE</b> · 초록 관찰 노트</span><span>${esc(j.year)}.${esc(j.monthDay)} 관찰 기록 · 1 / 1${j.period ? ` · ${esc(j.period)}` : ''}</span></footer>
  </main></div>
</div>
<script>(function(){var p=document.getElementById('report'),v=document.getElementById('vp');function fit(){var s=Math.min(1,v.clientWidth/p.offsetWidth);p.style.transform='scale('+s+')';v.style.height=(p.offsetHeight*s)+'px';}window.addEventListener('resize',fit);fit();})();</script>
</body></html>`;
}

// 누른 즉시 빈 창을 연다(사진을 받는 동안 기다리면 팝업으로 막힐 수 있어서). 막히면 null
export function openBlank(): Window | null {
  const w = window.open('', '_blank');
  if (w) w.document.write('<p style="font-family:sans-serif;color:#2c664b;padding:24px">초록 관찰 노트를 만드는 중이에요…</p>');
  return w;
}

export function writeJournal(w: Window, j: Journal, image: string | null): void {
  w.document.open();
  w.document.write(journalHtml(j, image));
  w.document.close();
}
