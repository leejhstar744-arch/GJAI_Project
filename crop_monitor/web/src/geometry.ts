// 격자 → 구멍 원 (원본 사진 px). 서버 계산과 같은 식이라 끄는 동안 브라우저에서 바로 그림.
//   중심  = hole_vlm.grid_holes + 칸별 미세 이동 (crop_monitor/studio/core.holes_from_grid)
//   간격  = 가장 가까운 다른 구멍까지 거리 (layout.camera_holes)
//   작은 원(빈 화분 판단 영역) = 간격 × radius_ratio, 큰 얇은 원(화분 크기 참고) = 간격 × 0.42
import type { Circle, Grid, Holes } from "./api";

export const PITCH_RATIO = 0.42;

export const cellId = (r: number, c: number) => `R${r}C${c}`;

export function centers(g: Grid, rows: number, cols: number): Record<string, [number, number]> {
  const c = Math.cos(g.theta), s = Math.sin(g.theta);
  const ax = [c * g.px, s * g.px], ay = [-s * g.py, c * g.py];
  const out: Record<string, [number, number]> = {};
  for (let r = 0; r < rows; r++) {
    for (let k = 0; k < cols; k++) {
      const u = k - (cols - 1) / 2, v = r - (rows - 1) / 2;
      const id = cellId(r + 1, k + 1);
      const o = g.offsets[id] ?? [0, 0];
      out[id] = [g.cx + u * ax[0] + v * ay[0] + o[0], g.cy + u * ax[1] + v * ay[1] + o[1]];
    }
  }
  return out;
}

export function circles(g: Grid, rows: number, cols: number, radiusRatio: number): Circle[] {
  const pts = centers(g, rows, cols);
  const ids = Object.keys(pts);
  return ids.map((id) => {
    const [x, y] = pts[id];
    let sp = Infinity;
    for (const o of ids) if (o !== id) sp = Math.min(sp, Math.hypot(pts[o][0] - x, pts[o][1] - y));
    if (!isFinite(sp)) sp = 0.25 * Math.max(g.px, g.py) * 4;
    return { id, x, y, r: radiusRatio * sp, pr: PITCH_RATIO * sp };
  });
}

// 저장된 위치 대비 이동 (px): 평균 · 최대. 서버 save_holes 가 1px 미만이면 쓰지 않는 것과 같은 기준.
export function moved(g: Grid, rows: number, cols: number, saved: Holes, w: number, h: number) {
  const pts = centers(g, rows, cols);
  const d = Object.keys(pts)
    .filter((k) => saved[k])
    .map((k) => Math.hypot(pts[k][0] - saved[k][0] * w, pts[k][1] - saved[k][1] * h));
  if (!d.length) return { mean: 0, max: 0 };
  return { mean: d.reduce((a, b) => a + b, 0) / d.length, max: Math.max(...d) };
}

export const deg = (rad: number) => (rad * 180) / Math.PI;
export const rad = (d: number) => (d * Math.PI) / 180;
