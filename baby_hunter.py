import json
import os
import re
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = Path(r"D:\MRDM2N\YT\trend-radar")

def load_keys():
    env_p = BASE / ".env"
    keys = []
    if env_p.exists():
        for line in env_p.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            kname, val = line.split("=", 1)
            kname = kname.strip()
            if kname in ("YOUTUBE_API_KEY", "YOUTUBE_API_KEYS") or kname.startswith("YOUTUBE_API_KEY_"):
                val = val.split("#", 1)[0].strip().strip('"').strip("'")
                for k in val.split(","):
                    k = k.strip().strip('"').strip("'")
                    if k.startswith("AIza") and k not in keys:
                        keys.append(k)
    return keys

KEYS = load_keys()
KEY_IDX = 0

def yt_get(endpoint, params):
    global KEY_IDX
    for _ in range(len(KEYS)):
        p = dict(params)
        p["key"] = KEYS[KEY_IDX % len(KEYS)]
        url = f"https://www.googleapis.com/youtube/v3/{endpoint}?{urllib.parse.urlencode(p)}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "NichePulse/1.0"})
            with urllib.request.urlopen(req, timeout=15) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code in (403, 429):
                KEY_IDX += 1
                continue
            return {}
        except Exception:
            return {}
    return {}

def parse_iso_dur(s):
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", s or "")
    if not m:
        return 0
    return int(m.group(1) or 0) * 3600 + int(m.group(2) or 0) * 60 + int(m.group(3) or 0)

QUERIES = [
    # Code / 3D Simulation / Data & Levels
    "simulation 10 million years",
    "what happens if simulation",
    "3d animation explained",
    "how different levels of",
    "every level of explained",
    "map animation explained",
    "stickman explained",
    "how it works 3d",
    "timeline of the future",
    # AI Cinematic / POV / Speculative
    "pov you wake up in",
    "day in the life of ancient",
    "what if humans disappeared",
    "what happens if you",
    "ai documentary",
    # High-Retention Faceless Long-Form
    "explained in 15 minutes",
    "why nobody talks about",
    "the hidden truth about",
    "how this company collapsed",
    "engineering disaster explained",
    "science explained animation",
    "psychology of why people",
    "forgotten history documentary",
]

def detect_visual_signal(title: str) -> str:
    tl = (title or "").lower()
    if re.search(r"\b(simulation|3d|million years|evolv|island|physics|blender|animation)\b", tl):
        return "Code / 3D Sim"
    if re.search(r"\b(level|levels|iq |tier|ranked|spectrum|timeline|comparison)\b", tl):
        return "Levels / Data Viz"
    if re.search(r"\b(pov|wake up|day in the life|ancient|medieval|roman|ai |future)\b", tl):
        return "AI Cinematic"
    if re.search(r"\b(map|border|country|geopolit|route|war|economy)\b", tl):
        return "Map / Explainer"
    if re.search(r"\b(collapse|disaster|engineering|company|bankrupt|failed)\b", tl):
        return "Forensic / Collapse"
    return "Faceless Long-Form"

BLOCK_WORDS = [
    "billionaire", "waitress", "beggar", "ceo ", "bride", "husband", "wife",
    "bodycam", "arrested", "police", "news", "bbc", "cnn", "fox", "espn",
    "podcast", "interview", "vlog", "reaction", "gameplay", "minecraft", "roblox",
    "trailer", "official music", "shorts", "highlights", "live stream",
]

