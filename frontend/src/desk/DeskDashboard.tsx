import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Bell, ChevronDown, ChevronRight, Droplets, Fan, Leaf, LogOut, LineChart, Lightbulb, Menu, Pause, Play, Search, SlidersHorizontal,
  Sprout, Waves, Wind, ArrowUpRight, Printer, X, WifiOff, Sun, Loader2, Camera, Box, Thermometer,
  Bookmark, FileText, FlaskConical, Image as ImageIcon, Plug, NotebookText, Router, Wrench, Bot, Grid3x3,
} from 'lucide-react';
import type { ActuatorState, ValueRange, ZoneConfig } from '../types/smartfarm';
import { getHistory, getReport, getReports, getSnapshotBlob, getSnapshots, type CropProfile, type ReportJob } from '../lib/backend';
import { narrativeOf, reportStats, type Narrative, type ReportStats } from '../lib/reportNarrative';
import { pointsFromRows, type HistoryPoint } from '../lib/history';
import { rangeOf } from '../lib/zoneRanges';
import { QUICK_PRESETS, presetUpdates, readPresets } from '../lib/presets';
import { DEFAULT_ACTUATOR, fmt, relativeTime } from '../lib/deviceMap';
import { CubeScene, VIEW as SCENE } from '../app2/CubeScene';
import { EmptyCubes, type EmptyState } from '../components/EmptyCubes';
import type { AppMenuItem } from '../lib/appMenu';
import { chartPaths, everyMs } from '../lib/chartPath';
import { extraMetricsOf, extraText, hasChart, type ChartMetric } from '../lib/extraMetrics';
import { LiveCameraView } from '../components/LiveCameraView';
import './desk.css';

// 2026-11-24 새 웹 대시보드 시안 (데스크톱 우선 1440×900, Oripio "Smart Plant Monitoring Dashboard" 느낌).
// 대상: 교육생과 도시에서 식물을 키우는 사람. 보기 중심 화면이고, 조작은 오른쪽 서랍에서 한다.
// 수치는 모두 실제 API 값(SSE 텔레메트리·이력·리포트). 값이 없으면 "—". 가짜 숫자·예시 데이터 없음.
// 표시와 애니메이션은 장치가 보고한 상태(reported)를 따른다. 제어 명령은 App 이 바뀐 값만 보낸다.

// 히어로 캔버스(1000×700) 안의 큐브 그림 위치. 2026-11-30 새 그림(smart-cube-v2.webp, 1254×1254)에 맞춤: 예전과 같은 높이 · 가운데
const C = { x: 324, y: 64, s: 0.405 };
const cx = (x: number) => C.x + x * C.s;
const cy = (y: number) => C.y + y * C.s;

type Level = 'low' | 'ok' | 'high' | 'none';
export type MetricKey = 'temp' | 'air' | 'soil' | 'light';
const GENERAL: Record<MetricKey, ValueRange> = { temp: { min: 18, max: 28 }, air: { min: 40, max: 70 }, soil: { min: 35, max: 70 }, light: { min: 5, max: 20 } };
const WORDS: Record<MetricKey, Record<Exclude<Level, 'none'>, string>> = {
  temp: { low: '조금 추워요', ok: '좋아요', high: '조금 더워요' },
  air: { low: '건조해요', ok: '좋아요', high: '습해요' },
  soil: { low: '말랐어요', ok: '촉촉해요', high: '너무 촉촉해요' },
  light: { low: '부족해요', ok: '충분해요', high: '너무 밝아요' },
};
const levelOf = (v: number | null, r: ValueRange): Level => (v === null ? 'none' : v < r.min ? 'low' : v > r.max ? 'high' : 'ok');
const FAN_WORDS = ['끔', '약', '중', '강'];
const RESPONSE_TIMEOUT_MS = 10_000;

export interface Metric {
  key: MetricKey;
  label: string;
  value: number | null;
  unit: string;
  decimals: number;
  range: ValueRange;
  general: boolean;
  field: string;
  scale?: number;
}

export function metricsOf(zone: ZoneConfig): Record<MetricKey, Metric> {
  const pick = (key: 'temp' | 'soil' | 'humidity' | 'lux', general: ValueRange, scale = 1): [ValueRange, boolean] => {
    const r = rangeOf(zone, key);
    return r ? [{ min: Math.round(r.min * scale * 10) / 10, max: Math.round(r.max * scale * 10) / 10 }, false] : [general, true];
  };
  const [t, tg] = pick('temp', GENERAL.temp);
  const [h, hg] = pick('humidity', GENERAL.air);
  const [s, sg] = pick('soil', GENERAL.soil);
  const [l, lg] = pick('lux', GENERAL.light, 1 / 1000);
  // 2026-11-30: 연결이 끊겨도 마지막으로 받은 값을 그대로 둔다. 화면이 흐리게 + 'N분 전 값'으로 알려 준다
  const v = (x: number | null) => x;
  return {
    temp: { key: 'temp', label: '온도', value: v(zone.sensors.temperature), unit: '°C', decimals: 1, range: t, general: tg, field: 'temperature' },
    air: { key: 'air', label: '습도', value: v(zone.sensors.humidity), unit: '%', decimals: 0, range: h, general: hg, field: 'humidity' },
    soil: { key: 'soil', label: '흙 촉촉함', value: v(zone.sensors.soilMoisture), unit: '%', decimals: 0, range: s, general: sg, field: 'moisture_pct' },
    light: { key: 'light', label: '빛', value: v(zone.sensors.ledIntensityKlx), unit: 'klx', decimals: 1, range: l, general: lg, field: 'lux', scale: 1 / 1000 },
  };
}

const word = (m: Metric) => { const lv = levelOf(m.value, m.range); return lv === 'none' ? '—' : WORDS[m.key][lv]; };
const val = (m: Metric) => (m.value === null ? '—' : fmt(m.value, m.decimals));

// 리포트 결과(JSON)에서 사람이 읽을 요약 한두 줄을 찾는다
export const kstToday = () => new Date(Date.now() + 9 * 3600_000).toISOString().slice(0, 10);

export interface DeskDashboardProps {
  zones: ZoneConfig[];
  zoneId: string; // 주소에서 고른 큐브(없으면 첫 큐브)
  onSelectZone: (sn: string) => void;
  reported: Record<string, ActuatorState>;
  canControl: boolean;
  crops: CropProfile[];
  now: number;
  devMode: boolean;
  alertsCount: number;
  menu: AppMenuItem[]; // 기능 페이지(장치 연결 등)
  empty: EmptyState; // 큐브가 없을 때 보여 줄 안내
  devicesHref: string | null;
  userEmail: string | null;
  canSignOut: boolean;
  onSignOut: () => void;
  onEmergencyStop: () => void;
  onToggleDev: () => void; // 2026-12-02: 메인에도 개발자 도구(스패너) 버튼
  onUpdate: (sn: string, updates: Partial<ActuatorState>) => void;
  onStartIrrigation: (sn: string) => void;
  onSetCrop: (sn: string, cropId: string | null) => void;
}

type DeviceKey = 'led' | 'inner' | 'outer' | 'water';
type PendingMap = Partial<Record<DeviceKey, { target: number | boolean; at: number }>>;
const reportedOf = (a: ActuatorState, k: DeviceKey): number | boolean =>
  k === 'led' ? (a.ledGrowLight ? a.ledIntensity : 0) : k === 'inner' ? (a.innerFan ? a.innerFanSpeed : 0) : k === 'outer' ? (a.outerFan ? a.outerFanSpeed : 0) : a.irrigationPump;

