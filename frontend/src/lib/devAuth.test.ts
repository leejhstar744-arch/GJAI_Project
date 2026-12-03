import { test } from 'node:test';
import assert from 'node:assert/strict';
import { checkDevPassword, devGate, isUnlocked, normalizeHash, sha256Hex } from './devAuth';

// 형식만 맞춘 예시 해시
const H = 'b7d0e46bd5ae4a8a88b1a2ad1dc3d22f1fe8d1e3f3d4e8f2f6c4a9f0e1d2c3b4';

test('sha256Hex 는 표준 SHA-256 16진수', async () => {
  assert.equal(await sha256Hex('abc'), 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad');
});

test('해시가 있으면 비밀번호, 없으면 비밀번호 없이 열림', () => {
  assert.equal(devGate(H), 'password');
  assert.equal(devGate(''), 'open');
  assert.equal(devGate(undefined), 'open');
  assert.equal(devGate('cube1234'), 'open'); // 해시가 아닌 값(평문)은 무시
  assert.equal(normalizeHash(` ${H.toUpperCase()} `), H);
});

test('맞는 비밀번호만 통과', async () => {
  const h = await sha256Hex('cube1234');
  assert.equal(await checkDevPassword('cube1234', h), true);
  assert.equal(await checkDevPassword('cube12345', h), false);
  assert.equal(await checkDevPassword('', h), false);
  assert.equal(await checkDevPassword('cube1234', null), false);
});

test('기억한 해시가 지금 해시와 같을 때만 풀린 상태', () => {
  assert.equal(isUnlocked('open', null, null), true);
  assert.equal(isUnlocked('locked', H, null), false);
  assert.equal(isUnlocked('password', H, H), true);
  assert.equal(isUnlocked('password', 'a'.repeat(64), H), false);
  assert.equal(isUnlocked('password', null, H), false);
});
