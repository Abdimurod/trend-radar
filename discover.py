#!/usr/bin/env python3
"""Hunt extreme outlier (5x, 10x, 50x, 100x+) YouTube channels across the Top 7 high-RPM languages."""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import statistics
import sys
import time
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fetch import (
    CHANNELS_PATH,
    MIN_DURATION_SEC,
    PLAYLIST_LIMIT,
    api_get_json,
    compute_age_days,
    load_api_key,
    load_channel_cache,
    parse_iso_duration,
    sanitize_error,
    save_channel_cache,
)

QUERY_BANK_PATH = CHANNELS_PATH.parent / "query_bank.json"
ROTATION_STATE_PATH = CHANNELS_PATH.parent / "rotation_state.json"
REJECTED_CACHE_PATH = CHANNELS_PATH.parent / "rejected_cache.json"


def load_rejected_cache(ttl_days: int = 14) -> dict[str, int]:
    """Load channel IDs already rejected within ttl_days so we never re-scan them."""
    if not REJECTED_CACHE_PATH.exists():
        return {}
    try:
        raw = json.loads(REJECTED_CACHE_PATH.read_text(encoding="utf-8"))
        cutoff = int(time.time()) - ttl_days * 86400
        return {k: int(v) for k, v in raw.items() if int(v) >= cutoff}
    except Exception:
        return {}


def save_rejected_cache(rc: dict[str, int]) -> None:
    try:
        REJECTED_CACHE_PATH.write_text(json.dumps(rc, indent=2), encoding="utf-8")
    except Exception:
        pass

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ALLOWED_COUNTRIES = {
    "US", "GB", "CA", "AU", "NZ", "IE", "SG",
    "DE", "CH", "AT", "LU",
    "FR", "BE", "NL", "SE", "NO", "DK", "FI", "IS",
    "ES", "MX", "CL", "CO", "AR",
    "PL", "IT",
    "JP", "KR",
    "CZ", "PT", "BR", "IL", "HR", "BG", "HU", "RO", "SK",
    "RU", "KZ", "UA",
}

TOP7_LANG_PREFIXES = {
    "en": "English",
    "de": "German",
    "fr": "French",
    "nl": "Dutch",
    "ja": "Japanese",
    "ko": "Korean",
    "es": "Spanish",
    "sv": "Swedish",
    "no": "Norwegian",
    "nb": "Norwegian",
    "nn": "Norwegian",
    "da": "Danish",
    "fi": "Finnish",
    "pl": "Polish",
    "it": "Italian",
    "cs": "Czech",
    "pt": "Portuguese",
    "he": "Hebrew",
    "iw": "Hebrew",
    "hr": "Croatian",
    "bg": "Bulgarian",
    "hu": "Hungarian",
    "ro": "Romanian",
    "sk": "Slovak",
    "ru": "Russian",
}

CYRILLIC_RE = re.compile(r"[\u0400-\u04FF]")
BLOCKED_SCRIPTS_RE = re.compile(r"[\u0600-\u06FF\u0900-\u097F\u0980-\u09FF\u0B80-\u0BFF]")
CJK_RE = re.compile(r"[\u3040-\u30FF\u4E00-\u9FFF]")
HANGUL_RE = re.compile(r"[\uAC00-\uD7AF\u1100-\u11FF\u3130-\u318F]")
LOW_RPM_MARKERS_RE = re.compile(
    r"\b(hindi|urdu|katha|kahani|bharat|pakistan|bangla|tamil|telugu|marathi|dubbed in hindi)\b",
    re.IGNORECASE,
)
import faceless_filter

NON_FACELESS_RE = faceless_filter.NON_FACELESS_RE

REGION_NAME_TO_ISO: dict[str, str] = {
    "JAPAN": "JP",
    "UNITED STATES": "US",
    "UNITED STATES OF AMERICA": "US",
    "USA": "US",
    "U.S.": "US",
    "U.S.A.": "US",
    "AMERICA": "US",
    "SPAIN": "ES",
    "UNITED KINGDOM": "GB",
    "UK": "GB",
    "GREAT BRITAIN": "GB",
    "BRITAIN": "GB",
    "ENGLAND": "GB",
    "SWEDEN": "SE",
    "GERMANY": "DE",
    "FRANCE": "FR",
    "NETHERLANDS": "NL",
    "THE NETHERLANDS": "NL",
    "HOLLAND": "NL",
    "SOUTH KOREA": "KR",
    "KOREA": "KR",
    "REPUBLIC OF KOREA": "KR",
    "NORWAY": "NO",
    "DENMARK": "DK",
    "FINLAND": "FI",
    "POLAND": "PL",
    "ITALY": "IT",
    "CZECH REPUBLIC": "CZ",
    "CZECHIA": "CZ",
    "PORTUGAL": "PT",
    "BRAZIL": "BR",
    "MEXICO": "MX",
    "ISRAEL": "IL",
    "CROATIA": "HR",
    "BULGARIA": "BG",
    "HUNGARY": "HU",
    "ROMANIA": "RO",
    "SLOVAKIA": "SK",
    "RUSSIA": "RU",
    "RUSSIAN FEDERATION": "RU",
    "CANADA": "CA",
    "AUSTRALIA": "AU",
    "NEW ZEALAND": "NZ",
    "IRELAND": "IE",
    "SINGAPORE": "SG",
    "SWITZERLAND": "CH",
    "AUSTRIA": "AT",
    "BELGIUM": "BE",
    "LUXEMBOURG": "LU",
    "ICELAND": "IS",
    "CHILE": "CL",
    "COLOMBIA": "CO",
    "ARGENTINA": "AR",
    "KAZAKHSTAN": "KZ",
    "UKRAINE": "UA",
}

# Official ISO 3166-1 alpha-2 country codes (excludes reserved/non-country codes like ZZ, XX, EU, UK)
VALID_ISO_COUNTRY_CODES: frozenset[str] = frozenset(
    "AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ "
    "BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ BR BS BT BV BW BY BZ "
    "CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ "
    "DE DJ DK DM DO DZ EC EE EG EH ER ES ET FI FJ FK FM FO FR "
    "GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS GT GU GW GY "
    "HK HM HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO JP "
    "KE KG KH KI KM KN KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV LY "
    "MA MC MD ME MF MG MH MK ML MM MN MO MP MQ MR MS MT MU MV MW MX MY MZ "
    "NA NC NE NF NG NI NL NO NP NR NU NZ OM "
    "PA PE PF PG PH PK PL PM PN PR PS PT PW PY QA RE RO RS RU RW "
    "SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV SX SY SZ "
    "TC TD TF TG TH TJ TK TL TM TN TO TR TT TV TW TZ UA UG UM US UY UZ "
    "VA VC VE VG VI VN VU WF WS YE YT ZA ZM ZW".split()
)

_HTTP_STATUS_RE = re.compile(r"\bHTTP\s+(\d{3})\b", re.IGNORECASE)


def normalize_region_code(region_code: str | None, lang_code: str | None = None) -> str | None:
    """Validate and normalize regionCode against official ISO 3166-1 alpha-2 codes.

    Returns None for invalid/unknown codes (e.g. ZZ, XX, EU, unknown names) instead of
    silently rewriting them to US.
    """
    raw = re.sub(r"\s+", " ", (region_code or "").strip()).upper()
    if not raw:
        return None
    if raw in REGION_NAME_TO_ISO:
        mapped = REGION_NAME_TO_ISO[raw]
        return mapped if mapped in VALID_ISO_COUNTRY_CODES else None
    if raw in VALID_ISO_COUNTRY_CODES:
        return raw
    return None


