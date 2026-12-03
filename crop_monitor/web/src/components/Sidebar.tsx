import { useState } from "react";
import type { Grid, PhotoItem } from "../api";
import { GridInputs } from "./GridInputs";

type Props = {
  photos: PhotoItem[];
  photoId: string | null;
  onPhoto: (id: string) => void;
  onLatest: () => void;
  latestBusy: boolean;
  cameras: string[];
  cam: string;
  onCam: (c: string) => void;
  grid: Grid | null;
  gridChanged: boolean;
  onGridPatch: (patch: Partial<Grid>, key: string) => void;
  onClearOffsets: () => void;
  onGridSaved: () => void;
  onAutofit: () => void;
  onVlm: () => void;
  busy: string | null; // 실행 중 작업 설명
  onUndo: () => void;
  onRedo: () => void;
  canUndo: boolean;
  canRedo: boolean;
};

const KIND = { run: "실행 결과", sample: "샘플", api: "카메라 서버" } as const;

export function Sidebar(p: Props) {
  const [cost, setCost] = useState(false);
  const groups = (["api", "run", "sample"] as const)
    .map((k) => [k, p.photos.filter((x) => x.kind === k)] as const)
    .filter(([, xs]) => xs.length);
  return (
    <aside className="sb">
      <h3>사진</h3>
      <select value={p.photoId ?? ""} onChange={(e) => p.onPhoto(e.target.value)} aria-label="사진 고르기">
        {groups.map(([k, xs]) => (
          <optgroup key={k} label={KIND[k]}>
            {xs.map((x) => (
              <option key={x.id} value={x.id}>
                {x.label}
                {x.status ? ` · ${x.status}` : ""}
              </option>
            ))}
          </optgroup>
        ))}
      </select>
      <button className="btn out block" onClick={p.onLatest} disabled={p.latestBusy}>
        {p.latestBusy ? "받는 중…" : "카메라 서버 최신 사진 받기"}
      </button>

      <h3>편집할 카메라</h3>
      <div className="seg" role="group" aria-label="카메라">
        {p.cameras.map((c) => (
          <button key={c} className={c === p.cam ? "on" : ""} onClick={() => p.onCam(c)}>
            {c}
          </button>
        ))}
      </div>

      <h3>격자</h3>
      {p.grid ? (
        <GridInputs grid={p.grid} onPatch={p.onGridPatch} onClearOffsets={p.onClearOffsets} onSaved={p.onGridSaved} changed={p.gridChanged} />
      ) : (
        <p className="hint">불러오는 중…</p>
      )}

      <h3>자동으로 맞추기</h3>
      <button className="btn block" onClick={p.onAutofit} disabled={!!p.busy || !p.grid}>
        밝기로 자동 찾기 (요금 없음)
      </button>
      <label className="check">
        <input type="checkbox" checked={cost} onChange={(e) => setCost(e.target.checked)} />
        Claude 요금 확인 (카메라마다 요청 3번)
      </label>
      <button className="btn out block" onClick={p.onVlm} disabled={!cost || !!p.busy || !p.grid}>
        Claude 로 다듬기
      </button>
      {p.busy && <p className="hint busy">{p.busy}</p>}

      <h3>되돌리기</h3>
      <div className="two">
        <button className="btn out" onClick={p.onUndo} disabled={!p.canUndo} title="Ctrl+Z">
          실행 취소
        </button>
        <button className="btn out" onClick={p.onRedo} disabled={!p.canRedo} title="Ctrl+Y">
          다시 실행
        </button>
      </div>
      <p className="hint">원 끌기 = 그 칸 · Shift+끌기 = 격자 전체 · 클릭 = 식물 O/X</p>
    </aside>
  );
}