export const DeskDashboard: React.FC<DeskDashboardProps> = (p) => {
  const zone = p.zones.find((z) => z.id === p.zoneId) ?? p.zones[0] ?? null;
  const a = zone ? p.reported[zone.id] ?? DEFAULT_ACTUATOR : DEFAULT_ACTUATOR;
  const [view, setView] = useState<'cube' | 'analysis'>('cube');
  const [drawer, setDrawer] = useState(false);
  const [camera, setCamera] = useState(false);
  const [query, setQuery] = useState('');
  const [pending, setPending] = useState<PendingMap>({});
  const [waterAsk, setWaterAsk] = useState(false);

  // 큐브를 바꾸면 이전 큐브의 응답 대기·열린 창을 비운다
  useEffect(() => {
    setPending({});
    setWaterAsk(false);
    setDrawer(false);
  }, [zone?.id]);

  useEffect(() => {
    setPending((prev) => {
      let changed = false;
      const next = { ...prev };
      for (const k of Object.keys(prev) as DeviceKey[]) if (prev[k] && reportedOf(a, k) === prev[k]!.target) { delete next[k]; changed = true; }
      return changed ? next : prev;
    });
  }, [a]);

  if (!zone) {
    return <div className="dk-root"><div className="dk-panel"><div className="dk-empty"><EmptyCubes state={p.empty} devicesHref={p.devicesHref} buttonClass="dk-empty-btn" /></div></div></div>;
  }
  const m = metricsOf(zone);
  const plant = zone.cropId ? zone.crop : '내 식물';
  const anyGeneral = Object.values(m).some((x) => x.general);
  const off = Object.values(m).filter((x) => { const lv = levelOf(x.value, x.range); return lv === 'low' || lv === 'high'; });
  // 부제는 한 줄만: 큐브 번호 · 연결 상태 · 마지막 수신. 범위 밖 값은 콜아웃이 주황으로 알려 준다.
  const subtitle = `${zone.code} · ${zone.live ? `연결됨 · ${relativeTime(zone.lastSeen, p.now)}` : `연결 끊김 · 마지막 수신 ${zone.lastSeen ? relativeTime(zone.lastSeen, p.now) : '—'}`}`;
  const ago = zone.lastSeen ? relativeTime(zone.lastSeen, p.now) : null; // 끊겼을 때 '마지막 값' 표시용
  const q = query.trim();
  const hit = (...words: string[]) => q.length > 0 && words.some((w) => w.includes(q) || q.includes(w));

  const send = (k: DeviceKey, target: number | boolean, updates: Partial<ActuatorState>) => {
    setPending((prev) => ({ ...prev, [k]: { target, at: Date.now() } }));
    p.onUpdate(zone.id, updates);
  };
  const pendState = (k: DeviceKey): 'waiting' | 'late' | null => {
    const x = pending[k];
    if (!x) return null;
    return Date.now() - x.at < RESPONSE_TIMEOUT_MS ? 'waiting' : 'late';
  };

  return (
    <div className="dk-root">
      <div className="dk-panel">
        <TopBar {...p} zone={zone} view={view} onView={setView} query={query} onQuery={setQuery}
          onSearch={() => { if (hit('조명', '팬', '바람', '급수', '물', '환기', '조작')) setDrawer(true); }} />
        <div className="dk-body">
          <Rail items={p.menu} onControls={() => setDrawer(true)} devMode={p.devMode} onToggleDev={p.onToggleDev} canSignOut={p.canSignOut} onSignOut={p.onSignOut} />
          <main className="dk-main">
            {view === 'cube'
              ? <Hero zone={zone} a={a} m={m} ago={ago} plant={plant} subtitle={subtitle} anyGeneral={anyGeneral} hit={hit} off={off} devMode={p.devMode} camera={camera} onCamera={() => setCamera(true)} onCloseCamera={() => setCamera(false)} onPickCrop={() => setDrawer(true)} crops={p.crops} canControl={p.canControl} onSetCrop={(id) => p.onSetCrop(zone.id, id)}
                quick={<QuickRow zone={zone} a={a} canControl={p.canControl} send={send} pendState={pendState} onWater={() => setWaterAsk(true)} onMore={() => setDrawer(true)} camera={camera} onCamera={() => setCamera((v) => !v)} />} />
              : <Analysis zone={zone} m={m} />}
            <aside className="dk-cards">
              {/* 2026-12-02 사용자 결정: 식물을 아직 안 정한 큐브만, 생육 추이 위에서 바로 고른다 */}
              {!zone.cropId && (
                <label className="dk-crop-ask" title="식물을 고르면 그 식물이 좋아하는 온도 · 습도 · 흙 범위로 알려 주고 자동 돌보기를 쓸 수 있어요. 지금은 일반 식물 기준이에요.">
                  <span><Sprout aria-hidden="true" /><b>어떤 식물을 키우나요?</b><small>고르면 그 식물에 맞춰 알려 줘요</small></span>
                  <select defaultValue="" disabled={!p.canControl} onChange={(e) => e.target.value && p.onSetCrop(zone.id, e.target.value)} aria-label="키우는 식물 고르기">
                    <option value="">골라 주세요</option>
                    {p.crops.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
                  </select>
                </label>
              )}
              <TrendCard zone={zone} m={m} />
              <StatusCard zone={zone} a={a} m={m} ago={ago} onOpen={() => setDrawer(true)} />
            </aside>
          </main>
        </div>
      </div>
      {waterAsk && (
        <div className="dk-drawer-back" onClick={() => setWaterAsk(false)}>
          <div className="dk-confirm dk-confirm-center" role="alertdialog" aria-modal="true" aria-labelledby="dk-qconfirm-title" onClick={(e) => e.stopPropagation()}>
            <h3 id="dk-qconfirm-title">물을 줄까요?</h3>
            <p>아래 물통의 물을 화분 밑 트레이로 올려요. 큐브 안 모든 화분에 함께 물이 가요.{zone.device?.pumpMaxMs ? ` 펌프는 최대 ${Math.round(zone.device.pumpMaxMs / 1000)}초 뒤 자동으로 멈춰요.` : ' 펌프는 정해진 시간이 지나면 자동으로 멈춰요.'}</p>
            <div className="dk-confirm-btns">
              <button type="button" className="dk-btn-ghost" onClick={() => setWaterAsk(false)}>취소</button>
              <button type="button" className="dk-water" onClick={() => { setWaterAsk(false); setPending((prev) => ({ ...prev, water: { target: true, at: Date.now() } })); p.onStartIrrigation(zone.id); }}>물 주기</button>
            </div>
          </div>
        </div>
      )}
      {drawer && (
        <Drawer zone={zone} a={a} canControl={p.canControl} crops={p.crops} cropAssigned={Boolean(zone.cropId)}
          onClose={() => setDrawer(false)} send={send} pendState={pendState}
          onToggleAuto={() => p.onUpdate(zone.id, { autoMode: !a.autoMode })}
          onWater={() => { setPending((prev) => ({ ...prev, water: { target: true, at: Date.now() } })); p.onStartIrrigation(zone.id); }}
          onSetCrop={(id) => p.onSetCrop(zone.id, id)}
          onApply={(u) => p.onUpdate(zone.id, u)} presetsHref={p.menu.find((x) => x.key === 'actuators')?.to ?? null} />
      )}
    </div>
  );
};

// ---------- 상단 바 ----------
const TopBar: React.FC<DeskDashboardProps & { zone: ZoneConfig; view: 'cube' | 'analysis'; onView: (v: 'cube' | 'analysis') => void; query: string; onQuery: (q: string) => void; onSearch: () => void }> = ({
  view, onView, query, onQuery, onSearch, alertsCount, menu, userEmail, onEmergencyStop, canControl, zones, zone, onSelectZone,
}) => {
  const logsHref = menu.find((x) => x.key === 'logs')?.to;
  return (
  <header className="dk-top">
    <span className="dk-logo" aria-label="스마트큐브"><Sprout aria-hidden="true" /></span>
    <div className="dk-tabs" role="tablist" aria-label="화면">
      <button type="button" role="tab" aria-selected={view === 'analysis'} className={view === 'analysis' ? 'is-on' : ''} onClick={() => onView('analysis')}>
        {view === 'analysis' && <span className="dk-tab-dot" aria-hidden="true" />}분석
      </button>
      <button type="button" role="tab" aria-selected={view === 'cube'} className={view === 'cube' ? 'is-on' : ''} onClick={() => onView('cube')}>
        {view === 'cube' && <span className="dk-tab-dot" aria-hidden="true" />}내 큐브
      </button>
    </div>
    <div className="dk-top-right">
      {/* 2026-11-30 사용자 결정: 검색창 없앰 */}
      {logsHref && (
        <Link className="dk-circle" to={logsHref} aria-label={`알림 이력${alertsCount ? `, 확인할 알림 ${alertsCount}건` : ''}`}>
          <Bell aria-hidden="true" />{alertsCount > 0 && <span className="dk-badge">{alertsCount}</span>}
        </Link>
      )}
      {/* 큐브가 두 대 이상일 때만 큐브를 고른다(2026-11-25). 2026-12-02: '나' 옆으로 옮김. 처음 고르기는 로그인 뒤 그림 카드 화면(CubeSelectScreen) */}
      {zones.length > 1 && (
        <label className="dk-select dk-cube-select">
          <span className="sr-only">큐브 고르기</span>
          <select value={zone.id} onChange={(e) => onSelectZone(e.target.value)}>
            {zones.map((z) => <option key={z.id} value={z.id}>{z.code}{z.cropId ? ` · ${z.crop}` : ''}{z.live ? '' : ' (연결 끊김)'}</option>)}
          </select>
          <ChevronDown aria-hidden="true" />
        </label>
      )}
      <button type="button" className="dk-stop" onClick={onEmergencyStop} disabled={!canControl} title={canControl ? undefined : '조작 권한이 없어요'}>긴급 정지</button>
    </div>
  </header>
  );
};

// ---------- 왼쪽 아이콘 레일 (640px 미만에서는 하단 탭 바) ----------
// 2026-11-30 사용자 결정: 평소엔 아이콘만, 마우스를 올리면 이름이 펼쳐진다(내용을 밀지 않고 위에 겹쳐서).
// 내 큐브 · 분석은 위 탭에 있으므로 여기서 뺐고, 메뉴 서랍을 거치지 않고 기능 페이지로 바로 간다.
const RAIL_ICON: Partial<Record<string, React.ElementType>> = {
  growth: NotebookText, cells: Grid3x3, devices: Plug, logs: Bell, actuators: Bookmark, camera: ImageIcon, reports: FileText, 'notification-lab': Camera, 'notify-lab': FlaskConical, edge: Router,
};
const Rail: React.FC<{ items: AppMenuItem[]; onControls: () => void; devMode: boolean; onToggleDev: () => void; canSignOut: boolean; onSignOut: () => void }> = ({
  items, onControls, devMode, onToggleDev, canSignOut, onSignOut,
}) => (
  <nav className="dk-rail dk-rail-x" aria-label="주 메뉴">
    <div className="dk-rail-in">
      <button type="button" className="dk-rail-btn dk-rail-ctl" onClick={onControls}><SlidersHorizontal aria-hidden="true" /><span>조작</span></button>
      <span className="dk-rail-sep" aria-hidden="true" />
      {/* 알림 이력은 오른쪽 위 종 아이콘(확인할 알림 수 표시)에 있으므로 왼쪽 줄에서는 뺀다(2026-11-30 중복 정리) */}
      {items.filter((x) => x.key !== 'logs').map((x) => {
        const Icon = RAIL_ICON[x.key] ?? ChevronRight;
        return <Link key={x.key} className="dk-rail-btn" to={x.to}><Icon aria-hidden="true" /><span>{x.label}</span></Link>;
      })}
      {/* 2026-12-02: 기능 페이지와 같은 개발자 도구 버튼(비밀번호가 설정돼 있으면 묻는다) */}
      <button type="button" className={`dk-rail-btn dk-rail-dev ${devMode ? 'is-on' : ''}`} aria-pressed={devMode} onClick={onToggleDev} title={`개발자 도구 ${devMode ? '켜짐' : '꺼짐'}`}><Wrench aria-hidden="true" /><span>개발자 도구</span></button>
      {canSignOut && <button type="button" className="dk-rail-btn dk-rail-out" onClick={onSignOut}><LogOut aria-hidden="true" /><span>로그아웃</span></button>}
    </div>
  </nav>
);

// ---------- 히어로: 큐브 그림 + 돋보기 렌즈 + 콜아웃 ----------
// 글씨 규칙(모바일 앱과 같음): 이름 12px 회색 / 값 20px 검정, 상태어는 값 옆 같은 줄. 범위 밖 값만 주황.
// 라벨은 좌우로 나눠 균형 있게: 왼쪽 빛·급수, 오른쪽 온도·습도·흙 촉촉함, 위 가운데 카메라.
interface Callout { key: string; label: string; value: string; warn?: boolean; dot: [number, number]; at: [number, number]; side: 'l' | 'r' | 'c'; words: string[] }

const isOffM = (x: Metric) => { const lv = levelOf(x.value, x.range); return lv === 'low' || lv === 'high'; };
const withWord = (x: Metric, unit: string) => (x.value === null ? '—' : `${val(x)}${unit} ${word(x)}`);

const Hero: React.FC<{ zone: ZoneConfig; a: ActuatorState; m: Record<MetricKey, Metric>; ago: string | null; plant: string; subtitle: string; anyGeneral: boolean; hit: (...w: string[]) => boolean; off: Metric[]; devMode: boolean; camera: boolean; onCamera: () => void; onCloseCamera: () => void; onPickCrop: () => void; crops: CropProfile[]; canControl: boolean; onSetCrop: (id: string) => void; quick: React.ReactNode }> = ({
  zone, a, m, ago, plant, subtitle, hit, off, devMode, camera, onCamera, onCloseCamera, onPickCrop, crops, canControl, onSetCrop, quick,
}) => {
  const lensUrl = useSnapshot(zone.id);
  const live = zone.live;
  const scene = { live, led: reportedOf(a, 'led') as number, inner: reportedOf(a, 'inner') as number, outer: reportedOf(a, 'outer') as number, pump: a.irrigationPump };
  const sceneLabel = !live ? `${zone.code} 큐브 그림. 연결 끊김` : `${zone.code} 큐브 그림. 조명 ${scene.led > 0 ? `켜짐 ${scene.led}%` : '꺼짐'}, 순환팬 ${FAN_WORDS[scene.inner]}, 배기팬 ${FAN_WORDS[scene.outer]}, ${scene.pump ? '물 올리는 중' : '물 대기'}`;
  const tempAir = m.temp.value === null && m.air.value === null ? '—'
    : isOffM(m.temp) ? withWord(m.temp, '°C') : isOffM(m.air) ? withWord(m.air, '%')
      : `${m.temp.value === null ? '—' : `${val(m.temp)}°C`} · ${m.air.value === null ? '—' : `${val(m.air)}%`}`;
  const callouts: Callout[] = [
    { key: 'light', label: '빛', value: withWord(m.light, ' klx'), warn: isOffM(m.light), dot: [cx(360), cy(190)], at: [250, 70], side: 'l', words: ['빛', '조도', '밝기'] },
    { key: 'water', label: '급수', value: !live ? '—' : a.irrigationPump ? '물 올리는 중' : '저면관수 · 대기', dot: [cx(560), cy(1070)], at: [250, 580], side: 'l', words: ['급수', '물'] },
    { key: 'air', label: '온도 · 습도', value: tempAir, warn: isOffM(m.temp) || isOffM(m.air), dot: [cx(1040), cy(450)], at: [848, 170], side: 'r', words: ['온도', '습도', '덥', '춥', '공기'] },
    { key: 'soil', label: '흙 촉촉함', value: withWord(m.soil, '%'), warn: isOffM(m.soil), dot: [cx(839), cy(648)], at: [848, 420], side: 'r', words: ['흙', '수분', '촉촉'] },
  ];
  // 선 끝: 왼쪽 라벨은 오른쪽 끝, 오른쪽 라벨은 왼쪽 끝, 가운데 라벨은 아래 가운데
  const end = (c: Callout): [number, number] => (c.side === 'c' ? [c.at[0], c.at[1] + 30] : [c.at[0] + (c.side === 'r' ? -10 : 10), c.at[1] + 24]);
  const leafAlert = live && off.length > 0;
  const leafValue = !live || (Object.values(m) as Metric[]).every((x) => x.value === null) ? '—' : leafAlert ? (off.length > 1 ? '주의 · 살펴봐 주세요' : `주의 · ${word(off[0])}`) : '건강해요';
  return (
    <section className="dk-hero" aria-labelledby="dk-hero-title">
      <div className="dk-hero-head">
        <div className="dk-hero-row">
          <h1 id="dk-hero-title">오늘의 {zone.cropId ? plant : "식물"} <span>컨디션</span></h1>
          {/* 2026-12-02 사용자 요청: 자동 돌보기 켜짐/꺼짐을 한눈에. 누르면 조작 서랍 */}
          <button type="button" className={`dk-auto-pill ${a.autoMode ? 'is-on' : ''}`} onClick={onPickCrop}
            aria-label={`자동 돌보기 ${a.autoMode ? '켜짐' : '꺼짐'} · 조작 서랍 열기`}>
            <Bot aria-hidden="true" />{a.autoMode ? <>자동 돌보기 <b>켜짐</b></> : <>직접 조작 중</>}
          </button>
        </div>
        <p>{subtitle}</p>
      </div>
      {!live && <div className="dk-offline" role="alert"><WifiOff aria-hidden="true" />큐브와 연락이 끊겼어요 · 아래 숫자는 {ago ? `${ago} ` : ''}마지막으로 받은 값이에요</div>}
      {camera ? (
        <div className="dk-cam">
          <LiveCameraView cubeSn={zone.id} devMode={devMode} />
          {/* 2026-11-30 사용자 결정: 오른쪽 위 X 로 실시간 카메라를 바로 닫고 큐브 그림으로 */}
          <button type="button" className="dk-cam-x" onClick={onCloseCamera} aria-label="실시간 카메라 닫기" title="닫기"><X aria-hidden="true" /></button>
        </div>
      ) : (
      <div className={`dk-canvas ${live ? '' : 'is-stale'}`}>
        <svg viewBox="0 0 1000 700" className="dk-canvas-svg" aria-hidden="true">
          <ellipse cx={cx(627)} cy={cy(1205) + 6} rx="230" ry="14" fill="#1c211f" opacity=".1" />
          {/* 모바일 앱과 같은 시뮬레이션 그림: 제어함 없음, 아래 칸 물통·펌프·호스, 조명·팬·물이 보고 상태를 따라 움직인다 */}
          <CubeScene s={scene} label={sceneLabel} box={{ x: cx(SCENE.x), y: cy(SCENE.y), w: SCENE.w * C.s, h: SCENE.h * C.s }} />
          {callouts.map((c) => {
            const [ex, ey] = end(c);
            const d = c.side === 'c' ? `M${c.dot[0]} ${c.dot[1]}V${ey + 14}H${ex}V${ey}` : `M${c.dot[0]} ${c.dot[1]}L${(c.dot[0] + ex) / 2} ${ey}H${ex}`;
            return (
              <g key={c.key} className={`dk-co-line ${hit(...c.words) ? 'is-hit' : ''} ${c.warn ? 'is-warn' : ''}`}>
                <path d={d} />
                <circle cx={c.dot[0]} cy={c.dot[1]} r="5" />
              </g>
            );
          })}
          <g className={`dk-co-line ${leafAlert ? 'is-alert' : ''}`}>
            <path d={`M370 334L${cx(440)} ${cy(560)}`} />
            <circle cx={cx(440)} cy={cy(560)} r="5" />
          </g>
        </svg>
        {/* 2026-11-26 미리보기: 큐브 그림을 누르면 실시간 카메라로 넘어간다. 마우스를 올리면 안내가 뜬다 */}
        <button type="button" className="dk-cube-hit" onClick={onCamera} aria-label="큐브 안 실시간 카메라 보기"
          style={{ left: `${cx(SCENE.x) / 10}%`, top: `${cy(SCENE.y) / 7}%`, width: `${(SCENE.w * C.s) / 10}%`, height: `${(SCENE.h * C.s) / 7}%` }}>
          <span className="dk-cube-hint"><Camera aria-hidden="true" />눌러서 카메라 보기</span>
        </button>
        {/* 돋보기 렌즈: 최근 촬영 사진, 없으면 큐브 그림의 화분 부분 확대. 식물에 이상이 있으면 빨간 불이 깜빡인다 */}
        <div className={`dk-lens ${leafAlert ? 'is-alert' : ''}`} role="img" aria-label={lensUrl ? '카메라가 찍은 최근 사진 확대' : '큐브 그림의 화분 부분 확대'}
          style={lensUrl ? { backgroundImage: `url(${lensUrl})`, backgroundSize: 'cover', backgroundPosition: 'center' } : undefined}>
          {!lensUrl && <span className="dk-lens-crop" />}
        </div>
        {leafAlert && <span className="dk-lens-lamp" aria-hidden="true" />}
        <div className={`dk-co dk-co-leaf ${leafAlert ? 'is-alert' : ''}`} style={{ left: '15%', top: '66%' }} role={leafAlert ? 'status' : undefined}>
          <small>잎 상태</small>
          <b>{leafValue}</b>
        </div>
        {callouts.map((c) => (
          <div key={c.key} className={`dk-co dk-co-${c.side} ${hit(...c.words) ? 'is-hit' : ''} ${c.warn ? 'is-warn' : ''}`} style={{ left: `${c.at[0] / 10}%`, top: `${c.at[1] / 7}%` }}>
            {c.label && <small>{c.label}</small>}
            <b>{c.value}</b>
          </div>
        ))}
      </div>
      )}
      {quick}
      {/* 1024px 미만: 콜아웃 대신 2열 카드 */}
      <div className="dk-co-cards">
        {callouts.map((c) => (
          <div key={c.key} className={`dk-co-card ${hit(...c.words) ? 'is-hit' : ''} ${c.warn ? 'is-warn' : ''}`}>
            {c.label && <small>{c.label}</small>}<b>{c.value}</b>
          </div>
        ))}
      </div>
    </section>
  );
};

const QBtn: React.FC<{ st: 'waiting' | 'late' | null; lock: boolean; icon: React.ElementType; on: boolean; label: string; small: string; onClick: () => void }> = ({ st, lock, icon: Icon, on, label, small, onClick }) => (
  <button type="button" className={`dk-qbtn ${on ? 'is-on' : ''} ${st ? `is-${st}` : ''}`} disabled={lock} aria-pressed={on} onClick={onClick}>
    <span className="dk-qicon" aria-hidden="true"><Icon />{st === 'late' && <i />}</span>
    <span className="dk-qtext"><b>{label}</b><small>{small}</small></span>
  </button>
);

// ---------- 그림 아래 바로가기: 조명 · 물 주기 · 환기 (모바일 앱과 같은 동작) ----------
// 켜짐 = 진한 초록 원, 응답 대기 = 도는 링, 응답 없음 = 주황 점. 표시는 장치가 보고한 상태를 따른다.
const QuickRow: React.FC<{ zone: ZoneConfig; a: ActuatorState; canControl: boolean; send: (k: DeviceKey, target: number | boolean, updates: Partial<ActuatorState>) => void; pendState: (k: DeviceKey) => 'waiting' | 'late' | null; onWater: () => void; onMore: () => void; camera: boolean; onCamera: () => void }> = ({
  zone, a, canControl, send, pendState, onWater, onMore, camera, onCamera,
}) => {
  const live = zone.live;
  const lock = !live ? '큐브와 연락이 안 돼서 지금은 조작할 수 없어요.' : !canControl ? '보기 전용이에요. 큐브 주인만 조작할 수 있어요.' : a.autoMode ? '자동 돌보기 중이에요. 직접 조작하려면 조작 서랍에서 자동 돌보기를 꺼 주세요.' : null;
  const led = reportedOf(a, 'led') as number;
  const outer = reportedOf(a, 'outer') as number;
  const lit = live && led > 0;
  const venting = live && outer > 0;
  const pumping = live && a.irrigationPump;
  const onLevel = a.lastLedIntensity && a.lastLedIntensity > 0 ? a.lastLedIntensity : 70;
  const sub = (k: DeviceKey, idle: string) => { const st = pendState(k); return st === 'waiting' ? '응답 기다리는 중' : st === 'late' ? '응답 없음' : live ? idle : '상태 알 수 없음'; };
  return (
    <div className="dk-quick-wrap">
      <div className="dk-quick" role="group" aria-label="바로 하기">
        <QBtn st={pendState('led')} lock={lock !== null} icon={Lightbulb} on={lit} label={lit ? '조명 끄기' : '조명 켜기'} small={sub('led', lit ? `지금 ${led}%` : '지금 꺼짐')}
          onClick={() => send('led', lit ? 0 : onLevel, lit ? { ledGrowLight: false, ledIntensity: 0 } : { ledGrowLight: true, ledIntensity: onLevel })} />
        <QBtn st={pendState('water')} lock={lock !== null} icon={Droplets} on={pumping} label={pumping ? '물 멈추기' : '물 주기'} small={sub('water', pumping ? '물 올리는 중' : '물통에서 트레이로')}
          onClick={() => (pumping ? send('water', false, { irrigationPump: false, nutrientValve: false }) : onWater())} />
        <QBtn st={pendState('outer')} lock={lock !== null} icon={Wind} on={venting} label={venting ? '환기 끄기' : '환기 켜기'} small={sub('outer', venting ? `배기팬 ${FAN_WORDS[outer]}` : '지금 꺼짐')}
          onClick={() => (venting ? send('outer', 0, { outerFan: false, outerFanSpeed: 0 }) : send('outer', 2, { outerFan: true, outerFanSpeed: 2 }))} />
        {/* 2026-11-26 미리보기: 바로하기 줄의 카메라 버튼. 누르면 큐브 그림 자리가 실시간 카메라로 바뀐다(잠금과 상관없이 볼 수 있음) */}
        <QBtn st={null} lock={false} icon={camera ? Box : Camera} on={camera} label={camera ? '그림 보기' : '카메라 보기'} small={camera ? '큐브 그림으로' : '실시간 영상'} onClick={onCamera} />
        <button type="button" className="dk-qmore" onClick={onMore}><SlidersHorizontal aria-hidden="true" />자세히 조절</button>
      </div>
      {lock && <p className="dk-qlock">{lock}</p>}
    </div>
  );
};

function useSnapshot(sn: string): string | null {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    let alive = true;
    let made: string | null = null;
    getSnapshots(sn, { limit: 1 })
      .then(async (list) => {
        const row = list.rows[0];
        if (!row) return;
        const blob = await getSnapshotBlob(sn, row.camera, row.date, row.file);
        if (!alive) return;
        made = URL.createObjectURL(blob);
        setUrl(made);
      })
      .catch(() => undefined); // 사진이 없으면 그림 확대로 대신한다
    return () => { alive = false; if (made) URL.revokeObjectURL(made); };
  }, [sn]);
  return url;
}

