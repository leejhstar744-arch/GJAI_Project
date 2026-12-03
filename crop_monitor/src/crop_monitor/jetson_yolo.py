"""[AWS 자동 반영 전용, 2026-11-29] ultralytics YOLO·FastSAM 대역: 모델 계산은 젯슨 crop-infer `POST /yolo` 로.

사용자 지시(2026-11-29): AWS 에는 모델을 올리지 않는다, "모델은 젯슨에서 돌린다".
AWS deploy.sh 가 팀원 crop_monitor 의 `from ultralytics import YOLO[, FastSAM]` 을
`from crop_monitor.jetson_yolo import YOLO[, FastSAM]` 으로 바꿔 끼운다. 팀원 저장소 코드는 바꾸지 않는다.

팀원 코드가 쓰는 만큼만 흉내 낸다.
- YOLO(경로)·FastSAM(경로): 경로의 파일 이름만 쓴다. 젯슨의 같은 이름 모델(/data/crop-infer/weights/rose/growth,
  /data/leafdx-api/package/models)로 계산한다. AWS 에 파일이 없어도 된다.
- .names, .predict(사진 | 사진 목록, **kw), 호출(=predict)
- 결과: .boxes(.xyxy .conf .cls, len), .masks(.data, len), .probs(.data .top1 .top1conf .top5 .top5conf), .names, .orig_shape
  값은 .cpu() .numpy() .float() 를 붙여도 numpy 배열이 나온다. masks.data 는 젯슨에서 0.5 로 자른 0/1 값.
- device 는 젯슨이 정한다(cuda:0). embed() 는 지원하지 않는다.
젯슨 주소: JETSON_YOLO_URL(기본 http://127.0.0.1:8002/yolo, jetson-tunnel.service), 키: JETSON_KEY_FILE(기본 ~/.leafdx/api_key).
"""

from __future__ import annotations

import base64
import io
import json
import os
import urllib.error
import urllib.request
import zlib
from pathlib import Path

import numpy as np

URL = os.environ.get("JETSON_YOLO_URL", "http://127.0.0.1:8002/yolo")
KEY_FILE = Path(os.path.expanduser(os.environ.get("JETSON_KEY_FILE", "~/.leafdx/api_key")))
TIMEOUT_S = float(os.environ.get("JETSON_YOLO_TIMEOUT", "330"))
MAX_REQ_BYTES = 24 * 1024 * 1024      # 젯슨 MAX_BYTES 32MB 보다 작게 나눠 보냄
_PASS_KW = {"conf", "iou", "imgsz", "verbose", "retina_masks", "batch", "max_det", "classes", "agnostic_nms",
            "bboxes", "points", "labels", "half", "augment"}


class JetsonModelError(RuntimeError):
    pass


def _enc(a) -> str:
    buf = io.BytesIO()
    np.save(buf, np.ascontiguousarray(a), allow_pickle=False)
    return base64.b64encode(zlib.compress(buf.getvalue(), 1)).decode("ascii")


def _dec(s):
    return np.load(io.BytesIO(zlib.decompress(base64.b64decode(s))), allow_pickle=False)


