"""화면(web/) 빌드 확인 — crop-studio 한 명령으로 화면 빌드 + 서버 실행.

web/dist 가 없거나 web/src 등 화면 코드가 dist 보다 새로우면 npm 으로 다시 빌드한다.
  - node_modules 가 없거나 package-lock.json 이 더 새로우면 먼저 npm ci (처음 한 번, 1분 안팎)
  - npm 이 없으면: dist 가 있으면 그대로 쓰고(경고), 없으면 API 만 켜지고 첫 화면에 빌드 방법을 보여 줌
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from crop_monitor.registry import PROJECT_ROOT

WEB = PROJECT_ROOT / "web"
_INPUTS = ("src", "index.html", "package.json", "package-lock.json", "vite.config.ts", "tsconfig.json")
AUTO, ALWAYS, NEVER = "auto", "always", "never"


@dataclass
class BuildResult:
    built: bool        # 이번에 빌드했는지
    ok: bool           # 화면 파일(dist)을 쓸 수 있는지
    message: str


def _newest(paths) -> float:
    t = 0.0
    for p in paths:
        if p.is_dir():
            t = max([t] + [f.stat().st_mtime for f in p.rglob("*") if f.is_file()])
        elif p.exists():
            t = max(t, p.stat().st_mtime)
    return t


def is_stale(web: Path = WEB) -> bool:
    """dist/index.html 이 없거나 화면 코드가 그보다 새로우면 True."""
    index = web / "dist" / "index.html"
    if not index.exists():
        return True
    return _newest(web / n for n in _INPUTS) > index.stat().st_mtime


def _needs_install(web: Path) -> bool:
    marker = web / "node_modules" / ".package-lock.json"        # npm 이 설치 때 남기는 파일
    lock = web / "package-lock.json"
    return not marker.exists() or (lock.exists() and lock.stat().st_mtime > marker.stat().st_mtime)


def ensure_built(mode: str = AUTO, web: Path = WEB, npm: str | None = None, run=subprocess.run) -> BuildResult:
    """mode: auto(필요할 때만) · always(항상) · never(빌드 안 함). run 은 시험용으로 바꿔 끼움."""
    has_dist = (web / "dist" / "index.html").exists()
    if mode == NEVER or (mode == AUTO and not is_stale(web)):
        return BuildResult(False, has_dist, "화면 파일 그대로 사용" if has_dist else "화면 파일(web/dist)이 없습니다")
    npm = npm or shutil.which("npm")
    if not npm:
        msg = ("Node.js(npm)가 없어 화면을 빌드하지 못했습니다. https://nodejs.org 에서 LTS 를 설치한 뒤 다시 실행하세요.")
        if has_dist:
            msg += " (지금은 예전에 빌드한 화면을 씁니다 — 최신 코드가 아닐 수 있음)"
        return BuildResult(False, has_dist, msg)
    steps = ([[npm, "ci"]] if _needs_install(web) else []) + [[npm, "run", "build"]]
    for cmd in steps:
        print(f"화면 빌드: {' '.join(cmd[1:])} …", flush=True)
        r = run(cmd, cwd=str(web))
        if r.returncode != 0:
            return BuildResult(False, has_dist, f"'npm {' '.join(cmd[1:])}' 실패 (위 출력 확인)"
                               + (" — 예전에 빌드한 화면을 씁니다" if has_dist else ""))
    return BuildResult(True, (web / "dist" / "index.html").exists(), "화면 빌드 완료")