// ---------- 분석: 항목별 추이 (EC·CO₂·pH 는 2026-11-25 추가, pH 는 지금 값만) ----------
// 2026-11-29: 생육 추이 카드처럼 24시간 · 7일 · 30일을 고를 수 있다
const Analysis: React.FC<{ zone: ZoneConfig; m: Record<MetricKey, Metric> }> = ({ zone, m }) => {
  const [period, setPeriod] = useState(PERIODS[1]);
  const span = period.key === '-24h' ? '24시간' : period.key === '-7d' ? '7일' : '30일';
  return (
    <section className="dk-hero dk-analysis" aria-labelledby="dk-an-title">
      <div className="dk-hero-head dk-an-top">
        <div>
          <h1 id="dk-an-title">지난 {span} <span>기록</span></h1>
          <p>큐브가 실제로 잰 값만 그래프로 보여 줘요. 초록 띠는 좋아하는 범위예요.</p>
        </div>
        <div className="dk-an-period" role="radiogroup" aria-label="기간">
          {PERIODS.map((x) => (
            <button key={x.key} type="button" role="radio" aria-checked={period.key === x.key} className={period.key === x.key ? 'is-on' : ''} onClick={() => setPeriod(x)}>{x.label}</button>
          ))}
        </div>
      </div>
      <div className="dk-an-grid">
        {(['temp', 'air', 'soil', 'light'] as MetricKey[]).map((k) => (
          <div key={k} className="dk-an-card">
            <div className="dk-an-head"><b>{m[k].label}</b><span>지금 {val(m[k])}{m[k].value === null ? '' : m[k].unit}</span></div>
            <AreaChart sn={zone.id} metric={m[k]} start={period.key} every={period.every} variant="light" />
          </div>
        ))}
        {extraMetricsOf(zone).map((x) => (
          <div key={x.key} className="dk-an-card">
            <div className="dk-an-head"><b>{x.label}</b><span>지금 {extraText(x)}</span></div>
            {x.key === 'ph' ? <PhBar value={x.value} range={x.range} />
              : hasChart(x) && <AreaChart sn={zone.id} metric={x} start={period.key} every={period.every} variant="light" />}
          </div>
        ))}
      </div>
    </section>
  );
};

