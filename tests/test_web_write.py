"""보정 스튜디오 API 2단계 — 저장 · 작업 · 높이 보정 적용. 모두 복사본 설정(tmp)에서, 실제 설정은 그대로인지 확인."""

import hashlib
import io
import shutil
import threading
import zipfile

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from crop_monitor.calibration import geometry as geo  # noqa: E402
from crop_monitor.calibration.store import CalibStore  # noqa: E402
from crop_monitor.modules.rose_growth.rose_pipeline.config import load_yaml  # noqa: E402
from crop_monitor.registry import PROJECT_ROOT  # noqa: E402
from crop_monitor.studio import core as ce  # noqa: E402
from crop_monitor.web import service  # noqa: E402
from crop_monitor.web.app import create_app  # noqa: E402

REAL = ["config/rose/growth.yaml", "config/rose/holes_CL.yaml", "config/rose/holes_CR.yaml", "config/crops.yaml",
        "config/stereo/stereo_calib.npz", "config/stereo/history/current.json"]


def _digest():
    return {p: hashlib.md5((PROJECT_ROOT / p).read_bytes()).hexdigest() for p in REAL}


@pytest.fixture(scope="module", autouse=True)
def real_config_untouched():
    before = _digest()
    yield
    assert _digest() == before, "시험이 실제 설정 파일을 바꿨습니다"


@pytest.fixture
def env(tmp_path):
    """복사본 설정 + 가짜 A 계산 · 거리 기준. 반환: (client, ctx, store, calls)."""
    cfgdir = tmp_path / "config"
    cfgdir.mkdir()
    text = (PROJECT_ROOT / "config/rose/growth.yaml").read_text(encoding="utf-8")
    for cam in ("CL", "CR"):
        shutil.copy(PROJECT_ROOT / f"config/rose/holes_{cam}.yaml", cfgdir / f"holes_{cam}.yaml")
        text = text.replace(f"config/rose/holes_{cam}.yaml", (cfgdir / f"holes_{cam}.yaml").as_posix())
    (cfgdir / "growth.yaml").write_text(text, encoding="utf-8")
    shutil.copy(PROJECT_ROOT / "config/crops.yaml", cfgdir / "crops.yaml")
    cur = tmp_path / "stereo" / "stereo_calib.npz"
    cur.parent.mkdir()
    shutil.copy2(PROJECT_ROOT / "config/stereo/stereo_calib.npz", cur)
    store = CalibStore(cur, cur.parent / "history")
    store.ensure_initial()
    calls = []

    def fake_run_a(st, **kw):
        calls.append(kw)
        cid = st.save(geo.load(st.current), dict(source="A", note="시험", baseline_mm=36.13), activate=False)
        return dict(ok=True, reason="", report={"baseline_mm": 36.13, "rect_dy_median_px": 0.07}, id=cid, info={},
                    pairing="", log="", wd=str(tmp_path), dist=[("L_00", 58.0)], tape=kw.get("tape"), applied=False)

    def fake_reference(st):
        st.update_meta(st.current_id(), reference_cm=57.9)
        return st.current_id(), 57.9

    ctx = service.Ctx(growth=cfgdir / "growth.yaml", crops=cfgdir / "crops.yaml", store=lambda: store,
                     run_a=fake_run_a, reference=fake_reference, uploads=tmp_path / "uploads")
    with TestClient(create_app(ctx=ctx)) as c:
        yield c, ctx, store, calls


def test_save_plants_with_version_check(env):
    c, ctx, _, _ = env
    s = c.get("/api/studio").json()
    before = ctx.growth.read_text(encoding="utf-8").splitlines()
    p = dict(s["plants"])
    p["R2C2"] = not p["R2C2"]
    r = c.put("/api/plants", json={"plants": p, "base": s["versions"]["plants"]}).json()
    assert r["changed"] == ["R2C2"] and r["backup"]
    after = ctx.growth.read_text(encoding="utf-8").splitlines()
    assert len(before) == len(after) and sum(a != b for a, b in zip(before, after)) == 1   # 표 한 줄만
    assert c.get("/api/studio").json()["plants"]["R2C2"] is p["R2C2"]
    # 예전 버전으로 저장하려 하면 거절 (다른 창에서 바뀐 경우)
    assert c.put("/api/plants", json={"plants": s["plants"], "base": s["versions"]["plants"]}).status_code == 409
    assert c.put("/api/plants", json={"plants": p}).json()["changed"] == []                 # 같은 값이면 쓰지 않음
    assert c.put("/api/plants", json={"plants": {"R9C9": True}}).status_code == 404


