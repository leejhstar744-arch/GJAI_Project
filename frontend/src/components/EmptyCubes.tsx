import React from 'react';
import { Link } from 'react-router-dom';
import { ArrowRight } from 'lucide-react';

// 큐브가 없을 때 (2026-11-18 사용자 지시: '장치 연결' 버튼을 새 화면에도 쓴다)
// 2026-11-29: 화면 가운데에 큐브 그림 + 쉬운 말(~요) + '큐브 연결하기' 버튼으로 바꿈
export type EmptyState = 'loading' | 'error' | 'none';

export const EmptyCubes: React.FC<{ state: EmptyState; devicesHref: string | null; buttonClass: string }> = ({ state, devicesHref, buttonClass }) => {
  const title = state === 'loading' ? '큐브를 불러오는 중이에요' : state === 'error' ? '서버와 연결되지 않았어요' : '아직 연결된 큐브가 없어요';
  const sub = state === 'loading' ? '잠시만 기다려 주세요'
    : state === 'error' ? '잠시 뒤 다시 열어 주세요. 계속 안 되면 관리자에게 알려 주세요.'
      : '큐브 전원을 켜고, 아래 버튼을 눌러 연결해 주세요.';
  return (
    <div className="empty-cubes">
      <img src="/smart-cube-v3.webp" alt="" aria-hidden="true" className={`empty-cubes-img ${state === 'none' ? '' : 'is-dim'}`} />
      <p className="empty-cubes-title">{title}</p>
      <p className="empty-cubes-sub">{sub}</p>
      {state === 'none' && devicesHref && (
        <Link to={devicesHref} className={buttonClass}>큐브 연결하기<ArrowRight aria-hidden="true" /></Link>
      )}
    </div>
  );
};