// ---------- 부드러운 영역 차트 ----------
function useHistory(sn: string, metric: ChartMetric, start: string, every: string) {
  const [points, setPoints] = useState<HistoryPoint[] | null>(null);
  const [error, setError] = useState(false);
  useEffect(() => {
    let alive = true;
    setPoints(null);
    setError(false);
    getHistory(sn, metric.field, start, every)
      .then((r) => { if (alive) setPoints(pointsFromRows(r.rows, metric.scale)); })
      .catch(() => { if (alive) setError(true); });
    return () => { alive = false; };
  }, [sn, metric.field, metric.scale, start, every]);
  return { points, error };
}

// pH: 기록 그래프가 없어서 0~14 막대에 지금 값을 점으로 보여 준다(2026-11-29).
// 작물표에 pH 범위가 없으면 대부분의 식물이 좋아하는 5.5~7.0 을 "일반 기준"으로 깐다.
const PhBar: React.FC<{ value: number | null; range: { min: number; max: number } | null }> = ({ value, range }) => {
  const band = range ?? { min: 5.5, max: 7.0 };
  const pct = (v: number) => `${(Math.min(14, Math.max(0, v)) / 14) * 100}%`;
  const word = value === null ? null : value < band.min ? '산성 쪽이에요' : value > band.max ? '알칼리 쪽이에요' : '알맞아요';
  return (
    <div className="dk-ph" role="img" aria-label={value === null ? 'pH 값 없음' : `pH ${value.toFixed(1)}, ${word}. 좋은 범위 ${band.min}~${band.max}`}>
      <div className="dk-ph-bar">
        <span className="dk-ph-band" style={{ left: pct(band.min), width: `calc(${pct(band.max)} - ${pct(band.min)})` }} />
        {value !== null && <span className={`dk-ph-dot ${word === '알맞아요' ? '' : 'is-warn'}`} style={{ left: pct(value) }}><b>{value.toFixed(1)}</b></span>}
      </div>
      <div className="dk-ph-scale" aria-hidden="true"><span>0 · 산성</span><span>7 · 중성</span><span>알칼리 · 14</span></div>
      <p className="dk-ph-note">{value === null ? '지금 값이 없어요' : word}<small>좋은 범위 {band.min}~{band.max}{range ? '' : ' (일반 기준)'}</small></p>
    </div>
  );
};

