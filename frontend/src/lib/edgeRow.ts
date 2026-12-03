// 장치 연결 페이지의 '엣지 서버(젯슨)' 줄 (2026-12-02 사용자 결정: 장치 표의 한 줄로, 항상 보이게,
// 장치 연결 페이지에는 모드를 표시하지 않는다 — 상태는 다른 장치처럼 연결됨·통신 끊김. 모드는 개발자 도구 '엣지 서버' 페이지에서만).
// 서버(api 0.9.16 GET /i/<iid>/edge)가 젯슨 에이전트에 물은 상태를 표 칸으로 바꾼다. 순수 함수만 두어 node:test 로 검사한다.
import type { EdgeStatus } from './backend';
import { relativeTime } from './deviceMap';

export interface EdgeRow {
  name: string;
  id: string;
  type: string;
  ip: string;
  mac: string;
  firmware: string;
  signal: string;
  chipTemp: string;
  lastPing: string;
  badge: { text: string; cls: string };
}

/** 표 칸. st 가 없고 failed 면 '통신 끊김', 아직 안 불러왔으면 null. lastOk = 마지막으로 답을 받은 때(ms). */
export function edgeRow(st: EdgeStatus | null, failed: boolean, lastOk: number | null, now: number): EdgeRow | null {
  if (!st) {
    if (!failed) return null;
    return {
      name: '엣지 서버', id: '—', type: '엣지 서버', ip: '—', mac: '—', firmware: '—', signal: '—', chipTemp: '—',
      lastPing: relativeTime(lastOk ?? undefined, now), badge: { text: '통신 끊김', cls: 'badge-danger' },
    };
  }
  return {
    name: '엣지 서버',
    id: st.host || 'jetson',
    type: '엣지 서버',
    ip: st.lan_ip || '—',
    mac: st.mac || '—',
    firmware: st.version || '—',
    signal: '—',
    chipTemp: typeof st.temp_c === 'number' ? `${st.temp_c.toFixed(1)} °C` : '—',
    lastPing: relativeTime(typeof st.now === 'number' ? st.now * 1000 : lastOk ?? undefined, now),
    badge: { text: '연결됨', cls: 'badge-ok' },
  };
}
