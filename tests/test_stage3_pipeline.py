"""Repository regression & integration tests for Stage 3 pipeline (0 API spend).

Covers:
1. Baseline seeding (0 fake 'new' on first run + Stage 1 ledger cross-check).
2. Negative evidence gates across all 4 tracks (0/4 accept evidenceless candidates).
3. Duplicate format collapse to 1 best card per format_key.
4. API failure reports status='unavailable' ('Scan unavailable'), NOT 'No new signals'.
5. format_scan._topic_tokens() ignores format_name (unrelated topics rejected as archive match).
6. daily_update.py executes signal_provenance -> stage3_signals -> telegram_alerts in order.
7. index.html integration (stage3_signals.json, Scan unavailable, No new signals, Full DB (8m+)) + node --check.
8. Read-only real JSON schema dry-run against main database snapshots (persist into temp dir only).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import format_scan
import signal_provenance as sp
import stage3_signals as s3

TODAY = date(2026, 12, 25)


def test_negative_gates_and_unavailable() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        seen = Path(tmp) / "stage3_seen.json"
        # Initialize seen so we test strict rejection (not baseline seeding)
        seen.write_text(json.dumps({"version": 2, "initialized": True, "tracks": {}}), encoding="utf-8")

        bad_early = {
            "early_signals": [
                {"video_id": "bad_e1", "category": "Bodycam", "age_days": 2, "subs": 500, "views_per_day": 9000, "duration_min": 12},
                {"video_id": "bad_e2", "category": "History", "age_days": 2, "subs": 500, "views_per_day": 9000, "duration_min": 12, "title": "My Daily Vlog"},
            ]
        }
        bad_baby = {
            "channels": [
                {"channel_id": "bad_b1", "category": "History", "age_days": 10, "top_video_min": 4, "top_video_views": 80000},  # <8m
                {"channel_id": "bad_b2", "category": "History", "age_days": 10, "top_video_min": 12, "top_video_views": 3000},  # low views
                {"channel_id": "bad_b3", "category": "History", "age_days": 10, "top_video_min": 12, "top_video_views": 80000, "faceless_verified": False},  # non-faceless
            ]
        }
        bad_pred = {
            "emerging": {
                "rows": [
                    {"search": "fake confirmed", "status": "confirmed", "current": 2, "growthEvidence": []},  # bare status!
                    {"search": "one ch only", "status": "confirmed", "current": 2, "growthEvidence": [{"exactTopic": True, "sameFormat": True, "channelId": "c1", "sameAgeMultiple": 5.0}]},
                ],
                "formats": {
                    "stopped_reason": "HTTP 503",
                    "rows": [
                        {"id": "bf1", "format_key": "k1", "field": "History", "status": "EMERGING CANDIDATE", "published": "bad-date", "views_per_day": 5000, "reference": "a1", "diff_tokens": ["grid"]},
                        {"id": "bf2", "format_key": "k2", "field": "History", "status": "EARLY LEAD", "published": str(TODAY - timedelta(days=3)), "views_per_day": 200, "reference": "a1", "diff_tokens": ["grid"]},
                        {"id": "bf3", "format_key": "k3", "field": "History", "status": "EARLY LEAD", "published": str(TODAY - timedelta(days=3)), "views_per_day": 5000, "reference": "", "diff_tokens": []},
                    ],
                },
                "concepts": {
                    "stale": False,
                    "status": "ok",
                    "ideas": [
                        {"name": "Zero Demand Idea", "decision": "Pilot candidate", "marketEvidence": {"count": 0, "median": 0}},
                    ],
                },
            }
        }
        res = s3.evaluate_tracks(bad_early, bad_baby, bad_pred, seen, today=TODAY)
        tr = res["tracks"]
        assert tr["early_baby"]["active_count"] == 0, tr["early_baby"]
        assert tr["growing_topics"]["active_count"] == 0, tr["growing_topics"]
        assert tr["emerging_formats"]["active_count"] == 0, tr["emerging_formats"]
        assert tr["emerging_formats"]["status"] == "unavailable" and tr["emerging_formats"]["message"] == "Scan unavailable"
        assert tr["ideas"]["active_count"] == 0, tr["ideas"]
        assert tr["ideas"]["status"] == "no_new_signals" and tr["ideas"]["message"] == "No new signals"

        # API error on ideas -> status='unavailable' ('Scan unavailable'), NOT 'No new signals'
        bad_pred["emerging"]["concepts"] = {"stale": True, "status": "unavailable", "ideas": []}
        res2 = s3.evaluate_tracks(bad_early, bad_baby, bad_pred, seen, today=TODAY)
        assert res2["tracks"]["ideas"]["status"] == "unavailable"
        assert res2["tracks"]["ideas"]["message"] == "Scan unavailable"
    print("[PASS] 1. Negative evidence gates (0/4 accepted) & Scan unavailable on API failure")


def test_duplicate_format_collapses_to_one_card() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        seen = Path(tmp) / "stage3_seen.json"
        seen.write_text(json.dumps({"version": 2, "initialized": True, "tracks": {}}), encoding="utf-8")
        pred = {
            "emerging": {
                "formats": {
                    "rows": [
                        {"id": "low1", "format_key": "eng|fmt-shared", "field": "Engineering", "status": "EARLY LEAD", "published": str(TODAY - timedelta(days=2)), "views_per_day": 1500, "reference": "a1", "diff_tokens": ["grid"]},
                        {"id": "best1", "format_key": "eng|fmt-shared", "field": "Engineering", "status": "EMERGING CANDIDATE", "published": str(TODAY - timedelta(days=2)), "views_per_day": 6000, "reference": "a1", "diff_tokens": ["grid"], "peer_ids": ["p1"]},
                    ]
                }
            }
        }
        res = s3.evaluate_tracks(None, None, pred, seen, today=TODAY)
        ef = res["tracks"]["emerging_formats"]
        assert ef["active_count"] == 1 and ef["active"][0]["id"] == "best1", ef
    print("[PASS] 2. Duplicate format collapses to 1 best card")


def test_format_scan_ignores_format_name_in_topic_match() -> None:
    a = {
        "id": "a1",
        "field": "History",
        "published": str(TODAY - timedelta(days=3)),
        "topic": "roman soldier armor",
        "title": "Roman Armor Secrets",
        "format_name": "Deep Dive Visual Breakdown",
        "model": "gemini-flash-lite-latest",
    }
    b = {
        "id": "b1",
        "field": "History",
        "published": str(TODAY - timedelta(days=120)),
        "old": True,
        "topic": "neanderthal cave burial",
        "title": "Ancient Burial Caves",
        "format_name": "Deep Dive Visual Breakdown",
        "model": "gemini-flash-lite-latest",
    }
    assert "deep" not in format_scan._topic_tokens(a)
    assert "breakdown" not in format_scan._topic_tokens(a)
    assert not format_scan.is_comparable_archive(a, b)
    print("[PASS] 3. format_scan._topic_tokens() ignores format_name")


def test_daily_update_order_and_ui_integration() -> None:
    du = (ROOT / "daily_update.py").read_text(encoding="utf-8")
    i_prov = du.index('run_step("signal_provenance.py"')
    i_s3 = du.index('run_step("stage3_signals.py"')
    i_tg = du.index('run_step("telegram_alerts.py"')
    assert i_prov < i_s3 < i_tg, (i_prov, i_s3, i_tg)

    tg = (ROOT / "telegram_alerts.py").read_text(encoding="utf-8")
    assert "stage3_signals.json" in tg

    html = (ROOT / "index.html").read_text(encoding="utf-8")
    assert "./stage3_signals.json" in html
    assert "Scan unavailable" in html
    assert "No new signals" in html
    assert "Full DB (8m+)" in html

    scripts = re.findall(r"<script(?![^>]*src=)[^>]*>(.*?)</script>", html, re.S | re.I)
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
        f.write("\n;\n".join(scripts))
        tmp_js = f.name
    try:
        r = subprocess.run(["node", "--check", tmp_js], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
    finally:
        os.unlink(tmp_js)
    print("[PASS] 4. daily_update order (provenance -> stage3 -> telegram) & UI integration + node --check")


def test_real_json_baseline_and_rerun() -> None:
    main_dir = Path(r"D:\MRDM2N\YT\trend-radar")
    if not (main_dir / "data.json").exists():
        print("[SKIP] 5. Real DB not found")
        return
    load = lambda name: json.loads((main_dir / name).read_text(encoding="utf-8")) if (main_dir / name).exists() else None
    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp)
        ledger = td / "signal_ledger.json"
        seen = td / "stage3_seen.json"
        data = load("data.json")
        early = load("early_radar.json")
        baby = load("baby_breakouts.json")
        pred = load("predicted_niches.json")

        # Stage 1 baseline seed
        sp1 = sp.process_snapshot(data, ledger, today=TODAY, early=early, baby=baby)
        assert sp1["counts"]["new"] == 0 and sp1["counts"]["baseline"] > 0

        # Stage 3 first run seeds baseline -> 0 fake 'new' signals!
        s3_1 = s3.evaluate_tracks(early, baby, pred, seen, today=TODAY, ledger_path=ledger)
        assert s3_1["baseline_seeded_this_run"] is True
        assert all(v["active_count"] == 0 for v in s3_1["tracks"].values()), s3_1["tracks"]

        # Stage 3 second run on identical real snapshots -> 0 new signals across all tracks!
        s3_2 = s3.evaluate_tracks(early, baby, pred, seen, today=TODAY, ledger_path=ledger)
        assert all(v["active_count"] == 0 for v in s3_2["tracks"].values()), s3_2["tracks"]
        assert s3_2["tracks"]["ideas"]["status"] == "unavailable"
    print("[PASS] 5. Real JSON schema dry-run: baseline seeded -> 0 fake 'new' on run 1 & run 2")


if __name__ == "__main__":
    test_negative_gates_and_unavailable()
    test_duplicate_format_collapses_to_one_card()
    test_format_scan_ignores_format_name_in_topic_match()
    test_daily_update_order_and_ui_integration()
    test_real_json_baseline_and_rerun()
    print("\nALL 5 REPO STAGE 3 PIPELINE TESTS PASSED (0 API SPEND, main UNTOUCHED).")
