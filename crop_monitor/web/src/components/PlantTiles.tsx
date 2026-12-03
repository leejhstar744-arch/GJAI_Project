// 트레이 칸 타일: 누르면 식물 O/X. 주황 테두리 = 사진 판단과 표가 다름, • = 저장된 표와 다름(바뀐 칸).
type Props = {
  cells: string[];
  cols: number;
  plants: Record<string, boolean>;
  saved: Record<string, boolean>;
  avg: Record<string, number>;
  emptyRatio: number;
  mismatch: Set<string>;
  onToggle: (cell: string) => void;
};

export function PlantTiles(p: Props) {
  return (
    <>
      <div className="tiles" style={{ gridTemplateColumns: `repeat(${p.cols}, 1fr)` }}>
        {p.cells.map((c) => {
          const o = !!p.plants[c];
          const chg = o !== !!p.saved[c];
          const sc = p.avg[c];
          return (
            <button
              key={c}
              className={`tile ${o ? "o" : "x"} ${p.mismatch.has(c) ? "warn" : ""}`}
              onClick={() => p.onToggle(c)}
              title={sc !== undefined ? `사진 판단 점수 평균 ${sc.toFixed(2)} (기준 ${p.emptyRatio} 이상이면 빈 칸)` : undefined}
              aria-pressed={o}
            >
              {chg && <span className="chg" aria-label="바뀜">•</span>}
              <span className="id">{c}</span>
              <b>{o ? "O" : "X"}</b>
              <span className="what">{o ? "식물" : "빈 칸"}</span>
            </button>
          );
        })}
      </div>
      <div className="legend">
        <span><i className="sw o" /> 식물(O)</span>
        <span><i className="sw x" /> 빈 칸(X)</span>
        <span><i className="sw warn" /> 사진 판단과 다름</span>
        <span><b className="dotc">•</b> 바뀐 칸</span>
      </div>
    </>
  );
}