// 2026-11-29 그래프 읽기 쉽게:
// - 눈금선: 왼쪽 값 눈금(가로선), 아래 시간 눈금(세로 점선), 왼쪽 위에 단위
// - 가로축은 고른 기간 전체(24시간 · 7일 · 30일). 기록이 없는 앞부분은 비워 둔다
//   눈금은 24시간이면 6시간마다(0·6·12·18시), 7일이면 하루마다, 30일이면 5일마다
// - 말풍선: 그 시각의 값은 크게, 처음보다 변한 만큼(%p · °C)은 옆에 회색으로
const AreaChart: React.FC<{ sn: string; metric: ChartMetric; start: string; every: string; variant: 'lime' | 'light' }> = ({ sn, metric, start, every, variant }) => {
  const { points, error } = useHistory(sn, metric, start, every);
  const [pick, setPick] = useState<number | null>(null);
  const W = 300, H = 120, PAD = 6, PADL = 30, TOP = 18, BOT = 18;
  const shape = useMemo(() => {
    if (!points || points.length < 2) return null;
    const DAY = 86400000;
    const days = start === '-24h' ? 1 : start === '-7d' ? 7 : 30;
    const t1 = Math.max(Date.now(), points[points.length - 1].t);
    const t0 = t1 - days * DAY;
    const vs = points.map((p) => p.v);
    // 범위가 없는 항목(EC·CO₂)은 값만으로 축을 잡고 띠를 그리지 않는다
    const bounds = metric.range ? [metric.range.min, metric.range.max] : [];
    let lo0 = Math.min(...vs, ...bounds), hi0 = Math.max(...vs, ...bounds);
    // 값이 거의 같으면(예: EC 가 계속 0.00) 눈금이 한 줄만 생기므로 위아래로 여유를 준다
    const minSpan = Math.max(Math.abs(hi0) * 0.2, 4 * 10 ** -metric.decimals);
    if (hi0 - lo0 < minSpan) { const mid = (hi0 + lo0) / 2; lo0 = Math.max(0, mid - minSpan / 2); hi0 = lo0 + minSpan; }
    // 보기 좋은 눈금 간격(1·2·2.5·5 × 10^n)으로 위아래를 맞춘다
    const raw = (hi0 - lo0 || 1) / 4;
    const mag = 10 ** Math.floor(Math.log10(raw));
    const step = [1, 2, 2.5, 5, 10].map((k) => k * mag).find((k) => k >= raw) ?? 10 * mag;
    const lo = Math.floor(lo0 / step) * step, hi = Math.ceil(hi0 / step) * step;
    const span = hi - lo || 1;
    const yTicks: number[] = [];
    for (let v = lo; v <= hi + step / 2; v += step) yTicks.push(Number(v.toFixed(6)));
    const X = (t: number) => PADL + ((t - t0) / (t1 - t0 || 1)) * (W - PADL - PAD);
    const Y = (v: number) => H - BOT - ((v - lo) / span) * (H - BOT - TOP);
    let xTicks: number[];
    if (days === 1) {
      const last = new Date(t1); last.setMinutes(0, 0, 0); last.setHours(last.getHours() - (last.getHours() % 6));
      xTicks = [];
      for (let t = last.getTime(); t >= t0; t -= 6 * 3600000) xTicks.unshift(t);
    } else {
      const each = days === 7 ? 1 : 5;
      const last = new Date(t1); last.setHours(0, 0, 0, 0);
      xTicks = [];
      for (let t = last.getTime(); t >= t0; t -= each * DAY) xTicks.unshift(t);
    }
    const xy = points.map((p) => [X(p.t), Y(p.v)] as [number, number]);
    // 부드러운 곡선. 기록이 빈 구간에서는 끊는다(chartPath.ts)
    const { line: d, area } = chartPaths(xy, points.map((p) => p.t), everyMs(every), H - BOT);
    const band = metric.range ? { y1: Y(metric.range.max), y2: Y(metric.range.min) } : null;
    const yDec = step < 0.1 ? 2 : step < 1 ? 1 : 0;
    const grid = { y: yTicks.map((v) => ({ v, y: Y(v) })), x: xTicks.map((t) => ({ t, x: X(t) })), yDec };
    return { d, area, xy, band, t0, t1, grid };
  }, [points, metric.range?.min, metric.range?.max, every, start]);

  if (error) return <p className="dk-chart-msg">기록을 불러오지 못했어요.</p>;
  if (!points) return <p className="dk-chart-msg">기록을 불러오는 중…</p>;
  if (!shape) return <p className="dk-chart-msg">아직 그래프로 보여 줄 기록이 없어요.</p>;
  // 기록이 전부 0이면 센서가 값을 못 읽는 경우가 대부분이다(예: EC 센서 미연결)
  if (points.every((p) => p.v === 0)) return <p className="dk-chart-msg dk-chart-zero">{metric.label} 값이 계속 0이에요<small>센서가 연결돼 있는지 확인해 주세요</small></p>;
  const i = pick ?? shape.xy.length - 1;
  const [px, py] = shape.xy[i];
  const diff = points[i].v - points[0].v;
  const unitSp = (u: string) => (/^[A-Za-z]/.test(u) ? ` ${u}` : u);
  const diffText = `${diff >= 0 ? '+' : ''}${diff.toFixed(metric.decimals)}${metric.unit === '%' ? '%p' : unitSp(metric.unit)}`;
  const valueText = `${points[i].v.toFixed(metric.decimals)}${/^[A-Za-z]/.test(metric.unit) ? ` ${metric.unit}` : metric.unit}`;
  // 가로축 글자: 24시간은 시각, 7일 · 30일은 날짜(11/23). 말풍선은 7일 · 30일일 때 날짜와 시각을 같이
  const hm = (t: number) => new Date(t).toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit', hour12: false });
  const md = (t: number) => { const x = new Date(t); return `${x.getMonth() + 1}/${x.getDate()}`; };
  const tick = (t: number) => (start === '-24h' ? hm(t) : md(t));
  const pillTime = (t: number) => (start === '-24h' ? hm(t) : `${md(t)} ${hm(t)}`);
  return (
    <div className={`dk-chart dk-chart-${variant}`}>
      <svg viewBox={`0 0 ${W} ${H}`} role="img"
        aria-label={`${metric.label} ${start === '-24h' ? '24시간' : start === '-7d' ? '7일' : '30일'} 추이, 지금 ${valueText}, 처음보다 ${diffText}`}
        onPointerMove={(e) => {
          const r = (e.currentTarget as SVGSVGElement).getBoundingClientRect();
          const x = ((e.clientX - r.left) / r.width) * W;
          let best = 0;
          shape.xy.forEach(([qx], j) => { if (Math.abs(qx - x) < Math.abs(shape.xy[best][0] - x)) best = j; });
          setPick(best);
        }}
        onPointerLeave={() => setPick(null)}>
        <defs>
          <linearGradient id={`dk-fill-${variant}-${metric.key}`} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" className="dk-chart-stop" stopOpacity=".18" />
            <stop offset="1" className="dk-chart-stop" stopOpacity="0" />
          </linearGradient>
        </defs>
        {shape.band && <rect x={PADL} y={shape.band.y1} width={W - PADL - PAD} height={Math.max(0, shape.band.y2 - shape.band.y1)} className="dk-chart-band" />}
        {shape.grid.x.map((g, j) => <line key={`gx${j}`} x1={g.x} x2={g.x} y1={TOP} y2={H - BOT} className="dk-chart-grid is-x" />)}
        {shape.grid.y.map((g, j) => (
          <g key={`gy${j}`}>
            <line x1={PADL} x2={W - PAD} y1={g.y} y2={g.y} className={`dk-chart-grid ${j === 0 ? 'is-base' : ''}`} />
            <text x={PADL - 5} y={g.y + 3} textAnchor="end" className="dk-chart-tick dk-chart-ytick">{g.v.toFixed(shape.grid.yDec)}</text>
          </g>
        ))}
        <path d={shape.area} fill={`url(#dk-fill-${variant}-${metric.key})`} />
        <path d={shape.d} className="dk-chart-line" strokeLinecap="round" />
        <line x1={px} x2={px} y1={TOP} y2={H - BOT} className="dk-chart-guide" />
        <circle cx={px} cy={py} r="4.5" className="dk-chart-dot" />
        {shape.grid.x.map((g, j) => (
          <text key={`tx${j}`} x={g.x} y={H - 4} textAnchor={g.x - PADL < 12 ? 'start' : W - PAD - g.x < 12 ? 'end' : 'middle'} className="dk-chart-tick">{tick(g.t)}</text>
        ))}
        <text x={0} y={TOP - 9} className="dk-chart-tick dk-chart-unit">{metric.unit}</text>
      </svg>
      {/* 말풍선이 카드 밖으로 나가지 않게: 점이 오른쪽 반이면 말풍선 오른쪽 끝을, 왼쪽 반이면 왼쪽 끝을 점에 맞춘다 */}
      <span className={`dk-chart-pill ${px > W / 2 ? 'is-right' : 'is-left'}`} style={{ left: `${(px / W) * 100}%`, top: `${(py / H) * 100}%` }}>
        <b className="dk-pill-val">{valueText}</b>
        <span className="dk-pill-diff" title="고른 기간의 처음보다 변한 만큼">{diffText}</span>
        <small>{pillTime(points[i].t)}</small>
      </span>
    </div>
  );
};

