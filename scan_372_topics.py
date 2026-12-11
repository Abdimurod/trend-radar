#!/usr/bin/env python3
"""Scan all 30 sections (I-XXX) of THE HUMAN STORY against live 30-day YouTube trends."""

from __future__ import annotations

import json
import re
import statistics
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fetch import (
    BASE_DIR,
    MIN_DURATION_SEC,
    PLAYLIST_LIMIT,
    api_get_json,
    load_api_key,
    parse_iso_duration,
    sanitize_error,
)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

OUT_JSON = BASE_DIR / "human_story_30_ranking.json"

NON_LATIN_RE = re.compile(r"[\u0400-\u04FF\u0600-\u06FF\u0900-\u097F\u0980-\u09FF\u0B80-\u0BFF\u4E00-\u9FFF\u3040-\u30FF\uAC00-\uD7AF]")
LOW_RPM_RE = re.compile(
    r"\b(hindi|urdu|katha|kahani|bharat|pakistan|bangla|tamil|telugu|marathi|espanol|español|portugues|português)\b",
    re.IGNORECASE,
)
NON_FACELESS_RE = re.compile(
    r"\b(pbs|bbc|dw documentary|arte|nat geo|national geographic|fox news|cnn|cna insider|history channel|discovery|disney|watchmojo|rmc story|terra x|ebs|kbs|abema|bsyoshimoto|kro-ncrv|cinenet|movie vault|artflix|bigmood films|cinema|podcast|talk show|diary of a ceo|bsmt|geopop|joe rogan|lex fridman)\b",
    re.IGNORECASE,
)
TIER1_COUNTRIES = {"US", "GB", "CA", "AU", "NZ", "IE", "SG", "DE", "CH", "AT", "FR", "BE", "NL", "SE", "NO", "DK", "FI", "LU", "IS"}

SECTIONS: list[dict[str, str]] = [
    {"id": "I", "range": "#1-9", "title": "Who We Are & Origins (Adam/Eve)", "query": "common ancestor mitochondrial eve human origins"},
    {"id": "II", "range": "#10-25", "title": "Other Human Species (Erectus/Naledi)", "query": "other human species homo erectus homo naledi"},
    {"id": "III", "range": "#26-31", "title": "Ghost Humans & Unknown DNA", "query": "ghost population ancient human DNA unknown species"},
    {"id": "IV", "range": "#32-46", "title": "Denisovans", "query": "denisovans ancient human species"},
    {"id": "V", "range": "#47-68", "title": "Neanderthals vs Homo Sapiens", "query": "neanderthals vs humans why they went extinct"},
    {"id": "VI", "range": "#69-76", "title": "Near Extinction & Bottlenecks", "query": "humanity almost went extinct bottleneck 900000"},
    {"id": "VII", "range": "#77-88", "title": "Discovery & Mastery of Fire", "query": "how early humans discovered fire"},
    {"id": "VIII", "range": "#89-99", "title": "First Cooked Food & Brain", "query": "first cooked food cooking changed human brain"},
    {"id": "IX", "range": "#100-112", "title": "Early Human Diet & Hunting", "query": "what did ancient humans actually eat diet"},
    {"id": "X", "range": "#113-125", "title": "Milk, Bread & Fermentation", "query": "ancient history of bread beer milk lactose"},
    {"id": "XI", "range": "#126-136", "title": "First Tools & Wood Technology", "query": "oldest stone age tools ancient technology"},
    {"id": "XII", "range": "#137-145", "title": "First Weapons (Spears & Bows)", "query": "oldest prehistoric weapons spears bow arrow"},
    {"id": "XIII", "range": "#146-154", "title": "First Houses & Shelters", "query": "oldest human shelter ancient house stone age"},
    {"id": "XIV", "range": "#155-163", "title": "Clothes, Needles & Shoes", "query": "when did humans start wearing clothes shoes"},
    {"id": "XV", "range": "#164-178", "title": "First Migrations Out of Africa", "query": "how first humans migrated out of africa"},
    {"id": "XVI", "range": "#179-187", "title": "Wolves to Dogs Domestication", "query": "how wolves became dogs evolution"},
    {"id": "XVII", "range": "#188-198", "title": "Death, Burials & Empathy", "query": "oldest human burial ancient empathy care"},
    {"id": "XVIII", "range": "#199-213", "title": "Cave Art, Ochre & Tattoos", "query": "oldest cave art ancient tattoo jewelry"},
    {"id": "XIX", "range": "#214-221", "title": "First Music & Dance", "query": "oldest musical instrument neanderthal flute"},
    {"id": "XX", "range": "#222-233", "title": "Origin of Speech & Language", "query": "when did humans start speaking first language"},
    {"id": "XXI", "range": "#234-245", "title": "Human Brain Growth & Shrinkage", "query": "why human brain got bigger then shrank"},
    {"id": "XXII", "range": "#246-269", "title": "Why Our Body Is So Weird", "query": "why humans walk upright lost hair chin"},
    {"id": "XXIII", "range": "#270-274", "title": "Genetic Switches Built Our Body", "query": "genetic changes that made us human skeleton"},
    {"id": "XXIV", "range": "#275-290", "title": "Modern Genetics (Eyes, Skin, Blood)", "query": "evolution of skin color blue eyes blood types"},
    {"id": "XXV", "range": "#291-301", "title": "Humans Are Still Evolving", "query": "humans are still evolving recent evolution"},
    {"id": "XXVI", "range": "#302-314", "title": "First Families, Elders & Trade", "query": "evolution of human family menopause social networks"},
    {"id": "XXVII", "range": "#315-322", "title": "First Murder & Prehistoric War", "query": "first human war prehistoric violence murder"},
    {"id": "XXVIII", "range": "#323-340", "title": "Farming, Gobekli Tepe & Cities", "query": "first human civilization gobekli tepe agriculture"},
    {"id": "XXIX", "range": "#341-357", "title": "Writing, Money, Debt & Taxes", "query": "invention of writing first money calendar"},
    {"id": "XXX", "range": "#358-372", "title": "First Known Name, Joke & Recipe", "query": "oldest known human name first recipe song"},
]


