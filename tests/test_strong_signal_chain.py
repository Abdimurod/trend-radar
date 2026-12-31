#!/usr/bin/env python3
"""Portable 0-API, 0-DB-write tests for canonical format_key, strict STRONG_SIGNAL, anti-transitive clique, and same-scan main()."""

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

import format_scan as fs
import niche_discovery as nd
import niche_predictor as npred

VIS_A = {
    "id": "vidA0000001", "cid": "UC_A", "field": "History", "model": "gemini-flash-lite-latest", "host": "none",
    "age_days": 3, "old": False,
    "visual_style": "Dark parchment 3D map animation with glowing red route lines and archival photos",
    "storytelling_mechanic": "Chronological timeline countdown with zoom-in evidence board",
    "format_name": "3D Parchment Route Map",
    "opening": "Opens on dark parchment 3D map with red route line",
    "middle": "Midpoint zooms into glowing archival photo evidence board",
    "topic": "Ancient Roman aqueduct engineering",
}
VIS_B = {
    "id": "vidB0000002", "cid": "UC_B", "field": "History", "model": "gemini-flash-lite-latest", "host": "none",
    "age_days": 2, "old": False,
    "visual_style": "3D dark parchment map animation showing glowing red route arrows and vintage photographs",
    "storytelling_mechanic": "Timeline countdown reveal with zoomed archival evidence board",
    "format_name": "Parchment 3D Route Documentary",
    "opening": "Starts with vintage parchment 3D map route arrows",
    "middle": "Middle section reveals timeline countdown over archival board",
    "topic": "Ancient Roman aqueduct survival",
}
VIS_ARCHIVE = {**VIS_A, "id": "vidArch0099", "cid": "UC_OLD", "age_days": 140, "old": True}


