import React, { useEffect, useState } from 'react';
import { ChevronLeft, ChevronRight, Pause, Play, Printer, Sprout } from 'lucide-react';
import type { ValueRange, ZoneConfig } from '../types/smartfarm';
import { getHistory, getReport, getReports, getSnapshotBlob, getSnapshots, type ReportJob } from '../lib/backend';
import { narrativeOf, reportStats, type Narrative, type ReportStats } from '../lib/reportNarrative';
import { averageMetric, buildJournal, type JournalMetric, type MetricKey as JKey } from '../lib/reportJournal';
import { pointsFromRows } from '../lib/history';
import { kstToday, metricsOf } from './DeskDashboard';
import { openBlank, writeJournal } from './reportPrint';

// 2026-12-01 사용자 결정: 오늘의 생육 리포트를 따로 페이지로(/i/<iid>/report).
// 리포트 글(narrative) + 센서 기록으로 구한 하루 평균 + 큐브 카메라 최근 사진 + 읽어 주기 · 출력하기(초록 관찰 노트).

// 2026-12-01 사용자 결정: 지난 리포트도 목록에서 골라 다시 볼 수 있게. 완료된 회차를 최근 것부터
function useReportList(sn: string) {
  const [jobs, setJobs] = useState<ReportJob[] | null>(null);
  useEffect(() => {
    let alive = true;
    setJobs(null);
    if (!sn) return;
    getReports(sn, 60)
      .then((l) => { if (alive) setJobs(l.reports.filter((r) => r.status === 'done').sort((a, b) => b.period_end.localeCompare(a.period_end))); })
      .catch(() => { if (alive) setJobs([]); });
    return () => { alive = false; };
  }, [sn]);
  return jobs;
}

// 관찰한 날(KST): 새벽 2시에 끝나는 기간이면 그 전날
function observedDay(periodEnd: string): { iso: string; label: string } {
  const d = new Date(Date.parse(periodEnd) + 9 * 3600_000 - 3 * 3600_000);
  const iso = d.toISOString().slice(0, 10);
  const wd = ['일', '월', '화', '수', '목', '금', '토'][d.getUTCDay()];
  return { iso, label: `${d.getUTCMonth() + 1}/${d.getUTCDate()} (${wd})` };
}

