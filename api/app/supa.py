# -*- coding: utf-8 -*-
"""
Supabase(PostgREST) 동기 도우미 — 리포트·잎 판정·높이 결과·작물 환경표 저장용 (2026-11-27, SQL v8).

  · 서비스 키로 읽고 쓴다(행 단위 보안을 건너뛰므로 이 서버 밖으로 나가면 안 된다, .env 에만).
  · 동기 함수다. 이벤트 루프에서는 asyncio.to_thread 로 부르거나, 순서만 지키면 되는 쓰기는 Writer 에 넣는다.
  · 스레드마다 httpx.Client 를 따로 둔다(Writer 스레드와 to_thread 작업이 동시에 써도 안전하게).
  · SUPABASE_URL 이나 SUPABASE_SERVICE_KEY 가 없으면 ENABLED = False(시험·개발: 파일 저장으로 동작).
"""
import os
import queue
import threading
import time
from typing import Callable, Dict, List, Optional

SUPABASE_URL = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
SUPABASE_SERVICE_KEY = os.environ.get("SUPABASE_SERVICE_KEY", "").strip()
ENABLED = bool(SUPABASE_URL and SUPABASE_SERVICE_KEY)
TIMEOUT_S = float(os.environ.get("SUPA_TIMEOUT_SECONDS", "15") or "15")
PAGE = 1000            # PostgREST 한 번에 돌려주는 행 상한(Supabase 기본 max-rows)

_local = threading.local()
stats = {"enabled": ENABLED, "requests": 0, "errors": 0, "last_error": None, "last_error_at": None}


class SupaError(RuntimeError):
    pass


def _client():
    c = getattr(_local, "client", None)
    if c is None:
        import httpx
        c = httpx.Client(timeout=TIMEOUT_S)
        _local.client = c
    return c


def _headers(prefer: Optional[str] = None, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    h = {"apikey": SUPABASE_SERVICE_KEY, "Authorization": "Bearer " + SUPABASE_SERVICE_KEY}
    if prefer:
        h["Prefer"] = prefer
    if extra:
        h.update(extra)
    return h


def request(method: str, table: str, params=None, body=None, prefer: Optional[str] = None,
            extra: Optional[Dict[str, str]] = None):
    if not ENABLED:
        raise SupaError("Supabase 미설정")
    stats["requests"] += 1
    try:
        r = _client().request(method, SUPABASE_URL + "/rest/v1/" + table, params=params, json=body,
                              headers=_headers(prefer, extra))
    except Exception as e:   # noqa: BLE001 — 연결 실패·시간 초과
        _fail("%s %s: %s" % (method, table, str(e)[:160]))
        raise SupaError("%s %s 연결 실패: %s" % (method, table, str(e)[:160])) from e
    if r.status_code >= 300:
        msg = "%s %s HTTP %d: %s" % (method, table, r.status_code, r.text[:200])
        _fail(msg)
        raise SupaError(msg)
    return r


def _fail(msg: str):
    stats["errors"] += 1
    stats["last_error"] = msg[:300]
    stats["last_error_at"] = time.time()


def select(table: str, params) -> List[dict]:
    """한 쪽만(최대 PAGE 행)."""
    r = request("GET", table, params=params)
    return r.json()


def select_all(table: str, params) -> List[dict]:
    """PAGE 행씩 끝까지."""
    out: List[dict] = []
    start = 0
    while True:
        r = request("GET", table, params=params, extra={"Range-Unit": "items", "Range": "%d-%d" % (start, start + PAGE - 1)})
        rows = r.json()
        out.extend(rows)
        if len(rows) < PAGE:
            return out
        start += PAGE


def upsert(table: str, rows, on_conflict: str):
    """같은 키가 있으면 덮어쓴다."""
    request("POST", table, params={"on_conflict": on_conflict}, body=rows,
            prefer="resolution=merge-duplicates,return=minimal")


def insert(table: str, rows, returning: bool = False):
    r = request("POST", table, body=rows, prefer="return=representation" if returning else "return=minimal")
    return r.json() if returning else None


def count(table: str, params) -> int:
    r = request("GET", table, params=dict(params, select="*"), prefer="count=exact",
                extra={"Range-Unit": "items", "Range": "0-0"})
    cr = r.headers.get("content-range", "")       # 0-0/12 또는 */0
    try:
        return int(cr.rsplit("/", 1)[1])
    except (IndexError, ValueError):
        return len(r.json())


def bytea_hex(data: bytes) -> str:
    """bytea 칸에 넣을 값(PostgREST 는 \\x16진수 문자열로 받는다)."""
    return "\\x" + data.hex()


def bytea_bytes(v) -> Optional[bytes]:
    if not isinstance(v, str) or not v.startswith("\\x"):
        return None
    return bytes.fromhex(v[2:])


class Writer:
    """순서를 지켜 뒤에서 쓰는 작업 줄(회차·설정 저장). 실패하면 몇 번 다시 하고, 그래도 실패하면 버리고 센다."""

    def __init__(self, name: str, retries: int = 3, backoff_s: float = 2.0, log: Callable = print):
        self.name = name
        self.retries = retries
        self.backoff_s = backoff_s
        self.log = log
        self.q: "queue.Queue" = queue.Queue()
        self.stats = {"queued": 0, "done": 0, "dropped": 0, "last_error": None}
        self._t: Optional[threading.Thread] = None
        self._lock = threading.Lock()

    def _ensure(self):
        with self._lock:
            if self._t is None or not self._t.is_alive():
                self._t = threading.Thread(target=self._run, name="supa-" + self.name, daemon=True)
                self._t.start()

    def put(self, label: str, fn: Callable[[], None]):
        self.stats["queued"] += 1
        self.q.put((label, fn))
        self._ensure()

    def _run(self):
        while True:
            label, fn = self.q.get()
            try:
                for i in range(self.retries + 1):
                    try:
                        fn()
                        self.stats["done"] += 1
                        break
                    except Exception as e:   # noqa: BLE001
                        self.stats["last_error"] = "%s: %s" % (label, str(e)[:200])
                        if i == self.retries:
                            self.stats["dropped"] += 1
                            self.log("[supa:%s] %s 저장 실패(버림): %s" % (self.name, label, str(e)[:200]))
                        else:
                            time.sleep(self.backoff_s * (i + 1))
            finally:
                self.q.task_done()

    def flush(self, timeout_s: float = 10.0) -> bool:
        """줄이 빌 때까지 기다린다(종료 때). 시간 안에 비면 True."""
        end = time.time() + timeout_s
        while self.q.unfinished_tasks and time.time() < end:
            time.sleep(0.05)
        return not self.q.unfinished_tasks