def normalize_query_row(row: list[Any] | tuple[Any, ...]) -> tuple[str, str, str, str, str] | None:
    """Return a 5-tuple query row with a verified ISO 3166-1 alpha-2 regionCode, or None if invalid."""
    lc = str(row[0]).strip().lower()
    ln = str(row[1]).strip()
    reg = normalize_region_code(str(row[2]), lc)
    if reg is None:
        return None
    cat = str(row[3]).strip()
    q = str(row[4]).strip()
    if not (lc and ln and cat and q):
        return None
    return (lc, ln, reg, cat, q)


def is_retryable_search_error(exc: Exception | str) -> bool:
    """Return False for permanent HTTP 400 / invalid parameter errors; True for transient 429/503/network errors."""
    msg = str(exc)
    low = msg.lower()
    code = getattr(exc, "code", None)
    if code is None:
        m = _HTTP_STATUS_RE.search(msg)
        if m:
            try:
                code = int(m.group(1))
            except ValueError:
                code = None
    if code == 400 or "invalidregioncode" in low or "invalidparameter" in low or "badrequest" in low:
        return False
    if code is not None and 400 <= code < 500 and code not in (403, 408, 429):
        return False
    return True

# (lang_code, language_label, regionCode, category, query)
ALL_QUERIES: list[tuple[str, str, str, str, str]] = [
    ("en", "English", "US", "Documentary / History", "forgotten history documentary"),
    ("en", "English", "US", "Mystery / UFO", "unexplained mystery documentary"),
    ("de", "German", "DE", "Mystery / UFO", "ungelöste rätsel doku"),
    ("de", "German", "DE", "Documentary / History", "vergessene geschichte dokumentation"),
    ("fr", "French", "FR", "Mystery / UFO", "mystère inexpliqué documentaire"),
    ("fr", "French", "FR", "Documentary / History", "histoire oubliée documentaire"),
    ("nl", "Dutch", "NL", "Mystery / UFO", "mysterie documentaire"),
    ("nl", "Dutch", "NL", "Documentary / History", "geschiedenis documentaire"),
    ("ja", "Japanese", "JP", "Mystery / UFO", "未解決事件 ミステリー ドキュメンタリー"),
    ("ja", "Japanese", "JP", "Documentary / History", "歴史 ミステリー 解説"),
    ("ko", "Korean", "KR", "Mystery / UFO", "미스터리 다큐멘터리"),
    ("ko", "Korean", "KR", "Documentary / History", "역사 미스터리"),
    ("es", "Spanish", "ES", "Mystery / UFO", "misterios sin resolver documental"),
    ("es", "Spanish", "ES", "Documentary / History", "historia oculta documental"),
    ("sv", "Swedish", "SE", "Documentary / History", "dokumentär historia"),
    ("sv", "Swedish", "SE", "Mystery / UFO", "olösta mysterier dokumentär"),
    ("no", "Norwegian", "NO", "Documentary / History", "historie dokumentar"),
    ("no", "Norwegian", "NO", "Mystery / UFO", "mysterier dokumentar"),
    ("da", "Danish", "DK", "Documentary / History", "historie dokumentar"),
    ("da", "Danish", "DK", "Mystery / UFO", "mysterier dokumentar"),
    ("pl", "Polish", "PL", "Documentary / History", "historia dokument"),
    ("pl", "Polish", "PL", "Mystery / UFO", "niewyjaśnione tajemnice dokument"),
    ("it", "Italian", "IT", "Documentary / History", "storia documentario"),
    ("it", "Italian", "IT", "Mystery / UFO", "misteri irrisolti documentario"),
    ("en", "English", "US", "Human History", "human evolution prehistory documentary"),
    ("en", "English", "US", "Human History", "stone age ancient humans documentary"),
    ("en", "English", "US", "Human History", "ancient civilizations documentary"),
    ("de", "German", "DE", "Human History", "menschheitsgeschichte steinzeit doku"),
    ("fr", "French", "FR", "Human History", "histoire de l'humanité préhistoire documentaire"),
    ("es", "Spanish", "ES", "Human History", "historia de la humanidad prehistoria documental"),
    ("en", "English", "US", "Finance & Business", "how company collapsed business documentary"),
    ("en", "English", "US", "Finance & Business", "psychology of money wealth history explained"),
    ("en", "English", "US", "Finance & Business", "retirement pension rules finance explained"),
    ("de", "German", "DE", "Finance & Business", "wie konzern scheiterte wirtschaft doku"),
    ("fr", "French", "FR", "Finance & Business", "comment entreprise faillite histoire business"),
    ("es", "Spanish", "ES", "Finance & Business", "historia de empresas finanzas documental"),
    ("en", "English", "US", "True Crime", "unsolved true crime documentary faceless"),
    ("en", "English", "US", "Disasters", "worst engineering aviation disaster documentary"),
    ("de", "German", "DE", "True Crime", "ungelöster kriminalfall doku"),
    ("fr", "French", "FR", "Disasters", "catastrophe aérienne documentaire"),
    ("en", "English", "US", "Science & Space", "space mystery universe documentary explained"),
    ("en", "English", "US", "Science & Space", "deep sea ocean mystery science documentary"),
    ("de", "German", "DE", "Science & Space", "weltraum universum rätsel wissenschaft doku"),
    ("fr", "French", "FR", "Science & Space", "mystère espace univers science documentaire"),
    ("en", "English", "US", "Psychology & Behavior", "human psychology cognitive bias documentary"),
    ("en", "English", "US", "Psychology & Behavior", "stoicism philosophy human behavior video essay"),
    ("de", "German", "DE", "Psychology & Behavior", "psychologie manipulation menschliches verhalten"),
    ("es", "Spanish", "ES", "Psychology & Behavior", "psicologia comportamiento humano documental"),
    ("en", "English", "US", "Object & Brand Histories", "strange history of everyday objects documentary"),
    ("en", "English", "US", "Object & Brand Histories", "how it was really made history explained"),
    ("en", "English", "US", "Military & Geopolitics", "military battle tactics animated history documentary"),
    ("en", "English", "US", "Military & Geopolitics", "cold war secret operations geopolitics documentary"),
    ("en", "English", "US", "Micro-Niches", "untold story documentary"),
    ("en", "English", "US", "Micro-Niches", "strange history of"),
    ("en", "English", "US", "Micro-Niches", "what really happened to documentary"),
    ("en", "English", "US", "Micro-Niches", "the secret history of"),
    ("en", "English", "US", "Micro-Niches", "rise and fall of documentary"),
    ("en", "English", "US", "Micro-Niches", "dark history documentary"),
    ("en", "English", "US", "Micro-Niches", "why nobody talks about"),
    ("en", "English", "US", "Micro-Niches", "how it was really made"),
    ("en", "English", "US", "Micro-Niches", "forgotten story explained"),
    ("de", "German", "DE", "Micro-Niches", "die wahre geschichte von doku"),
    ("fr", "French", "FR", "Micro-Niches", "la vraie histoire de documentaire"),
    ("es", "Spanish", "ES", "Micro-Niches", "la verdadera historia de documental"),
]

MIN_VIEWS_BY_LANG = {
    "English": 100_000,
    "German": 50_000,
    "French": 50_000,
    "Japanese": 50_000,
    "Korean": 50_000,
    "Spanish": 50_000,
    "Dutch": 5_000,
    "Swedish": 5_000,
    "Norwegian": 5_000,
    "Danish": 5_000,
    "Finnish": 5_000,
    "Polish": 30_000,
    "Italian": 30_000,
    "Czech": 10_000,
    "Portuguese": 50_000,
    "Hebrew": 10_000,
    "Croatian": 5_000,
    "Bulgarian": 5_000,
    "Hungarian": 10_000,
    "Romanian": 10_000,
    "Slovak": 5_000,
    "Russian": 50_000,
}

MIN_CANDIDATE_DURATION = 240
MAX_CANDIDATES_PER_LANG = 25
MAX_KEEP_PER_LANG = 20
MIN_CHANNEL_VIDEOS = 5
PRIMARY_OUTLIER = 5.0
FALLBACK_OUTLIER = 2.5


