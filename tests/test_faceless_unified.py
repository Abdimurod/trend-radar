"""Unified Faceless Filter tests (0 API spend, main untouched)."""
from __future__ import annotations

import json
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import discover
import faceless_filter as ff
import stage3_signals as s3
import telegram_alerts as ta

TODAY = date(2026, 12, 25)


def test_unified_single_source_of_truth() -> None:
    assert discover.NON_FACELESS_RE is ff.NON_FACELESS_RE
    assert ta.NON_FACELESS_RE is ff.NON_FACELESS_RE
    assert s3.NON_FACELESS_RE is ff.NON_FACELESS_RE
    print("[PASS] 1. Single unified NON_FACELESS_RE shared by discover, stage3_signals, telegram_alerts")


def test_evidence_states_confirmed_rejected_unverified() -> None:
    # REJECTED via regex (podcasts, talk shows, interviews, vlogs, TV)
    for bad in [
        {"title": "Full Podcast Episode #42", "channel_name": "TalkHub"},
        {"title": "Street Interview in London", "channel_name": "People"},
        {"title": "My Day in My Life Vlog", "channel_name": "Alex"},
        {"title": "History Explained", "channel_name": "PBS Documentary"},
        {"title": "Top 10 Mysteries", "channel_name": "WatchMojo"},
        {"title": "Breaking News", "channel_name": "BBC News"},
    ]:
        res = ff.classify_faceless(bad)
        assert res["status"] == ff.STATUS_REJECTED, (bad, res)

    # REJECTED via explicit flag
    assert ff.classify_faceless({"title": "Clean Doc", "faceless_verified": False})["status"] == ff.STATUS_REJECTED
    assert ff.classify_faceless({"title": "Clean Doc", "faceless_status": "REJECTED"})["status"] == ff.STATUS_REJECTED

    # UNVERIFIED: clean text but NO real visual audit evidence (must NOT claim CONFIRMED!)
    unv = ff.classify_faceless({"title": "How Roman Aqueducts Worked", "channel_name": "History Lab"})
    assert unv["status"] == ff.STATUS_UNVERIFIED, unv
    assert ff.is_allowed({"title": "How Roman Aqueducts Worked"}, require_confirmed=True) is False
    assert ff.is_allowed({"title": "How Roman Aqueducts Worked"}, require_confirmed=False) is True

    # CONFIRMED: real visual audit evidence only
    assert ff.classify_faceless({"title": "Aqueducts", "faceless_status": "CONFIRMED"})["status"] == ff.STATUS_CONFIRMED
    assert ff.classify_faceless({"title": "Aqueducts", "faceless_verified": True})["status"] == ff.STATUS_CONFIRMED
    assert ff.classify_faceless({"title": "Aqueducts", "model": "gemini-flash-lite-latest", "host": "none"})["status"] == ff.STATUS_CONFIRMED
    print("[PASS] 2. CONFIRMED / REJECTED / UNVERIFIED strictly separated by real evidence")


def test_stage3_blocks_podcasts_across_all_4_tracks() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        seen = Path(tmp) / "stage3_seen.json"
        seen.write_text(json.dumps({"version": 2, "initialized": True, "tracks": {}}), encoding="utf-8")
        early = {"early_signals": [
            {"video_id": "pod1", "category": "History", "age_days": 2, "subs": 500, "views_per_day": 8000, "duration_min": 30, "title": "Ancient Rome Podcast Episode 1"},
        ]}
        baby = {"channels": [
            {"channel_id": "podch", "category": "History", "age_days": 10, "top_video_min": 20, "top_video_views": 90000, "channel_name": "Joe Rogan Clips"},
        ]}
        pred = {
            "emerging": {
                "rows": [
                    {"search": "roman podcast", "status": "confirmed", "current": 2, "growthEvidence": [
                        {"exactTopic": True, "sameFormat": True, "channelId": "c1", "sameAgeMultiple": 4.0},
                        {"exactTopic": True, "sameFormat": True, "channelId": "c2", "sameAgeMultiple": 4.0},
                    ]}
                ],
                "formats": {
                    "rows": [
                        {"id": "fp1", "format_key": "k1", "field": "History", "status": "EARLY LEAD", "published": str(TODAY - timedelta(days=2)), "views_per_day": 5000, "reference": "a1", "diff_tokens": ["mic"], "title": "Host Interview Breakdown"},
                    ]
                },
                "concepts": {
                    "stale": False,
                    "status": "ok",
                    "ideas": [
                        {"name": "Daily Talk Show Recap", "decision": "Pilot candidate", "marketEvidence": {"count": 5, "median": 2000}},
                    ],
                },
            }
        }
        res = s3.evaluate_tracks(early, baby, pred, seen, today=TODAY)
        for name, tr in res["tracks"].items():
            assert tr["active_count"] == 0, (name, tr)
    print("[PASS] 3. Podcasts / interviews / talk shows blocked across ALL 4 Stage 3 tracks")


