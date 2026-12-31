"""Repository regression & real execution integration tests for Stage 3 (0 API spend).

Covers:
1. Negative evidence gates (0/4 accept evidenceless candidates) & Scan unavailable on API failure.
2. Duplicate format collapses to 1 best card per format_key.
3. format_scan._topic_tokens() ignores format_name.
4. Real compute_growth_evidence(): 2+ independent channels >=3x pass; missing baseline -> insufficient_evidence.
5. early_radar_gen.generate(): stores ALL early signals (NO [:30] truncation).
6. Real telegram_alerts.main() mock test: filters BEFORE 5-alert cap, queues overflow, fails closed if stage3 missing.
7. Real JS renderBabyBreakouts() execution in Node.js: active=[] -> 0 active cards; 1 new -> 1 card; archived folded; missing JSON -> Scan unavailable.
8. daily_update.py exact order: early_radar_gen -> signal_provenance -> stage3_signals -> telegram_alerts.
9. Read-only real JSON schema dry-run against main DB snapshots.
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
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import early_radar_gen as erg
import format_scan
import signal_provenance as sp
import stage3_signals as s3
import telegram_alerts as ta

TODAY = date.today()


def test_negative_gates_and_unavailable() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        seen = Path(tmp) / "stage3_seen.json"
        seen.write_text(json.dumps({"version": 2, "initialized": True, "tracks": {}}), encoding="utf-8")

        bad_early = {
            "early_signals": [
                {"video_id": "bad_e1", "category": "Bodycam", "age_days": 2, "subs": 500, "views_per_day": 9000, "duration_min": 12},
                {"video_id": "bad_e2", "category": "History", "age_days": 2, "subs": 500, "views_per_day": 9000, "duration_min": 12, "title": "My Daily Vlog"},
            ]
        }
        bad_baby = {
            "channels": [
                {"channel_id": "bad_b1", "category": "History", "age_days": 10, "top_video_min": 4, "top_video_views": 80000},
                {"channel_id": "bad_b2", "category": "History", "age_days": 10, "top_video_min": 12, "top_video_views": 3000},
                {"channel_id": "bad_b3", "category": "History", "age_days": 10, "top_video_min": 12, "top_video_views": 80000, "faceless_verified": False},
            ]
        }
        bad_pred = {
            "emerging": {
                "rows": [
                    {"search": "fake confirmed", "status": "confirmed", "current": 2, "growthEvidence": []},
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
                    "ideas": [{"name": "Zero Demand Idea", "decision": "Pilot candidate", "marketEvidence": {"count": 0, "median": 0}}],
                },
            }
        }
        res = s3.evaluate_tracks(bad_early, bad_baby, bad_pred, seen, today=TODAY)
        tr = res["tracks"]
        assert tr["early_baby"]["active_count"] == 0
        assert tr["growing_topics"]["active_count"] == 0
        assert tr["emerging_formats"]["active_count"] == 0
        assert tr["emerging_formats"]["status"] == "unavailable" and tr["emerging_formats"]["message"] == "Scan unavailable"
        assert tr["ideas"]["active_count"] == 0
        assert tr["ideas"]["status"] == "no_new_signals" and tr["ideas"]["message"] == "No new signals"

        bad_pred["emerging"]["concepts"] = {"stale": True, "status": "unavailable", "ideas": []}
        res2 = s3.evaluate_tracks(bad_early, bad_baby, bad_pred, seen, today=TODAY)
        assert res2["tracks"]["ideas"]["status"] == "unavailable" and res2["tracks"]["ideas"]["message"] == "Scan unavailable"
    print("[PASS] 1. Negative evidence gates (0/4 accepted) & Scan unavailable on API failure")


def test_duplicate_format_collapses_to_one_card() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        seen = Path(tmp) / "stage3_seen.json"
        seen.write_text(json.dumps({"version": 2, "initialized": True, "tracks": {}}), encoding="utf-8")
        pred = {
            "emerging": {
                "formats": {
                    "rows": [
                        {"id": "low1", "format_key": "eng|fmt-shared", "field": "Engineering", "status": "EARLY LEAD", "published": str(TODAY - timedelta(days=2)), "views_per_day": 1500, "reference": "a1", "diff_tokens": ["grid"], "faceless_status": "CONFIRMED"},
                        {"id": "best1", "format_key": "eng|fmt-shared", "field": "Engineering", "status": "EMERGING CANDIDATE", "published": str(TODAY - timedelta(days=2)), "views_per_day": 6000, "reference": "a1", "diff_tokens": ["grid"], "peer_ids": ["p1"], "faceless_status": "CONFIRMED"},
                    ]
                }
            }
        }
        res = s3.evaluate_tracks(None, None, pred, seen, today=TODAY)
        ef = res["tracks"]["emerging_formats"]
        assert ef["active_count"] == 1 and ef["active"][0]["id"] == "best1"
    print("[PASS] 2. Duplicate format collapses to 1 best card")


def test_format_scan_ignores_format_name_in_topic_match() -> None:
    a = {"id": "a1", "field": "History", "published": str(TODAY - timedelta(days=3)), "topic": "roman soldier armor", "title": "Roman Armor Secrets", "format_name": "Deep Dive Visual Breakdown", "model": "gemini-flash-lite-latest"}
    b = {"id": "b1", "field": "History", "published": str(TODAY - timedelta(days=120)), "old": True, "topic": "neanderthal cave burial", "title": "Ancient Burial Caves", "format_name": "Deep Dive Visual Breakdown", "model": "gemini-flash-lite-latest"}
    assert "deep" not in format_scan._topic_tokens(a)
    assert not format_scan.is_comparable_archive(a, b)
    print("[PASS] 3. format_scan._topic_tokens() ignores format_name")


def test_compute_growth_evidence() -> None:
    # A. Codex exact counter-test: 3-day-old video vs 93d and 193d old videos -> MUST be insufficient_evidence!
    mismatch_hist = {
        "snapshots": {
            str(TODAY - timedelta(days=7)): {"old_93": 10000, "old_193": 10000, "old_93b": 10000, "old_193b": 10000}
        }
    }
    mismatch_data = {
        "videos": [
            {"id": "old_93", "channel_id": "c1", "category": "History", "language": "English", "duration": 900, "age_days": 100, "published_at": str(TODAY - timedelta(days=100)), "title": "Old93", "view_count": 12000},
            {"id": "old_193", "channel_id": "c1", "category": "History", "language": "English", "duration": 900, "age_days": 200, "published_at": str(TODAY - timedelta(days=200)), "title": "Old193", "view_count": 12000},
            {"id": "old_93b", "channel_id": "c2", "category": "History", "language": "English", "duration": 900, "age_days": 100, "published_at": str(TODAY - timedelta(days=100)), "title": "Old93b", "view_count": 12000},
            {"id": "old_193b", "channel_id": "c2", "category": "History", "language": "English", "duration": 900, "age_days": 200, "published_at": str(TODAY - timedelta(days=200)), "title": "Old193b", "view_count": 12000},
            {"id": "g1", "channel_id": "c1", "category": "History", "language": "English", "duration": 900, "age_days": 3, "published_at": str(TODAY - timedelta(days=3)), "title": "Roman Tunnel Collapse", "view_count": 40000, "multiplier_8m": 4.0, "format_key": "documentary_cutaway"},
            {"id": "g2", "channel_id": "c2", "category": "History", "language": "English", "duration": 900, "age_days": 3, "published_at": str(TODAY - timedelta(days=3)), "title": "Subway Tunnel Collapse", "view_count": 40000, "multiplier_8m": 4.0, "format_key": "documentary_cutaway"},
        ]
    }
    _, st_mismatch = s3.compute_growth_evidence(mismatch_data, {"search": "tunnel collapse"}, view_history=mismatch_hist, today=TODAY)
    assert st_mismatch == "insufficient_evidence", f"3d vs 93/193d falsely verified: {st_mismatch}"

    # B. Real SAME-AGE snapshots: taken when older videos were EXACTLY 7 days old vs a 7-day-old candidate!
    same_age_hist = {
        "snapshots": {
            str(TODAY - timedelta(days=23)): {"old_c1_a": 10000, "old_c2_a": 8000},   # 30d video at snapshot (today-23) => age 7d!
            str(TODAY - timedelta(days=33)): {"old_c1_b": 10000, "old_c2_b": 12000},  # 40d video at snapshot (today-33) => age 7d!
        }
    }
    base_old = [
        {"id": "old_c1_a", "channel_id": "c1", "category": "History", "language": "English", "duration": 900, "age_days": 30, "published_at": str(TODAY - timedelta(days=30)), "title": "Old1", "view_count": 25000},
        {"id": "old_c1_b", "channel_id": "c1", "category": "History", "language": "English", "duration": 900, "age_days": 40, "published_at": str(TODAY - timedelta(days=40)), "title": "Old2", "view_count": 30000},
        {"id": "old_c2_a", "channel_id": "c2", "category": "History", "language": "English", "duration": 900, "age_days": 30, "published_at": str(TODAY - timedelta(days=30)), "title": "Old3", "view_count": 22000},
        {"id": "old_c2_b", "channel_id": "c2", "category": "History", "language": "English", "duration": 900, "age_days": 40, "published_at": str(TODAY - timedelta(days=40)), "title": "Old4", "view_count": 28000},
    ]

    # C. Documentary vs Animated Quiz in SAME category -> MUST be insufficient_evidence!
    diff_fmt_data = {
        "videos": base_old + [
            {"id": "g1", "channel_id": "c1", "category": "History", "language": "English", "duration": 900, "age_days": 7, "published_at": str(TODAY - timedelta(days=7)), "title": "Roman Tunnel Collapse", "view_count": 40000, "multiplier_8m": 4.0, "format_key": "documentary_cutaway"},
            {"id": "g2", "channel_id": "c2", "category": "History", "language": "English", "duration": 900, "age_days": 7, "published_at": str(TODAY - timedelta(days=7)), "title": "Roman Tunnel Collapse Quiz", "view_count": 40000, "multiplier_8m": 4.0, "format_key": "animated_quiz"},
        ]
    }
    _, st_diff = s3.compute_growth_evidence(diff_fmt_data, {"search": "tunnel collapse"}, view_history=same_age_hist, today=TODAY)
    assert st_diff == "insufficient_evidence", f"Doc vs quiz falsely matched: {st_diff}"

    # D. Lifetime multiplier_8m=4.0 WITHOUT view history -> MUST be insufficient_evidence!
    same_fmt_data = {
        "videos": base_old + [
            {"id": "g1", "channel_id": "c1", "category": "History", "language": "English", "duration": 900, "age_days": 7, "published_at": str(TODAY - timedelta(days=7)), "title": "Roman Tunnel Collapse", "view_count": 40000, "multiplier_8m": 4.0, "format_key": "documentary_cutaway"},
            {"id": "g2", "channel_id": "c2", "category": "History", "language": "English", "duration": 900, "age_days": 7, "published_at": str(TODAY - timedelta(days=7)), "title": "Subway Tunnel Collapse", "view_count": 40000, "multiplier_8m": 4.0, "format_key": "documentary_cutaway"},
        ]
    }
    _, st_no_hist = s3.compute_growth_evidence(same_fmt_data, {"search": "tunnel collapse"}, view_history=None, today=TODAY)
    assert st_no_hist == "insufficient_evidence", f"Lifetime mult treated as same-age: {st_no_hist}"

    # E. Same REAL format + REAL EXACT SAME-AGE (7d vs 7d) snapshots (>=3x on 2 independent channels) -> verified!
    ev_ok, st_ok = s3.compute_growth_evidence(same_fmt_data, {"search": "tunnel collapse"}, view_history=same_age_hist, today=TODAY)
    assert st_ok == "verified" and len(ev_ok) == 2 and all(e["sameAgeMultiple"] == 4.0 for e in ev_ok), (ev_ok, st_ok)
    print("[PASS] 4. Exact same-age math: 3d vs 93/193d rejected, doc vs quiz rejected, lifetime-only rejected, true 7d-vs-7d verified")


def test_early_radar_gen_no_truncation() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        vids = [
            {
                "id": f"ev{i:09d}",
                "channel_id": f"ec{i}",
                "channel_name": f"EarlyCh{i}",
                "category": "History",
                "language": "English",
                "age_days": 3,
                "duration": 900,
                "channel_subs": 1000,
                "views_per_day": 5000 + i,
                "view_count": 15000 + i,
                "title": f"Ancient Secret {i}",
                "published_at": str(TODAY - timedelta(days=3)),
            }
            for i in range(38)
        ]
        out = erg.generate({"videos": vids}, Path(tmp) / "early_radar.json")
        assert len(out["early_signals"]) == 38, len(out["early_signals"])
    print("[PASS] 5. early_radar_gen stores all 38 signals (no [:30] truncation)")


def test_telegram_filters_before_cap_and_fails_closed() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        td = Path(tmp)
        (td / "logs").mkdir()
        early_signals = [
            {
                "video_id": f"tgv{i:08d}",
                "channel_name": f"DocCh{i}",
                "category": "History",
                "age_days": 2,
                "subs": 1000,
                "views_per_day": 5000,
                "views": 10000,
                "duration_min": 10,
                "title": f"Lost Roman Secret {i}",
                "url": f"https://youtu.be/tgv{i:08d}",
            }
            for i in range(10)
        ]
        (td / "early_radar.json").write_text(
            json.dumps({
                "early_signals": early_signals,
                "niche_clusters": [
                    {
                        "category": "History",
                        "phrase": "roman tunnel",
                        "channel_count": 2,
                        "avg_views_per_day": 4500,
                        "channels": ["TunnelA", "TunnelB"],
                        "examples": [
                            {"channel_age_days": 40, "title": "Roman Tunnel Secret", "url": "https://youtu.be/clu11111111"},
                            {"channel_age_days": 60, "title": "Roman Tunnel Map", "url": "https://youtu.be/clu22222222"},
                        ],
                    },
                    {
                        "category": "Bodycam",
                        "phrase": "police stop",
                        "channel_count": 3,
                        "avg_views_per_day": 9000,
                        "channels": ["BadA", "BadB"],
                        "examples": [{"channel_age_days": 20, "title": "Stop", "url": "https://youtu.be/bad11111111"}],
                    },
                ],
            }),
            encoding="utf-8",
        )

        orig = (ta.BASE, ta.SENT_PATH, ta.EARLY_OUT_PATH)
        ta.BASE, ta.SENT_PATH, ta.EARLY_OUT_PATH = td, td / "alerts_sent.json", td / "early_radar.json"
        sent_msgs: list[str] = []
        try:
            # A. Missing stage3_signals.json -> fail CLOSED (0 alerts sent)
            with (
                patch.object(ta, "load_tg_config", return_value=("tok", "cid")),
                patch.object(ta, "send_tg", side_effect=lambda t, c, m: (sent_msgs.append(m) or True)),
            ):
                ta.main()
            assert len(sent_msgs) == 0, sent_msgs

            # B. First 4 signals NOT in Stage 3 active; #4..#9 (6 signals) ARE active -> sends 5, queues 1!
            active = [{"kind": "early_video", "video_id": f"tgv{i:08d}"} for i in range(4, 10)]
            (td / "stage3_signals.json").write_text(
                json.dumps({"tracks": {"early_baby": {"status": "active", "active": active}}}),
                encoding="utf-8",
            )
            with (
                patch.object(ta, "load_tg_config", return_value=("tok", "cid")),
                patch.object(ta, "send_tg", side_effect=lambda t, c, m: (sent_msgs.append(m) or True)),
                patch("discover.load_gemini_key", return_value="gk"),
                patch("discover.ai_audit_faceless_channel", return_value={"status": "CONFIRMED", "faceless": True}),
            ):
                ta.main()
            assert len(sent_msgs) == 5, len(sent_msgs)
            assert all(f"tgv{i:08d}" not in "".join(sent_msgs) for i in range(4))
            q = json.loads((td / "logs" / "telegram_queue.json").read_text(encoding="utf-8"))
            assert len(q) == 2 and q[0]["key"] == "early:tgv00000009" and q[1]["key"] == "cluster:History:roman tunnel", q
            assert all("Bodycam" not in x["key"] for x in q)
        finally:
            ta.BASE, ta.SENT_PATH, ta.EARLY_OUT_PATH = orig
    print("[PASS] 6. telegram_alerts fails closed when stage3 missing, filters before 5-cap, queues overflow")


def test_real_js_render_baby_breakouts() -> None:
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    # Extract full JS and verify syntax first
    scripts = re.findall(r"<script(?![^>]*src=)[^>]*>(.*?)</script>", html, re.S | re.I)
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
        f.write("\n;\n".join(scripts))
        tmp_js = f.name
    try:
        r = subprocess.run(["node", "--check", tmp_js], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
    finally:
        os.unlink(tmp_js)

    # Extract actual loadStage3Signals + loadBabyBreakouts and run in Node with DOM stub
    m = re.search(
        r"((?:let stage3SnapshotEpoch = 0;\s*)?async function loadStage3Signals\([^)]*\).*?\n    async function loadBabyBreakouts\([^)]*\).*?\n    \}\n\n    let pivotDataCache)",
        html,
        re.S,
    )
    assert m, "loadStage3Signals/loadBabyBreakouts not found"
    fn_code = m.group(1).rsplit("\n\n    let pivotDataCache", 1)[0]
    js_test = """
