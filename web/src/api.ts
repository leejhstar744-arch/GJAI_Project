// FastAPI(/api/*) 호출 모음. 화면 컴포넌트는 fetch 를 직접 쓰지 않고 여기 함수만 부름.
// 타입은 src/crop_monitor/web/app.py · studio.py 의 응답 모양과 같음.

export type Health = { ok: boolean; app: string; dist: boolean; sandbox: string | null };

export type Versions = Record<string, string | null>; // plants · height · holes:CL · holes:CR

export type Studio = {
  rows: number;
  cols: number;
  cells: string[];
  cameras: string[];
  radius_ratio: number;
  empty_ratio: number;
  presence_method: string | null;
  holes_mode: string | null;
  plants: Record<string, boolean>;
  height_enabled: boolean;
  versions: Versions;
};

export type PhotoItem = { id: string; label: string; kind: "run" | "sample" | "api"; status: string | null; taken_at: string | null };
export type PhotoInfo = { id: string; label: string | null; status: string | null; taken_at: string | null; cams: Record<string, { w: number; h: number }> };

export type Grid = { cx: number; cy: number; px: number; py: number; theta: number; offsets: Record<string, [number, number]> };
export type Holes = Record<string, [number, number]>;
export type SavedHoles = Record<string, { holes: Holes; grid: Grid }>;
export type Circle = { id: string; x: number; y: number; r: number; pr: number };
export type Layout = {
  cams: Record<string, { holes: Holes; scores: Record<string, number>; circles: Circle[] }>;
  avg: Record<string, number>;
  photo_plant: Record<string, boolean>;
  empty_ratio: number;
  mismatch?: string[];
};

export type Job<R = unknown> = { id: string; kind: string; status: "running" | "done" | "error"; message: string; result: R | null; error: string | null; elapsed: number };
export type CalibRow = { id: string; source: string | null; baseline_mm: number | null; rect_dy_median_px: number | null; reference_cm: number | null; note: string | null; created: string | null; current: boolean };
export type Calib = { current: string | null; meta: Record<string, unknown>; history: CalibRow[] };

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  const r = await fetch(path, {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!r.ok) {
    let msg = `${r.status} ${r.statusText}`;
    try {
      const j = await r.json();
      if (j?.detail) msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail);
    } catch {
      /* 본문 없음 */
    }
    throw new ApiError(r.status, msg);
  }
  return (await r.json()) as T;
}

const q = (o: Record<string, string | number | undefined>) =>
  "?" + Object.entries(o).filter(([, v]) => v !== undefined).map(([k, v]) => `${k}=${encodeURIComponent(String(v))}`).join("&");

export const api = {
  health: () => call<Health>("GET", "/api/health"),
  studio: () => call<Studio>("GET", "/api/studio"),
  photos: () => call<PhotoItem[]>("GET", "/api/photos"),
  latestPhoto: () => call<PhotoInfo>("POST", "/api/photos/latest"),
  photoInfo: (id: string) => call<PhotoInfo>("GET", "/api/photo/info" + q({ id })),
  photoUrl: (id: string, cam: string, w?: number) => "/api/photo/image" + q({ id, cam, w }),
  holes: (photo: string) => call<SavedHoles>("GET", "/api/holes" + q({ photo })),
  layout: (photo: string, grids: Record<string, Grid>, plants?: Record<string, boolean>) =>
    call<Layout>("POST", "/api/layout", { photo, grids, plants }),
  height: () => call<{ enabled: boolean }>("GET", "/api/height"),
  calib: () => call<Calib>("GET", "/api/calib"),
  job: <R,>(id: string) => call<Job<R>>("GET", `/api/jobs/${id}`),

  // 저장 (base = 화면이 읽은 파일 버전, 그 사이 다른 곳에서 바뀌었으면 409)
  saveHoles: (cam: string, photo: string, grid: Grid, base?: string | null) =>
    call<SaveHolesResult>("PUT", `/api/holes/${cam}`, { photo, grid, base: base ?? undefined }),
  savePlants: (plants: Record<string, boolean>, base?: string | null) =>
    call<SavePlantsResult>("PUT", "/api/plants", { plants, base: base ?? undefined }),
  saveHeight: (enabled: boolean, base?: string | null) =>
    call<{ changed: boolean; enabled: boolean; backup: string | null; versions: Versions }>("PUT", "/api/height", {
      enabled,
      base: base ?? undefined,
    }),

  // 작업
  autofit: (photo: string, cam: string) => call<Job<AutofitResult>>("POST", "/api/jobs/autofit", { photo, cam }),
  vlm: (photo: string, cam: string, grid: Grid) =>
    call<Job<VlmResult>>("POST", "/api/jobs/vlm", { photo, cam, grid, confirm_cost: true }),

  // 높이 보정 A
  upload: async (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    const r = await fetch("/api/uploads", { method: "POST", body: fd });
    if (!r.ok) {
      let msg = `${r.status} ${r.statusText}`;
      try {
        msg = (await r.json()).detail ?? msg;
      } catch {
        /* 본문 없음 */
      }
      throw new ApiError(r.status, msg);
    }
    return (await r.json()) as { id: string; name: string; bytes: number };
  },
  calibA: (body: CalibAIn) => call<Job<CalibAResult>>("POST", "/api/jobs/calib-a", body),
  rectifiedUrl: (job: string) => `/api/jobs/${job}/rectified`,
  applyCalib: (job: string) => call<Calib & { applied: string }>("POST", "/api/calib/apply", { job }),
  rollback: (to: string) => call<Calib>("POST", "/api/calib/rollback", { to }),
  reference: () => call<{ id: string; reference_cm: number }>("POST", "/api/calib/reference"),
};

export type CalibAIn = {
  src: "api" | "zip" | "dir";
  since?: string;
  upload?: string;
  folder?: string;
  square: number;
  board: string;
  keep: boolean;
  tape?: number;
  base?: number;
  force?: boolean;
};
export type CalibAResult = {
  ok: boolean;
  reason: string;
  report: Record<string, unknown>;
  id: string | null;
  info: { baseline_photo_mm?: number; floor_cm_photo?: number; first_id?: string; baseline_mm?: number };
  pairing: string;
  log: string;
  wd: string;
  dist: [string, number][];
  tape: number | null;
  applied: boolean;
};

export type SaveHolesResult = {
  changed: boolean;
  moved: { mean_px: number; max_px: number };
  file?: string;
  backup?: string | null;
  holes?: Holes;
  versions: Versions;
};
export type SavePlantsResult = { changed: string[]; backup: string | null; plants: Record<string, boolean>; versions: Versions };
export type AutofitResult = { cam: string; grid: Grid; ok: boolean; score: number; reason: string };
export type VlmResult = { cam: string; grid: Grid; picks: number[]; hints: (string | null)[]; usage: Record<string, number> };

// 작업이 끝날 때까지 기다림 (진행 메시지는 onTick 으로)
export async function waitJob<R>(job: Job<R>, onTick?: (j: Job<R>) => void, everyMs = 700): Promise<Job<R>> {
  let j = job;
  while (j.status === "running") {
    onTick?.(j);
    await new Promise((r) => setTimeout(r, everyMs));
    j = await api.job<R>(j.id);
  }
  return j;
}
