"""crop-studio 한 명령 실행 — 화면 빌드 확인 (build.py) · 화면이 없을 때 안내."""

import os
import time
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from crop_monitor.web import app as webapp  # noqa: E402
from crop_monitor.web import build  # noqa: E402


def _web(tmp_path, dist=True, modules=True):
    w = tmp_path / "web"
    (w / "src").mkdir(parents=True)
    (w / "src" / "App.tsx").write_text("x")
    (w / "package.json").write_text("{}")
    (w / "package-lock.json").write_text("{}")
    if modules:
        (w / "node_modules").mkdir()
        (w / "node_modules" / ".package-lock.json").write_text("{}")
    if dist:
        (w / "dist").mkdir()
        (w / "dist" / "index.html").write_text("<html>")
    return w


def _age(p, sec):
    t = time.time() - sec
    os.utime(p, (t, t))


class Runner:
    def __init__(self, fail=None):
        self.calls, self.fail = [], fail

    def __call__(self, cmd, cwd):
        self.calls.append(cmd[1:])
        if cmd[1:] == self.fail:
            return SimpleNamespace(returncode=1)
        if cmd[1:] == ["run", "build"]:
            d = os.path.join(cwd, "dist")
            os.makedirs(d, exist_ok=True)
            open(os.path.join(d, "index.html"), "w").write("<html>")
        return SimpleNamespace(returncode=0)


def test_fresh_dist_is_not_rebuilt(tmp_path):
    w = _web(tmp_path)
    for f in (w / "src" / "App.tsx", w / "package.json", w / "package-lock.json"):
        _age(f, 100)
    run = Runner()
    r = build.ensure_built(build.AUTO, web=w, npm="npm", run=run)
    assert not build.is_stale(w) and run.calls == [] and r.ok and not r.built


def test_changed_source_rebuilds(tmp_path):
    w = _web(tmp_path)
    _age(w / "dist" / "index.html", 100)
    _age(w / "node_modules" / ".package-lock.json", 50)
    _age(w / "package-lock.json", 200)
    run = Runner()
    r = build.ensure_built(build.AUTO, web=w, npm="npm", run=run)
    assert run.calls == [["run", "build"]] and r.built and r.ok


def test_first_run_installs_then_builds(tmp_path):
    w = _web(tmp_path, dist=False, modules=False)
    run = Runner()
    r = build.ensure_built(build.AUTO, web=w, npm="npm", run=run)
    assert run.calls == [["ci"], ["run", "build"]] and r.ok


def test_never_and_missing_npm(tmp_path, monkeypatch):
    w = _web(tmp_path, dist=False)
    run = Runner()
    assert not build.ensure_built(build.NEVER, web=w, npm="npm", run=run).ok and run.calls == []
    monkeypatch.setattr(build.shutil, "which", lambda n: None)
    r = build.ensure_built(build.AUTO, web=w, run=run)
    assert not r.ok and "Node.js" in r.message and run.calls == []


def test_build_failure_keeps_old_dist(tmp_path):
    w = _web(tmp_path)
    _age(w / "dist" / "index.html", 100)
    r = build.ensure_built(build.ALWAYS, web=w, npm="npm", run=Runner(fail=["run", "build"]))
    assert r.ok and not r.built and "실패" in r.message


def test_no_dist_page(tmp_path, monkeypatch):
    monkeypatch.setattr(webapp, "DIST", tmp_path / "nodist")
    with TestClient(webapp.create_app()) as c:
        r = c.get("/")
        assert r.status_code == 503 and "crop-studio" in r.text
        assert c.get("/api/health").json()["dist"] is False