// ---------- 오른쪽 카드 a: 생육 추이 ----------
const PERIODS = [
  { key: '-24h', label: '24시간', every: '15m' },
  { key: '-7d', label: '7일', every: '2h' },
  { key: '-30d', label: '전체(30일)', every: '6h' },
];

const TrendCard: React.FC<{ zone: ZoneConfig; m: Record<MetricKey, Metric> }> = ({ zone, m }) => {
  const [period, setPeriod] = useState(PERIODS[0]);
  const [key, setKey] = useState<'soil' | 'temp' | 'air'>('soil');
  return (
    <section className="dk-card dk-trend" aria-labelledby="dk-trend-title">
      <div className="dk-card-head">
        <h2 id="dk-trend-title">생육 추이</h2>
        <label className="dk-select">
          <span className="sr-only">기간</span>
          <select value={period.key} onChange={(e) => setPeriod(PERIODS.find((x) => x.key === e.target.value) ?? PERIODS[0])}>
            {PERIODS.map((x) => <option key={x.key} value={x.key}>{x.label}</option>)}
          </select>
          <ChevronDown aria-hidden="true" />
        </label>
      </div>
      <div className="dk-trend-keys" role="radiogroup" aria-label="볼 항목">
        {(['soil', 'temp', 'air'] as const).map((k) => (
          <button key={k} type="button" role="radio" aria-checked={key === k} className={key === k ? 'is-on' : ''} onClick={() => setKey(k)}>{m[k].label}</button>
        ))}
      </div>
      <AreaChart sn={zone.id} metric={m[key]} start={period.key} every={period.every} variant="lime" />
      <p className="dk-trend-read">
        <b className={isOffM(m[key]) ? 'is-warn' : ''}>{withWord(m[key], m[key].unit)}</b>
        <small>지금 · 좋아하는 범위 {m[key].range.min}~{m[key].range.max}{m[key].unit}</small>
      </p>
    </section>
  );
};

