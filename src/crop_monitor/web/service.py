"""보정 스튜디오 서버 쪽 계산 (FastAPI 와 무관, 화면 없이 시험 가능).

- 사진: 실행 결과 폴더 · 샘플 · 카메라 서버 최신 사진. 사진은 id 로만 고름 (경로를 직접 받지 않음).
- 구멍 · 격자 · 점수 · 저장: crop_monitor.studio.core 의 함수를 그대로 씀.
- Ctx: 설정 파일 경로 · 보정 저장소 · A 계산 함수 묶음. 시험에서는 복사본으로 바꿔 끼움.
- 버전(versions): 파일 내용 해시. 화면이 읽은 뒤 다른 곳(다른 창 · 손 편집)에서 바뀌었으면 저장을 거절(409).
- Jobs: 오래 걸리는 작업(밝기 찾기 · Claude 다듬기 · 높이 보정 A)을 백그라운드 스레드로. 종류마다 한 번에 하나.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

import cv2
import numpy as np

from crop_monitor.modules.rose_growth.rose_pipeline.config import holes_paths, load_config
from crop_monitor.modules.rose_growth.rose_pipeline.layout import camera_holes
from crop_monitor.nodes.preprocess import read_image
from crop_monitor.registry import PROJECT_ROOT, resolve
from crop_monitor.studio import core as ce

GROWTH_CONFIG = "config/rose/growth.yaml"
PITCH_RATIO = 0.42                     # 화분 크기 참고 원 = 간격 × 0.42 (web/src/geometry.ts 와 같음)
STATUS_KO = {"ok": "정상", "warning": "주의", "critical": "위험"}

_SAMPLES = (("sample:3", "샘플 12/1 (CL3 · CR3)", "{}3.jpg"), ("sample:2", "샘플 11/27 (CL2 · CR2)", "{}2.jpg"),
            ("sample:1", "샘플 11/27 (CL1 · CR1)", "{}1.jpg"), ("sample:rose", "샘플 rose", "rose_{}.jpg"))


def _default_store():
    from crop_monitor.calibration.manager import get_store
    from crop_monitor.registry import height_config
    return get_store(height_config())


def _default_reference(store) -> tuple[str, float]:
    """카메라 서버 최신 사진으로 이 저장소의 지금 보정에 트레이 거리 기준 기록 (manager.set_reference 와 같은 계산).
    store 를 받아서 쓰므로 연습 모드에서는 복사본 저장소에만 기록."""
    from crop_monitor.calibration.refine import tray_distance_cm
    from crop_monitor.camera_api import latest_pairs
    from crop_monitor.registry import height_config, stereo_pair
    left, right = stereo_pair()
    p = latest_pairs(1)[0]
    cm = tray_distance_cm(store.load(), (p["images"][left], p["images"][right]), height_config())
    if cm is None:
        raise ValueError("트레이 거리를 잴 수 없습니다")
    cid = store.current_id()
    store.update_meta(cid, reference_cm=round(float(cm), 1), reference_set=datetime.now().isoformat(timespec="seconds"),
                      reference_source="트레이 거리 측정")
    return cid, round(float(cm), 1)


def _default_run_a(store, **kw) -> dict:
    from crop_monitor.studio.calib_a import run_a
    return run_a(store, **kw)


@dataclass
class Ctx:
    """서버가 읽고 쓰는 곳. 기본값 = 실제 설정."""
    growth: Path = field(default_factory=lambda: resolve(GROWTH_CONFIG))
    crops: Path = field(default_factory=ce.crops_yaml_path)
    store: Callable[[], Any] = _default_store
    run_a: Callable[..., dict] = _default_run_a
    reference: Callable[[Any], tuple] = _default_reference
    uploads: Path = field(default_factory=lambda: PROJECT_ROOT / "out" / "uploads")


def growth_cfg(ctx: Ctx | None = None) -> dict:
    return load_config(str((ctx or Ctx()).growth))


def _md5(p: Path) -> str | None:
    return hashlib.md5(p.read_bytes()).hexdigest()[:12] if p.exists() else None


def versions(ctx: Ctx, cfg: dict | None = None) -> dict:
    """{plants: growth.yaml, holes:CL: holes_CL.yaml, ..., height: crops.yaml} 내용 해시."""
    cfg = cfg or growth_cfg(ctx)
    out = {"plants": _md5(ctx.growth), "height": _md5(ctx.crops)}
    for cam, p in holes_paths(cfg).items():
        out[f"holes:{cam}" if cam else "holes"] = _md5(p)
    return out


class Conflict(Exception):
    """화면이 읽은 뒤 파일이 바뀜."""


def _check(ctx: Ctx, key: str, base: str | None, cfg: dict | None = None):
    if base is None:
        return
    now = versions(ctx, cfg)
    k = key if key in now else "holes"          # 한 파일(holes.yaml) 설정이면
    if now.get(k) != base:
        name = {"plants": f"식물 위치 표({ctx.growth.name})", "height": f"높이 설정({ctx.crops.name})"}.get(
            key, f"{key.split(':')[-1]} 구멍 위치 파일")
        raise Conflict(f"{name}이 화면을 연 뒤 다른 곳에서 바뀌었습니다. '다시 읽기' 를 누른 뒤 다시 고쳐 저장하세요")


def summary(ctx: Ctx | None = None) -> dict:
    """화면 처음에 필요한 설정 요약 (+ 파일 버전)."""
    ctx = ctx or Ctx()
    cfg = growth_cfg(ctx)
    rows, cols = cfg["layout"]["rows"], cfg["layout"]["cols"]
    pres = cfg.get("presence", {})
    return dict(rows=rows, cols=cols, cells=ce.cells(rows, cols), cameras=sorted(cfg["holes"]),
                radius_ratio=cfg.get("radius_ratio", 0.25), empty_ratio=pres.get("empty_ratio", 0.275),
                presence_method=pres.get("method"), holes_mode=(cfg.get("holes_auto") or {}).get("mode"),
                plants=ce.plants_dict(cfg["layout"]["plants"], rows, cols),
                height_enabled=ce.read_height_enabled(ctx.crops), versions=versions(ctx, cfg))


# ── 사진 ─────────────────────────────────────────────────────
@lru_cache(maxsize=16)
def _read(path: str, mtime: float):
    return read_image(path)


def _load(p: Path):
    return _read(str(p), p.stat().st_mtime)


def _run_status(run_dir: Path) -> str | None:
    f = run_dir / "crop_data.json"
    if not f.exists():
        return None
    try:
        return STATUS_KO.get(json.loads(f.read_text(encoding="utf-8")).get("status"))
    except (OSError, ValueError):
        return None


class Photos:
    """사진 출처 모음. 카메라 서버 사진은 받은 뒤 메모리에 둠 (서버를 다시 켜면 사라짐)."""

    def __init__(self, root: Path = PROJECT_ROOT):
        self.root = root
        self._api: dict[str, dict] = {}
        self._lock = threading.Lock()

    def _files(self) -> dict[str, dict]:
        out = {}
        for p in sorted((self.root / "out" / "run").glob("*/input_CL.jpg"), reverse=True):
            if p.with_name("input_CR.jpg").exists():
                out[f"run:{p.parent.name}"] = dict(label=f"실행 결과 {p.parent.name}", kind="run",
                                                   paths={"CL": p, "CR": p.with_name("input_CR.jpg")},
                                                   status=_run_status(p.parent))
        s = self.root / "data" / "samples"
        for pid, label, pat in _SAMPLES:
            if (s / pat.format("CL")).exists() and (s / pat.format("CR")).exists():
                out[pid] = dict(label=label, kind="sample", paths={c: s / pat.format(c) for c in ("CL", "CR")},
                                status=None)
        return out

    def list(self) -> list[dict]:
        items = [dict(id=pid, label=v["label"], kind=v["kind"], status=v["status"], taken_at=v.get("taken_at"))
                 for pid, v in self._api.items()]
        items += [dict(id=pid, label=v["label"], kind=v["kind"], status=v["status"], taken_at=None)
                  for pid, v in self._files().items()]
        return items

    def images(self, pid: str) -> dict:
        """{카메라: BGR}. 없는 id 는 KeyError."""
        if pid in self._api:
            return self._api[pid]["images"]
        f = self._files().get(pid)
        if f is None:
            raise KeyError(pid)
        return {cam: _load(p) for cam, p in f["paths"].items()}

    def info(self, pid: str) -> dict:
        imgs = self.images(pid)
        meta = self._api.get(pid) or self._files().get(pid) or {}
        return dict(id=pid, label=meta.get("label"), status=meta.get("status"), taken_at=meta.get("taken_at"),
                    cams={c: dict(w=int(im.shape[1]), h=int(im.shape[0])) for c, im in imgs.items()})

    def fetch_latest(self, fetch=None) -> dict:
        """카메라 서버의 가장 최근 동시 촬영 쌍을 받아 둠. fetch 는 시험용 대체 함수."""
        if fetch is None:
            from crop_monitor.camera_api import latest_pairs as fetch
        p = fetch(1)[0]
        pid = f"api:{p['pair_id']}"
        with self._lock:
            self._api[pid] = dict(label=f"카메라 서버 {str(p['taken_at'])[:16].replace('T', ' ')}", kind="api", status=None,
                                  taken_at=p["taken_at"], images=p["images"])
        return self.info(pid)


def jpeg(img, width: int | None = None, quality: int = 85) -> bytes:
    if width and width < img.shape[1]:
        img = cv2.resize(img, (width, int(img.shape[0] * width / img.shape[1])), interpolation=cv2.INTER_AREA)
    return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])[1].tobytes()


# ── 구멍 · 격자 · 점수 ─────────────────────────────────────────
def grid_json(g: ce.Grid) -> dict:
    return dict(cx=g.cx, cy=g.cy, px=g.px, py=g.py, theta=g.theta, offsets=dict(g.offsets or {}))


def grid_obj(d: dict) -> ce.Grid:
    return ce.Grid(float(d["cx"]), float(d["cy"]), float(d["px"]), float(d["py"]), float(d.get("theta", 0.0)),
                   {k: [float(v[0]), float(v[1])] for k, v in (d.get("offsets") or {}).items()})


def saved_grids(images: dict, cfg: dict | None = None) -> dict:
    """저장된 구멍 위치 → 카메라별 {holes (정규화), grid (그 사진 크기 기준 px)}."""
    cfg = cfg or growth_cfg()
    rows, cols = cfg["layout"]["rows"], cfg["layout"]["cols"]
    out = {}
    for cam, img in images.items():
        if cam in cfg["holes"]:
            holes = cfg["holes"][cam]
            out[cam] = dict(holes=holes, grid=grid_json(ce.grid_from_holes(holes, rows, cols, img.shape[1::-1])))
    return out


def layout(images: dict, grids: dict, plants: dict | None = None, cfg: dict | None = None) -> dict:
    """격자(카메라별) → 구멍 위치 · 원(원본 px) · 사진 판단 점수 · 칸별 평균 점수 · 표와 다른 칸."""
    cfg = cfg or growth_cfg()
    rows, cols = cfg["layout"]["rows"], cfg["layout"]["cols"]
    rr = cfg.get("radius_ratio", 0.25)
    pres = cfg.get("presence", {})
    empty = pres.get("empty_ratio", 0.275)
    cams = {}
    for cam, gd in grids.items():
        img = images[cam]
        holes = ce.holes_from_grid(grid_obj(gd), rows, cols, img.shape[1::-1])
        hs = camera_holes(holes, img.shape, rr)
        sc = ce.presence_scores(img, holes, pres, rr)
        cams[cam] = dict(holes=holes, scores={k: round(float(v), 4) for k, v in sc.items()},
                         circles=[dict(id=cid, x=float(h.center[0]), y=float(h.center[1]), r=float(h.radius),
                                       pr=float(PITCH_RATIO * h.spacing)) for cid, h in hs.items()])
    avg = {}
    for cid in ce.cells(rows, cols):
        v = [cams[c]["scores"][cid] for c in cams if cid in cams[c]["scores"]]
        if v:
            avg[cid] = round(float(np.mean(v)), 4)
    photo_plant = {cid: s < empty for cid, s in avg.items()}
    out = dict(cams=cams, avg=avg, photo_plant=photo_plant, empty_ratio=empty)
    if plants is not None:
        out["mismatch"] = [cid for cid, p in photo_plant.items() if p != bool(plants.get(cid))]
    return out


# ── 높이 보정 ─────────────────────────────────────────────────
def calib_history(store) -> dict:
    """지금 보정 · 이력 (새로운 순)."""
    cur = store.current_id()
    keys = ("id", "source", "baseline_mm", "rect_dy_median_px", "reference_cm", "note", "created")
    hist = [{k: m.get(k) for k in keys} | {"current": m["id"] == cur} for m in reversed(store.list())]
    return dict(current=cur, meta=store.meta() or {}, history=hist)


# ── 저장 (모두 .bak 백업 · 주석 보존 · 바꿔치기 쓰기는 studio.core 가 함) ──────────
_WRITE = threading.Lock()                # 이 서버 안에서 저장이 겹치지 않게


def save_holes(ctx: Ctx, images: dict, cam: str, grid: dict, base: str | None = None, note: str = "") -> dict:
    """격자 → 그 사진 크기 기준 구멍 위치 → 카메라 파일 저장. 저장된 값과 1px 미만 차이면 쓰지 않음."""
    with _WRITE:
        cfg = growth_cfg(ctx)
        if cam not in images or cam not in cfg["holes"]:
            raise KeyError(cam)
        _check(ctx, f"holes:{cam}", base, cfg)
        rows, cols = cfg["layout"]["rows"], cfg["layout"]["cols"]
        img = images[cam]
        W, H = img.shape[1::-1]
        new = ce.holes_from_grid(grid_obj(grid), rows, cols, (W, H))
        old = cfg["holes"][cam]
        d = [float(np.hypot((new[k][0] - old[k][0]) * W, (new[k][1] - old[k][1]) * H)) for k in new if k in old]
        moved = dict(mean_px=round(float(np.mean(d)), 1) if d else 0.0, max_px=round(max(d), 1) if d else 0.0)
        if d and max(d) < 1 and set(new) == set(old):
            return dict(changed=False, moved=moved, versions=versions(ctx, cfg))
        path, bak = ce.write_holes(cfg, cam, new, note=note)
        return dict(changed=True, moved=moved, file=path.name, backup=bak.name if bak else None, holes=new,
                    versions=versions(ctx))


def save_plants(ctx: Ctx, plants: dict, base: str | None = None) -> dict:
    with _WRITE:
        cfg = growth_cfg(ctx)
        _check(ctx, "plants", base, cfg)
        rows, cols = cfg["layout"]["rows"], cfg["layout"]["cols"]
        old = ce.plants_dict(cfg["layout"]["plants"], rows, cols)
        unknown = set(plants) - set(old)
        if unknown:
            raise KeyError(f"없는 칸: {sorted(unknown)}")
        full = {cid: bool(plants.get(cid, old[cid])) for cid in old}
        changed = [cid for cid in old if full[cid] != old[cid]]
        bak = ce.write_plants(ctx.growth, full, rows, cols) if changed else None
        return dict(changed=changed, backup=bak.name if bak else None, plants=full, versions=versions(ctx))


def save_height(ctx: Ctx, enabled: bool, base: str | None = None) -> dict:
    with _WRITE:
        _check(ctx, "height", base)
        bak = ce.write_height_enabled(ctx.crops, bool(enabled))
        return dict(changed=bak is not None, enabled=ce.read_height_enabled(ctx.crops),
                    backup=bak.name if bak else None, versions=versions(ctx))


# ── 오래 걸리는 작업 ──────────────────────────────────────────
def jsonable(x):
    """numpy 값 · 튜플 · Path 를 JSON 으로 보낼 수 있게."""
    if isinstance(x, dict):
        return {str(k): jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [jsonable(v) for v in x]
    if isinstance(x, np.generic):
        return x.item()
    if isinstance(x, np.ndarray):
        return x.tolist()
    if isinstance(x, Path):
        return str(x)
    return x


class Busy(Exception):
    """같은 종류 작업이 이미 실행 중."""


class Jobs:
    """작업 = {id, kind, status: running|done|error, message, result, error, started, finished}.
    종류(kind)마다 한 번에 하나. 기록은 최근 50개만 메모리에."""

    def __init__(self, keep: int = 50):
        self._jobs: dict[str, dict] = {}
        self._lock = threading.Lock()
        self.keep = keep

    def start(self, kind: str, fn: Callable[[dict], Any], message: str = "") -> dict:
        with self._lock:
            if any(j["kind"] == kind and j["status"] == "running" for j in self._jobs.values()):
                raise Busy(f"{kind} 작업이 이미 실행 중입니다")
            job = dict(id=uuid.uuid4().hex[:12], kind=kind, status="running", message=message, result=None,
                       error=None, started=time.time(), finished=None)
            self._jobs[job["id"]] = job
            for old in sorted(self._jobs.values(), key=lambda j: j["started"])[:-self.keep]:
                if old["status"] != "running":
                    self._jobs.pop(old["id"], None)

        def work():
            try:
                job["result"] = jsonable(fn(job))
                job["status"] = "done"
            except Exception as e:  # 이유를 화면에
                job["error"] = f"{type(e).__name__}: {e}"
                job["status"] = "error"
            job["finished"] = time.time()

        threading.Thread(target=work, name=f"job-{kind}", daemon=True).start()
        return self.view(job)

    def get(self, jid: str) -> dict:
        return self._jobs[jid]

    @staticmethod
    def view(job: dict) -> dict:
        end = job["finished"] or time.time()
        return {k: job[k] for k in ("id", "kind", "status", "message", "result", "error")} | {
            "elapsed": round(end - job["started"], 1)}

    def wait(self, jid: str, timeout: float = 60) -> dict:
        """시험용: 끝날 때까지 기다림."""
        t = time.time()
        while self._jobs[jid]["status"] == "running" and time.time() - t < timeout:
            time.sleep(0.05)
        return self.view(self._jobs[jid])


def autofit(ctx: Ctx, images: dict, cam: str) -> dict:
    """밝기로 격자 찾기 (요금 없음). 저장하지 않고 격자만 돌려줌."""
    from crop_monitor.modules.rose_growth.rose_pipeline.hole_finder import HoleFinder
    cfg = growth_cfg(ctx)
    rows, cols = cfg["layout"]["rows"], cfg["layout"]["cols"]
    fit = HoleFinder(rows=rows, cols=cols, **(cfg.get("holes_auto") or {})).find(images[cam], prior=cfg["holes"].get(cam))
    return dict(cam=cam, grid=grid_json(ce.Grid(*fit.params)), ok=bool(fit.ok), score=round(float(fit.score), 3),
                reason=fit.reason)


def vlm_refine(ctx: Ctx, images: dict, cam: str, grid: dict, job: dict | None = None, client=None) -> dict:
    """Claude 로 격자 다듬기 (카메라마다 요청 3번, 요금). client 는 시험용 대체."""
    from crop_monitor.modules.rose_growth.rose_pipeline.hole_vlm import VlmHoleRefiner
    cfg = growth_cfg(ctx)
    rows, cols = cfg["layout"]["rows"], cfg["layout"]["cols"]
    if client is None:
        import anthropic

        from crop_monitor.keys import read_key
        key = read_key()
        if key is None:
            raise RuntimeError("Claude API 키가 없습니다 (secrets/ANTHROPIC_API_KEY)")
        client = anthropic.Anthropic(api_key=key)
    vc = dict(cfg.get("holes_vlm") or {})
    ref = VlmHoleRefiner(client, model=vc.get("model", "claude-opus-5-5"), effort=vc.get("effort", "medium"),
                         rows=rows, cols=cols, image_width=vc.get("image_width", 960), max_tokens=vc.get("max_tokens", 1500))
    if job is not None:
        job["message"] = f"{cam}: Claude 가 후보를 고르는 중 (3단계)"
    g = grid_obj(grid)
    r = ref.refine(images[cam], (g.cx, g.cy, g.px, g.py, g.theta))
    return dict(cam=cam, grid=grid_json(ce.Grid(*r.params)), picks=[s["pick"] for s in r.steps],
                hints=[s["answer"].get("offset_hint") for s in r.steps], usage=r.usage)


# ── 연습 모드: 설정 복사본에서 저장 (실제 설정은 그대로) ──────────────────
SANDBOX_ENV = "CROP_STUDIO_SANDBOX"


def make_sandbox(folder: str | Path, reset: bool = False) -> Ctx:
    """growth.yaml · 카메라별 구멍 파일 · crops.yaml · 높이 보정 저장소(지금 보정 + 이력)를 folder 에 복사
    (이미 있으면 그대로 씀)하고 그곳을 쓰는 Ctx. 높이 보정 A 계산 · 적용 · 되돌리기 · 거리 기준도 복사본에만."""
    import shutil

    from crop_monitor.calibration.store import CalibStore

    d = resolve(folder)
    if reset and d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True, exist_ok=True)
    growth, crops = d / "growth.yaml", d / "crops.yaml"
    real = Ctx()
    if not growth.exists():
        text = real.growth.read_text(encoding="utf-8")
        cfg = growth_cfg(real)
        hf = cfg["holes_file"]
        for cam, p in holes_paths(cfg).items():
            dst = d / p.name
            if p.exists():
                shutil.copy2(p, dst)
            rel = hf[cam] if cam is not None else hf
            text = text.replace(str(rel), dst.as_posix())
        growth.write_text(text, encoding="utf-8")
        shutil.copy2(real.crops, crops)
    st = d / "stereo"
    if not st.exists():
        rs = real.store()
        st.mkdir()
        if rs.current.exists():
            shutil.copy2(rs.current, st / rs.current.name)
            rep = rs.current.with_name(rs.current.stem + "_report.json")
            if rep.exists():
                shutil.copy2(rep, st / rep.name)
        if rs.dir.exists():
            shutil.copytree(rs.dir, st / "history")
    calib = next(st.glob("*.npz"), st / "stereo_calib.npz")
    return Ctx(growth=growth, crops=crops, store=lambda: CalibStore(calib, st / "history"), uploads=d / "uploads")
