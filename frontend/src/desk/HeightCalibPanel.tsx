import React, { useState } from 'react';
import { Check, Clock3, Play, RotateCcw } from 'lucide-react';

// 2026-12-03 미리보기: '높이 보정 A — 체커보드 재보정'(팀 도구 화면)을 대시보드 칸 설정 페이지의 탭으로.
// 계산은 crop_monitor/scripts/height/calib_manager.py 에만 있다(웹 API 없음) → sample 이 없으면 실행 · 적용 · 되돌리기는 꺼 둔다.

export interface CalibRow { id: string; source: string; baseline: number; dy: number; note: string }
export interface CalibSample {
  image: string;
  seconds: number;
  row: CalibRow;
  photoBaseline: number;
  pairs: number;
  focal: number;
  floorCm: number;
  boards: number[];
  extra: CalibRow[];
}

// crop_monitor/config/stereo/history 사본
const HISTORY: CalibRow[] = [
  { id: '20261130T130852_A', source: 'A', baseline: 36.5, dy: 0.073, note: '체커보드 재보정' },
  { id: '20261130T114817_A', source: 'A', baseline: 40, dy: 0.073, note: '체커보드 재보정' },
  { id: '20261127T111348_B', source: 'B', baseline: 33.31, dy: 0.31, note: '자동 미세 조정' },
  { id: '20261127T110958_initial', source: 'initial', baseline: 33.31, dy: 0.683, note: '기존 보정' },
];
const CURRENT = '20261130T130852_A';
const SOURCE: Record<string, string> = { A: '체커보드', B: '자동 조정', initial: '처음 값' };
const WAIT = '서버 연결 뒤 사용';

/** 20261130T130852_A → 11월 30일 13:08 */
const when = (id: string) => `${Number(id.slice(4, 6))}월 ${Number(id.slice(6, 8))}일 ${id.slice(9, 11)}:${id.slice(11, 13)}`;
const localNow = () => {
  const d = new Date();
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
};

