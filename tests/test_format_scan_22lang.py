"""Offline unit tests for 22-language format_scan.py (6 EN + 2 non-EN, 4 archive, 12 cap, 429 guard)."""
from __future__ import annotations

import sys
import tempfile
import unittest
import urllib.error
from datetime import date, timedelta
from pathlib import Path

WORKTREE = Path(__file__).resolve().parent.parent
if str(WORKTREE) not in sys.path:
    sys.path.insert(0, str(WORKTREE))

import format_scan as fs

TODAY = date.today()


def _vid(vid, cid, lang="English", cat="Science & Space", age=5, mult=4.0, title="Ocean submarine mystery documentary", subs=5000, ch_age=90, vpd=5000):
    return {
        "id": vid,
        "channel_id": cid,
        "channel_name": f"Ch_{cid}",
        "language": lang,
        "category": cat,
        "age_days": age,
        "duration": 600,
        "multiplier_8m": mult,
        "view_count": int(vpd * max(1, age)),
        "views_per_day": vpd,
        "channel_subs": subs,
        "channel_age_days": ch_age,
        "published_at": (TODAY - timedelta(days=age)).isoformat(),
        "title": title,
    }


class TestFormatScan22Lang(unittest.TestCase):
    def test_6_en_plus_2_non_en_plus_4_archive(self):
        vids = [
            _vid(f"en{i}", f"c_en{i}", lang="English", cat=f"Cat{i}", title=f"Roman bridge collapse part {i}")
            for i in range(8)
        ] + [
            _vid("ko1", "c_ko1", lang="Korean", cat="History", title="심해 잠수함 미스터리 다큐멘터리", subs=2000, ch_age=60, mult=8.0),
            _vid("es1", "c_es1", lang="Spanish", cat="History", title="Colapso del puente romano misterio", subs=3000, ch_age=70, mult=7.0),
            _vid("fr1", "c_fr1", lang="French", cat="History", title="Mystère du sous-marin profond", subs=4000, ch_age=80, mult=6.0),
        ] + [
            _vid("arch_ko", "c_ako", lang="Korean", cat="History", age=120, title="심해 잠수함 구조 미스터리 기록"),
            _vid("arch_en1", "c_aen1", lang="English", cat="Cat0", age=130, title="Roman bridge collapse engineering failure"),
            _vid("arch_en2", "c_aen2", lang="English", cat="Cat1", age=140, title="Roman bridge collapse ancient history"),
            _vid("arch_en3", "c_aen3", lang="English", cat="Cat2", age=150, title="Roman bridge collapse full analysis"),
            _vid("arch_en4", "c_aen4", lang="English", cat="Cat3", age=160, title="Roman bridge collapse investigation"),
        ]
        batch = fs.choose({"videos": vids}, history=[])
        new_items = [x for x in batch if x["age_days"] < 90]
        arch_items = [x for x in batch if x["age_days"] >= 90]
        self.assertEqual(len(new_items), 8)
        self.assertEqual(sum(1 for x in new_items if x["language"] == "English"), 6)
        self.assertEqual(sum(1 for x in new_items if x["language"] != "English"), 2)
        self.assertEqual(len(arch_items), 4)
        self.assertEqual(len(batch), 12)
        # Korean candidate matches Korean 90+d archive via Hangul bigram tokens
        ko_new = next(x for x in vids if x["id"] == "ko1")
        ko_arch = next(x for x in vids if x["id"] == "arch_ko")
        ok, shared, _ = fs._topic_match(ko_new, ko_arch)
        self.assertTrue(ok)
        self.assertGreaterEqual(shared, 2)

    def test_backfill_when_one_pool_is_short(self):
        # Only 3 EN + 6 non-EN => 3 EN + 5 non-EN = 8
        vids_short_en = [
            _vid(f"en{i}", f"ce{i}", lang="English") for i in range(3)
        ] + [
            _vid(f"l{i}", f"cl{i}", lang=lang)
            for i, lang in enumerate(["Korean", "Spanish", "French", "German", "Japanese", "Russian"])
        ]
        b1 = fs.choose({"videos": vids_short_en}, history=[])
        self.assertEqual(len(b1), 8)
        self.assertEqual(sum(1 for x in b1 if x["language"] == "English"), 3)
        self.assertEqual(sum(1 for x in b1 if x["language"] != "English"), 5)

        # 8 EN + 1 non-EN => 7 EN + 1 non-EN = 8
        vids_short_non = [
            _vid(f"en{i}", f"ce{i}", lang="English", cat=f"C{i}") for i in range(8)
        ] + [_vid("ko1", "ck1", lang="Korean")]
        b2 = fs.choose({"videos": vids_short_non}, history=[])
        self.assertEqual(len(b2), 8)
        self.assertEqual(sum(1 for x in b2 if x["language"] == "English"), 7)
        self.assertEqual(sum(1 for x in b2 if x["language"] == "Korean"), 1)

    def test_non_en_language_rotation_prefers_unscanned(self):
        vids = [
            _vid("ko1", "ck1", lang="Korean", mult=10.0),
            _vid("es1", "ce1", lang="Spanish", mult=5.0),
            _vid("fr1", "cf1", lang="French", mult=4.0),
        ]
        history = [{"id": "old_ko", "language": "Korean", "date": (TODAY - timedelta(days=1)).isoformat(), "field": "History", "model": "m"}]
        b = fs.choose({"videos": vids}, history=history, max_new=2, max_en=0, max_non_en=2)
        self.assertEqual({x["language"] for x in b}, {"Spanish", "French"})

    def test_12_attempt_cap_and_429_stop_guard(self):
        vids = [_vid(f"en{i}", f"c{i}", lang="English", cat=f"C{i}") for i in range(10)]
        calls = {"n": 0}

        def mock_429(model, body, key):
            calls["n"] += 1
            if calls["n"] == 2:
                raise urllib.error.HTTPError("https://example.com", 429, "Too Many Requests", {}, None)
            raise RuntimeError("transient")

        with tempfile.TemporaryDirectory() as td:
            res = fs.scan({"videos": vids}, td, today=TODAY, key="dummy-key", gemini_call=mock_429)
            self.assertEqual(res["stopped_reason"], "HTTP 429")
            self.assertEqual(res["attempts_used"], 2)
            self.assertEqual(res["attempts_limit"], 12)
            self.assertGreater(len(res["queue"]), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