def main():
    now = datetime.now(timezone.utc)
    pub_after = (now - timedelta(days=14)).strftime("%Y-%m-%dT%H:%M:%SZ")
    import niche_discovery

    # Use native-language queries from query_bank.json rotated round-robin across ALL 22 languages
    # (NEVER send English query text with a foreign relevanceLanguage tag!).
    # Keeps the EXACT same query count (len(QUERIES)) => 0 extra API calls / quota.
    qb_path = BASE / "query_bank.json"
    batch_queries: list[tuple[str, str]] = []
    if qb_path.exists():
        try:
            raw_qb = json.loads(qb_path.read_text(encoding="utf-8-sig"))
            parsed_qb = [tuple(str(x) for x in r) for r in raw_qb if isinstance(r, list) and len(r) == 5]
            rr_qb = niche_discovery.interleave_queries_round_robin(parsed_qb)
            lang_state_p = BASE / "logs" / "baby_lang_rotation.json"
            q_offset = 0
            if lang_state_p.exists():
                try:
                    q_offset = int(json.loads(lang_state_p.read_text(encoding="utf-8")).get("offset", 0))
                except Exception:
                    q_offset = 0
            batch_size = len(QUERIES)
            for i in range(batch_size):
                row = rr_qb[(q_offset + i) % len(rr_qb)]
                batch_queries.append((row[0], row[4]))
            try:
                lang_state_p.parent.mkdir(parents=True, exist_ok=True)
                lang_state_p.write_text(
                    json.dumps({"offset": (q_offset + batch_size) % len(rr_qb)}, indent=2),
                    encoding="utf-8",
                )
            except Exception:
                pass
        except Exception:
            batch_queries = []
    if not batch_queries:
        batch_queries = [("en", q) for q in QUERIES]

    cand_vids = {}
    for lang_code, q in batch_queries:
        res = yt_get("search", {
            "part": "snippet",
            "q": q,
            "type": "video",
            "videoDuration": "medium",
            "publishedAfter": pub_after,
            "relevanceLanguage": lang_code,
            "order": "viewCount",
            "maxResults": 50,
        })
        for it in res.get("items", []):
            vid = it.get("id", {}).get("videoId")
            sn = it.get("snippet", {})
            cid = sn.get("channelId")
            title = sn.get("title", "")
            tl = title.lower()
            if not vid or not cid:
                continue
            if any(b in tl for b in BLOCK_WORDS):
                continue
            if vid not in cand_vids:
                cand_vids[vid] = {
                    "video_id": vid,
                    "channel_id": cid,
                    "title": title,
                    "channel_title": sn.get("channelTitle", ""),
                    "published_at": sn.get("publishedAt", ""),
                    "language": lang_code,
                }

    # Fetch video stats & durations
    vids_list = list(cand_vids.keys())
    v_info = {}
    for i in range(0, len(vids_list), 50):
        res = yt_get("videos", {"part": "statistics,contentDetails", "id": ",".join(vids_list[i:i+50])})
        for it in res.get("items", []):
            dur = parse_iso_dur(it.get("contentDetails", {}).get("duration", ""))
            views = int(it.get("statistics", {}).get("viewCount", 0) or 0)
            if dur >= 480 and views >= 10000:
                v_info[it["id"]] = {"dur": dur, "views": views}

    # Fetch channel creation dates for matching videos
    cids = list({cand_vids[v]["channel_id"] for v in v_info})
    ch_info = {}
    for i in range(0, len(cids), 50):
        res = yt_get("channels", {"part": "snippet,statistics", "id": ",".join(cids[i:i+50])})
        for it in res.get("items", []):
            created = it.get("snippet", {}).get("publishedAt", "")
            try:
                dt = datetime.fromisoformat(created.replace("Z", "+00:00"))
                age_d = (now - dt).days
            except Exception:
                age_d = 9999
            subs = int(it.get("statistics", {}).get("subscriberCount", 0) or 0)
            vc = int(it.get("statistics", {}).get("videoCount", 0) or 0)
            ch_info[it["id"]] = {
                "age_days": age_d,
                "created_at": created[:10],
                "subs": subs,
                "video_count": vc,
                "title": it.get("snippet", {}).get("title", ""),
                "country": it.get("snippet", {}).get("country", ""),
            }

    best_by_ch: dict[str, dict] = {}
    for vid, vi in v_info.items():
        cv = cand_vids[vid]
        cid = cv["channel_id"]
        ci = ch_info.get(cid)
        # Strict 0-30 day window; NEVER auto-reject 1-4 video channels
        if not ci or not (0 <= ci["age_days"] <= 30):
            continue
        if any(b in ci["title"].lower() for b in BLOCK_WORDS):
            continue
        try:
            pub_dt = datetime.fromisoformat(cv["published_at"].replace("Z", "+00:00"))
            v_age = max(1, (now - pub_dt).days)
        except Exception:
            v_age = max(1, min(ci["age_days"], 14))
        vel_7d = round(vi["views"] / max(1, min(v_age, 7)), 1)
        vps = round(vi["views"] / max(1, ci["subs"]), 2)
        cand = {
            "channel_id": cid,
            "channel_name": ci["title"],
            "channel_url": f"https://www.youtube.com/channel/{cid}",
            "language": cv.get("language", "en"),
            "age_days": ci["age_days"],
            "priority_tier": "0-14d" if ci["age_days"] <= 14 else "15-30d",
            "created_at": ci["created_at"],
            "subs": ci["subs"],
            "video_count": ci["video_count"],
            "early_sparse_catalog": 1 <= ci["video_count"] <= 4,
            "country": ci["country"],
            "top_video_id": vid,
            "top_video_title": cv["title"],
            "top_video_url": f"https://www.youtube.com/watch?v={vid}",
            "top_video_views": vi["views"],
            "top_video_min": round(vi["dur"] / 60, 1),
            "views_7d_velocity": vel_7d,
            "views_per_sub": vps,
            "published_at": cv["published_at"][:10],
            "format_signal": detect_visual_signal(cv["title"]),
            "faceless_status": "UNVERIFIED",
        }
        prev = best_by_ch.get(cid)
        rank = (cand["views_7d_velocity"], cand["views_per_sub"], cand["top_video_views"])
        if prev is None or rank > (prev["views_7d_velocity"], prev["views_per_sub"], prev["top_video_views"]):
            best_by_ch[cid] = cand
    babies = list(best_by_ch.values())

    # Prioritize 0-14d channels first, then 7d view velocity, then views/sub ratio
    babies.sort(key=lambda x: (0 if x["priority_tier"] == "0-14d" else 1, -x["views_7d_velocity"], -x["views_per_sub"], -x["top_video_views"]))
    out_p = BASE / "baby_breakouts.json"
    out_p.write_text(json.dumps({"generated_at": now.isoformat(), "count": len(babies), "channels": babies}, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"SCANNED_VIDEOS={len(cand_vids)} | QUALIFIED_8M_10K={len(v_info)} | BABY_CHANNELS_LE30D={len(babies)}")
    for b in babies[:15]:
        print(f"{b['age_days']:2d}d [{b['priority_tier']}] | {b['language']} | {b['video_count']:2d}v | {b['subs']:6,d} sub | {b['views_7d_velocity']:9,.0f}/d | {b['views_per_sub']:6.1f}x sub | {b['top_video_min']:4.1f}m | {b['channel_name']} -> {b['top_video_title'][:60]} | {b['channel_url']}")

if __name__ == "__main__":
    main()
