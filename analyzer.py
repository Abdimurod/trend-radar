#!/usr/bin/env python3
"""Live YouTube channel/video URL analyzer for Trend Radar."""

from __future__ import annotations

import json
import re
import statistics
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import discover
import fetch

BASE_DIR = Path(__file__).resolve().parent


def parse_youtube_target(raw: str) -> dict[str, str]:
    """Extract channel ID, handle, video ID, or search query from a YouTube URL/handle."""
    text = (raw or "").strip()
    if not text:
        return {"kind": "empty", "value": ""}

    if text.startswith("@"):
        return {"kind": "handle", "value": text.lstrip("@").split("/")[0].split("?")[0]}

    # Direct video ID
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", text):
        return {"kind": "video", "value": text}

    if not re.match(r"^https?://", text, re.I):
        if "youtube.com/" in text or "youtu.be/" in text:
            text = "https://" + text
        else:
            return {"kind": "query", "value": text}

    parsed = urllib.parse.urlparse(text)
    host = (parsed.netloc or "").lower()
    path = parsed.path or ""
    qs = urllib.parse.parse_qs(parsed.query)

    if "youtu.be" in host:
        vid = path.strip("/").split("/")[0]
        if vid:
            return {"kind": "video", "value": vid}

    if "v" in qs and qs["v"]:
        return {"kind": "video", "value": qs["v"][0]}

    m_shorts = re.match(r"^/shorts/([A-Za-z0-9_-]{11})", path)
    if m_shorts:
        return {"kind": "video", "value": m_shorts.group(1)}

    m_chan = re.match(r"^/channel/(UC[A-Za-z0-9_-]+)", path)
    if m_chan:
        return {"kind": "channel_id", "value": m_chan.group(1)}

    m_handle = re.match(r"^/@([^/?#]+)", path)
    if m_handle:
        return {"kind": "handle", "value": urllib.parse.unquote(m_handle.group(1))}

    m_custom = re.match(r"^/(?:c|user)/([^/?#]+)", path)
    if m_custom:
        return {"kind": "query", "value": urllib.parse.unquote(m_custom.group(1))}

    return {"kind": "query", "value": text}


def _resolve_channel(target: dict[str, str]) -> dict[str, Any] | None:
    kind, val = target["kind"], target["value"]
    if kind == "video":
        vdata = fetch.api_get_json("videos", {"part": "snippet", "id": val})
        vitems = vdata.get("items") or []
        if not vitems:
            return None
        kind, val = "channel_id", vitems[0]["snippet"]["channelId"]

    if kind == "channel_id":
        cdata = fetch.api_get_json("channels", {"part": "snippet,statistics,contentDetails", "id": val})
        items = cdata.get("items") or []
        return items[0] if items else None

    if kind == "handle":
        cdata = fetch.api_get_json("channels", {"part": "snippet,statistics,contentDetails", "forHandle": val})
        items = cdata.get("items") or []
        if items:
            return items[0]

    # Fallback search
    sdata = fetch.api_get_json("search", {"part": "snippet", "type": "channel", "maxResults": "1", "q": val})
    sitems = sdata.get("items") or []
    if not sitems:
        return None
    cid = sitems[0]["snippet"]["channelId"]
    cdata = fetch.api_get_json("channels", {"part": "snippet,statistics,contentDetails", "id": cid})
    items = cdata.get("items") or []
    return items[0] if items else None


CORPORATE_GIANTS = (
    "bbc", "national geographic", "natgeo", "pbs", "dw documentary", "discovery",
    "history", "kurzgesagt", "melodysheep", "arte", "cnn", "fox", "nbc", "cbs",
)