def test_save_holes_one_camera(env):
    c, ctx, _, _ = env
    s = c.get("/api/studio").json()
    saved = c.get("/api/holes", params={"photo": "sample:2"}).json()
    cr_before = (ctx.growth.parent / "holes_CR.yaml").read_bytes()
    g = dict(saved["CL"]["grid"])
    assert c.put("/api/holes/CL", json={"photo": "sample:2", "grid": g}).json()["changed"] is False
    off = dict(g["offsets"])
    o = off.get("R1C1", [0.0, 0.0])
    off["R1C1"] = [o[0] + 15.0, o[1]]
    r = c.put("/api/holes/CL", json={"photo": "sample:2", "grid": g | {"offsets": off},
                                      "base": s["versions"]["holes:CL"]}).json()
    assert r["changed"] and r["file"] == "holes_CL.yaml" and r["backup"] and 14 < r["moved"]["max_px"] < 16
    new = load_yaml(ctx.growth.parent / "holes_CL.yaml")
    old = saved["CL"]["holes"]
    W = service.Photos().images("sample:2")["CL"].shape[1]
    assert abs((new["R1C1"][0] - old["R1C1"][0]) * W - 15) < 1
    assert (ctx.growth.parent / "holes_CR.yaml").read_bytes() == cr_before                 # 다른 카메라는 그대로
    assert "보정 스튜디오" in (ctx.growth.parent / "holes_CL.yaml").read_text(encoding="utf-8")
    assert c.put("/api/holes/CL", json={"photo": "sample:2", "grid": g,
                                         "base": s["versions"]["holes:CL"]}).status_code == 409
    assert c.put("/api/holes/ZZ", json={"photo": "sample:2", "grid": g}).status_code == 404


def test_save_height(env):
    c, ctx, _, _ = env
    s = c.get("/api/studio").json()
    now = s["height_enabled"]
    r = c.put("/api/height", json={"enabled": not now, "base": s["versions"]["height"]}).json()
    assert r["changed"] and r["enabled"] is (not now) and ce.read_height_enabled(ctx.crops) is (not now)
    assert c.put("/api/height", json={"enabled": now, "base": s["versions"]["height"]}).status_code == 409


def test_autofit_job_does_not_save(env):
    c, ctx, _, _ = env
    before = (ctx.growth.parent / "holes_CL.yaml").read_bytes()
    j = c.post("/api/jobs/autofit", json={"photo": "sample:2", "cam": "CL"}).json()
    assert j["status"] == "running"
    j = c.app.state.jobs.wait(j["id"])
    assert j["status"] == "done", j["error"]
    assert {"cx", "cy", "px", "py", "theta"} <= set(j["result"]["grid"]) and isinstance(j["result"]["ok"], bool)
    assert c.get(f"/api/jobs/{j['id']}").json()["status"] == "done"
    assert (ctx.growth.parent / "holes_CL.yaml").read_bytes() == before


def test_vlm_needs_cost_confirm(env):
    c, _, _, _ = env
    g = c.get("/api/holes", params={"photo": "sample:2"}).json()["CL"]["grid"]
    assert c.post("/api/jobs/vlm", json={"photo": "sample:2", "cam": "CL", "grid": g}).status_code == 400


def test_jobs_one_per_kind():
    jobs = service.Jobs()
    gate = threading.Event()
    j = jobs.start("x", lambda _: gate.wait(5) or 1)
    with pytest.raises(service.Busy):
        jobs.start("x", lambda _: 1)
    jobs.start("y", lambda _: 2)                                         # 다른 종류는 같이 됨
    gate.set()
    assert jobs.wait(j["id"])["result"] == 1
    bad = jobs.wait(jobs.start("x", lambda _: 1 / 0)["id"])
    assert bad["status"] == "error" and "ZeroDivisionError" in bad["error"]


def test_calib_a_apply_rollback_reference(env):
    c, _, store, calls = env
    first = store.current_id()
    assert c.post("/api/jobs/calib-a", json={"src": "dir", "folder": "../"}).status_code == 400   # 프로젝트 밖
    assert c.post("/api/jobs/calib-a", json={"src": "api"}).status_code == 400                    # 시각 없음
    j = c.post("/api/jobs/calib-a", json={"src": "dir", "folder": "tests", "tape": 58}).json()
    j = c.app.state.jobs.wait(j["id"])
    assert j["status"] == "done" and j["result"]["ok"] and j["result"]["dist"] == [["L_00", 58.0]]
    assert calls[-1]["tape"] == 58 and calls[-1]["folder"].endswith("tests")
    new = j["result"]["id"]
    assert store.current_id() == first                                  # 계산만, 적용 전
    r = c.post("/api/calib/apply", json={"job": j["id"]}).json()
    assert r["applied"] == new and store.current_id() == new and r["current"] == new
    assert c.post("/api/calib/apply", json={"job": j["id"]}).status_code == 409
    assert c.post("/api/calib/reference").json() == {"id": new, "reference_cm": 57.9}
    assert c.post("/api/calib/rollback", json={"to": first}).json()["current"] == first
    assert store.current_id() == first
    assert c.post("/api/calib/rollback", json={"to": "nope"}).status_code == 404


