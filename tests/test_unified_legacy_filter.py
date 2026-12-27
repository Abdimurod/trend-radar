"""Offline tests for the unified Bodycam/police-footage filter across all 6 lists.

Tests the 4 real channels (Red Handed Arrests, The Suspect Tape, Bad Cop File, Crookstar)
plus genuine faceless True Crime examples, outlier-sorted deduplication, and real JS helper.
Zero API calls. Never modifies data.json.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

WORKTREE = Path(__file__).resolve().parent.parent
REAL_DB = Path(r"D:\MRDM2N\YT\trend-radar\data.json")
if str(WORKTREE) not in sys.path:
    sys.path.insert(0, str(WORKTREE))

import faceless_filter as ff
import format_scan as fs
import niche_discovery as nd
import stage3_signals as s3
import telegram_alerts as ta

TARGET_BAD_CHANNELS = (
    "red handed arrests",
    "the suspect tape",
    "bad cop file",
    "crookstar",
)

GENUINE_TRUE_CRIME = [
    {
        "id": "tc_ok_1", "channel_id": "c_tc1", "channel_name": "Cold Case Archive",
        "category": "True Crime", "language": "English", "duration": 900, "age_days": 3,
        "channel_age_days": 20, "channel_subs": 2000, "view_count": 90000, "views_per_day": 30000,
        "multiplier": 12.0, "title": "The Unsolved Disappearance of the 1924 Lighthouse Keepers",
        "faceless_status": "CONFIRMED",
    },
    {
        "id": "tc_ok_2", "channel_id": "c_tc2", "channel_name": "History Vault Files",
        "category": "True Crime", "language": "English", "duration": 1000, "age_days": 4,
        "channel_age_days": 15, "channel_subs": 1500, "view_count": 80000, "views_per_day": 20000,
        "multiplier": 9.5, "title": "The Biggest Art Heist in European History Explained",
        "faceless_status": "CONFIRMED",
    },
    {
        "id": "tc_ok_3", "channel_id": "c_tc3", "channel_name": "Chronicle Mystery",
        "category": "True Crime", "language": "English", "duration": 1200, "age_days": 5,
        "channel_age_days": 25, "channel_subs": 3000, "view_count": 100000, "views_per_day": 20000,
        "multiplier": 8.0, "title": "How Investigators Cracked a 1978 Cold Case Mystery",
        "faceless_status": "CONFIRMED",
    },
]


class TestUnifiedLegacyFilter(unittest.TestCase):
    def test_4_real_channels_blocked_and_genuine_true_crime_allowed(self):
        d = json.loads(REAL_DB.read_text(encoding="utf-8"))
        matched_vids = [
            v for v in d["videos"]
            if any(t in (v.get("channel_name") or "").lower() for t in TARGET_BAD_CHANNELS)
        ]
        self.assertGreaterEqual(len(matched_vids), 40)

        # Every single video of the 4 channels MUST be excluded by Python filter stack
        for v in matched_vids:
            self.assertTrue(ff.is_legacy_police_or_bodycam(v), f"Not blocked: {v.get('channel_name')} | {v.get('title')}")
            self.assertTrue(fs.is_legacy_excluded(v))
            self.assertFalse(s3._is_faceless_ok(v))

        # Telegram Early excludes all 4 bad channels, keeps genuine True Crime
        tg_early = ta.detect_early_signals(matched_vids + GENUINE_TRUE_CRIME)
        tg_cids = {x["channel_id"] for x in tg_early}
        for bad_ch in TARGET_BAD_CHANNELS:
            self.assertFalse(any(bad_ch in (x.get("channel_name") or "").lower() for x in tg_early))
        self.assertEqual(tg_cids, {"c_tc1", "c_tc2", "c_tc3"})

        # Baby & Niche Explorer exclude all 4 bad channels, keep genuine True Crime
        baby = nd.detect_baby_early(matched_vids + GENUINE_TRUE_CRIME)
        self.assertEqual({x["channel_id"] for x in baby}, {"c_tc1", "c_tc2", "c_tc3"})

        ne = nd.build_niche_explorer(baby, [])
        # Two crime_investigation + deep_lore_mystery items merge into 1 card; heist stays separate
        self.assertEqual(ne["total_microniches"], 2)
        self.assertEqual(ne["strong_signal_count"], 0)
        self.assertEqual(ne["microniches"][0]["primary_video"]["channel_id"], "c_tc2")  # 53.3x vps > 45.0x vps

        # Genuine True Crime examples MUST pass all checks
        for v in GENUINE_TRUE_CRIME:
            self.assertFalse(ff.is_legacy_police_or_bodycam(v), f"False positive on: {v['title']}")
            self.assertFalse(fs.is_legacy_excluded(v))
            self.assertTrue(s3._is_faceless_ok(v))

        # Verify real JS establishedOpportunityCategory() from index.html via node
        if shutil.which("node"):
            idx = (WORKTREE / "index.html").read_text(encoding="utf-8")
            start = idx.index("const LEGACY_POLICE_BODYCAM_UI_RE =")
            end = idx.index("function channelWindowVideos(")
            js_src = idx[start:end]
            payload = json.dumps({
                "bad": [{"channel_name": v.get("channel_name"), "title": v.get("title"), "category": v.get("category")} for v in matched_vids[:20]],
                "good": GENUINE_TRUE_CRIME,
            })
            js = f"""
{js_src}
const data = {payload};
for (const b of data.bad) {{
  if (!establishedOpportunityCategory(b)) throw new Error('JS failed to block: ' + b.channel_name + ' | ' + b.title);
}}
for (const g of data.good) {{
  if (establishedOpportunityCategory(g)) throw new Error('JS false positive: ' + g.title);
}}
console.log('JS_UNIFIED_FILTER_OK');
"""
            res = subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True)
            self.assertIn("JS_UNIFIED_FILTER_OK", res.stdout)

    def test_niche_explorer_sorts_by_outlier_and_never_fakes_verified_format(self):
        items = [
            {
                "source": "pivot_14d", "channel_id": "low_o", "channel_name": "LowOut",
                "language": "English", "video_id": "vo1", "title": "Ancient Roman Aqueduct Mystery",
                "format_key": "unclassified_longform", "format_label": "Unclassified Long-Form",
                "format_source": "title_inferred", "age_days": 4, "pivot_multiplier": 4.0,
                "views_7d_velocity": 10000, "views_per_sub": 5.0, "view_count": 40000,
                "faceless_status": "UNVERIFIED",
            },
            {
                "source": "pivot_14d", "channel_id": "hi_o", "channel_name": "HighOut",
                "language": "English", "video_id": "vo2", "title": "Ocean Shark Deep Sea Biology",
                "format_key": "unclassified_longform", "format_label": "Unclassified Long-Form",
                "format_source": "title_inferred", "age_days": 4, "pivot_multiplier": 25.0,
                "views_7d_velocity": 8000, "views_per_sub": 15.0, "view_count": 32000,
                "faceless_status": "UNVERIFIED",
            },
        ]
        ex = nd.build_niche_explorer([], items)
        self.assertEqual(ex["microniches"][0]["primary_video"]["channel_id"], "hi_o")
        self.assertEqual(ex["strong_signal_count"], 0)
        self.assertTrue(all(not m["format_confirmed"] for m in ex["microniches"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
