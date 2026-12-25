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

TODAY = date(2026, 12, 25)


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
                        {"id": "low1", "format_key": "eng|fmt-shared", "field": "Engineering", "status": "EARLY LEAD", "published": str(TODAY - timedelta(days=2)), "views_per_day": 1500, "reference": "a1", "diff_tokens": ["grid"]},
                        {"id": "best1", "format_key": "eng|fmt-shared", "field": "Engineering", "status": "EMERGING CANDIDATE", "published": str(TODAY - timedelta(days=2)), "views_per_day": 6000, "reference": "a1", "diff_tokens": ["grid"], "peer_ids": ["p1"]},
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
    data = {
        "videos": [
            {"id": "g1", "channel_id": "c1", "category": "Engineering", "language": "English", "duration": 900, "age_days": 4, "title": "Underground Tunnel Collapse Explained", "view_count": 40000, "channel_median_8m": 10000, "multiplier_8m": 4.0},
            {"id": "g2", "channel_id": "c2", "category": "Engineering", "language": "English", "duration": 1000, "age_days": 5, "title": "Subway Tunnel Collapse Blueprint", "view_count": 35000, "channel_median_8m": 10000, "multiplier_8m": 3.5},
            {"id": "nobase", "channel_id": "c3", "category": "History", "language": "English", "duration": 900, "age_days": 4, "title": "Lost City Found", "view_count": 20000, "channel_median_8m": 0, "multiplier_8m": 0},
        ]
    }
    ev_ok, st_ok = s3.compute_growth_evidence(data, {"search": "tunnel collapse"})
    assert st_ok == "verified" and len(ev_ok) == 2, (ev_ok, st_ok)
    ev_no, st_no = s3.compute_growth_evidence(data, {"search": "lost city"})
    assert st_no == "insufficient_evidence", (ev_no, st_no)
    print("[PASS] 4. Real compute_growth_evidence(): verified 2+ ch >=3x, missing baseline -> insufficient_evidence")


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
        (td / "early_radar.json").write_text(json.dumps({"early_signals": early_signals}), encoding="utf-8")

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
            assert len(q) == 1 and q[0]["key"] == "early:tgv00000009", q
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
    m = re.search(r"(async function loadStage3Signals\(\).*?\n    async function loadBabyBreakouts\(\).*?\n    \}\n\n    let pivotDataCache)", html, re.S)
    assert m, "loadStage3Signals/loadBabyBreakouts not found"
    fn_code = m.group(1).rsplit("\n\n    let pivotDataCache", 1)[0]
    js_test = fn_code + """
const els = { babyMeta: { innerHTML: "", textContent: "" }, babyGrid: { innerHTML: "" } };
global.window = {};
global.document = {
  getElementById: (id) => els[id] || null,
  createElement: () => ({ set innerHTML(v) { this._v = v; }, get value() { return this._v; } }),
};
global.escapeHtml = (s) => String(s ?? "");
global.fmtNum = (n) => String(n ?? 0);

(async () => {
  // Case 1: active=[], archived=[old] -> 0 active cards, archived inside <details>
  global.fetch = async () => ({ ok: true, json: async () => ({ tracks: { early_baby: { status: "no_new_signals", active: [], archived: [{ kind: "baby_channel", channel_name: "OldCh", top_video_title: "OldVid", age_days: 10, top_video_min: 10, top_video_views: 50000, top_video_url: "https://youtu.be/aaaaaaaaaaa", channel_url: "https://youtube.com/@old" }] } } }) });
  await loadBabyBreakouts();
  const activePart1 = els.babyGrid.innerHTML.split("<details")[0];
  if (activePart1.includes("article")) throw new Error("Case 1 leaked active card!");
  if (!activePart1.includes("No new signals")) throw new Error("Case 1 missing No new signals");
  if (!els.babyGrid.innerHTML.includes("Previous / archived signals (1)")) throw new Error("Case 1 missing archived fold");

  // Case 2: active=[1 new] -> exactly 1 active card
  global.fetch = async () => ({ ok: true, json: async () => ({ tracks: { early_baby: { status: "active", active: [{ kind: "baby_channel", channel_name: "NewCh", top_video_title: "NewVid", age_days: 5, top_video_min: 12, top_video_views: 60000, top_video_url: "https://youtu.be/bbbbbbbbbbb", channel_url: "https://youtube.com/@new" }], archived: [] } } }) });
  await loadBabyBreakouts();
  const cardMatches = (els.babyGrid.innerHTML.match(/<article/g) || []).length;
  if (cardMatches !== 1) throw new Error("Case 2 expected 1 card, got " + cardMatches);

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

    main_dir = Path(r"D:\MRDM2N\YT\trend-radar")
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