// ---------- 오른쪽 카드 b: 큐브 상태 ----------
const StatusCard: React.FC<{ zone: ZoneConfig; a: ActuatorState; m: Record<MetricKey, Metric>; ago: string | null; onOpen: () => void }> = ({ zone, a, m, ago, onOpen }) => {
  // 2026-11-29 사용자 결정: 맨 위에 '현재 큐브 상태'를 문장으로 요약(제목 한 줄 + 설명 두세 문장), 아래에 숫자 칸 4개 + 흙 pH.
  //   pH 는 센서 값이 있을 때만 칸을 보여 준다(0~14 막대). 작물표에 pH 범위가 없으면 일반 기준 5.5~7.0.
  const live = zone.live;
  const lv = (x: Metric) => levelOf(x.value, x.range);
  const off = (x: Metric) => { const l = lv(x); return l === 'low' || l === 'high'; };
  const ph = extraMetricsOf(zone).find((x) => x.key === 'ph') ?? null;
  const phBand = ph?.range ?? { min: 5.5, max: 7.0 };
  const phV = ph?.value ?? null;
  const phLv: 'low' | 'ok' | 'high' | null = phV === null ? null : phV < phBand.min ? 'low' : phV > phBand.max ? 'high' : 'ok';
  const led = reportedOf(a, 'led') as number, inner = reportedOf(a, 'inner') as number, outer = reportedOf(a, 'outer') as number;

  // 제목: 가장 먼저 챙길 것 하나(흙 → 온도 → 습도 → 빛 → pH 순). 없으면 잘 지낸다는 말
  const head = !live ? '큐브와 연락이 끊겼어요'
    : lv(m.soil) === 'low' ? '흙이 말라서 물이 필요해요'
      : lv(m.soil) === 'high' ? '흙이 너무 촉촉해요'
        : lv(m.temp) === 'high' ? '큐브 안이 조금 더워요'
          : lv(m.temp) === 'low' ? '큐브 안이 조금 추워요'
            : lv(m.air) === 'low' ? '공기가 건조해요'
              : lv(m.air) === 'high' ? '공기가 습해요'
                : lv(m.light) === 'low' ? '빛이 부족해요'
                  : phLv === 'low' ? '흙이 산성 쪽이에요'
                    : phLv === 'high' ? '흙이 알칼리 쪽이에요'
                      : '식물이 잘 지내고 있어요';
  const warn = live && (off(m.soil) || off(m.temp) || off(m.air) || off(m.light) || (phLv !== null && phLv !== 'ok'));

  // 설명: 숫자는 아래 칸에만 두고, 문장은 두 줄로 — ① 큐브 안 공기(흙이 괜찮으면 흙도) ② 장치가 하는 일
  const lines: string[] = [];
  if (!live) lines.push('전원과 와이파이를 확인해 주세요.', `아래 숫자는 ${ago ? `${ago} ` : ''}마지막으로 받은 값이에요.`);
  else {
    if (m.temp.value !== null || m.air.value !== null) {
      // 둘 다 벗어나면 "조금 덥고 건조해요"처럼 이어 쓴다
      const tConn = lv(m.temp) === 'high' ? '조금 덥고' : '조금 춥고';
      const bad = off(m.temp) && off(m.air) ? `${tConn} ${word(m.air)}` : off(m.temp) ? word(m.temp) : off(m.air) ? word(m.air) : '';
      const soilOk = m.soil.value !== null && !off(m.soil);
      lines.push(bad ? `큐브 안이 ${bad}.` : soilOk ? '큐브 안 공기도, 흙도 알맞아요.' : '큐브 안 공기는 알맞아요.');
    }
    const lightPart = led > 0 ? '조명은 켜져 있고' : '조명은 꺼져 있고';
    const act = a.irrigationPump ? '물을 올리는 중이에요' : outer > 0 ? '환기 팬이 돌고 있어요' : inner > 0 ? '순환팬이 돌고 있어요' : '팬은 쉬고 있어요';
    lines.push(`${lightPart} ${act}${a.autoMode ? ' · 자동 돌보기 중' : ''}.`);
  }
  const pct = (v: number) => `${(Math.min(14, Math.max(0, v)) / 14) * 100}%`;
  return (
    <section className="dk-card dk-status" aria-labelledby="dk-status-title">
      <div className="dk-card-head">
        <h2 id="dk-status-title">큐브 상태 <span>· {live ? '실시간' : `연결 끊김${ago ? ` · ${ago} 값` : ''}`}</span></h2>
        <button type="button" className="dk-open-ctl" onClick={onOpen} aria-label="조작 서랍 열기">조작<ArrowUpRight aria-hidden="true" /></button>
      </div>
      <div className={`dk-sum ${!live ? 'is-off' : warn ? 'is-warn' : 'is-ok'}`} role="status">
        <b>{head}</b>
        <small>{lines.join(' ')}</small>
      </div>
      <div className={`dk-tiles ${live ? '' : 'is-stale'}`}>
        <div className={`dk-tile ${off(m.soil) ? 'is-warn' : ''}`}>
          <small>흙 촉촉함</small>
          <b>{m.soil.value === null ? '—' : `${val(m.soil)}%`}</b>
        </div>
        <div className={`dk-tile ${off(m.temp) || off(m.air) ? 'is-warn' : ''}`}>
          <small>온도 · 습도</small>
          <b><span className={off(m.temp) ? 'dk-w' : ''}>{m.temp.value === null ? '—' : `${val(m.temp)}°`}</span> · <span className={off(m.air) ? 'dk-w' : ''}>{m.air.value === null ? '—' : `${val(m.air)}%`}</span></b>
        </div>
        <div className="dk-tile">
          <small>조명</small>
          <b>{!live ? '—' : led > 0 ? `${led}%` : '꺼짐'}</b>
        </div>
        <div className="dk-tile">
          <small>급수</small>
          <b>{!live ? '—' : a.irrigationPump ? '물 주는 중' : '대기'}</b>
        </div>
        {phV !== null && (
          <div className={`dk-tile dk-tile-ph ${phLv !== 'ok' ? 'is-warn' : ''}`} role="img" aria-label={`흙 pH ${phV.toFixed(1)}, 좋은 범위 ${phBand.min}~${phBand.max}`}>
            <div className="dk-ph-row"><small>흙 pH</small><b>{phV.toFixed(1)}</b></div>
            <div className="dk-ph-mini" aria-hidden="true">
              <span className="dk-ph-mini-band" style={{ left: pct(phBand.min), width: `calc(${pct(phBand.max)} - ${pct(phBand.min)})` }} />
              <span className="dk-ph-mini-dot" style={{ left: pct(phV) }} />
            </div>
            <div className="dk-ph-mini-scale" aria-hidden="true"><span>산성</span><span>중성</span><span>알칼리</span></div>
          </div>
        )}
      </div>
    </section>
  );
};

