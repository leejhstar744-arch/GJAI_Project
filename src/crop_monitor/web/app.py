"""보정 스튜디오 API 서버 (FastAPI).

화면(React, web/)은 /api/* 만 부른다. 계산 · 저장은 service.py (→ crop_monitor.studio.core · calib_a, calibration.checkerboard),
여기는 주소만 연결. web/dist 가 있으면(npm run build 결과) 같은 서버가 화면 파일도 내보낸다 → 서버 하나, 포트 하나.

실행:  uv run --extra web crop-studio            (http://localhost:8000, 화면 코드가 바뀌었으면 먼저 자동 빌드 — build.py)
연습:  uv run --extra web crop-studio --sandbox out/studio_sandbox   (설정 복사본에 저장, 실제 설정은 그대로)
개발:  uv run --extra web crop-studio --reload   +  web/ 에서 npm run dev (http://localhost:5173, /api 는 8000 으로 전달)

읽기 · 계산 (파일을 바꾸지 않음)
  GET  /api/health                       서버 상태
  GET  /api/studio                       설정 요약 (행 · 열 · 카메라 · 기준값 · 식물 표 · 높이 켜짐 · 파일 버전)
  GET  /api/photos                       사진 목록 (실행 결과 · 샘플 · 받아 둔 카메라 서버 사진)
  POST /api/photos/latest                카메라 서버 최신 동시 촬영 사진 받기
  GET  /api/photo/info?id=               사진 크기 · 종합 상태
  GET  /api/photo/image?id=&cam=&w=      사진 JPEG (w = 화면용 폭)
  GET  /api/holes?photo=                 저장된 구멍 위치 + 그 사진 기준 격자
  POST /api/layout                       격자 → 구멍 위치 · 원 · 사진 판단 점수
  GET  /api/height                       높이 모듈 켜짐 여부
  GET  /api/calib                        높이 보정 (지금 버전 · 이력)
저장 (.bak 백업, base = /api/studio 의 versions 값을 주면 그 사이 다른 곳에서 바뀌었을 때 409)
  PUT  /api/holes/{cam}                  구멍 위치 저장 (격자 → 카메라 파일)
  PUT  /api/plants                       식물 위치 표 저장 (growth.yaml layout.plants)
  PUT  /api/height                       높이 모듈 켜기 · 끄기 (crops.yaml height.enabled)
작업 (백그라운드, 종류마다 한 번에 하나 — GET /api/jobs/{id} 로 진행 확인)
  POST /api/jobs/autofit                 밝기로 격자 찾기 (요금 없음, 저장 안 함)
  POST /api/jobs/vlm                     Claude 로 격자 다듬기 (요금, confirm_cost 필요, 저장 안 함)
  POST /api/uploads                      체커보드 사진 ZIP 올리기 → upload id
  POST /api/jobs/calib-a                 높이 보정 A 계산 (이력에만 저장, 적용 안 함)
  GET  /api/jobs/{id}/rectified          A 결과 평행화 확인 그림
높이 보정
  POST /api/calib/apply                  A 결과 적용 (job id)
  POST /api/calib/rollback               이력의 버전으로 되돌리기
  POST /api/calib/reference              카메라 서버 최신 사진으로 거리 기준 기록
"""

from __future__ import annotations

import argparse
import os
import uuid
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from crop_monitor.registry import PROJECT_ROOT
from crop_monitor.studio import core as ce
from crop_monitor.web import build, service

DIST = PROJECT_ROOT / "web" / "dist"
MAX_ZIP = 1024 ** 3                          # ZIP 1GB 까지


class GridIn(BaseModel):
    cx: float
    cy: float
    px: float = Field(gt=0)
    py: float = Field(gt=0)
    theta: float = 0.0                        # 라디안
    offsets: dict[str, list[float]] = {}      # {칸: [dx, dy]} 원본 px


class LayoutIn(BaseModel):
    photo: str
    grids: dict[str, GridIn]                  # {카메라: 격자}
    plants: dict[str, bool] | None = None     # 주면 사진 판단과 다른 칸(mismatch)도 돌려줌


class HolesIn(BaseModel):
    photo: str
    grid: GridIn
    base: str | None = None


class PlantsIn(BaseModel):
    plants: dict[str, bool]
    base: str | None = None


class HeightIn(BaseModel):
    enabled: bool
    base: str | None = None


class AutofitIn(BaseModel):
    photo: str
    cam: str


class VlmIn(BaseModel):
    photo: str
    cam: str
    grid: GridIn
    confirm_cost: bool = False


