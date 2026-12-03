# -*- coding: utf-8 -*-
"""
Supabase 저장(2026-11-27, SQL v8) 변환 코드 시험 — 네트워크 없이 행 ↔ 기록 변환만 본다.
  python -m unittest tests.test_supabase_store -v
"""
import os
import tempfile
import unittest
from datetime import datetime, timezone

for k, v in {"AUTH_MODE": "required", "SUPABASE_JWT_SECRET": "test-secret-for-unit-tests-32bytes!!",
             "SUPABASE_ISSUER": "https://test.supabase.co/auth/v1", "SUPABASE_URL": "", "SUPABASE_SERVICE_KEY": "",
             "SUPABASE_JWKS_URL": "", "INSTANCES_STATIC": "jetson-01:CUBE001;jetson-02:CUBE002", "BROKER_ADMIN": "0",
             "WRITER_ENABLED": "0", "INFLUX_TOKEN": "", "INFLUX_READ_TOKEN": ""}.items():
    os.environ.setdefault(k, v)
os.environ.setdefault("SNAPSHOT_DIR", tempfile.mkdtemp(prefix="smartcube-snap-"))

from app import crops, leafdx, report, supa  # noqa: E402


def _as_db(v):
    """PostgREST 가 timestamptz 를 돌려주는 모양(UTC, +00:00)으로."""
    if v is None:
        return None
    t = datetime.fromisoformat(v).astimezone(timezone.utc)
    return t.isoformat()


class TestReportRows(unittest.TestCase):
    def test_store_is_file_without_supabase(self):
        self.assertFalse(supa.ENABLED)
        self.assertEqual(report.STORE, "file")
        self.assertFalse(leafdx.ENABLED)

    def _roundtrip(self, job):
        row = report._job_to_row(job)
        db = dict(row)
        for k in ("anchor", "period_start", "period_end", "created_at", "done_at", "queued_at"):
            db[k] = _as_db(row[k])
        for k in report.DROPPED_KEYS + ("progress",):              # SQL v9 에서 뺀 칸·저장하지 않는 진행 단계
            self.assertNotIn(k, row)
        return report._row_to_job(db)

    def test_scheduled_job_roundtrip(self):
        anchor = report.next_anchor_after(1795600000.0)
        job = report._job("jetson-01", "CUBE001", report.job_id_for("jetson-01", "CUBE001", anchor),
                          anchor, report.add_days(anchor, -1), anchor, "scheduled", [1, 1], anchor + 5)
        job.update(status="done", done_at=report._iso(anchor + 70),
                   progress={"step": 1, "total": 2, "name": "draft", "label": "초안"}, result_bytes=3000,
                   attempts=[{"ts": anchor + 10, "at": report._iso(anchor + 10), "ok": True}])
        back = self._roundtrip(job)
        for k in ("job_id", "instance", "cube", "anchor", "anchor_ts", "period_start", "period_end",
                  "period_start_ts", "period_end_ts", "part", "kind", "status", "manual", "created_at",
                  "done_at", "result_bytes", "attempts"):
            self.assertEqual(back[k], job[k], k)
        self.assertIsNone(back["progress"])
        self.assertEqual(report.job_date(back), job["period_end"][:10])

    def test_now_job_keeps_fraction_and_queue(self):
        job = report._job("jetson-01", "CUBE001", "jetson-01.CUBE001.20261127T153000",
                          1795761000.0, 1795750200.0, 1795761000.0, "now", None, 1795761000.0)
        job["queued_ts"] = 1795761001.5
        back = self._roundtrip(job)
        self.assertEqual(report.job_date(back), "2026-11-27")
        self.assertIsNone(back["part"])
        self.assertAlmostEqual(back["queued_ts"], 1795761001.5, places=3)
        self.assertTrue(back["manual"])

    def test_settings_roundtrip(self):
        s = {"interval_days": 3, "last_anchor": 1795600800.0, "next_anchor": 1795860000.0, "updated_at": 1795600000.0}
        row = report._settings_to_row("jetson-01", "CUBE001", s)
        db = dict(row, last_anchor=_as_db(row["last_anchor"]), next_anchor=_as_db(row["next_anchor"]),
                  updated_at=_as_db(row["updated_at"]))
        self.assertEqual(report._row_to_settings(db), s)


