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
    "explained in 15 minutes",
    "full documentary 2026",
    "why nobody talks about",
    "the hidden truth about",
    "what happens if you",
    "how different levels of",
    "after 60 you should never",
    "social security retirement 2026",
    "ancient civilization nobody",
    "survived alone for",
    "why this country is",
    "how this company collapsed",
    "the dark side of",
    "inside the world's most",
    "forgotten history documentary",
    "science explained animation",
    "psychology of why people",
    "engineering disaster explained",
]

BLOCK_WORDS = [
    "billionaire", "waitress", "beggar", "ceo ", "bride", "husband", "wife",
    "bodycam", "arrested", "police", "news", "bbc", "cnn", "fox", "espn",
    "podcast", "interview", "vlog", "reaction", "gameplay", "minecraft", "roblox",
    "trailer", "official music", "shorts", "highlights", "live stream",
]

def main():
    now = datetime.now(timezone.utc)
    pub_after = (now - timedelta(days=14)).strftime("%Y-%m-%dT%H:%M:%SZ")
    cand_vids = {}
    for q in QUERIES:
        res = yt_get("search", {
            "part": "snippet",
            "q": q,
            "type": "video",
            "videoDuration": "medium",
            "publishedAfter": pub_after,
            "relevanceLanguage": "en",
            "order": "viewCount",
            "maxResults": 15,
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
                cand_vids[vid] = {"video_id": vid, "channel_id": cid, "title": title, "channel_title": sn.get("channelTitle", ""), "published_at": sn.get("publishedAt", "")}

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

    babies = []
    seen_ch = set()
    for vid, vi in v_info.items():
        cv = cand_vids[vid]
        cid = cv["channel_id"]
        ci = ch_info.get(cid)
        if not ci or ci["age_days"] > 35 or cid in seen_ch:
            continue
        if any(b in ci["title"].lower() for b in BLOCK_WORDS):
            continue
        seen_ch.add(cid)
        babies.append({
            "channel_id": cid,
            "channel_name": ci["title"],
            "channel_url": f"https://www.youtube.com/channel/{cid}",
            "age_days": ci["age_days"],
            "created_at": ci["created_at"],
            "subs": ci["subs"],
            "video_count": ci["video_count"],
            "country": ci["country"],
            "top_video_title": cv["title"],
            "top_video_url": f"https://www.youtube.com/watch?v={vid}",
            "top_video_views": vi["views"],
            "top_video_min": round(vi["dur"] / 60, 1),
            "published_at": cv["published_at"][:10],
        })

    babies.sort(key=lambda x: -x["top_video_views"])
    out_p = BASE / "baby_breakouts.json"
    out_p.write_text(json.dumps({"generated_at": now.isoformat(), "count": len(babies), "channels": babies}, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"SCANNED_VIDEOS={len(cand_vids)} | QUALIFIED_8M_10K={len(v_info)} | BABY_CHANNELS_LE35D={len(babies)}")
    for b in babies[:15]:
        print(f"{b['age_days']:2d}d | {b['video_count']:2d}v | {b['subs']:6,d} sub | {b['top_video_views']:9,d} views | {b['top_video_min']:4.1f}m | {b['channel_name']} -> {b['top_video_title'][:70]} | {b['channel_url']}")

if __name__ == "__main__":
    main()
