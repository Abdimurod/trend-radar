#!/usr/bin/env python3
"""Portable 0-API, 0-Git-push, 0-DB-write adversarial tests for daily_update sync merge helpers."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import daily_update as du


def _iso_utc(hours_offset: int) -> str:
    dt = datetime.now(timezone.utc) + timedelta(hours=hours_offset)
    return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")


class TestSyncAdversarial(unittest.TestCase):
    def test_merge_channel_list_by_id_preserves_both_sides_and_overlap_policy(self) -> None:
        local = [
            {"channel_id": "UC_1", "name": "Ch1 Local", "faceless_status": "CONFIRMED"},
            {"channel_id": "UC_2", "name": "Ch2 Local"},
        ]
        remote = [
            {"channel_id": "UC_1", "name": "Ch1 Remote", "faceless_status": "UNVERIFIED"},
            {"channel_id": "UC_3", "name": "Ch3 Remote"},
        ]
        merged_local_wins, added_l = du.merge_channel_list_by_id(local, remote, prefer_remote_on_overlap=False)
        by_id_l = {c["channel_id"]: c for c in merged_local_wins}
        self.assertEqual(set(by_id_l.keys()), {"UC_1", "UC_2", "UC_3"})
        self.assertEqual(added_l, 1)
        self.assertEqual(by_id_l["UC_1"]["name"], "Ch1 Local")
        self.assertEqual(by_id_l["UC_1"]["faceless_status"], "CONFIRMED")

        merged_remote_wins, added_r = du.merge_channel_list_by_id(local, remote, prefer_remote_on_overlap=True)
        by_id_r = {c["channel_id"]: c for c in merged_remote_wins}
        self.assertEqual(set(by_id_r.keys()), {"UC_1", "UC_2", "UC_3"})
        self.assertEqual(added_r, 1)
        self.assertEqual(by_id_r["UC_1"]["name"], "Ch1 Remote")

    def test_merge_video_list_by_id_dedupes_and_recomputes_all_counters(self) -> None:
        local = [
            {"id": "v1", "channel_id": "UC_1", "view_count": 50000, "multiplier": 12.0},
            {"id": "v2", "channel_id": "UC_2", "view_count": 90000, "multiplier": 55.0},
        ]
        remote = [
            {"id": "v1", "channel_id": "UC_1", "view_count": 40000, "multiplier": 10.0},
            {"id": "v3", "channel_id": "UC_3", "view_count": 30000, "multiplier": 6.0},
        ]
        merged, added = du.merge_video_list_by_id(local, remote)
        self.assertEqual(added, 1)
        self.assertEqual({v["id"] for v in merged}, {"v1", "v2", "v3"})
        payload = du.recompute_data_counters({
            "channels": [
                {"channel_id": "UC_1", "status": "ok", "is_monetized": True},
                {"channel_id": "UC_2", "status": "ok", "is_monetized": False},
                {"channel_id": "UC_3", "status": "error", "is_monetized": False},
            ],
            "videos": merged,
        })
        self.assertEqual(payload["channel_count"], 3)
        self.assertEqual(payload["ok_channel_count"], 2)
        self.assertEqual(payload["monetized_channel_count"], 1)
        self.assertEqual(payload["video_count"], 3)
        self.assertEqual(payload["x5_count"], 3)
        self.assertEqual(payload["x10_count"], 2)
        self.assertEqual(payload["x50_count"], 1)
        self.assertEqual(payload["max_multiplier"], 55.0)

    def test_merge_rotation_state_3way_never_rewinds_or_resurrects_completed_retries(self) -> None:
        q_keep = ["en", "English", "US", "History", "q_keep"]
        q_done_local = ["de", "German", "DE", "History", "q_done_local"]
        q_done_remote = ["fr", "French", "FR", "History", "q_done_remote"]
        q_new_local = ["es", "Spanish", "ES", "Science", "q_new_local"]
        q_new_remote = ["ja", "Japanese", "JP", "Science", "q_new_remote"]

        base = {
            "offset": 100, "runs": 10, "total_queries": 800,
            "last_run": _iso_utc(-4),
            "retry_queue": [q_keep, q_done_local, q_done_remote],
        }
        local = {
            "offset": 120, "runs": 11, "total_queries": 800,
            "last_run": _iso_utc(-1),
            "retry_queue": [q_keep, q_done_remote, q_new_local],  # completed q_done_local, added q_new_local
        }
        remote = {
            "offset": 140, "runs": 12, "total_queries": 800,
            "last_run": _iso_utc(-2),
            "retry_queue": [q_keep, q_done_local, q_new_remote],  # completed q_done_remote, added q_new_remote
        }
        merged, added = du.merge_rotation_state(local, remote, base_data=base)
        self.assertEqual(merged["offset"], 140)
        self.assertEqual(merged["runs"], 12)
        self.assertEqual(merged["last_run"], local["last_run"])
        self.assertEqual(added, 1)
        qs = {r[4] for r in merged["retry_queue"]}
        self.assertEqual(qs, {"q_keep", "q_new_local", "q_new_remote"})
        self.assertNotIn("q_done_local", qs)
        self.assertNotIn("q_done_remote", qs)

    def test_merge_json_with_remote_data_prefers_newer_overlap_and_merges_unique(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            local_p = p / "local_data.json"
            remote_p = p / "remote_data.json"
            dst_p = p / "merged_data.json"
            log = io.StringIO()

            t_old = _iso_utc(-3)
            t_new = _iso_utc(-1)
            local_p.write_text(json.dumps({
                "generated_at": t_old,
                "channels": [
                    {"channel_id": "UC_SHARED", "name": "Old Local Name", "status": "ok", "monetized": True},
                    {"channel_id": "UC_LOCAL_ONLY", "name": "Local Only", "status": "ok", "monetized": False},
                ],
                "videos": [
                    {"id": "v_shared", "channel_id": "UC_SHARED", "view_count": 10000, "multiplier": 6.0},
                    {"id": "v_local", "channel_id": "UC_LOCAL_ONLY", "view_count": 20000, "multiplier": 12.0},
                ],
            }), encoding="utf-8")
            remote_p.write_text(json.dumps({
                "generated_at": t_new,
                "channels": [
                    {"channel_id": "UC_SHARED", "name": "Newer Cloud Name", "status": "ok", "monetized": True},
                    {"channel_id": "UC_CLOUD_ONLY", "name": "Cloud Only", "status": "ok", "monetized": True},
                ],
                "videos": [
                    {"id": "v_shared", "channel_id": "UC_SHARED", "view_count": 50000, "multiplier": 15.0},
                    {"id": "v_cloud", "channel_id": "UC_CLOUD_ONLY", "view_count": 80000, "multiplier": 60.0},
                ],
            }), encoding="utf-8")

            du.merge_json_with_remote("data.json", local_p, remote_p, dst_p, log)
            out = json.loads(dst_p.read_text(encoding="utf-8"))
            self.assertEqual(out["generated_at"], t_new)
            ch_by_id = {c["channel_id"]: c for c in out["channels"]}
            self.assertEqual(set(ch_by_id.keys()), {"UC_SHARED", "UC_LOCAL_ONLY", "UC_CLOUD_ONLY"})
            self.assertEqual(ch_by_id["UC_SHARED"]["name"], "Newer Cloud Name")
            self.assertEqual(out["video_count"], 3)
            self.assertEqual(out["x50_count"], 1)

    def test_merge_json_with_remote_timestamped_signals_never_regresses_to_stale_remote(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            log = io.StringIO()
            t_old = _iso_utc(-5)
            t_new = _iso_utc(-1)

            # Case A: Remote is strictly newer -> keep remote
            l1, r1, d1 = p / "l1.json", p / "r1.json", p / "d1.json"
            l1.write_text(json.dumps({"updated_at": t_old, "source": "local_stale"}), encoding="utf-8")
            r1.write_text(json.dumps({"updated_at": t_new, "source": "remote_fresh"}), encoding="utf-8")
            du.merge_json_with_remote("stage3_signals.json", l1, r1, d1, log)
            self.assertEqual(json.loads(d1.read_text(encoding="utf-8"))["source"], "remote_fresh")

            # Case B: Local is newer -> never regress to stale remote
            l2, r2, d2 = p / "l2.json", p / "r2.json", p / "d2.json"
            l2.write_text(json.dumps({"updated_at": t_new, "source": "local_fresh"}), encoding="utf-8")
            r2.write_text(json.dumps({"updated_at": t_old, "source": "remote_stale"}), encoding="utf-8")
            du.merge_json_with_remote("predicted_niches.json", l2, r2, d2, log)
            self.assertEqual(json.loads(d2.read_text(encoding="utf-8"))["source"], "local_fresh")

    def test_merge_json_with_remote_dict_cache_and_malformed_type_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            log = io.StringIO()
            lm, rm, dm = p / "lm.json", p / "rm.json", p / "dm.json"
            lm.write_text(json.dumps({"UC_1": {"monetized": True}, "UC_2": {"monetized": False}}), encoding="utf-8")
            rm.write_text(json.dumps({"UC_1": {"monetized": False}, "UC_3": {"monetized": True}}), encoding="utf-8")
            du.merge_json_with_remote("monetization_cache.json", lm, rm, dm, log)
            out = json.loads(dm.read_text(encoding="utf-8"))
            self.assertEqual(set(out.keys()), {"UC_1", "UC_2", "UC_3"})
            self.assertTrue(out["UC_1"]["monetized"])

            bad_l, bad_r, bad_d = p / "bad_l.json", p / "bad_r.json", p / "bad_d.json"
            bad_l.write_text(json.dumps({"not": "a list"}), encoding="utf-8")
            bad_r.write_text(json.dumps([]), encoding="utf-8")
            with self.assertRaises(ValueError):
                du.merge_json_with_remote("channels.json", bad_l, bad_r, bad_d, log)


if __name__ == "__main__":
    unittest.main(verbosity=2)
