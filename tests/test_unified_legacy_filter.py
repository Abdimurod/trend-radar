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
    "real crime cam",
)

GENUINE_TRUE_CRIME = [
    {
        "id": "tc_ok_1", "channel_id": "c_tc1", "channel_name": "Cold Case Archive",
        "category": "True Crime", "language": "English", "duration": 900, "age_days": 3,
        "channel_age_days": 20, "channel_subs": 2000, "view_count": 90000, "views_per_day": 30000,
        "multiplier": 12.0, "title": "Animated Documentary: Unsolved Disappearance of 1924 Lighthouse Keepers",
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
    def test_5_real_channels_blocked_by_content_not_name_and_parity_with_js(self):
        # Verify NO hardcoded channel names exist in the regex!
        pat = ff.LEGACY_POLICE_BODYCAM_RE.pattern.lower()
        for name in ("red handed", "suspect tape", "bad cop", "crookstar", "real crime cam"):
            self.assertNotIn(name, pat)

        # Deterministic 5-channel police/bodycam fixture (does not drift with live data.json churn)
        matched_vids = []
        for idx, ch_name in enumerate(["Red Handed", "Suspect Tape", "Bad Cop", "Crookstar", "Real Crime Cam"], start=1):
            cid = f"UC_BAD_FIXTURE_{idx}"
            for j in range(3):
                matched_vids.append({
                    "id": f"bad_v_{idx}_{j}", "channel_id": cid, "channel_name": ch_name,
                    "category": "True Crime", "language": "English", "duration": 900, "age_days": 3,
                    "channel_age_days": 20, "channel_subs": 2000, "view_count": 90000, "views_per_day": 30000,
                    "multiplier": 9.0, "faceless_status": "CONFIRMED",
                    "title": f"Police Bodycam Arrest During Traffic Stop #{j + 1}",
                })
        legacy_cids = ff.screen_legacy_police_channels(matched_vids + GENUINE_TRUE_CRIME)
        target_cids = {v["channel_id"] for v in matched_vids}
        self.assertGreaterEqual(len(target_cids), 5)
        # All 5 channels MUST be caught strictly by video content screening
        self.assertTrue(target_cids.issubset(legacy_cids), f"Missing from content screen: {target_cids - legacy_cids}")

        for v in matched_vids:
            self.assertTrue(ff.is_legacy_police_or_bodycam(v, legacy_channel_ids=legacy_cids))

        # Telegram Early excludes all 5 bad channels, keeps animated/faceless True Crime
        tg_early = ta.detect_early_signals(matched_vids + GENUINE_TRUE_CRIME)
        tg_cids = {x["channel_id"] for x in tg_early}
        for bad_ch in TARGET_BAD_CHANNELS:
            self.assertFalse(any(bad_ch in (x.get("channel_name") or "").lower() for x in tg_early))
        self.assertEqual(tg_cids, {"c_tc1", "c_tc2", "c_tc3"})

        # Baby & Niche Explorer exclude all 5 bad channels, keep genuine True Crime
        baby = nd.detect_baby_early(matched_vids + GENUINE_TRUE_CRIME)
        self.assertEqual({x["channel_id"] for x in baby}, {"c_tc1", "c_tc2", "c_tc3"})

        ne = nd.build_niche_explorer(baby, [])
        self.assertEqual(ne["total_microniches"], 2)
        self.assertEqual(ne["strong_signal_count"], 0)

        # Genuine animated/faceless True Crime MUST pass all checks
        for v in GENUINE_TRUE_CRIME:
            self.assertFalse(ff.is_legacy_police_or_bodycam(v, legacy_channel_ids=legacy_cids))
            self.assertFalse(fs.is_legacy_excluded(v))
            self.assertTrue(s3._is_faceless_ok(v))

        # Python & JS parity check via real node execution
        if shutil.which("node"):
            idx = (WORKTREE / "index.html").read_text(encoding="utf-8")
            start = idx.index("const LEGACY_POLICE_BODYCAM_UI_RE =")
            end = idx.index("function channelWindowVideos(")
            js_src = idx[start:end]
            subset = [
                {"channel_id": v.get("channel_id"), "title": v.get("title"), "category": v.get("category")}
                for v in (matched_vids + GENUINE_TRUE_CRIME)
            ]
            js = f"""
{js_src}
const subset = {json.dumps(subset)};
const jsLegacy = screenLegacyPoliceChannels(subset);
const expected = {json.dumps(sorted(target_cids))};
for (const cid of expected) {{
  if (!jsLegacy.has(cid)) throw new Error('JS missed channel: ' + cid);
}}
for (const g of ['c_tc1', 'c_tc2', 'c_tc3']) {{
  if (jsLegacy.has(g)) throw new Error('JS false positive channel: ' + g);
}}
console.log('JS_CONTENT_SCREEN_PARITY_OK');
"""
            res = subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True)
            self.assertIn("JS_CONTENT_SCREEN_PARITY_OK", res.stdout)

    def test_group_picks_highest_outlier_90x_over_4x(self):
        v_4x = {
            "source": "pivot_14d", "channel_id": "ch_4x", "channel_name": "Ch4x",
            "language": "English", "video_id": "v4", "title": "How Lions Hunt at Night in 3D",
            "format_key": "wildlife_3d_map", "format_label": "Wildlife 3D Map",
            "format_source": "verified_visual", "priority_tier": "0-14d", "age_days": 2,
            "pivot_multiplier": 4.0, "views_7d_velocity": 90000, "views_per_sub": 5.0,
            "view_count": 180000, "faceless_status": "CONFIRMED",
        }
        v_90x = {
            "source": "pivot_14d", "channel_id": "ch_90x", "channel_name": "Ch90x",
            "language": "English", "video_id": "v90", "title": "How Cheetahs Sprint in 3D",
            "format_key": "wildlife_3d_map", "format_label": "Wildlife 3D Map",
            "format_source": "verified_visual", "priority_tier": "15-30d", "age_days": 10,
            "pivot_multiplier": 90.0, "views_7d_velocity": 12000, "views_per_sub": 50.0,
            "view_count": 120000, "faceless_status": "CONFIRMED",
        }
        ex = nd.build_niche_explorer([], [v_4x, v_90x])
        self.assertEqual(ex["total_microniches"], 1)
        self.assertEqual(ex["strong_signal_count"], 1)
        # 90x MUST beat 4x as primary representative even with lower raw velocity!
        self.assertEqual(ex["microniches"][0]["primary_video"]["channel_id"], "ch_90x")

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
