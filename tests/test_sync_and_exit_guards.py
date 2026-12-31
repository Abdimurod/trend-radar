#!/usr/bin/env python3
"""Portable 0-API, 0-Git-push, 0-DB-write tests for daily_update sync merge helpers."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import daily_update as du


class TestSyncMergeHelpers(unittest.TestCase):
    def test_merge_channel_list_by_id_preserves_both_sides(self) -> None:
        local = [
            {"channel_id": "UC_1", "name": "Ch1 Local", "faceless_status": "CONFIRMED"},
            {"channel_id": "UC_2", "name": "Ch2 Local"},
        ]
        remote = [
            {"channel_id": "UC_1", "name": "Ch1 Remote"},
            {"channel_id": "UC_3", "name": "Ch3 Remote"},
        ]
        merged, _ = du.merge_channel_list_by_id(local, remote)
        by_id = {c["channel_id"]: c for c in merged}
        self.assertEqual(set(by_id.keys()), {"UC_1", "UC_2", "UC_3"})
        self.assertEqual(by_id["UC_1"]["faceless_status"], "CONFIRMED")

    def test_merge_video_list_by_id_dedupes_and_recomputes_counters(self) -> None:
        local = [
            {"id": "v1", "channel_id": "UC_1", "view_count": 50000, "multiplier": 12.0},
            {"id": "v2", "channel_id": "UC_2", "view_count": 90000, "multiplier": 55.0},
        ]
        remote = [
            {"id": "v1", "channel_id": "UC_1", "view_count": 40000, "multiplier": 10.0},
            {"id": "v3", "channel_id": "UC_3", "view_count": 30000, "multiplier": 6.0},
        ]
        merged, _ = du.merge_video_list_by_id(local, remote)
        self.assertEqual({v["id"] for v in merged}, {"v1", "v2", "v3"})
        payload = du.recompute_data_counters({
            "channels": [{"channel_id": "UC_1", "status": "ok", "monetized": True}],
            "videos": merged,
        })
        self.assertEqual(payload["video_count"], 3)
        self.assertEqual(payload["x5_count"], 3)
        self.assertEqual(payload["x10_count"], 2)
        self.assertEqual(payload["x50_count"], 1)

    def test_merge_rotation_state_advances_safely(self) -> None:
        local = {"offset": 120, "runs": 10, "total_queries": 800, "retry_queue": [["en", "English", "US", "History", "q1"]]}
        remote = {"offset": 140, "runs": 12, "total_queries": 800, "retry_queue": [["de", "German", "DE", "History", "q2"]]}
        merged, _ = du.merge_rotation_state(local, remote)
        self.assertGreaterEqual(merged["runs"], 12)
        qs = {r[4] for r in merged.get("retry_queue", [])}
        self.assertTrue({"q1", "q2"}.issubset(qs))


if __name__ == "__main__":
    unittest.main(verbosity=2)