// 2026-12-01 사용자 결정: 지난 리포트를 세로 목록 대신 달력으로. 리포트가 있는 날만 누를 수 있다
function ReportCalendar({ jobs, selectedId, onPick }: { jobs: ReportJob[]; selectedId: string | null; onPick: (id: string) => void }) {
  // 관찰한 날(YYYY-MM-DD) → 그날 리포트(목록이 최근 것부터라 같은 날이면 최근 것)
  const byDay = new Map<string, ReportJob>();
  for (const j of jobs) { const iso = observedDay(j.period_end).iso; if (!byDay.has(iso)) byDay.set(iso, j); }
  const selIso = (() => { const j = jobs.find((x) => x.job_id === selectedId) ?? jobs[0]; return j ? observedDay(j.period_end).iso : null; })();
  const months = [...new Set([...byDay.keys()].map((d) => d.slice(0, 7)))].sort();
  const [month, setMonth] = useState(selIso?.slice(0, 7) ?? months[months.length - 1] ?? '');
  useEffect(() => { if (selIso) setMonth(selIso.slice(0, 7)); }, [selIso]);
  if (!month) return null;
  const [y, m] = month.split('-').map(Number);
  const first = new Date(Date.UTC(y, m - 1, 1)).getUTCDay();
  const days = new Date(Date.UTC(y, m, 0)).getUTCDate();
  const cells: Array<number | null> = [...Array(first).fill(null), ...Array.from({ length: days }, (_, i) => i + 1)];
  while (cells.length % 7) cells.push(null);
  const shift = (n: number) => { const d = new Date(Date.UTC(y, m - 1 + n, 1)); setMonth(d.toISOString().slice(0, 7)); };
  const canPrev = months.length > 0 && month > months[0];
  const canNext = months.length > 0 && month < months[months.length - 1];
  const todayIso = kstToday();
  const latest = jobs[0];
  return (
    <div className="gr-cal">
      <div className="gr-cal-head">
        <button type="button" onClick={() => shift(-1)} disabled={!canPrev} aria-label="이전 달"><ChevronLeft aria-hidden="true" /></button>
        <b>{y}년 {m}월</b>
        <button type="button" onClick={() => shift(1)} disabled={!canNext} aria-label="다음 달"><ChevronRight aria-hidden="true" /></button>
      </div>
      <div className="gr-cal-grid" role="grid" aria-label={`${y}년 ${m}월 리포트 달력`}>
        {['일', '월', '화', '수', '목', '금', '토'].map((w, i) => <span key={w} className={`gr-cal-wd ${i === 0 ? 'is-sun' : i === 6 ? 'is-sat' : ''}`}>{w}</span>)}
        {cells.map((d, i) => {
          if (d === null) return <span key={`e${i}`} />;
          const iso = `${month}-${String(d).padStart(2, '0')}`;
          const j = byDay.get(iso);
          const on = iso === selIso;
          return (
            <button key={iso} type="button" disabled={!j} onClick={() => j && onPick(j.job_id)}
              className={`gr-cal-day ${j ? 'has-report' : ''} ${on ? 'is-on' : ''} ${iso === todayIso ? 'is-today' : ''}`}
              aria-pressed={j ? on : undefined} aria-label={`${m}월 ${d}일${j ? ' 리포트 보기' : ' 리포트 없음'}`}>
              {d}
            </button>
          );
        })}
      </div>
      <p className="gr-cal-legend"><i aria-hidden="true" />리포트가 있는 날</p>
      {latest && latest.job_id !== selectedId && selIso !== observedDay(latest.period_end).iso && (
        <button type="button" className="gr-cal-latest" onClick={() => onPick(latest.job_id)}>가장 최근 {observedDay(latest.period_end).label} 보기</button>
      )}
    </div>
  );
}

function useReportDetail(sn: string, job: ReportJob | null) {
  const [state, setState] = useState<'loading' | 'none' | 'ok'>('loading');
  const [n, setN] = useState<Narrative | null>(null);
  const [stats, setStats] = useState<ReportStats | null>(null);
  const [period, setPeriod] = useState('');
  const [raw, setRaw] = useState<{ result: unknown; periodStart: string; periodEnd: string } | null>(null);
  useEffect(() => {
    let alive = true;
    setState('loading');
    setN(null);
    setRaw(null);
    if (!job) return;
    (async () => {
      try {
        const full = await getReport(sn, job.job_id);
        const nn = narrativeOf(full.result);
        if (!alive) return;
        const md = (iso: string) => { const d = new Date(Date.parse(iso) + 9 * 3600_000); return `${d.getUTCMonth() + 1}/${d.getUTCDate()} ${String(d.getUTCHours()).padStart(2, '0')}:00`; };
        setPeriod(`${md(job.period_start)} ~ ${md(job.period_end)}`);
        setStats(reportStats(full.result));
        setRaw({ result: full.result, periodStart: job.period_start, periodEnd: job.period_end });
        if (nn) { setN(nn); setState('ok'); } else setState('none');
      } catch {
        if (alive) setState('none');
      }
    })();
    return () => { alive = false; };
  }, [sn, job]);
  return { state, n, stats, period, raw };
}

