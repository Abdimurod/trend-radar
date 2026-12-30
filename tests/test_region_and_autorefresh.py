#!/usr/bin/env python3
"""Offline unit & adverse tests for discover.py strict ISO regionCode validation and retry policy."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import discover


REAL_SIX_QUERIES = [
    ["ja", "Japanese", "JAPAN", "Disasters & Survival", "南海トラフ シミュレーション もし"],
    ["en", "English", "UNITED STATES", "AI Drama", "Billionaire Posed as Beggar"],
    ["en", "English", "UNITED STATES", "Nature & Wildlife", "Wild Dogs Chased Ostrich"],
    ["es", "Spanish", "SPAIN", "Megaprojects & Engineering", "PROYECTOS IMPOSIBLES túnel peligroso"],
    ["en", "English", "UNITED KINGDOM", "Finance & Business", "Eddie Stobart Collapse Story"],
    ["sv", "Swedish", "SWEDEN", "Micro-Niches", "Yazoo Story Documentary"],
]


class TestDiscoverRegionAndRetry(unittest.TestCase):
    def test_normalize_region_code_valid_mappings(self) -> None:
        self.assertEqual(discover.normalize_region_code("JAPAN", "ja"), "JP")
        self.assertEqual(discover.normalize_region_code("UNITED STATES", "en"), "US")
        self.assertEqual(discover.normalize_region_code("SPAIN", "es"), "ES")
        self.assertEqual(discover.normalize_region_code("UNITED KINGDOM", "en"), "GB")
        self.assertEqual(discover.normalize_region_code("SWEDEN", "sv"), "SE")
        self.assertEqual(discover.normalize_region_code("UK", "en"), "GB")
        self.assertEqual(discover.normalize_region_code("  united states  ", "en"), "US")
        self.assertEqual(discover.normalize_region_code("DE", "de"), "DE")

    def test_normalize_region_code_rejects_invalid_and_never_defaults_to_us(self) -> None:
        for bad in ("ZZ", "XX", "EU", "AA", "QM", "XA", "GLOBAL", "WORLDWIDE", "ALL", "UNKNOWN_COUNTRY", "NARNIA", "", "   "):
            self.assertIsNone(
                discover.normalize_region_code(bad, "en"),
                f"Expected None for invalid regionCode={bad!r}, must NOT silently map to US",
            )
            self.assertIsNone(
                discover.normalize_region_code(bad, "ja"),
                f"Expected None for invalid regionCode={bad!r}",
            )

    def test_is_retryable_search_error(self) -> None:
        self.assertFalse(
            discover.is_retryable_search_error(
                RuntimeError("HTTP 400 (invalidRegionCode: The regionCode parameter specifies an invalid region code.)")
            )
        )
        self.assertFalse(discover.is_retryable_search_error(RuntimeError("HTTP 400 (badRequest: invalid)")))
        self.assertTrue(discover.is_retryable_search_error(RuntimeError("HTTP 429 (rateLimitExceeded: Quota exceeded)")))
        self.assertTrue(discover.is_retryable_search_error(RuntimeError("HTTP 503 (backendError: Service unavailable)")))
        self.assertTrue(discover.is_retryable_search_error(RuntimeError("HTTP 500 (internalError)")))
        self.assertTrue(discover.is_retryable_search_error(RuntimeError("urlopen error timed out")))

    def test_gemini_generated_queries_normalize_valid_and_drop_invalid(self) -> None:
        fake_rows = [
            ["ja", "Japanese", "JAPAN", "History", "ancient japan secret"],
            ["en", "English", "UNITED KINGDOM", "Business", "uk retail collapse"],
            ["sv", "Swedish", "SWEDEN", "Mystery", "svensk mystik doku"],
            ["en", "English", "ZZ", "Bad", "bad zz query"],
            ["en", "English", "XX", "Bad", "bad xx query"],
            ["de", "German", "EU", "Bad", "bad eu query"],
            ["en", "English", "NARNIA", "Bad", "bad unknown country"],
        ]
        with tempfile.TemporaryDirectory() as td:
            qb_path = Path(td) / "query_bank.json"
            qb_path.write_text("[]", encoding="utf-8")
            with mock.patch.object(discover, "_generate_query_rows", return_value=fake_rows), \
                 mock.patch.object(discover, "QUERY_BANK_PATH", qb_path):
                invented = discover.ai_invent_new_queries("fake-key", [], count=10)
                self.assertEqual([r[2] for r in invented], ["JP", "GB", "SE"])
                saved = json.loads(qb_path.read_text(encoding="utf-8"))
                self.assertEqual([r[2] for r in saved], ["JP", "GB", "SE"])

            data_path = Path(td) / "data.json"
            data_path.write_text(
                json.dumps({
                    "videos": [{
                        "channel_id": "UC123",
                        "language": "English",
                        "category": "Drama",
                        "title": "Sample Winner",
                        "duration": 600,
                        "views_per_sub": 20.0,
                        "channel_subs": 1000,
                    }]
                }),
                encoding="utf-8",
            )
            with mock.patch.object(discover, "_generate_query_rows", return_value=fake_rows), \
                 mock.patch.object(discover, "QUERY_BANK_PATH", qb_path):
                chained = discover.ai_chain_queries_from_winners("fake-key", count=10)
                self.assertEqual([r[2] for r in chained], ["JP", "GB", "SE"])

    def test_six_existing_retry_queries_preserved_invalid_iso_blocked_and_http_error_policy(self) -> None:
        """All 6 existing retry_queue queries are normalized and preserved;
        ZZ/XX/EU/UNKNOWN are never sent to YouTube API or re-queued;
        HTTP 400 is not re-queued while HTTP 429 and HTTP 503 stay in retry_queue."""
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            rot_path = td_path / "rotation_state.json"
            qb_path = td_path / "query_bank.json"
            ch_path = td_path / "channels.json"
            rc_path = td_path / "rejected_cache.json"

            pool = [
                ["en", "English", "ZZ", "Invalid", "invalid_zz_query"],
                ["en", "English", "XX", "Invalid", "invalid_xx_query"],
                ["de", "German", "EU", "Invalid", "invalid_eu_query"],
                ["en", "English", "MARS", "Invalid", "invalid_mars_query"],
                ["en", "English", "US", "Test", "perm_400_query"],
                ["en", "English", "US", "Test", "temp_429_query"],
                ["en", "English", "US", "Test", "temp_503_query"],
            ] + [["en", "English", "US", "Test", f"filler_query_{i}"] for i in range(25)]

            qb_path.write_text(json.dumps(pool), encoding="utf-8")
            ch_path.write_text("[]", encoding="utf-8")
            rc_path.write_text("{}", encoding="utf-8")
            rot_path.write_text(
                json.dumps({"offset": 0, "runs": 1, "retry_queue": REAL_SIX_QUERIES}, ensure_ascii=False),
                encoding="utf-8",
            )

            seen_calls: list[tuple[str, str]] = []

            def fake_api_get_json(endpoint: str, params: dict[str, str]):
                if endpoint == "search":
                    q = params["q"]
                    reg = params["regionCode"]
                    seen_calls.append((q, reg))
                    if q == "perm_400_query":
                        raise RuntimeError("HTTP 400 (badRequest: permanent client error)")
                    if q == "temp_429_query":
                        raise RuntimeError("HTTP 429 (rateLimitExceeded: Quota exceeded)")
                    if q == "temp_503_query":
                        raise RuntimeError("HTTP 503 (backendError: Service temporarily unavailable)")
                    return {"items": []}
                return {"items": []}

            argv = [
                "discover.py",
                "--rotate", "16",
                "--query-file", str(qb_path),
                "--rotation-file", str(rot_path),
                "--langs", "en,ja,es,sv,de",
            ]
            with mock.patch.object(sys, "argv", argv), \
                 mock.patch.object(discover, "api_get_json", side_effect=fake_api_get_json), \
                 mock.patch.object(discover, "load_api_key", return_value="fake-yt-key"), \
                 mock.patch.object(discover, "CHANNELS_PATH", ch_path), \
                 mock.patch.object(discover, "REJECTED_CACHE_PATH", rc_path), \
                 mock.patch.object(discover, "load_channel_cache", return_value={}):
                rc = discover.main()
            self.assertEqual(rc, 0)

            called_q_map = dict(seen_calls)
            # ZZ / XX / EU / MARS must NEVER reach YouTube API
            for bad_q in ("invalid_zz_query", "invalid_xx_query", "invalid_eu_query", "invalid_mars_query"):
                self.assertNotIn(bad_q, called_q_map, f"{bad_q} was mistakenly sent to API!")

            # Every call that reached API must use a real ISO country code
            for q, reg in seen_calls:
                self.assertIn(reg, discover.VALID_ISO_COUNTRY_CODES, f"Query {q!r} sent invalid regionCode={reg!r}")

            saved_rot = json.loads(rot_path.read_text(encoding="utf-8"))
            remaining_rq = saved_rot.get("retry_queue", [])
            remaining_q_map = {r[4]: r[2] for r in remaining_rq}

            # All 6 original queries must either have been executed with normalized ISO code OR remain in retry_queue with normalized ISO code
            expected_iso = {
                "南海トラフ シミュレーション もし": "JP",
                "Billionaire Posed as Beggar": "US",
                "Wild Dogs Chased Ostrich": "US",
                "PROYECTOS IMPOSIBLES túnel peligroso": "ES",
                "Eddie Stobart Collapse Story": "GB",
                "Yazoo Story Documentary": "SE",
            }
            for q_text, iso in expected_iso.items():
                in_called = q_text in called_q_map
                in_remaining = q_text in remaining_q_map
                self.assertTrue(in_called or in_remaining, f"Existing query lost: {q_text}")
                if in_called:
                    self.assertEqual(called_q_map[q_text], iso)
                if in_remaining:
                    self.assertEqual(remaining_q_map[q_text], iso)

            # Invalid region queries and HTTP 400 must NOT be in retry_queue
            for no_retry in ("invalid_zz_query", "invalid_xx_query", "invalid_eu_query", "invalid_mars_query", "perm_400_query"):
                self.assertNotIn(no_retry, remaining_q_map)
            # HTTP 429 and HTTP 503 MUST be in retry_queue
            self.assertIn("temp_429_query", remaining_q_map)
            self.assertIn("temp_503_query", remaining_q_map)


if __name__ == "__main__":
    unittest.main(verbosity=2)
