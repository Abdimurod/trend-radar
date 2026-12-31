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

import argparse
import json
import math
import re
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
import reliability

BASE = Path(__file__).resolve().parent

BLOCK_TITLE_WORDS = (
    "billionaire", "waitress", "beggar", "ceo ", "bride", "husband", "wife",
    "mother-in-law", "kicked out", "bodycam", "arrested", "police chase",
    "live stream", "podcast", "reaction", "trailer", "official video",
    "full movie", "short film", "sci-fi film",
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
    if re.search(r"\b(psychology|brain|mind|habit|dark side|hidden truth)\b", tl):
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
                "required_proof_regex": r"\b(ocean|deep sea|marine|underwater|shark|whale|trench|coral|abyss|fish|cephalopod|squid|octopus|reef|hydrothermal|biome|sea creature|deep-sea)\b",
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
        "regex": r"\b(collapse|collapsed|destroyed|sank|failed|bankrupt|bankruptcy|downfall|worst mistake|engineering|fatal flaw|company|brand|airline|factory|bridge|dam|tunnel|megaproject|cargo ship)\b",
        "exclude_regex": r"\b(earthquake|yellowstone|san andreas|volcano|tsunami|hurricane|tornado|wildfire|flood|mass|ghost|haunted|paranormal|demon|curse|possession|horror|people collapsed)\b",
        "next_niches": [
            {
                "niche": "Forgotten Megaprojects & Industrial Collapses",
                "search_query": "engineering megaproject failure documentary explained",
                "required_proof_regex": r"\b(bridge|dam|tunnel|megaproject|engineering|building|tower|ship|reactor|plant|rail|factory|concrete|steel|structural|cargo|collapse|sank)\b",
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
                "required_proof_regex": r"\b(company|brand|airline|retail|chain|store|bankrupt|bankruptcy|corporation|factory|toy|food|business|merger|market|empire)\b",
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
        "exclude_regex": r"\b(portal|time travel|sci-fi|scifi|fantasy|magic|dragon|superhero|minecraft|roblox|anime|alien|aliens|ufo|fiction|fictional|creepypasta|ghost|haunted|paranormal)\b",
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
                "required_proof_regex": r"\b(expedition|arctic|antarctic|polar|lighthouse|explorer|outback|shipwreck|stranded|crew|voyage|frontier|mountaineer|sank|rescue)\b",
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


def main(argv: list[str] | None = None, *, visual_only: bool = False, base_dir: Path | None = None) -> int:
    if argv is not None:
        parser = argparse.ArgumentParser(description="Trend Radar niche predictor.")
        parser.add_argument(
            "--recompute-visual-only",
            action="store_true",
            help="Recompute Baby, Pivots, Niche Explorer & emerging.formats from format_history_local.json with 0 extra API calls.",
        )
        parsed_args = parser.parse_args(argv)
        visual_only = visual_only or bool(parsed_args.recompute_visual_only)
    base = Path(base_dir) if base_dir is not None else BASE
    data_path = base / "data.json"
    baby_path = base / "baby_breakouts.json"
    if not data_path.exists():
        print("data.json not found")
        return 1

    data = json.loads(data_path.read_text(encoding="utf-8"))
    baby_data = json.loads(baby_path.read_text(encoding="utf-8")) if baby_path.exists() else {"channels": []}

    videos = data.get("videos", [])
    baby_channels = baby_data.get("channels", [])
    now = datetime.now(timezone.utc)
    data_generated_at = data.get("generated_at")

    old_channel_breakouts = []
    pivot_breakouts = []
    pattern_stats = defaultdict(lambda: {"count": 0, "total_views": 0, "max_outlier": 0.0, "examples": []})

    import format_scan
    import niche_discovery

    # Load prior visual audit evidence from format_history_local.json (0 API calls)
    visual_history_rows: list[dict] = []
    visual_audit_by_id: dict[str, dict] = {}
    fmt_hist_path = base / "format_history_local.json"
    if fmt_hist_path.exists():
        try:
            fh = json.loads(fmt_hist_path.read_text(encoding="utf-8"))
            visual_history_rows = [
                r for r in (fh.get("history") or []) + (fh.get("rows") or [])
                if isinstance(r, dict)
            ]
            for row in visual_history_rows:
                if row.get("id") and row.get("model"):
                    visual_audit_by_id[str(row["id"])] = row
        except Exception:
            pass

    def _apply_visual_evidence_to_items(items: list[dict], vis_map: dict[str, dict]) -> None:
        if not items or not vis_map:
            return
        import faceless_filter as _ff
        for item in items:
            vid = str(item.get("video_id") or item.get("id") or "")
            vis = vis_map.get(vid)
            if not vis or not vis.get("model"):
                continue
            f_res = _ff.classify_faceless(vis)
            st = f_res["status"]
            if st in (_ff.STATUS_CONFIRMED, _ff.STATUS_REJECTED):
                item["faceless_status"] = st
                item["faceless_verified"] = (st == _ff.STATUS_CONFIRMED)
                item["faceless_unverified"] = (st != _ff.STATUS_CONFIRMED)
                item["faceless_source"] = "vision_audit"
                item["faceless_reason"] = f_res["reason"]
                item["model"] = vis.get("model")
                item["host"] = vis.get("host")

    # Load view-history snapshots (0 API calls) for real same-age Pivot comparisons
    view_history = None
    vh_path = base / "logs" / "view_history_snapshots.json"
    if vh_path.exists():
        try:
            view_history = json.loads(vh_path.read_text(encoding="utf-8"))
        except Exception:
            view_history = None

    def _compute_discovery_blocks(
        hist_rows: list[dict],
        vis_map: dict[str, dict],
    ) -> tuple[list[dict], list[dict], dict[str, Any]]:
        """Compute canonical format_map (via same_concrete_format), Baby, Pivots, and Niche Explorer (0 API)."""
        canon_map, canon_labels, existing_format_keys = format_scan.build_canonical_format_index(hist_rows)
        format_map: dict[str, Any] = {
            vid: {"key": fk, "label": canon_labels.get(vid, fk)}
            for vid, fk in canon_map.items()
        }

        # 1. Unified 22-language Baby/Early (0-30d, 0-14d prioritized, 8+m, 1-4v kept)
        babies_22 = niche_discovery.detect_baby_early(
            videos,
            baby_breakouts=baby_channels,
            format_map=format_map,
            channels=data.get("channels") or [],
        )
        _apply_visual_evidence_to_items(babies_22, vis_map)

        # 2. Strict 14-day Channel Pivots across all 22 languages
        raw_piv = niche_discovery.detect_channel_pivots(
            videos,
            format_map=format_map,
            view_history=view_history,
        )
        _apply_visual_evidence_to_items(raw_piv, vis_map)
        piv_out = []
        for p in raw_piv:
            if is_blocked(p.get("title") or ""):
                continue
            out_val = round(float(p.get("pivot_multiplier") or 0), 1)
            subs_val = int(p.get("subs") or 0)
            nov_pct = int(p.get("topic_novelty_pct") or 0)
            sniper_score = min(
                100,
                40
                + (15 if subs_val < 50000 else (8 if subs_val < 150000 else 0))
                + (15 if nov_pct >= 80 else 8)
                + (15 if p.get("format_shifted") else 0)
                + (10 if out_val >= 10 else 5),
            )
            fmt_short = str(p.get("format_label") or "Pivot").strip()
            if len(fmt_short) > 36:
                fmt_short = fmt_short[:35].rstrip() + "…"
            vid_id = p["video_id"]
            raw_mon = p.get("monetized")
            piv_out.append({
                "video_id": vid_id,
                "url": p["url"],
                "thumbnail": p.get("thumbnail") or f"https://i.ytimg.com/vi/{vid_id}/hqdefault.jpg",
                "title": p["title"],
                "views": p["view_count"],
                "outlier": out_val,
                "sniper_score": sniper_score,
                "format_tag": fmt_short,
                "format_key": p["format_key"],
                "format_source": p["format_source"],
                "duration_min": p["duration_min"],
                "age_days": p["age_days"],
                "velocity": int(p["views_7d_velocity"]),
                "views_per_sub": p["views_per_sub"],
                "language": p["language"],
                "channel_id": p["channel_id"],
                "channel_name": p["channel_name"],
                "channel_age_days": p["channel_age_days"],
                "subscribers": subs_val,
                "category": p["category"],
                "monetized": raw_mon if isinstance(raw_mon, bool) else None,
                "previous_topic_example": p["previous_topic_example"],
                "previous_views": p["previous_views"],
                "older_median_views": p["older_median_views"],
                "older_vpd_median": p["older_vpd_median"],
                "comparison_basis": p["comparison_basis"],
                "same_age_verified": p["same_age_verified"],
                "topic_novelty_pct": nov_pct,
                "pivot_type": p["pivot_type"],
                "faceless_status": p["faceless_status"],
                "faceless_note": p["faceless_note"],
            })
        piv_out.sort(key=lambda x: (x["sniper_score"], x["outlier"], x["views"]), reverse=True)

        # 3. Unified Niche Explorer (merges ONLY #1 Baby/Early + #2 Channel Pivots)
        ne_out = niche_discovery.build_niche_explorer(
            babies_22,
            raw_piv,
            existing_format_keys=existing_format_keys,
        )
        return babies_22, piv_out, ne_out

    baby_early_22lang, pivot_breakouts, niche_explorer = _compute_discovery_blocks(
        visual_history_rows,
        visual_audit_by_id,
    )

    if visual_only:
        out_path = base / "predicted_niches.json"
        existing_out: dict[str, Any] = {}
        if out_path.exists():
            try:
                parsed_out = json.loads(out_path.read_text(encoding="utf-8"))
                if isinstance(parsed_out, dict):
                    existing_out = parsed_out
            except Exception:
                existing_out = {}
        merged_out = dict(existing_out) if existing_out else {
            "verified_recommendations": [],
            "predicted_niches": [],
            "old_channel_breakouts": [],
        }
        merged_out["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        if data_generated_at:
            merged_out["data_generated_at"] = data_generated_at
        merged_out["algorithm_version"] = reliability.ALGORITHM_VERSION
        merged_out["baby_early_22lang"] = baby_early_22lang
        merged_out["pivot_breakouts"] = pivot_breakouts
        merged_out["niche_explorer"] = niche_explorer
        summary = dict(merged_out.get("summary") or {})
        summary.setdefault("verified_recommendations", len(merged_out.get("verified_recommendations") or []))
        summary.setdefault("predicted_niches", len(merged_out.get("predicted_niches") or []))
        summary.setdefault("old_channel_new_breakouts", len(merged_out.get("old_channel_breakouts") or []))
        summary["baby_channels_35d"] = len(baby_channels)
        summary["pivot_breakouts"] = len(pivot_breakouts)
        summary["baby_early_22lang_30d"] = len(baby_early_22lang)
        summary["niche_explorer_total"] = niche_explorer["total_microniches"]
        summary["niche_explorer_strong"] = niche_explorer["strong_signal_count"]
        summary["niche_explorer_early"] = niche_explorer["early_candidate_count"]
        merged_out["summary"] = summary
        if fmt_hist_path.exists():
            try:
                fh_now = json.loads(fmt_hist_path.read_text(encoding="utf-8"))
                if isinstance(fh_now, dict):
                    cls_rows, cls_refs = format_scan.classify_rows(
                        fh_now.get("rows") or [],
                        fh_now.get("history") or [],
                    )
                    em = dict(merged_out.get("emerging") or {})
                    em["formats"] = dict(
                        date=fh_now.get("date") or format_scan.utc_today().isoformat(),
                        rows=cls_rows,
                        references=cls_refs,
                        attempts_used=fh_now.get("attempts_used", 0),
                        attempts_limit=fh_now.get("attempts_limit", format_scan.MAX_DAILY_ATTEMPTS),
                        queue_remaining=len(fh_now.get("queue") or []),
                        stopped_reason=fh_now.get("stopped_reason"),
                    )
                    merged_out["emerging"] = em
            except Exception:
                pass
        reliability.atomic_write_json(out_path, merged_out)
        print(
            f"[visual_only] Recomputed {out_path.name} (0 extra API): "
            f"{len(baby_early_22lang)} baby_early_22lang, "
            f"{len(pivot_breakouts)} pivot_breakouts, "
            f"{niche_explorer['total_microniches']} niche_explorer."
        )
        return 0

    STOP = {
        "the", "and", "for", "that", "this", "with", "from", "your", "have", "what",
        "when", "why", "how", "about", "into", "their", "they", "will", "were", "been",
        "are", "was", "you", "not", "but", "all", "can", "who", "did", "does", "just",
        "most", "more", "than", "ever", "never", "really", "actually", "explained",
    }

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
                if re.search(pat["regex"], tl) and not (pat.get("exclude_regex") and re.search(pat["exclude_regex"], tl)):
                    st = pattern_stats[pat["id"]]
                    st["count"] += 1
                    st["total_views"] += views
                    if outlier > st["max_outlier"]:
                        st["max_outlier"] = outlier
                    vid = v.get("id")
                    if vid and all(ex.get("video_id") != vid for ex in st["examples"]):
                        st["examples"].append({
                            "title": title,
                            "views": views,
                            "outlier": round(outlier, 1),
                            "channel": v.get("channel_name") or "",
                            "video_id": vid,
                        })

    # Also feed baby_breakouts into pattern stats (double weight because they are brand-new channels)
    for b in baby_channels:
        tl = (b.get("top_video_title") or "").lower()
        subs = max(1, int(b.get("subs") or 1))
        views = int(b.get("top_video_views") or 0)
        vps = views / subs
        for pat in FORMAT_PATTERNS:
            if re.search(pat["regex"], tl) and not (pat.get("exclude_regex") and re.search(pat["exclude_regex"], tl)):
                st = pattern_stats[pat["id"]]
                st["count"] += 2
                st["total_views"] += views
                if vps > st["max_outlier"]:
                    st["max_outlier"] = vps
                vid = (b.get("top_video_url") or "").split("v=")[-1]
                if vid and all(ex.get("video_id") != vid for ex in st["examples"]):
                    st["examples"].append({
                        "title": b.get("top_video_title"),
                        "views": views,
                        "outlier": round(vps, 1),
                        "channel": b.get("channel_name"),
                        "video_id": vid,
                    })

    old_channel_breakouts.sort(key=lambda x: (x["outlier"], x["views"]), reverse=True)

    # Build Predicted Next-Wave Niches ranked by live signal strength (differentiated per sub-niche)
    comp_bonus = {"VERY LOW": 12, "LOW": 8, "LOW-MED": 4, "MEDIUM": 0}
    recent_en_titles = [
        (v.get("title") or "").lower()
        for v in videos
        if (v.get("language") or "English") == "English"
        and (v.get("age_days") is not None and v.get("age_days") <= 90)
        and (v.get("duration") or 0) >= 480
    ] + [(b.get("top_video_title") or "").lower() for b in baby_channels]

    predictions = []
    used_proof_ids: set[str] = set()
    generic_proof_words = STOP | {"documentary", "explained", "story", "stories", "people", "life", "world", "daily", "forgotten", "history"}
    for pat in FORMAT_PATTERNS:
        st = pattern_stats[pat["id"]]
        vol_pts = min(24, int(round(math.log1p(st["count"]) * 6.2)))
        out_pts = min(16, int(round(math.log1p(st["max_outlier"]) * 3.8)))
        for item in pat["next_niches"]:
            q_terms = [w for w in re.findall(r"[a-z]{4,}", item["search_query"].lower()) if w not in STOP]
            match_terms = set(
                w for w in re.findall(r"[a-z]{4,}", (item["niche"] + " " + item["search_query"]).lower())
                if w not in generic_proof_words
            )
            sub_hits = sum(
                1 for tl in recent_en_titles
                if sum(1 for w in q_terms if w in tl) >= 2
            )
            sub_pts = min(12, int(round(math.log1p(sub_hits) * 3.5)))
            c_pts = comp_bonus.get(item.get("competition", "MEDIUM"), 0)
            signal_score = max(42, min(96, 34 + vol_pts + out_pts + sub_pts + c_pts))
            req_proof = item.get("required_proof_regex")
            scored_proofs = []
            min_hits = 2 if len(match_terms) >= 3 else 1
            for ex in st["examples"]:
                vid = ex.get("video_id") or ""
                if not vid or vid in used_proof_ids:
                    continue
                ex_tl = (ex.get("title") or "").lower()
                if re.search(r"\b(portal|time travel|sci-fi|scifi|fantasy|magic|dragon|superhero|minecraft|roblox|anime|alien|aliens|ufo|fiction|fictional|creepypasta)\b", ex_tl):
                    continue
                if req_proof and not re.search(req_proof, ex_tl):
                    continue
                hits = sum(1 for w in match_terms if re.search(rf"\b{re.escape(w)}", ex_tl))
                if hits >= min_hits:
                    scored_proofs.append((hits, float(ex.get("outlier") or 0), int(ex.get("views") or 0), ex))
            scored_proofs.sort(key=lambda t: (t[0], t[1], t[2]), reverse=True)
            chosen_proofs = [t[3] for t in scored_proofs[:2]]
            for ex in chosen_proofs:
                used_proof_ids.add(ex["video_id"])
            if len(chosen_proofs) == 0:
                evidence_status = "unverified"
                signal_score = min(signal_score, 49)
            elif len(chosen_proofs) == 1:
                evidence_status = "partial"
                signal_score = min(signal_score, 68)
            else:
                evidence_status = "supported"
            predictions.append({
                "niche": item["niche"],
                "parent_format": pat["name"],
                "signal_score": signal_score,
                "evidence_status": evidence_status,
                "live_signals_90d": st["count"],
                "sub_niche_matches": sub_hits,
                "max_outlier_seen": round(st["max_outlier"], 1),
                "competition": item["competition"],
                "format_dna": item["format_dna"],
                "why_now": item["why_now"],
                "search_query": item["search_query"],
                "ideas": item["ideas"],
                "proof_examples": chosen_proofs,
            })

    predictions.sort(key=lambda x: (x["signal_score"], x["live_signals_90d"], x["sub_niche_matches"]), reverse=True)

    # Smart batch niche-query extractor (Gemini 2.5 Flash Lite with clean rule fallback)
    def extract_clean_niche_queries(raw_items: list[dict]) -> list[dict]:
        if not raw_items:
            return []
        ai_map: dict[int, str] = {}
        try:
            import discover
            gkey = discover.load_gemini_key()
            if gkey:
                payload = [{"i": idx, "title": it["sample_title"], "format": it["format"]} for idx, it in enumerate(raw_items)]
                prompt = (
                    "Convert each YouTube video title into a clean, searchable 2 to 4 word English YouTube FACELESS NICHE query "
                    "across ANY faceless genre (e.g. 'minecraft 100 days civilization', 'roblox horror lore explained', 'sports comeback breakdown', "
                    "'3d animation how it works', 'engineering disaster explained', 'ancient history documentary', 'iceberg mystery explained', "
                    "'corporate downfall explained', 'car engineering breakdown', 'gaming lore documentary'). "
                    "NEVER copy random fragments from a single title. "
                    "Return empty string '' ONLY if it is a clickbait soap-opera drama, vlog, podcast, or non-repeatable one-off clip. "
                    "Return JSON object: {\"items\": [{\"i\": 0, \"query\": \"...\"}]}.\nInput: " + json.dumps(payload)
                )
                body = json.dumps({
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {"responseMimeType": "application/json", "temperature": 0.1},
                }).encode("utf-8")
                for model in ("gemini-flash-lite-latest", "gemini-3.5-flash-lite"):
                    try:
                        req = urllib.request.Request(
                            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                            data=body,
                            headers={"Content-Type": "application/json", "x-goog-api-key": gkey},
                        )
                        with urllib.request.urlopen(req, timeout=30) as resp:
                            ans = json.loads(resp.read().decode("utf-8"))
                        txt = ans["candidates"][0]["content"]["parts"][-1]["text"]
                        parsed = json.loads(txt)
                        for row in parsed.get("items", []):
                            idx = int(row.get("i", -1))
                            q = re.sub(r"[^a-zA-Z0-9\s\-]", " ", str(row.get("query") or "")).strip()
                            q = " ".join(q.split()[:4]).lower()
                            if 0 <= idx < len(raw_items) and 2 <= len(q.split()) <= 4 and not is_blocked(q):
                                ai_map[idx] = q
                        if ai_map:
                            break
                    except Exception:
                        continue
        except Exception:
            pass

        # Deterministic fallback map from format tags (never 3-word title garbage)
        fmt_fallback = {
            "Code / 3D Sim": "3d simulation explained",
            "Levels / Data Viz": "levels explained animation",
            "AI Cinematic": "ancient daily life documentary",
            "Map / Explainer": "geopolitics map documentary",
            "Forensic / Collapse": "engineering disaster documentary",
            "What-If / Simulation": "what if science simulation",
            "Collapse / Failure": "company collapse documentary",
            "Deep Story / History": "forgotten history documentary",
            "Psychology / Explainer": "human psychology explained",
        }
        cleaned = []
        seen_q = set()
        for idx, it in enumerate(raw_items):
            q = ai_map.get(idx)
            if q is None and not ai_map:
                q = fmt_fallback.get(it.get("format", ""), "")
            if not q or q in seen_q:
                continue
            seen_q.add(q)
            row = dict(it)
            row["query"] = q
            cleaned.append(row)
        return cleaned

    # Auto-verify top emerging Baby & Pivot topics with STRICT enterability gates (live 50-video YouTube audit)
    verified_recs = []
    try:
        import analyzer
        raw_candidates = []
        for b in baby_channels[:10]:
            t = (b.get("top_video_title") or "").strip()
            if is_blocked(t):
                continue
            raw_candidates.append({
                "source": f"Baby ({b.get('age_days')}d): {b.get('channel_name')}",
                "sample_title": t,
                "sample_url": b.get("top_video_url"),
                "format": b.get("format_signal") or "Faceless Long-Form",
            })
        for p in pivot_breakouts[:8]:
            t = (p.get("title") or "").strip()
            if is_blocked(t):
                continue
            raw_candidates.append({
                "source": f"Pivot ({p.get('outlier')}x): {p.get('channel_name')}",
                "sample_title": t,
                "sample_url": p.get("url"),
                "format": p.get("format_tag") or "Long-Form",
            })

        cand_topics = extract_clean_niche_queries(raw_candidates)
        seen_q = {c["query"].lower() for c in cand_topics}
        # Supplement with proven next-wave search queries so we always audit real faceless niches
        for pred in predictions:
            pq = " ".join(pred["search_query"].lower().split()[:4])
            if pq not in seen_q and len(cand_topics) < 12:
                seen_q.add(pq)
                cand_topics.append({
                    "query": pq,
                    "source": f"Next-Wave: {pred['parent_format']}",
                    "sample_title": pred["niche"],
                    "sample_url": "",
                    "format": pred["parent_format"],
                })

        for ct in cand_topics[:12]:
            aud = analyzer.analyze_niche(ct["query"], "en")
            # STRICT ENTERABILITY GATES: confirmed visual+topic sample (>=6 of 8), real demand (4+ 50K hits), new channels (>=30%), no 1M+ giants (>=70% room)
            if (
                aud.get("ok")
                and aud.get("analysis_status") == "CONFIRMED"
                and (aud.get("sample_videos") or 0) >= 6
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
        **({"data_generated_at": data_generated_at} if data_generated_at else {}),
        "algorithm_version": reliability.ALGORITHM_VERSION,
        "summary": {
            "verified_recommendations": len(verified_recs),
            "predicted_niches": len(predictions),
            "pivot_breakouts": len(pivot_breakouts),
            "old_channel_new_breakouts": len(old_channel_breakouts[:30]),
            "baby_channels_35d": len(baby_channels),
            "baby_early_22lang_30d": len(baby_early_22lang),
            "niche_explorer_total": niche_explorer["total_microniches"],
            "niche_explorer_strong": niche_explorer["strong_signal_count"],
            "niche_explorer_early": niche_explorer["early_candidate_count"],
        },
        "verified_recommendations": verified_recs,
        "baby_early_22lang": baby_early_22lang,
        "pivot_breakouts": pivot_breakouts,
        "niche_explorer": niche_explorer,
        "predicted_niches": predictions,
        "old_channel_breakouts": old_channel_breakouts[:30],
    }

    out_path = base / "predicted_niches.json"
    prior = {}
    try:
        import emerging
        archive = base / "wave_history_local.json"
        with reliability.file_lock("emerging_daily", timeout_sec=20) as acquired:
            if not acquired:
                print("Another forecast run is active")
                return 0
            if out_path.exists():
                prior = json.loads(out_path.read_text("utf-8")).get("emerging", {})
            if archive.exists():
                local = json.loads(archive.read_text("utf-8"))
                if local.get("date", "") > prior.get("date", ""):
                    prior = local
            out["emerging"] = emerging.update(data, prior)
            wave = out["emerging"]
            lab = prior.get("concepts", {})
            if archive.exists() and local.get("concepts", {}).get("attempt", "") > lab.get("attempt", ""):
                lab = local["concepts"]
            retry_at = lab.get("retry_after", "")
            recovery_due = (lab.get("attempt") == wave.get("date") and lab.get("status") == "unavailable"
                            and "HTTP 503" in str(lab.get("error", "")) and not lab.get("recovery_used")
                            and bool(retry_at) and datetime.now(timezone.utc).isoformat() >= retry_at)
            if (lab.get("attempt", "") != wave.get("date") or recovery_due) and wave.get("date") == str(emerging.day(data["generated_at"])):
                try:
                    import invention
                    lab = invention.generate(data)
                    lab["attempt"] = wave["date"]
                except Exception as err:
                    print("Concept scan unavailable", type(err).__name__, str(err)[:120])
                    lab = {
                        "attempt": wave.get("date"),
                        "date": lab.get("date", ""),
                        "stale": True,
                        "status": "unavailable",
                        "error": f"{type(err).__name__}: {str(err)[:120]}",
                        "ideas": [],
                        "previous_ideas_count": len(lab.get("ideas") or []),
                        "recovery_used": bool(recovery_due),
                        "retry_after": (datetime.now(timezone.utc) + timedelta(hours=4)).isoformat(),
                    }
            wave["concepts"] = lab
            try:
                import trends_budget, analyzer
                wave["trends"] = prior.get("trends", {})
                if archive.exists() and local.get("trends", {}).get("date", "") > wave["trends"].get("date", ""):
                    wave["trends"] = local["trends"]
                wave["trends"] = trends_budget.explore(wave, analyzer._load_serpapi_key())
            except Exception as err:
                print("Trend scan unavailable", type(err).__name__)
            try:
                scan = format_scan.scan(data, base, baby_candidates=baby_early_22lang)
                if scan:
                    fresh_visual_rows = [
                        r for r in (scan.get("history") or []) + (scan.get("rows") or [])
                        if isinstance(r, dict)
                    ]
                    for row in fresh_visual_rows:
                        if row.get("id") and row.get("model"):
                            visual_audit_by_id[str(row["id"])] = row
                    # Recompute format_map, Baby, Pivots, Niche Explorer & summary counts IN THIS SAME SCAN (0 extra API)
                    baby_early_22lang, pivot_breakouts, niche_explorer = _compute_discovery_blocks(
                        visual_history_rows + fresh_visual_rows,
                        visual_audit_by_id,
                    )
                    out["baby_early_22lang"] = baby_early_22lang
                    out["pivot_breakouts"] = pivot_breakouts
                    out["niche_explorer"] = niche_explorer
                    out["summary"]["pivot_breakouts"] = len(pivot_breakouts)
                    out["summary"]["baby_early_22lang_30d"] = len(baby_early_22lang)
                    out["summary"]["niche_explorer_total"] = niche_explorer["total_microniches"]
                    out["summary"]["niche_explorer_strong"] = niche_explorer["strong_signal_count"]
                    out["summary"]["niche_explorer_early"] = niche_explorer["early_candidate_count"]
                    wave["formats"] = dict(
                        date=scan["date"],
                        rows=scan["rows"],
                        references=scan.get("references") or [x for x in scan.get("history", []) if x["id"] in {r.get("reference") for r in scan["rows"]}],
                        attempts_used=scan.get("attempts_used", 0),
                        attempts_limit=scan.get("attempts_limit", format_scan.MAX_DAILY_ATTEMPTS),
                        queue_remaining=len(scan.get("queue") or []),
                        stopped_reason=scan.get("stopped_reason"),
                    )
                elif prior.get("formats"):
                    wave["formats"] = prior["formats"]
            except Exception as err:
                print("Format scan unavailable", type(err).__name__)
                if prior.get("formats"):
                    wave["formats"] = prior["formats"]
            reliability.atomic_write_json(archive, wave)
    except Exception as error:
        print("Next-Wave unavailable", type(error).__name__)
        out.setdefault("emerging", prior)
    reliability.atomic_write_json(out_path, out)
    print(
        f"Saved {out_path.name}: {len(verified_recs)} verified recs, "
        f"{len(pivot_breakouts)} pivot breakouts, "
        f"{len(predictions)} predicted niches, "
        f"{len(baby_early_22lang)} baby_early_22lang."
    )
    return 0


if __name__ == "__main__":
    import sys
    raise SystemExit(main(sys.argv[1:]))
