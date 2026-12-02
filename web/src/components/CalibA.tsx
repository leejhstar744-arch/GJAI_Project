import { useEffect, useRef, useState } from "react";
import { api, waitJob, type Calib, type CalibAIn, type CalibAResult, type Job } from "../api";

// 높이 보정 A (체커보드 재보정): 계산 → 확인 → 적용 · 이력 · 되돌리기.
// 계산 결과는 이력에만 저장되고, '적용' 을 눌러야 지금 보정으로 바뀜. 화면을 새로 고쳐도 마지막 결과를 다시 보여 줌.
type Src = CalibAIn["src"];
type Mode = "tape" | "base" | "photo";

const JOB_KEY = "calib-studio-a-job";
const fmt = (v: unknown, unit = "") => (v === null || v === undefined || v === "" ? "-" : `${v}${unit}`);
const today = () => {
  const d = new Date();
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T`;
};
const nowMinute = () => {
  const d = new Date();
  const p = (n: number) => String(n).padStart(2, "0");
  return `${today()}${p(d.getHours())}:${p(d.getMinutes())}`;
};

type Props = {
  heightOn: boolean | null;
  onError: (e: unknown) => void;
  onNote: (m: string) => void;
};

export function CalibA({ heightOn, onError, onNote }: Props) {
  const [calib, setCalib] = useState<Calib | null>(null);
  const [src, setSrc] = useState<Src>("api");
  const [since, setSince] = useState(today() + "00:00");
  const [zip, setZip] = useState<File | null>(null);
  const [folder, setFolder] = useState("out/calib_20261130");
  const [square, setSquare] = useState(24.2);
  const [board, setBoard] = useState("9x6");
  const [keep, setKeep] = useState(true);
  const [mode, setMode] = useState<Mode>("tape");
  const [tape, setTape] = useState(58);
  const [base, setBase] = useState<number | null>(null);
  const [force, setForce] = useState(false);
  const [job, setJob] = useState<Job<CalibAResult> | null>(null);
  const [running, setRunning] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const [rollTo, setRollTo] = useState("");
  const [open, setOpen] = useState(false);
  const started = useRef(0);

  const refresh = () => api.calib().then(setCalib).catch(onError);
  useEffect(() => {
    refresh();
    // 새로 고침 전 마지막 A 결과 (서버를 다시 켜면 사라짐)
    let id: string | null = null;
    try {
      id = sessionStorage.getItem(JOB_KEY);
    } catch {
      /* 저장소 막힘 */
    }
    if (id)
      api
        .job<CalibAResult>(id)
        .then((j) => {
          setOpen(true);
          if (j.status === "running") follow(j);
          else setJob(j);
        })
        .catch(() => undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => {
    if (base === null && calib?.meta?.baseline_mm) setBase(Number(calib.meta.baseline_mm));
  }, [calib, base]);
  useEffect(() => {
    if (!running) return;
    const t = setInterval(() => setTick((n) => n + 1), 1000);
    return () => clearInterval(t);
  }, [running]);

  const follow = async (j: Job<CalibAResult>) => {
    setOpen(true);
    setRunning(j.message || "A 계산 중…");
    started.current = Date.now() - j.elapsed * 1000;
    try {
      sessionStorage.setItem(JOB_KEY, j.id);
    } catch {
      /* 저장소 막힘 */
    }
    try {
      const done = await waitJob(j, (x) => setRunning(x.message || "A 계산 중…"), 1500);
      setJob(done);
      if (done.status === "error") onError(new Error("A 계산 중 오류: " + done.error));
      refresh();
    } catch (e) {
      onError(e);
    } finally {
      setRunning(null);
    }
  };

  const run = async () => {
    const body: CalibAIn = { src, square, board, keep };
    if (src === "api") body.since = since;
    if (src === "dir") body.folder = folder;
    if (mode === "tape") body.tape = tape;
    if (mode === "base" && base) body.base = base;
    if (mode === "photo") body.force = force;
    try {
      if (src === "zip") {
        if (!zip) throw new Error("체커보드 사진 ZIP 을 고르세요");
        setRunning("ZIP 올리는 중…");
        body.upload = (await api.upload(zip)).id;
      }
      setJob(null);
      await follow(await api.calibA(body));
    } catch (e) {
      setRunning(null);
      onError(e);
    }
  };

  const res = job?.status === "done" ? job.result : null;
  const apply = async () => {
    if (!job || !res?.id) return;
    try {
      const c = await api.applyCalib(job.id);
      setCalib(c);
      setJob({ ...job, result: { ...res, applied: true } });
      onNote(`높이 보정 A 적용: ${res.id} (이전 보정은 아래 이력에서 되돌릴 수 있음)`);
    } catch (e) {
      onError(e);
    }
  };
  const discard = () => {
    if (res?.id) onNote(`A 결과를 적용하지 않았습니다 (${res.id} 는 이력에만 남음)`);
    setJob(null);
    try {
      sessionStorage.removeItem(JOB_KEY);
    } catch {
      /* 저장소 막힘 */
    }
  };
  const reference = async () => {
    try {
      const r = await api.reference();
      onNote(`거리 기준 ${r.reference_cm}cm 를 보정 ${r.id} 에 기록`);
      refresh();
    } catch (e) {
      onError(e);
    }
  };
  const rollback = async () => {
    if (!rollTo || !window.confirm(`높이 보정을 ${rollTo} 로 되돌릴까요? (다음 실행부터 이 보정을 씀)`)) return;
    try {
      setCalib(await api.rollback(rollTo));
      onNote(`높이 보정을 ${rollTo} 로 되돌림`);
      setRollTo("");
    } catch (e) {
      onError(e);
    }
  };

  const rep = (res?.report ?? {}) as Record<string, unknown>;
  const floor = res?.dist.length ? Math.max(...res.dist.map(([, d]) => d)) : null;
  const photoB = res?.info.baseline_photo_mm ?? (rep.baseline_from_photos_mm as number | undefined);
  const meta = calib?.meta ?? {};
  const others = (calib?.history ?? []).filter((h) => !h.current);
  void tick;

  return (
    <details className="card wide calib" open={open} onToggle={(e) => setOpen((e.target as HTMLDetailsElement).open)}>
      <summary>
        <h2>높이 보정 A — 체커보드 재보정 (계산 → 확인 → 적용)</h2>
      </summary>
      <p className="hint">
        지금 보정: {calib?.current ?? "…"} · 간격 {fmt(meta.baseline_mm, "mm")} · 세로 어긋남 {fmt(meta.rect_dy_median_px, "px")}
        {heightOn === false && " · 높이 모듈이 꺼져 있어 새 보정은 켤 때부터 쓰임"}
      </p>

      <div className="agrid">
        <div className="ain">
          <h3>체커보드 사진</h3>
          <div className="radios">
            <label><input type="radio" checked={src === "api"} onChange={() => setSrc("api")} /> 카메라 서버 (촬영 시작 이후)</label>
            <label><input type="radio" checked={src === "zip"} onChange={() => setSrc("zip")} /> ZIP 올리기</label>
            <label><input type="radio" checked={src === "dir"} onChange={() => setSrc("dir")} /> 폴더 (L_NN · R_NN)</label>
          </div>
          {src === "api" && (
            <>
              <button className="btn out" onClick={() => setSince(nowMinute())}>촬영 시작 — 지금 시각 기록</button>
              <label className="field">이 시각 이후 동시 촬영 사진<input value={since} onChange={(e) => setSince(e.target.value)} /></label>
              <p className="hint">체커보드를 트레이에 놓고 위치 · 높이를 바꾸며, 30° 정도 기울인 사진도 섞어 대시보드에서 동시 촬영 15~30쌍</p>
            </>
          )}
          {src === "zip" && (
            <label className="field">
              체커보드 사진 ZIP (파일 · 폴더 이름에 CL/CR · C1/C2 · L/R 표시)
              <input type="file" accept=".zip" onChange={(e) => setZip(e.target.files?.[0] ?? null)} />
            </label>
          )}
          {src === "dir" && (
            <label className="field">사진 폴더 (프로젝트 폴더 기준)<input value={folder} onChange={(e) => setFolder(e.target.value)} /></label>
          )}
          <div className="two">
            <label className="field">칸 크기 (mm)<input type="number" step={0.1} value={square} onChange={(e) => setSquare(Number(e.target.value))} /></label>
            <label className="field">내부 코너 수<input value={board} onChange={(e) => setBoard(e.target.value)} /></label>
          </div>
          <label className="check"><input type="checkbox" checked={keep} onChange={(e) => setKeep(e.target.checked)} /> 렌즈 값 고정 (보드를 기울여 찍지 않았으면 켜기)</label>

          <h3>거리 맞추기</h3>
          <div className="radios">
            <label><input type="radio" checked={mode === "tape"} onChange={() => setMode("tape")} /> 줄자 카메라 → 바닥 거리 (cm)</label>
            <label><input type="radio" checked={mode === "base"} onChange={() => setMode("base")} /> 카메라 간격 지정 (mm)</label>
            <label><input type="radio" checked={mode === "photo"} onChange={() => setMode("photo")} /> 사진 값 그대로</label>
          </div>
          {mode === "tape" && (
            <label className="field" title="카메라 렌즈 → 트레이 바닥(보드를 놓은 면). 가장 먼 보드를 바닥 보드로 보고 간격을 맞춤">
              줄자 거리 (cm)<input type="number" step={0.5} value={tape} onChange={(e) => setTape(Number(e.target.value))} />
            </label>
          )}
          {mode === "base" && (
            <label className="field">카메라 간격 (mm)<input type="number" step={0.1} value={base ?? ""} onChange={(e) => setBase(Number(e.target.value))} /></label>
          )}
          {mode === "photo" && (
            <label className="check"><input type="checkbox" checked={force} onChange={(e) => setForce(e.target.checked)} /> 간격이 이전보다 10% 넘게 바뀌어도 저장 (카메라를 옮겼을 때)</label>
          )}
          <button className="btn" style={{ marginTop: 10 }} onClick={run} disabled={!!running}>
            A 실행 (적용 전 확인)
          </button>
        </div>

        <div className="aout">
          {running ? (
            <div className="note inline info">
              <span className="spin" aria-hidden /> {running} · {Math.round((Date.now() - started.current) / 1000)}초 — 1~몇 분 걸립니다. 다른 작업을 해도 됩니다.
            </div>
          ) : !job ? (
            <p className="note inline info">왼쪽에서 사진과 값을 정하고 'A 실행' 을 누르세요. 결과는 바로 적용되지 않고 여기서 확인한 뒤 적용합니다.</p>
          ) : !res?.ok ? (
            <>
              <p className="note inline bad">A 실패 — {res?.reason ?? job.error} (지금 보정은 그대로)</p>
              {res?.pairing && <p className="hint">{res.pairing}</p>}
              {res?.log && (
                <details>
                  <summary className="hint">계산 기록</summary>
                  <pre className="log">{res.log}</pre>
                </details>
              )}
            </>
          ) : (
            <>
              <p className="note inline okbar">
                A 계산 성공 — 보정 {res.id} {res.applied ? "(적용됨)" : "(아직 적용 전)"} · {job.elapsed}초
              </p>
              <div className="mets three">
                <div className="met" title="1.5px 이하면 통과"><span>세로 어긋남</span><b>{fmt(rep.rect_dy_median_px, " px")}</b></div>
                <div className="met" title={photoB ? `사진 값 ${photoB}mm` : undefined}>
                  <span>카메라 간격</span><b>{fmt(rep.baseline_mm, " mm")}</b>
                  {photoB !== undefined && <small>사진 값 {photoB}mm</small>}
                </div>
                <div className="met"><span>사용한 쌍</span><b>{((rep.pairs_used as unknown[]) ?? []).length}</b></div>
                <div className="met">
                  <span>바닥 보드 거리 (가장 먼 보드)</span>
                  <b>{floor !== null ? `${floor} cm` : "-"}</b>
                  {floor !== null && res.tape ? <small>{(floor - res.tape >= 0 ? "+" : "") + (floor - res.tape).toFixed(1)} cm (줄자 {res.tape})</small> : null}
                </div>
                <div className="met" title="렌즈 값 고정이면 지금 보정과 같음"><span>초점거리</span><b>{fmt(rep.fx_left, " px")}</b></div>
              </div>
              {res.dist.length > 0 && <p className="hint">보드 거리(cm): {res.dist.map(([k, v]) => `${k} ${v}`).join(" · ")}</p>}
              <img className="rect" src={api.rectifiedUrl(job.id)} alt="평행화 확인" onError={(e) => ((e.target as HTMLImageElement).style.display = "none")} />
              <p className="hint">평행화 확인 (가로선과 같은 높이에 같은 코너가 와야 함)</p>
              <div className="row">
                {res.applied ? (
                  <button className="btn out" onClick={reference} title="B(자동 미세 조정)가 좌우 돌아감까지 맞추게 지금 트레이 거리를 기준으로 기록">
                    거리 기준 기록 (카메라 서버 최신 사진)
                  </button>
                ) : (
                  <>
                    <button className="btn" onClick={apply}>적용 — 지금 보정으로</button>
                    <button className="btn out" onClick={discard}>버리기</button>
                  </>
                )}
              </div>
            </>
          )}
        </div>
      </div>

      <h3 style={{ marginTop: 16 }}>보정 이력 · 되돌리기</h3>
      <div className="tablewrap">
        <table className="scores hist">
          <thead>
            <tr><th></th><th>버전</th><th>출처</th><th>간격(mm)</th><th>세로 어긋남(px)</th><th>거리 기준(cm)</th><th>설명</th></tr>
          </thead>
          <tbody>
            {(calib?.history ?? []).map((h) => (
              <tr key={h.id} className={h.current ? "cur" : ""}>
                <td>{h.current ? "▶" : ""}</td>
                <td>{h.id}</td>
                <td>{fmt(h.source)}</td>
                <td>{fmt(h.baseline_mm)}</td>
                <td>{fmt(h.rect_dy_median_px)}</td>
                <td>{fmt(h.reference_cm)}</td>
                <td>{h.note ?? ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="row" style={{ marginTop: 8 }}>
        <select value={rollTo} onChange={(e) => setRollTo(e.target.value)} aria-label="되돌릴 버전">
          <option value="">되돌릴 버전 고르기</option>
          {others.map((h) => (
            <option key={h.id} value={h.id}>{h.id} · {fmt(h.baseline_mm, "mm")}</option>
          ))}
        </select>
        <button className="btn out" onClick={rollback} disabled={!rollTo}>이 버전으로 되돌리기</button>
      </div>
    </details>
  );
}
