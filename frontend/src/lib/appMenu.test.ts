import { test } from 'node:test';
import assert from 'node:assert/strict';
import { appMenu } from './appMenu';

test('새 화면 메뉴: 기능 페이지 주소, 개발자용은 개발자 도구가 켜졌을 때만', () => {
  assert.deepEqual(appMenu('jetson-01', false).map((m) => m.to), ['/i/jetson-01/report', '/i/jetson-01/devices', '/i/jetson-01/logs', '/i/jetson-01/presets', '/i/jetson-01/camera']);
  assert.deepEqual(appMenu('jetson-01', true).map((m) => m.key), ['growth', 'devices', 'logs', 'actuators', 'camera', 'reports', 'cells', 'notification-lab', 'notify-lab', 'edge']);
  assert.deepEqual(appMenu(null, true), []);
});

test('카메라 점검 · 알림 API 테스트는 다른 페이지, 둘 다 개발자 도구를 켜야 보임', () => {
  assert.ok(!appMenu('jetson-01', false).some((m) => m.key === 'notify-lab')); // 개발자 도구 꺼짐
  const item = appMenu('jetson-01', true).find((m) => m.key === 'notify-lab');
  assert.equal(item?.to, '/i/jetson-01/notify-lab');
  assert.equal(appMenu('jetson-01', true).find((m) => m.key === 'notification-lab')?.label, '카메라 점검');
});

test('엣지 서버 페이지는 개발자 도구일 때만 (2026-12-02)', () => {
  assert.ok(!appMenu('jetson-01', false).some((m) => m.key === 'edge'));
  assert.equal(appMenu('jetson-01', true).find((m) => m.key === 'edge')?.to, '/i/jetson-01/edge');
});
