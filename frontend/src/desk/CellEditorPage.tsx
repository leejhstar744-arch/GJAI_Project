import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Camera, Ruler, Save, Sparkles, Wand2 } from 'lucide-react';
import type { ZoneConfig } from '../types/smartfarm';
import { getCameras, getSnapshotBlob, getSnapshots } from '../lib/backend';
import { HeightCalibPanel, type CalibSample } from './HeightCalibPanel';

// 2026-12-02 미리보기: '칸 판별기 및 높이 모듈 설정'(팀 시안 cell_editor_theme_candidates_v2 의 A 포레스트 라이트)을
// 대시보드 개발자 메뉴 페이지로. 지금은 화면만(구멍 · 식물 표는 crop_monitor/config 사본). 저장 · 자동 찾기는 서버 API 가 생기면 연결.

type Cam = 'CL' | 'CR';
type Pt = [number, number];
// crop_monitor/config/rose/holes.yaml 사본(정규화 좌표 [x, y])
const HOLES: Record<Cam, Record<string, Pt>> = {
  CL: { R1C1: [0.1375, 0.2617], R1C2: [0.3552, 0.2561], R1C3: [0.5479, 0.2422], R1C4: [0.7271, 0.2353], R2C1: [0.1552, 0.5117], R2C2: [0.35, 0.4978], R2C3: [0.5437, 0.4853], R2C4: [0.7542, 0.4978], R3C1: [0.1521, 0.7783], R3C2: [0.3615, 0.7589], R3C3: [0.5437, 0.7603], R3C4: [0.7344, 0.7381] },
  CR: { R1C1: [0.2104, 0.1728], R1C2: [0.3896, 0.1978], R1C3: [0.5813, 0.1867], R1C4: [0.7667, 0.1881], R2C1: [0.2, 0.4492], R2C2: [0.4052, 0.4478], R2C3: [0.5854, 0.4478], R2C4: [0.7854, 0.4422], R3C1: [0.1833, 0.727], R3C2: [0.3958, 0.6978], R3C3: [0.601, 0.7131], R3C4: [0.7604, 0.6825] },
};
// crop_monitor/config/rose/growth.yaml layout.plants 사본(O = 식물)
const PLANTS = [['X', 'O', 'X', 'O'], ['O', 'X', 'O', 'X'], ['X', 'O', 'X', 'O']];
const CELLS = PLANTS.flatMap((row, r) => row.map((_, c) => `R${r + 1}C${c + 1}`));

async function camPhoto(sn: string, cam: Cam): Promise<string | null> {
  try {
    const cams = (await getCameras()).filter((c) => c.cube === sn);
    const pick = cams.find((c) => c.sn.toUpperCase().endsWith(cam === 'CL' ? '-C1' : '-C2')) ?? (cam === 'CL' ? cams[0] : cams[1]);
    if (!pick) return null;
    const row = (await getSnapshots(sn, { cam: pick.sn, limit: 1 })).rows[0];
    if (!row) return null;
    return URL.createObjectURL(await getSnapshotBlob(sn, row.camera, row.date, row.file));
  } catch {
    return null;
  }
}