// ---------- 조작 서랍 ----------
const Drawer: React.FC<{
  zone: ZoneConfig; a: ActuatorState; canControl: boolean; crops: CropProfile[]; cropAssigned: boolean;
  onClose: () => void; send: (k: DeviceKey, target: number | boolean, updates: Partial<ActuatorState>) => void;
  pendState: (k: DeviceKey) => 'waiting' | 'late' | null; onToggleAuto: () => void; onWater: () => void; onSetCrop: (id: string | null) => void;
  onApply: (u: Partial<ActuatorState>) => void; presetsHref: string | null;
}> = ({ zone, a, canControl, crops, cropAssigned, onClose, send, pendState, onToggleAuto, onWater, onSetCrop, onApply, presetsHref }) => {
  // 2026-12-02 사용자 요청: 수동 조작에서 저장해 둔 환경(프리셋)을 그때그때 골라 적용
  const saved = (() => { try { return readPresets().filter((x) => x.zoneId === zone.id); } catch { return []; } })();
  const live = zone.live;
  const locked = !canControl || a.autoMode || !live;
  const [led, setLed] = useState(a.ledGrowLight ? a.ledIntensity : 0);
  const [dragging, setDragging] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const shownLed = a.ledGrowLight ? a.ledIntensity : 0;
  useEffect(() => { if (!dragging) setLed(shownLed); }, [shownLed, dragging]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [onClose]);
  const pumpMax = zone.device?.pumpMaxMs ? Math.round(zone.device.pumpMaxMs / 1000) : null;
  const Pend: React.FC<{ k: DeviceKey }> = ({ k }) => {
    const s = pendState(k);
    if (s === 'waiting') return <p className="dk-pend"><Loader2 className="dk-spin" aria-hidden="true" />장치 응답을 기다리는 중</p>;
    if (s === 'late') return <p className="dk-pend is-late">장치가 아직 응답하지 않았어요 · 표시는 장치가 보고한 상태예요</p>;
    return null;
  };
  return (
    <div className="dk-drawer-back" onClick={onClose}>
      <aside className="dk-drawer" role="dialog" aria-modal="true" aria-labelledby="dk-drawer-title" onClick={(e) => e.stopPropagation()}>
        <div className="dk-card-head">
          <h2 id="dk-drawer-title">큐브 조작 <span>· 큐브 전체에 적용</span></h2>
          <button type="button" className="dk-round" onClick={onClose} aria-label="닫기"><X aria-hidden="true" /></button>
        </div>
        <p className="dk-drawer-note">
          {!live ? '큐브와 연락이 안 돼요. 연결되면 조작할 수 있어요.'
            : !canControl ? '보기 전용이에요. 큐브 주인만 조작할 수 있어요.'
              : a.autoMode ? '자동 돌보기 중이에요. 직접 조작하려면 아래에서 끄세요.'
                : '누르면 큐브로 바로 보내요. 표시는 장치가 보고한 상태를 따라가요.'}
        </p>

        <section className="dk-presets" aria-labelledby="dk-presets-title">
          <div className="dk-presets-head">
            <h3 id="dk-presets-title">프리셋으로 한 번에</h3>
            {presetsHref && <Link to={presetsHref} className="dk-presets-more">저장 · 관리 <ChevronRight aria-hidden="true" /></Link>}
          </div>
          <div className="dk-presets-list">
            {saved.map((x) => (
              <button key={x.id} type="button" className={`dk-preset is-saved ${a.activePresetId === x.id ? 'is-on' : ''}`} disabled={locked} onClick={() => onApply(presetUpdates(x))}>
                <b>{x.name}</b><small>저장한 설정</small>
              </button>
            ))}
            {QUICK_PRESETS.map((x) => (
              <button key={x.id} type="button" className={`dk-preset ${a.activePresetName === x.name && !a.activePresetId ? 'is-on' : ''}`} disabled={locked} onClick={() => onApply(x.updates)}>
                <b>{x.name}</b><small>{x.desc}</small>
              </button>
            ))}
          </div>
          {saved.length === 0 && <p className="dk-presets-note">지금 상태를 프리셋 페이지에서 저장해 두면 여기서 바로 고를 수 있어요.</p>}
        </section>

        <fieldset className="dk-ctl" disabled={locked}>
          <div className="dk-ctl-row">
            <span className="dk-ctl-name"><Lightbulb aria-hidden="true" />조명 <b>{live ? (shownLed > 0 ? `켜짐 ${shownLed}%` : '꺼짐') : '—'}</b></span>
            <button type="button" role="switch" aria-checked={shownLed > 0} className={`dk-switch ${shownLed > 0 ? 'is-on' : ''}`}
              onClick={() => send('led', shownLed > 0 ? 0 : 70, shownLed > 0 ? { ledGrowLight: false, ledIntensity: 0 } : { ledGrowLight: true, ledIntensity: 70 })}>
              <span aria-hidden="true" /><span className="sr-only">조명 {shownLed > 0 ? '끄기' : '켜기'}</span>
            </button>
          </div>
          <label className="dk-slider">
            <span>밝기 {led}%</span>
            <input type="range" min="0" max="100" step="5" value={led}
              onPointerDown={() => setDragging(true)}
              onPointerUp={() => setDragging(false)}
              onChange={(e) => {
                const v = Number(e.target.value);
                setLed(v);
                send('led', v, v > 0 ? { ledGrowLight: true, ledIntensity: v } : { ledGrowLight: false, ledIntensity: 0 });
              }} />
          </label>
          <Pend k="led" />

          {(['inner', 'outer'] as const).map((k) => {
            const now = reportedOf(a, k) as number;
            return (
              <div key={k} className="dk-ctl-block">
                <span className="dk-ctl-name">{k === 'inner' ? <Wind aria-hidden="true" /> : <Fan aria-hidden="true" />}{k === 'inner' ? '순환팬 · 안에서 돌려요' : '환기팬 · 밖으로 내보내요'} <b>{live ? FAN_WORDS[now] : '—'}</b></span>
                <div className="dk-pills">
                  {FAN_WORDS.map((w, n) => (
                    <button key={w} type="button" aria-pressed={live && now === n} className={live && now === n ? 'is-on' : ''}
                      onClick={() => send(k, n, k === 'inner' ? { innerFan: n > 0, innerFanSpeed: n } : { outerFan: n > 0, outerFanSpeed: n })}>{w}</button>
                  ))}
                </div>
                <Pend k={k} />
              </div>
            );
          })}

          <div className="dk-ctl-block">
            <span className="dk-ctl-name"><Droplets aria-hidden="true" />물 주기 <b>{live ? (a.irrigationPump ? '물 주는 중' : '대기') : '—'}</b></span>
            {a.irrigationPump && live
              ? <button type="button" className="dk-water is-on" onClick={() => send('water', false, { irrigationPump: false, nutrientValve: false })}>물 주기 멈추기</button>
              : <button type="button" className="dk-water" onClick={() => setConfirm(true)}>물 주기</button>}
            <Pend k="water" />
          </div>
        </fieldset>

        <div className="dk-ctl-row dk-auto">
          <span className="dk-ctl-name"><Sun aria-hidden="true" />자동 돌보기 <b>{a.autoMode ? '켜짐' : '꺼짐'}</b></span>
          <button type="button" role="switch" aria-checked={a.autoMode} className={`dk-switch ${a.autoMode ? 'is-on' : ''}`}
            disabled={!canControl || !live || (!cropAssigned && !a.autoMode)} onClick={onToggleAuto}
            title={!cropAssigned && !a.autoMode ? '식물을 먼저 골라 주세요' : undefined}>
            <span aria-hidden="true" /><span className="sr-only">자동 돌보기 {a.autoMode ? '끄기' : '켜기'}</span>
          </button>
        </div>
        {!cropAssigned && (
          <label className="dk-crop">식물 고르기 (자동 돌보기와 좋아하는 범위에 쓰여요)
            <select disabled={!canControl} defaultValue="" onChange={(e) => e.target.value && onSetCrop(e.target.value)}>
              <option value="">골라 주세요</option>
              {crops.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
            </select>
          </label>
        )}

        {confirm && (
          <div className="dk-confirm" role="alertdialog" aria-modal="true" aria-labelledby="dk-confirm-title">
            <h3 id="dk-confirm-title">물을 줄까요?</h3>
            <p>아래 물통의 물을 화분 밑 트레이로 올려요. 큐브 안 모든 화분에 함께 물이 가요.{pumpMax ? ` 펌프는 최대 ${pumpMax}초 뒤 자동으로 멈춰요.` : ' 펌프는 정해진 시간이 지나면 자동으로 멈춰요.'}</p>
            <div className="dk-confirm-btns">
              <button type="button" className="dk-btn-ghost" onClick={() => setConfirm(false)}>취소</button>
              <button type="button" className="dk-water" onClick={() => { setConfirm(false); onWater(); }}>물 주기</button>
            </div>
          </div>
        )}
      </aside>
    </div>
  );
};