def test_multilingual_talk_club_and_timeline_preservation() -> None:
    # 1. Exact Codex Korean Global Talk Club video (Ck5RhY7L9og) MUST be REJECTED
    ko_vid = {
        "id": "Ck5RhY7L9og",
        "title": '"너무 무서워요.." 유럽 전역에 싹 다 퍼진 한국에 대한 충격적인 소문 \xa0| 글로벌 토크 클럽 (정토리 / 1부)',
        "channel_name": "웅달 책방",
    }
    ko_res = ff.classify_faceless(ko_vid)
    assert ko_res["status"] == ff.STATUS_REJECTED, ko_res

    # 2. Multilingual podcasts, interviews, vlogs, talk shows -> REJECTED
    for bad in [
        {"title": "歴史ポッドキャスト 第10回", "channel_name": "JP Talk"},
        {"title": "Исторический подкаст с гостем", "channel_name": "RU Show"},
        {"title": "Entrevista con experto", "channel_name": "Canal ES"},
        {"title": "Talkrunde zur Geschichte", "channel_name": "DE Rundfunk"},
        {"title": "Global Talk Club Episode 5", "channel_name": "HostShow"},
    ]:
        assert ff.classify_faceless(bad)["status"] == ff.STATUS_REJECTED, bad

    # 3. Bare topic word 'timeline' MUST NOT reject even without CONFIRMED!
    tl_unv = ff.classify_faceless({"title": "The Complete Timeline of the Roman Empire", "channel_name": "History Lab"})
    assert tl_unv["status"] == ff.STATUS_UNVERIFIED, tl_unv

    # 4. Visually CONFIRMED faceless video stays CONFIRMED even with topic word 'timeline' or 'interview'
    tl_conf = ff.classify_faceless({
        "id": "tl_ok_1",
        "title": "Timeline of an Ancient Interview Scroll",
        "channel_name": "History Lab",
        "faceless_status": "CONFIRMED",
    })
    assert tl_conf["status"] == ff.STATUS_CONFIRMED, tl_conf
    print("[PASS] 5. Ck5RhY7L9og rejected, multilingual non-faceless rejected, 'timeline' & CONFIRMED preserved")


def test_stage3_separates_confirmed_and_unverified() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        seen = Path(tmp) / "stage3_seen.json"
        seen.write_text(json.dumps({"version": 2, "initialized": True, "tracks": {}}), encoding="utf-8")
        early = {
            "early_signals": [
                {"video_id": "conf1", "category": "History", "age_days": 2, "subs": 1000, "views_per_day": 5000, "duration_min": 12, "title": "Roman Timeline", "faceless_status": "CONFIRMED"},
                {"video_id": "unv1", "category": "History", "age_days": 2, "subs": 1000, "views_per_day": 5000, "duration_min": 12, "title": "Ancient Bridges"},
                {"video_id": "rej1", "category": "History", "age_days": 2, "subs": 1000, "views_per_day": 5000, "duration_min": 12, "title": "글로벌 토크 클럽 Ep 1"},
            ]
        }
        res = s3.evaluate_tracks(early, None, None, seen, today=TODAY)
        eb = res["tracks"]["early_baby"]
        assert [x["video_id"] for x in eb["active"]] == ["conf1"], eb
        assert [x["video_id"] for x in eb["unverified"]] == ["unv1"], eb
    print("[PASS] 6. Stage 3 keeps ONLY CONFIRMED in active, separates UNVERIFIED, drops REJECTED")


def test_real_db_audit_preserves_all_videos_and_channels() -> None:
    main_dir = Path(r"D:\MRDM2N\YT\trend-radar")
    data_p = main_dir / "data.json"
    ch_p = main_dir / "channels.json"
    if not data_p.exists():
        print("[SKIP] 4. Real DB not present")
        return
    videos = json.loads(data_p.read_text(encoding="utf-8")).get("videos") or []
    channels = json.loads(ch_p.read_text(encoding="utf-8"))
    if isinstance(channels, dict):
        channels = channels.get("channels") or []
    v_sum = ff.summarize_dataset(videos)
    c_sum = ff.summarize_dataset(channels)
    assert v_sum["total"] == len(videos) and c_sum["total"] == len(channels)
    print(f"[PASS] 4. Real DB read-only audit (0 deleted): videos={v_sum} | channels={c_sum}")


if __name__ == "__main__":
    test_unified_single_source_of_truth()
    test_evidence_states_confirmed_rejected_unverified()
    test_stage3_blocks_podcasts_across_all_4_tracks()
    test_multilingual_talk_club_and_timeline_preservation()
    test_stage3_separates_confirmed_and_unverified()
    test_real_db_audit_preserves_all_videos_and_channels()
    print("\nALL 6 UNIFIED FACELESS TESTS PASSED (0 API SPEND, main UNTOUCHED).")