export const CellEditorPage: React.FC<{ zones: ZoneConfig[]; photoOverride?: Partial<Record<Cam, string>>; calibSample?: CalibSample }> = ({ zones, photoOverride, calibSample }) => {
  const [tab, setTab] = useState<'cells' | 'height'>('cells');
  const zone = zones[0] ?? null;
  const [cam, setCam] = useState<Cam>('CL');
  const [holes, setHoles] = useState<Record<Cam, Record<string, Pt>>>(HOLES);
  const [plants, setPlants] = useState<string[][]>(PLANTS);
  const [photos, setPhotos] = useState<Partial<Record<Cam, string | null>>>({});
  const [height, setHeight] = useState(false); // crops.yaml height.enabled 사본(지금 false)
  const drag = useRef<{ id: string; box: DOMRect } | null>(null);
  const other: Cam = cam === 'CL' ? 'CR' : 'CL';

  useEffect(() => {
    if (!zone) return;
    let alive = true;
    for (const c of ['CL', 'CR'] as Cam[]) {
      if (photoOverride?.[c]) { setPhotos((p) => ({ ...p, [c]: photoOverride[c] })); continue; }
      void camPhoto(zone.id, c).then((u) => { if (alive) setPhotos((p) => ({ ...p, [c]: u })); });
    }
    return () => { alive = false; };
  }, [zone?.id, photoOverride]);

  const changed = useMemo(() => plants.flat().filter((v, i) => v !== PLANTS.flat()[i]).length, [plants]);
  const plantCount = plants.flat().filter((v) => v === 'O').length;
  const moved = useMemo(() => Object.keys(HOLES.CL).filter((k) => (['CL', 'CR'] as Cam[]).some((c) => holes[c][k][0] !== HOLES[c][k][0] || holes[c][k][1] !== HOLES[c][k][1])).length, [holes]);

  const onDown = (id: string) => (e: React.PointerEvent) => {
    const box = (e.currentTarget.parentElement as HTMLElement).getBoundingClientRect();
    drag.current = { id, box };
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
  };
  const onMove = (e: React.PointerEvent) => {
    const d = drag.current;
    if (!d) return;
    const x = Math.min(1, Math.max(0, (e.clientX - d.box.left) / d.box.width));
    const y = Math.min(1, Math.max(0, (e.clientY - d.box.top) / d.box.height));
    if (e.shiftKey) {
      // Shift: 격자 전체를 함께 옮긴다
      const [ox, oy] = holes[cam][d.id];
      const dx = x - ox, dy = y - oy;
      setHoles((h) => ({ ...h, [cam]: Object.fromEntries(Object.entries<Pt>(h[cam]).map(([k, [hx, hy]]) => [k, [hx + dx, hy + dy] as Pt])) }));
    } else {
      setHoles((h) => ({ ...h, [cam]: { ...h[cam], [d.id]: [x, y] } }));
    }
  };
  const onUp = () => { drag.current = null; };

  const cellOf = (id: string) => { const m = /R(\d)C(\d)/.exec(id)!; return { r: Number(m[1]) - 1, c: Number(m[2]) - 1 }; };
  const toggle = (id: string) => {
    const { r, c } = cellOf(id);
    setPlants((p) => p.map((row, i) => (i !== r ? row : row.map((v, j) => (j !== c ? v : v === 'O' ? 'X' : 'O')))));
  };

  if (!zone) return <p className="panel p-6 text-sm text-ink-muted">연결된 큐브가 없어요.</p>;

  return (
    <section className="ce" aria-labelledby="ce-title">
      <div className="ce-head">
        <div>
          <h2 id="ce-title">칸 · 높이 설정</h2>
          <small>{zone.code} · {tab === 'cells' ? '트레이 3행 × 4열 · 사진 위 원을 끌어 구멍 위치를 맞추고, 칸을 눌러 식물 있음/없음을 바꿔요' : '체커보드 사진으로 두 카메라의 높이 계산을 다시 맞춰요'}</small>
        </div>
        <span className="ce-tag">미리보기 · 저장은 서버 연결 뒤</span>
      </div>

      <div className="ce-seg ce-tabs" role="tablist" aria-label="설정 종류">
        <button type="button" role="tab" aria-selected={tab === 'cells'} className={tab === 'cells' ? 'is-on' : ''} onClick={() => setTab('cells')}>칸 설정</button>
        <button type="button" role="tab" aria-selected={tab === 'height'} className={tab === 'height' ? 'is-on' : ''} onClick={() => setTab('height')}>높이 보정</button>
      </div>

      {tab === 'height' && <HeightCalibPanel sample={calibSample} />}
      <div className="ce-body" hidden={tab !== 'cells'}>
        {/* 왼쪽: 사진 · 카메라 · 자동 맞추기 */}
        <aside className="ce-side">
          <h4>편집할 카메라</h4>
          <div className="ce-seg" role="radiogroup" aria-label="편집할 카메라">
            {(['CL', 'CR'] as Cam[]).map((c) => (
              <button key={c} type="button" role="radio" aria-checked={cam === c} className={cam === c ? 'is-on' : ''} onClick={() => setCam(c)}>
                <Camera aria-hidden="true" />{c === 'CL' ? '왼쪽 CL' : '오른쪽 CR'}
              </button>
            ))}
          </div>
          <h4>구멍 위치</h4>
          <p className="ce-note">원 하나를 끌면 그 구멍만, <b>Shift</b> 를 누른 채 끌면 격자 전체가 움직여요.</p>
          <p className="ce-note">옮긴 구멍 <b>{moved}</b>개</p>
          <button type="button" className="ce-btn" onClick={() => setHoles(HOLES)} disabled={moved === 0}>처음 위치로</button>
          <h4>자동으로 맞추기</h4>
          <button type="button" className="ce-btn is-main" disabled title="서버(crop_monitor hole_finder) 연결 뒤 사용"><Wand2 aria-hidden="true" />밝기로 자동 찾기</button>
          <button type="button" className="ce-btn" disabled title="서버 연결 뒤 사용"><Sparkles aria-hidden="true" />AI로 다듬기</button>
        </aside>

        {/* 가운데: 사진 + 구멍 원 */}
        <div className="ce-main">
          <div className="ce-photo" onPointerMove={onMove} onPointerUp={onUp} onPointerLeave={onUp}>
            {photos[cam] ? <img src={photos[cam]!} alt={`${cam} 카메라 사진`} draggable={false} /> : <div className="ce-nophoto">{photos[cam] === null ? `${cam} 사진 없음` : '사진을 불러오는 중…'}</div>}
            {CELLS.map((id) => {
              const [x, y] = holes[cam][id];
              const { r, c } = cellOf(id);
              const on = plants[r][c] === 'O';
              return (
                <button key={id} type="button" className={`ce-ring ${on ? 'is-plant' : ''}`} style={{ left: `${x * 100}%`, top: `${y * 100}%` }}
                  onPointerDown={onDown(id)} aria-label={`${id} 구멍 위치(끌어서 옮기기)`}>
                  <span>{id}</span>
                </button>
              );
            })}
          </div>
          <div className="ce-other">
            {photos[other] ? <img src={photos[other]!} alt={`${other} 카메라 사진`} /> : <span>{other} 사진</span>}
            <small>{other} 사진 (보기만) · 위에서 카메라를 바꾸면 편집</small>
          </div>
        </div>

        {/* 오른쪽: 칸 표 · 저장 · 높이 모듈 */}
        <aside className="ce-right">
          <section className="ce-card">
            <h4>트레이 칸 <small>누르면 식물 있음/없음</small></h4>
            <div className="ce-tiles">
              {CELLS.map((id) => {
                const { r, c } = cellOf(id);
                const on = plants[r][c] === 'O';
                const diff = plants[r][c] !== PLANTS[r][c];
                return (
                  <button key={id} type="button" className={`ce-tile ${on ? 'is-plant' : ''} ${diff ? 'is-diff' : ''}`} onClick={() => toggle(id)} aria-pressed={on}>
                    <b>{id}</b><small>{on ? '식물' : '빈 칸'}</small>
                  </button>
                );
              })}
            </div>
            <div className="ce-met">
              <div><small>식물 칸</small><b>{plantCount}</b></div>
              <div><small>바뀐 칸</small><b>{changed}</b></div>
              <div className={changed || moved ? 'is-warn' : ''}><small>저장 안 한 변경</small><b>{changed + moved ? '있음' : '없음'}</b></div>
            </div>
          </section>
          <section className="ce-card">
            <h4>저장</h4>
            <button type="button" className="ce-btn is-main" disabled title="서버 연결 뒤 사용"><Save aria-hidden="true" />구멍 위치 저장</button>
            <button type="button" className="ce-btn" disabled title="서버 연결 뒤 사용">식물 위치 표 저장</button>
          </section>
          <section className="ce-card">
            <h4><Ruler aria-hidden="true" />높이 모듈</h4>
            <label className="ce-switch">
              <button type="button" role="switch" aria-checked={height} className={`dk-switch ${height ? 'is-on' : ''}`} onClick={() => setHeight((v) => !v)}><span aria-hidden="true" /></button>
              높이 계산 {height ? '켜짐' : '꺼짐'}
            </label>
            <p className="ce-note">끄면 보고서에 '높이 끔'으로 나와요(지금 서버 설정: 꺼짐).</p>
          </section>
        </aside>
      </div>
    </section>
  );
};
