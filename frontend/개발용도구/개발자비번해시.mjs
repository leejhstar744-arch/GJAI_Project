// 개발자 모드 비밀번호 → 배포 빌드 설정값(VITE_DEV_TOOLS_HASH) 만들기 (2026-11-30)
// 사용: node 개발용도구/개발자비번해시.mjs 비밀번호
// 나온 줄을 배포 서버 frontend/.env 에 넣고 다시 빌드하면 된다. 비밀번호 자체는 어디에도 적지 않는다.
import { createHash } from 'node:crypto';

const pw = process.argv.slice(2).join(' ');
if (!pw) {
  console.error('사용: node 개발용도구/개발자비번해시.mjs 비밀번호');
  process.exit(1);
}
console.log(`VITE_DEV_TOOLS_HASH=${createHash('sha256').update(pw, 'utf8').digest('hex')}`);
