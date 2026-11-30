"""체커보드 사진 ZIP → stereo_calibrate.py 가 읽는 L_NN.jpg / R_NN.jpg 폴더.

ZIP 안의 사진마다 (1) 어느 카메라인지, (2) 어느 사진과 같은 순간에 찍었는지를 알아내 짝을 짓는다.

카메라 판정 (파일 이름 → 없으면 가까운 폴더 이름 순서로 찾음, 대소문자 무시):
    카메라 SN (config/crops.yaml camera_api.serials, 예 CUBE001-C1)  → 그 카메라 이름 (CL / CR)
    카메라 이름 CL / CR                                               → config cameras.stereo_left/right 로 L / R
    C1 / C2                                                          → SN 끝자리로 보고 위와 같이
    left / right, L / R                                               → 그대로 L / R
짝 맞추기 (앞 방법으로 못 맞춘 사진만 다음 방법으로):
    1) 사진 옆 사이드카 <이름>.json 의 request_id (<pair_id>a / <pair_id>b — 대시보드 동시 촬영)
    2) 카메라 표시를 뺀 나머지 경로가 같은 사진끼리 (CL_03.jpg ↔ CR_03.jpg, L/01.jpg ↔ R/01.jpg)
    3) 파일 이름의 촬영 시각(YYYYMMDD_HHMMSS…)이 tol 초 안으로 가장 가까운 사진끼리
좌우가 반대로 붙어도 stereo_calibrate.py 가 간격 벡터 부호로 알아서 바꿔 계산한다. 짝이 틀리면 그 쌍은 불량 쌍으로 빠진다.
ZIP 항목 경로는 디스크에 그대로 풀지 않고(zip slip 방지) 내용만 읽어 정해진 이름으로 쓴다.
"""

from __future__ import annotations

import json
import re
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path, PurePosixPath

import cv2
import numpy as np

IMG_EXT = {".jpg", ".jpeg", ".png", ".bmp"}
_TS = re.compile(r"(20\d{2})[-_.]?(\d{2})[-_.]?(\d{2})[T_ -]?(\d{2})[-_:.]?(\d{2})[-_:.]?(\d{2})(?:[._](\d{1,6}))?")


@dataclass
class ZipPairs:
    n: int
    left: str                                   # L 로 쓴 카메라 이름 (config stereo_left)
    right: str
    methods: dict = field(default_factory=dict)  # {"sidecar": 3, "name": 5, "time": 2}
    pairs: list = field(default_factory=list)    # [(NN, L 원본 경로, R 원본 경로, 방법)]
    unmatched: list = field(default_factory=list)
    unknown: list = field(default_factory=list)  # 카메라를 모르는 사진

    def summary(self) -> str:
        m = ", ".join(f"{k} {v}" for k, v in self.methods.items() if v) or "-"
        s = f"ZIP 사진 짝 {self.n}쌍 (L={self.left}, R={self.right}; 방법: {m})"
        if self.unmatched:
            s += f", 짝 없음 {len(self.unmatched)}장"
        if self.unknown:
            s += f", 카메라 모름 {len(self.unknown)}장"
        return s


def _bound(tok: str, digit_ok: bool) -> re.Pattern:
    tail = r"(?![a-z])" if digit_ok else r"(?![a-z0-9])"
    return re.compile(r"(?<![a-z0-9])" + re.escape(tok.lower()) + tail)


def _token_rules(serials: dict[str, str], left: str, right: str) -> list[tuple[re.Pattern, str]]:
    """(패턴, 'L'|'R') — 앞쪽 규칙이 우선."""
    side_of = {left.lower(): "L", right.lower(): "R"}
    rules = []
    for name, sn in serials.items():                     # 전체 SN
        if name.lower() in side_of:
            rules.append((_bound(sn, False), side_of[name.lower()]))
    for name, s in side_of.items():                      # 카메라 이름 (CL01 처럼 숫자가 바로 붙어도 됨)
        rules.append((_bound(name, True), s))
    for name, sn in serials.items():                     # SN 끝부분 (C1 / C2)
        short = sn.rsplit("-", 1)[-1]
        if name.lower() in side_of and short.lower() not in side_of:
            rules.append((_bound(short, False), side_of[name.lower()]))
    rules += [(_bound("left", True), "L"), (_bound("right", True), "R"),
              (_bound("l", True), "L"), (_bound("r", True), "R")]
    return rules