def _match_visual_format_gemini(
    target_title: str,
    target_thumb_url: str,
    peers: list[dict[str, Any]],
) -> tuple[str, list[dict[str, Any]]]:
    """Use Gemini 2.5 Flash Vision to inspect actual thumbnails + titles and score true visual/format similarity."""
    import os
    import urllib.request
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key or not target_thumb_url or not peers:
        return "", peers
    try:
        import base64
        def _fetch_b64(url: str) -> str | None:
            req = urllib.request.Request(url, headers={"User-Agent": "NichePulse/1.0"})
            with urllib.request.urlopen(req, timeout=8) as r:
                return base64.b64encode(r.read()).decode("ascii")

        parts: list[dict[str, Any]] = [
            {
                "text": (
                    "You are a YouTube video production analyst. The first 2 images are ACTUAL INSIDE FRAMES (start & middle) "
                    "extracted from inside the TARGET video.\n"
                    f"TARGET title: {target_title}\n"
                    "The next images are ACTUAL INSIDE FRAMES from CANDIDATE competitor videos (numbered 1..N). "
                    "Inspect HOW the video is actually made inside (e.g. AI photoreal scenes, 3D Blender/code simulation, "
                    "2D cartoon/stickman, stock footage compilation, maps/data charts, talking head). "
                    "Return STRICT JSON only:\n"
                    '{"target_visual_format": "how target video is made (3-6 words)", '
                    '"scores": [{"index": 1, "visual_match_pct": 85, "style": "how candidate video is made"}]}\n'
                )
            }
        ]
        # Extract actual inside-video frames (1.jpg = ~25%, 2.jpg = ~50% of video) instead of only thumbnail
        t_vid = target_thumb_url.split("/vi/")[1].split("/")[0] if "/vi/" in target_thumb_url else ""
        t_urls = [f"https://i.ytimg.com/vi/{t_vid}/1.jpg", f"https://i.ytimg.com/vi/{t_vid}/2.jpg"] if t_vid else [target_thumb_url]
        added_target = 0
        for tu in t_urls:
            tb64 = _fetch_b64(tu)
            if tb64:
                parts.append({"inline_data": {"mime_type": "image/jpeg", "data": tb64}})
                added_target += 1
        if not added_target:
            return "", peers

        valid_peers = peers[:6]
        for idx, p in enumerate(valid_peers, 1):
            p_vid = p["url"].split("v=")[-1].split("&")[0]
            # Use inside-video middle frame (2.jpg) to inspect actual video production style
            turl = f"https://i.ytimg.com/vi/{p_vid}/2.jpg"
            pb64 = _fetch_b64(turl)
            if pb64:
                parts.append({"text": f"Candidate {idx} (inside frame): {p.get('channel','')} - {p.get('title','')}"})
                parts.append({"inline_data": {"mime_type": "image/jpeg", "data": pb64}})

        payload = json.dumps({
            "contents": [{"parts": parts}],
            "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
        }).encode("utf-8")
        endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
        req = urllib.request.Request(endpoint, data=payload, headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        raw_txt = data["candidates"][0]["content"]["parts"][0]["text"]
        parsed = json.loads(raw_txt)
        target_fmt = parsed.get("target_visual_format", "")
        score_map = {int(s["index"]): s for s in parsed.get("scores", []) if "index" in s}
        for idx, p in enumerate(valid_peers, 1):
            sc = score_map.get(idx)
            if sc:
                p["visual_match_pct"] = int(sc.get("visual_match_pct", 0))
                p["visual_style"] = sc.get("style", "")
        valid_peers.sort(key=lambda x: -(x.get("visual_match_pct") or 0))
        return target_fmt, valid_peers
    except Exception:
        return "", peers


def _demand_competition_audit(
    topic_query: str,
    target_dur_sec: int = 600,
    target_title: str = "",
    target_thumb_url: str = "",
) -> dict[str, Any]:
    """Measure live YouTube Demand vs Competition strictly matched to the SAME duration/format tier."""
    if not topic_query.strip():
        return {}
    try:
        from datetime import timedelta
        is_super_long = (target_dur_sec or 0) >= 1200
        dur_bucket = "long" if is_super_long else "medium"
        min_dur = 1200 if is_super_long else 240
        published_after = (datetime.now(timezone.utc) - timedelta(days=60)).strftime("%Y-%m-%dT%H:%M:%SZ")
        sdata = fetch.api_get_json(
            "search",
            {
                "part": "snippet",
                "type": "video",
                "videoDuration": dur_bucket,
                "order": "relevance",
                "maxResults": "25",
                "publishedAfter": published_after,
                "q": topic_query,
            },
        )
        vids_ids = [i["id"]["videoId"] for i in (sdata.get("items") or []) if i.get("id", {}).get("videoId")]
        if not vids_ids:
            return {"topic": topic_query, "format_tier": dur_bucket, "sample_videos": 0}
        vdata = fetch.api_get_json(
            "videos",
            {"part": "snippet,statistics,contentDetails", "id": ",".join(vids_ids)},
        )
        vitems = [
            v for v in (vdata.get("items") or [])
            if (fetch.parse_iso_duration(v.get("contentDetails", {}).get("duration", "")) or 0) >= min_dur
        ]
        if not vitems:
            return {"topic": topic_query, "format_tier": dur_bucket, "sample_videos": 0}
        cids = list({v["snippet"]["channelId"] for v in vitems if v.get("snippet", {}).get("channelId")})
        subs_map: dict[str, int] = {}
        if cids:
            cdata = fetch.api_get_json("channels", {"part": "statistics", "id": ",".join(cids[:50])})
            for c in cdata.get("items") or []:
                subs_map[c["id"]] = int(c.get("statistics", {}).get("subscriberCount") or 0)

        # Exclude corporate TV giants / >1M studios so we audit TRUE same-format faceless peers
        peer_items = []
        for v in vitems:
            ch_t = (v.get("snippet", {}).get("channelTitle") or "").lower()
            cid = v.get("snippet", {}).get("channelId", "")
            subs = subs_map.get(cid, 0)
            if subs > 1_000_000 or any(g in ch_t for g in CORPORATE_GIANTS):
                continue
            peer_items.append(v)
        if not peer_items:
            peer_items = vitems

        views_list = [int(v.get("statistics", {}).get("viewCount") or 0) for v in peer_items]
        small_hits = 0
        breakout_hits = 0
        same_format_peers = []
        for v in sorted(peer_items, key=lambda x: -int(x.get("statistics", {}).get("viewCount") or 0)):
            vc = int(v.get("statistics", {}).get("viewCount") or 0)
            cid = v.get("snippet", {}).get("channelId", "")
            subs = subs_map.get(cid, 0)
            dur_m = round((fetch.parse_iso_duration(v.get("contentDetails", {}).get("duration", "")) or 0) / 60, 1)
            if subs <= 50_000:
                small_hits += 1
                if subs > 0 and (vc / subs) >= 5.0:
                    breakout_hits += 1
            if len(same_format_peers) < 6:
                same_format_peers.append({
                    "channel": v.get("snippet", {}).get("channelTitle", ""),
                    "channel_id": cid,
                    "subs": subs,
                    "title": v.get("snippet", {}).get("title", ""),
                    "views": vc,
                    "duration_min": dur_m,
                    "url": f"https://www.youtube.com/watch?v={v['id']}",
                })
        target_visual_fmt, same_format_peers = _match_visual_format_gemini(
            target_title, target_thumb_url, same_format_peers
        )
        n = len(peer_items)
        median_topic_views = int(statistics.median(views_list)) if views_list else 0
        hits_50k = sum(1 for x in views_list if x >= 50_000)
        under_1k = sum(1 for x in views_list if x < 1_000)
        small_pct = round(100 * small_hits / n) if n else 0
        demand_score = min(100, round((hits_50k / max(1, n)) * 60 + min(40, median_topic_views / 5000)))
        openness_score = min(100, round(small_pct * 0.7 + min(30, breakout_hits * 8)))
        overall = round(demand_score * 0.5 + openness_score * 0.5)
        verdict = "ENTER NOW" if overall >= 65 else ("GOOD" if overall >= 45 else "CROWDED")
        return {
            "topic": topic_query,
            "format_tier": "20m+ Long Documentary" if is_super_long else "4-20m Mid Long-Form",
            "detected_visual_format": target_visual_fmt,
            "sample_videos": n,
            "median_topic_views": median_topic_views,
            "hits_50k": hits_50k,
            "under_1k": under_1k,
            "small_ch_pct": small_pct,
            "breakout_5x_count": breakout_hits,
            "demand_score": demand_score,
            "openness_score": openness_score,
            "overall_score": overall,
            "verdict": verdict,
            "same_format_competitors": same_format_peers,
        }
    except Exception:
        return {}


def analyze_niche(niche_query: str, lang_code: str = "en") -> dict[str, Any]:
    """Live YouTube Niche Analyzer: search recent 60d videos for any niche keyword and score Demand vs Competition."""
    q = (niche_query or "").strip()
    if not q:
        return {"ok": False, "error": "Please enter a niche keyword."}
    keys = fetch.load_api_keys()
    if not keys:
        return {"ok": False, "error": "No YouTube API keys configured."}
    try:
        from datetime import timedelta
        published_after = (datetime.now(timezone.utc) - timedelta(days=60)).strftime("%Y-%m-%dT%H:%M:%SZ")
        params: dict[str, str] = {
            "part": "snippet",
            "type": "video",
            "order": "viewCount",
            "maxResults": "20",
            "publishedAfter": published_after,
            "q": q,
        }
        if lang_code and lang_code != "all":
            params["relevanceLanguage"] = lang_code
        sdata = fetch.api_get_json("search", params)
        vids_ids = [i["id"]["videoId"] for i in (sdata.get("items") or []) if i.get("id", {}).get("videoId")]
        if not vids_ids:
            return {"ok": True, "topic": q, "sample_videos": 0, "verdict": "NO DATA", "top_videos": []}
        vdata = fetch.api_get_json("videos", {"part": "snippet,statistics,contentDetails", "id": ",".join(vids_ids)})
        vitems = vdata.get("items") or []
        cids = list({v["snippet"]["channelId"] for v in vitems if v.get("snippet", {}).get("channelId")})
        subs_map: dict[str, int] = {}
        if cids:
            cdata = fetch.api_get_json("channels", {"part": "statistics", "id": ",".join(cids[:50])})
            for c in cdata.get("items") or []:
                subs_map[c["id"]] = int(c.get("statistics", {}).get("subscriberCount") or 0)

        views_list = []
        small_hits = 0
        breakout_hits = 0
        top_vids = []
        for v in vitems:
            vs = v.get("snippet", {})
            vc = int(v.get("statistics", {}).get("viewCount") or 0)
            dur = fetch.parse_iso_duration(v.get("contentDetails", {}).get("duration", "")) or 0
            cid = vs.get("channelId", "")
            subs = subs_map.get(cid, 0)
            vps = round(vc / max(1, subs), 1) if subs else 0
            views_list.append(vc)
            if subs <= 50_000:
                small_hits += 1
                if subs > 0 and (vc / subs) >= 5.0:
                    breakout_hits += 1
            top_vids.append({
                "id": v["id"],
                "title": vs.get("title", ""),
                "channel": vs.get("channelTitle", ""),
                "url": f"https://www.youtube.com/watch?v={v['id']}",
                "thumbnail": f"https://i.ytimg.com/vi/{v['id']}/mqdefault.jpg",
                "duration": dur,
                "views": vc,
                "subs": subs,
                "views_per_sub": vps,
            })

        n = len(vitems)
        median_views = int(statistics.median(views_list)) if views_list else 0
        hits_50k = sum(1 for x in views_list if x >= 50_000)
        small_pct = round(100 * small_hits / n) if n else 0
        demand_score = min(100, round((hits_50k / max(1, n)) * 60 + min(40, median_views / 5000)))
        openness_score = min(100, round(small_pct * 0.7 + min(30, breakout_hits * 8)))
        overall = round(demand_score * 0.5 + openness_score * 0.5)
        verdict = "ENTER NOW" if overall >= 65 else ("GOOD" if overall >= 45 else "CROWDED")
        top_vids.sort(key=lambda x: x["views"], reverse=True)
        top6 = top_vids[:6]
        detected_fmt = ""
        if top6:
            detected_fmt, top6 = _match_visual_format_gemini(
                top6[0].get("title", ""),
                top6[0].get("thumbnail", ""),
                top6,
            )
        return {
            "ok": True,
            "topic": q,
            "lang": lang_code,
            "detected_visual_format": detected_fmt,
            "sample_videos": n,
            "median_views": median_views,
            "hits_50k": hits_50k,
            "small_ch_pct": small_pct,
            "breakout_5x_count": breakout_hits,
            "demand_score": demand_score,
            "openness_score": openness_score,
            "overall_score": overall,
            "verdict": verdict,
            "top_videos": top6,
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def analyze_url(raw_url: str) -> dict[str, Any]:
    """Fetch live YouTube stats, long-form ratio, monetization, and faceless audit for any URL."""
    target = parse_youtube_target(raw_url)
    if target["kind"] == "empty":
        return {"ok": False, "error": "Please paste a YouTube channel or video URL."}

    keys = fetch.load_api_keys()
    if not keys:
        return {"ok": False, "error": "No YouTube API keys configured in .env."}

    ch = _resolve_channel(target)
    if not ch:
        return {"ok": False, "error": f"Could not find YouTube channel for: {raw_url}"}

    cid = ch["id"]
    snip = ch.get("snippet", {})
    stats = ch.get("statistics", {})
    uploads_pl = (ch.get("contentDetails", {}).get("relatedPlaylists") or {}).get("uploads", "")

    title = snip.get("title", "")
    handle = snip.get("customUrl") or f"@{cid}"
    if not handle.startswith("@"):
        handle = f"@{handle}"
    desc = snip.get("description", "")
    country = snip.get("country", "")
    created_at = snip.get("publishedAt", "")
    avatar = ((snip.get("thumbnails") or {}).get("medium") or {}).get("url", "")
    subs = int(stats.get("subscriberCount") or 0)
    total_views = int(stats.get("viewCount") or 0)
    video_count = int(stats.get("videoCount") or 0)

    age_days = None
    if created_at:
        try:
            dt = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
            age_days = max(1, (datetime.now(timezone.utc) - dt).days)
        except Exception:
            pass

    videos: list[dict[str, Any]] = []
    if uploads_pl:
        pl_data = fetch.api_get_json(
            "playlistItems",
            {"part": "contentDetails", "playlistId": uploads_pl, "maxResults": "35"},
        )
        vids_ids = [i["contentDetails"]["videoId"] for i in (pl_data.get("items") or []) if i.get("contentDetails")]
        if vids_ids:
            v_data = fetch.api_get_json(
                "videos",
                {"part": "snippet,statistics,contentDetails", "id": ",".join(vids_ids)},
            )
            for v in v_data.get("items") or []:
                vs = v.get("snippet", {})
                vst = v.get("statistics", {})
                dur = fetch.parse_iso_duration(v.get("contentDetails", {}).get("duration", "")) or 0
                vc = int(vst.get("viewCount") or 0)
                vid_id = v["id"]
                videos.append({
                    "id": vid_id,
                    "title": vs.get("title", ""),
                    "url": f"https://www.youtube.com/watch?v={vid_id}",
                    "thumbnail": f"https://i.ytimg.com/vi/{vid_id}/mqdefault.jpg",
                    "duration": dur,
                    "views": vc,
                    "published_at": vs.get("publishedAt", ""),
                    "views_per_sub": round(vc / max(1, subs), 2),
                })

    non_shorts = [v for v in videos if v["duration"] >= 60]
    long_forms = [v for v in videos if v["duration"] >= 480]
    long_form_pct = round(100 * len(long_forms) / len(videos)) if videos else 0
    avg_dur = round(sum(v["duration"] for v in videos) / len(videos)) if videos else 0
    views_list = [v["views"] for v in (non_shorts or videos)]
    median_views = int(statistics.median(views_list)) if views_list else 0
    top_videos = sorted(videos, key=lambda x: x["views"], reverse=True)[:6]
    max_mult = round(top_videos[0]["views"] / max(1, median_views), 2) if top_videos and median_views else 0.0

    # Monetization probe on top video
    monetized = None
    if top_videos:
        try:
            monetized = fetch.probe_video_yt_ad(top_videos[0]["id"])
        except Exception:
            monetized = None

    # Faceless check (regex + Gemini Vision)
    faceless_ok = True
    faceless_reason = "Passed faceless check"
    if discover.NON_FACELESS_RE.search(f"{title} {desc[:250]}"):
        faceless_ok = False
        faceless_reason = "Channel title/description matches non-faceless/TV/podcast/gaming pattern."
    else:
        gkey = discover.load_gemini_key()
        if gkey and top_videos:
            item_payload = {
                "name": title,
                "description": desc,
                "sample_vids": [(v["id"], v["title"]) for v in top_videos[:3]],
            }
            faceless_ok, faceless_reason = discover.ai_is_faceless_channel(item_payload, gkey)

    # Check if already tracked in channels.json
    already_tracked = False
    ch_path = BASE_DIR / "channels.json"
    if ch_path.exists():
        try:
            existing = json.loads(ch_path.read_text(encoding="utf-8"))
            already_tracked = any(c.get("channel_id") == cid for c in existing)
        except Exception:
            pass

    # Demand & Competition audit using meaningful non-stopword niche terms across top titles
    stop_w = {
        "what", "happens", "when", "where", "which", "who", "whom", "whose", "why", "how",
        "the", "and", "for", "with", "from", "into", "onto", "that", "this", "these", "those",
        "are", "was", "were", "have", "has", "had", "will", "would", "could", "should", "been",
        "you", "your", "they", "their", "them", "our", "out", "all", "one", "two", "part",
        "always", "never", "every", "about", "after", "before", "instead", "people", "things",
        "truths", "traits", "full", "movie", "video", "spent", "back", "same", "lost", "went",
    }
    word_counts: dict[str, int] = {}
    for v in top_videos[:5]:
        cleaned = re.sub(r"[^A-Za-z0-9\s]", " ", v.get("title", "")).lower()
        for w in set(cleaned.split()):
            if len(w) > 3 and w not in stop_w and not w.isdigit():
                word_counts[w] = word_counts.get(w, 0) + 1
    ranked_w = sorted(word_counts.items(), key=lambda x: (-x[1], x[0]))
    topic_words = [w for w, _ in ranked_w[:4]]
    if not topic_words and target["kind"] == "query":
        topic_words = target["value"].split()[:4]
    top0 = top_videos[0] if top_videos else {}
    market = (
        _demand_competition_audit(
            " ".join(topic_words),
            avg_dur,
            top0.get("title", ""),
            top0.get("thumbnail", ""),
        )
        if topic_words
        else {}
    )

    return {
        "ok": True,
        "channel_id": cid,
        "title": title,
        "handle": handle,
        "url": f"https://www.youtube.com/channel/{cid}",
        "avatar": avatar,
        "country": country,
        "created_at": created_at,
        "age_days": age_days,
        "subscribers": subs,
        "total_views": total_views,
        "video_count": video_count,
        "median_views": median_views,
        "max_multiplier": max_mult,
        "long_form_pct": long_form_pct,
        "avg_duration_sec": avg_dur,
        "monetized": monetized,
        "faceless_ok": faceless_ok,
        "faceless_reason": faceless_reason,
        "already_tracked": already_tracked,
        "market_audit": market,
        "top_videos": top_videos,
    }


if __name__ == "__main__":
    import sys
    u = sys.argv[1] if len(sys.argv) > 1 else "@Scarffyeatsmonkes"
    print(json.dumps(analyze_url(u), indent=2, ensure_ascii=False))