export const HeightCalibPanel: React.FC<{ sample?: CalibSample }> = ({ sample }) => {
  const [from, setFrom] = useState<'server' | 'zip'>('server');
  const [since, setSince] = useState(() => `${localNow().slice(0, 10)}T00:00`);
  const [square, setSquare] = useState('24.2');
  const [corners, setCorners] = useState('9x6');
  const [fixLens, setFixLens] = useState(true);
  const [fit, setFit] = useState<'tape' | 'base' | 'photo'>('tape');
  const [tape, setTape] = useState('58');
  const [base, setBase] = useState('36.5');
  const [result, setResult] = useState<CalibSample | null>(null);
  const [rows, setRows] = useState<CalibRow[]>(() => [...(sample?.extra ?? []), ...HISTORY]);
  const [current, setCurrent] = useState(CURRENT);

  const now = rows.find((r) => r.id === current)!;
  // 거리를 줄자에 맞추느라 늘어난 만큼 = 보드 한 칸의 실제 크기 추정
  const realSquare = result ? (result.row.baseline / result.photoBaseline) * 24.2 : 0;
  const apply = () => {
    if (!result) return;
    setRows((r) => [result.row, ...r.filter((x) => x.id !== result.row.id)]);
    setCurrent(result.row.id);
    setResult(null);
  };

  return (
    <div className="hc">
      <p className="hc-now">
        <b>지금 쓰는 보정</b> {when(now.id)} · 카메라 간격 {now.baseline}mm · 세로 어긋남 {now.dy}px
        <span>높이 모듈이 꺼져 있어 새 보정은 켠 뒤부터 쓰여요</span>
      </p>

      <div className="hc-body">
        <section className="ce-card hc-form">
          <h4>1. 체커보드 사진</h4>
          <div className="ce-seg" role="radiogroup" aria-label="사진 가져오기">
            <button type="button" role="radio" aria-checked={from === 'server'} className={from === 'server' ? 'is-on' : ''} onClick={() => setFrom('server')}>큐브 카메라</button>
            <button type="button" role="radio" aria-checked={from === 'zip'} className={from === 'zip' ? 'is-on' : ''} onClick={() => setFrom('zip')}>ZIP 올리기</button>
          </div>
          {from === 'server' ? (
            <>
              <label className="hc-field">이 시각 이후 동시 촬영 사진
                <input type="datetime-local" value={since} onChange={(e) => setSince(e.target.value)} />
              </label>
              <button type="button" className="ce-btn" onClick={() => setSince(localNow())}><Clock3 aria-hidden="true" />지금부터 찍은 사진만 쓰기</button>
            </>
          ) : (
            <label className="hc-field">ZIP 파일(이름에 CL · CR 표시)
              <input type="file" accept=".zip" disabled={!sample} title={sample ? undefined : WAIT} />
            </label>
          )}
          <p className="hc-note">보드를 트레이에 놓고 위치와 높이를 바꿔 가며 15~30쌍 찍어요. 30°쯤 기울인 사진도 섞어 주세요.</p>
          <div className="hc-two">
            <label className="hc-field">한 칸 크기(mm)<input inputMode="decimal" value={square} onChange={(e) => setSquare(e.target.value)} /></label>
            <label className="hc-field">안쪽 모서리 수<input value={corners} onChange={(e) => setCorners(e.target.value)} /></label>
          </div>
          <label className="hc-check"><input type="checkbox" checked={fixLens} onChange={(e) => setFixLens(e.target.checked)} />렌즈 값 고정 <small>기울인 사진이 없으면 켜기</small></label>

          <h4>2. 거리 맞추기</h4>
          <div className="ce-seg hc-seg3" role="radiogroup" aria-label="거리 맞추기">
            {([['tape', '줄자'], ['base', '카메라 간격'], ['photo', '사진 그대로']] as const).map(([k, t]) => (
              <button key={k} type="button" role="radio" aria-checked={fit === k} className={fit === k ? 'is-on' : ''} onClick={() => setFit(k)}>{t}</button>
            ))}
          </div>
          {fit === 'tape' && <label className="hc-field">카메라에서 바닥까지(cm)<input inputMode="decimal" value={tape} onChange={(e) => setTape(e.target.value)} /></label>}
          {fit === 'base' && <label className="hc-field">두 카메라 간격(mm)<input inputMode="decimal" value={base} onChange={(e) => setBase(e.target.value)} /></label>}

          <button type="button" className="ce-btn is-main hc-run" disabled={!sample} title={sample ? undefined : WAIT} onClick={() => setResult(sample ?? null)}>
            <Play aria-hidden="true" />보정 계산하기
          </button>
        </section>

        <section className="ce-card hc-result" aria-live="polite">
          <h4>3. 결과 확인</h4>
          {!result ? (
            <div className="hc-empty">계산하면 결과가 여기에 나와요.<br />확인하고 적용하기 전에는 지금 보정이 바뀌지 않아요.</div>
          ) : (
            <>
              <p className="hc-ok"><Check aria-hidden="true" />계산 완료 · 아직 적용 전 <small>{result.seconds}초</small></p>
              <div className="hc-met">
                <div><small>세로 어긋남</small><b>{result.row.dy}px</b><small>2px 이하면 정상</small></div>
                <div><small>카메라 간격</small><b>{result.row.baseline}mm</b><small>지금 {now.baseline}mm</small></div>
                <div><small>바닥 거리</small><b>{result.floorCm}cm</b><small>줄자 값에 맞춤</small></div>
                <div><small>사용한 사진</small><b>{result.pairs}쌍</b><small>보드 거리 {Math.min(...result.boards)}~{Math.max(...result.boards)}cm</small></div>
              </div>
              {Math.abs(realSquare / 24.2 - 1) > 0.02 && (
                <p className="hc-warn">줄자 거리대로면 보드 한 칸이 약 {realSquare.toFixed(1)}mm예요(입력 24.2mm). 적용하기 전에 한 칸 크기와 줄자 거리를 다시 재 보세요.</p>
              )}
              <img src={result.image} alt="두 카메라 사진을 나란히 맞춘 확인 그림" />
              <p className="hc-note">두 사진에서 같은 모서리가 같은 가로선에 오면 맞는 거예요.</p>
              <div className="hc-act">
                <button type="button" className="ce-btn is-main" onClick={apply}>이 보정 적용</button>
                <button type="button" className="ce-btn" onClick={() => setResult(null)}>버리기</button>
              </div>
            </>
          )}
        </section>
      </div>

      <section className="ce-card">
        <h4>보정 이력</h4>
        <div className="hc-scroll">
          <table className="hc-table">
            <thead><tr><th>날짜</th><th>방법</th><th>카메라 간격</th><th>세로 어긋남</th><th>설명</th><th aria-label="되돌리기" /></tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id} className={r.id === current ? 'is-now' : ''}>
                  <td title={r.id}>{when(r.id)}</td><td>{SOURCE[r.source] ?? r.source}</td><td>{r.baseline}mm</td><td>{r.dy}px</td><td>{r.note}</td>
                  <td>{r.id === current ? <b>사용 중</b> : (
                    <button type="button" className="hc-back" disabled={!sample} title={sample ? undefined : WAIT} onClick={() => setCurrent(r.id)}><RotateCcw aria-hidden="true" />이 보정 쓰기</button>
                  )}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
};
