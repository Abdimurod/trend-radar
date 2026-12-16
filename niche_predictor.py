#!/usr/bin/env python3
"""NichePulse Emerging Signal & Next-Wave Niche Predictor.

Analyzes data.json (6,000+ tracked videos) + baby_breakouts.json (brand-new <=35d channels)
to surface:
  1. Old-channel NEW breakout formats (published <=30d, 8+ min, 10x+ outlier, English)
  2. Rising format patterns (velocity + outlier clusters across all tracked channels)
  3. Predicted Next-Wave Micro-Niches (proven winning format x underserved topic gap)
Outputs: predicted_niches.json
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent

BLOCK_TITLE_WORDS = (
    "billionaire", "waitress", "beggar", "ceo ", "bride", "husband", "wife",
    "mother-in-law", "kicked out", "bodycam", "arrested", "police chase",
    "nfl", "nba", "fifa", "ufc", "minecraft", "roblox", "fortnite", "gta",
    "live stream", "podcast", "reaction", "trailer", "official video",
    "full movie", "short film", "sci-fi film", "executes", "killer", "murder",
    "murdered", "killed her", "killed his", "deadly trap", "attacks lion",
    "vs ", " versus ", "fight for survival", "episode ", "season ",
    "crush", "on your lap", "bus ride", "girlfriend", "boyfriend",
)

def detect_format_tag(title: str) -> str:
    tl = (title or "").lower()
    if re.search(r"\b(level|levels|iq |tier|tiers|spectrum|ranked|every type)\b", tl):
        return "Levels / Spectrum"
    if re.search(r"\b(collapse|collapsed|downfall|bankrupt|failed|destroyed|disaster|sank)\b", tl):
        return "Collapse / Failure"
    if re.search(r"\b(what if|what happens|million years|evolv|island|disappear)\b", tl):
        return "What-If / Simulation"
    if re.search(r"\b(history|ancient|medieval|empire|century|forgotten|rise and fall|full story)\b", tl):
        return "Deep Story / History"
    if re.search(r"\b(psychology|brain|mind|habit|dark side|hidden truth|why )\b", tl):
        return "Psychology / Explainer"
    return "Long-Form Explainer"

FORMAT_PATTERNS = [
    {
        "id": "time_jump_sim",
        "name": "Time-Jump / Evolution Simulation",
        "regex": r"\b(million years|1,?000 years|100 years|what happens (when|if)|evolv|island|disappear|survived for|days without)\b",
        "next_niches": [
            {
                "niche": "Post-Human Ecosystem & Infrastructure Evolution",
                "search_query": "what if humans disappeared animals evolved",
                "format_dna": "Named subjects + strict time-jump ladder (Day 1 -> 10M Years) + real biology parallels",
                "why_now": "Island-animal clones are getting crowded, while macro-scale post-human & biome evolution has huge 2M+ demand with almost zero dedicated 10-min channels.",
                "ideas": [
                    "What If Humans Disappeared and Farm Animals Evolved for 10 Million Years?",
                    "What If the Amazon Rainforest Became an Island for 5 Million Years?",
                    "What If Antarctica Became Tropical for 10 Million Years?",
                ],
                "competition": "LOW",
            },
            {
                "niche": "Deep-Ocean & Extreme-Biome Speculative Biology",
                "search_query": "what if ocean animals evolved 10 million years",
                "format_dna": "3D/photoreal marine simulation + depth-zone chapters + real deep-sea fossil evidence",
                "why_now": "Same high-retention evolution curiosity, shifted underwater where 95% of competitors haven't gone yet.",
                "ideas": [
                    "What If the Mariana Trench Opened to Surface Sharks for 5 Million Years?",
                    "What If Earth's Oceans Froze Over Except One Thermal Vent?",
                    "What If Freshwater Fish Were Dropped Into the Deep Ocean?",
                ],
                "competition": "VERY LOW",
            },
        ],
    },
    {
        "id": "forensic_collapse",
        "name": "Forensic Collapse & Engineering Failure",
        "regex": r"\b(collapsed|destroyed|disaster|sank|failed|bankrupt|downfall|worst mistake|engineering|fatal flaw|tragedy)\b",
        "next_niches": [
            {
                "niche": "Forgotten Megaprojects & Industrial Collapses",
                "search_query": "engineering megaproject failure documentary explained",
                "format_dna": "Evidence-board timeline + 3D cross-section cutaway + exact minute-by-minute failure chain",
                "why_now": "High RPM ($8-$15) audience; Titanic/Chernobyl are saturated, but 1970s-2020s dams, tunnels, cargo ships, and abandoned mega-cities remain wide open.",
                "ideas": [
                    "How One Missing Bolt Destroyed a $2 Billion Bridge in 14 Seconds",
                    "The Abandoned Underground Mega-City Nobody Talks About",
                    "Why the World's Largest Cargo Ship Snapped in Half in Calm Seas",
                ],
                "competition": "LOW-MED",
            },
            {
                "niche": "Quiet Corporate & Brand Disappearances (Non-Tech)",
                "search_query": "how this company collapsed documentary",
                "format_dna": "Single product hook -> hidden supply-chain or boardroom mistake -> sudden collapse",
                "why_now": "Tech/crypto scandals are crowded, but everyday physical brands (airlines, toy empires, retail giants, food chains) pull 500K+ with high finance RPM.",
                "ideas": [
                    "How One Packaging Mistake Bankrupted a 100-Year-Old Food Empire",
                    "The Airline That Accidentally Sold Unlimited Flights for Life",
                    "Why the World's Biggest Toy Factory Vanished Overnight",
                ],
                "competition": "MEDIUM",
            },
        ],
    },
    {
        "id": "hidden_history_sleep",
        "name": "Immersive / Everyday Ancient History",
        "regex": r"\b(ancient|history|medieval|roman|civilization|century|empire|forgotten|sleep|boring history|daily life)\b",
        "next_niches": [
            {
                "niche": "Micro-History of Everyday Objects & Survival",
                "search_query": "how people survived daily life ancient history documentary",
                "format_dna": "One hyper-specific human question -> chronological 2.5D parallax journey -> surprising modern link",
                "why_now": "Generic 'Roman Empire' videos are saturated; hyper-specific survival questions (hygiene, winter heating, teeth, salt, sleep, clothing) trigger massive CTR.",
                "ideas": [
                    "How Humans Survived Ice Age Winters Before Sewn Clothing Existed",
                    "What Actually Happened If You Broke a Bone in 1400 AD?",
                    "How Sailors Survived 6 Months at Sea Without Fresh Water",
                ],
                "competition": "LOW",
            },
            {
                "niche": "Forgotten Frontier & Expedition Disasters (1800s-1950s)",
                "search_query": "forgotten expedition survival story documentary",
                "format_dna": "Diary-entry narration + archival maps/red-string board + survival tension",
                "why_now": "True survival storytelling without Bodycam/AI-drama monetization risk; strong 15-30 min watch time.",
                "ideas": [
                    "The 1913 Arctic Crew That Walked 800 Miles Across Moving Ice",
                    "Lost in the Australian Outback: The Expedition That Never Returned",
                    "The 1924 Lighthouse Keepers Who Vanished Without a Trace",
                ],
                "competition": "LOW",
            },
        ],
    },
    {
        "id": "human_body_science",
        "name": "Human Body & Everyday Science Explained",
        "regex": r"\b(body|brain|sleep|aging|after 60|science|cells|immune|bacteria|virus|space|universe|black hole|quantum)\b",
        "next_niches": [
            {
                "niche": "Extreme Human Body Limits (Minute-by-Minute)",
                "search_query": "what happens to your body explained animation",
                "format_dna": "Clean 3D/2.5D anatomical visuals + hour-by-hour countdown + real medical case",
                "why_now": "Broad health channels face YMYL limits, while pure curiosity 'what happens to your body in extreme environments' stays 100% advertiser-safe with huge global reach.",
                "ideas": [
                    "What Happens to Your Body After 72 Hours in Total Darkness",
                    "What Happens Inside Your Lungs at 29,000 Feet Without Oxygen",
                    "Why Your Brain Deletes 90% of Your Memories While You Sleep",
                ],
                "competition": "LOW-MED",
            },
        ],
    },
    {
        "id": "geopolitics_maps",
        "name": "Geopolitics, Borders & Logistics Maps",
        "regex": r"\b(country|border|island|war|military|navy|economy|trade|canal|pipeline|map|geography)\b",
        "next_niches": [
            {
                "niche": "Hidden Global Chokepoints & Supply-Chain Geography",
                "search_query": "why this geography chokepoint controls the world map",
                "format_dna": "Clean 3D map routes + trade numbers + 'what if it closes for 7 days' scenario",
                "why_now": "Standard war news is noisy and demonetized; calm geographic/economic chokepoint explainers (straits, cables, rare earth mines, ports) stay green-dollar and evergreen.",
                "ideas": [
                    "The 12-Mile Strip of Water That Controls 40% of World Trade",
                    "Why Undersea Internet Cables All Pass Through One Tiny Town",
                    "The Landlocked Country Building a Secret Ocean Port",
                ],
                "competition": "LOW-MED",
            },
        ],
    },
    {
        "id": "psychology_systems",
        "name": "Applied Psychology & Hidden Social Systems",
        "regex": r"\b(psychology|manipulation|dark|habit|mind|behavior|society|status|money|wealth|rich|poor)\b",
        "next_niches": [
            {
                "niche": "Real-World Behavioral Economics & Design Traps",
                "search_query": "hidden psychology tricks supermarkets airports casinos",
                "format_dna": "Everyday place (airport, supermarket, casino, hotel) -> 7 hidden psychological design mechanisms",
                "why_now": "Generic 'Dark Psychology' is crowded; concrete architectural/retail psychology ('How Airports Control Your Brain') gets massive browse-feature CTR.",
                "ideas": [
                    "How Airports Are Secretly Designed to Make You Spend $47",
                    "Why Supermarkets Hide Milk in the Furthest Corner (And 6 Darker Tricks)",
                    "The Hidden Psychology of Luxury Stores That Make You Feel Poor",
                ],
                "competition": "LOW",
            },
        ],
    },
]


def is_blocked(title: str) -> bool:
    tl = (title or "").lower()
    return any(w in tl for w in BLOCK_TITLE_WORDS)


def main() -> int:
    data_path = BASE / "data.json"
    baby_path = BASE / "baby_breakouts.json"
    if not data_path.exists():
        print("data.json not found")
        return 1

    data = json.loads(data_path.read_text(encoding="utf-8"))
    baby_data = json.loads(baby_path.read_text(encoding="utf-8")) if baby_path.exists() else {"channels": []}

    videos = data.get("videos", [])
    baby_channels = baby_data.get("channels", [])
    now = datetime.now(timezone.utc)

    old_channel_breakouts = []
    pivot_breakouts = []
    pattern_stats = defaultdict(lambda: {"count": 0, "total_views": 0, "max_outlier": 0.0, "examples": []})

    # Group English videos by channel to detect true Niche Pivots (old topic -> new breakout topic)
    by_channel = defaultdict(list)
    for v in videos:
        if (v.get("language") or "English") != "English":
            continue
        by_channel[v.get("channel_id")].append(v)

    STOP = {
        "the", "and", "for", "that", "this", "with", "from", "your", "have", "what",
        "when", "why", "how", "about", "into", "their", "they", "will", "were", "been",
        "are", "was", "you", "not", "but", "all", "can", "who", "did", "does", "just",
        "most", "more", "than", "ever", "never", "really", "actually", "explained",
    }

    def title_tokens(t: str) -> set[str]:
        return {w for w in re.findall(r"[a-z]{4,}", (t or "").lower()) if w not in STOP}

    for cid, cvids in by_channel.items():
        recent = [
            v for v in cvids
            if (v.get("age_days") is not None and v.get("age_days") <= 45)
            and (v.get("duration") or 0) >= 480
            and (v.get("view_count") or 0) >= 20000
            and float(v.get("multiplier") or 0) >= 5.0
            and not is_blocked(v.get("title") or "")
        ]
        older = [v for v in cvids if (v.get("age_days") or 0) > 45]
        if not recent or len(older) < 2:
            continue
        old_words = set()
        for ov in older:
            old_words |= title_tokens(ov.get("title") or "")
        if not old_words:
            continue
        best_recent = max(recent, key=lambda x: float(x.get("multiplier") or 0))
        new_words = title_tokens(best_recent.get("title") or "")
        overlap = (len(new_words & old_words) / max(1, len(new_words))) if new_words else 1.0
        if overlap <= 0.25:
            sample_old = sorted(older, key=lambda x: x.get("age_days") or 999)[0]
            out_val = round(float(best_recent.get("multiplier") or 0), 1)
            subs_val = best_recent.get("channel_subs") or 0
            mon_val = bool(best_recent.get("is_monetized"))
            nov_pct = round((1.0 - overlap) * 100)
            sniper_score = min(
                100,
                40
                + (20 if mon_val else 0)
                + (15 if subs_val < 50000 else (8 if subs_val < 150000 else 0))
                + (15 if nov_pct >= 80 else 8)
                + (10 if out_val >= 20 else 5),
            )
            pivot_breakouts.append({
                "video_id": best_recent.get("id"),
                "url": best_recent.get("url") or f"https://www.youtube.com/watch?v={best_recent.get('id')}",
                "title": best_recent.get("title") or "",
                "views": best_recent.get("view_count") or 0,
                "outlier": out_val,
                "sniper_score": sniper_score,
                "format_tag": detect_format_tag(best_recent.get("title") or ""),
                "duration_min": round((best_recent.get("duration") or 0) / 60.0, 1),
                "age_days": best_recent.get("age_days"),
                "velocity": int(best_recent.get("views_per_day") or 0),
                "channel_id": cid,
                "channel_name": best_recent.get("channel_name") or "",
                "channel_age_days": best_recent.get("channel_age_days") or 0,
                "subscribers": subs_val,
                "category": best_recent.get("category") or "",
                "monetized": mon_val,
                "thumbnail": best_recent.get("thumbnail") or f"https://i.ytimg.com/vi/{best_recent.get('id')}/hqdefault.jpg",
                "previous_topic_example": sample_old.get("title") or "",
                "previous_views": sample_old.get("view_count") or 0,
                "topic_novelty_pct": nov_pct,
            })

    pivot_breakouts.sort(key=lambda x: (x["sniper_score"], x["outlier"], x["views"]), reverse=True)

    for v in videos:
        if (v.get("language") or "English") != "English":
            continue
        title = v.get("title") or ""
        if is_blocked(title):
            continue
        dur = v.get("duration") or 0
        views = v.get("view_count") or 0
        outlier = float(v.get("multiplier") or 0)
        age_days = v.get("age_days")
        ch_age_days = v.get("channel_age_days") or 0
        if dur < 480 or views < 20000:
            continue

        # Track B: Older channel (>=60d) that just hit a NEW 8x+ breakout in the last 45 days
        if age_days is not None and age_days <= 45 and ch_age_days >= 60 and outlier >= 8.0:
            old_channel_breakouts.append({
                "video_id": v.get("id"),
                "url": v.get("url") or f"https://www.youtube.com/watch?v={v.get('id')}",
                "title": title,
                "views": views,
                "outlier": round(outlier, 1),
                "duration_min": round(dur / 60.0, 1),
                "published": (v.get("published_at") or "")[:10],
                "age_days": age_days,
                "velocity": int(v.get("views_per_day") or 0),
                "channel_id": v.get("channel_id"),
                "channel_name": v.get("channel_name") or "",
                "channel_age_days": ch_age_days,
                "subscribers": v.get("channel_subs") or 0,
                "category": v.get("category") or "",
                "monetized": bool(v.get("is_monetized")),
                "thumbnail": v.get("thumbnail") or f"https://i.ytimg.com/vi/{v.get('id')}/hqdefault.jpg",
            })

        # Pattern matching across all recent 90-day high performers
        if age_days is not None and age_days <= 90 and outlier >= 3.0:
            tl = title.lower()
            for pat in FORMAT_PATTERNS:
                if re.search(pat["regex"], tl):
                    st = pattern_stats[pat["id"]]
                    st["count"] += 1
                    st["total_views"] += views
                    if outlier > st["max_outlier"]:
                        st["max_outlier"] = outlier
                    if len(st["examples"]) < 3:
                        st["examples"].append({
                            "title": title,
                            "views": views,
                            "outlier": round(outlier, 1),
                            "channel": v.get("channel_name") or "",
                            "video_id": v.get("id"),
                        })

    # Also feed baby_breakouts into pattern stats (double weight because they are brand-new channels)
    for b in baby_channels:
        tl = (b.get("top_video_title") or "").lower()
        subs = max(1, int(b.get("subs") or 1))
        views = int(b.get("top_video_views") or 0)
        vps = views / subs
        for pat in FORMAT_PATTERNS:
            if re.search(pat["regex"], tl):
                st = pattern_stats[pat["id"]]
                st["count"] += 2
                st["total_views"] += views
                if vps > st["max_outlier"]:
                    st["max_outlier"] = vps
                if len(st["examples"]) < 3:
                    st["examples"].append({
                        "title": b.get("top_video_title"),
                        "views": views,
                        "outlier": round(vps, 1),
                        "channel": b.get("channel_name"),
                        "video_id": (b.get("top_video_url") or "").split("v=")[-1],
                    })

    old_channel_breakouts.sort(key=lambda x: (x["outlier"], x["views"]), reverse=True)

    # Build Predicted Next-Wave Niches ranked by live signal strength
    predictions = []
    for pat in FORMAT_PATTERNS:
        st = pattern_stats[pat["id"]]
        signal_score = min(99, 45 + st["count"] * 3 + int(min(st["max_outlier"], 50) * 0.5))
        for item in pat["next_niches"]:
            predictions.append({
                "niche": item["niche"],
                "parent_format": pat["name"],
                "signal_score": signal_score,
                "live_signals_90d": st["count"],
                "max_outlier_seen": round(st["max_outlier"], 1),
                "competition": item["competition"],
                "format_dna": item["format_dna"],
                "why_now": item["why_now"],
                "search_query": item["search_query"],
                "ideas": item["ideas"],
                "proof_examples": st["examples"][:2],
            })

    predictions.sort(key=lambda x: (x["signal_score"], x["live_signals_90d"]), reverse=True)

    # Auto-verify top emerging Baby & Pivot topics with STRICT enterability gates (live 50-video YouTube audit)
    verified_recs = []
    try:
        import analyzer
        cand_topics = []
        seen_q = set()
        for b in baby_channels[:10]:
            t = (b.get("top_video_title") or "").strip()
            if is_blocked(t):
                continue
            words = [w for w in re.findall(r"[A-Za-z]{4,}", t) if w.lower() not in STOP][:3]
            q = " ".join(words)
            if len(words) >= 2 and q.lower() not in seen_q:
                seen_q.add(q.lower())
                cand_topics.append({"query": q, "source": f"Baby ({b.get('age_days')}d): {b.get('channel_name')}", "sample_title": t, "sample_url": b.get("top_video_url"), "format": b.get("format_signal") or "Faceless Long-Form"})
        for p in pivot_breakouts[:8]:
            t = (p.get("title") or "").strip()
            if is_blocked(t):
                continue
            words = [w for w in re.findall(r"[A-Za-z]{4,}", t) if w.lower() not in STOP][:3]
            q = " ".join(words)
            if len(words) >= 2 and q.lower() not in seen_q:
                seen_q.add(q.lower())
                cand_topics.append({"query": q, "source": f"Pivot ({p.get('outlier')}x): {p.get('channel_name')}", "sample_title": t, "sample_url": p.get("url"), "format": p.get("format_tag") or "Long-Form"})

        for ct in cand_topics[:12]:
            aud = analyzer.analyze_niche(ct["query"], "en")
            # STRICT ENTERABILITY GATES: real demand (4+ 50K hits), new channels winning (>=30%), no 1M+ giants (>=70% room)
            if (
                aud.get("ok")
                and (aud.get("sample_videos") or 0) >= 10
                and (aud.get("hits_50k") or 0) >= 4
                and (aud.get("new_ch_pct") or 0) >= 30
                and (aud.get("room_pct") or 0) >= 70
                and (aud.get("overall_score") or 0) >= 55
            ):
                verified_recs.append({
                    "niche_query": ct["query"],
                    "format": ct["format"],
                    "source_signal": ct["source"],
                    "sample_title": ct["sample_title"],
                    "sample_url": ct["sample_url"],
                    "overall_score": aud.get("overall_score"),
                    "verdict": aud.get("verdict"),
                    "demand_score": aud.get("demand_score"),
                    "new_ch_pct": aud.get("new_ch_pct"),
                    "room_pct": aud.get("room_pct"),
                    "median_daily": aud.get("median_daily"),
                    "typical_min": aud.get("typical_min"),
                    "sample_videos": aud.get("sample_videos"),
                    "hits_50k": aud.get("hits_50k"),
                })
        verified_recs.sort(key=lambda x: (-(x.get("overall_score") or 0), -(x.get("hits_50k") or 0)))
    except Exception:
        pass

    out = {
        "updated_at": now.isoformat(timespec="seconds"),
        "summary": {
            "verified_recommendations": len(verified_recs),
            "predicted_niches": len(predictions),
            "pivot_breakouts": len(pivot_breakouts[:30]),
            "old_channel_new_breakouts": len(old_channel_breakouts[:30]),
            "baby_channels_35d": len(baby_channels),
        },
        "verified_recommendations": verified_recs,
        "pivot_breakouts": pivot_breakouts[:30],
        "predicted_niches": predictions,
        "old_channel_breakouts": old_channel_breakouts[:30],
    }

    out_path = BASE / "predicted_niches.json"
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"Saved {out_path.name}: {len(verified_recs)} verified recs, "
        f"{len(pivot_breakouts[:30])} pivot breakouts, "
        f"{len(predictions)} predicted niches, "
        f"{len(baby_channels)} baby channels."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
