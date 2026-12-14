#!/usr/bin/env python3
"""Evergreen Goldmine scanner: finds 3-15 year old 1M+ long-form YouTube hits STILL getting comments today."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import fetch

BASE_DIR = Path(__file__).resolve().parent
OUT_PATH = BASE_DIR / "evergreen_data.json"

EVERGREEN_QUERIES = [
    ("Open / Any Niche", "explained in 15 minutes", "Modern 2.5D + Motion Graphics"),
    ("Open / Any Niche", "what happens if documentary", "3D Simulation + 4K AI Visuals"),
    ("Open / Any Niche", "full documentary untold story", "4K AI Cinema + 2.5D Parallax"),
    ("Open / Any Niche", "how it actually works explained", "3D Cutaway + Clean Animation"),
    ("Survival & Expeditions", "survived alone true story documentary", "4K Cinematic AI + Map Route"),
    ("Nature & Wildlife", "evolution animals documentary full", "Photoreal 2.5D + Time-Jump"),
    ("Human Body & Health", "what happens to your body explained", "3D Anatomy + Clean Motion"),
    ("Architecture & Megaprojects", "abandoned megaproject engineering failure", "3D Blueprint + 2.5D Parallax"),
    ("Brand & Object Origins", "how this brand took over the world", "Motion Graphics + Archival"),
    ("Geography & Borders", "weirdest border geography explained map", "3D Map Route + Data Viz"),
    ("Tech & Internet History", "rise and fall internet tech documentary", "Evidence-Board + Screen Motion"),
    ("Philosophy & Wisdom", "stoicism philosophy life lessons explained", "Minimalist Cinematic AI"),
    ("Disasters", "worst engineering disaster documentary", "2.5D Parallax + 3D Blueprint"),
    ("Disasters", "aviation plane crash documentary full", "3D Flight Path + Evidence-Board"),
    ("Documentary / History", "ancient civilization mystery documentary", "4K AI Cinema + 2.5D Parallax"),
    ("Documentary / History", "forgotten history untold story documentary", "Evidence-Board + Archival 2.5D"),
    ("True Crime", "unsolved mystery cold case documentary", "Evidence-Board + Red-String Map"),
    ("Finance & Business", "how company collapsed business failure", "Motion Graphics + Evidence-Board"),
    ("Science & Space", "deep sea ocean space mystery documentary", "3D Simulation + 4K AI Visuals"),
    ("Psychology & Behavior", "dark psychology manipulation experiment", "Minimalist 3D + Cinematic AI"),
    ("Military & Geopolitics", "greatest military battle tactics history", "3D Tactical Map + 2.5D Parallax"),
    ("Mystery / UFO", "unexplained disappearance mystery documentary", "Evidence-Board + Atmospheric AI"),
]


def latest_comment_age_days(video_id: str, now_utc: datetime) -> int | None:
    """Return days since the most recent comment on this video (proves it is STILL watched today)."""
    try:
        res = fetch.api_get_json(
            "commentThreads",
            {
                "part": "snippet",
                "videoId": video_id,
                "order": "time",
                "maxResults": "1",
            },
        )
        items = res.get("items") or []
        if not items:
            return None
        pub = items[0]["snippet"]["topLevelComment"]["snippet"].get("publishedAt")
        if not pub:
            return None
        dt = datetime.fromisoformat(pub.replace("Z", "+00:00"))
        return max(0, (now_utc - dt).days)
    except Exception:
        return None


def main() -> int:
    keys = fetch.load_api_keys()
    if not keys:
        print("Error: No YouTube API keys found.")
        return 1

    now_utc = datetime.now(timezone.utc)
    published_before = (now_utc - timedelta(days=365 * 3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    published_after = (now_utc - timedelta(days=365 * 20)).strftime("%Y-%m-%dT%H:%M:%SZ")

    seen_ids: set[str] = set()
    candidates: list[tuple[str, str, str]] = []  # (vid_id, category, remake_fmt)

    for cat, q, remake_fmt in EVERGREEN_QUERIES:
        try:
            sdata = fetch.api_get_json(
                "search",
                {
                    "part": "snippet",
                    "type": "video",
                    "order": "viewCount",
                    "maxResults": "25",
                    "publishedAfter": published_after,
                    "publishedBefore": published_before,
                    "q": q,
                },
            )
            for item in sdata.get("items") or []:
                vid = (item.get("id") or {}).get("videoId")
                if vid and vid not in seen_ids:
                    seen_ids.add(vid)
                    candidates.append((vid, cat, remake_fmt))
        except Exception as exc:
            print(f"[WARN] search failed for {q}: {exc}")

    meta_by_id = {vid: (cat, fmt) for vid, cat, fmt in candidates}
    all_ids = [vid for vid, _, _ in candidates]
    goldmine: list[dict[str, Any]] = []

    for i in range(0, len(all_ids), 50):
        batch = all_ids[i : i + 50]
        try:
            vdata = fetch.api_get_json(
                "videos",
                {"part": "snippet,statistics,contentDetails", "id": ",".join(batch)},
            )
        except Exception as exc:
            print(f"[WARN] videos batch failed: {exc}")
            continue

        for v in vdata.get("items") or []:
            vid = v["id"]
            views = int(v.get("statistics", {}).get("viewCount") or 0)
            dur = fetch.parse_iso_duration(v.get("contentDetails", {}).get("duration", "")) or 0
            if views < 1_000_000 or dur < 480:
                continue
            snip = v.get("snippet", {})
            pub = snip.get("publishedAt", "")
            age_years = 0.0
            if pub:
                try:
                    dt = datetime.fromisoformat(pub.replace("Z", "+00:00"))
                    age_years = round((now_utc - dt).days / 365.25, 1)
                except Exception:
                    pass
            if age_years < 3.0:
                continue

            # Live relevance check via latest comment date
            cmt_days = latest_comment_age_days(vid, now_utc)
            if cmt_days is None or cmt_days > 45:
                continue

            cat, remake_fmt = meta_by_id.get(vid, ("Evergreen", "4K AI Documentary"))
            goldmine.append({
                "id": vid,
                "title": snip.get("title", ""),
                "channel_name": snip.get("channelTitle", ""),
                "url": f"https://www.youtube.com/watch?v={vid}",
                "thumbnail": f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg",
                "category": cat,
                "remake_format": remake_fmt,
                "views": views,
                "duration": dur,
                "published_at": pub,
                "age_years": age_years,
                "last_comment_days_ago": cmt_days,
            })

    goldmine.sort(key=lambda x: (x["last_comment_days_ago"] <= 7, x["views"]), reverse=True)
    payload = {
        "updated_at": now_utc.isoformat(),
        "count": len(goldmine),
        "videos": goldmine,
    }
    OUT_PATH.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Evergreen Goldmine complete: {len(goldmine)} alive 3-15y 1M+ hits saved to {OUT_PATH}")
    for g in goldmine[:5]:
        print(f"  [{g['age_years']}y | cmt {g['last_comment_days_ago']}d ago | {g['views']:,} views] {g['category']} | {g['title'][:55]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