def _side_and_key(path: str, rules) -> tuple[str | None, str]:
    p = PurePosixPath(path)
    parts = [*p.parent.parts, p.stem]
    for i in range(len(parts) - 1, -1, -1):              # 파일 이름 → 가까운 폴더 순
        low = parts[i].lower()
        for pat, side in rules:
            m = pat.search(low)
            if m:
                parts = [q.lower() for q in parts]
                parts[i] = low[:m.start()] + "#" + low[m.end():]
                return side, "/".join(parts)
    return None, ""


def _time(path: str) -> datetime | None:
    m = _TS.search(PurePosixPath(path).name)
    if not m:
        return None
    y, mo, d, h, mi, s, frac = m.groups()
    try:
        return datetime(int(y), int(mo), int(d), int(h), int(mi), int(s), int((frac or "0").ljust(6, "0")[:6]))
    except ValueError:
        return None


def extract(zip_path: str | Path, out_dir: str | Path, serials: dict[str, str] | None = None,
            left: str = "CR", right: str = "CL", time_tol_s: float = 2.0) -> ZipPairs:
    if serials is None:
        serials = {"CL": "CUBE001-C1", "CR": "CUBE001-C2"}
    rules = _token_rules(serials, left, right)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as zf:
        names = [i.filename for i in zf.infolist() if not i.is_dir()]
        names = [n for n in names if "__MACOSX" not in n and not PurePosixPath(n).name.startswith(".")]
        imgs = [n for n in names if PurePosixPath(n).suffix.lower() in IMG_EXT]
        jsons = {str(PurePosixPath(n).with_suffix("")): n for n in names if n.lower().endswith(".json")}

        info, unknown = {}, []
        for n in imgs:
            side, key = _side_and_key(n, rules)
            if side is None:
                unknown.append(n)
                continue
            rid = ""
            sc = jsons.get(str(PurePosixPath(n).with_suffix("")))
            if sc:
                try:
                    rid = (json.loads(zf.read(sc).decode("utf-8")).get("request_id") or "").strip()
                except (ValueError, UnicodeDecodeError):
                    rid = ""
            info[n] = dict(side=side, key=key, pid=rid[:-1] if rid[-1:] in ("a", "b") else "", t=_time(n))

        pairs, used, methods = [], set(), {"sidecar": 0, "name": 0, "time": 0}

        def take(method, keyf):
            groups: dict = {}
            for n, d in info.items():
                k = keyf(d)
                if n not in used and k:
                    groups.setdefault(k, {}).setdefault(d["side"], []).append(n)
            for k, g in groups.items():
                if len(g.get("L", [])) == 1 and len(g.get("R", [])) == 1:
                    pairs.append((g["L"][0], g["R"][0], method))
                    used.update((g["L"][0], g["R"][0]))
                    methods[method] += 1

        take("sidecar", lambda d: d["pid"])
        take("name", lambda d: d["key"])
        # 촬영 시각: 남은 L 마다 가장 가까운 R (tol 안), 가까운 짝부터 확정
        cand = []
        Ls = [n for n, d in info.items() if n not in used and d["side"] == "L" and d["t"]]
        Rs = [n for n, d in info.items() if n not in used and d["side"] == "R" and d["t"]]
        for a in Ls:
            for b in Rs:
                dt = abs((info[a]["t"] - info[b]["t"]).total_seconds())
                if dt <= time_tol_s:
                    cand.append((dt, a, b))
        for _, a, b in sorted(cand):
            if a not in used and b not in used:
                pairs.append((a, b, "time"))
                used.update((a, b))
                methods["time"] += 1

        def order(p):
            t = info[p[0]]["t"]
            return (t is None, t or datetime.min, info[p[0]]["key"])

        pairs.sort(key=order)
        result = ZipPairs(len(pairs), left, right, methods,
                          unmatched=sorted(n for n in info if n not in used), unknown=sorted(unknown))
        for k, (a, b, m) in enumerate(pairs, 1):
            for side, src in (("L", a), ("R", b)):
                data = zf.read(src)
                dst = out / f"{side}_{k:02d}.jpg"
                if PurePosixPath(src).suffix.lower() in (".jpg", ".jpeg"):
                    dst.write_bytes(data)
                else:
                    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
                    if img is None:
                        raise ValueError(f"ZIP 안 사진을 읽을 수 없습니다: {src}")
                    dst.write_bytes(cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tobytes())
            result.pairs.append((k, a, b, m))
    return result
