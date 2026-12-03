// 편집 상태 (카메라별 격자 + 식물 표) 와 실행 취소 · 다시 실행.
// 숫자 칸을 연달아 고칠 때처럼 같은 종류 변경이 0.8초 안에 이어지면 실행 취소 한 번으로 묶음.
// 기록은 ref 에 두고 setState 에는 완성된 값만 넘김 (React 개발 모드가 갱신 함수를 두 번 불러도 기록이 두 번 쌓이지 않게).
import { useCallback, useRef, useState } from "react";
import type { Grid } from "./api";

export type EditState = { grids: Record<string, Grid>; plants: Record<string, boolean> };

const LIMIT = 200;
const MERGE_MS = 800;

export function useEditor() {
  const [state, setState] = useState<EditState>({ grids: {}, plants: {} });
  const cur = useRef(state);
  const past = useRef<EditState[]>([]);
  const future = useRef<EditState[]>([]);
  const last = useRef<{ key: string; t: number }>({ key: "", t: 0 });

  const show = (s: EditState) => {
    cur.current = s;
    setState(s);
  };

  const commit = useCallback((fn: (s: EditState) => EditState, mergeKey?: string) => {
    const s = cur.current;
    const next = fn(s);
    if (next === s) return;
    const now = Date.now();
    const merge = mergeKey && last.current.key === mergeKey && now - last.current.t < MERGE_MS;
    if (!merge) {
      past.current.push(s);
      if (past.current.length > LIMIT) past.current.shift();
    }
    last.current = { key: mergeKey ?? "", t: now };
    future.current = [];
    show(next);
  }, []);

  // 새 사진 · 저장된 값으로 시작 (실행 취소 기록도 비움)
  const reset = useCallback((s: EditState) => {
    past.current = [];
    future.current = [];
    last.current = { key: "", t: 0 };
    show(s);
  }, []);

  const undo = useCallback(() => {
    const p = past.current.pop();
    if (!p) return;
    future.current.push(cur.current);
    last.current = { key: "", t: 0 };
    show(p);
  }, []);

  const redo = useCallback(() => {
    const f = future.current.pop();
    if (!f) return;
    past.current.push(cur.current);
    last.current = { key: "", t: 0 };
    show(f);
  }, []);

  // ── 편집 동작 ──
  const setGrid = useCallback(
    (cam: string, patch: Partial<Grid>, mergeKey?: string) =>
      commit((s) => (s.grids[cam] ? { ...s, grids: { ...s.grids, [cam]: { ...s.grids[cam], ...patch } } } : s), mergeKey),
    [commit],
  );
  const moveCell = useCallback(
    (cam: string, cell: string, dx: number, dy: number) =>
      commit((s) => {
        const g = s.grids[cam];
        if (!g) return s;
        const o = g.offsets[cell] ?? [0, 0];
        const n: [number, number] = [Math.round((o[0] + dx) * 10) / 10, Math.round((o[1] + dy) * 10) / 10];
        return { ...s, grids: { ...s.grids, [cam]: { ...g, offsets: { ...g.offsets, [cell]: n } } } };
      }),
    [commit],
  );
  const moveGrid = useCallback(
    (cam: string, dx: number, dy: number) =>
      commit((s) => {
        const g = s.grids[cam];
        return g ? { ...s, grids: { ...s.grids, [cam]: { ...g, cx: g.cx + dx, cy: g.cy + dy } } } : s;
      }),
    [commit],
  );
  const togglePlant = useCallback(
    (cell: string) => commit((s) => ({ ...s, plants: { ...s.plants, [cell]: !s.plants[cell] } })),
    [commit],
  );
  const replaceGrid = useCallback((cam: string, g: Grid) => commit((s) => ({ ...s, grids: { ...s.grids, [cam]: g } })), [commit]);
  const setPlants = useCallback((p: Record<string, boolean>) => commit((s) => ({ ...s, plants: p })), [commit]);

  return {
    state,
    reset,
    undo,
    redo,
    canUndo: past.current.length > 0,
    canRedo: future.current.length > 0,
    setGrid,
    moveCell,
    moveGrid,
    togglePlant,
    replaceGrid,
    setPlants,
  };
}
