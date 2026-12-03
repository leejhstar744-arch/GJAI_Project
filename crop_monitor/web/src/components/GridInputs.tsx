import { useEffect, useState } from "react";
import type { Grid } from "../api";
import { deg, rad } from "../geometry";

// 격자 숫자 칸. 글자를 치는 중에는 그 칸 값을 그대로 두고, 숫자가 되면 바로 반영 (원이 같이 움직임).
// 원을 끌거나 자동 맞추기로 격자가 바뀌면 칸 값도 따라 바뀜.
function Num({ label, value, step, digits, onChange }: { label: string; value: number; step: number; digits: number; onChange: (v: number) => void }) {
  const [text, setText] = useState(value.toFixed(digits));
  const [focus, setFocus] = useState(false);
  useEffect(() => {
    if (!focus || Number(text) !== Number(value.toFixed(digits))) setText(value.toFixed(digits));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value]);
  return (
    <label className="num">
      <span>{label}</span>
      <input
        type="number"
        step={step}
        value={text}
        onFocus={() => setFocus(true)}
        onBlur={() => {
          setFocus(false);
          setText(value.toFixed(digits));
        }}
        onChange={(e) => {
          setText(e.target.value);
          const v = Number(e.target.value);
          if (e.target.value !== "" && Number.isFinite(v)) onChange(v);
        }}
      />
    </label>
  );
}

type Props = {
  grid: Grid;
  onPatch: (patch: Partial<Grid>, key: string) => void;
  onClearOffsets: () => void;
  onSaved: () => void;
  changed: boolean;
};

export function GridInputs({ grid, onPatch, onClearOffsets, onSaved, changed }: Props) {
  const offs = Object.keys(grid.offsets);
  return (
    <>
      <div className="two">
        <Num label="가운데 x (px)" value={grid.cx} step={2} digits={1} onChange={(v) => onPatch({ cx: v }, "cx")} />
        <Num label="가운데 y (px)" value={grid.cy} step={2} digits={1} onChange={(v) => onPatch({ cy: v }, "cy")} />
        <Num label="가로 간격 (px)" value={grid.px} step={1} digits={1} onChange={(v) => v > 0 && onPatch({ px: v }, "px")} />
        <Num label="세로 간격 (px)" value={grid.py} step={1} digits={1} onChange={(v) => v > 0 && onPatch({ py: v }, "py")} />
      </div>
      <Num label="회전 (°)" value={deg(grid.theta)} step={0.2} digits={2} onChange={(v) => onPatch({ theta: rad(v) }, "theta")} />
      {offs.length > 0 && <p className="hint">칸별 미세 이동 {offs.length}칸: {offs.join(", ")}</p>}
      <div className="two" style={{ marginTop: 6 }}>
        <button className="btn out" onClick={onClearOffsets} disabled={!offs.length}>
          칸별 이동 지우기
        </button>
        <button className="btn out" onClick={onSaved} disabled={!changed}>
          저장된 위치로
        </button>
      </div>
    </>
  );
}