def chunked(seq: list[str], size: int) -> list[list[str]]:
    """Split a list into chunks of up to size items."""
    return [seq[i : i + size] for i in range(0, len(seq), size)]


def is_clean_english(text: str) -> bool:
    """Ensure text is Latin/English and free from non-faceless or low-RPM markers."""
    if not text:
        return True
    if NON_LATIN_RE.search(text):
        return False
    if LOW_RPM_RE.search(text):
        return False
    if NON_FACELESS_RE.search(text):
        return False
    return True


def fetch_channel_median(uploads_id: str, api_key: str) -> int:
    """Compute median views over up to 20 recent long-form videos for a channel."""
    try:
        pl = api_get_json(
            "playlistItems",
            {"part": "contentDetails", "playlistId": uploads_id, "maxResults": "30", "key": api_key},
        )
        vids = [it["contentDetails"]["videoId"] for it in (pl.get("items") or []) if it.get("contentDetails", {}).get("videoId")]
        if not vids:
            return 0
        vr = api_get_json(
            "videos",
            {"part": "statistics,contentDetails", "id": ",".join(vids[:50]), "key": api_key},
        )
        counts = []
        for item in vr.get("items") or []:
            dur = parse_iso_duration(item.get("contentDetails", {}).get("duration")) or 0
            raw_v = item.get("statistics", {}).get("viewCount")
            if dur >= MIN_DURATION_SEC and raw_v is not None and int(raw_v) > 0:
                counts.append(int(raw_v))
            if len(counts) >= PLAYLIST_LIMIT:
                break
        if len(counts) < 3:
            return 0
        return int(round(statistics.median(counts)))
    except Exception:
        return 0


def score_section(
    videos: list[dict[str, Any]],
    best_vid: dict[str, Any] | None,
) -> float:
    """Compute 0-100 opportunity score combining demand, 7d freshness, small-channel access, and outlier."""
    if not videos or not best_vid:
        return 0.0
    # 1. Demand (0-35): top views + count of >=20K videos
    top_views = max(v["views"] for v in videos)
    demand_20k = sum(1 for v in videos if v["views"] >= 20_000)
    demand_score = min(22.0, (top_views / 250_000) * 22.0) + min(13.0, demand_20k * 2.5)

    # 2. Small-channel accessibility (0-25): <=20K subs breaking out (1K-10K ideal)
    small_hits = [v for v in videos if v["subs"] <= 50_000 and v["views"] >= 15_000]
    tiny_hits = [v for v in videos if v["subs"] <= 15_000 and v["views"] >= 15_000]
    access_score = min(15.0, len(small_hits) * 5.0) + (10.0 if tiny_hits else (5.0 if best_vid["subs"] <= 100_000 else 0.0))

    # 3. 7-day freshness & velocity (0-20)
    has_7d = any(v["age_days"] <= 7 for v in videos)
    max_vpd = max(v["views_per_day"] for v in videos)
    fresh_score = (10.0 if has_7d else (5.0 if best_vid["age_days"] <= 14 else 0.0)) + min(10.0, (max_vpd / 20_000) * 10.0)

    # 4. Outlier multiplier (0-20)
    mult = best_vid.get("multiplier") or 0.0
    if mult >= 50.0:
        out_score = 20.0
    elif mult >= 10.0:
        out_score = 16.0
    elif mult >= 5.0:
        out_score = 12.0
    elif mult >= 2.0:
        out_score = 7.0
    else:
        out_score = min(5.0, mult * 2.5)

    return round(min(100.0, demand_score + access_score + fresh_score + out_score), 1)