class TestStrongSignalChain(unittest.TestCase):
    def test_canonical_format_strong_signal_and_adverse_blocks(self) -> None:
        cmap, clabels, existing = fs.build_canonical_format_index([VIS_A, VIS_B])
        self.assertEqual(cmap["vidA0000001"], cmap["vidB0000002"])
        self.assertTrue(cmap["vidA0000001"].startswith("fmt-"))
        self.assertEqual(existing, set())

        fmap = {vid: {"key": fk, "label": clabels[vid]} for vid, fk in cmap.items()}
        ch_a = {"channel_id": "UC_A", "channel_name": "MapVault", "video_id": "vidA0000001", "title": "How Ancient Roman Aqueducts Survived 2000 Years", "view_count": 120000, "views_7d_velocity": 40000, "views_per_sub": 15.0, "age_days": 3, "channel_age_days": 10, "duration_min": 14, "language": "English", "faceless_status": "CONFIRMED", "source": "baby_early"}
        ch_b = {"channel_id": "UC_B", "channel_name": "Chronicle3D", "video_id": "vidB0000002", "title": "Why Ancient Roman Aqueducts Still Work Today", "view_count": 95000, "views_7d_velocity": 31000, "views_per_sub": 12.0, "age_days": 2, "channel_age_days": 12, "duration_min": 13, "language": "English", "faceless_status": "CONFIRMED", "source": "baby_early"}
        fk_a, lbl_a, src_a = nd._extract_visual_format(ch_a, fmap)
        fk_b, lbl_b, src_b = nd._extract_visual_format(ch_b, fmap)
        item_a = {**ch_a, "format_key": fk_a, "format_label": lbl_a, "format_source": src_a}
        item_b = {**ch_b, "format_key": fk_b, "format_label": lbl_b, "format_source": src_b}

        res = nd.build_niche_explorer([item_a, item_b], [], existing_format_keys=existing)
        self.assertEqual(res["strong_signal_count"], 1)
        self.assertTrue(res["microniches"][0]["is_new_format"])

        # UNVERIFIED peer -> 0 STRONG
        self.assertEqual(nd.build_niche_explorer([item_a, {**item_b, "faceless_status": "UNVERIFIED"}], [], existing_format_keys=set())["strong_signal_count"], 0)
        # Different topic -> 0 STRONG
        self.assertEqual(nd.build_niche_explorer([item_a, {**item_b, "title": "Deep Sea Giant Squid Mystery"}], [], existing_format_keys=set())["strong_signal_count"], 0)
        # Archive-matched format -> EXISTING_FORMAT, is_new_format=False
        cmap_a, _, ex_a = fs.build_canonical_format_index([VIS_ARCHIVE, VIS_A, VIS_B])
        fk_arch = nd._normalize_format_key(cmap_a["vidA0000001"])
        res_a = nd.build_niche_explorer([{**item_a, "format_key": fk_arch}, {**item_b, "format_key": fk_arch}], [], existing_format_keys=ex_a)
        self.assertFalse(res_a["microniches"][0]["is_new_format"])
        self.assertEqual(res_a["microniches"][0]["format_novelty_status"], "EXISTING_FORMAT")

    def test_title_inferred_not_promoted_and_anti_transitive_clique(self) -> None:
        ti_videos = [
            {"id": "ti_v1", "channel_id": "UC_TI1", "channel_name": "TI1", "title": "Ancient Roman Aqueducts 3D Cutaway Simulation", "view_count": 90000, "duration": 720, "age_days": 3, "channel_age_days": 10, "channel_subs": 2000, "channel_video_count": 2, "views_per_sub": 45.0, "views_per_day": 30000.0, "language": "English", "category": "History", "faceless_status": "CONFIRMED", "format_key": "3d_cutaway_sim", "format_source": "title_inferred"},
            {"id": "ti_v2", "channel_id": "UC_TI2", "channel_name": "TI2", "title": "Ancient Roman Aqueducts 3D Cutaway Animation", "view_count": 85000, "duration": 700, "age_days": 2, "channel_age_days": 12, "channel_subs": 1800, "channel_video_count": 3, "views_per_sub": 47.0, "views_per_day": 42500.0, "language": "English", "category": "History", "faceless_status": "CONFIRMED", "format_key": "3d_cutaway_sim", "format_source": "title_inferred"},
        ]
        ti_babies = nd.detect_baby_early(ti_videos, format_map={})
        self.assertTrue(all(b["format_source"] == "title_inferred" for b in ti_babies))
        self.assertEqual(nd.build_niche_explorer(ti_babies, [], existing_format_keys=set())["strong_signal_count"], 0)

        vis_map = {"id": "vid_1_map3d", "cid": "UC_M1", "field": "History", "model": "gemini-flash-lite-latest", "host": "none", "age_days": 2, "old": False, "visual_style": "isometric bathymetric parchment terrain", "storytelling_mechanic": "chronological atlas contour", "format_name": "3D Map", "opening": "Opens on isometric bathymetric parchment terrain", "middle": "Midpoint zooms across chronological atlas contour", "topic": "Roman aqueducts"}
        vis_bridge = {"id": "vid_2_bridge", "cid": "UC_M2", "field": "History", "model": "gemini-flash-lite-latest", "host": "none", "age_days": 2, "old": False, "visual_style": "isometric bathymetric parchment terrain stickman whiteboard doodle sketch", "storytelling_mechanic": "chronological atlas contour satire banter punchline", "format_name": "Hybrid", "opening": "Opens with isometric terrain and stickman doodle", "middle": "Midpoint switches between atlas and satire banter", "topic": "Roman aqueducts"}
        vis_stick = {"id": "vid_3_stick", "cid": "UC_M3", "field": "History", "model": "gemini-flash-lite-latest", "host": "none", "age_days": 2, "old": False, "visual_style": "stickman whiteboard doodle sketch", "storytelling_mechanic": "satire banter punchline", "format_name": "Stickman", "opening": "Opens on minimalist stickman whiteboard doodle sketch", "middle": "Midpoint delivers comedic satire banter punchline", "topic": "Roman aqueducts"}
        self.assertTrue(fs.same_concrete_format(vis_map, vis_bridge))
        self.assertTrue(fs.same_concrete_format(vis_bridge, vis_stick))
        self.assertFalse(fs.same_concrete_format(vis_map, vis_stick))
        cmap_chain, _, _ = fs.build_canonical_format_index([vis_map, vis_bridge, vis_stick])
        self.assertNotEqual(cmap_chain["vid_1_map3d"], cmap_chain["vid_3_stick"])

    def test_niche_predictor_main_same_scan_recompute(self) -> None:
        today = date.today()
        today_iso = today.isoformat()
        d3_iso = (today - timedelta(days=3)).isoformat()
        d2_iso = (today - timedelta(days=2)).isoformat()
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            (td_path / "logs").mkdir()
            (td_path / "data.json").write_text(json.dumps({
                "generated_at": f"{today_iso}T16:00:00+00:00",
                "channels": [
                    {"channel_id": "UC_A", "name": "MapVault", "channel_age_days": 10, "subscriber_count": 3000, "video_count": 2, "language": "English"},
                    {"channel_id": "UC_B", "name": "Chronicle3D", "channel_age_days": 12, "subscriber_count": 2800, "video_count": 3, "language": "English"},
                ],
                "videos": [
                    {"id": "vidA0000001", "channel_id": "UC_A", "channel_name": "MapVault", "title": "How Ancient Roman Aqueducts Survived 2000 Years", "url": "https://www.youtube.com/watch?v=vidA0000001", "view_count": 120000, "duration": 840, "age_days": 3, "channel_age_days": 10, "channel_subs": 3000, "channel_video_count": 2, "views_per_sub": 40.0, "views_per_day": 40000.0, "multiplier": 12.0, "language": "English", "category": "History", "published_at": f"{d3_iso}T10:00:00Z"},
                    {"id": "vidB0000002", "channel_id": "UC_B", "channel_name": "Chronicle3D", "title": "Why Ancient Roman Aqueducts Still Work Today", "url": "https://www.youtube.com/watch?v=vidB0000002", "view_count": 95000, "duration": 780, "age_days": 2, "channel_age_days": 12, "channel_subs": 2800, "channel_video_count": 3, "views_per_sub": 33.9, "views_per_day": 47500.0, "multiplier": 10.5, "language": "English", "category": "History", "published_at": f"{d2_iso}T10:00:00Z"},
                ],
            }), encoding="utf-8")
            (td_path / "baby_breakouts.json").write_text(json.dumps({"channels": []}), encoding="utf-8")
            fake_scan = {"date": today_iso, "history": [VIS_A, VIS_B], "rows": [VIS_A, VIS_B], "references": [], "attempts_used": 2, "attempts_limit": 12, "queue": [], "stopped_reason": None}
            with mock.patch.object(npred, "BASE", td_path), \
                 mock.patch.object(fs, "scan", return_value=fake_scan), \
                 mock.patch("emerging.update", return_value={"date": today_iso, "rows": []}), \
                 mock.patch("invention.generate", return_value={"date": today_iso, "status": "ok", "ideas": []}), \
                 mock.patch("trends_budget.explore", return_value={}), \
                 mock.patch("analyzer.analyze_niche", side_effect=AssertionError("No live API allowed")), \
                 mock.patch("analyzer._load_serpapi_key", return_value=""):
                rc = npred.main()
            self.assertEqual(rc, 0)
            out = json.loads((td_path / "predicted_niches.json").read_text(encoding="utf-8"))
            self.assertEqual(out["summary"]["niche_explorer_strong"], 1)
            self.assertEqual(out["niche_explorer"]["strong_signal_count"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
