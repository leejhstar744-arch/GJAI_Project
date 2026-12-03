import React, { useEffect, useRef, useState } from 'react';
import { Lock, X } from 'lucide-react';
import { checkDevPassword, type DevGate } from '../lib/devAuth';

// 개발자 모드 켜기 전 비밀번호 확인 (2026-11-30 사용자 결정). gate 가 locked 면 안내만 한다.
export const DevUnlockDialog: React.FC<{ gate: DevGate; hash: string | null; onUnlock: () => void; onClose: () => void }> = ({
  gate, hash, onUnlock, onClose,
}) => {
  const [pw, setPw] = useState('');
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    input.current?.focus();
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [onClose]);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setErr('');
    try {
      if (await checkDevPassword(pw, hash)) onUnlock();
      else { setErr('비밀번호가 맞지 않아요.'); setPw(''); input.current?.focus(); }
    } catch (x) {
      setErr(x instanceof Error ? x.message : String(x));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="dk-drawer-back dk-lock-back" onClick={onClose}>
      <div className="dk-lock" role="dialog" aria-modal="true" aria-labelledby="dk-lock-title" onClick={(e) => e.stopPropagation()}>
        <div className="dk-card-head">
          <h2 id="dk-lock-title"><Lock aria-hidden="true" />개발자 모드</h2>
          <button type="button" className="dk-round" onClick={onClose} aria-label="닫기"><X aria-hidden="true" /></button>
        </div>
        {gate === 'locked' ? (
          <p className="dk-lock-note">이 사이트는 개발자 모드 비밀번호가 아직 설정되지 않아 잠겨 있어요. 서버 관리자에게 문의해 주세요.</p>
        ) : (
          <form onSubmit={(e) => void submit(e)}>
            <p className="dk-lock-note">팀 관리자용 화면이에요. 비밀번호를 넣어 주세요.</p>
            <input ref={input} type="password" className="dk-lock-input" value={pw} onChange={(e) => setPw(e.target.value)}
              autoComplete="current-password" aria-label="개발자 모드 비밀번호" aria-invalid={err ? true : undefined} />
            {err && <p className="dk-lock-err" role="alert">{err}</p>}
            <div className="dk-lock-actions">
              <button type="button" className="btn btn-ghost btn-sm" onClick={onClose}>취소</button>
              <button type="submit" className="btn btn-primary btn-sm" disabled={busy || !pw}>{busy ? '확인 중…' : '켜기'}</button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
};
