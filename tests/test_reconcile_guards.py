#!/usr/bin/env python3
"""Offline 0-API regression tests for reconciled audit.py, telegram_alerts.py, and niche_predictor.py."""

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

import audit
import discover
import format_scan as fs
import niche_predictor as npred
import telegram_alerts as ta


class TestReconciledLocalCode(unittest.TestCase):
    def test_audit_groups_medians_by_channel_id_not_duplicate_name(self) -> None:
        """Two distinct channels with the same channel_name must not collide in audit.py median calculation."""
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            data_p = td_path / "data.json"
            data_p.write_text(json.dumps({
                "videos": [
                    {"id": "v_ch1_a", "channel_id": "UC_CH1", "channel_name": "History Vault", "duration": 600, "view_count": 1000, "multiplier": 1.0},
                    {"id": "v_ch1_b", "channel_id": "UC_CH1", "channel_name": "History Vault", "duration": 600, "view_count": 1000, "multiplier": 1.0},
                    {"id": "v_ch2_a", "channel_id": "UC_CH2", "channel_name": "History Vault", "duration": 600, "view_count": 100000, "multiplier": 1.0},
                    {"id": "v_ch2_b", "channel_id": "UC_CH2", "channel_name": "History Vault", "duration": 600, "view_count": 100000, "multiplier": 1.0},
                ]
            }), encoding="utf-8")
            with mock.patch.object(audit, "DATA_PATH", data_p), \
                 mock.patch.object(audit, "pick_sample", return_value=[]), \
                 mock.patch.object(audit, "fetch_live_video", side_effect=AssertionError("No live lookup allowed")):
                rc = audit.main()
            self.assertEqual(rc, 0)

    def test_telegram_blocks_duplicate_videos_without_dropping_confirmed_baby(self) -> None:
        """Duplicate non-Baby alerts for the same video are blocked, while a confirmed Baby alert is NEVER dropped
        even if early:<vid> already appeared in the same run or in alerts_sent.json; exact (cid, vid) guard holds."""
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            (td_path / "logs").mkdir()
            # Suppose early:VID_PROMO01 was already sent on an earlier run before Baby visual confirmation!
            (td_path / "alerts_sent.json").write_text(json.dumps(["early:VID_PROMO01"]), encoding="utf-8")
            (td_path / "early_radar.json").write_text(json.dumps({
                "early_signals": [
                    {"video_id": "VID_BOTH001", "channel_id": "UC_BABY1111", "channel_name": "BabyBoth", "category": "History", "age_days": 2, "subs": 500, "views": 80000, "views_per_day": 40000, "duration_min": 12, "title": "Ancient Dam", "url": "https://www.youtube.com/watch?v=VID_BOTH001"},
                    {"video_id": "VID_DUP_E01", "channel_id": "UC_EARLY111", "channel_name": "EarlyDup", "category": "History", "age_days": 2, "subs": 500, "views": 50000, "views_per_day": 25000, "duration_min": 12, "title": "Deep Trench", "url": "https://www.youtube.com/watch?v=VID_DUP_E01"},
                    # Ineligible Baby (in stage3_active_baby_by_pair but fails Baby views/vel threshold) -> EARLY MUST NOT BE DROPPED!
                    {"video_id": "VID_INELIG1", "channel_id": "UC_INELIG11", "channel_name": "IneligBaby", "category": "History", "age_days": 2, "subs": 400, "views": 18000, "views_per_day": 4500, "duration_min": 11, "title": "Lost Bridge", "url": "https://www.youtube.com/watch?v=VID_INELIG1"},
                ],
                "niche_clusters": [
                    {"category": "History", "phrase": "deep trench", "channel_count": 2, "avg_views_per_day": 15000, "channels": ["EarlyDup", "PeerCh"], "examples": [{"video_id": "VID_DUP_E01", "title": "Deep Trench", "url": "https://www.youtube.com/watch?v=VID_DUP_E01", "channel_age_days": 30}]},
                ],
            }), encoding="utf-8")
            (td_path / "stage3_signals.json").write_text(json.dumps({
                "tracks": {
                    "early_baby": {
                        "status": "active",
                        "active": [
                            {"kind": "early_video", "video_id": "VID_BOTH001", "faceless_status": "CONFIRMED"},
                            {"kind": "early_video", "video_id": "VID_DUP_E01", "faceless_status": "CONFIRMED"},
                            {"kind": "early_video", "video_id": "VID_INELIG1", "faceless_status": "CONFIRMED"},
                            {"kind": "baby_channel", "channel_id": "UC_BABY1111", "video_id": "VID_BOTH001", "faceless_status": "CONFIRMED", "model": "gemini-flash-lite-latest", "host": "none"},
                            {"kind": "baby_channel", "channel_id": "UC_PROMO111", "video_id": "VID_PROMO01", "faceless_status": "CONFIRMED", "model": "gemini-flash-lite-latest", "host": "none"},
                            {"kind": "baby_channel", "channel_id": "UC_INELIG11", "video_id": "VID_INELIG1", "faceless_status": "CONFIRMED", "model": "gemini-flash-lite-latest", "host": "none"},
                        ],
                        "unverified": [],
                        "archived": [],
                    }
                }
            }), encoding="utf-8")
            (td_path / "format_history_local.json").write_text(json.dumps({
                "history": [
                    {"id": "VID_BOTH001", "model": "gemini-flash-lite-latest", "host": "none"},
                    {"id": "VID_PROMO01", "model": "gemini-flash-lite-latest", "host": "none"},
                    {"id": "VID_DUP_E01", "model": "gemini-flash-lite-latest", "host": "none"},
                    {"id": "VID_INELIG1", "model": "gemini-flash-lite-latest", "host": "none"},
                ],
                "rows": [],
            }), encoding="utf-8")
            (td_path / "predicted_niches.json").write_text(json.dumps({
                "baby_early_22lang": [
                    {"channel_id": "UC_BABY1111", "channel_name": "BabyBoth", "video_id": "VID_BOTH001", "title": "Ancient Dam", "url": "https://www.youtube.com/watch?v=VID_BOTH001", "subs": 500, "video_count": 2, "view_count": 80000, "views_7d_velocity": 40000, "duration_min": 12, "channel_age_days": 8, "age_days": 2, "language": "English", "faceless_status": "CONFIRMED"},
                    {"channel_id": "UC_PROMO111", "channel_name": "BabyPromo", "video_id": "VID_PROMO01", "title": "Lost City", "url": "https://www.youtube.com/watch?v=VID_PROMO01", "subs": 600, "video_count": 2, "view_count": 70000, "views_7d_velocity": 35000, "duration_min": 13, "channel_age_days": 7, "age_days": 2, "language": "English", "faceless_status": "CONFIRMED"},
                    # Fails Baby threshold (views<25000 & vel_7d<5000) -> Baby is NOT sendable, so EARLY for VID_INELIG1 MUST still be sent!
                    {"channel_id": "UC_INELIG11", "channel_name": "IneligBaby", "video_id": "VID_INELIG1", "title": "Lost Bridge", "url": "https://www.youtube.com/watch?v=VID_INELIG1", "subs": 400, "video_count": 2, "view_count": 18000, "views_7d_velocity": 4500, "duration_min": 11, "channel_age_days": 9, "age_days": 2, "language": "English", "faceless_status": "CONFIRMED"},
                    # Wrong video_id for UC_BABY1111 must be blocked by exact (cid, vid) guard!
                    {"channel_id": "UC_BABY1111", "channel_name": "BabyBoth", "video_id": "VID_WRONG99", "title": "Wrong Vid", "url": "https://www.youtube.com/watch?v=VID_WRONG99", "subs": 500, "video_count": 2, "view_count": 80000, "views_7d_velocity": 40000, "duration_min": 12, "channel_age_days": 8, "age_days": 2, "language": "English", "faceless_status": "CONFIRMED"},
                ],
                "pivot_breakouts": [],
            }), encoding="utf-8")

            sent_msgs: list[str] = []

            def _mock_thumb_audit(payload, _key):
                sv = payload.get("sample_vids") or []
                vids_in = {x[0] for x in sv if x}
                assert not (vids_in & {"VID_BOTH001", "VID_PROMO01"}), f"Baby alert must NOT call thumbnail audit: {vids_in}"
                return {"status": "CONFIRMED"}

            with mock.patch.object(ta, "BASE", td_path), \
                 mock.patch.object(ta, "SENT_PATH", td_path / "alerts_sent.json"), \
                 mock.patch.object(ta, "EARLY_OUT_PATH", td_path / "early_radar.json"), \
                 mock.patch.object(ta, "load_tg_config", return_value=("tok", "chat")), \
                 mock.patch.object(ta, "send_tg", side_effect=lambda t, c, m: (sent_msgs.append(m), True)[1]), \
                 mock.patch.object(discover, "load_gemini_key", return_value="fake-key"), \
                 mock.patch.object(discover, "ai_audit_faceless_channel", side_effect=_mock_thumb_audit):
                rc = ta.main()
            self.assertEqual(rc, 0)
            # Expected 4 alerts:
            # 1) early:VID_DUP_E01 sent once (cluster with same lead vid VID_DUP_E01 deduplicated!)
            # 2) early:VID_INELIG1 sent (because Baby for VID_INELIG1 was ineligible, EARLY was NOT lost!)
            # 3) baby:UC_BABY1111 (VID_BOTH001) sent as Baby (early:VID_BOTH001 yielded, no duplicate!)
            # 4) baby:UC_PROMO111 (VID_PROMO01) sent as Baby despite prior early:VID_PROMO01 in alerts_sent.json!
            # 5) VID_WRONG99 blocked by exact (cid, vid) guard!
            self.assertEqual(len(sent_msgs), 4, sent_msgs)
            self.assertEqual(sum(1 for m in sent_msgs if "VID_DUP_E01" in m), 1)
            self.assertEqual(sum(1 for m in sent_msgs if "VID_INELIG1" in m and "EARLY" in m), 1)
            self.assertEqual(sum(1 for m in sent_msgs if "VID_BOTH001" in m and "NEW BABY BREAKOUT" in m), 1)
            self.assertEqual(sum(1 for m in sent_msgs if "VID_PROMO01" in m and "NEW BABY BREAKOUT" in m), 1)
            self.assertFalse(any("VID_WRONG99" in m for m in sent_msgs))

    def test_niche_predictor_pivot_thumbnail_short_format_and_unknown_monetized_is_none(self) -> None:
        """niche_predictor pivot_breakouts keeps thumbnail, <=36 char format_tag, and preserves None when monetized is unknown."""
        today = date.today()
        today_iso = today.isoformat()
        fake_pivots = [
            {
                "video_id": "pivUnknown1",
                "url": "https://www.youtube.com/watch?v=pivUnknown1",
                "title": "How Ancient Aqueducts Worked",
                "view_count": 90000,
                "pivot_multiplier": 12.0,
                "format_label": "Ultra Long Documentary Format Label Exceeding Thirty Six Characters",
                "format_key": "fmt-long",
                "format_source": "verified_visual",
                "duration_min": 14,
                "age_days": 3,
                "views_7d_velocity": 30000,
                "views_per_sub": 15.0,
                "language": "English",
                "channel_id": "UC_PIV1",
                "channel_name": "Pivot Unknown Mon",
                "channel_age_days": 120,
                "subs": 4000,
                "category": "History",
                # monetized intentionally omitted -> must stay None, NOT False!
                "previous_topic_example": "Old Topic",
                "previous_views": 3000,
                "older_median_views": 3000,
                "older_vpd_median": 500,
                "comparison_basis": "same_age",
                "same_age_verified": True,
                "topic_novelty_pct": 90,
                "pivot_type": "topic_shift",
                "format_shifted": True,
                "faceless_status": "CONFIRMED",
                "faceless_note": "",
            },
            {
                "video_id": "pivMonTrue1",
                "url": "https://www.youtube.com/watch?v=pivMonTrue1",
                "title": "Deep Ocean Trench Mystery",
                "view_count": 80000,
                "pivot_multiplier": 11.0,
                "format_label": "3D Map",
                "format_key": "fmt-map",
                "format_source": "verified_visual",
                "duration_min": 12,
                "age_days": 2,
                "views_7d_velocity": 40000,
                "views_per_sub": 12.0,
                "language": "English",
                "channel_id": "UC_PIV2",
                "channel_name": "Pivot Mon True",
                "channel_age_days": 150,
                "subs": 5000,
                "category": "Science",
                "monetized": True,
                "previous_topic_example": "Old Topic",
                "previous_views": 2500,
                "older_median_views": 2500,
                "older_vpd_median": 400,
                "comparison_basis": "same_age",
                "same_age_verified": True,
                "topic_novelty_pct": 85,
                "pivot_type": "topic_shift",
                "format_shifted": False,
                "faceless_status": "CONFIRMED",
                "faceless_note": "",
            },
        ]
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            (td_path / "logs").mkdir()
            (td_path / "data.json").write_text(json.dumps({
                "generated_at": f"{today_iso}T10:00:00+00:00",
                "channels": [],
                "videos": [],
            }), encoding="utf-8")
            (td_path / "baby_breakouts.json").write_text(json.dumps({"channels": []}), encoding="utf-8")
            fake_scan = {"date": today_iso, "history": [], "rows": [], "references": [], "attempts_used": 0, "attempts_limit": 12, "queue": [], "stopped_reason": None}
            with mock.patch.object(npred, "BASE", td_path), \
                 mock.patch.object(fs, "scan", return_value=fake_scan), \
                 mock.patch("niche_discovery.detect_channel_pivots", return_value=fake_pivots), \
                 mock.patch("emerging.update", return_value={"date": today_iso, "rows": []}), \
                 mock.patch("invention.generate", return_value={"date": today_iso, "status": "ok", "ideas": []}), \
                 mock.patch("trends_budget.explore", return_value={}), \
                 mock.patch("analyzer._load_serpapi_key", return_value=""):
                rc = npred.main()
            self.assertEqual(rc, 0)
            out = json.loads((td_path / "predicted_niches.json").read_text(encoding="utf-8"))
            by_vid = {p["video_id"]: p for p in out["pivot_breakouts"]}
            self.assertEqual(by_vid["pivUnknown1"]["thumbnail"], "https://i.ytimg.com/vi/pivUnknown1/hqdefault.jpg")
            self.assertLessEqual(len(by_vid["pivUnknown1"]["format_tag"]), 36)
            self.assertTrue(by_vid["pivUnknown1"]["format_tag"].endswith("…"))
            self.assertIsNone(by_vid["pivUnknown1"]["monetized"])
            self.assertIs(by_vid["pivMonTrue1"]["monetized"], True)

    def test_daily_update_and_workflows_disable_auto_telegram_by_default(self) -> None:
        """Automatic Telegram sending is disabled by default on Windows (daily_update.py) and GitHub Actions (daily.yml),
        while search, visual inspection, Dashboard data, and sync continue running normally with 0 Telegram sends."""
        import os
        import daily_update as du

        wf_text = (REPO_ROOT / ".github" / "workflows" / "daily.yml").read_text(encoding="utf-8")
        self.assertIn('TREND_RADAR_ENABLE_TELEGRAM: "0"', wf_text)
        self.assertNotIn("telegram_alerts.py", wf_text)
        self.assertNotIn("tg_channel_watcher.py", wf_text)
        # Telegram code file itself is preserved (not deleted)
        self.assertTrue((REPO_ROOT / "telegram_alerts.py").exists())

        ran_steps: list[str] = []
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            (td_path / "logs").mkdir()
            env_without_tg = {k: v for k, v in os.environ.items() if k != "TREND_RADAR_ENABLE_TELEGRAM"}
            with mock.patch.dict(os.environ, env_without_tg, clear=True), \
                 mock.patch.object(du, "BASE_DIR", td_path), \
                 mock.patch.object(du, "LOG_PATH", td_path / "logs" / "daily_update.log"), \
                 mock.patch.object(du, "merge_cloud_channels_from_origin", return_value=0), \
                 mock.patch.object(du, "sync_cloud_rotation_states_from_origin", return_value={}), \
                 mock.patch.object(du, "sync_data_to_github", return_value=0), \
                 mock.patch.object(du, "run_step", side_effect=lambda label, cmd, fh, cwd=None: (ran_steps.append(label), 0)[1]), \
                 mock.patch.object(du.subprocess, "run", return_value=mock.Mock(returncode=0)):
                rc = du.main()
        self.assertEqual(rc, 0)
        for required_step in ("discover.py", "fetch.py", "baby_hunter.py", "niche_predictor.py", "early_radar_gen.py", "signal_provenance.py", "stage3_signals.py", "scan_report_gen.py"):
            self.assertIn(required_step, ran_steps)
        self.assertNotIn("telegram_alerts.py", ran_steps)
        self.assertNotIn("tg_channel_watcher.py", ran_steps)


if __name__ == "__main__":
    unittest.main(verbosity=2)