// 리포트 기간의 하루 평균을 센서 기록으로 직접 구한다. 실패한 항목은 비워 두고 리포트 글 값을 쓴다
async function measuredAverages(zone: ZoneConfig, from: string, to: string): Promise<Partial<Record<JKey, JournalMetric>>> {
  const a = Date.parse(from);
  const b = Date.parse(to);
  if (!Number.isFinite(a) || !Number.isFinite(b)) return {};
  const hours = Math.min(24 * 30, Math.ceil((Date.now() - a) / 3600_000) + 1); // 기간 시작부터 지금까지 받아서 기간만 거른다
  const m = metricsOf(zone);
  const one = async (field: string, range: ValueRange, scale: number, positiveOnly = false): Promise<JournalMetric | undefined> => {
    try {
      const r = await getHistory(zone.id, field, `-${hours}h`, '10m');
      return averageMetric(pointsFromRows(r.rows), a, b, [range.min * scale, range.max * scale], positiveOnly);
    } catch {
      return undefined;
    }
  };
  const [temp, humidity, light, soil] = await Promise.all([
    one('temperature', m.temp.range, 1),
    one('humidity', m.air.range, 1),
    one('lux', m.light.range, 1000, true), // 빛은 켜진 동안만, 범위는 klx → lx
    one('moisture_pct', m.soil.range, 1),
  ]);
  return { temp, humidity, light, soil };
}

// 큐브 카메라 최근 사진 → data URL. 없으면 null
// date(YYYY-MM-DD)를 주면 그날 찍은 사진 중 마지막 것, 없으면 가장 최근 사진
async function latestPhoto(sn: string, date?: string): Promise<string | null> {
  try {
    const row = (date ? (await getSnapshots(sn, { date, limit: 1 })).rows[0] : undefined) ?? (await getSnapshots(sn, { limit: 1 })).rows[0];
    if (!row) return null;
    const blob = await getSnapshotBlob(sn, row.camera, row.date, row.file);
    return await new Promise<string>((ok, bad) => { const r = new FileReader(); r.onload = () => ok(String(r.result)); r.onerror = bad; r.readAsDataURL(blob); });
  } catch {
    return null;
  }
}

const LEVEL_WORD: Record<JournalMetric['level'], string> = { ok: '알맞음', low: '낮음', high: '높음', off: '살펴봐요', none: '' };
const fmtAvg = (v: number | null, d: number) => (v === null ? '—' : Math.abs(v) >= 1000 ? Math.round(v).toLocaleString('en-US') : (Math.round(v * 10 ** d) / 10 ** d).toString());