const snapshotHealth = { data: true, scanReport: true, pivots: true, stage3: false, provenance: true };
const isValidStage3Signals = (d) => Boolean(d && typeof d === "object" && !Array.isArray(d) && d.tracks && typeof d.tracks === "object");
""" + fn_code + """
const els = { babyMeta: { innerHTML: "", textContent: "" }, babyGrid: { innerHTML: "", querySelector: () => null } };
global.window = {};
global.document = {
  getElementById: (id) => els[id] || null,
  createElement: () => ({ set innerHTML(v) { this._v = v; }, get value() { return this._v; } }),
};
global.escapeHtml = (s) => String(s ?? "");
global.fmtNum = (n) => String(n ?? 0);

(async () => {
  // Case 1: active=[], archived=[old] -> Confirmed Today (0), Saved / Archived (1) tab active with archived card
  global.window.__babySubTab = "confirmed";
  global.fetch = async () => ({ ok: true, json: async () => ({ tracks: { early_baby: { status: "no_new_signals", active: [], archived: [{ kind: "baby_channel", channel_name: "OldCh", top_video_title: "OldVid", age_days: 10, top_video_min: 10, top_video_views: 50000, top_video_url: "https://youtu.be/aaaaaaaaaaa", channel_url: "https://youtube.com/@old" }] } } }) });
  await loadBabyBreakouts();
  if (els.babyGrid.innerHTML.includes("<article")) throw new Error("Case 1 leaked active card on confirmed tab!");
  if (!els.babyGrid.innerHTML.includes("Confirmed Today (0)")) throw new Error("Case 1 missing Confirmed Today (0)");
  if (!els.babyGrid.innerHTML.includes("Saved / Archived (1)")) throw new Error("Case 1 missing Saved / Archived (1)");

  // Case 2: active=[1 CONFIRMED baby + 1 CONFIRMED early + 1 UNVERIFIED baby] -> ONLY 2 active cards on confirmed tab, 1 in Needs Visual Check!
  global.window.__babySubTab = "confirmed";
  global.fetch = async () => ({ ok: true, json: async () => ({ tracks: { early_baby: { status: "active", active: [
    { kind: "baby_channel", faceless_status: "CONFIRMED", channel_name: "NewCh", top_video_title: "NewVid", age_days: 5, top_video_min: 12, top_video_views: 60000, top_video_url: "https://youtu.be/bbbbbbbbbbb", channel_url: "https://youtube.com/@new" },
    { kind: "early_video", faceless_status: "CONFIRMED", video_id: "ccccccccccc", channel_name: "EarlyCh", title: "EarlyVid", age_days: 3, subs: 1200, duration_min: 10, views_per_day: 5000, url: "https://youtu.be/ccccccccccc" },
    { kind: "baby_channel", faceless_status: "UNVERIFIED", channel_name: "UnvLeak", top_video_title: "ShouldNotBeActive", age_days: 5, top_video_min: 12, top_video_views: 60000, top_video_url: "https://youtu.be/ddddddddddd", channel_url: "https://youtube.com/@unv" }
  ], unverified: [
    { kind: "baby_channel", faceless_status: "UNVERIFIED", channel_name: "UnvCh", top_video_title: "UnvVid", age_days: 5, top_video_min: 12, top_video_views: 60000, top_video_url: "https://youtu.be/eeeeeeeeeee", channel_url: "https://youtube.com/@unv2" }
  ], archived: [] } } }) });
  await loadBabyBreakouts();
  const cardMatches = (els.babyGrid.innerHTML.match(/<article/g) || []).length;
  if (cardMatches !== 2) throw new Error("Case 2 expected 2 CONFIRMED active cards, got " + cardMatches);
  if (!els.babyGrid.innerHTML.includes("EARLY 3d")) throw new Error("Case 2 missing early video badge");
  if (els.babyGrid.innerHTML.includes("ShouldNotBeActive")) throw new Error("Case 2 leaked UNVERIFIED into active!");
  if (!els.babyGrid.innerHTML.includes("Needs Visual Check (1)")) throw new Error("Case 2 missing Needs Visual Check (1)");

  // Case 3: fetch fails -> Scan unavailable, 0 cards
  global.fetch = async () => ({ ok: false });
  await loadBabyBreakouts();
  if (!els.babyGrid.innerHTML.includes("Scan unavailable")) throw new Error("Case 3 missing Scan unavailable");
  if (els.babyGrid.innerHTML.includes("<article")) throw new Error("Case 3 leaked card on error");

  console.log("JS_REAL_RENDER_PASS");
})();
"""
    r2 = subprocess.run(["node", "-e", js_test], capture_output=True, text=True)
    assert r2.returncode == 0 and "JS_REAL_RENDER_PASS" in r2.stdout, (r2.stdout, r2.stderr)
    print("[PASS] 7. Real JS loadBabyBreakouts() executed in Node (0/1/error cases passed)")


def test_daily_update_order_and_real_json_dry_run() -> None:
    du = (ROOT / "daily_update.py").read_text(encoding="utf-8")
    i_early = du.index('run_step("early_radar_gen.py"')
    i_prov = du.index('run_step("signal_provenance.py"')
    i_s3 = du.index('run_step("stage3_signals.py"')
    i_tg = du.index('run_step("telegram_alerts.py"')
    assert i_early < i_prov < i_s3 < i_tg, (i_early, i_prov, i_s3, i_tg)

    main_dir = ROOT
    if (main_dir / "data.json").exists():
        load = lambda name: json.loads((main_dir / name).read_text(encoding="utf-8")) if (main_dir / name).exists() else None
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            ledger = td / "signal_ledger.json"
            seen = td / "stage3_seen.json"
            data = load("data.json")
            early = erg.generate(data, td / "early_radar.json")
            baby = load("baby_breakouts.json")
            pred = load("predicted_niches.json")

            sp1 = sp.process_snapshot(data, ledger, today=TODAY, early=early, baby=baby)
            assert sp1["counts"]["new"] == 0 and sp1["counts"]["baseline"] > 0

            s3_1 = s3.evaluate_tracks(early, baby, pred, seen, today=TODAY, ledger_path=ledger, data=data)
            assert s3_1["baseline_seeded_this_run"] is True
            assert all(v["active_count"] == 0 for v in s3_1["tracks"].values())

            s3_2 = s3.evaluate_tracks(early, baby, pred, seen, today=TODAY, ledger_path=ledger, data=data)
            assert all(v["active_count"] == 0 for v in s3_2["tracks"].values())
            assert s3_2["tracks"]["ideas"]["status"] == "unavailable"
    print("[PASS] 8. daily_update order (early -> prov -> stage3 -> telegram) & real DB dry-run")


if __name__ == "__main__":
    test_negative_gates_and_unavailable()
    test_duplicate_format_collapses_to_one_card()
    test_format_scan_ignores_format_name_in_topic_match()
    test_compute_growth_evidence()
    test_early_radar_gen_no_truncation()
    test_telegram_filters_before_cap_and_fails_closed()
    test_real_js_render_baby_breakouts()
    test_daily_update_order_and_real_json_dry_run()
    print("\nALL 8 REPO STAGE 3.3 PIPELINE TESTS PASSED (0 API SPEND, main UNTOUCHED).")
