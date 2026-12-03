import React, { useState } from 'react';
import { ArrowRight, Box, PlusCircle } from 'lucide-react';
import { useAuth } from '../lib/AuthContext';
import { instanceDisplayName, instanceHome } from '../lib/instancePath';
import '../desk/desk.css';

// /login 에서 로그인된 뒤, 소유 인스턴스가 여럿이거나 없을 때 보이는 화면 (2026-09-29 오후).
// 하나면 AuthContext 가 바로 그 인스턴스로 보내므로 이 화면은 뜨지 않는다. 설명 문구는 최소로.
// 2026-11-29: 옛 틀을 빼고 웹 대시보드와 같은 틀(dk-root · dk-panel · dk-card)로. 개발용 말(인증 꺼짐 · 인스턴스 · 소유자) 대신 쉬운 말.
export const InstancesScreen: React.FC = () => {
  const auth = useAuth();
  const [sn, setSn] = useState('');
  const [message, setMessage] = useState<string | null>(null);
  const owned = auth.meGlobal?.instances ?? [];
  const granted = Object.keys(auth.meGlobal?.grants ?? {}).filter((i) => !owned.includes(i));
  const items = [...owned.map((iid) => ({ iid, label: '내 큐브' })), ...granted.map((iid) => ({ iid, label: '함께 보기' }))];

  const register = async () => {
    setMessage(null);
    try {
      const iid = await auth.claim(sn);
      window.location.assign(instanceHome(iid));
    } catch (e) {
      setMessage(e instanceof Error ? e.message : String(e));
    }
  };

  return (
    <div className="dk-root">
      <div className="dk-panel dk-center">
        <div className="dk-card inst-card flex flex-col gap-5">
          <div>
            <h1>내 스마트큐브</h1>
            <p className="inst-sub">{auth.bypassed || !auth.claims?.email ? '살펴볼 큐브를 골라 주세요' : `${auth.claims.email} · 살펴볼 큐브를 골라 주세요`}</p>
          </div>

          {auth.error && <p className="inst-err" role="alert">{auth.error}</p>}

          {items.length > 0 && (
            <ul className="flex flex-col gap-2" aria-label="내 큐브">
              {items.map(({ iid, label }) => (
                <li key={iid}>
                  <a href={instanceHome(iid)} className="inst-item">
                    <span className="inst-item-icon" aria-hidden="true"><Box /></span>
                    <span className="inst-item-text">
                      <b>{instanceDisplayName(iid)}</b>
                      <small>{label}</small>
                    </span>
                    <ArrowRight className="inst-item-go" aria-hidden="true" />
                  </a>
                </li>
              ))}
            </ul>
          )}

          <form
            className={`flex flex-col gap-2 ${items.length > 0 ? 'border-t border-line pt-5' : ''}`}
            onSubmit={(e) => {
              e.preventDefault();
              void register();
            }}
          >
            <div>
              <h2 className="inst-section">새 큐브 등록하기</h2>
              <p className="inst-help">큐브 아래쪽 스티커의 시리얼 번호를 적어 주세요.</p>
            </div>
            <input
              type="text"
              autoComplete="off"
              autoCapitalize="characters"
              className="inst-input"
              placeholder="예: CUBE001"
              value={sn}
              onChange={(e) => setSn(e.target.value)}
              aria-label="큐브 시리얼 번호"
            />
            <button type="submit" className="inst-submit" disabled={auth.claiming || sn.trim().length === 0}>
              <PlusCircle aria-hidden="true" />
              <span>{auth.claiming ? '등록하는 중…' : '큐브 등록'}</span>
            </button>
            {message && <p className="inst-err" role="alert">{message}</p>}
          </form>

          <button type="button" className="inst-out" onClick={() => void auth.signOut()}>
            로그아웃
          </button>
        </div>
      </div>
    </div>
  );
};
