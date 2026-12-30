"""Offline unit & real-database regression tests for niche_discovery.py.

Zero external API calls. Never modifies D:\\MRDM2N\\YT\\trend-radar.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

WORKTREE = Path(__file__).resolve().parent.parent
REAL_BASE = Path(r"D:\MRDM2N\YT\trend-radar")

if str(WORKTREE) not in sys.path:
    sys.path.insert(0, str(WORKTREE))

import niche_discovery as nd


class TestRoundRobin22Lang(unittest.TestCase):
    def test_interleave_preserves_count_and_covers_all_22_langs(self):
        qb = json.loads((REAL_BASE / "query_bank.json").read_text(encoding="utf-8"))
        raw = [tuple(str(x) for x in r) for r in qb if isinstance(r, list) and len(r) == 5]
        rr = nd.interleave_queries_round_robin(raw)
        # Same exact query count => zero extra API quota / scan count
        self.assertEqual(len(rr), len(raw))
        # First 60 queries (one standard rotation batch) must cover ALL 22 languages!
        first_60_langs = {q[0] for q in rr[:60]}
        self.assertEqual(len(first_60_langs), 22, f"Expected 22 langs in first 60, got {len(first_60_langs)}: {sorted(first_60_langs)}")
        # Compare with old un-interleaved first 60
        old_first_60_langs = {q[0] for q in raw[:60]}
        self.assertGreater(len(first_60_langs), len(old_first_60_langs))


class TestBabyEarly(unittest.TestCase):
    def test_0_to_30d_cap_0_to_14d_priority_and_1_to_4_vids_kept(self):
        videos = [
            {
                "id": "v_old_ch", "channel_id": "c_32d", "channel_name": "Too Old",
                "channel_age_days": 32, "channel_subs": 100, "total_video_count": 3,
                "duration": 600, "view_count": 900000, "age_days": 5, "language": "English",
                "title": "Huge hit on 32d channel",
            },
            {
                "id": "v_short", "channel_id": "c_short", "channel_name": "Short Vid",
                "channel_age_days": 10, "channel_subs": 100, "total_video_count": 2,
                "duration": 300, "view_count": 500000, "age_days": 3, "language": "English",
                "title": "Too short 5m video",
            },
            {
                "id": "v_18d", "channel_id": "c_18d", "channel_name": "Mid Baby",
                "channel_age_days": 18, "channel_subs": 1000, "total_video_count": 10,
                "duration": 720, "view_count": 200000, "age_days": 4, "language": "Spanish",
                "title": "El secreto del océano profundo",
            },
            {
                "id": "v_9d_sparse", "channel_id": "c_9d", "channel_name": "Tiny New ES",
                "channel_age_days": 9, "channel_subs": 200, "total_video_count": 2,
                "duration": 600, "view_count": 60000, "age_days": 3, "language": "Japanese",
                "title": "深海の謎を3Dアニメーションで解説",
            },
        ]
        res = nd.detect_baby_early(videos)
        ids = [r["channel_id"] for r in res]
        self.assertNotIn("c_32d", ids)      # >30d rejected
        self.assertNotIn("c_short", ids)    # <8m rejected
        self.assertEqual(ids, ["c_9d", "c_18d"])  # 0-14d prioritized over 15-30d even with lower total views!
        self.assertTrue(res[0]["early_sparse_catalog"])  # 1-4 vids NOT rejected
        self.assertEqual(res[0]["faceless_status"], "UNVERIFIED")
        self.assertEqual(res[0]["views_7d_velocity"], 20000.0)
        self.assertEqual(res[0]["views_per_sub"], 300.0)

    def test_text_llm_guess_not_treated_as_verified_faceless(self):
        from datetime import datetime, timedelta, timezone
        recent_pub = (datetime.now(timezone.utc) - timedelta(days=3)).strftime("%Y-%m-%d")
        babies = [{
            "channel_id": "c_b1", "channel_name": "Guess Ch", "age_days": 10,
            "subs": 500, "video_count": 3, "top_video_views": 80000, "top_video_min": 12.0,
            "top_video_title": "Inside the Deep Trench", "top_video_url": "https://www.youtube.com/watch?v=abc123",
            "published_at": recent_pub, "faceless_verified": True,
        }]
        res = nd.detect_baby_early([], baby_breakouts=babies)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["faceless_status"], "UNVERIFIED")
        self.assertFalse(res[0]["faceless_verified"])


class TestChannelPivots(unittest.TestCase):
    def test_rejects_over_14d_and_same_niche_fake_pivots(self):
        videos = [
            # Fake pivot: both are collapse/disaster niche
            {"id": "p_old1", "channel_id": "c_civ", "channel_name": "CIVIL", "language": "English",
             "duration": 600, "view_count": 2000, "age_days": 40, "title": "CHINA BRIDGE COLLAPSE Explained"},
            {"id": "p_old2", "channel_id": "c_civ", "channel_name": "CIVIL", "language": "English",
             "duration": 600, "view_count": 3000, "age_days": 60, "title": "FLORIDA DAM COLLAPSE Disaster"},
            {"id": "p_new", "channel_id": "c_civ", "channel_name": "CIVIL", "language": "English",
             "duration": 600, "view_count": 90000, "age_days": 5, "title": "BROOKLYN TUNNEL COLLAPSE Investigation"},
            # Old outlier (>14d) must be excluded
            {"id": "o_old1", "channel_id": "c_old", "channel_name": "OldOut", "language": "English",
             "duration": 600, "view_count": 2000, "age_days": 50, "title": "Guitar lesson beginners"},
            {"id": "o_old2", "channel_id": "c_old", "channel_name": "OldOut", "language": "English",
             "duration": 600, "view_count": 2500, "age_days": 70, "title": "Piano chords practice"},
            {"id": "o_stale", "channel_id": "c_old", "channel_name": "OldOut", "language": "English",
             "duration": 600, "view_count": 120000, "age_days": 20, "title": "Deep Sea Submarine Mystery"},
            # Genuine multilingual <=14d pivot
            {"id": "g_old1", "channel_id": "c_es", "channel_name": "CanalES", "language": "Spanish",
             "duration": 700, "view_count": 3000, "age_days": 30, "title": "Recetas fáciles de cocina rápida"},
            {"id": "g_old2", "channel_id": "c_es", "channel_name": "CanalES", "language": "Spanish",
             "duration": 700, "view_count": 4000, "age_days": 50, "title": "Postres caseros en diez minutos"},
            {"id": "g_new", "channel_id": "c_es", "channel_name": "CanalES", "language": "Spanish",
             "duration": 700, "view_count": 60000, "age_days": 6, "title": "Colapso económico del imperio comercial"},
        ]
        pivs = nd.detect_channel_pivots(videos)
        cids = [p["channel_id"] for p in pivs]
        self.assertNotIn("c_civ", cids)
        self.assertNotIn("c_old", cids)
        self.assertEqual(cids, ["c_es"])
        self.assertEqual(pivs[0]["language"], "Spanish")
        self.assertLessEqual(pivs[0]["age_days"], 14)


class TestNicheExplorer(unittest.TestCase):
    def test_merges_only_1_and_2_dedupes_and_guards_old_formats(self):
        baby = [
            {
                "source": "data.json", "channel_id": "ch1", "channel_name": "One",
                "language": "English", "video_id": "v1", "title": "Inside the Submarine Cutaway 3D",
                "format_key": "3d_cutaway_sim", "format_label": "3D / Cutaway Simulation",
                "format_source": "verified_visual", "priority_tier": "0-14d", "age_days": 5,
                "views_7d_velocity": 12000, "views_per_sub": 15.0, "view_count": 60000,
                "faceless_status": "UNVERIFIED",
            },
            {
                "source": "data.json", "channel_id": "ch3", "channel_name": "Three",
                "language": "English", "video_id": "v3", "title": "Forgotten Arctic Expedition Survival",
                "format_key": "deep_lore_mystery", "format_label": "Deep Lore / Mystery File",
                "format_source": "title_inferred", "priority_tier": "15-30d", "age_days": 10,
                "views_7d_velocity": 5000, "views_per_sub": 8.0, "view_count": 50000,
                "faceless_status": "UNVERIFIED",
            },
        ]
        pivots = [
            {
                "source": "pivot_14d", "channel_id": "ch2", "channel_name": "Two",
                "language": "Spanish", "video_id": "v2", "title": "Inside the Submarine Cutaway 3D Explained",
                "format_key": "3d_cutaway_sim", "format_label": "3D / Cutaway Simulation",
                "format_source": "verified_visual", "age_days": 4,
                "views_7d_velocity": 20000, "views_per_sub": 25.0, "view_count": 80000,
                "faceless_status": "UNVERIFIED",
            },
        ]
        ex_unv = nd.build_niche_explorer(baby, pivots, existing_format_keys={"3d_cutaway_sim"})
        # 2 UNVERIFIED channels must NEVER produce STRONG_SIGNAL!
        self.assertEqual(ex_unv["total_microniches"], 2)
        self.assertEqual(ex_unv["strong_signal_count"], 0)
        self.assertEqual(ex_unv["early_candidate_count"], 2)

        # When both independent channels are CONFIRMED + verified_visual, they produce 1 STRONG_SIGNAL
        baby_conf = [{**baby[0], "faceless_status": "CONFIRMED"}, baby[1]]
        pivots_conf = [{**pivots[0], "faceless_status": "CONFIRMED"}]
        ex = nd.build_niche_explorer(baby_conf, pivots_conf, existing_format_keys={"3d_cutaway_sim"})
        self.assertEqual(ex["total_microniches"], 2)
        self.assertEqual(ex["strong_signal_count"], 1)
        self.assertEqual(ex["early_candidate_count"], 1)
        strong = next(m for m in ex["microniches"] if m["signal_tier"] == "STRONG_SIGNAL")
        self.assertEqual(strong["independent_channel_count"], 2)
        self.assertEqual(strong["primary_video"]["channel_id"], "ch2")  # higher velocity wins
        self.assertEqual(strong["format_novelty_status"], "EXISTING_FORMAT")
        self.assertFalse(strong["is_new_format"])
        self.assertFalse(strong["faceless_unverified"])


    def test_video_older_than_7d_not_early(self):
        videos = [
            {
                "id": "v_10d", "channel_id": "c_new_oldvid", "channel_name": "NewCh OldVid",
                "channel_age_days": 20, "channel_subs": 300, "total_video_count": 3,
                "duration": 600, "view_count": 150000, "age_days": 10, "language": "English",
                "title": "10 day old video must NOT be EARLY",
            },
            {
                "id": "v_5d", "channel_id": "c_new_fresh", "channel_name": "NewCh Fresh",
                "channel_age_days": 20, "channel_subs": 300, "total_video_count": 2,
                "duration": 600, "view_count": 50000, "age_days": 5, "language": "Spanish",
                "title": "Video fresco de 5 días",
            },
        ]
        res = nd.detect_baby_early(videos)
        self.assertEqual([r["channel_id"] for r in res], ["c_new_fresh"])
        self.assertTrue(res[0]["early_sparse_catalog"])

    def test_low_view_videos_never_strong_signal_and_unknown_format_unverified(self):
        baby = [
            {
                "source": "data.json", "channel_id": "low1", "channel_name": "Low One",
                "language": "English", "video_id": "lv1", "title": "Inside the Submarine Cutaway 3D",
                "format_key": "3d_cutaway_sim", "format_label": "3D / Cutaway Simulation",
                "format_source": "title_inferred", "priority_tier": "0-14d", "age_days": 2,
                "views_7d_velocity": 0.5, "views_per_sub": 0.01, "view_count": 1,
                "faceless_status": "UNVERIFIED",
            },
            {
                "source": "data.json", "channel_id": "unk1", "channel_name": "Unk One",
                "language": "English", "video_id": "uv1", "title": "Random Mystery Story Alpha",
                "format_key": "unclassified_longform", "format_label": "Unclassified Long-Form",
                "format_source": "title_inferred", "priority_tier": "0-14d", "age_days": 2,
                "views_7d_velocity": 25000, "views_per_sub": 50.0, "view_count": 50000,
                "faceless_status": "CONFIRMED",
            },
        ]
        pivots = [
            {
                "source": "pivot_14d", "channel_id": "low2", "channel_name": "Low Two",
                "language": "Spanish", "video_id": "lv2", "title": "Inside the Submarine Cutaway 3D Explained",
                "format_key": "3d_cutaway_sim", "format_label": "3D / Cutaway Simulation",
                "format_source": "title_inferred", "age_days": 3,
                "views_7d_velocity": 0.3, "views_per_sub": 0.01, "view_count": 1,
                "faceless_status": "UNVERIFIED",
            },
            {
                "source": "pivot_14d", "channel_id": "unk2", "channel_name": "Unk Two",
                "language": "French", "video_id": "uv2", "title": "Random Mystery Story Alpha Beta",
                "format_key": "unclassified_longform", "format_label": "Unclassified Long-Form",
                "format_source": "title_inferred", "age_days": 3,
                "views_7d_velocity": 30000, "views_per_sub": 40.0, "view_count": 90000,
                "faceless_status": "CONFIRMED",
            },
        ]
        ex = nd.build_niche_explorer(baby, pivots)
        # Neither 1-view pair nor unclassified_longform pair may be STRONG_SIGNAL!
        self.assertEqual(ex["strong_signal_count"], 0)
        for m in ex["microniches"]:
            self.assertEqual(m["signal_tier"], "EARLY")
            if m["format_key"] == "unclassified_longform":
                self.assertEqual(m["format_novelty_status"], "FORMAT_UNVERIFIED")
                self.assertFalse(m["format_confirmed"])

    def test_fair_rotation_late_offsets_and_retry_cap_60(self):
        qb = json.loads((REAL_BASE / "query_bank.json").read_text(encoding="utf-8"))
        raw = [tuple(str(x) for x in r) for r in qb if isinstance(r, list) and len(r) == 5]
        # 60 failed retries in queue MUST NOT starve fresh queries!
        fake_retries = [[q[0], q[1], q[2], q[3], f"retry_{i}_{q[4]}"] for i, q in enumerate(raw[:60])]
        for off in (0, 220, 440, 660):
            sel, rem, next_off = nd.select_fair_rotation_batch(raw, 60, offset=off, retry_queue=fake_retries, max_retry_ratio=0.25)
            self.assertEqual(len(sel), 60)
            taken_retries = len(fake_retries) - len(rem)
            self.assertLessEqual(taken_retries, 15, f"Retries exceeded 25% cap at offset={off}: {taken_retries}")
            fresh_sel = [q for q in sel if not q[4].startswith("retry_")]
            self.assertGreaterEqual(len(fresh_sel), 45)
            # Every single rotation slice (even late offsets!) covers ALL 22 languages!
            self.assertEqual(len({q[0] for q in fresh_sel}), 22, f"Missing languages at offset={off}")
            self.assertGreater(next_off, off)

    def test_baby_picks_80k_over_12k_regardless_of_order(self):
        v12 = {
            "id": "v12", "channel_id": "c_same", "channel_name": "SameCh",
            "channel_age_days": 10, "channel_subs": 500, "total_video_count": 3,
            "duration": 600, "view_count": 12000, "age_days": 3, "language": "English",
            "title": "Video 12K",
        }
        v80 = {
            "id": "v80", "channel_id": "c_same", "channel_name": "SameCh",
            "channel_age_days": 10, "channel_subs": 500, "total_video_count": 3,
            "duration": 600, "view_count": 80000, "age_days": 3, "language": "English",
            "title": "Video 80K",
        }
        r1 = nd.detect_baby_early([v12, v80])
        r2 = nd.detect_baby_early([v80, v12])
        self.assertEqual(r1[0]["video_id"], "v80")
        self.assertEqual(r2[0]["video_id"], "v80")
        # Also verify baby_hunter.py uses best_by_ch (no first-seen bug!)
        bh = (WORKTREE / "baby_hunter.py").read_text(encoding="utf-8")
        self.assertIn("best_by_ch", bh)
        self.assertNotIn("cid in seen_ch", bh)

    def test_title_inferred_3d_not_strong_signal_only_verified_visual(self):
        inferred_baby = [{
            "source": "data.json", "channel_id": "i1", "channel_name": "I1",
            "language": "English", "video_id": "iv1", "title": "Submarine Cutaway 3D",
            "format_key": "3d_cutaway_sim", "format_label": "3D / Cutaway Simulation",
            "format_source": "title_inferred", "priority_tier": "0-14d", "age_days": 2,
            "views_7d_velocity": 25000, "views_per_sub": 50.0, "view_count": 50000,
            "faceless_status": "CONFIRMED",
        }]
        inferred_pivot = [{
            "source": "pivot_14d", "channel_id": "i2", "channel_name": "I2",
            "language": "Spanish", "video_id": "iv2", "title": "Submarine Cutaway 3D Explained",
            "format_key": "3d_cutaway_sim", "format_label": "3D / Cutaway Simulation",
            "format_source": "title_inferred", "age_days": 2,
            "views_7d_velocity": 30000, "views_per_sub": 60.0, "view_count": 60000,
            "faceless_status": "CONFIRMED",
        }]
        ex_inf = nd.build_niche_explorer(inferred_baby, inferred_pivot)
        self.assertEqual(ex_inf["strong_signal_count"], 0)
        self.assertEqual(ex_inf["microniches"][0]["signal_tier"], "EARLY")

        # 1 verified_visual + 1 title_inferred MUST ALSO stay EARLY (NOT STRONG_SIGNAL!)
        ex_mix = nd.build_niche_explorer(
            [{**inferred_baby[0], "format_source": "verified_visual"}],
            inferred_pivot,
        )
        self.assertEqual(ex_mix["strong_signal_count"], 0)
        self.assertEqual(ex_mix["microniches"][0]["signal_tier"], "EARLY")
        self.assertEqual(ex_mix["microniches"][0]["qualified_breakout_count"], 1)

        # When BOTH have real verified_visual format evidence -> STRONG_SIGNAL!
        ver_baby = [{**inferred_baby[0], "format_source": "verified_visual"}]
        ver_pivot = [{**inferred_pivot[0], "format_source": "verified_visual"}]
        ex_ver = nd.build_niche_explorer(ver_baby, ver_pivot)
        self.assertEqual(ex_ver["strong_signal_count"], 1)
        self.assertEqual(ex_ver["microniches"][0]["signal_tier"], "STRONG_SIGNAL")

    def test_fast_7d_and_ui_wiring(self):
        du = (WORKTREE / "daily_update.py").read_text(encoding="utf-8")
        fast_block = du.split('"discover.py (fast-7d)"', 1)[1].split("run_step(", 1)[0]
        self.assertNotIn('"fast_query_bank.json"', fast_block)
        self.assertNotIn('"--langs"', fast_block)
        self.assertIn('"query_bank.json"', fast_block)
        self.assertIn('"--fresh-min-vpd"', fast_block)
        disc = (WORKTREE / "discover.py").read_text(encoding="utf-8")
        self.assertIn("--fresh-min-vpd", disc)
        self.assertIn("if views_val < min_views and not seed_vpd_ok:", disc)
        # Ensure now_utc is defined BEFORE videos_filter uses it!
        self.assertLess(disc.index("now_utc = datetime.now(timezone.utc)"), disc.index("age_days_f = max(1.0, (now_utc - pub_dt)"))
        idx = (WORKTREE / "index.html").read_text(encoding="utf-8")
        self.assertIn("d.niche_explorer", idx)
        self.assertIn("p.comparison_basis", idx)
        self.assertIn("Faceless UNVERIFIED", idx)
        bh = (WORKTREE / "baby_hunter.py").read_text(encoding="utf-8")
        self.assertIn('qb_path = BASE / "query_bank.json"', bh)


    def test_baby_tg_stage3_wired_and_no_30_pivot_cap(self):
        s3 = (WORKTREE / "stage3_signals.py").read_text(encoding="utf-8")
        self.assertIn('baby_22 = (predicted or {}).get("baby_early_22lang")', s3)
        tg = (WORKTREE / "telegram_alerts.py").read_text(encoding="utf-8")
        self.assertIn('baby_22 = pred_data_cache.get("baby_early_22lang")', tg)
        np_src = (WORKTREE / "niche_predictor.py").read_text(encoding="utf-8")
        self.assertNotIn('"pivot_breakouts": pivot_breakouts[:30]', np_src)
        idx = (WORKTREE / "index.html").read_text(encoding="utf-8")
        self.assertIn("PIVOT_PAGE_SIZE = 24", idx)
        self.assertIn("__pivotPage", idx)

    def test_niche_explorer_excludes_legacy_bodycam_and_dedupes_similar_titles(self):
        baby = [
            {
                "source": "data.json", "channel_id": "bc1", "channel_name": "Declassified Cam",
                "language": "English", "category": "Bodycam", "video_id": "bv1",
                "title": "Officers Traumatized By the Worst Oklahoma Stop",
                "format_key": "unclassified_longform", "format_label": "Unclassified Long-Form",
                "format_source": "title_inferred", "priority_tier": "0-14d", "age_days": 2,
                "views_7d_velocity": 100000, "views_per_sub": 100.0, "view_count": 200000,
                "faceless_status": "UNVERIFIED",
            },
            {
                "source": "data.json", "channel_id": "t1", "channel_name": "Globe One",
                "language": "English", "category": "Science & Space", "video_id": "tv1",
                "title": "The Terrifying Side Effect Of Time Travel Nobody Knows",
                "format_key": "whatif_timejump", "format_label": "What-If / Time-Jump",
                "format_source": "title_inferred", "priority_tier": "0-14d", "age_days": 3,
                "views_7d_velocity": 50000, "views_per_sub": 50.0, "view_count": 150000,
                "faceless_status": "CONFIRMED",
            },
        ]
        pivots = [
            {
                "source": "pivot_14d", "channel_id": "t2", "channel_name": "Back Times",
                "language": "English", "category": "Science & Space", "video_id": "tv2",
                "title": "Terrifying Side Effect Of Time Travel Explained",
                "format_key": "whatif_timejump", "format_label": "What-If / Time-Jump",
                "format_source": "title_inferred", "age_days": 2,
                "views_7d_velocity": 80000, "views_per_sub": 60.0, "view_count": 160000,
                "faceless_status": "UNVERIFIED",
            },
        ]
        ex = nd.build_niche_explorer(baby, pivots)
        # Bodycam excluded, two similar time-travel titles merged into ONE card, title_inferred => EARLY
        self.assertEqual(ex["legacy_excluded_count"], 1)
        self.assertEqual(ex["total_microniches"], 1)
        self.assertEqual(ex["strong_signal_count"], 0)
        self.assertEqual(ex["microniches"][0]["independent_channel_count"], 2)
        self.assertEqual(ex["microniches"][0]["primary_video"]["channel_id"], "t2")


    def test_empty_baby_22_does_not_fallback_and_lions_cheetahs_merge(self):
        import stage3_signals as s3
        import tempfile

        # 1. baby_early_22lang=[] MUST NOT fall back to legacy 35-day baby_breakouts.json
        with tempfile.TemporaryDirectory() as td:
            seen_p = Path(td) / "seen.json"
            legacy_baby = {"channels": [{
                "channel_id": "legacy34", "channel_name": "Old34", "age_days": 34,
                "top_video_min": 12.0, "top_video_views": 90000, "top_video_title": "Old 34d video",
                "faceless_status": "CONFIRMED",
            }]}
            out_empty = s3.evaluate_tracks(
                early={"early_signals": []},
                baby=legacy_baby,
                predicted={"baby_early_22lang": []},
                seen_path=seen_p,
                seed_baseline=False,
                persist=False,
            )
            self.assertEqual(out_empty["tracks"]["early_baby"]["active_count"], 0)

        # 2. Spanish 80K Baby passes Stage3 while 34-day-old channel is rejected
        with tempfile.TemporaryDirectory() as td:
            seen_p = Path(td) / "seen.json"
            es_baby = {
                "channel_id": "es80", "channel_name": "Canal Es", "language": "Spanish",
                "channel_age_days": 12, "age_days": 3, "duration_min": 10.0,
                "view_count": 80000, "views_7d_velocity": 26667.0, "subs": 500, "video_count": 2,
                "early_sparse_catalog": True, "title": "El secreto del océano",
                "url": "https://www.youtube.com/watch?v=esvid80k001", "faceless_status": "CONFIRMED",
            }
            old_34 = {
                "channel_id": "old34", "channel_name": "Old 34d", "language": "English",
                "channel_age_days": 34, "age_days": 3, "duration_min": 10.0,
                "view_count": 120000, "views_7d_velocity": 40000.0, "subs": 500, "video_count": 5,
                "title": "Too old channel", "url": "https://www.youtube.com/watch?v=oldvid34001",
                "faceless_status": "CONFIRMED",
            }
            out_es = s3.evaluate_tracks(
                early={"early_signals": []},
                baby={"channels": []},
                predicted={"baby_early_22lang": [es_baby, old_34]},
                seen_path=seen_p,
                seed_baseline=False,
                persist=False,
            )
            active_cids = [x["channel_id"] for x in out_es["tracks"]["early_baby"]["active"]]
            self.assertEqual(active_cids, ["es80"])

        # 3. Early Telegram detect_early_signals allows Spanish (22 languages, not EN-only)
        import telegram_alerts as ta
        es_vids = [{
            "id": "esvid80k001", "title": "El secreto del océano", "channel_id": "es80",
            "channel_name": "Canal Es", "language": "Spanish", "duration": 600,
            "age_days": 3, "channel_subs": 500, "views_per_day": 26667, "view_count": 80000,
            "faceless_status": "CONFIRMED",
        }]
        self.assertEqual(len(ta.detect_early_signals(es_vids)), 1)
        self.assertEqual(ta.detect_early_signals(es_vids)[0]["language"], "Spanish")

        # 4. Lions & Cheetahs sharing the same concrete verified_visual format collapse into 1 card
        lions = {
            "source": "data.json", "channel_id": "wl1", "channel_name": "SavannaOne",
            "language": "English", "video_id": "lv_lions", "title": "How Lions Hunt at Night in 3D",
            "format_key": "wildlife_3d_map", "format_label": "Wildlife 3D Map",
            "format_source": "verified_visual", "priority_tier": "0-14d", "age_days": 3,
            "views_7d_velocity": 20000, "views_per_sub": 20.0, "view_count": 60000,
            "faceless_status": "CONFIRMED",
        }
        cheetahs = {
            "source": "pivot_14d", "channel_id": "wl2", "channel_name": "SavannaTwo",
            "language": "Spanish", "video_id": "lv_cheetahs", "title": "How Cheetahs Sprint in 3D",
            "format_key": "wildlife_3d_map", "format_label": "Wildlife 3D Map",
            "format_source": "verified_visual", "age_days": 2,
            "views_7d_velocity": 35000, "views_per_sub": 30.0, "view_count": 70000,
            "faceless_status": "CONFIRMED",
        }
        ex_wl = nd.build_niche_explorer([lions], [cheetahs])
        self.assertEqual(ex_wl["total_microniches"], 1)
        self.assertEqual(ex_wl["strong_signal_count"], 1)
        self.assertEqual(ex_wl["microniches"][0]["independent_channel_count"], 2)
        self.assertEqual(len(ex_wl["microniches"][0]["topics_seen"]), 2)

        # 4b. Roman bridges & Ocean sharks BOTH in 3D MUST stay 2 separate cards (NO STRONG_SIGNAL!)
        roman_bridge = {
            "source": "data.json", "channel_id": "rb1", "channel_name": "Rome3D",
            "language": "English", "video_id": "rv_bridge", "title": "How Roman Bridges Were Built in 3D",
            "format_key": "3d_cutaway_sim", "format_label": "3D / Cutaway Simulation",
            "format_source": "verified_visual", "priority_tier": "0-14d", "age_days": 3,
            "views_7d_velocity": 25000, "views_per_sub": 25.0, "view_count": 75000,
            "faceless_status": "CONFIRMED",
        }
        ocean_shark = {
            "source": "pivot_14d", "channel_id": "os1", "channel_name": "Shark3D",
            "language": "English", "video_id": "ov_shark", "title": "How Ocean Sharks Hunt in 3D",
            "format_key": "3d_cutaway_sim", "format_label": "3D / Cutaway Simulation",
            "format_source": "verified_visual", "age_days": 2,
            "views_7d_velocity": 30000, "views_per_sub": 30.0, "view_count": 60000,
            "faceless_status": "CONFIRMED",
        }
        ex_diff = nd.build_niche_explorer([roman_bridge], [ocean_shark])
        self.assertEqual(ex_diff["total_microniches"], 2)
        self.assertEqual(ex_diff["strong_signal_count"], 0)
        self.assertTrue(all(m["signal_tier"] == "EARLY" for m in ex_diff["microniches"]))

        # 5. Real JS renderBabyCard() check via node (if installed)
        import shutil, subprocess
        if shutil.which("node"):
            idx = (WORKTREE / "index.html").read_text(encoding="utf-8")
            start = idx.index("const renderBabyCard = (b) => {")
            end = idx.index("const renderEarlyCard = (ev) => {")
            fn_src = idx[start:end]
            js = f"""
const _decEnt = s => String(s || '');
const escapeHtml = s => String(s || '');
const fmtNum = n => String(n);
{fn_src}
const html = renderBabyCard({{
  channel_id: 'es80', channel_name: 'Canal Es', language: 'Spanish',
  channel_age_days: 12, age_days: 3, duration_min: 10.0, view_count: 80000,
  subs: 500, video_count: 2, title: 'El secreto del océano',
  video_id: 'esvid80k001', url: 'https://www.youtube.com/watch?v=esvid80k001',
  format_label: '3D Sim'
}});
for (const token of ['El secreto del océano', 'esvid80k001', '80000 views', '10m', '12d old', 'Spanish']) {{
  if (!html.includes(token)) throw new Error('Missing token: ' + token);
}}
console.log('JS_RENDER_BABY_CARD_OK');
"""
            res = subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True)
            self.assertIn("JS_RENDER_BABY_CARD_OK", res.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