def test_calib_a_from_zip_upload(env):
    c, _, _, calls = env
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("CL/a.jpg", b"x")
    up = c.post("/api/uploads", files={"file": ("boards.zip", buf.getvalue(), "application/zip")}).json()
    assert up["bytes"] == len(buf.getvalue())
    assert c.post("/api/jobs/calib-a", json={"src": "zip", "upload": "nope"}).status_code == 400
    j = c.post("/api/jobs/calib-a", json={"src": "zip", "upload": up["id"], "base": 36.5}).json()
    c.app.state.jobs.wait(j["id"])
    assert calls[-1]["zip_bytes"] == buf.getvalue() and calls[-1]["base"] == 36.5 and calls[-1]["tape"] is None
    assert not list(c.app.state.ctx.uploads.glob("*.zip"))              # 넘긴 뒤 지움
    assert c.post("/api/jobs/calib-a", json={"src": "zip", "upload": up["id"]}).status_code == 400   # 한 번만


def test_sandbox_mode(tmp_path, monkeypatch):
    """연습 모드: 복사본에 저장되고 실제 설정은 그대로 (모듈 끝에서 실제 파일 해시도 다시 확인)."""
    sb = tmp_path / "sb"
    monkeypatch.setenv(service.SANDBOX_ENV, str(sb))
    with TestClient(create_app()) as c:
        assert c.get("/api/health").json()["sandbox"] == str(sb)
        s = c.get("/api/studio").json()
        p = dict(s["plants"])
        p["R1C1"] = not p["R1C1"]
        assert c.put("/api/plants", json={"plants": p, "base": s["versions"]["plants"]}).json()["changed"] == ["R1C1"]
        saved = c.get("/api/holes", params={"photo": "sample:2"}).json()
        g = saved["CR"]["grid"] | {"cx": saved["CR"]["grid"]["cx"] + 5}
        assert c.put("/api/holes/CR", json={"photo": "sample:2", "grid": g}).json()["changed"]
    assert (sb / "holes_CR.yaml").exists() and "R1C1" in (sb / "holes_CR.yaml").read_text(encoding="utf-8")
    assert service.make_sandbox(sb).growth == sb / "growth.yaml"                       # 다시 켜도 복사본 유지
    assert ce.plants_dict(service.growth_cfg(service.make_sandbox(sb))["layout"]["plants"], 3, 4)["R1C1"] is p["R1C1"]


def test_cli_sandbox_reaches_server(tmp_path, monkeypatch):
    """crop-studio --sandbox: uvicorn 이 실제로 띄우는 앱이 연습 모드여야 함 (미리 만든 모듈 app 을 쓰면 안 됨)."""
    import importlib
    import sys

    import uvicorn

    from crop_monitor.web import app as webapp

    seen = {}

    def fake_run(target, **kw):
        seen.update(kw, target=target)
        mod, attr = target.split(":")
        obj = getattr(importlib.import_module(mod), attr)
        seen["app"] = obj() if kw.get("factory") else obj

    monkeypatch.setattr(uvicorn, "run", fake_run)
    monkeypatch.delenv(service.SANDBOX_ENV, raising=False)
    monkeypatch.setattr(sys, "argv", ["crop-studio", "--sandbox", str(tmp_path / "sb")])
    webapp.main()
    assert seen["app"].state.sandbox == str(tmp_path / "sb")
    assert seen["app"].state.ctx.growth == tmp_path / "sb" / "growth.yaml"


def test_sandbox_copies_calibration_store(tmp_path):
    """연습 모드의 높이 보정 저장소는 복사본: 되돌리기를 해도 실제 current.json 은 그대로 (모듈 끝에서 해시 확인)."""
    ctx = service.make_sandbox(tmp_path / "sb")
    st = ctx.store()
    assert st.dir == tmp_path / "sb" / "stereo" / "history" and st.current.exists()
    real = service.Ctx().store()
    assert st.current_id() == real.current_id() and len(st.list()) == len(real.list())
    other = next(m["id"] for m in st.list() if m["id"] != st.current_id())
    st.rollback(other)
    assert st.current_id() == other and real.current_id() != other