def chunked(seq: list[str], size: int) -> list[list[str]]:
    """Split a list into chunks of up to size items."""
    return [seq[i : i + size] for i in range(0, len(seq), size)]


def load_query_pool() -> list[tuple[str, str, str, str, str]]:
    """Load rotating query bank from query_bank.json, falling back to ALL_QUERIES."""
    if QUERY_BANK_PATH.exists():
        try:
            raw = json.loads(QUERY_BANK_PATH.read_text(encoding="utf-8-sig"))
            parsed = [
                (str(row[0]), str(row[1]), str(row[2]), str(row[3]), str(row[4]))
                for row in raw
                if isinstance(row, list) and len(row) >= 5
            ]
            if parsed:
                return parsed
        except Exception:
            pass
    return list(ALL_QUERIES)


def is_clean_for_language(text: str, language: str) -> bool:
    """Validate script and reject low-RPM markers for the target language."""
    if not text:
        return True
    if BLOCKED_SCRIPTS_RE.search(text):
        return False
    if language not in ("Bulgarian", "Russian") and CYRILLIC_RE.search(text):
        return False
    if LOW_RPM_MARKERS_RE.search(text):
        return False
    if NON_FACELESS_RE.search(text):
        return False
    if language not in ("Japanese", "Korean"):
        if CJK_RE.search(text) or HANGUL_RE.search(text):
            return False
    return True


def detect_top7_lang(snippet: dict[str, Any], expected_lang: str) -> str | None:
    """Verify snippet language tags match one of the Top 7 languages."""
    for key in ("defaultAudioLanguage", "defaultLanguage"):
        raw = (snippet.get(key) or "").strip().lower()
        if raw:
            prefix = raw.split("-", 1)[0].split("_", 1)[0]
            return TOP7_LANG_PREFIXES.get(prefix)
    return expected_lang


def scan_candidate_channel(
    ch_meta: dict[str, Any],
    api_key: str,
    fresh_days: int = 0,
    fresh_min_views: int = 20_000,
    min_views_per_sub: float = 0.0,
    fresh_min_vpd: float = 0.0,
) -> dict[str, Any] | None:
    """Compute true long-form median views and max outlier multiplier for one candidate."""
    uploads_id = ch_meta["uploads_playlist_id"]
    target_lang = ch_meta["language"]
    fresh_cutoff = (
        datetime.now(timezone.utc) - timedelta(days=fresh_days)
        if fresh_days > 0
        else None
    )
    try:
        pl_data = api_get_json(
            "playlistItems",
            {
                "part": "contentDetails",
                "playlistId": uploads_id,
                "maxResults": "50",
                "key": api_key,
            },
        )
        video_ids = [
            it["contentDetails"]["videoId"]
            for it in (pl_data.get("items") or [])
            if it.get("contentDetails", {}).get("videoId")
        ]
        if not video_ids:
            return None

        vid_data = api_get_json(
            "videos",
            {
                "part": "snippet,statistics,contentDetails",
                "id": ",".join(video_ids[:50]),
                "key": api_key,
            },
        )

        views_list: list[int] = []
        sample_vids: list[tuple[str, str]] = []
        best_title = ""
        best_views = 0
        fresh_best_views = 0
        fresh_best_vpd = 0.0
        for item in vid_data.get("items") or []:
            dur_sec = parse_iso_duration(item.get("contentDetails", {}).get("duration"))
            if dur_sec is None or dur_sec < MIN_DURATION_SEC:
                continue
            snippet = item.get("snippet", {})
            title = snippet.get("title") or ""
            if not is_clean_for_language(title, target_lang):
                return None
            if detect_top7_lang(snippet, target_lang) is None:
                return None

            raw_views = item.get("statistics", {}).get("viewCount")
            if raw_views is None:
                continue
            views = int(raw_views)
            if views <= 0:
                continue
            if fresh_cutoff is not None:
                raw_pub = snippet.get("publishedAt") or ""
                if raw_pub:
                    try:
                        pub_dt = datetime.fromisoformat(raw_pub.replace("Z", "+00:00"))
                        if pub_dt >= fresh_cutoff:
                            if views > fresh_best_views:
                                fresh_best_views = views
                            age_f = max(1.0, (datetime.now(timezone.utc) - pub_dt).total_seconds() / 86400.0)
                            vpd_now = views / age_f
                            if vpd_now > fresh_best_vpd:
                                fresh_best_vpd = vpd_now
                    except ValueError:
                        pass
            views_list.append(views)
            if len(sample_vids) < 3:
                sample_vids.append((item["id"], title or item["id"]))
            if views > best_views:
                best_views = views
                best_title = title or item["id"]
            if len(views_list) >= PLAYLIST_LIMIT:
                break

        if len(views_list) == 0:
            return None
        is_sparse_early = 1 <= len(views_list) < MIN_CHANNEL_VIDEOS
        if is_sparse_early:
            # Never auto-reject strong 1-4 video channels; require real breakout signal instead
            sub_chk = ch_meta.get("subscriber_count") or 0
            vps_chk = (best_views / sub_chk) if sub_chk > 0 else 0.0
            if best_views < max(10000, fresh_min_views) and vps_chk < max(5.0, min_views_per_sub):
                return None
        if fresh_days > 0:
            fresh_ok = (fresh_best_views >= fresh_min_views) or (
                fresh_min_vpd > 0 and fresh_best_vpd >= fresh_min_vpd
            )
            if not fresh_ok:
                return None

        sub_count = ch_meta.get("subscriber_count") or 0
        views_per_sub = round(best_views / sub_count, 2) if sub_count > 0 else None
        if min_views_per_sub > 0:
            if sub_count <= 0 or views_per_sub is None or views_per_sub < min_views_per_sub:
                return None

        median_views = int(round(statistics.median(views_list)))
        if median_views <= 0:
            return None

        max_multiplier = round(best_views / median_views, 2)
        return {
            **ch_meta,
            "median_views": median_views,
            "video_count": len(views_list),
            "early_sparse_catalog": is_sparse_early,
            "signal_tier": "EARLY" if is_sparse_early else "STANDARD",
            "max_multiplier": max_multiplier,
            "best_views": best_views,
            "best_title": best_title,
            "fresh_best_views": fresh_best_views,
            "views_per_sub": views_per_sub,
            "sample_vids": sample_vids,
        }
    except Exception:
        return None


def load_gemini_key() -> str | None:
    """Load GEMINI_API_KEY from environment or local .env file."""
    val = os.environ.get("GEMINI_API_KEY", "").strip()
    if val:
        return val
    env_path = CHANNELS_PATH.parent / ".env"
    if env_path.exists():
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == "GEMINI_API_KEY":
                cleaned = v.strip().strip('"').strip("'")
                if cleaned:
                    return cleaned
    return None


