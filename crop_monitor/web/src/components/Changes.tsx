import type { Layout } from "../api";

// 변경 결과 미리보기 · 바뀐 것 · 점수 표 · 저장 버튼
type Props = {
  cells: string[];
  plants: Record<string, boolean>;
  savedPlants: Record<string, boolean>;
  status: string | null;
  moved: Record<string, { mean: number; max: number }>;
  layout: Layout | null;
  emptyRatio: number;
  onSaveHoles: () => void;
  onSavePlants: () => void;
  saving: boolean;
};

const chipFor = (s: string | null) => (s === "정상" ? "ok" : s === "주의" ? "warn" : s === "위험" ? "bad" : "");

export function Preview({ plants, savedPlants, status, cells }: Pick<Props, "plants" | "savedPlants" | "status" | "cells">) {
  const changed = cells.filter((c) => !!plants[c] !== !!savedPlants[c]);
  return (
    <div className="mets">
      <div className="met">
        <span>식물 칸</span>
        <b>{cells.filter((c) => plants[c]).length}</b>
      </div>
      <div className="met">
        <span>바뀐 칸 판정</span>
        <b>{changed.length}</b>
      </div>
      <div className="met" title="고른 실행 결과의 종합 상태 (표를 바꾼 결과는 저장 뒤 다음 실행에서 반영)">
        <span>종합 상태</span>
        <b>
          <span className={`chip ${chipFor(status)}`}>{status ?? "-"}</span>
        </b>
      </div>
    </div>
  );
}

export function Changes(p: Props) {
  const changed = p.cells.filter((c) => !!p.plants[c] !== !!p.savedPlants[c]);
  const holesChanged = Object.values(p.moved).some((m) => m.max >= 1);
  const cams = p.layout ? Object.keys(p.layout.cams) : [];
  return (
    <div className="card">
      <h2>바뀐 것</h2>
      <ul className="changes">
        {Object.entries(p.moved).map(([cam, m]) => (
          <li key={cam}>
            구멍 위치 {cam}: {m.max >= 1 ? `평균 ${m.mean.toFixed(0)}px · 최대 ${m.max.toFixed(0)}px 이동` : "그대로"}
          </li>
        ))}
        <li>
          식물 위치: {changed.length ? changed.map((c) => `${c} ${p.plants[c] ? "X→O" : "O→X"}`).join(", ") : "그대로"}
        </li>
      </ul>
      <div className="two">
        <button className="btn" onClick={p.onSaveHoles} disabled={!holesChanged || p.saving}>
          구멍 위치 저장
        </button>
        <button className="btn" onClick={p.onSavePlants} disabled={!changed.length || p.saving}>
          식물 위치 표 저장
        </button>
      </div>
      <p className="hint">이전 파일은 .bak 으로 백업 · 다음 파이프라인 실행부터 적용</p>

      {p.layout && (
        <table className="scores">
          <thead>
            <tr>
              <th>칸</th>
              <th>표</th>
              <th>사진 판단</th>
              {cams.map((c) => (
                <th key={c}>점수 {c}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {p.cells.map((c) => {
              const pp = p.layout!.photo_plant[c];
              return (
                <tr key={c} className={pp !== undefined && pp !== !!p.plants[c] ? "warn" : ""}>
                  <td>{c}</td>
                  <td>{p.plants[c] ? "O" : "X"}</td>
                  <td>{pp === undefined ? "-" : pp ? "식물" : "빈 칸"}</td>
                  {cams.map((k) => (
                    <td key={k}>{p.layout!.cams[k].scores[c]?.toFixed(2) ?? "-"}</td>
                  ))}
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
      <p className="hint">점수 = 판단 영역의 어두운 픽셀 비율 · 평균이 {p.emptyRatio} 이상이면 빈 칸으로 봄</p>
    </div>
  );
}