def _call(body: dict) -> dict:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(URL, data=data, method="POST", headers={
        "Content-Type": "application/json", "X-Api-Key": KEY_FILE.read_text().strip()})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode("utf-8")).get("error", "")
        except Exception:
            msg = str(e.reason)
        if e.code == 404:
            raise FileNotFoundError(f"젯슨 모델 창구: {msg}") from None
        raise JetsonModelError(f"젯슨 모델 창구 HTTP {e.code}: {msg}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise JetsonModelError(f"젯슨 모델 창구에 닿지 못함 ({URL}): {getattr(e, 'reason', e)}") from None


_list_cache = None


def available(path) -> bool:
    """젯슨에 이 파일 이름의 모델이 있는지 (가중치 파일 확인을 AWS 대신 젯슨에서)."""
    global _list_cache
    if _list_cache is None:
        _list_cache = set(_call({"op": "list"})["models"])
    return Path(str(path)).name in _list_cache


class _T:
    """torch 텐서 자리. .cpu() .numpy() .float() .int() .tolist() 를 붙여도 된다."""

    def __init__(self, a):
        self._a = np.asarray(a)

    def cpu(self):
        return self

    def detach(self):
        return self

    def numpy(self):
        return self._a

    def float(self):
        return _T(self._a.astype(np.float32))

    def int(self):
        return _T(self._a.astype(np.int64))

    def tolist(self):
        return self._a.tolist()

    def item(self):
        return self._a.item()

    @property
    def shape(self):
        return self._a.shape

    def __len__(self):
        return len(self._a)

    def __getitem__(self, i):
        return _T(self._a[i])

    def __iter__(self):
        return (_T(v) for v in self._a)

    def __array__(self, dtype=None):
        return self._a if dtype is None else self._a.astype(dtype)

    def __float__(self):
        return float(self._a)

    def __int__(self):
        return int(self._a)

    def __gt__(self, other):
        return self._a > other


class _Boxes:
    def __init__(self, d):
        self.xyxy, self.conf, self.cls = _T(_dec(d["xyxy"])), _T(_dec(d["conf"])), _T(_dec(d["cls"]))

    @property
    def data(self):
        return _T(np.concatenate([self.xyxy.numpy(), self.conf.numpy()[:, None], self.cls.numpy()[:, None]], 1))

    def __len__(self):
        return len(self.conf)


class _Masks:
    def __init__(self, s):
        self.data = _T(_dec(s))

    def __len__(self):
        return len(self.data)


class _Probs:
    def __init__(self, s):
        self.data = _T(_dec(s))
        p = self.data.numpy()
        order = np.argsort(-p)
        self.top1, self.top5 = int(order[0]), [int(i) for i in order[:5]]
        self.top1conf, self.top5conf = float(p[order[0]]), _T(p[order[:5]])


class _Result:
    def __init__(self, d):
        self.orig_shape = tuple(d["orig_shape"])
        self.names = {int(k): v for k, v in d["names"].items()}
        self.boxes = _Boxes(d["boxes"]) if d.get("boxes") else None
        self.masks = _Masks(d["masks"]) if d.get("masks") else None
        self.probs = _Probs(d["probs"]) if d.get("probs") else None

    def __len__(self):
        return 0 if self.boxes is None else len(self.boxes)


def _image(x):
    """ultralytics 와 같게: numpy 는 BGR 그대로, PIL 은 RGB → BGR, 경로는 파일을 읽음."""
    if isinstance(x, np.ndarray):
        return x
    if isinstance(x, (str, Path)):
        import cv2
        a = cv2.imread(str(x))
        if a is None:
            raise FileNotFoundError(f"사진을 읽지 못함: {x}")
        return a
    if hasattr(x, "convert"):              # PIL
        return np.asarray(x.convert("RGB"))[:, :, ::-1]
    return np.asarray(x)


def _kw(kw: dict) -> dict:
    out = {}
    for k, v in kw.items():
        if k not in _PASS_KW or v is None:
            continue
        out[k] = v.tolist() if hasattr(v, "tolist") else v
    return out


class YOLO:
    kind = "yolo"

    def __init__(self, model="yolo11n.pt", task=None, verbose=False):
        self.ckpt_path = str(model)
        self.model_name = Path(str(model)).name
        self._names = None

    @property
    def names(self):
        if self._names is None:
            d = _call({"op": "names", "model": self.model_name, "kind": self.kind})
            self._names = {int(k): v for k, v in d["names"].items()}
        return self._names

    def predict(self, source=None, stream=False, **kw):
        imgs = [_image(x) for x in (source if isinstance(source, (list, tuple)) else [source])]
        kwargs = _kw(kw)
        out, chunk, size = [], [], 0
        for a in imgs:                               # 요청 크기를 넘지 않게 나눠 보냄 (사진마다 따로 계산되므로 결과는 같음)
            e = _enc(a)
            if chunk and size + len(e) > MAX_REQ_BYTES:
                out += self._send(chunk, kwargs)
                chunk, size = [], 0
            chunk.append(e)
            size += len(e)
        if chunk:
            out += self._send(chunk, kwargs)
        return out

    __call__ = predict

    def _send(self, images, kwargs):
        d = _call({"op": "predict", "model": self.model_name, "kind": self.kind, "images": images, "kwargs": kwargs})
        return [_Result(r) for r in d["results"]]

    def embed(self, *a, **k):
        raise NotImplementedError("젯슨 모델 대역은 embed() 를 지원하지 않습니다 (cls_backend: embed 는 AWS 에서 못 씀)")

    def to(self, *a, **k):
        return self

    def eval(self):
        return self

    def fuse(self, *a, **k):
        return self


class FastSAM(YOLO):
    kind = "fastsam"