def _generate_query_rows(key: str, prompt: str, temperature: float) -> list:
    """Retry transient failures and malformed output once on the alternate model."""
    import reliability
    payload = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": temperature, "maxOutputTokens": 1800,
            "responseMimeType": "application/json",
            "responseSchema": {"type": "ARRAY", "items": {"type": "ARRAY",
                "minItems": 5, "maxItems": 5, "items": {"type": "STRING"}}}},
    }).encode("utf-8")
    for model in ("gemini-flash-lite-latest", "gemini-3.5-flash-lite"):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        req = urllib.request.Request(url, data=payload, headers={
            "Content-Type": "application/json", "x-goog-api-key": key}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                raw = json.load(resp)
            rows = json.loads(raw["candidates"][0]["content"]["parts"][0]["text"])
            if isinstance(rows, list):
                return [r for r in rows if isinstance(r, list) and len(r)==5 and all(isinstance(x,str) for x in r)]
            raise ValueError("Expected query array")
        except Exception as exc:
            code = getattr(exc, "code", None)
            reliability.log_diagnostic("discover.query_generation", "WARN", f"{model} {code or type(exc).__name__}")
            if code and code not in (404, 408, 429, 500, 502, 503, 504):
                break
    return []


def ai_invent_new_queries(
    gemini_key: str | None,
    existing_pool: list[tuple[str, str, str, str, str]],
    count: int = 8,
) -> list[tuple[str, str, str, str, str]]:
    """Use Gemini to autonomously invent fresh, emerging faceless 8+ min YouTube search queries."""
    if not gemini_key:
        return []
    existing_set = {(q[0].lower(), q[4].lower()) for q in existing_pool}
    sample_cats = sorted({q[3] for q in existing_pool})
    sample_winners: list[str] = []
    data_path = QUERY_BANK_PATH.parent / "data.json"
    if data_path.exists():
        try:
            d = json.loads(data_path.read_text(encoding="utf-8"))
            vids = sorted(d.get("videos", []), key=lambda v: v.get("views_per_sub") or 0, reverse=True)
            sample_winners = [v.get("title", "")[:70] for v in vids[:8] if v.get("title")]
        except Exception:
            pass

    prompt = (
        f"You are an elite YouTube faceless niche hunter (like NexLev / NicheLix). Invent {count} natural, repeatable "
        "YouTube search queries (2 to 4 words each — how real viral videos are titled, NOT academic jargon) to find "
        "profitable 8+ minute faceless niches with high demand and low competition.\n"
        "Focus on repeatable channel concepts: AI cinema/sci-fi/drama, sleep documentaries, true crime/bodycam, "
        "disasters/survival, 3D what-if/comparisons, stickman explainers, quizzes/riddles, business collapses, "
        "psychology/stoicism, ancient/medieval life, geography/maps, gaming lore.\n"
        "Strictly NO talking-head vlogs, podcasts, TV news, or academic 6-word phrases.\n"
        f"Existing categories: {', '.join(sample_cats)}\n"
        "If you spot a strong emerging 2026 faceless format that doesn't fit cleanly above, CREATE a new concise Category Name (2-3 words).\n"
        f"Recent winning outlier titles: {json.dumps(sample_winners, ensure_ascii=False)}\n"
        "Return ONLY a JSON array of arrays: "
        '[["en","English","US","Category Name","short natural query"], ...]. '
        "Use mostly English ('en','English','US') plus 2-3 high-RPM languages ('de','fr','es','ja','ko')."
    )
    try:
        rows = _generate_query_rows(gemini_key, prompt, 0.8)
        out: list[tuple[str, str, str, str, str]] = []
        for r in rows:
            if not isinstance(r, list) or len(r) != 5:
                continue
            lc, ln, reg, cat, q = [str(x).strip() for x in r]
            if not (lc and ln and reg and cat and q):
                continue
            reg_norm = normalize_region_code(reg, lc)
            if reg_norm is None:
                continue
            if (lc.lower(), q.lower()) in existing_set:
                continue
            existing_set.add((lc.lower(), q.lower()))
            out.append((lc.lower(), ln, reg_norm, cat, q))
            if len(out) >= count:
                break
        if out and QUERY_BANK_PATH.exists():
            try:
                import reliability
                qb = json.loads(QUERY_BANK_PATH.read_text(encoding="utf-8"))
                qb.extend([list(x) for x in out])
                reliability.atomic_write_json(QUERY_BANK_PATH, qb)
            except Exception as exc:
                import reliability
                reliability.log_diagnostic("discover.query_bank", "WARN", f"Failed updating query_bank: {exc}")
        return out
    except Exception as exc:
        import reliability
        reliability.log_diagnostic("discover.ai_explore", "WARN", f"AI explorer failed: {exc}")
        return []


def ai_chain_queries_from_winners(
    gemini_key: str | None,
    count: int = 6,
) -> list[tuple[str, str, str, str, str]]:
    """Snowball/chain search: extract title patterns from top 8+ min breakout videos to find sibling channels."""
    data_path = QUERY_BANK_PATH.parent / "data.json"
    if not gemini_key or not data_path.exists():
        return []
    try:
        d = json.loads(data_path.read_text(encoding="utf-8"))
        winners = [
            v for v in d.get("videos", [])
            if (v.get("duration") or 0) >= 480
            and (v.get("views_per_sub") or 0) >= 10.0
            and (v.get("channel_subs") or 999999) <= 50_000
        ]
        winners.sort(key=lambda x: (x.get("views_per_sub") or 0), reverse=True)
        # Pick up to 10 distinct winning channels/titles
        seen_ch = set()
        samples: list[dict[str, str]] = []
        for v in winners:
            cid = v.get("channel_id")
            if cid in seen_ch:
                continue
            seen_ch.add(cid)
            samples.append({
                "lang": v.get("language", "English"),
                "cat": v.get("category", "Micro-Niches"),
                "title": (v.get("title") or "")[:90],
            })
            if len(samples) >= 10:
                break
        if not samples:
            return []
    except Exception:
        return []

    prompt = (
        f"Look at these {len(samples)} viral 8+ min faceless YouTube breakout titles from small channels. "
        f"Generate {count} snowball search queries (3 to 5 words each) that will find OTHER small copycat/sibling channels "
        "making the EXACT SAME format/micro-niche.\n"
        f"Winning titles: {json.dumps(samples, ensure_ascii=False)}\n"
        "Return ONLY a JSON array of arrays: "
        '[["en","English","US","Category Name","snowball search query"], ...].'
    )
    try:
        rows = _generate_query_rows(gemini_key, prompt, 0.6)
        out: list[tuple[str, str, str, str, str]] = []
        for r in rows:
            if not isinstance(r, list) or len(r) != 5:
                continue
            lc, ln, reg, cat, q = [str(x).strip() for x in r]
            if not (lc and ln and cat and q):
                continue
            reg_norm = normalize_region_code(reg, lc)
            if reg_norm is None:
                continue
            out.append((lc.lower(), ln, reg_norm, cat, q))
            if len(out) >= count:
                break
        return out
    except Exception:
        return []


def ai_audit_faceless_channel(item: dict[str, Any], gemini_key: str | None) -> dict[str, Any]:
    """Audit whether a channel is faceless using Gemini Vision on up to 3 thumbnails.

    Returns explicit status:
      CONFIRMED | REJECTED | UNVERIFIED | API_ERROR | INSUFFICIENT_DATA
    Never treats AI/network errors or missing keys as CONFIRMED faceless.
    """
    import reliability

    if not gemini_key:
        return {"status": "UNVERIFIED", "faceless": None, "reason": "no_gemini_key", "category": item.get("category", ""), "model": ""}
    sample_vids = item.get("sample_vids") or []
    if not sample_vids:
        return {"status": "INSUFFICIENT_DATA", "faceless": None, "reason": "no_sample_videos", "category": item.get("category", ""), "model": ""}

    parts: list[dict[str, Any]] = []
    titles = [t for _, t in sample_vids[:3] if t]
    loaded_frames = 0
    for vid_id, _ in sample_vids[:3]:
        if not vid_id:
            continue
        try:
            req = urllib.request.Request(
                f"https://i.ytimg.com/vi/{vid_id}/mqdefault.jpg",
                headers={"User-Agent": "TrendRadar/2.1"},
            )
            with urllib.request.urlopen(req, timeout=8) as resp:
                img_b64 = base64.b64encode(resp.read()).decode("ascii")
            parts.append({"inline_data": {"mime_type": "image/jpeg", "data": img_b64}})
            loaded_frames += 1
        except Exception as exc:
            reliability.log_diagnostic("discover.thumb_fetch", "WARN", f"Thumb fetch failed for {vid_id}: {exc}")
            continue

    if loaded_frames == 0 and not titles:
        return {"status": "INSUFFICIENT_DATA", "faceless": None, "reason": "no_thumbnails_or_titles", "category": item.get("category", ""), "model": ""}

    valid_cats = (
        "Documentary / History, Human History, Ancient & Medieval Life, Sleep History, "
        "True Crime, Bodycam, Mystery / UFO, Disasters & Survival, Nature & Wildlife, "
        "Science & Space, Tech & AI, Finance & Business, Business Collapses, "
        "Military & Geopolitics, Psychology & Behavior, Stoicism & Wisdom, Health & Longevity, "
        "AI Drama, AI Sci-Fi & Fantasy, AI Horror, Gaming Lore & 3D Stories, "
        "Megaprojects & Engineering, Luxury & Wealth, Quizzes & Riddles, Micro-Niches"
    )
    prompt = (
        f"You are a strict YouTube faceless-channel auditor. Channel: '{item.get('name')}' "
        f"(Language: {item.get('language')}, Initial Category: {item.get('category')}). "
        f"Sample video titles: {titles}.\n"
        "Inspect the thumbnails and titles carefully.\n"
        f"Also pick the TRUE best-fitting category for the channel's actual content from: [{valid_cats}].\n"
        "Return JSON ONLY: {\"faceless\": true/false, \"reason\": \"short 5-word reason\", \"category\": \"Exact Category From List\"}.\n"
        "Set faceless=false (REJECT) if this is ANY of:\n"
        "- TV broadcast, TV network/syndicator, talk show, studio panel, news desk, reality TV, street interviews\n"
        "- Podcast, host with microphone, talking-head vlogger, reaction channel, personal commentary\n"
        "- Reposted commercial/Hollywood movies, celebrity gossip, kids cartoons, or software tutorials\n"
        "Set faceless=true (APPROVE) ONLY if it is an independent faceless creator (narrated documentary, "
        "history, mystery, true crime, AI drama/story, nature/wildlife, science, animation, or map explainer). "
        "Note: showing a historical figure, crime subject, or AI-generated character on a thumbnail is OK as long as it is not a TV show or host."
    )
    parts.append({"text": prompt})

    payload = json.dumps(
        {
            "contents": [{"parts": parts}],
            "generationConfig": {"temperature": 0.0, "responseMimeType": "application/json"},
        }
    ).encode("utf-8")

    last_err: Exception | None = None
    for model_name in ("gemini-flash-lite-latest", "gemini-3.5-flash-lite"):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={gemini_key}"
        try:
            req = urllib.request.Request(
                url,
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
            text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I).strip()
            parsed = json.loads(text)
            if not isinstance(parsed, dict) or "faceless" not in parsed or not isinstance(parsed.get("faceless"), bool):
                raise ValueError("Missing boolean 'faceless' in Gemini response")
            ai_cat = str(parsed.get("category") or "").strip()
            if ai_cat and ai_cat in valid_cats:
                item["category"] = ai_cat
            is_face = bool(parsed["faceless"])
            reason = str(parsed.get("reason") or ("confirmed_faceless" if is_face else "non_faceless")).strip()
            return {
                "status": "CONFIRMED" if is_face else "REJECTED",
                "faceless": is_face,
                "reason": reason,
                "category": item.get("category", ""),
                "model": model_name,
            }
        except urllib.error.HTTPError as he:
            last_err = he
            if he.code in (503, 429, 404):
                time.sleep(1.2)
                continue
            break
        except Exception as exc:
            last_err = exc
            break

    err_name = type(last_err).__name__ if last_err else "UnknownError"
    reliability.log_diagnostic("discover.ai_audit_faceless", "WARN", f"Faceless AI audit error for {item.get('name')}: {last_err}")
    return {
        "status": "API_ERROR",
        "faceless": None,
        "reason": f"api_error:{err_name}",
        "category": item.get("category", ""),
        "model": "",
    }


def ai_is_faceless_channel(item: dict[str, Any], gemini_key: str | None) -> tuple[bool, str]:
    """Boolean convenience wrapper: returns True ONLY when status == CONFIRMED."""
    res = ai_audit_faceless_channel(item, gemini_key)
    return res["status"] == "CONFIRMED", f"{res['status']}: {res['reason']}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Hunt breakout channels across Top 7 YouTube languages.")
    parser.add_argument(
        "--langs",
        default=",".join(TOP7_LANG_PREFIXES.keys()),
        help="Comma-separated language codes (e.g. de,fr,nl,ja,ko,es)",
    )
    parser.add_argument(
        "--category",
        default="",
        help="Optional exact category filter (e.g. 'Human History')",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=365,
        help="Lookback window in days for search publishedAfter (default: 365)",
    )
    parser.add_argument(
        "--max-subs",
        type=int,
        default=0,
        help="Optional max subscriber count to skip giant channels (0 = no cap)",
    )
    parser.add_argument(
        "--max-seed-views",
        type=int,
        default=0,
        help="Optional max seed video views to skip top viral giants (0 = no cap)",
    )
    parser.add_argument(
        "--min-duration",
        type=int,
        default=MIN_CANDIDATE_DURATION,
        help=f"Minimum seed video duration in seconds (default: {MIN_CANDIDATE_DURATION})",
    )
    parser.add_argument(
        "--fresh-days",
        type=int,
        default=0,
        help="Require a recent spike video published within the last N days (0 = disabled)",
    )
    parser.add_argument(
        "--fresh-min-views",
        type=int,
        default=20_000,
        help="Minimum views required on the recent spike video when --fresh-days > 0 (default: 20000)",
    )
    parser.add_argument(
        "--max-channel-age-days",
        type=int,
        default=0,
        help="Optional max channel age in days to target newly opened channels (0 = no cap)",
    )
    parser.add_argument(
        "--fresh-min-vpd",
        type=float,
        default=0.0,
        help="Optional minimum views/day for fresh videos (e.g. 5000 catches 10K in 1 day; 0 = disabled)",
    )
    parser.add_argument(
        "--min-views-per-sub",
        type=float,
        default=0.0,
        help="Minimum best_views / subscriber_count ratio (e.g. 5.0 for 5x+ subs; 0 = disabled)",
    )
    parser.add_argument(
        "--rotate",
        type=int,
        default=0,
        help="Pick the next N queries from the rotating query bank and advance rotation_state.json (0 = disabled)",
    )
    parser.add_argument(
        "--query-file",
        default="",
        help="Optional alternate query bank JSON path (e.g. fast_query_bank.json)",
    )
    parser.add_argument(
        "--rotation-file",
        default="",
        help="Optional alternate rotation state JSON path (e.g. fast_rotation_state.json)",
    )
    parser.add_argument(
        "--live-niche-preset",
        action="store_true",
        help="Preset for newly opened small-channel breakouts (days=30, max-subs=10000, max-channel-age-days=180, min-views-per-sub=5.0, max-seed-views=700000, min-duration=1200, fresh-days=7, fresh-min-views=20000)",
    )
    args = parser.parse_args()
    if args.live_niche_preset:
        args.days = 30
        args.max_subs = 10_000
        args.max_channel_age_days = 180
        args.min_views_per_sub = 5.0
        args.max_seed_views = 700_000
        args.min_duration = 1200
        args.fresh_days = 7
        args.fresh_min_views = 20_000
    target_codes = {c.strip().lower() for c in args.langs.split(",") if c.strip()}
    target_cats = {c.strip().lower() for c in args.category.split(",") if c.strip()}
    q_path = Path(args.query_file) if args.query_file else QUERY_BANK_PATH
    if not q_path.is_absolute():
        q_path = CHANNELS_PATH.parent / q_path
    rot_path = Path(args.rotation_file) if args.rotation_file else ROTATION_STATE_PATH
    if not rot_path.is_absolute():
        rot_path = CHANNELS_PATH.parent / rot_path
    if args.query_file and q_path.exists():
        raw_q = json.loads(q_path.read_text(encoding="utf-8-sig"))
        query_pool = [tuple(str(x) for x in row) for row in raw_q if isinstance(row, list) and len(row) == 5]
    else:
        query_pool = load_query_pool()
    active_queries = [
        q for q in query_pool
        if q[0] in target_codes and (not target_cats or q[3].lower() in target_cats)
    ]
    if not active_queries:
        print(f"No matching languages for --langs={args.langs}", file=sys.stderr)
        return 1

    # Round-robin interleave across all selected languages (e.g. 22 languages) so every
    # rotation slice covers languages fairly with ZERO extra API calls or scan count.
    try:
        import niche_discovery
        active_queries = niche_discovery.interleave_queries_round_robin(active_queries)
    except Exception:
        pass

    rot_path_for_retry: Path | None = None
    remaining_retry: list[list[str]] = []
    if args.rotate > 0 and len(active_queries) > args.rotate:
        rot_state: dict[str, Any] = {}
        if rot_path.exists():
            try:
                rot_state = json.loads(rot_path.read_text(encoding="utf-8"))
            except Exception:
                rot_state = {}
        rot_path_for_retry = rot_path
        start_offset = int(rot_state.get("offset", 0))
        prev_retry = []
        for r in (rot_state.get("retry_queue") or []):
            if isinstance(r, list) and len(r) == 5 and str(r[0]).strip().lower() in target_codes:
                nr = normalize_query_row(r)
                if nr is not None:
                    prev_retry.append(list(nr))
        try:
            import niche_discovery as _nd
            selected, remaining_retry, next_offset = _nd.select_fair_rotation_batch(
                active_queries,
                args.rotate,
                offset=start_offset,
                retry_queue=prev_retry,
                target_codes=target_codes,
                max_retry_ratio=0.25,
            )
            take_retry_count = len(prev_retry) - len(remaining_retry)
        except Exception:
            max_retry = min(len(prev_retry), max(1, args.rotate // 4))
            take_retry = prev_retry[:max_retry]
            remaining_retry = prev_retry[max_retry:]
            take_retry_count = len(take_retry)
            selected = [tuple(str(x) for x in r) for r in take_retry]
            retry_seen = {r[4].lower().strip() for r in selected}
            off = start_offset % len(active_queries)
            adv = 0
            while len(selected) < args.rotate and adv < len(active_queries):
                cand = active_queries[(off + adv) % len(active_queries)]
                adv += 1
                ck = cand[4].lower().strip()
                if ck not in retry_seen:
                    selected.append(cand)
                    retry_seen.add(ck)
            next_offset = (off + adv) % len(active_queries)
        runs = int(rot_state.get("runs", 0)) + 1
        rot_path.write_text(
            json.dumps(
                {
                    "offset": next_offset,
                    "runs": runs,
                    "last_run": datetime.now(timezone.utc).isoformat(),
                    "total_queries": len(active_queries),
                    "retry_queue": remaining_retry,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        print(
            f"Rotation batch: {len(selected)} queries ({take_retry_count} retried [cap 25%], offset {start_offset} -> {next_offset} of {len(active_queries)})"
        )
        active_queries = selected

        # Autonomously explore 6 brand-new AI-invented faceless queries + winner chains during wide rotating runs only
        if not args.query_file:
            gkey_early = load_gemini_key()
            auto_new = ai_invent_new_queries(gkey_early, query_pool, count=6)
            if auto_new:
                filtered_new = [q for q in auto_new if q[0] in target_codes]
                if filtered_new:
                    print(f"Autonomous AI Explorer: invented {len(filtered_new)} new faceless niche queries:")
                    for q in filtered_new:
                        print(f"  + [{q[3]}] ({q[0]}) {q[4]}")
                    active_queries = active_queries + filtered_new

            # Snowball/chain queries from our hottest 8+ min breakout winners
            chain_new = ai_chain_queries_from_winners(gkey_early, count=6)
            if chain_new:
                filtered_chain = [q for q in chain_new if q[0] in target_codes]
                if filtered_chain:
                    print(f"Winner Chain Discovery: generated {len(filtered_chain)} sibling queries:")
                    for q in filtered_chain:
                        print(f"  -> [{q[3]}] ({q[0]}) {q[4]}")
                    active_queries = active_queries + filtered_chain

    api_key = load_api_key()
    if not api_key:
        print("Error: YOUTUBE_API_KEY is required in .env or environment.", file=sys.stderr)
        return 1

    existing_channels: list[dict[str, Any]] = []
    if CHANNELS_PATH.exists():
        existing_channels = json.loads(CHANNELS_PATH.read_text(encoding="utf-8-sig"))
    rejected_cache = load_rejected_cache()

    cache = load_channel_cache()
    known_ids: set[str] = set()
    known_handles: set[str] = set()
    for ch in existing_channels:
        if ch.get("channel_id"):
            known_ids.add(ch["channel_id"])
        h = (ch.get("handle") or "").strip().lower()
        if h:
            known_handles.add(h)
            cached = cache.get(ch.get("handle", ""))
            if cached and cached.get("channel_id"):
                known_ids.add(cached["channel_id"])

    published_after = (datetime.now(timezone.utc) - timedelta(days=args.days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"Hunting Top-7 high-RPM outliers ({', '.join(sorted(target_codes))}) across {len(active_queries)} queries...")

    vid_meta: dict[str, tuple[str, str, str]] = {}
    vid_sources: dict[str, list[str]] = defaultdict(list)
    failed_queries: list[list[str]] = []
    prov_queries: list[dict[str, Any]] = []
    prov_drops: dict[str, int] = defaultdict(int)
    prov_cat_cov: dict[str, dict[str, int]] = defaultdict(
        lambda: {"queries": 0, "failed_queries": 0, "raw_hits": 0, "unique_hits": 0, "candidates": 0, "added": 0, "dropped": 0}
    )
    prov_candidates: list[dict[str, Any]] = []

    def _prov_drop(category: str, stage: str, reason: str, ch_id: str = "", source_queries: list[str] | str = "") -> None:
        prov_drops[f"{stage}:{reason}"] += 1
        prov_cat_cov[category]["dropped"] += 1
        if ch_id and len(prov_candidates) < 250:
            sq = [source_queries] if isinstance(source_queries, str) and source_queries else list(source_queries or [])
            prov_candidates.append(
                {
                    "channel_id": ch_id,
                    "category": category,
                    "source_queries": sq,
                    "stage": stage,
                    "outcome": "dropped",
                    "drop_reason": reason,
                }
            )

    for lang_code, lang_label, region_code, category, query in active_queries:
        norm_region = normalize_region_code(region_code, lang_code)
        prov_cat_cov[category]["queries"] += 1
        if norm_region is None:
            prov_cat_cov[category]["failed_queries"] += 1
            prov_queries.append({"query": query, "lang": lang_code, "category": category, "raw_hits": 0, "unique_hits": 0, "hits": 0, "status": f"skipped_invalid_region:{region_code}"[:60]})
            print(f"  [WARN] search '{query}' ({lang_code}) skipped invalid regionCode={region_code!r} (not sent to API, not re-queued)")
            continue
        try:
            search_params = {
                "part": "snippet",
                "type": "video",
                "regionCode": norm_region,
                "relevanceLanguage": lang_code,
                "order": "viewCount",
                "publishedAfter": published_after,
                "maxResults": "50",
                "q": query,
                "key": api_key,
            }
            if args.min_duration >= 1200:
                search_params["videoDuration"] = "long"
            res = api_get_json("search", search_params)
            raw_hits = 0
            unique_hits = 0
            for item in res.get("items") or []:
                vid_id = item.get("id", {}).get("videoId")
                title = item.get("snippet", {}).get("title") or ""
                if not vid_id or not is_clean_for_language(title, lang_label):
                    continue
                raw_hits += 1
                if query not in vid_sources[vid_id]:
                    vid_sources[vid_id].append(query)
                if vid_id not in vid_meta:
                    vid_meta[vid_id] = (category, lang_label, query)
                    unique_hits += 1
            prov_cat_cov[category]["raw_hits"] += raw_hits
            prov_cat_cov[category]["unique_hits"] += unique_hits
            prov_queries.append({"query": query, "lang": lang_code, "category": category, "raw_hits": raw_hits, "unique_hits": unique_hits, "hits": raw_hits, "status": "ok"})
        except Exception as exc:
            err_txt = sanitize_error(str(exc))
            prov_cat_cov[category]["failed_queries"] += 1
            prov_queries.append({"query": query, "lang": lang_code, "category": category, "raw_hits": 0, "unique_hits": 0, "hits": 0, "status": err_txt[:60]})
            if is_retryable_search_error(exc):
                failed_queries.append([lang_code, lang_label, norm_region, category, query])
                print(f"  [WARN] search '{query}' ({lang_code}) failed: {err_txt}")
            else:
                print(f"  [WARN] search '{query}' ({lang_code}) permanent error (not re-queued): {err_txt}")

    if rot_path_for_retry is not None and (failed_queries or remaining_retry):
        try:
            cur_rot = json.loads(rot_path_for_retry.read_text(encoding="utf-8")) if rot_path_for_retry.exists() else {}
            dedup_retry: list[list[str]] = []
            seen_rq: set[str] = set()
            for r in remaining_retry + failed_queries:
                nr_t = normalize_query_row(r)
                if nr_t is None:
                    continue
                nr = list(nr_t)
                rk = f"{nr[0]}:{nr[4].lower().strip()}"
                if rk not in seen_rq:
                    seen_rq.add(rk)
                    dedup_retry.append(nr)
            cur_rot["retry_queue"] = dedup_retry[:max(1, len(query_pool))]
            rot_path_for_retry.write_text(json.dumps(cur_rot, indent=2), encoding="utf-8")
            if failed_queries:
                print(f"  [RETRY] Re-queued {len(failed_queries)} failed search queries (total retry_queue={len(cur_rot['retry_queue'])})")
        except Exception as exc:
            print(f"  [WARN] could not persist retry_queue: {sanitize_error(str(exc))}")

    print(f"  Clean candidate videos found: {len(vid_meta)}. Filtering by language view thresholds...")

    now_utc = datetime.now(timezone.utc)
    candidate_channels: dict[str, dict[str, Any]] = {}
    for batch in chunked(list(vid_meta.keys()), 50):
        try:
            v_res = api_get_json(
                "videos",
                {
                    "part": "snippet,statistics,contentDetails",
                    "id": ",".join(batch),
                    "key": api_key,
                },
            )
        except Exception as exc:
            print(f"  [WARN] videos batch failed: {sanitize_error(str(exc))}")
            continue

        for item in v_res.get("items") or []:
            vid_id = item.get("id")
            cat, expected_lang, src_query = vid_meta.get(vid_id, ("Documentary / History", "English", ""))
            src_queries = list(vid_sources.get(vid_id) or ([src_query] if src_query else []))
            dur_sec = parse_iso_duration(item.get("contentDetails", {}).get("duration"))
            if dur_sec is None or dur_sec < args.min_duration:
                _prov_drop(cat, "videos_filter", "short_duration", source_queries=src_queries)
                continue
            min_views = MIN_VIEWS_BY_LANG.get(expected_lang, 50_000)
            if args.max_subs > 0 and args.max_subs <= 50_000:
                min_views = min(min_views, args.fresh_min_views)
            snippet = item.get("snippet", {})
            raw_views = item.get("statistics", {}).get("viewCount")
            if raw_views is None:
                _prov_drop(cat, "videos_filter", "missing_views", source_queries=src_queries)
                continue
            views_val = int(raw_views)
            seed_vpd_ok = False
            if args.fresh_min_vpd > 0 and snippet.get("publishedAt"):
                try:
                    pub_dt = datetime.fromisoformat(snippet["publishedAt"].replace("Z", "+00:00"))
                    age_days_f = max(1.0, (now_utc - pub_dt).total_seconds() / 86400.0)
                    seed_vpd_ok = (
                        age_days_f <= max(7.0, float(args.fresh_days or 7))
                        and (views_val / age_days_f) >= args.fresh_min_vpd
                    )
                except ValueError:
                    seed_vpd_ok = False
            if views_val < min_views and not seed_vpd_ok:
                _prov_drop(cat, "videos_filter", "low_views", source_queries=src_queries)
                continue
            if args.max_seed_views > 0 and views_val > args.max_seed_views:
                _prov_drop(cat, "videos_filter", "above_max_seed_views", source_queries=src_queries)
                continue

            title = snippet.get("title") or ""
            ch_title = snippet.get("channelTitle") or ""
            detected_lang = detect_top7_lang(snippet, expected_lang)
            if detected_lang is None:
                _prov_drop(cat, "videos_filter", "wrong_language", source_queries=src_queries)
                continue
            if not (is_clean_for_language(title, detected_lang) and is_clean_for_language(ch_title, detected_lang)):
                _prov_drop(cat, "videos_filter", "dirty_title_or_channel", source_queries=src_queries)
                continue

            ch_id = snippet.get("channelId")
            if not ch_id:
                _prov_drop(cat, "videos_filter", "missing_channel_id", source_queries=src_queries)
                continue
            if ch_id in known_ids:
                _prov_drop(cat, "videos_filter", "already_tracked", ch_id=ch_id, source_queries=src_queries)
                continue
            if ch_id in rejected_cache:
                _prov_drop(cat, "videos_filter", "rejected_cache", ch_id=ch_id, source_queries=src_queries)
                continue
            if ch_id in candidate_channels:
                for q in src_queries:
                    if q not in candidate_channels[ch_id]["source_queries"]:
                        candidate_channels[ch_id]["source_queries"].append(q)
                continue

            prov_cat_cov[cat]["candidates"] += 1
            candidate_channels[ch_id] = {
                "channel_id": ch_id,
                "category": cat,
                "language": detected_lang,
                "seed_views": int(raw_views),
                "source_query": src_query,
                "source_queries": src_queries,
            }

    # Per-language balanced selection
    by_lang_cids: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for info in candidate_channels.values():
        by_lang_cids[info["language"]].append(info)

    ordered_cids: list[str] = []
    for lang, items in by_lang_cids.items():
        items.sort(key=lambda x: x["seed_views"], reverse=True)
        chosen = items[:MAX_CANDIDATES_PER_LANG]
        for dropped_cand in items[MAX_CANDIDATES_PER_LANG:]:
            _prov_drop(
                dropped_cand["category"],
                "shortlist",
                "capped_per_lang",
                ch_id=dropped_cand["channel_id"],
                source_queries=dropped_cand.get("source_queries", []),
            )
        print(f"  {lang:<9}: {len(chosen)} candidate channels queued")
        ordered_cids.extend(x["channel_id"] for x in chosen)

    enriched_candidates: list[dict[str, Any]] = []
    for batch in chunked(ordered_cids, 50):
        try:
            c_res = api_get_json(
                "channels",
                {
                    "part": "snippet,contentDetails,statistics",
                    "id": ",".join(batch),
                    "key": api_key,
                },
            )
        except Exception as exc:
            print(f"  [WARN] channels batch failed: {sanitize_error(str(exc))}")
            continue

        for ch in c_res.get("items") or []:
            ch_id = ch.get("id")
            snippet = ch.get("snippet", {})
            country = (snippet.get("country") or "").strip().upper()
            if country and country not in ALLOWED_COUNTRIES:
                continue
            raw_subs = ch.get("statistics", {}).get("subscriberCount")
            sub_count = int(raw_subs) if raw_subs is not None else 0
            c_cat = candidate_channels[ch_id]["category"]
            c_sqs = candidate_channels[ch_id].get("source_queries", [])
            if args.max_subs > 0 and sub_count > args.max_subs:
                _prov_drop(c_cat, "channels_filter", "above_max_subs", ch_id=ch_id, source_queries=c_sqs)
                continue
            if args.min_views_per_sub > 0 and sub_count <= 0:
                _prov_drop(c_cat, "channels_filter", "zero_subs", ch_id=ch_id, source_queries=c_sqs)
                continue
            ch_age_days = compute_age_days(snippet.get("publishedAt"), now_utc)
            if args.max_channel_age_days > 0 and (ch_age_days is None or ch_age_days > args.max_channel_age_days):
                _prov_drop(c_cat, "channels_filter", "above_max_channel_age", ch_id=ch_id, source_queries=c_sqs)
                continue
            lang = candidate_channels[ch_id]["language"]
            ch_name = snippet.get("title") or ch_id
            ch_desc = snippet.get("description") or ""
            if NON_FACELESS_RE.search(ch_name) or NON_FACELESS_RE.search(ch_desc[:500]):
                rejected_cache[ch_id] = int(time.time())
                _prov_drop(c_cat, "channels_filter", "non_faceless_regex", ch_id=ch_id, source_queries=c_sqs)
                continue
            if not (is_clean_for_language(ch_name, lang) and is_clean_for_language(ch_desc[:400], lang)):
                _prov_drop(c_cat, "channels_filter", "dirty_channel_lang", ch_id=ch_id, source_queries=c_sqs)
                continue

            uploads_id = ch.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")
            if not ch_id or not uploads_id:
                _prov_drop(c_cat, "channels_filter", "missing_uploads", ch_id=ch_id, source_queries=c_sqs)
                continue
            raw_custom = (snippet.get("customUrl") or "").strip()
            handle = raw_custom if raw_custom.startswith("@") else (f"@{raw_custom}" if raw_custom else "")
            if handle and handle.lower() in known_handles:
                _prov_drop(c_cat, "channels_filter", "already_tracked_handle", ch_id=ch_id, source_queries=c_sqs)
                continue
            url = (
                f"https://www.youtube.com/{handle}/videos"
                if handle
                else f"https://www.youtube.com/channel/{ch_id}/videos"
            )
            enriched_candidates.append(
                {
                    "name": ch_name,
                    "handle": handle or ch_id,
                    "channel_id": ch_id,
                    "uploads_playlist_id": uploads_id,
                    "url": url,
                    "category": c_cat,
                    "language": lang,
                    "country": country,
                    "subscriber_count": sub_count,
                    "channel_age_days": ch_age_days,
                    "source_query": candidate_channels[ch_id].get("source_query", ""),
                    "source_queries": c_sqs,
                }
            )

    evaluated: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        future_meta = {
            pool.submit(
                scan_candidate_channel,
                meta,
                api_key,
                args.fresh_days,
                args.fresh_min_views,
                args.min_views_per_sub,
                args.fresh_min_vpd,
            ): meta
            for meta in enriched_candidates
        }
        for fut in as_completed(future_meta):
            meta = future_meta[fut]
            res = fut.result()
            if res is not None:
                evaluated.append(res)
            else:
                _prov_drop(
                    meta["category"],
                    "candidate_scan",
                    "failed_5vid_or_threshold",
                    ch_id=meta["channel_id"],
                    source_queries=meta.get("source_queries", []),
                )

    # Keep up to MAX_KEEP_PER_LANG per language (preferring >=5x, falling back to >=2.5x)
    eval_by_lang: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in evaluated:
        eval_by_lang[item["language"]].append(item)

    gemini_key = load_gemini_key()
    added: list[dict[str, Any]] = []
    for lang, items in sorted(eval_by_lang.items()):
        items.sort(key=lambda x: (x["max_multiplier"], x["best_views"]), reverse=True)
        strong = [x for x in items if x["max_multiplier"] >= PRIMARY_OUTLIER]
        if len(strong) < 5:
            strong = [x for x in items if x["max_multiplier"] >= FALLBACK_OUTLIER]
        if not strong:
            strong = items[:3]
        for dropped_keep in strong[MAX_KEEP_PER_LANG:]:
            _prov_drop(
                dropped_keep["category"],
                "keep_cap",
                "exceeded_keep_per_lang",
                ch_id=dropped_keep["channel_id"],
                source_queries=dropped_keep.get("source_queries", []),
            )
        for item in strong[:MAX_KEEP_PER_LANG]:
            ch_id = item["channel_id"]
            handle = item["handle"]
            if ch_id in known_ids or handle.lower() in known_handles:
                continue
            audit_res = ai_audit_faceless_channel(item, gemini_key)
            if audit_res["status"] == "REJECTED":
                print(f"  [AI-REJECT] {item['name']} ({audit_res['reason']})")
                rejected_cache[ch_id] = int(time.time())
                _prov_drop(item["category"], "ai_audit", "non_faceless_ai", ch_id=ch_id, source_queries=item.get("source_queries", []))
                continue
            if audit_res["status"] != "CONFIRMED":
                print(f"  [AI-{audit_res['status']}] {item['name']} ({audit_res['reason']}) — skipped without blacklisting")
                _prov_drop(item["category"], "ai_audit", str(audit_res["status"]).lower(), ch_id=ch_id, source_queries=item.get("source_queries", []))
                continue
            known_ids.add(ch_id)
            known_handles.add(handle.lower())

            existing_channels.append(
                {
                    "name": item["name"],
                    "handle": handle,
                    "channel_id": ch_id,
                    "url": item["url"],
                    "category": item["category"],
                    "language": item["language"],
                    "country": item["country"],
                    "source_query": item.get("source_query", ""),
                    "source_queries": item.get("source_queries", []),
                    "faceless_status": "CONFIRMED",
                    "faceless_reason": audit_res.get("reason", ""),
                    "faceless_source": "channel_thumbnail_audit",
                    "enabled": True,
                }
            )
            prov_cat_cov[item["category"]]["added"] += 1
            if len(prov_candidates) < 250:
                prov_candidates.append(
                    {
                        "channel_id": ch_id,
                        "channel_name": item["name"],
                        "category": item["category"],
                        "source_queries": item.get("source_queries", []),
                        "stage": "ai_audit",
                        "outcome": "added",
                        "drop_reason": "",
                    }
                )
            cache_key = handle if handle.startswith("@") else ch_id
            cache[cache_key] = {
                "channel_id": ch_id,
                "uploads_playlist_id": item["uploads_playlist_id"],
            }
            cache[ch_id] = {
                "channel_id": ch_id,
                "uploads_playlist_id": item["uploads_playlist_id"],
            }
            added.append(item)

    import reliability
    import signal_provenance
    reliability.atomic_write_json(CHANNELS_PATH, existing_channels)
    save_channel_cache(cache)
    save_rejected_cache(rejected_cache)
    try:
        signal_provenance.record_discover_provenance(
            CHANNELS_PATH.parent / "logs" / "discover_provenance.json",
            {
                "timestamp": now_utc.isoformat(),
                "queries_count": len(active_queries),
                "failed_queries_count": len(failed_queries),
                "search_videos": len(vid_meta),
                "candidates": len(candidate_channels),
                "evaluated": len(evaluated),
                "added": len(added),
                "category_search_coverage": dict(prov_cat_cov),
                "drop_reasons": dict(prov_drops),
                "queries": prov_queries,
                "candidate_trace": prov_candidates,
            },
        )
    except Exception as exc:
        print(f"  [WARN] could not persist discover provenance: {sanitize_error(str(exc))}")

    added.sort(key=lambda x: x["max_multiplier"], reverse=True)
    print("-" * 92)
    print(
        f"Top-7 Discovery Complete: evaluated {len(evaluated)} channels | added {len(added)} channels (total: {len(existing_channels)})"
    )
    for item in added[:20]:
        subs_part = f" | subs {item['subscriber_count']:>7,}" if item.get("subscriber_count") else ""
        print(
            f"  [+{item['max_multiplier']:>6.2f}x] {item['language']:<8} | {item['name']:<26} | median {item['median_views']:>8,}{subs_part}"
        )
    print("-" * 92)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
