// 새 화면(모바일 앱·웹 대시보드) 메뉴에서 들어가는 기능 페이지 (2026-11-25 사용자 결정).
// 기존 관제 화면(Home·큐브 상세)은 뺐고 아래 페이지들은 지금 모양 그대로 둔다. 개발자용 둘은 개발자 도구가 켜졌을 때만.
import { pathForTab, type TabId } from './routes';

export interface AppMenuItem {
  key: TabId;
  label: string;
  sub: string;
  to: string;
}

// dev: 개발자 도구가 켜졌을 때만
const ITEMS: Array<{ key: TabId; label: string; sub: string; dev?: boolean }> = [
  // 2026-12-01 사용자 결정: 오늘의 생육 리포트는 따로 페이지로(읽어 주기 · 출력)
  { key: 'growth', label: '생육 리포트', sub: '오늘의 리포트 · 읽어 주기 · 출력' },
  { key: 'devices', label: '장치 연결', sub: '장치 추가 · 연결 초기화 · 장치 제거' },
  { key: 'logs', label: '알림 이력', sub: '알림 · 서버 상태 · 조작 기록' },
  { key: 'actuators', label: '프리셋', sub: '자주 쓰는 제어 값' },
  // 2026-11-30 사용자 결정: 카메라는 일반 사용자도. 최근 사진 + 지금 찍기(찍기는 소유자만, 서버 규칙)
  { key: 'camera', label: '카메라', sub: '최근 사진 · 지금 찍기' },
  { key: 'reports', label: 'AI 리포트', sub: '리포트 간격 · 회차 목록', dev: true },
  // 2026-11-30: '알림 API 테스트' → '카메라 점검'. 알림 시험은 아래 따로 뺀 페이지로
  // 2026-12-02 팀 시안(칸 판별기 · 높이 모듈 설정)을 개발자 페이지로
  { key: 'cells', label: '칸 · 높이 설정', sub: '트레이 칸 · 구멍 위치 · 높이 보정', dev: true },
  { key: 'notification-lab', label: '카메라 점검', sub: '즉시 촬영 · 동시 촬영(스테레오) · 최근 사진', dev: true },
  // 2026-11-30 사용자 결정: 알림 API 테스트도 배포(AWS)에서 개발자 도구를 켜면 보이게(카메라 점검과는 다른 페이지)
  { key: 'notify-lab', label: '알림 API 테스트', sub: 'Toast · InfoMessage · Message · DiscoverMessage 시험', dev: true },
  // 2026-12-02 사용자 결정: 젯슨 엣지 서버 모드를 대시보드 버튼으로도 켜고 끈다
  { key: 'edge', label: '엣지 서버', sub: '젯슨 엣지 서버 모드 · 상태', dev: true },
];

export function appMenu(iid: string | null, devMode: boolean): AppMenuItem[] {
  if (!iid) return [];
  return ITEMS.filter((x) => !x.dev || devMode).map(({ key, label, sub }) => ({ key, label, sub, to: pathForTab(iid, key) }));
}
