import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError, waitJob, type Health, type Layout, type PhotoInfo, type PhotoItem, type SavedHoles, type Studio, type Versions } from "./api";
import { CalibA } from "./components/CalibA";
import { Changes, Preview } from "./components/Changes";
import { HeightCard } from "./components/HeightCard";
import { HoleCanvas } from "./components/HoleCanvas";
import { PlantTiles } from "./components/PlantTiles";
import { Sidebar } from "./components/Sidebar";
import { TopBar, useTheme } from "./components/TopBar";
import { circles, moved } from "./geometry";
import { useEditor } from "./useEditor";

// 보정 스튜디오: 칸 편집 (원 끌기 · 격자 값 · O/X 타일 · 미리보기 · 저장 · 자동 맞추기 · 실행 취소)
// + 높이 모듈 켜기 · 끄기 + 높이 보정 A (계산 → 확인 → 적용 · 이력 · 되돌리기).
export default function App() {
  const [theme, setTheme] = useTheme();
  const [health, setHealth] = useState<Health | null>(null);
  const [studio, setStudio] = useState<Studio | null>(null);
  const [photos, setPhotos] = useState<PhotoItem[]>([]);
  const [photoId, setPhotoId] = useState<string | null>(null);
  const [info, setInfo] = useState<PhotoInfo | null>(null);
  const [cam, setCam] = useState("CL");
  const [savedHoles, setSavedHoles] = useState<SavedHoles>({});
  const [savedPlants, setSavedPlants] = useState<Record<string, boolean>>({});
  const [versions, setVersions] = useState<Versions>({});
  const [layout, setLayout] = useState<Layout | null>(null);
  const [error, setError] = useState<{ msg: string; conflict?: boolean } | null>(null);
  const [notes, setNotes] = useState<string[]>([]);
  const [latestBusy, setLatestBusy] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const ed = useEditor();
  const { grids, plants } = ed.state;

  const fail = (e: unknown) =>
    setError({ msg: e instanceof Error ? e.message : String(e), conflict: e instanceof ApiError && e.status === 409 });
  const note = (m: string) => setNotes((n) => [m, ...n].slice(0, 4));

  // ── 처음: 설정 · 사진 목록 ──
  const loadStudio = useCallback(async () => {
    const s = await api.studio();
    setStudio(s);
    setSavedPlants(s.plants);
    setVersions(s.versions);
    return s;
  }, []);

  useEffect(() => {
    api.health().then(setHealth).catch(fail);
    Promise.all([loadStudio(), api.photos()])
      .then(([s, ps]) => {
        setPhotos(ps);
        setCam(s.cameras[0] ?? "CL");
        ed.reset({ grids: {}, plants: s.plants });
        setPhotoId(ps[0]?.id ?? null);
      })
      .catch(fail);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // ── 사진이 바뀌면: 크기 · 저장된 구멍 위치 → 격자 (식물 표 편집은 유지) ──
  const plantsRef = useRef(plants);
  plantsRef.current = plants;
  const loadPhoto = useCallback(
    async (pid: string) => {
      setInfo(null);
      setLayout(null);
      const [i, h] = await Promise.all([api.photoInfo(pid), api.holes(pid)]);
      setInfo(i);
      setSavedHoles(h);
      ed.reset({ grids: Object.fromEntries(Object.entries(h).map(([c, v]) => [c, v.grid])), plants: plantsRef.current });
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );
  useEffect(() => {
    if (photoId) loadPhoto(photoId).catch(fail);
  }, [photoId, loadPhoto]);

  // ── 격자가 바뀌면 사진 판단 점수 다시 (끄는 동안은 원만 움직이고, 멈추면 0.25초 뒤 요청) ──
  const req = useRef(0);
  useEffect(() => {
    if (!photoId || !Object.keys(grids).length) return;
    const n = ++req.current;
    const t = setTimeout(() => {
      api
        .layout(photoId, grids)
        .then((l) => n === req.current && setLayout(l))
        .catch(fail);
    }, 250);
    return () => clearTimeout(t);
  }, [photoId, grids]);

  // ── 계산값 ──
  const rows = studio?.rows ?? 3, cols = studio?.cols ?? 4;
  const cells = studio?.cells ?? [];
  const cameras = studio?.cameras ?? ["CL", "CR"];
  const other = cameras.find((c) => c !== cam);
  const mismatch = useMemo(
    () => new Set(cells.filter((c) => layout && layout.photo_plant[c] !== undefined && layout.photo_plant[c] !== !!plants[c])),
    [cells, layout, plants],
  );
  const movedBy = useMemo(() => {
    const out: Record<string, { mean: number; max: number }> = {};
    for (const c of Object.keys(grids)) {
      const sz = info?.cams[c];
      if (sz && savedHoles[c]) out[c] = moved(grids[c], rows, cols, savedHoles[c].holes, sz.w, sz.h);
    }
    return out;
  }, [grids, info, savedHoles, rows, cols]);
  const plantsDirty = cells.some((c) => !!plants[c] !== !!savedPlants[c]);
  const holesDirty = Object.values(movedBy).some((m) => m.max >= 1);
  const dirty = plantsDirty || holesDirty;

  // ── 사진 바꾸기 (저장 안 한 구멍 위치가 있으면 확인) ──
  const pickPhoto = (pid: string) => {
    if (holesDirty && !window.confirm("저장하지 않은 구멍 위치 변경이 있습니다. 사진을 바꾸면 사라집니다. 계속할까요?")) return;
    setPhotoId(pid);
  };
  const latest = async () => {
    if (holesDirty && !window.confirm("저장하지 않은 구멍 위치 변경이 있습니다. 새 사진을 받으면 사라집니다. 계속할까요?")) return;
    setLatestBusy(true);
    setError(null);
    try {
      const i = await api.latestPhoto();
      setPhotos(await api.photos());
      setPhotoId(i.id);
    } catch (e) {
      fail(e);
    } finally {
      setLatestBusy(false);
    }
  };

  // ── 저장 ──
  const saveHoles = async () => {
    if (!photoId) return;
    setSaving(true);
    setError(null);
    try {
      const done: string[] = [];
      let v = versions;
      for (const [c, m] of Object.entries(movedBy)) {
        if (m.max < 1) continue;
        const r = await api.saveHoles(c, photoId, grids[c], v[`holes:${c}`]);
        v = r.versions;
        if (r.changed && r.holes) {
          setSavedHoles((s) => ({ ...s, [c]: { holes: r.holes!, grid: grids[c] } }));
          done.push(`${c} → ${r.file}` + (r.backup ? ` (백업 ${r.backup})` : ""));
        }
      }
      setVersions(v);
      note("구멍 위치 저장: " + (done.join(" · ") || "바뀐 것 없음"));
    } catch (e) {
      fail(e);
    } finally {
      setSaving(false);
    }
  };
  const savePlants = async () => {
    setSaving(true);
    setError(null);
    try {
      const r = await api.savePlants(plants, versions.plants);
      setSavedPlants(r.plants);
      setVersions(r.versions);
      note(`식물 위치 표 저장: ${r.changed.join(", ") || "바뀐 것 없음"}` + (r.backup ? ` (백업 ${r.backup})` : ""));
    } catch (e) {
      fail(e);
    } finally {
      setSaving(false);
    }
  };
  const saveHeight = async (on: boolean) => {
    setSaving(true);
    setError(null);
    try {
      const r = await api.saveHeight(on, versions.height);
      setVersions(r.versions);
      setStudio((s) => (s ? { ...s, height_enabled: r.enabled } : s));
      note(`높이 모듈 ${r.enabled ? "켬" : "끔"} 저장 (crops.yaml)` + (r.backup ? `, 백업 ${r.backup}` : ""));
    } catch (e) {
      fail(e);
    } finally {
      setSaving(false);
    }
  };
  // 다른 곳에서 파일이 바뀌었을 때: 저장된 값을 다시 읽음 (지금 편집은 버림)
  const reload = async () => {
    if (dirty && !window.confirm("지금 편집을 버리고 저장된 값을 다시 읽을까요?")) return;
    try {
      const s = await loadStudio();
      ed.reset({ grids: {}, plants: s.plants });
      plantsRef.current = s.plants;
      if (photoId) await loadPhoto(photoId);
      setError(null);
      note("저장된 값을 다시 읽었습니다");
    } catch (e) {
      fail(e);
    }
  };

  // ── 자동 맞추기 (저장하지 않음, 확인 후 저장) ──
  const autofit = async () => {
    if (!photoId) return;
    setBusy(`${cam} 밝기로 찾는 중…`);
    try {
      const j = await waitJob(await api.autofit(photoId, cam));
      if (j.status !== "done" || !j.result) throw new Error(j.error ?? "밝기 찾기 실패");
      ed.replaceGrid(cam, j.result.grid);
      note(`${cam} 밝기 찾기: 점수 ${j.result.score} ${j.result.ok ? "성공" : "실패 (기준 미만)"} — 확인 후 저장하세요`);
    } catch (e) {
      fail(e);
    } finally {
      setBusy(null);
    }
  };
  const vlm = async () => {
    if (!photoId || !grids[cam]) return;
    setBusy(`${cam} Claude 가 후보를 고르는 중 (3단계, 1분 안팎)…`);
    try {
      const j = await waitJob(await api.vlm(photoId, cam, grids[cam]), (x) => x.message && setBusy(x.message + "…"), 1500);
      if (j.status !== "done" || !j.result) throw new Error(j.error ?? "Claude 다듬기 실패");
      const r = j.result;
      ed.replaceGrid(cam, r.grid);
      note(
        `${cam} Claude 다듬기: 고른 후보 [${r.picks.join(", ")}], 요청 ${r.usage.requests}번 · 입력 토큰 ${r.usage.input_tokens}` +
          ` · 남은 어긋남 의견: ${r.hints.filter(Boolean).join(" / ") || "-"} — 확인 후 저장하세요`,
      );
    } catch (e) {
      fail(e);
    } finally {
      setBusy(null);
    }
  };

  // ── 단축키 · 나가기 경고 ──
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (t.tagName === "INPUT" || t.tagName === "SELECT" || t.tagName === "TEXTAREA") return;
      if (!(e.ctrlKey || e.metaKey)) return;
      const k = e.key.toLowerCase();
      if (k === "z" && !e.shiftKey) (e.preventDefault(), ed.undo());
      else if (k === "y" || (k === "z" && e.shiftKey)) (e.preventDefault(), ed.redo());
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [ed.undo, ed.redo]);
  useEffect(() => {
    const leave = (e: BeforeUnloadEvent) => {
      if (dirty) e.preventDefault();
    };
    window.addEventListener("beforeunload", leave);
    return () => window.removeEventListener("beforeunload", leave);
  }, [dirty]);

  // ── 화면 ──
  const rr = studio?.radius_ratio ?? 0.25;
  const canvas = (c: string, editable: boolean, w: number) => {
    const sz = info?.cams[c];
    const g = grids[c];
    if (!photoId || !sz || !g) return <div className="photo"><div className="empty">불러오는 중…</div></div>;
    return (
      <HoleCanvas
        src={api.photoUrl(photoId, c, w)}
        w={sz.w}
        h={sz.h}
        circles={circles(g, rows, cols, rr)}
        plants={plants}
        mismatch={mismatch}
        scores={layout?.cams[c]?.scores}
        editable={editable}
        onToggle={ed.togglePlant}
        onMoveCell={(cell, dx, dy) => ed.moveCell(c, cell, dx, dy)}
        onMoveGrid={(dx, dy) => ed.moveGrid(c, dx, dy)}
      />
    );
  };

  return (
    <>
      <TopBar theme={theme} onTheme={setTheme} />
      {health?.sandbox && (
        <p className="note warnbar">연습 모드 — 저장은 복사본({health.sandbox})에만 됩니다. 실제 설정은 그대로입니다.</p>
      )}
      {error && (
        <p className="note bad" role="alert">
          {error.msg}
          {error.conflict && (
            <button className="btn out small" onClick={reload}>
              다시 읽기
            </button>
          )}
          <button className="btn out small" onClick={() => setError(null)}>
            닫기
          </button>
        </p>
      )}
      {notes.map((m, i) => (
        <p key={i} className="note info">
          {m}
        </p>
      ))}
      <div className="body">
        <Sidebar
          photos={photos}
          photoId={photoId}
          onPhoto={pickPhoto}
          onLatest={latest}
          latestBusy={latestBusy}
          cameras={cameras}
          cam={cam}
          onCam={setCam}
          grid={grids[cam] ?? null}
          gridChanged={(movedBy[cam]?.max ?? 0) >= 1 || Object.keys(grids[cam]?.offsets ?? {}).length !== Object.keys(savedHoles[cam]?.grid.offsets ?? {}).length}
          onGridPatch={(patch, key) => ed.setGrid(cam, patch, `${cam}:${key}`)}
          onClearOffsets={() => ed.setGrid(cam, { offsets: {} })}
          onGridSaved={() => savedHoles[cam] && ed.replaceGrid(cam, savedHoles[cam].grid)}
          onAutofit={autofit}
          onVlm={vlm}
          busy={busy}
          onUndo={ed.undo}
          onRedo={ed.redo}
          canUndo={ed.canUndo}
          canRedo={ed.canRedo}
        />

        <main>
          {canvas(cam, true, 1600)}
          <p className="cap">
            {cam} 편집{info?.cams[cam] ? ` · 원본 ${info.cams[cam].w}×${info.cams[cam].h}` : ""}
            {info?.taken_at ? ` · 촬영 ${info.taken_at.slice(0, 16).replace("T", " ")}` : ""} · 큰 얇은 원 = 화분 크기 참고 · 작은 원 = 빈 화분 판단
            영역 · 주황 테두리 = 사진 판단과 표가 다름 · 숫자 = 어두운 픽셀 비율 (기준 {studio?.empty_ratio})
          </p>
          {other && (
            <>
              {canvas(other, false, 960)}
              <p className="cap">{other} (보기만 — 편집하려면 왼쪽에서 카메라를 바꾸세요)</p>
            </>
          )}
        </main>

        <section className="right">
          <div className="card">
            <h2>트레이 칸 — 누르면 식물 O/X, 원은 끌어서 이동</h2>
            <PlantTiles
              cells={cells}
              cols={cols}
              plants={plants}
              saved={savedPlants}
              avg={layout?.avg ?? {}}
              emptyRatio={studio?.empty_ratio ?? 0.275}
              mismatch={mismatch}
              onToggle={ed.togglePlant}
            />
            <h2 style={{ marginTop: 14 }}>변경 결과 미리보기</h2>
            <Preview plants={plants} savedPlants={savedPlants} status={info?.status ?? null} cells={cells} />
          </div>
          <Changes
            cells={cells}
            plants={plants}
            savedPlants={savedPlants}
            status={info?.status ?? null}
            moved={movedBy}
            layout={layout}
            emptyRatio={studio?.empty_ratio ?? 0.275}
            onSaveHoles={saveHoles}
            onSavePlants={savePlants}
            saving={saving}
          />
          <HeightCard saved={studio ? studio.height_enabled : null} onSave={saveHeight} saving={saving} />
        </section>

        <div className="calibcell">
          <CalibA heightOn={studio ? studio.height_enabled : null} onError={fail} onNote={note} />
        </div>
      </div>
    </>
  );
}
