import { useEffect, useState } from "react";

// 높이 모듈 켜기 · 끄기 (config/crops.yaml 의 height.enabled). 스위치를 바꾸고 '높이 설정 저장' 을 눌러야 파일에 씀.
type Props = { saved: boolean | null; onSave: (on: boolean) => Promise<void>; saving: boolean };

export function HeightCard({ saved, onSave, saving }: Props) {
  const [on, setOn] = useState<boolean>(saved ?? true);
  useEffect(() => {
    if (saved !== null) setOn(saved);
  }, [saved]);
  const changed = saved !== null && on !== saved;
  return (
    <div className="card">
      <h2>높이 모듈</h2>
      <label className="switch">
        <input type="checkbox" role="switch" checked={on} onChange={(e) => setOn(e.target.checked)} disabled={saved === null} />
        <span className="track" aria-hidden />
        높이 계산 켜기 <small>(config/crops.yaml 의 height.enabled)</small>
      </label>
      <p className="hint">
        끄면 파이프라인이 높이 계산 · 보정 확인 · 자동 보정(B)을 건너뛰고 보고서에 '높이 끔' 으로 나옵니다. 한 번만 바꾸려면 run.py --no-height / --height
      </p>
      {changed && <p className="note inline warnbar">저장하면 다음 실행부터 높이 모듈이 {on ? "켜집니다" : "꺼집니다"}</p>}
      <button className="btn" style={{ marginTop: 8 }} disabled={!changed || saving} onClick={() => onSave(on)}>
        높이 설정 저장
      </button>
    </div>
  );
}