class TestLeafdxRows(unittest.TestCase):
    PHOTO = "/data/snapshots/jetson-01/CUBE001/CUBE001-C2/2026-11-13/090043_periodic.jpg"

    def test_parse_photo(self):
        info = leafdx.parse_photo(self.PHOTO)
        self.assertEqual(info["photo"], "jetson-01/CUBE001/CUBE001-C2/2026-11-13/090043_periodic.jpg")
        self.assertEqual((info["instance_id"], info["cube_sn"], info["camera_sn"], info["trigger"]),
                         ("jetson-01", "CUBE001", "CUBE001-C2", "periodic"))
        self.assertEqual(info["taken_at"].isoformat(), "2026-11-13T09:00:43+09:00")
        for bad in ("jetson-01/CUBE001/CUBE002-C1/2026-11-13/090043_periodic.jpg",     # 큐브·카메라 불일치
                    "jetson-01/CUBE001/CUBE001-C2/2026-11-13/090043_periodic_vis.jpg",  # 산출물
                    "../etc/passwd"):
            with self.assertRaises(ValueError):
                leafdx.parse_photo(bad)

    def test_leaf_row(self):
        rec = {"source": self.PHOTO, "requested_at": "2026-11-13T09:24:00+09:00", "elapsed_s": 61.2, "photo": "x.jpg",
               "L": 1.5, "size": [2048, 1536], "counts": {"FRESH": 300, "ANOMALY:insects_infected": 2},
               "timing": {"stage1_s": 1.0}, "leaves": [{"i": 1}, {"i": 2}]}
        row = leafdx.leaf_row("jetson-01", "", rec)
        self.assertEqual(row["photo"], "jetson-01/CUBE001/CUBE001-C2/2026-11-13/090043_periodic.jpg")
        self.assertEqual(row["leaves"], rec["leaves"])
        self.assertEqual(row["l"], 1.5)
        self.assertNotIn("trigger", row)          # 사진 경로에 들어 있음(SQL v9 에서 뺌)
        self.assertNotIn("source", row)
        with self.assertRaises(ValueError):
            leafdx.leaf_row("jetson-02", self.PHOTO, rec)                              # 다른 인스턴스

    def test_height_row_and_depth(self):
        rec = {"pair_id": "6ee8bee32cad", "left": self.PHOTO.replace("090043_periodic", "173917_pair"),
               "right": "jetson-01/CUBE001/CUBE001-C1/2026-11-13/173917_pair.jpg", "height": {"top_cm": 21.0, "median_cm": 14.1},
               "depth": {"center_cm": 40.0}}
        row = leafdx.height_row("jetson-01", rec, b"\x1f\x8b\x08abc")
        self.assertEqual(row["height"]["top_cm"], 21.0)
        self.assertNotIn("top_cm", row)           # 높이 상세 안의 값(SQL v9 에서 뺌)
        self.assertNotIn("median_cm", row)
        self.assertEqual(row["depth_npy_gz"], "\\x1f8b08616263")
        self.assertEqual(supa.bytea_bytes(row["depth_npy_gz"]), b"\x1f\x8b\x08abc")
        self.assertEqual(row["taken_at"], "2026-11-13T17:39:17+09:00")
        with self.assertRaises(ValueError):
            leafdx.height_row("jetson-01", dict(rec, pair_id="bad id!"))


class TestCropsRows(unittest.TestCase):
    def test_item_row_roundtrip_validates(self):
        crops.load()
        with open(crops.CROPS_FILE, encoding="utf-8") as f:
            cid, d = next(iter(__import__("json").load(f)["crops"].items()))
        row = crops.item_to_row(cid, d)
        self.assertEqual(crops.validate(cid, crops.row_to_item(row)), crops.validate(cid, d))

    def test_load_auto_falls_back_to_file(self):
        self.assertTrue(crops.load_auto())             # Supabase 미설정 → 파일
        self.assertEqual(crops.status()["source"], "file")
        self.assertFalse(crops.reload())               # 다시 읽기는 Supabase 일 때만


if __name__ == "__main__":
    unittest.main()
