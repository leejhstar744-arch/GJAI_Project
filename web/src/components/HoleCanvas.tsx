import { useRef, useState } from "react";
import type { Circle } from "../api";

// 사진 + 구멍 원 (SVG). 좌표는 원본 사진 px (viewBox = 원본 크기) → 화면 크기와 무관.
//   원 끌기 = 그 칸만 이동 · Shift + 끌기 = 격자 전체 이동 · 클릭(거의 안 움직임) = 식물 O/X
type Props = {
  src: string;
  w: number;
  h: number;
  circles: Circle[];
  plants: Record<string, boolean>;
  mismatch: Set<string>;
  scores?: Record<string, number>;
  editable?: boolean;
  onToggle?: (cell: string) => void;
  onMoveCell?: (cell: string, dx: number, dy: number) => void;
  onMoveGrid?: (dx: number, dy: number) => void;
};

type Drag = { id: string; pid: number; x0: number; y0: number; dx: number; dy: number; shift: boolean; moved: boolean };

const CLICK_PX = 4; // 화면 px 로 이만큼 안 움직이면 클릭

export function HoleCanvas(p: Props) {
  const svg = useRef<SVGSVGElement>(null);
  const [drag, setDrag] = useState<Drag | null>(null);
  const [loaded, setLoaded] = useState<string | null>(null);

  const toImg = (e: React.PointerEvent) => {
    const m = svg.current?.getScreenCTM();
    if (!m) return { x: 0, y: 0 };
    const pt = new DOMPoint(e.clientX, e.clientY).matrixTransform(m.inverse());
    return { x: pt.x, y: pt.y };
  };
  const scale = () => (svg.current ? svg.current.getBoundingClientRect().width / p.w : 1);

  const down = (e: React.PointerEvent, id: string) => {
    if (!p.editable || e.button !== 0) return;
    e.preventDefault();
    try {
      (e.currentTarget as Element).setPointerCapture(e.pointerId); // 원 밖으로 빨리 끌어도 놓치지 않게
    } catch {
      /* 일부 환경(합성 이벤트 등)에서는 캡처 불가 → svg 의 move/up 으로 처리 */
    }
    const { x, y } = toImg(e);
    setDrag({ id, pid: e.pointerId, x0: x, y0: y, dx: 0, dy: 0, shift: e.shiftKey, moved: false });
  };
  const move = (e: React.PointerEvent) => {
    if (!drag || e.pointerId !== drag.pid) return;
    const { x, y } = toImg(e);
    const dx = x - drag.x0, dy = y - drag.y0;
    setDrag({ ...drag, dx, dy, moved: drag.moved || Math.hypot(dx, dy) * scale() > CLICK_PX });
  };
  const up = (e: React.PointerEvent) => {
    if (!drag || e.pointerId !== drag.pid) return;
    const d = drag;
    setDrag(null);
    if (!d.moved) p.onToggle?.(d.id);
    else if (d.shift) p.onMoveGrid?.(d.dx, d.dy);
    else p.onMoveCell?.(d.id, d.dx, d.dy);
  };

  const font = p.w / 64;
  return (
    <div className="photo canvas">
      <img src={p.src} alt="" onLoad={() => setLoaded(p.src)} draggable={false} />
      <svg
        ref={svg}
        viewBox={`0 0 ${p.w} ${p.h}`}
        className={p.editable ? "edit" : ""}
        style={{ opacity: loaded === p.src ? 1 : 0.4 }}
        onPointerMove={move}
        onPointerUp={up}
        onPointerCancel={() => setDrag(null)}
      >
        {p.circles.map((c) => {
          const plant = !!p.plants[c.id];
          const off = drag && (drag.shift || drag.id === c.id) ? `translate(${drag.dx} ${drag.dy})` : undefined;
          const sel = drag?.id === c.id;
          const label = `${c.id} ${plant ? "O" : "X"}` + (p.scores?.[c.id] !== undefined ? ` ${p.scores[c.id].toFixed(2)}` : "");
          return (
            <g
              key={c.id}
              transform={off}
              className={`hole ${plant ? "plant" : "empty"} ${p.mismatch.has(c.id) ? "warn" : ""} ${sel ? "sel" : ""}`}
              onPointerDown={(e) => down(e, c.id)}
            >
              <circle className="pitch" cx={c.x} cy={c.y} r={c.pr} />
              <circle className="area" cx={c.x} cy={c.y} r={c.r} />
              {p.mismatch.has(c.id) && <circle className="ring" cx={c.x} cy={c.y} r={c.r * 1.12} />}
              <path className="cross" d={`M${c.x - c.r * 0.3} ${c.y}h${c.r * 0.6}M${c.x} ${c.y - c.r * 0.3}v${c.r * 0.6}`} />
              <text x={c.x} y={c.y - c.r - font * 0.5} fontSize={font} textAnchor="middle">
                {label}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}