def main() -> int:
    api_key = load_api_key()
    if not api_key:
        print("Missing YOUTUBE_API_KEY", file=sys.stderr)
        return 1

    t0 = time.perf_counter()
    now_utc = datetime.now(timezone.utc)
    pub_30d = (now_utc - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")

    section_vid_ids: dict[str, list[str]] = {}
    all_vid_ids: list[str] = []
    seen_global: set[str] = set()
    quota_hit = False

    print(f"Scanning all {len(SECTIONS)} sections (last 30 days, English long-form)...")
    for sec in SECTIONS:
        try:
            res = api_get_json(
                "search",
                {
                    "part": "snippet",
                    "type": "video",
                    "regionCode": "US",
                    "relevanceLanguage": "en",
                    "order": "viewCount",
                    "publishedAfter": pub_30d,
                    "maxResults": "15",
                    "q": sec["query"],
                    "key": api_key,
                },
            )
            ids: list[str] = []
            for it in res.get("items") or []:
                vid = it.get("id", {}).get("videoId")
                title = it.get("snippet", {}).get("title") or ""
                if vid and is_clean_english(title):
                    ids.append(vid)
                    if vid not in seen_global:
                        seen_global.add(vid)
                        all_vid_ids.append(vid)
            section_vid_ids[sec["id"]] = ids
        except Exception as exc:
            msg = sanitize_error(str(exc))
            print(f"  [WARN] Section {sec['id']} search failed: {msg}")
            section_vid_ids[sec["id"]] = []
            if "quotaExceeded" in msg:
                quota_hit = True
                break

    print(f"  Unique candidate videos across sections: {len(all_vid_ids)}")
    vid_details: dict[str, dict[str, Any]] = {}
    cand_channel_ids: list[str] = []
    seen_cids: set[str] = set()

    for batch in chunked(all_vid_ids, 50):
        try:
            vr = api_get_json(
                "videos",
                {"part": "snippet,statistics,contentDetails", "id": ",".join(batch), "key": api_key},
            )
        except Exception as exc:
            print(f"  [WARN] videos batch failed: {sanitize_error(str(exc))}")
            continue

        for it in vr.get("items") or []:
            vid = it.get("id")
            dur = parse_iso_duration(it.get("contentDetails", {}).get("duration")) or 0
            views = int(it.get("statistics", {}).get("viewCount") or 0)
            if dur < MIN_DURATION_SEC * 4 or views < 5_000:
                continue
            sn = it.get("snippet", {})
            title = sn.get("title") or ""
            ch_title = sn.get("channelTitle") or ""
            lang_tag = (sn.get("defaultAudioLanguage") or sn.get("defaultLanguage") or "").lower()
            if lang_tag and not lang_tag.startswith("en"):
                continue
            if not (is_clean_english(title) and is_clean_english(ch_title)):
                continue
            cid = sn.get("channelId")
            if not cid:
                continue
            pub_at = sn.get("publishedAt") or ""
            dt = datetime.fromisoformat(pub_at.replace("Z", "+00:00"))
            age_days = max(1, int((now_utc - dt).total_seconds() // 86400))
            vid_details[vid] = {
                "id": vid,
                "title": title,
                "url": f"https://www.youtube.com/watch?v={vid}",
                "thumbnail": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                "channel_id": cid,
                "channel_name": ch_title,
                "views": views,
                "duration": dur,
                "published_at": pub_at,
                "age_days": age_days,
                "views_per_day": round(views / age_days, 1),
            }
            if cid not in seen_cids:
                seen_cids.add(cid)
                cand_channel_ids.append(cid)

    channel_meta: dict[str, dict[str, Any]] = {}
    for batch in chunked(cand_channel_ids, 50):
        try:
            cr = api_get_json(
                "channels",
                {"part": "snippet,statistics,contentDetails", "id": ",".join(batch), "key": api_key},
            )
        except Exception as exc:
            print(f"  [WARN] channels batch failed: {sanitize_error(str(exc))}")
            continue

        for ch in cr.get("items") or []:
            cid = ch.get("id")
            sn = ch.get("snippet", {})
            country = (sn.get("country") or "").strip().upper()
            if country and country not in TIER1_COUNTRIES:
                continue
            ch_name = sn.get("title") or cid
            desc = sn.get("description") or ""
            if not (is_clean_english(ch_name) and is_clean_english(desc[:300])):
                continue
            uploads = ch.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")
            subs = int(ch.get("statistics", {}).get("subscriberCount") or 0)
            if cid and uploads:
                channel_meta[cid] = {
                    "channel_id": cid,
                    "name": ch_name,
                    "subs": subs,
                    "uploads": uploads,
                    "country": country,
                }

    # Gather valid videos per section & identify up to 35 breakout channels to compute true medians
    sec_videos: dict[str, list[dict[str, Any]]] = defaultdict(list)
    channels_to_median: dict[str, str] = {}

    for sec in SECTIONS:
        sid = sec["id"]
        vlist: list[dict[str, Any]] = []
        for vid in section_vid_ids.get(sid, []):
            v = vid_details.get(vid)
            if not v:
                continue
            cm = channel_meta.get(v["channel_id"])
            if not cm:
                continue
            merged = {**v, "subs": cm["subs"], "uploads": cm["uploads"]}
            vlist.append(merged)

        # Pick best candidate video (prefer smaller channels <=100K subs with strong views, else top views)
        vlist.sort(key=lambda x: ((1 if x["subs"] <= 100_000 else 0), x["views_per_day"], x["views"]), reverse=True)
        sec_videos[sid] = vlist
        for candidate in vlist[:2]:
            if len(channels_to_median) < 45:
                channels_to_median[candidate["channel_id"]] = candidate["uploads"]

    print(f"  Computing true channel medians for {len(channels_to_median)} standout channels...")
    medians: dict[str, int] = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = {pool.submit(fetch_channel_median, up, api_key): cid for cid, up in channels_to_median.items()}
        for fut in as_completed(futs):
            cid = futs[fut]
            medians[cid] = fut.result()

    ranked: list[dict[str, Any]] = []
    for sec in SECTIONS:
        sid = sec["id"]
        vlist = sec_videos.get(sid, [])
        for v in vlist:
            med = medians.get(v["channel_id"], 0)
            v["channel_median"] = med
            v["multiplier"] = round(v["views"] / med, 2) if med > 0 else 0.0

        # Choose top representative video by outlier multiplier first, then views_per_day
        vlist_scored = sorted(
            vlist,
            key=lambda x: (x["multiplier"] >= 2.0, x["multiplier"], x["views_per_day"]),
            reverse=True,
        )
        best = vlist_scored[0] if vlist_scored else None
        opp_score = score_section(vlist, best)
        has_7d = any(v["age_days"] <= 7 for v in vlist)
        small_winner = any(v["subs"] <= 20_000 and v["views"] >= 15_000 for v in vlist)

        ranked.append(
            {
                "section_id": sid,
                "range": sec["range"],
                "title": sec["title"],
                "query": sec["query"],
                "score": opp_score,
                "video_count": len(vlist),
                "has_7d_hit": has_7d,
                "has_small_channel_hit": small_winner,
                "top_video": best,
                "top_3_videos": vlist_scored[:3],
            }
        )

    ranked.sort(key=lambda r: (r["score"], (r["top_video"]["multiplier"] if r["top_video"] else 0)), reverse=True)
    for idx, row in enumerate(ranked, 1):
        row["rank"] = idx

    elapsed = time.perf_counter() - t0
    payload = {
        "generated_at": now_utc.isoformat(),
        "elapsed_sec": round(elapsed, 2),
        "sections_scanned": len(ranked),
        "quota_warning": quota_hit,
        "hot_count": sum(1 for r in ranked if r["score"] >= 70.0),
        "active_7d_count": sum(1 for r in ranked if r["has_7d_hit"]),
        "small_hit_count": sum(1 for r in ranked if r["has_small_channel_hit"]),
        "max_multiplier": max(((r["top_video"]["multiplier"] if r["top_video"] else 0.0) for r in ranked), default=0.0),
        "sections": ranked,
    }
    OUT_JSON.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    print("-" * 96)
    print(f"Scan Complete in {elapsed:.2f}s | Hot (>=70): {payload['hot_count']} | 7d Active: {payload['active_7d_count']} | Max Outlier: {payload['max_multiplier']:.2f}x")
    for r in ranked[:15]:
        tv = r["top_video"]
        if tv:
            print(f"  #{r['rank']:2d} [{r['score']:5.1f}] {r['section_id']:>4} ({r['range']:<8}) {r['title']:<36} | {tv['multiplier']:6.1f}x | {tv['views']:>9,} ({tv['age_days']}d, {tv['subs']:,} subs)")
        else:
            print(f"  #{r['rank']:2d} [  0.0] {r['section_id']:>4} ({r['range']:<8}) {r['title']:<36} | (no qualifying 30d hits)")
    print("-" * 96)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
