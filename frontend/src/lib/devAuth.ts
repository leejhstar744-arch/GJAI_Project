// 개발자 모드 비밀번호 (2026-11-30 사용자 결정: 서버 설정값으로).
// 비밀번호 자체는 저장소에 두지 않는다. 배포 서버의 빌드 설정(.env)에 SHA-256 해시만 넣는다:
//   VITE_DEV_TOOLS_HASH=<64자리 16진수>   (만들기: node 개발용도구/개발자비번해시.mjs 비밀번호)
// 해시가 없으면 비밀번호 없이 열린다(2026-11-30 사용자 결정: "비밀번호는 일단 넣지 말고 풀어줘"). 해시를 넣으면 그때부터 비밀번호를 묻는다.
// 주의: 화면에서만 막는 장치다. 실제 권한(촬영 · 조작 등)은 서버가 따로 확인한다.

export type DevGate = 'open' | 'password' | 'locked';

const HEX64 = /^[0-9a-f]{64}$/;

export function normalizeHash(hash: string | null | undefined): string | null {
  const h = (hash ?? '').trim().toLowerCase();
  return HEX64.test(h) ? h : null;
}

// open: 비밀번호 없이 켜짐(해시 없음) · password: 비밀번호를 물음. locked 는 지금 쓰지 않는다(잠그려면 여기서 돌려주면 됨)
export function devGate(hash: string | null | undefined): DevGate {
  return normalizeHash(hash) ? 'password' : 'open';
}

// 한 번 맞히면 이 브라우저에 해시를 기억해 둔다. 서버 해시가 바뀌면 다시 묻는다.
export function isUnlocked(gate: DevGate, remembered: string | null | undefined, hash: string | null | undefined): boolean {
  if (gate === 'open') return true;
  if (gate === 'locked') return false;
  const h = normalizeHash(hash);
  return h !== null && normalizeHash(remembered) === h;
}

export async function sha256Hex(text: string): Promise<string> {
  const subtle = globalThis.crypto?.subtle;
  if (!subtle) throw new Error('이 브라우저에서는 비밀번호를 확인할 수 없어요(https 주소에서 열어 주세요).');
  const buf = await subtle.digest('SHA-256', new TextEncoder().encode(text));
  return Array.from(new Uint8Array(buf), (b) => b.toString(16).padStart(2, '0')).join('');
}

export async function checkDevPassword(password: string, hash: string | null | undefined): Promise<boolean> {
  const h = normalizeHash(hash);
  if (!h || !password) return false;
  return (await sha256Hex(password)) === h;
}
