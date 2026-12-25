#!/usr/bin/env python3
"""Fetch recent YouTube videos for tracked channels and compute outlier metrics.

Uses YouTube Data API v3 when YOUTUBE_API_KEY is available (environ or .env),
falling back automatically to yt-dlp + Atom RSS when no key is configured.
"""

from __future__ import annotations

import json
import os
import re
import statistics
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import reliability
import faceless_filter

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

BASE_DIR = Path(__file__).resolve().parent
CHANNELS_PATH = BASE_DIR / "channels.json"
DATA_PATH = BASE_DIR / "data.json"
ENV_PATH = BASE_DIR / ".env"
CACHE_PATH = BASE_DIR / "channel_cache.json"
MONETIZATION_CACHE_PATH = BASE_DIR / "monetization_cache.json"
MONETIZATION_TTL_DAYS = 7

PLAYLIST_LIMIT = 20
API_PLAYLIST_FETCH = 35
MIN_DURATION_SEC = reliability.STORED_NON_SHORT_MIN_SEC
PRIMARY_LONG_FORM_MIN_SEC = reliability.PRIMARY_LONG_FORM_MIN_SEC
ATOM_NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "yt": "http://www.youtube.com/xml/schemas/2015",
}
ISO_DURATION_RE = re.compile(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$")
KEY_SCRUB_RE = re.compile(r"(key=)[^&\s]+")
CACHE_LOCK = threading.Lock()


def sanitize_error(msg: str) -> str:
    """Redact API keys and secrets from error messages before logging or saving."""
    return reliability.redact_secrets(KEY_SCRUB_RE.sub(r"\1REDACTED", msg))


_API_KEY_LOCK = threading.Lock()
_API_KEY_POOL: list[str] = []
_API_KEY_IDX = 0


def _split_keys(raw: str) -> list[str]:
    out: list[str] = []
    for part in re.split(r"[,\s;]+", raw.strip()):
        cleaned = part.strip().strip('"').strip("'")
        if cleaned and cleaned not in out:
            out.append(cleaned)
    return out


def load_api_keys() -> list[str]:
    """Load one or more YouTube API keys from YOUTUBE_API_KEYS / YOUTUBE_API_KEY (env or .env)."""
    global _API_KEY_POOL
    keys: list[str] = []
    for env_name in ("YOUTUBE_API_KEYS", "YOUTUBE_API_KEY"):
        val = os.environ.get(env_name, "").strip()
        if val:
            for k in _split_keys(val):
                if k not in keys:
                    keys.append(k)
    if not keys and ENV_PATH.exists():
        for raw_line in ENV_PATH.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k_name, v = line.split("=", 1)
            if k_name.strip() in ("YOUTUBE_API_KEYS", "YOUTUBE_API_KEY"):
                for k in _split_keys(v):
                    if k not in keys:
                        keys.append(k)
    with _API_KEY_LOCK:
        if keys and not _API_KEY_POOL:
            _API_KEY_POOL = list(keys)
    return keys


def load_api_key() -> str | None:
    """Load primary YouTube API key (backward-compatible helper)."""
    keys = load_api_keys()
    return keys[0] if keys else None


def load_channel_cache() -> dict[str, dict[str, str]]:
    """Load cached handle -> {channel_id, uploads_playlist_id} mappings."""
    if not CACHE_PATH.exists():
        return {}
    try:
        data = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_channel_cache(cache: dict[str, dict[str, str]]) -> None:
    """Persist channel cache to disk."""
    CACHE_PATH.write_text(json.dumps(cache, indent=2, ensure_ascii=False), encoding="utf-8")


def load_monetization_cache() -> dict[str, dict[str, Any]]:
    """Load cached channel_id -> monetization status entries."""
    if not MONETIZATION_CACHE_PATH.exists():
        return {}
    try:
        data = json.loads(MONETIZATION_CACHE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_monetization_cache(cache: dict[str, dict[str, Any]]) -> None:
    """Persist monetization probe cache to disk."""
    MONETIZATION_CACHE_PATH.write_text(json.dumps(cache, indent=2, ensure_ascii=False), encoding="utf-8")


def probe_video_yt_ad(video_id: str) -> bool | None:
    """Check watch HTML for YouTube's yt_ad=1 monetization signal.

    Returns True (ads enabled), False (watch page loaded cleanly with no ads),
    or None (blocked/consent-walled/bot-challenged, e.g. from cloud datacenter IPs).
    """
    url = f"https://www.youtube.com/watch?v={video_id}"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "en-US,en;q=0.9",
            "Cookie": "CONSENT=YES+cb.20210328-17-p0.en+FX+999; SOCS=CAI",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            html = resp.read().decode("utf-8", errors="ignore")
        if '"key":"yt_ad","value":"1"' in html or '"key": "yt_ad", "value": "1"' in html:
            return True
        # Ensure YouTube actually returned the full player response (not a consent/bot wall)
        if "ytInitialPlayerResponse" not in html or '"videoDetails"' not in html:
            return None
        if '"status":"LOGIN_REQUIRED"' in html or '"status":"UNPLAYABLE"' in html:
            return None
        if '"key":"yt_ad"' in html or '"adPlacements"' in html or '"playerAds"' in html:
            return False
        # Cloud datacenter IPs often get stripped player responses with no ad keys at all
        if '"streamingData"' not in html:
            return None
        return False
    except Exception:
        return None


def classify_monetization(subs: int | None, yt_ad: bool | None) -> str:
    """Estimate channel ad/monetization signal from YPP threshold and yt_ad probe.

    NOTE: yt_ad=1 indicates ads were served on the sampled watch page.
    YouTube may also serve ads on non-YPP channels, so treat 'monetized'
    as a likelihood signal ('Likely Monetized'), not verified YPP enrollment.
    """
    if subs is not None and subs < 1000:
        return "growing"
    if yt_ad is True:
        return "monetized"
    if yt_ad is False:
        return "unmonetized"
    return "unknown"


def parse_iso_duration(iso_str: str | None) -> int | None:
    """Parse YouTube ISO-8601 duration (e.g. PT12M34S) into seconds."""
    if not iso_str:
        return None
    match = ISO_DURATION_RE.match(iso_str.strip())
    if not match:
        return None
    hours = int(match.group(1) or 0)
    minutes = int(match.group(2) or 0)
    seconds = int(match.group(3) or 0)
    return hours * 3600 + minutes * 60 + seconds


def classify_tier(multiplier: float) -> str:
    """Return outlier tier label from multiplier."""
    if multiplier >= 50.0:
        return "monster"
    if multiplier >= 10.0:
        return "super"
    if multiplier >= 5.0:
        return "mega"
    if multiplier >= 2.0:
        return "viral"
    return "normal"


def compute_age_days(published_at: str | None, now_utc: datetime) -> int | None:
    """Compute integer age in days (minimum 1) from ISO timestamp."""
    if not published_at:
        return None
    try:
        normalized = published_at.replace("Z", "+00:00")
        dt = datetime.fromisoformat(normalized)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta_days = int((now_utc - dt).total_seconds() // 86400)
        return max(1, delta_days)
    except Exception:
        return None


def api_get_json(endpoint: str, params: dict[str, str]) -> dict[str, Any]:
    """Perform a YouTube Data API v3 GET request with automatic multi-key quota failover."""
    global _API_KEY_IDX
    with _API_KEY_LOCK:
        pool = list(_API_KEY_POOL)
    if not pool:
        pool = load_api_keys()
    max_attempts = max(1, len(pool)) if pool else 1

    last_err: Exception | None = None
    for _ in range(max_attempts):
        req_params = dict(params)
        used_idx = 0
        if pool:
            with _API_KEY_LOCK:
                used_idx = _API_KEY_IDX % len(pool)
                req_params["key"] = pool[used_idx]
        query = urllib.parse.urlencode(req_params)
        url = f"https://www.googleapis.com/youtube/v3/{endpoint}?{query}"
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "TrendRadar/2.0", "Accept": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = ""
            reason = ""
            try:
                err_json = json.loads(exc.read().decode("utf-8", errors="replace"))
                err_obj = err_json.get("error", {})
                if err_obj.get("errors"):
                    reason = err_obj["errors"][0].get("reason", "")
                msg = err_obj.get("message", "")
                body = f"{reason}: {msg}".strip(": ")
            except Exception:
                body = exc.reason
            is_retryable_key_err = exc.code in (403, 429)
            if is_retryable_key_err and len(pool) > 1:
                with _API_KEY_LOCK:
                    if _API_KEY_IDX % len(pool) == used_idx:
                        _API_KEY_IDX = (used_idx + 1) % len(pool)
                last_err = RuntimeError(sanitize_error(f"HTTP {exc.code} ({body})"))
                continue
            raise RuntimeError(sanitize_error(f"HTTP {exc.code} ({body})")) from exc
        except Exception as exc:
            raise RuntimeError(sanitize_error(str(exc))) from exc

    raise last_err or RuntimeError("All YouTube API keys exhausted quota.")


def fetch_channel_api(
    channel_cfg: dict[str, Any],
    api_key: str,
    cache: dict[str, dict[str, str]],
    now_utc: datetime,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Fetch recent long-form videos for one channel using YouTube Data API v3."""
    name = channel_cfg["name"]
    handle = channel_cfg["handle"]
    cfg_channel_id = channel_cfg.get("channel_id")
    category = channel_cfg["category"]
    language = channel_cfg.get("language") or "English"
    country = channel_cfg.get("country") or ""
    clean_handle = handle.lstrip("@").strip()

    try:
        with CACHE_LOCK:
            cached = cache.get(handle) or (cache.get(cfg_channel_id) if cfg_channel_id else None)

        if cached and cached.get("channel_id") and cached.get("uploads_playlist_id"):
            channel_id = cached["channel_id"]
            uploads_id = cached["uploads_playlist_id"]
        else:
            lookup_params = (
                {"part": "contentDetails", "id": cfg_channel_id, "key": api_key}
                if cfg_channel_id
                else {"part": "contentDetails", "forHandle": clean_handle, "key": api_key}
            )
            ch_data = api_get_json("channels", lookup_params)
            items = ch_data.get("items") or []
            if not items:
                raise RuntimeError(f"Channel not found for {cfg_channel_id or handle}")
            channel_id = items[0]["id"]
            uploads_id = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
            with CACHE_LOCK:
                cache[handle] = {
                    "channel_id": channel_id,
                    "uploads_playlist_id": uploads_id,
                }
                cache[channel_id] = {
                    "channel_id": channel_id,
                    "uploads_playlist_id": uploads_id,
                }

        pl_data = api_get_json(
            "playlistItems",
            {
                "part": "contentDetails",
                "playlistId": uploads_id,
                "maxResults": str(API_PLAYLIST_FETCH),
                "key": api_key,
            },
        )
        video_ids = [
            it["contentDetails"]["videoId"]
            for it in (pl_data.get("items") or [])
            if it.get("contentDetails", {}).get("videoId")
        ]
        if not video_ids:
            raise RuntimeError("No videos found in uploads playlist")

        vid_data = api_get_json(
            "videos",
            {
                "part": "snippet,statistics,contentDetails",
                "id": ",".join(video_ids[:50]),
                "key": api_key,
            },
        )

        long_items: list[tuple[dict[str, Any], int, int]] = []
        seen_vid_ids: set[str] = set()
        for item in vid_data.get("items") or []:
            vid_id_raw = str(item.get("id") or "").strip()
            if not vid_id_raw or vid_id_raw in seen_vid_ids:
                continue
            dur_sec = parse_iso_duration(item.get("contentDetails", {}).get("duration"))
            if dur_sec is None or dur_sec < MIN_DURATION_SEC:
                continue
            stats = item.get("statistics", {})
            raw_views = stats.get("viewCount")
            if raw_views is None:
                continue
            views = int(raw_views)
            if views <= 0:
                continue
            seen_vid_ids.add(vid_id_raw)
            long_items.append((item, views, dur_sec))
            if len(long_items) >= PLAYLIST_LIMIT:
                break

        if not long_items:
            raise RuntimeError("No valid long-form videos (>=60s) returned")

        median_views = int(round(statistics.median([v for _, v, _ in long_items])))
        pure_8m_views = [v for _, v, d in long_items if d >= PRIMARY_LONG_FORM_MIN_SEC]
        median_views_8m = int(round(statistics.median(pure_8m_views))) if len(pure_8m_views) >= 3 else None
        videos: list[dict[str, Any]] = []
        for item, views, dur_sec in long_items:
            vid_id = str(item["id"])
            snippet = item.get("snippet", {})
            published_at = snippet.get("publishedAt")
            age_days = compute_age_days(published_at, now_utc)
            views_per_day = round(views / age_days, 1) if age_days else None
            multiplier = round(views / median_views, 2) if median_views > 0 else 0.0
            is_8m = dur_sec >= PRIMARY_LONG_FORM_MIN_SEC
            multiplier_8m = round(views / median_views_8m, 2) if (is_8m and median_views_8m and median_views_8m > 0) else None

            videos.append(
                {
                    "id": vid_id,
                    "title": snippet.get("title") or vid_id,
                    "source_program_marker": faceless_filter.broadcast_program_marker({"title":snippet.get("title"),"description":snippet.get("description")}),
                    "url": f"https://www.youtube.com/watch?v={vid_id}",
                    "thumbnail": f"https://i.ytimg.com/vi/{vid_id}/hqdefault.jpg",
                    "channel_name": name,
                    "channel_handle": handle,
                    "channel_id": channel_id,
                    "category": category,
                    "language": language,
                    "country": country,
                    "duration": dur_sec,
                    "is_long_form_8m": is_8m,
                    "view_count": views,
                    "channel_median": median_views,
                    "channel_median_8m": median_views_8m,
                    "multiplier": multiplier,
                    "multiplier_8m": multiplier_8m,
                    "tier": classify_tier(multiplier),
                    "published_at": published_at,
                    "age_days": age_days,
                    "views_per_day": views_per_day,
                }
            )

        return (
            {
                "name": name,
                "handle": handle,
                "category": category,
                "language": language,
                "country": country,
                "channel_id": channel_id,
                "median_views": median_views,
                "median_views_8m": median_views_8m,
                "video_count": len(videos),
                "video_count_8m": len(pure_8m_views),
                "status": "ok",
                "error": None,
            },
            videos,
        )
    except Exception as exc:
        return (
            {
                "name": name,
                "handle": handle,
                "category": category,
                "language": language,
                "country": country,
                "channel_id": None,
                "median_views": 0,
                "video_count": 0,
                "status": "error",
                "error": sanitize_error(str(exc))[:240],
            },
            [],
        )


def fetch_rss_dates(channel_id: str) -> dict[str, str]:
    """Fetch video_id -> ISO published timestamp map from YouTube Atom RSS."""
    if not channel_id:
        return {}
    rss_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
    req = urllib.request.Request(
        rss_url,
        headers={"User-Agent": "Mozilla/5.0 (compatible; TrendRadar/2.0)"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            xml_bytes = resp.read()
        root = ET.fromstring(xml_bytes)
    except Exception:
        return {}

    dates: dict[str, str] = {}
    for entry in root.findall("atom:entry", ATOM_NS):
        vid_el = entry.find("yt:videoId", ATOM_NS)
        pub_el = entry.find("atom:published", ATOM_NS)
        if vid_el is not None and pub_el is not None and vid_el.text and pub_el.text:
            dates[vid_el.text.strip()] = pub_el.text.strip()
    return dates


def fetch_channel_ytdlp(channel_cfg: dict[str, Any], now_utc: datetime) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Fallback fetcher for one channel via yt-dlp and Atom RSS."""
    name = channel_cfg["name"]
    handle = channel_cfg["handle"]
    url = channel_cfg["url"]
    category = channel_cfg["category"]
    language = channel_cfg.get("language") or "English"
    country = channel_cfg.get("country") or ""

    cmd = [
        "yt-dlp",
        "--flat-playlist",
        "--playlist-end",
        str(PLAYLIST_LIMIT),
        "--dump-json",
        "--no-warnings",
        url,
    ]
    try:
        si = None
        if hasattr(subprocess, "STARTUPINFO"):
            si = subprocess.STARTUPINFO()
            si.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 1)
            si.wShowWindow = 0
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=90,
            check=False,
            startupinfo=si,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception as exc:
        return (
            {
                "name": name,
                "handle": handle,
                "category": category,
                "language": language,
                "country": country,
                "channel_id": None,
                "median_views": 0,
                "video_count": 0,
                "status": "error",
                "error": str(exc)[:240],
            },
            [],
        )

    if proc.returncode != 0 and not proc.stdout.strip():
        err_msg = (proc.stderr or "yt-dlp failed").strip().splitlines()[-1] if proc.stderr else f"exit {proc.returncode}"
        return (
            {
                "name": name,
                "handle": handle,
                "category": category,
                "language": language,
                "country": country,
                "channel_id": None,
                "median_views": 0,
                "video_count": 0,
                "status": "error",
                "error": err_msg[:240],
            },
            [],
        )

    raw_items: list[dict[str, Any]] = []
    channel_id: str | None = None
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue

        if not channel_id:
            channel_id = item.get("playlist_channel_id") or item.get("channel_id")

        view_count = item.get("view_count")
        duration = item.get("duration")
        vid_id = item.get("id")
        if not vid_id or view_count is None or view_count <= 0:
            continue
        if duration is None or duration < MIN_DURATION_SEC:
            continue
        raw_items.append(item)

    if not raw_items:
        return (
            {
                "name": name,
                "handle": handle,
                "category": category,
                "language": language,
                "country": country,
                "channel_id": channel_id,
                "median_views": 0,
                "video_count": 0,
                "status": "error",
                "error": "No valid long-form videos returned",
            },
            [],
        )

    rss_dates = fetch_rss_dates(channel_id or "")
    view_counts = [int(x["view_count"]) for x in raw_items]
    median_views = int(round(statistics.median(view_counts)))

    long_views = [int(v["view_count"]) for v in raw_items if int(v["duration"]) >= PRIMARY_LONG_FORM_MIN_SEC]
    med8 = round(statistics.median(long_views)) if len(long_views) >= 3 else None
    videos: list[dict[str, Any]] = []
    for item in raw_items:
        vid_id = str(item["id"])
        views = int(item["view_count"])
        duration_sec = int(item["duration"])
        multiplier = round(views / median_views, 2) if median_views > 0 else 0.0
        published_at = rss_dates.get(vid_id)
        age_days = compute_age_days(published_at, now_utc)
        views_per_day = round(views / age_days, 1) if age_days else None

        videos.append(
            {
                "id": vid_id,
                "title": item.get("title") or vid_id,
                "source_program_marker": faceless_filter.broadcast_program_marker(item),
                "url": f"https://www.youtube.com/watch?v={vid_id}",
                "thumbnail": f"https://i.ytimg.com/vi/{vid_id}/hqdefault.jpg",
                "channel_name": name,
                "channel_handle": handle,
                "channel_id": channel_id,
                "category": category,
                "language": language,
                "country": country,
                "duration": duration_sec,
                "is_long_form_8m": duration_sec >= PRIMARY_LONG_FORM_MIN_SEC,
                "channel_median_8m": med8,
                "multiplier_8m": round(views / med8, 2) if med8 and duration_sec >= PRIMARY_LONG_FORM_MIN_SEC else None,
                "view_count": views,
                "channel_median": median_views,
                "multiplier": multiplier,
                "tier": classify_tier(multiplier),
                "published_at": published_at,
                "age_days": age_days,
                "views_per_day": views_per_day,
            }
        )

    return (
        {
            "name": name,
            "handle": handle,
            "category": category,
            "language": language,
            "country": country,
            "channel_id": channel_id,
            "median_views": median_views,
            "median_views_8m": med8,
            "video_count_8m": len(long_views),
            "video_count": len(videos),
            "status": "ok",
            "error": None,
        },
        videos,
    )


def main() -> int:
    if not CHANNELS_PATH.exists():
        print(f"Missing {CHANNELS_PATH}", file=sys.stderr)
        return 1

    t0 = time.perf_counter()
    channels_cfg = json.loads(CHANNELS_PATH.read_text(encoding="utf-8-sig"))
    enabled_channels = [c for c in channels_cfg if c.get("enabled", True)]
    now_utc = datetime.now(timezone.utc)

    api_key = load_api_key()
    engine = "YouTube Data API v3" if api_key else "yt-dlp"
    workers = 8 if api_key else 4
    cache = load_channel_cache() if api_key else {}

    channel_summaries: list[dict[str, Any]] = []
    all_videos: list[dict[str, Any]] = []

    with ThreadPoolExecutor(max_workers=workers) as pool:
        if api_key:
            futures = {
                pool.submit(fetch_channel_api, cfg, api_key, cache, now_utc): cfg["name"]
                for cfg in enabled_channels
            }
        else:
            futures = {
                pool.submit(fetch_channel_ytdlp, cfg, now_utc): cfg["name"]
                for cfg in enabled_channels
            }
        for fut in as_completed(futures):
            summary, videos = fut.result()
            channel_summaries.append(summary)
            all_videos.extend(videos)

    if api_key:
        save_channel_cache(cache)

    subs_by_cid: dict[str, int] = {}
    total_vids_by_cid: dict[str, int] = {}
    created_by_cid: dict[str, str] = {}
    age_by_cid: dict[str, int | None] = {}
    avatar_by_cid: dict[str, str] = {}
    if api_key:
        cids = sorted({c["channel_id"] for c in channel_summaries if c.get("channel_id")})
        for i in range(0, len(cids), 50):
            batch = cids[i : i + 50]
            try:
                c_res = api_get_json(
                    "channels",
                    {"part": "snippet,statistics", "id": ",".join(batch), "key": api_key},
                )
                for item in c_res.get("items") or []:
                    cid = item.get("id")
                    if not cid:
                        continue
                    raw_subs = item.get("statistics", {}).get("subscriberCount")
                    if raw_subs is not None:
                        subs_by_cid[cid] = int(raw_subs)
                    raw_vids = item.get("statistics", {}).get("videoCount")
                    if raw_vids is not None:
                        total_vids_by_cid[cid] = int(raw_vids)
                    created_at = item.get("snippet", {}).get("publishedAt")
                    if created_at:
                        created_by_cid[cid] = created_at
                        age_by_cid[cid] = compute_age_days(created_at, now_utc)
                    thumbs = item.get("snippet", {}).get("thumbnails") or {}
                    av_url = (thumbs.get("medium") or thumbs.get("default") or thumbs.get("high") or {}).get("url")
                    if av_url:
                        avatar_by_cid[cid] = av_url
            except Exception:
                pass

    for c in channel_summaries:
        cid = c.get("channel_id")
        c["subscriber_count"] = subs_by_cid.get(cid)
        c["total_video_count"] = total_vids_by_cid.get(cid)
        c["channel_created_at"] = created_by_cid.get(cid)
        c["channel_age_days"] = age_by_cid.get(cid)
        c["avatar"] = avatar_by_cid.get(cid)

    best_vid_by_cid: dict[str, str] = {}
    best_views_by_cid: dict[str, int] = {}
    for v in all_videos:
        cid = v.get("channel_id")
        if not cid:
            continue
        vc = v.get("view_count", 0)
        if vc > best_views_by_cid.get(cid, -1):
            best_views_by_cid[cid] = vc
            best_vid_by_cid[cid] = v["id"]

    mon_cache = load_monetization_cache()
    ttl_cutoff = now_utc - timedelta(days=MONETIZATION_TTL_DAYS)
    to_probe: list[tuple[str, str]] = []
    for c in channel_summaries:
        cid = c.get("channel_id")
        if not cid or c.get("status") != "ok":
            continue
        subs = c.get("subscriber_count")
        if subs is not None and subs < 1000:
            mon_cache[cid] = {
                "status": "growing",
                "yt_ad": False,
                "checked_at": now_utc.isoformat(),
            }
            continue
        entry = mon_cache.get(cid)
        needs_probe = True
        if entry and entry.get("status") in ("monetized", "unmonetized"):
            try:
                checked_dt = datetime.fromisoformat(str(entry.get("checked_at", "")).replace("Z", "+00:00"))
                if checked_dt >= ttl_cutoff:
                    needs_probe = False
            except Exception:
                pass
        if needs_probe and cid in best_vid_by_cid:
            to_probe.append((cid, best_vid_by_cid[cid]))

    if to_probe:
        with ThreadPoolExecutor(max_workers=12) as mon_pool:
            mon_futures = {mon_pool.submit(probe_video_yt_ad, vid_id): cid for cid, vid_id in to_probe}
            for fut in as_completed(mon_futures):
                cid = mon_futures[fut]
                yt_ad = fut.result()
                subs = subs_by_cid.get(cid)
                if yt_ad is None and mon_cache.get(cid, {}).get("status") in ("monetized", "unmonetized"):
                    continue
                status = classify_monetization(subs, yt_ad)
                mon_cache[cid] = {
                    "status": status,
                    "yt_ad": yt_ad,
                    "checked_at": now_utc.isoformat(),
                }
    save_monetization_cache(mon_cache)

    mon_by_cid: dict[str, str] = {}
    for c in channel_summaries:
        cid = c.get("channel_id")
        subs = c.get("subscriber_count")
        entry = mon_cache.get(cid) if cid else None
        status = classify_monetization(subs, entry.get("yt_ad") if entry else None)
        c["monetization"] = status
        c["is_monetized"] = status == "monetized"
        if cid:
            mon_by_cid[cid] = status

    for v in all_videos:
        cid = v.get("channel_id")
        subs = subs_by_cid.get(cid)
        mon_status = mon_by_cid.get(cid, "unknown") if cid else "unknown"
        v["channel_subs"] = subs
        v["channel_created_at"] = created_by_cid.get(cid)
        v["channel_age_days"] = age_by_cid.get(cid)
        v["views_per_sub"] = round(v["view_count"] / subs, 2) if subs and subs > 0 else None
        v["monetization"] = mon_status
        v["is_monetized"] = mon_status == "monetized"

    # Preserve existing visual faceless confirmations without spending API quota
    import faceless_filter
    verified_cache: dict[str, dict] = {}
    for cache_file in (BASE_DIR / "logs" / "faceless_alert_cache.json",):
        if cache_file.exists():
            try:
                raw_fc = json.loads(cache_file.read_text(encoding="utf-8"))
                if isinstance(raw_fc, dict):
                    for k, val in raw_fc.items():
                        if isinstance(val, dict) and val.get("status") in ("CONFIRMED", "REJECTED"):
                            verified_cache[str(k)] = val
            except Exception:
                pass
    if DATA_PATH.exists():
        try:
            old_data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
            for ov in (old_data.get("videos") or []):
                if ov.get("id") and ov.get("faceless_status") in ("CONFIRMED", "REJECTED"):
                    verified_cache.setdefault(str(ov["id"]), {"status": ov["faceless_status"]})
            for oc in (old_data.get("channels") or []):
                if oc.get("channel_id") and oc.get("faceless_status") in ("CONFIRMED", "REJECTED"):
                    verified_cache.setdefault(str(oc["channel_id"]), {"status": oc["faceless_status"]})
        except Exception:
            pass
    fmt_p = BASE_DIR / "format_history_local.json"
    if fmt_p.exists():
        try:
            fh = json.loads(fmt_p.read_text(encoding="utf-8"))
            for fx in (fh.get("history") or []) + (fh.get("rows") or []):
                if isinstance(fx, dict) and fx.get("id") and fx.get("model") and str(fx.get("host") or "").lower() == "none":
                    verified_cache.setdefault(str(fx["id"]), {"status": "CONFIRMED"})
        except Exception:
            pass
    config_by_id = {str(c.get("channel_id")): c for c in enabled_channels if c.get("channel_id")}
    screen = faceless_filter.screen_broadcast_channels(all_videos)
    for row in channel_summaries + all_videos:
        cid = str(row.get("channel_id") or "")
        if cid in screen:
            row["broadcast_screen_reason"] = screen[cid]
    for c in channel_summaries:
        cfg = config_by_id.get(str(c.get("channel_id")), {})
        if cfg.get("faceless_status") in ("CONFIRMED", "REJECTED"):
            c["faceless_status"] = cfg["faceless_status"]
        fc = faceless_filter.classify_faceless(c, verified_cache=verified_cache)
        c["faceless_status"] = fc["status"]
        c["faceless_reason"] = fc["reason"]
        c["faceless_source"] = fc["source"]
    for v in all_videos:
        fc = faceless_filter.classify_faceless(v, verified_cache=verified_cache)
        v["faceless_status"] = fc["status"]
        v["faceless_reason"] = fc["reason"]
        v["faceless_source"] = fc["source"]

    order_map = {cfg["name"]: idx for idx, cfg in enumerate(enabled_channels)}
    channel_summaries.sort(key=lambda c: order_map.get(c["name"], 999))
    all_videos.sort(key=lambda v: (v["multiplier"], v["view_count"]), reverse=True)

    viral_count = sum(1 for v in all_videos if v["multiplier"] >= 2.0)
    mega_count = sum(1 for v in all_videos if v["multiplier"] >= 5.0)
    x5_count = mega_count
    x10_count = sum(1 for v in all_videos if v["multiplier"] >= 10.0)
    x50_count = sum(1 for v in all_videos if v["multiplier"] >= 50.0)
    x100_count = sum(1 for v in all_videos if v["multiplier"] >= 100.0)
    max_multiplier = max((v["multiplier"] for v in all_videos), default=0.0)
    ok_channels = sum(1 for c in channel_summaries if c["status"] == "ok")
    monetized_channels = sum(1 for c in channel_summaries if c.get("is_monetized"))
    elapsed = time.perf_counter() - t0

    payload = {
        "generated_at": now_utc.isoformat(),
        "engine": engine,
        "channel_count": len(channel_summaries),
        "ok_channel_count": ok_channels,
        "monetized_channel_count": monetized_channels,
        "video_count": len(all_videos),
        "viral_count": viral_count,
        "mega_count": mega_count,
        "x5_count": x5_count,
        "x10_count": x10_count,
        "x50_count": x50_count,
        "x100_count": x100_count,
        "max_multiplier": max_multiplier,
        "channels": channel_summaries,
        "videos": all_videos,
    }
    reliability.atomic_write_json(DATA_PATH, payload, compact=True)

    print(
        f"Trend Radar Fetch Complete | Engine: {engine} | {ok_channels}/{len(channel_summaries)} channels ok | {len(all_videos)} videos | {elapsed:.2f}s"
    )
    print("-" * 84)
    for c in channel_summaries:
        if c["status"] == "ok":
            print(
                f"  [OK]   {c['name']:<26} | {c['category']:<21} | {c['video_count']:>2} vids | median {c['median_views']:>10,}"
            )
        else:
            print(f"  [ERR]  {c['name']:<26} | {c['error']}")
    print("-" * 84)
    print(
        f"5x+: {x5_count} | 10x+: {x10_count} | 50x+: {x50_count} | 100x+: {x100_count} | Max: {max_multiplier:.2f}x | Saved: {DATA_PATH}"
    )
    return 0 if ok_channels > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
