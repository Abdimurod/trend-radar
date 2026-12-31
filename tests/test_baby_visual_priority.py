#!/usr/bin/env python3
"""Portable 0-API, 0-DB-write tests for Baby visual priority, retry queue ordering, retry age recomputation, and telegram_alerts.main()."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import discover
import format_scan as fs
import telegram_alerts as ta

TODAY = date.today()


class TestBabyVisualPriorityAndTelegram(unittest.TestCase):
    def test_quota_constants_preserved(self) -> None:
        self.assertEqual(fs.MAX_DAILY_ATTEMPTS, 12)
        self.assertEqual(fs.MAX_NEW_PER_DAY, 8)
        self.assertEqual(fs.MAX_NEW_EN_PER_DAY, 6)
        self.assertEqual(fs.MAX_NEW_NON_EN_PER_DAY, 2)
        self.assertEqual(fs.MAX_ARCHIVE_PER_DAY, 4)

    def test_baby_priority_and_22lang_rotation(self) -> None:
        d2 = (TODAY - timedelta(days=2)).isoformat()
        d3 = (TODAY - timedelta(days=3)).isoformat()
        d1 = (TODAY - timedelta(days=1)).isoformat()
        babies = [
            {"video_id": "b_old_slow", "channel_id": "c1", "channel_age_days": 25, "video_count": 6, "age_days": 2, "published_at": d2, "duration_min": 12, "view_count": 40000, "views_7d_velocity": 15000, "language": "English", "title": "Ancient Siege"},
            {"video_id": "b_young_many", "channel_id": "c2", "channel_age_days": 8, "video_count": 7, "age_days": 2, "published_at": d2, "duration_min": 12, "view_count": 90000, "views_7d_velocity": 45000, "language": "English", "title": "Medieval Castle"},
            {"video_id": "b_top_en_1", "channel_id": "c3", "channel_age_days": 6, "video_count": 2, "age_days": 2, "published_at": d2, "duration_min": 14, "view_count": 120000, "views_7d_velocity": 60000, "language": "English", "title": "Lost Submarine"},
            {"video_id": "b_top_en_2", "channel_id": "c4", "channel_age_days": 11, "video_count": 3, "age_days": 3, "published_at": d3, "duration_min": 11, "view_count": 95000, "views_7d_velocity": 31000, "language": "English", "title": "Deep Sea Mystery"},
            {"video_id": "b_ko_top", "channel_id": "c5", "channel_age_days": 5, "video_count": 2, "age_days": 2, "published_at": d2, "duration_min": 13, "view_count": 80000, "views_7d_velocity": 40000, "language": "ko", "title": "시베리아 야생 다큐"},
            {"video_id": "b_es_top", "channel_id": "c6", "channel_age_days": 9, "video_count": 1, "age_days": 2, "published_at": d2, "duration_min": 15, "view_count": 70000, "views_7d_velocity": 35000, "language": "es", "title": "Misterio Submarino"},
            {"video_id": "b_ja_top", "channel_id": "c7", "channel_age_days": 7, "video_count": 2, "age_days": 2, "published_at": d2, "duration_min": 15, "view_count": 65000, "views_7d_velocity": 32000, "language": "ja", "title": "深海の謎ドキュメンタリー"},
        ]
        regular_vids = [
            {"id": f"reg_en_{i}", "channel_id": f"rc_{i}", "language": "English", "category": "History", "duration": 700, "age_days": 3, "multiplier": 5.0, "view_count": 50000, "views_per_day": 15000, "title": f"Roman History Part {i}"}
            for i in range(6)
        ] + [
            {"id": f"arch_{i}", "channel_id": f"ac_{i}", "language": "English", "category": "History", "duration": 700, "age_days": 120, "view_count": 200000, "title": f"Lost Submarine Deep Sea Roman History {i}"}
            for i in range(6)
        ]
        history = [{"id": "old_ko_1", "language": "Korean", "field": "History", "date": d1, "model": "gemini-flash-lite-latest", "host": "none"}]

        batch = fs.choose({"videos": regular_vids}, history, baby_candidates=babies, today=TODAY)
        new_batch = [v for v in batch if (v.get("age_days") or 0) < 90]
        arch_batch = [v for v in batch if (v.get("age_days") or 0) >= 90]
        self.assertEqual(len(new_batch), 8)
        self.assertLessEqual(len(arch_batch), 4)
        self.assertLessEqual(len(batch), 12)
        en_ids = [v["id"] for v in new_batch if fs._is_english(v)]
        non_en_ids = [v["id"] for v in new_batch if not fs._is_english(v)]
        self.assertEqual(en_ids[:4], ["b_top_en_1", "b_top_en_2", "b_young_many", "b_old_slow"])
        self.assertEqual(set(non_en_ids), {"b_es_top", "b_ja_top"})

    def test_old_queued_non_baby_must_not_jump_ahead_of_fresh_baby(self) -> None:
        """Adverse regression guard (a31086e): old 889d/7030d/209d channels sitting in
        existing_queue must NOT jump ahead of fresh 0-14d, 1-4 video Baby candidates.
        Also verifies same-day (age_days=0) breakouts are eligible in _is_eligible_recent."""
        d2 = (TODAY - timedelta(days=2)).isoformat()
        old_queued = [
            {"id": "q_old_889", "channel_id": "UC_OLD_889", "language": "English", "category": "History", "duration": 720, "age_days": 3, "channel_age_days": 889, "multiplier": 9.0, "view_count": 90000, "views_per_day": 30000, "title": "Old Channel 889d Video", "old": False},
            {"id": "q_old_7030", "channel_id": "UC_OLD_7030", "language": "English", "category": "Science", "duration": 780, "age_days": 3, "channel_age_days": 7030, "multiplier": 8.0, "view_count": 80000, "views_per_day": 26000, "title": "Old Channel 7030d Video", "old": False},
            {"id": "q_old_209", "channel_id": "UC_OLD_209", "language": "English", "category": "History", "duration": 750, "age_days": 2, "channel_age_days": 209, "multiplier": 7.5, "view_count": 75000, "views_per_day": 37000, "title": "Old Channel 209d Video", "old": False},
        ]
        fresh_babies = [
            {"video_id": "b_fresh_1", "channel_id": "UC_BF1", "channel_age_days": 5, "video_count": 2, "age_days": 2, "published_at": d2, "duration_min": 13, "view_count": 110000, "views_7d_velocity": 55000, "language": "English", "title": "Fresh Baby Doc 1"},
            {"video_id": "b_fresh_2", "channel_id": "UC_BF2", "channel_age_days": 9, "video_count": 3, "age_days": 2, "published_at": d2, "duration_min": 12, "view_count": 95000, "views_7d_velocity": 47000, "language": "English", "title": "Fresh Baby Doc 2"},
        ]
        batch = fs.choose({"videos": old_queued}, [], existing_queue=old_queued, baby_candidates=fresh_babies, today=TODAY)
        new_ids = [v["id"] for v in batch if (v.get("age_days") or 0) < 90]
        self.assertEqual(new_ids[:2], ["b_fresh_1", "b_fresh_2"], f"Old queued items jumped ahead of Baby: {new_ids}")
        # Same-day (age_days=0) recent breakout must be eligible
        same_day_vid = {"id": "v_day0", "channel_id": "UC_D0", "language": "English", "category": "History", "duration": 600, "age_days": 0, "multiplier": 5.0, "view_count": 30000, "title": "Ancient Aqueduct Engineering"}
        self.assertTrue(fs._is_eligible_recent(same_day_vid))

    def test_scan_preserves_unpicked_valid_retry_when_8_fresh_babies_fill_batch(self) -> None:
        """Adverse test: 8 fresh Baby candidates (6 EN + 2 non-EN) fill today's batch first,
        while a still-valid older queued video is preserved in state['queue'] for the next scan,
        and expired or already-inspected queued items are dropped."""
        d2 = (TODAY - timedelta(days=2)).isoformat()
        d16 = (TODAY - timedelta(days=16)).isoformat()
        fresh_babies = [
            {"video_id": f"b_en_{i}", "channel_id": f"UC_BEN_{i}", "channel_age_days": 5 + i, "video_count": 2, "age_days": 2, "published_at": d2, "duration_min": 13, "view_count": 120000 - i * 5000, "views_7d_velocity": 55000 - i * 2000, "language": "English", "title": f"Fresh Baby EN {i}"}
            for i in range(6)
        ] + [
            {"video_id": "b_es_1", "channel_id": "UC_BES_1", "channel_age_days": 6, "video_count": 2, "age_days": 2, "published_at": d2, "duration_min": 14, "view_count": 90000, "views_7d_velocity": 45000, "language": "Spanish", "title": "Misterio Antiguo"},
            {"video_id": "b_ja_1", "channel_id": "UC_BJA_1", "channel_age_days": 7, "video_count": 2, "age_days": 2, "published_at": d2, "duration_min": 14, "view_count": 85000, "views_7d_velocity": 42000, "language": "Japanese", "title": "古代の謎"},
        ]
        queued_valid_old = {
            "id": "q_valid_old", "channel_id": "UC_QVAL", "language": "English", "category": "History",
            "duration": 720, "age_days": 4, "published_at": (TODAY - timedelta(days=4)).isoformat(),
            "channel_age_days": 300, "multiplier": 9.0, "view_count": 90000, "views_per_day": 22000,
            "title": "Still Valid Queued Documentary",
        }
        queued_expired = {
            "id": "q_expired_16d", "channel_id": "UC_QEXP", "language": "English", "category": "History",
            "duration": 720, "age_days": 16, "published_at": d16,
            "channel_age_days": 300, "multiplier": 9.0, "view_count": 90000, "views_per_day": 5600,
            "title": "Expired 16d Queued Documentary",
        }
        queued_checked = {
            "id": "q_already_done", "channel_id": "UC_QDONE", "language": "English", "category": "History",
            "duration": 720, "age_days": 3, "published_at": d2,
            "channel_age_days": 300, "multiplier": 9.0, "view_count": 90000, "views_per_day": 30000,
            "title": "Already Inspected Documentary",
        }
        data = {"videos": [queued_valid_old, queued_expired, queued_checked]}
        initial_state = {
            "date": (TODAY - timedelta(days=1)).isoformat(),
            "attempts_date": (TODAY - timedelta(days=1)).isoformat(),
            "attempts_used": 0,
            "history": [{"id": "q_already_done", "model": "gemini-flash-lite-latest", "host": "none", "field": "History", "date": (TODAY - timedelta(days=1)).isoformat()}],
            "checked_ids": ["q_already_done"],
            "rows": [],
            "queue": [
                {"id": "q_valid_old", "old": False, "queued_date": (TODAY - timedelta(days=1)).isoformat()},
                {"id": "q_expired_16d", "old": False, "queued_date": (TODAY - timedelta(days=1)).isoformat()},
                {"id": "q_already_done", "old": False, "queued_date": (TODAY - timedelta(days=1)).isoformat()},
            ],
            "pending": True,
        }

        inspected_ids: list[str] = []

        def fake_inspect(v, api_key, can_attempt, record_attempt, gemini_call=None):
            record_attempt()
            inspected_ids.append(v["id"])
            return {
                "id": v["id"], "cid": v.get("channel_id", ""), "field": v.get("category", "History"),
                "language": v.get("language", "English"), "model": "gemini-flash-lite-latest",
                "host": "none", "visual_style": "3D parchment map", "storytelling_mechanic": "timeline",
                "format_name": "3D Map", "opening": "Map zoom", "middle": "Timeline", "topic": v.get("title", ""),
            }, None

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            (td_path / "format_history_local.json").write_text(json.dumps(initial_state), encoding="utf-8")
            with mock.patch.object(fs, "inspect", side_effect=fake_inspect):
                res1 = fs.scan(data, td_path, today=TODAY, key="dummy-key", baby_candidates=fresh_babies)

            # 1) All 8 fresh Babies ran first (6 EN + 2 non-EN), within 12-attempt limit
            self.assertEqual(len(inspected_ids), 8)
            self.assertEqual(set(inspected_ids), {b["video_id"] for b in fresh_babies})
            self.assertEqual(res1["attempts_used"], 8)
            self.assertEqual(res1["attempts_limit"], 12)
            # 2) Still-valid older queued video is preserved in queue; expired & already-inspected are dropped!
            saved_q_ids = [q["id"] for q in res1.get("queue") or []]
            self.assertEqual(saved_q_ids, ["q_valid_old"])

            # 3) Next scan picks up the preserved older queued video cleanly
            inspected_ids.clear()
            with mock.patch.object(fs, "inspect", side_effect=fake_inspect):
                res2 = fs.scan(data, td_path, today=TODAY + timedelta(days=1), key="dummy-key", baby_candidates=[])
            self.assertEqual(inspected_ids, ["q_valid_old"])
            self.assertEqual(res2.get("queue"), [])

    def test_unknown_age_rejected_and_single_retry_age_recomputation(self) -> None:
        unknown = {
            "video_id": "v_no_age", "channel_id": "c_no_age", "channel_age_days": 5, "video_count": 2,
            "duration_min": 12, "view_count": 90000, "views_7d_velocity": 40000, "language": "English", "title": "Unknown Age",
        }
        norm = fs._normalize_baby_candidate(unknown, today=TODAY)
        self.assertIsNone(norm["age_days"])
        self.assertFalse(fs._is_eligible_baby(norm, today=TODAY))

        queued_day = TODAY - timedelta(days=2)
        q_4d = {
            "id": "v_queued_4d", "old": False, "channel_id": "c_queued_4d", "channel_age_days": 28,
            "video_count": 2, "duration": 720, "view_count": 80000, "views_7d_velocity": 20000,
            "age_days": 4, "queued_date": queued_day.isoformat(), "_is_baby_candidate": True,
        }
        kept_today = fs.choose({"videos": []}, [], existing_queue=[q_4d], today=TODAY)
        self.assertEqual(len(kept_today), 1)
        self.assertEqual(kept_today[0]["age_days"], 6)
        self.assertEqual(kept_today[0]["channel_age_days"], 30)
        # +1 day: channel_age_days=31 (>30d cap) -> dropped
        self.assertEqual(fs.choose({"videos": []}, [], existing_queue=[q_4d], today=TODAY + timedelta(days=1)), [])
        # +2 days with young channel: video age_days=8 (>7d cap) -> dropped
        q_ch10 = {**q_4d, "channel_age_days": 10}
        self.assertEqual(fs.choose({"videos": []}, [], existing_queue=[q_ch10], today=TODAY + timedelta(days=2)), [])

    def test_telegram_main_exact_pair_zero_thumbnail_api_and_poisoned_queue(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            (td_path / "logs").mkdir()
            (td_path / "alerts_sent.json").write_text("[]", encoding="utf-8")
            (td_path / "stage3_signals.json").write_text(json.dumps({
                "tracks": {
                    "early_baby": {
                        "status": "active",
                        "active": [{
                            "kind": "baby_channel", "channel_id": "UC_GOOD11111", "video_id": "VID_GOOD_01",
                            "faceless_status": "CONFIRMED", "model": "gemini-flash-lite-latest", "host": "none",
                        }],
                        "unverified": [{"kind": "baby_channel", "channel_id": "UC_UNV111111", "video_id": "VID_UNV_001", "faceless_status": "UNVERIFIED"}],
                        "archived": [],
                    }
                }
            }), encoding="utf-8")
            (td_path / "format_history_local.json").write_text(json.dumps({
                "history": [
                    {"id": "VID_GOOD_01", "model": "gemini-flash-lite-latest", "host": "none"},
                    {"id": "VID_REJ_001", "model": "gemini-flash-lite-latest", "host": "persistent"},
                ],
                "rows": [],
            }), encoding="utf-8")
            pred_payload = {
                "baby_early_22lang": [{
                    "channel_id": "UC_GOOD11111", "channel_name": "Good Baby Doc", "video_id": "VID_GOOD_01",
                    "title": "Deep Trench Mystery", "url": "https://www.youtube.com/watch?v=VID_GOOD_01",
                    "subs": 900, "video_count": 2, "view_count": 85000, "views_7d_velocity": 28000,
                    "duration_min": 14, "channel_age_days": 8, "age_days": 3, "language": "English",
                    "early_sparse_catalog": True, "faceless_status": "CONFIRMED",
                }],
                "pivot_breakouts": [],
            }
            (td_path / "predicted_niches.json").write_text(json.dumps(pred_payload), encoding="utf-8")
            (td_path / "logs" / "telegram_queue.json").write_text(json.dumps([
                {"key": "baby:UC_STALE9999", "video_id": "VID_STALE01", "msg": "🚀 STALE\n🔗 https://www.youtube.com/watch?v=VID_STALE01"},
                {"key": "baby:UC_REJ111111", "video_id": "VID_REJ_001", "msg": "🚀 REJ\n🔗 https://www.youtube.com/watch?v=VID_REJ_001"},
                {"key": "baby:UC_UNV111111", "video_id": "VID_UNV_001", "msg": "🚀 UNV\n🔗 https://www.youtube.com/watch?v=VID_UNV_001"},
                {"key": "baby:UC_GOOD11111", "video_id": "VID_GOOD_01", "msg": "🚀 SPOOFED\n🔗 https://www.youtube.com/watch?v=VID_UNCONF2"},
            ]), encoding="utf-8")

            sent_msgs: list[str] = []
            with mock.patch.object(ta, "BASE", td_path), \
                 mock.patch.object(ta, "SENT_PATH", td_path / "alerts_sent.json"), \
                 mock.patch.object(ta, "EARLY_OUT_PATH", td_path / "early_radar.json"), \
                 mock.patch.object(ta, "load_tg_config", return_value=("tok", "chat")), \
                 mock.patch.object(ta, "send_tg", side_effect=lambda t, c, m: (sent_msgs.append(m), True)[1]), \
                 mock.patch.object(discover, "load_gemini_key", return_value="fake-key"), \
                 mock.patch.object(discover, "ai_audit_faceless_channel", side_effect=AssertionError("No thumbnail API allowed")):
                rc = ta.main()
            self.assertEqual(rc, 0)
            self.assertEqual(len(sent_msgs), 1)
            self.assertIn("VID_GOOD_01", sent_msgs[0])
            self.assertEqual(json.loads((td_path / "logs" / "telegram_queue.json").read_text(encoding="utf-8")), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