export const GrowthReportPage: React.FC<{ zones: ZoneConfig[] }> = ({ zones }) => {
  const [zoneId, setZoneId] = useState<string>(zones[0]?.id ?? '');
  useEffect(() => { if (!zones.some((z) => z.id === zoneId) && zones[0]) setZoneId(zones[0].id); }, [zones, zoneId]);
  const zone = zones.find((z) => z.id === zoneId) ?? zones[0] ?? null;
  const jobs = useReportList(zone?.id ?? '');
  const [jobId, setJobId] = useState<string | null>(null);
  useEffect(() => { setJobId(null); }, [zone?.id]);
  const job = jobs?.find((j) => j.job_id === jobId) ?? jobs?.[0] ?? null; // 고르지 않았으면 가장 최근 리포트
  const day = job ? observedDay(job.period_end) : null;
  const isLatest = Boolean(job && jobs && job.job_id === jobs[0].job_id);
  const detail = useReportDetail(zone?.id ?? '', job);
  const state = jobs && jobs.length === 0 ? 'none' : detail.state;
  const { n, stats, period, raw } = detail;
  const [measured, setMeasured] = useState<Partial<Record<JKey, JournalMetric>>>({});
  const [photo, setPhoto] = useState<string | null>(null);
  const [printing, setPrinting] = useState(false);
  const [note, setNote] = useState('');
  const [playing, setPlaying] = useState(false);
  const canSpeak = typeof window !== 'undefined' && 'speechSynthesis' in window;
  const crop = zone?.cropId ? zone.crop : null;

  // 리포트를 받으면 하루 평균(센서 기록)과 최근 사진도 받는다
  useEffect(() => {
    if (!zone || !raw) return;
    let alive = true;
    void measuredAverages(zone, raw.periodStart, raw.periodEnd).then((m) => { if (alive) setMeasured(m); });
    setMeasured({});
    setPhoto(null);
    void latestPhoto(zone.id, observedDay(raw.periodEnd).iso).then((u) => { if (alive) setPhoto(u); });
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [zone?.id, raw]);
  useEffect(() => () => { window.speechSynthesis?.cancel(); }, []);

  if (!zone) return <p className="panel p-6 text-sm text-ink-muted">연결된 큐브가 없어요.</p>;

  const speak = () => {
    if (!canSpeak || !n) return;
    if (playing) { window.speechSynthesis.cancel(); setPlaying(false); return; }
    const u = new SpeechSynthesisUtterance(n.speech || n.summary);
    u.lang = 'ko-KR';
    u.onend = () => setPlaying(false);
    u.onerror = () => setPlaying(false);
    window.speechSynthesis.cancel();
    window.speechSynthesis.speak(u);
    setPlaying(true);
  };
  const print = async () => {
    if (!n || !raw) return;
    setNote('');
    const w = openBlank(); // 누른 즉시 창부터(팝업 차단 방지)
    if (!w) { setNote('새 창이 막혔어요. 브라우저 주소창 오른쪽에서 팝업을 허용해 주세요.'); return; }
    setPrinting(true);
    try {
      const [image, m] = await Promise.all([photo ? Promise.resolve(photo) : latestPhoto(zone.id, day?.iso), Object.keys(measured).length ? Promise.resolve(measured) : measuredAverages(zone, raw.periodStart, raw.periodEnd)]);
      const j = buildJournal({ result: raw.result, n, plant: crop ?? '내 식물', plantSub: zone.code, periodEnd: raw.periodEnd, period, measured: m });
      if (!w.closed) writeJournal(w, j, image);
    } catch {
      if (!w.closed) w.close();
      setNote('출력 화면을 만들지 못했어요. 잠시 뒤 다시 눌러 주세요.');
    } finally {
      setPrinting(false);
    }
  };

  const cell = (label: string, k: JKey, unit: string, d: number) => {
    const x = measured[k];
    return (
      <div className="gr-metric">
        <small>{label}</small>
        <b>{fmtAvg(x?.avg ?? null, d)}<span>{unit}</span></b>
        {x && LEVEL_WORD[x.level] && <em className={x.level === 'ok' ? '' : 'is-warn'}>{LEVEL_WORD[x.level]}</em>}
      </div>
    );
  };

  return (
    <section className="gr gr-has-list" aria-labelledby="gr-title">
      <div className="gr-main">
      <div className="gr-top">
        <div>
          <h2 id="gr-title">생육 리포트{crop ? ` · ${crop}` : ''}</h2>
          <small>{state === 'ok' ? `${day ? `${day.label} 기록 · ` : ''}${period}${n?.source === 'llm' ? ' · AI 요약' : ' · 기록 요약'}${isLatest ? '' : ' · 지난 리포트'}` : '하루 기록을 모아 다음 날 새벽에 만들어져요'}</small>
        </div>
        <div className="gr-acts">
          {zones.length > 1 && (
            <select value={zone.id} onChange={(e) => setZoneId(e.target.value)} aria-label="큐브 고르기">
              {zones.map((z) => <option key={z.id} value={z.id}>{z.code}{z.cropId ? ` · ${z.crop}` : ''}</option>)}
            </select>
          )}
          <button type="button" className="gr-btn" onClick={speak} disabled={!canSpeak || state !== 'ok'} aria-pressed={playing}>
            {playing ? <Pause aria-hidden="true" /> : <Play aria-hidden="true" />}{playing ? '읽기 멈추기' : '읽어 주기'}
          </button>
          <button type="button" className="gr-btn is-main" onClick={() => void print()} disabled={state !== 'ok' || printing}>
            <Printer aria-hidden="true" />{printing ? '출력 화면을 만드는 중…' : '출력하기 · 초록 관찰 노트(A4)'}
          </button>
        </div>
      </div>
      {note && <p className="gr-note" role="alert">{note}</p>}

      {state !== 'ok' || !n ? (
        <div className="gr-hero" style={{ gridTemplateColumns: '1fr' }}>
          <h3>{state === 'loading' ? '리포트를 확인하는 중…' : '아직 리포트가 없어요'}</h3>
          {state === 'none' && <p>큐브가 하루 기록을 모으면 다음 날 새벽에 리포트가 만들어져요.</p>}
        </div>
      ) : (
        <>
          <div className="gr-hero">
            <div>
              <h3>{n.headline}</h3>
              <p>{n.summary}</p>
            </div>
            {photo ? <img className="gr-photo" src={photo} alt="큐브 카메라가 찍은 최근 사진" /> : <div className="gr-photo">사진 없음</div>}
          </div>
          <div className="gr-metrics" aria-label="하루 평균(센서 기록)">
            {cell('온도 · 하루 평균', 'temp', '°C', 1)}
            {cell('습도 · 하루 평균', 'humidity', '%', 1)}
            {cell('빛 · 켜진 동안 평균', 'light', 'lx', 0)}
            {cell('흙 수분 · 하루 평균', 'soil', '%', 1)}
          </div>
          <div className="gr-grid">
            <section className="dk-rd-sec"><h3>오늘 할 일</h3>
              {n.todo.length > 0 ? <ol>{n.todo.map((t) => <li key={t}>{t}</li>)}</ol> : <p className="gr-empty">오늘은 따로 할 일이 없어요.</p>}
            </section>
            <section className="dk-rd-sec"><h3>살펴볼 점</h3>
              {n.watch.length > 0 ? <ul>{n.watch.map((w) => <li key={w.text} className="is-watch">{w.text}{w.evidence && <small> · {w.evidence}</small>}</li>)}</ul> : <p className="gr-empty">걱정할 점이 없어요.</p>}
            </section>
            <section className="dk-rd-sec"><h3>잘된 점</h3>
              {n.good.length > 0 ? <ul>{n.good.map((g) => <li key={g} className="is-good"><Sprout aria-hidden="true" />{g}</li>)}</ul> : <p className="gr-empty">—</p>}
            </section>
          </div>
          {stats && Object.values(stats).some((v) => v !== null) && (
            <p className="gr-foot">리포트 기록: 온도 범위 안 {stats.tempInRange ?? '—'}% · 흙 범위 안 {stats.soilInRange ?? '—'}% · 조명 {stats.ledHours ?? '—'}시간 · 물 주기 {stats.pumpRuns ?? '—'}회</p>
          )}
          {n.compare && <p className="gr-foot">{n.compare}</p>}
          <p className="gr-foot">{n.source === 'llm' ? 'AI가 큐브 기록을 바탕으로 쓴 요약이에요. 숫자는 센서 기록 그대로예요.' : '큐브 기록으로 만든 요약이에요.'}</p>
        </>
      )}
      </div>
      {/* 2026-12-01 사용자 결정: 지난 리포트(생육 리포트 오른쪽) — 달력에서 날짜를 누르면 그날 리포트를 다시 본다 */}
      <aside className="gr-list gr-list-right gr-list-cal" aria-label="지난 리포트">
        <h3>지난 리포트</h3>
        {jobs === null ? <p className="gr-empty">불러오는 중…</p> : jobs.length === 0 ? <p className="gr-empty">아직 리포트가 없어요.</p> : (
          <ReportCalendar jobs={jobs} selectedId={job?.job_id ?? null} onPick={setJobId} />
        )}
      </aside>
    </section>
  );
};