class CalibAIn(BaseModel):
    src: Literal["api", "zip", "dir"]
    since: str | None = None                  # api: 이 시각 이후 동시 촬영 (예 2026-12-02T18:00)
    upload: str | None = None                 # zip: /api/uploads 가 돌려준 id
    folder: str | None = None                 # dir: 프로젝트 폴더 기준 (L_NN · R_NN)
    square: float = Field(24.2, gt=0)         # 칸 크기 mm
    board: str = Field("9x6", pattern=r"^\d+x\d+$")
    keep: bool = True                         # 렌즈 값 고정
    tape: float | None = Field(None, gt=0)    # 줄자 카메라 → 바닥 cm
    base: float | None = Field(None, gt=0)    # 카메라 간격 mm
    force: bool = False                       # 사진 값 그대로일 때 간격 10% 넘게 바뀌어도 저장


class ApplyIn(BaseModel):
    job: str


class RollbackIn(BaseModel):
    to: str


def create_app(photos: service.Photos | None = None, ctx: service.Ctx | None = None) -> FastAPI:
    app = FastAPI(title="보정 스튜디오 API", version="0.2.0")
    app.state.photos = photos or service.Photos()
    sandbox = os.environ.get(service.SANDBOX_ENV) if ctx is None else None
    app.state.ctx = ctx = ctx or (service.make_sandbox(sandbox) if sandbox else service.Ctx())
    app.state.sandbox = str(ctx.growth.parent) if sandbox else None
    app.state.jobs = jobs = service.Jobs()
    uploads: dict[str, Path] = {}

    def images(pid: str) -> dict:
        try:
            return app.state.photos.images(pid)
        except KeyError:
            raise HTTPException(404, f"사진 {pid} 이(가) 없습니다") from None

    def job_or_404(jid: str) -> dict:
        try:
            return jobs.get(jid)
        except KeyError:
            raise HTTPException(404, f"작업 {jid} 이(가) 없습니다 (서버를 다시 켜면 작업 기록은 사라짐)") from None

    def start(kind: str, fn, message: str) -> dict:
        try:
            return jobs.start(kind, fn, message)
        except service.Busy as e:
            raise HTTPException(409, str(e)) from None

    # ── 읽기 · 계산 ─────────────────────────────────────────
    @app.get("/api/health")
    def health():
        """서버가 살아 있는지 · 화면 파일이 빌드돼 있는지."""
        return {"ok": True, "app": "보정 스튜디오", "dist": DIST.exists(), "sandbox": app.state.sandbox}

    @app.get("/api/studio")
    def studio_summary():
        return service.summary(ctx)

    @app.get("/api/photos")
    def photos_list():
        return app.state.photos.list()

    @app.post("/api/photos/latest")
    def photos_latest():
        try:
            return app.state.photos.fetch_latest()
        except Exception as e:  # 토큰 · 네트워크 문제는 이유를 화면에
            raise HTTPException(502, f"카메라 서버 사진을 받지 못했습니다: {type(e).__name__}: {e}") from None

    @app.get("/api/photo/info")
    def photo_info(id: str):
        images(id)
        return app.state.photos.info(id)

    @app.get("/api/photo/image")
    def photo_image(id: str, cam: str, w: int | None = Query(None, ge=64, le=4096)):
        imgs = images(id)
        if cam not in imgs:
            raise HTTPException(404, f"사진 {id} 에 카메라 {cam} 이(가) 없습니다")
        return Response(service.jpeg(imgs[cam], w), media_type="image/jpeg",
                        headers={"Cache-Control": "no-store" if id.startswith("api:") else "max-age=60"})

    @app.get("/api/holes")
    def holes(photo: str):
        return service.saved_grids(images(photo), service.growth_cfg(ctx))

    @app.post("/api/layout")
    def layout(body: LayoutIn):
        imgs = images(body.photo)
        bad = [c for c in body.grids if c not in imgs]
        if bad:
            raise HTTPException(404, f"사진에 없는 카메라: {bad}")
        return service.layout(imgs, {c: g.model_dump() for c, g in body.grids.items()}, body.plants,
                             service.growth_cfg(ctx))

    @app.get("/api/height")
    def height():
        return {"enabled": ce.read_height_enabled(ctx.crops)}

    @app.get("/api/calib")
    def calib():
        return service.calib_history(ctx.store())

    # ── 저장 ───────────────────────────────────────────────
    def saving(fn, *a, **kw):
        try:
            return fn(*a, **kw)
        except service.Conflict as e:
            raise HTTPException(409, str(e)) from None
        except KeyError as e:
            raise HTTPException(404, f"없는 카메라 · 칸: {e}") from None
        except ValueError as e:
            raise HTTPException(400, str(e)) from None

    @app.put("/api/holes/{cam}")
    def put_holes(cam: str, body: HolesIn):
        imgs = images(body.photo)
        label = (app.state.photos.info(body.photo).get("label") or body.photo)
        return saving(service.save_holes, ctx, imgs, cam, body.grid.model_dump(), body.base, note=f"사진 {label}")

    @app.put("/api/plants")
    def put_plants(body: PlantsIn):
        return saving(service.save_plants, ctx, body.plants, body.base)

    @app.put("/api/height")
    def put_height(body: HeightIn):
        return saving(service.save_height, ctx, body.enabled, body.base)

    # ── 작업 ───────────────────────────────────────────────
    @app.get("/api/jobs/{jid}")
    def job(jid: str):
        return jobs.view(job_or_404(jid))

    @app.post("/api/jobs/autofit")
    def job_autofit(body: AutofitIn):
        imgs = images(body.photo)
        if body.cam not in imgs:
            raise HTTPException(404, f"사진에 카메라 {body.cam} 이(가) 없습니다")
        return start(f"autofit:{body.cam}", lambda j: service.autofit(ctx, imgs, body.cam), f"{body.cam} 밝기로 찾는 중")

    @app.post("/api/jobs/vlm")
    def job_vlm(body: VlmIn):
        if not body.confirm_cost:
            raise HTTPException(400, "요금이 드는 작업입니다 (카메라마다 Claude 요청 3번). confirm_cost 를 true 로")
        imgs = images(body.photo)
        if body.cam not in imgs:
            raise HTTPException(404, f"사진에 카메라 {body.cam} 이(가) 없습니다")
        from crop_monitor.keys import read_key
        if read_key() is None:
            raise HTTPException(400, "Claude API 키가 없습니다 (secrets/ANTHROPIC_API_KEY)")
        g = body.grid.model_dump()
        return start("vlm", lambda j: service.vlm_refine(ctx, imgs, body.cam, g, j), f"{body.cam} Claude 다듬기 시작")

    @app.post("/api/uploads")
    async def upload(file: UploadFile = File(...)):
        ctx.uploads.mkdir(parents=True, exist_ok=True)
        uid = uuid.uuid4().hex[:12]
        dst = ctx.uploads / f"{uid}.zip"
        size = 0
        with open(dst, "wb") as f:
            while chunk := await file.read(1 << 20):
                size += len(chunk)
                if size > MAX_ZIP:
                    f.close()
                    dst.unlink(missing_ok=True)
                    raise HTTPException(413, "ZIP 이 1GB 를 넘습니다")
                f.write(chunk)
        uploads[uid] = dst
        return {"id": uid, "name": file.filename, "bytes": size}

    @app.post("/api/jobs/calib-a")
    def job_calib_a(body: CalibAIn):
        from crop_monitor.studio import calib_a
        kw = dict(square=body.square, board=body.board, keep=body.keep, tape=body.tape,
                  base=None if body.tape else body.base, force=bool(body.force and not body.tape and not body.base))
        if body.src == "api":
            if not body.since:
                raise HTTPException(400, "촬영 시작 시각(since)을 정하세요")
            kw.update(src=calib_a.SRC_API, since=body.since)
        elif body.src == "zip":
            if body.upload not in uploads:
                raise HTTPException(400, "체커보드 사진 ZIP 을 먼저 올리세요 (/api/uploads)")
            zp = uploads.pop(body.upload)
            kw.update(src=calib_a.SRC_ZIP, zip_bytes=zp.read_bytes())
            zp.unlink(missing_ok=True)                    # 내용은 넘겼으니 지움 (run_a 가 작업 폴더에 다시 씀)
        else:
            if not body.folder:
                raise HTTPException(400, "사진 폴더를 정하세요")
            p = (PROJECT_ROOT / body.folder).resolve()
            if PROJECT_ROOT.resolve() not in p.parents or not p.is_dir():
                raise HTTPException(400, f"프로젝트 안의 폴더가 아닙니다: {body.folder}")
            kw.update(src=calib_a.SRC_DIR, folder=str(p))

        def work(j):
            store = ctx.store()
            r = ctx.run_a(store, **kw)
            j["message"] = "A 계산 끝" if r.get("ok") else "A 실패"
            return r

        return start("calib-a", work, "A 계산 중 — 사진 받기 · 보드 찾기 · 보정 계산 (1~몇 분)")

    @app.get("/api/jobs/{jid}/rectified")
    def job_rectified(jid: str):
        j = job_or_404(jid)
        wd = (j.get("result") or {}).get("wd")
        f = Path(wd) / "stereo_calib_rectified.jpg" if wd else None
        if not f or not f.exists():
            raise HTTPException(404, "평행화 확인 그림이 없습니다")
        return FileResponse(f, media_type="image/jpeg")

    # ── 높이 보정 적용 · 되돌리기 · 거리 기준 ───────────────────
    @app.post("/api/calib/apply")
    def calib_apply(body: ApplyIn):
        from crop_monitor.calibration import checkerboard as cb
        j = job_or_404(body.job)
        r = j.get("result") or {}
        if j["kind"] != "calib-a" or j["status"] != "done" or not r.get("ok") or not r.get("id"):
            raise HTTPException(400, "성공한 A 결과만 적용할 수 있습니다")
        if r.get("applied"):
            raise HTTPException(409, f"이미 적용했습니다 ({r['id']})")
        store = ctx.store()
        cb.apply(store, r["id"], r.get("report"))
        r["applied"] = True
        return {"applied": r["id"]} | service.calib_history(store)

    @app.post("/api/calib/rollback")
    def calib_rollback(body: RollbackIn):
        store = ctx.store()
        if body.to not in {m["id"] for m in store.list()}:
            raise HTTPException(404, f"이력에 {body.to} 이(가) 없습니다")
        store.rollback(body.to)
        return {"current": body.to} | service.calib_history(store)

    @app.post("/api/calib/reference")
    def calib_reference():
        try:
            cid, cm = ctx.reference(ctx.store())
        except Exception as e:
            raise HTTPException(502, f"거리 기준 기록 실패: {type(e).__name__}: {e}") from None
        return {"id": cid, "reference_cm": cm}

    # ── 빌드된 화면 ─────────────────────────────────────────
    if DIST.exists():                                     # 개발 중에는 Vite 가 대신 함
        app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            if path.startswith("api/"):
                raise HTTPException(404, "없는 API")
            f = (DIST / path).resolve()
            if path and f.is_file() and DIST.resolve() in f.parents:
                return FileResponse(f)
            return FileResponse(DIST / "index.html")
    else:                                                 # 화면을 아직 빌드하지 않음 → 첫 화면에 방법 안내
        @app.get("/", include_in_schema=False)
        def no_dist():
            return HTMLResponse(_NO_DIST, status_code=503)

    return app


