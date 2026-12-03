// 젯슨 엣지 서버 (2026-12-02 사용자 결정: 엣지 서버 모드를 젯슨 명령과 대시보드 버튼으로 켜고 끈다. 개발자 도구가 켜졌을 때만)
// 현장 와이파이가 끊기면 젯슨이 같은 이름으로 AP 를 열고, 인터넷까지 끊기면 젯슨이 화면·제어를 이어받는다.
import React, { useCallback, useEffect, useState } from 'react';
import { getEdgeStatus, postEdgeMode, type EdgeStatus } from '../lib/backend';

const PHASE: Record<string, string> = {
  off: '꺼짐',
  nowifi: '현장 와이파이 값을 기다리는 중',
  watch: '현장 와이파이를 지켜보는 중',
  relay: 'AP 열림 · 네이버로 이어 주는 중',
  takeover: '젯슨이 이어받는 중',
};

function when(t: number | null | undefined): string {
  if (!t) return '—';
  return new Date(t * 1000).toLocaleString('ko-KR', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

export const EdgeServerPanel: React.FC = () => {
  const [st, setSt] = useState<EdgeStatus | null>(null);
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setSt(await getEdgeStatus());
      setErr('');
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useEffect(() => {
    void load();
    const t = window.setInterval(() => void load(), 10000);
    return () => window.clearInterval(t);
  }, [load]);

  const toggle = async () => {
    if (!st) return;
    const on = !st.mode;
    const msg = on
      ? '엣지 서버 모드를 켤까요?\n현장 와이파이가 끊기면 젯슨이 같은 이름으로 AP 를 엽니다. 젯슨의 학원 와이파이 접속은 끊깁니다.'
      : '엣지 서버 모드를 끌까요?\nAP 가 열려 있으면 닫고, 젯슨이 이어받는 중이면 네이버로 돌려줍니다.';
    if (!window.confirm(msg)) return;
    setBusy(true);
    try {
      setSt(await postEdgeMode(on));
      setErr('');
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const rows: Array<[string, React.ReactNode]> = st
    ? [
        ['단계', PHASE[st.phase] ?? st.phase],
        ['현장 와이파이', st.wifi?.ssid ? `${st.wifi.ssid}${st.wifi.cube ? ` (${st.wifi.cube} 설정 보드)` : ''}` : '아직 받지 못함'],
        ['젯슨 AP', st.ap_active ? '열림' : '닫힘'],
        ['젯슨 서버', st.stack_running ? '동작 중' : '대기'],
        ['마지막 동기화', st.last_sync_error ? `${when(st.last_sync)} · 실패: ${st.last_sync_error}` : when(st.last_sync)],
        ['올릴 기록', st.pending_upload ? `있음 (${when(st.pending_upload.start)}부터)` : '없음'],
        ['마지막 기록 올리기', st.last_upload_error ? `실패: ${st.last_upload_error}` : when(st.last_upload?.t)],
      ]
    : [];

  return (
    <section className="panel p-6 space-y-4" aria-labelledby="edge-title">
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <div>
          <h2 id="edge-title" className="text-lg font-semibold">엣지 서버</h2>
          <p className="text-sm text-ink-muted">현장 와이파이가 끊기면 젯슨이 같은 이름으로 AP 를 열고, 인터넷까지 끊기면 젯슨이 이어받습니다.</p>
        </div>
        <button type="button" className={st?.mode ? 'btn btn-ghost btn-sm' : 'btn btn-primary btn-sm'} onClick={() => void toggle()} disabled={!st || busy}>
          {busy ? '바꾸는 중…' : st?.mode ? '엣지 서버 모드 끄기' : '엣지 서버 모드 켜기'}
        </button>
      </div>

      {err && <p className="text-sm text-danger" role="alert">{err}</p>}
      {!st && !err && <p className="text-sm text-ink-muted">불러오는 중…</p>}

      {st && (
        <>
          <p className="text-sm">
            엣지 서버 모드: <b>{st.mode ? '켜짐' : '꺼짐'}</b>
          </p>
          <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
            {rows.map(([k, v]) => (
              <React.Fragment key={k}>
                <dt className="text-ink-muted">{k}</dt>
                <dd>{v}</dd>
              </React.Fragment>
            ))}
          </dl>
          {st.events && st.events.length > 0 && (
            <div>
              <h3 className="text-sm font-semibold mb-1">최근 기록</h3>
              <ul className="text-sm space-y-0.5">
                {[...st.events].reverse().slice(0, 10).map((ev, i) => (
                  <li key={`${ev.t}-${i}`}>
                    <span className="text-ink-muted mr-2">{when(ev.t)}</span>
                    {ev.msg}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </>
      )}
    </section>
  );
};
