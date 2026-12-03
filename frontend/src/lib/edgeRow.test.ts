import assert from 'node:assert/strict';
import { test } from 'node:test';
import type { EdgeStatus } from './backend';
import { edgeRow } from './edgeRow';

const base: EdgeStatus = {
  mode: true, phase: 'watch', since: null, wifi: { ssid: 'site', cube: 'CUBE001', at: 1 }, ap_active: false, stack_running: false,
  last_sync: null, last_sync_error: null, pending_upload: null, last_upload: null, last_upload_error: null, events: [],
  host: 'helphyai-jetson', lan_ip: '10.10.10.55', mac: '48:b0:2d:00:00:01', version: 'edge-agent-1.0', temp_c: 41.25, now: 1000,
};

test('엣지 서버 줄: 젯슨 상태 → 표 칸 (2026-12-02)', () => {
  const r = edgeRow(base, false, 1000_000, 1003_000);
  assert.equal(r?.name, '엣지 서버');
  assert.equal(r?.id, 'helphyai-jetson');
  assert.equal(r?.ip, '10.10.10.55');
  assert.equal(r?.chipTemp, '41.3 °C');
  assert.equal(r?.lastPing, '3초 전');
  // 장치 연결 페이지에는 모드를 표시하지 않는다(2026-12-02): 단계와 상관없이 답하면 연결됨
  assert.deepEqual(r?.badge, { text: '연결됨', cls: 'badge-ok' });
  assert.equal(edgeRow({ ...base, phase: 'takeover' }, false, null, 1000_000)?.badge.text, '연결됨');
  assert.equal(edgeRow({ ...base, mode: false, phase: 'off' }, false, null, 1000_000)?.badge.text, '연결됨');
});

test('엣지 서버 줄: 아직 안 불러왔으면 없음, 실패하면 통신 끊김', () => {
  assert.equal(edgeRow(null, false, null, 0), null);
  assert.equal(edgeRow(null, true, null, 0)?.badge.text, '통신 끊김');
});