_NO_DIST = """<!doctype html><meta charset="utf-8"><title>보정 스튜디오</title>
<body style="font-family:sans-serif;max-width:40em;margin:3em auto;line-height:1.6">
<h2>화면 파일이 아직 없습니다</h2>
<p>서버(API)는 켜져 있지만 화면(web/dist)을 빌드하지 않았습니다.</p>
<ol><li>Node.js LTS 설치 (<a href="https://nodejs.org">nodejs.org</a>)</li>
<li>서버를 끄고 <code>uv run --extra web crop-studio</code> 를 다시 실행 (화면을 자동으로 빌드합니다)</li></ol>
</body>"""


def main() -> None:
    import uvicorn

    ap = argparse.ArgumentParser(description="보정 스튜디오 서버")
    ap.add_argument("--host", default="127.0.0.1", help="다른 컴퓨터에서 접속하게 하려면 0.0.0.0")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--reload", action="store_true", help="src 코드를 고치면 서버 자동 재시작 (개발용)")
    ap.add_argument("--sandbox", metavar="DIR", help="연습 모드: 설정 복사본(DIR)에 저장, 실제 설정은 그대로. 예 out/studio_sandbox")
    ap.add_argument("--sandbox-reset", action="store_true", help="연습 모드 복사본을 지우고 실제 설정에서 다시 복사")
    ap.add_argument("--build", choices=[build.AUTO, build.ALWAYS, build.NEVER], default=build.AUTO,
                    help="화면 빌드: auto = 화면 코드가 바뀌었을 때만 (기본), always = 항상, never = 하지 않음")
    ap.add_argument("--open", action="store_true", help="서버가 켜지면 브라우저로 화면 열기")
    a = ap.parse_args()
    b = build.ensure_built(a.build)
    print(("" if b.ok else "주의: ") + b.message, flush=True)
    if a.sandbox:
        service.make_sandbox(a.sandbox, reset=a.sandbox_reset)
        os.environ[service.SANDBOX_ENV] = a.sandbox
        print(f"연습 모드: {service.resolve(a.sandbox)} 의 설정 복사본에 저장합니다 (실제 설정은 그대로)")
    # factory=True: 서버가 켜질 때 create_app() 을 새로 불러 위 환경 변수(연습 모드)를 읽게 함.
    # (모듈의 app 은 이 파일을 import 할 때 이미 실제 설정으로 만들어져 있어 그대로 쓰면 연습 모드가 무시됨)
    url = f"http://{'localhost' if a.host in ('127.0.0.1', '0.0.0.0') else a.host}:{a.port}"
    print(f"보정 스튜디오: {url}  (끄기: Ctrl+C)", flush=True)
    if a.open:
        import threading
        import webbrowser
        threading.Timer(1.5, webbrowser.open, [url]).start()
    uvicorn.run("crop_monitor.web.app:create_app", factory=True, host=a.host, port=a.port, reload=a.reload,
                reload_dirs=[str(PROJECT_ROOT / "src")] if a.reload else None)


if __name__ == "__main__":
    main()
