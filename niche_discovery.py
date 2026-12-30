"""Unified 22-language Baby/Early, Channel Pivots (14d), and Niche Explorer engine.

Zero external API calls. Never deletes old database entries.
Enforces:
  1. Baby/Early: 0-30d channels across all 22 languages (0-14d prioritized), 8+m videos,
     7-day view velocity & views/sub ranking, 1-4 video channels NEVER auto-rejected.
  2. Channel Pivots: strictly <=14d videos compared against older (>14d) videos on the same
     channel (all 22 languages). Detects sharp breakout on a NEW topic or NEW visual format;
     never recycles old outliers or flags same-niche videos as fake pivots.
  3. Niche Explorer: merges items ONLY from (1) and (2), groups by canonical (topic, real
     visual format), outputs ONE primary video per micro-niche, tags STRONG_SIGNAL (>=2
     independent channels) vs EARLY (1 channel), never labels an existing format as "new",
     and explicitly marks unverified faceless items as UNVERIFIED.
  4. Round-robin 22-language query rotation: distributes existing scan budget fairly across
     all 22 languages with ZERO extra API calls.
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any

import faceless_filter

BABY_MAX_AGE_DAYS = 30
BABY_PRIORITY_AGE_DAYS = 14
BABY_MAX_VIDEO_AGE_DAYS = 7
PIVOT_MAX_AGE_DAYS = 14
MIN_LONG_DURATION_SEC = 480
MIN_PIVOT_OLDER_VIDEOS = 2
MIN_PIVOT_OUTLIER = 3.0
STRONG_SIGNAL_MIN_VIEWS = 10000
STRONG_SIGNAL_MIN_VPD = 1000.0
STRONG_SIGNAL_MIN_VPS = 2.0

# Legacy / saturated formats delegated to single source of truth: faceless_filter.py

# 22 Trend Radar languages (order matches query_bank.json)
SUPPORTED_22_LANGS = (
    "bg", "cs", "da", "de", "en", "es", "fi", "fr", "he", "hr", "hu",
    "it", "ja", "ko", "nl", "no", "pl", "pt", "ro", "ru", "sk", "sv",
)

# Multilingual stop words (Latin, Cyrillic, Romanized common terms)
_STOP_WORDS = {
    # English
    "the", "and", "for", "that", "this", "with", "from", "your", "have", "what",
    "when", "why", "how", "about", "into", "their", "they", "will", "were", "been",
    "are", "was", "you", "not", "but", "all", "can", "who", "did", "does", "just",
    "most", "more", "than", "ever", "never", "really", "actually", "explained",
    "story", "stories", "video", "part", "full", "episode", "things", "nobody",
    "talks", "know", "watch", "before", "after", "only", "real", "true", "life",
    "world", "time", "year", "years", "days", "day", "made", "make", "like", "very",
    "here", "there", "where", "which", "over", "under", "inside", "outside",
    # Spanish / Portuguese / French / Italian / German
    "para", "como", "esta", "este", "pero", "sobre", "entre", "desde", "hasta",
    "todo", "todos", "toda", "todas", "por", "porque", "quien", "cuando", "donde",
    "les", "des", "une", "dans", "pour", "avec", "sur", "plus", "vous", "nous",
    "qui", "que", "est", "sont", "cette", "comment", "pourquoi", "tout", "mais",
    "der", "die", "das", "und", "ein", "eine", "mit", "von", "ist", "sind", "wie",
    "warum", "was", "über", "nach", "auch", "nicht", "noch", "nur", "sehr",
    "della", "delle", "degli", "nella", "come", "perche", "tutto", "sono", "questa",
    # Russian / Slavic
    "как", "что", "это", "для", "или", "при", "после", "про", "почему", "кто",
    "когда", "где", "все", "всё", "только", "даже", "если", "через", "очень",
}

# Semantic niche families for fake-pivot rejection & micro-niche clustering
_NICHE_FAMILIES: dict[str, re.Pattern[str]] = {
    "collapse_disaster": re.compile(
        r"\b(collapse|collapsed|collapses|bankrupt|bankruptcy|downfall|disaster|sank|crash|crashed|destroyed|ruined|failed|derail|bridge collapse|dam collapse|sinkhole|explosion|colapso|desastre|effondrement|katastrophe|катастроф|крушени|обруш|крах)\b",
        re.I,
    ),
    "ancient_tribal_history": re.compile(
        r"\b(ancient|medieval|roman|rome|empire|dynasty|century|history|tribe|tribal|comanche|pawnee|apache|sioux|viking|pharaoh|aztec|maya|inca|samurai|knight|feudal|historia|antiguo|medieval|histoire|geschichte|история|древн)\b",
        re.I,
    ),
    "wildlife_savanna": re.compile(
        r"\b(lion|lions|cheetah|cheetahs|leopard|tiger|tigers|wolf|wolves|hyena|zebra|gazelle|savanna|serengeti|safari|wild dogs|ostrich|predator|wildlife)\b",
        re.I,
    ),
    "marine_ocean_life": re.compile(
        r"\b(shark|sharks|whale|whales|dolphin|octopus|squid|deep sea|ocean|marine|reef|trench|abyss|fish|underwater|sea creature|akula|tiburón|requin|hai|акул)\b",
        re.I,
    ),
    "survival_expedition": re.compile(
        r"\b(survival|survived|survive|expedition|stranded|arctic|antarctic|polar|lost at sea|shipwreck|wilderness|outback|alone|sobreviv|survie|überleb|выжив|экспедиц)\b",
        re.I,
    ),
    "crime_investigation": re.compile(
        r"\b(murder|killer|crime|mystery|vanished|disappeared|missing|investigation|detective|heist|scam|fraud|prison|cartel|mafia|bodycam|crimen|misterio|enquete|verbrechen|преступлен|расследован|тайн|исчез)\b",
        re.I,
    ),
    "engineering_megaproject": re.compile(
        r"\b(engineering|megaproject|dam|bridge|tunnel|skyscraper|submarine|reactor|factory|railway|aircraft|rocket|engine|cutaway|ingenier|ingénier|technik|инженер|мегапроект|строительств)\b",
        re.I,
    ),
    "finance_economics": re.compile(
        r"\b(economy|economics|money|finance|debt|inflation|recession|market|billion|million|company|brand|retail|corporate|bank|wall street|econom|finanz|экономик|финанс|кризис|деньг)\b",
        re.I,
    ),
    "science_space_nature": re.compile(
        r"\b(space|planet|star|black hole|galaxy|universe|quantum|physics|ocean|deep sea|animal|species|evolution|brain|body|immune|virus|espacio|océano|wissenschaft|космос|океан|наук|эволюц)\b",
        re.I,
    ),
    "gaming_lore": re.compile(
        r"\b(minecraft|roblox|fortnite|gta|elden ring|hollow knight|fnaf|scp|100 days|speedrun|lore|boss|mod|gameplay|npc)\b",
        re.I,
    ),
    "psychology_behavior": re.compile(
        r"\b(psychology|behavior|habit|mind|manipulation|cognitive|trauma|bias|addiction|dopamine|psicolog|psycholog|психолог)\b",
        re.I,
    ),
    "geopolitics_maps": re.compile(
        r"\b(border|country|countries|map|geopolitics|war|military|navy|missile|strait|canal|island|invasion|geopolít|géopolit|геополит|войн|границ)\b",
        re.I,
    ),
}

# Visual/narrative format signature fallback ONLY when real format_history is absent.
# Kept strictly separate from verified_format_key so Niche Explorer always knows whether
# a format is visually verified or title-inferred.
_FORMAT_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("3d_cutaway_sim", "3D / Cutaway Simulation", re.compile(r"\b(3d|cutaway|simulation|rebuilt in 3d|blender|animation|animated|inside the|cross-section|cross section)\b", re.I)),
    ("iceberg_tiered", "Iceberg / Ranked / Levels", re.compile(r"\b(iceberg|every level|levels of|ranked|tier list|tiers|spectrum|all \d+|every type|explained in \d+)\b", re.I)),
    ("whatif_timejump", "What-If / Time-Jump", re.compile(r"\b(what if|what happens (if|when|to)|million years|1,?000 years|100 years|evolution of|disappeared)\b", re.I)),
    ("rise_and_fall", "Rise & Fall / Collapse Case", re.compile(r"\b(rise and fall|downfall|how .* collapsed|how .* failed|who killed|what happened to|why .* went bankrupt)\b", re.I)),
    ("100_days_challenge", "100 Days / Narrative Challenge", re.compile(r"\b(i survived \d+ days|100 days|survived .* days|30 days in|24 hours in)\b", re.I)),
    ("map_geopolitics", "Map / Geopolitical Explainer", re.compile(r"\b(map|border|strait|canal|geography|why .* doesn't|why no one lives)\b", re.I)),
    ("deep_lore_mystery", "Deep Lore / Mystery File", re.compile(r"\b(lore|explained|full story|dark truth|secret|unsolved|forgotten|hidden|mystery|ending explained|easter eggs)\b", re.I)),
)


def _num(val: Any, default: float = 0.0) -> float:
    try:
        v = float(val)
        return v if math.isfinite(v) else default
    except (TypeError, ValueError):
        return default


def _int(val: Any, default: int = 0) -> int:
    try:
        return int(round(float(val)))
    except (TypeError, ValueError):
        return default


def _tokenize_multilingual(text: str) -> set[str]:
    """Extract meaningful tokens across Latin, Cyrillic, and CJK scripts."""
    tl = (text or "").lower()
    # Words >= 3 chars in Unicode letters/digits (Latin + accented + Cyrillic + Hebrew + etc.)
    words = set(re.findall(r"[^\W\d_]{3,}", tl, flags=re.UNICODE))
    # Also add 2-char CJK bigrams for Japanese/Korean/Chinese titles
    cjk_chunks = re.findall(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]{2,}", tl)
    for chunk in cjk_chunks:
        for i in range(0, min(len(chunk) - 1, 16)):
            words.add(chunk[i : i + 2])
    return {w for w in words if w not in _STOP_WORDS}


def _detect_niche_families(text: str) -> set[str]:
    tl = text or ""
    return {fam for fam, rx in _NICHE_FAMILIES.items() if rx.search(tl)}


def _normalize_format_key(raw: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", (raw or "").strip().lower()).strip("_")
    return s[:64]


def _extract_visual_format(
    video: dict[str, Any],
    format_map: dict[str, str] | None = None,
) -> tuple[str, str, str]:
    """Return (format_key, format_label, format_source).

    format_source is 'verified_visual' when backed by format_history/format_scan,
    or 'title_inferred' when derived from title patterns.
    """
    vid = str(video.get("id") or video.get("video_id") or "")
    if format_map and vid and format_map.get(vid):
        entry = format_map[vid]
        if isinstance(entry, dict):
            raw_key = str(entry.get("key") or entry.get("format_key") or "").strip()
            raw_label = str(entry.get("label") or entry.get("format_label") or raw_key).strip()
            fk = _normalize_format_key(raw_key)
            if fk:
                return fk, raw_label or fk, "verified_visual"
        else:
            raw = str(entry).strip()
            fk = _normalize_format_key(raw)
            if fk:
                return fk, raw, "verified_visual"
    v_verified_id = str(video.get("verified_format_id") or "").strip()
    if v_verified_id:
        fk = _normalize_format_key(v_verified_id)
        if fk:
            return fk, str(video.get("format_label") or v_verified_id).strip(), "verified_visual"

    v_fk = str(video.get("format_key") or "").strip()
    v_src = str(video.get("format_source") or "").strip().lower()
    if v_fk:
        fk = _normalize_format_key(v_fk)
        if fk:
            # NEVER promote title_inferred (or unverified format_key) to verified_visual!
            if v_src == "verified_visual":
                return fk, str(video.get("format_label") or v_fk).strip(), "verified_visual"
            return fk, str(video.get("format_label") or v_fk).strip(), "title_inferred"

    title = str(video.get("title") or video.get("top_video_title") or "")
    for fk, label, rx in _FORMAT_PATTERNS:
        if rx.search(title):
            return fk, label, "title_inferred"
    return "unclassified_longform", "Unclassified Long-Form", "title_inferred"


def _honest_faceless_info(item: dict[str, Any]) -> dict[str, Any]:
    """Return strict faceless status without fabricating CONFIRMED from text-only guesses."""
    # If item explicitly comes from verified vision audit, trust it via faceless_filter.
    probe = dict(item)
    # A text-only flag like baby_hunter's old LLM guess (`faceless_source != 'vision_audit'`)
    # must NOT count as visually verified unless faceless_status == 'CONFIRMED' with vision source.
    if probe.get("faceless_source") == "text_llm_only" and probe.get("faceless_status") != faceless_filter.STATUS_REJECTED:
        probe.pop("faceless_verified", None)
        probe.pop("faceless_ok", None)
        probe["faceless_status"] = faceless_filter.STATUS_UNVERIFIED
    res = faceless_filter.classify_faceless(probe)
    status = res["status"]
    return {
        "faceless_status": status,
        "faceless_verified": (
            True
            if status == faceless_filter.STATUS_CONFIRMED
            else (False if status == faceless_filter.STATUS_REJECTED else None)
        ),
        "faceless_reason": res["reason"],
        "faceless_note": (
            "Visually confirmed faceless"
            if status == faceless_filter.STATUS_CONFIRMED
            else ("Rejected non-faceless" if status == faceless_filter.STATUS_REJECTED else "Faceless UNVERIFIED (needs visual check)")
        ),
    }


def interleave_queries_round_robin(
    queries: list[tuple[str, str, str, str, str]],
) -> list[tuple[str, str, str, str, str]]:
    """Reorder queries round-robin across all languages so every rotation slice covers all 22 languages.

    Preserves total query count identically (0 extra API calls, 0 extra scans).
    """
    if not queries:
        return []
    buckets: dict[str, list[tuple[str, str, str, str, str]]] = defaultdict(list)
    lang_order: list[str] = []
    for q in queries:
        lang = str(q[0]).lower()
        if lang not in buckets:
            lang_order.append(lang)
        buckets[lang].append(q)

    # Order languages deterministically (SUPPORTED_22_LANGS first, then any extras)
    rank = {code: idx for idx, code in enumerate(SUPPORTED_22_LANGS)}
    lang_order.sort(key=lambda c: (rank.get(c, 999), c))

    interleaved: list[tuple[str, str, str, str, str]] = []
    max_len = max(len(b) for b in buckets.values())
    for round_idx in range(max_len):
        for lang in lang_order:
            b = buckets[lang]
            if round_idx < len(b):
                interleaved.append(b[round_idx])
    return interleaved


def select_fair_rotation_batch(
    queries: list[tuple[str, str, str, str, str]],
    rotate: int,
    offset: int = 0,
    retry_queue: list[list[str]] | None = None,
    target_codes: set[str] | None = None,
    max_retry_ratio: float = 0.25,
) -> tuple[list[tuple[str, str, str, str, str]], list[list[str]], int]:
    """Select a fair 22-language batch with capped retries so fresh queries are never starved.

    - Retries are capped at floor(rotate * max_retry_ratio) (e.g. <=15 of 60).
    - Fresh queries cycle modulo per language bucket (round-robin across ALL languages),
      preventing the all-English tail that happens in linear slicing when one language
      has many more queries than the others.
    """
    if not queries or rotate <= 0:
        return list(queries), list(retry_queue or []), 0

    prev_retry = [
        list(r) for r in (retry_queue or [])
        if isinstance(r, list) and len(r) == 5 and (target_codes is None or str(r[0]) in target_codes)
    ]
    max_retry = min(len(prev_retry), max(0, int(rotate * max_retry_ratio)))
    take_retry = prev_retry[:max_retry]
    remaining_retry = prev_retry[max_retry:]

    selected: list[tuple[str, str, str, str, str]] = [tuple(str(x) for x in r) for r in take_retry]
    seen_q = {(str(r[0]).lower(), r[4].lower().strip()) for r in selected}

    # Group by language in deterministic 22-language order
    buckets: dict[str, list[tuple[str, str, str, str, str]]] = defaultdict(list)
    for q in queries:
        lang = str(q[0]).lower()
        if target_codes is None or lang in target_codes:
            buckets[lang].append(q)
    if not buckets:
        return selected, remaining_retry, offset

    rank = {code: idx for idx, code in enumerate(SUPPORTED_22_LANGS)}
    langs = sorted(buckets.keys(), key=lambda c: (rank.get(c, 999), c))
    n_langs = len(langs)

    # Fair cyclic walk: slot step walks across languages round-robin, wrapping each
    # language bucket modulo len(bucket) so late slices STILL cover all 22 languages!
    step = 0
    max_steps = max(rotate * 4, n_langs * 8)
    while len(selected) < rotate and step < max_steps:
        pos = offset + step
        step += 1
        lang = langs[pos % n_langs]
        bucket = buckets[lang]
        round_idx = pos // n_langs
        cand = bucket[round_idx % len(bucket)]
        ck = (lang, cand[4].lower().strip())
        if ck not in seen_q:
            selected.append(cand)
            seen_q.add(ck)

    next_offset = offset + step
    return selected, remaining_retry, next_offset


def _compute_7d_velocity(video: dict[str, Any]) -> float:
    """Estimate recent 7-day daily view velocity (views/day over the active <=7d window)."""
    views = max(0.0, _num(video.get("view_count") or video.get("top_video_views")))
    age = video.get("age_days")
    if age is None:
        vpd = _num(video.get("views_per_day"))
        return round(vpd, 1) if vpd > 0 else round(views / 7.0, 1)
    age_f = max(1.0, float(age))
    # If published <= 7d ago, actual daily velocity in the last 7d is views / age_days.
    # If older than 7d, cap denominator at video age (lifetime vpd proxy) so we never inflate it.
    stored_vpd = _num(video.get("views_per_day"))
    if age_f <= 7.0:
        return round(views / age_f, 1)
    return round(stored_vpd if stored_vpd > 0 else views / age_f, 1)


def detect_baby_early(
    videos: list[dict[str, Any]],
    baby_breakouts: list[dict[str, Any]] | None = None,
    format_map: dict[str, str] | None = None,
    channels: list[dict[str, Any]] | None = None,
    min_duration_sec: int = MIN_LONG_DURATION_SEC,
    max_channel_age_days: int = BABY_MAX_AGE_DAYS,
    max_video_age_days: int = BABY_MAX_VIDEO_AGE_DAYS,
) -> list[dict[str, Any]]:
    """Find 0-30d channels across all 22 languages (0-14d prioritized), 8+m videos <=7d old.

    - Videos older than 7 days are NEVER returned as EARLY Baby candidates.
    - Never auto-rejects 1-4 video channels (marks early_sparse_catalog=True).
    - Sorts by 0-14d priority first, then 7-day view velocity, then views/sub ratio.
    - Deduplicates to 1 best video per channel.
    - Keeps faceless_status honest (UNVERIFIED unless visually confirmed).
    """
    ch_meta = {str(c.get("channel_id") or ""): c for c in (channels or []) if c.get("channel_id")}
    legacy_cids = faceless_filter.screen_legacy_police_channels(videos or [])
    best_by_cid: dict[str, dict[str, Any]] = {}

    def _consider(candidate: dict[str, Any]) -> None:
        cid = str(candidate.get("channel_id") or "")
        if not cid:
            return
        ch_age = candidate.get("channel_age_days")
        if ch_age is None:
            return
        ch_age_i = _int(ch_age, 9999)
        if not (0 <= ch_age_i <= max_channel_age_days):
            return
        v_age = candidate.get("age_days")
        if v_age is None:
            return
        v_age_i = _int(v_age, 9999)
        if not (0 <= v_age_i <= max_video_age_days):
            return
        dur = _int(candidate.get("duration"), 0)
        if dur < min_duration_sec:
            return
        if candidate.get("faceless_status") == faceless_filter.STATUS_REJECTED:
            return
        if faceless_filter.is_legacy_police_or_bodycam(candidate, legacy_channel_ids=legacy_cids):
            return
        prev = best_by_cid.get(cid)
        key = (
            float(candidate.get("views_7d_velocity") or 0.0),
            float(candidate.get("views_per_sub") or 0.0),
            int(candidate.get("view_count") or 0),
        )
        if prev is None or key > (
            float(prev.get("views_7d_velocity") or 0.0),
            float(prev.get("views_per_sub") or 0.0),
            int(prev.get("view_count") or 0),
        ):
            best_by_cid[cid] = candidate

    for v in videos or []:
        cid = str(v.get("channel_id") or "")
        if not cid:
            continue
        ch_age = v.get("channel_age_days")
        if ch_age is None:
            continue
        subs = max(0, _int(v.get("channel_subs"), 0))
        views = max(0, _int(v.get("view_count"), 0))
        vel_7d = _compute_7d_velocity(v)
        vps = round(views / max(1, subs), 2)
        vid_count = _int(
            v.get("total_video_count")
            or v.get("video_count")
            or (ch_meta.get(cid) or {}).get("total_video_count")
            or (ch_meta.get(cid) or {}).get("video_count"),
            0,
        )
        f_info = _honest_faceless_info(v)
        fmt_key, fmt_label, fmt_src = _extract_visual_format(v, format_map)
        ch_age_i = _int(ch_age, 9999)
        _consider({
            "source": "data.json",
            "channel_id": cid,
            "channel_name": v.get("channel_name") or "",
            "channel_url": f"https://www.youtube.com/channel/{cid}",
            "language": v.get("language") or "Unknown",
            "country": v.get("country") or "",
            "channel_age_days": ch_age_i,
            "priority_tier": "0-14d" if ch_age_i <= BABY_PRIORITY_AGE_DAYS else "15-30d",
            "subs": subs,
            "video_count": vid_count,
            "early_sparse_catalog": 1 <= vid_count <= 4,
            "video_id": str(v.get("id") or ""),
            "title": v.get("title") or "",
            "url": v.get("url") or f"https://www.youtube.com/watch?v={v.get('id')}",
            "published_at": str(v.get("published_at") or "")[:10],
            "age_days": v.get("age_days"),
            "duration": _int(v.get("duration"), 0),
            "duration_min": round(_int(v.get("duration"), 0) / 60.0, 1),
            "view_count": views,
            "views_7d_velocity": vel_7d,
            "views_per_sub": vps,
            "format_key": fmt_key,
            "format_label": fmt_label,
            "format_source": fmt_src,
            "category": v.get("category") or "",
            **f_info,
        })

    for b in baby_breakouts or []:
        cid = str(b.get("channel_id") or "")
        if not cid:
            continue
        ch_age_i = _int(b.get("age_days"), 9999)
        dur_sec = _int(round(_num(b.get("top_video_min")) * 60), 0)
        views = max(0, _int(b.get("top_video_views"), 0))
        subs = max(0, _int(b.get("subs"), 0))
        vid_id = str(b.get("top_video_id") or "")
        if not vid_id and "v=" in str(b.get("top_video_url") or ""):
            vid_id = str(b["top_video_url"]).split("v=", 1)[1].split("&", 1)[0]
        vid_count = _int(b.get("video_count"), 0)
        pub = str(b.get("published_at") or "")[:10]
        # Compute video age in days if possible
        v_age = b.get("video_age_days")
        if v_age is None and pub:
            try:
                pub_dt = datetime.fromisoformat(pub).replace(tzinfo=timezone.utc)
                v_age = max(0, (datetime.now(timezone.utc) - pub_dt).days)
            except Exception:
                v_age = min(ch_age_i, 14)
        vel_7d = _compute_7d_velocity({"view_count": views, "age_days": v_age})
        vps = round(views / max(1, subs), 2)
        b_probe = dict(b)
        # Existing baby_breakouts.json used text-only Gemini guess; mark honest UNVERIFIED
        # unless a real vision audit source is recorded.
        if b_probe.get("faceless_source") != "vision_audit" and b_probe.get("faceless_verified") is True:
            b_probe["faceless_source"] = "text_llm_only"
        f_info = _honest_faceless_info(b_probe)
        fmt_key, fmt_label, fmt_src = _extract_visual_format(
            {"id": vid_id, "title": b.get("top_video_title") or "", "format_key": b.get("format_key")},
            format_map,
        )
        _consider({
            "source": "baby_breakouts.json",
            "channel_id": cid,
            "channel_name": b.get("channel_name") or "",
            "channel_url": b.get("channel_url") or f"https://www.youtube.com/channel/{cid}",
            "language": b.get("language") or "English",
            "country": b.get("country") or "",
            "channel_age_days": ch_age_i,
            "priority_tier": "0-14d" if ch_age_i <= BABY_PRIORITY_AGE_DAYS else "15-30d",
            "subs": subs,
            "video_count": vid_count,
            "early_sparse_catalog": 1 <= vid_count <= 4,
            "video_id": vid_id,
            "title": b.get("top_video_title") or "",
            "url": b.get("top_video_url") or f"https://www.youtube.com/watch?v={vid_id}",
            "published_at": pub,
            "age_days": v_age,
            "duration": dur_sec,
            "duration_min": round(dur_sec / 60.0, 1),
            "view_count": views,
            "views_7d_velocity": vel_7d,
            "views_per_sub": vps,
            "format_key": fmt_key,
            "format_label": fmt_label,
            "format_source": fmt_src,
            "category": b.get("category") or "",
            **f_info,
        })

    items = list(best_by_cid.values())
    items.sort(
        key=lambda x: (
            0 if x["priority_tier"] == "0-14d" else 1,
            -float(x["views_7d_velocity"]),
            -float(x["views_per_sub"]),
            -int(x["view_count"]),
        )
    )
    return items


def detect_channel_pivots(
    videos: list[dict[str, Any]],
    format_map: dict[str, str] | None = None,
    view_history: dict[str, Any] | None = None,
    today: Any = None,
    max_age_days: int = PIVOT_MAX_AGE_DAYS,
    min_duration_sec: int = MIN_LONG_DURATION_SEC,
    min_older_videos: int = MIN_PIVOT_OLDER_VIDEOS,
    min_outlier: float = MIN_PIVOT_OUTLIER,
) -> list[dict[str, Any]]:
    """Detect real <=14d channel pivots across ALL 22 languages.

    Compares recent (<=14d) 8+m videos against the SAME channel's older (>14d) videos.
    - Uses real same-age snapshot baseline when view_history has >=2 matching older snapshots
      (comparison_basis='same_age_snapshot', same_age_verified=True).
    - Otherwise compares recent velocity vs older median views/day
      (comparison_basis='older_velocity_proxy', same_age_verified=False) — NEVER raw lifetime views!
    - Rejects old outliers (>14d) and same-niche fake pivots.
    - Detects genuine visual format shifts when format_map / format signature changes.
    """
    from datetime import date as _date
    import stage3_signals as _s3

    today_d = today if isinstance(today, _date) else _date.today()

    legacy_cids = faceless_filter.screen_legacy_police_channels(videos or [])
    by_channel: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for v in videos or []:
        cid = str(v.get("channel_id") or "")
        if cid:
            by_channel[cid].append(v)

    pivots: list[dict[str, Any]] = []
    for cid, cvids in by_channel.items():
        if cvids and faceless_filter.is_legacy_police_or_bodycam(cvids[0], legacy_channel_ids=legacy_cids):
            continue
        older = [
            v for v in cvids
            if v.get("age_days") is not None
            and _int(v.get("age_days"), -1) > max_age_days
            and _int(v.get("duration"), 0) >= 60
        ]
        if len(older) < min_older_videos:
            continue

        older_views = sorted(max(0, _int(ov.get("view_count"), 0)) for ov in older)
        mid = len(older_views) // 2
        older_median = (
            older_views[mid] if len(older_views) % 2 == 1
            else (older_views[mid - 1] + older_views[mid]) / 2.0
        )
        older_vpds = sorted(
            max(0.0, _num(ov.get("views_per_day")) or (_num(ov.get("view_count")) / max(1.0, float(_int(ov.get("age_days"), 1)))))
            for ov in older
        )
        older_vpd_median = (
            older_vpds[mid] if len(older_vpds) % 2 == 1
            else (older_vpds[mid - 1] + older_vpds[mid]) / 2.0
        )
        if older_median <= 0 or older_vpd_median <= 0:
            continue

        # Aggregate older channel baseline: tokens, niche families, and dominant format
        old_tokens: set[str] = set()
        old_families: set[str] = set()
        old_formats: Counter[str] = Counter()
        for ov in older:
            ov_title = str(ov.get("title") or "")
            old_tokens |= _tokenize_multilingual(ov_title)
            old_families |= _detect_niche_families(ov_title)
            ov_fk, _, _ = _extract_visual_format(ov, format_map)
            old_formats[ov_fk] += 1
        prev_dominant_fmt = old_formats.most_common(1)[0][0] if old_formats else "unclassified_longform"

        recent = [
            v for v in cvids
            if v.get("age_days") is not None
            and 0 <= _int(v.get("age_days"), 999) <= max_age_days
            and _int(v.get("duration"), 0) >= min_duration_sec
        ]
        if not recent:
            continue

        best_pivot: dict[str, Any] | None = None
        for rv in recent:
            f_info = _honest_faceless_info(rv)
            if f_info["faceless_status"] == faceless_filter.STATUS_REJECTED:
                continue
            if faceless_filter.is_legacy_police_or_bodycam(rv):
                continue
            r_views = max(0, _int(rv.get("view_count"), 0))
            if r_views < 5000:
                continue
            r_age = _int(rv.get("age_days"), 0)
            vel_7d = _compute_7d_velocity(rv)
            # Prefer real same-age snapshot baseline when available in view_history_snapshots.json
            same_age_base = _s3._same_age_7d_baseline(
                cid, str(rv.get("id") or ""), r_age, videos, view_history, today_d
            )
            if same_age_base is not None and same_age_base > 0:
                pivot_mult = round(r_views / same_age_base, 2)
                comparison_basis = "same_age_snapshot"
                same_age_verified = True
                baseline_value = int(round(same_age_base))
            else:
                # Honest velocity-based proxy (NOT raw lifetime views!) when snapshot history is incomplete
                pivot_mult = round(vel_7d / older_vpd_median, 2)
                comparison_basis = "older_velocity_proxy"
                same_age_verified = False
                baseline_value = int(round(older_vpd_median))
            if pivot_mult < min_outlier:
                continue

            r_title = str(rv.get("title") or "")
            new_tokens = _tokenize_multilingual(r_title)
            overlap = (len(new_tokens & old_tokens) / max(1, len(new_tokens))) if new_tokens else 1.0
            new_families = _detect_niche_families(r_title)
            r_fmt_key, r_fmt_label, r_fmt_src = _extract_visual_format(rv, format_map)
            # Also screen verified visual format description against NON_FACELESS_RE (e.g. "talking head interviews")
            if r_fmt_src == "verified_visual":
                fmt_check = faceless_filter.classify_faceless({**rv, "visual_format": r_fmt_label})
                if fmt_check["status"] == faceless_filter.STATUS_REJECTED:
                    continue

            # True topic shift requires low token overlap AND NOT sharing the same core niche family
            # (prevents fake pivots like "Comanche" vs "Pawnee" or "Brooklyn collapse" vs "China bridge collapse").
            same_family_overlap = bool(new_families and old_families and (new_families & old_families))
            topic_shifted = (overlap <= 0.25) and (not same_family_overlap)

            # Format shift requires a known/classified format distinct from the older dominant format
            format_shifted = (
                r_fmt_key != "unclassified_longform"
                and r_fmt_key != prev_dominant_fmt
                and r_fmt_key not in {k for k, cnt in old_formats.items() if cnt >= 2}
            )

            if not topic_shifted and not format_shifted:
                continue

            if topic_shifted and format_shifted:
                pivot_type = "topic_and_format_shift"
            elif format_shifted:
                pivot_type = "format_shift"
            else:
                pivot_type = "topic_shift"

            sample_old = sorted(older, key=lambda x: _int(x.get("age_days"), 9999))[0]
            subs = max(0, _int(rv.get("channel_subs"), 0))
            vps = round(r_views / max(1, subs), 2)
            nov_pct = round((1.0 - overlap) * 100)

            cand = {
                "source": "pivot_14d",
                "channel_id": cid,
                "channel_name": rv.get("channel_name") or "",
                "channel_url": f"https://www.youtube.com/channel/{cid}",
                "language": rv.get("language") or "Unknown",
                "country": rv.get("country") or "",
                "channel_age_days": _int(rv.get("channel_age_days"), 0),
                "subs": subs,
                "video_id": str(rv.get("id") or ""),
                "title": r_title,
                "url": rv.get("url") or f"https://www.youtube.com/watch?v={rv.get('id')}",
                "published_at": str(rv.get("published_at") or "")[:10],
                "age_days": _int(rv.get("age_days"), 0),
                "duration": _int(rv.get("duration"), 0),
                "duration_min": round(_int(rv.get("duration"), 0) / 60.0, 1),
                "view_count": r_views,
                "views_7d_velocity": vel_7d,
                "views_per_sub": vps,
                "older_median_views": int(round(older_median)),
                "older_vpd_median": int(round(older_vpd_median)),
                "older_video_count": len(older),
                "pivot_multiplier": pivot_mult,
                "comparison_basis": comparison_basis,
                "same_age_verified": same_age_verified,
                "baseline_value": baseline_value,
                "topic_novelty_pct": nov_pct,
                "topic_shifted": topic_shifted,
                "format_shifted": format_shifted,
                "pivot_type": pivot_type,
                "previous_format_key": prev_dominant_fmt,
                "format_key": r_fmt_key,
                "format_label": r_fmt_label,
                "format_source": r_fmt_src,
                "previous_topic_example": sample_old.get("title") or "",
                "previous_views": _int(sample_old.get("view_count"), 0),
                "category": rv.get("category") or "",
                **f_info,
            }
            if best_pivot is None or (cand["pivot_multiplier"], cand["views_7d_velocity"]) > (
                best_pivot["pivot_multiplier"], best_pivot["views_7d_velocity"]
            ):
                best_pivot = cand

        if best_pivot is not None:
            pivots.append(best_pivot)

    pivots.sort(key=lambda x: (-float(x["pivot_multiplier"]), -float(x["views_7d_velocity"]), -int(x["view_count"])))
    return pivots


def _canonical_topic_key(title: str) -> tuple[str, str]:
    """Return (topic_key, topic_label) grouping videos with genuinely similar topic."""
    fams = sorted(_detect_niche_families(title))
    tokens = sorted(_tokenize_multilingual(title))
    if fams:
        primary_fam = fams[0]
        # Keep up to 2 strongest content tokens inside that family for micro-niche specificity
        specific = [t for t in tokens if len(t) >= 4][:2]
        if specific:
            return f"{primary_fam}:{'_'.join(specific)}", f"{primary_fam.replace('_', ' ').title()} — {' '.join(specific)}"
        return primary_fam, primary_fam.replace("_", " ").title()
    if tokens:
        top = tokens[:2]
        return f"topic:{'_'.join(top)}", " ".join(top).title()
    return "topic:general", "General"


def _is_legacy_item(item: dict[str, Any]) -> bool:
    """Delegate to unified faceless_filter.is_legacy_police_or_bodycam."""
    return faceless_filter.is_legacy_police_or_bodycam(item)


def build_niche_explorer(
    baby_early: list[dict[str, Any]],
    pivots: list[dict[str, Any]],
    existing_format_keys: set[str] | None = None,
) -> dict[str, Any]:
    """Merge items ONLY from Baby/Early (#1) and Channel Pivots (#2).

    - Excludes legacy formats (Bodycam, AI Drama, police bodycam/dashcam/shoplifter cam)
      so old formats are never surfaced as new micro-niches.
    - Deduplicates by BOTH canonical topic/format key AND token Jaccard similarity (>=0.45)
      within the same real format_key so duplicate topic/format items collapse into 1 card.
    - Shows ONE primary video per micro-niche.
    - Marks STRONG_SIGNAL ONLY when >=2 independent channels EACH have real breakout
      momentum AND verified_visual format evidence; otherwise EARLY.
    - Zero extra Gemini API calls.
    """
    old_fmts = {_normalize_format_key(str(k)) for k in (existing_format_keys or set()) if k} | {
        str(k).strip().lower() for k in (existing_format_keys or set()) if k
    }
    combined = list(baby_early or []) + list(pivots or [])

    # Cluster within each format_key using canonical topic key OR Jaccard overlap >= 0.45
    clusters: list[dict[str, Any]] = []
    legacy_excluded_count = 0
    for item in combined:
        if item.get("faceless_status") == faceless_filter.STATUS_REJECTED:
            continue
        if _is_legacy_item(item):
            legacy_excluded_count += 1
            continue
        title = str(item.get("title") or "")
        fmt_key = str(item.get("format_key") or "unclassified_longform")
        topic_key, topic_label = _canonical_topic_key(title)
        toks = _tokenize_multilingual(title)
        fams = _detect_niche_families(title)
        item_copy = dict(item)
        item_copy["_topic_label"] = topic_label

        matched_cluster: dict[str, Any] | None = None
        for cl in clusters:
            if cl["format_key"] != fmt_key:
                continue
            # Require BOTH same format AND related topic (never merge by format alone!).
            same_topic_key = cl["topic_key"] == topic_key
            shared_family = bool(fams and cl["fams"] and (fams & cl["fams"]))
            if same_topic_key or shared_family:
                matched_cluster = cl
                break
            ctoks = cl["tokens"]
            if toks and ctoks:
                inter = len(toks & ctoks)
                union = len(toks | ctoks)
                if inter >= 2 and (inter / max(1, union)) >= 0.45:
                    matched_cluster = cl
                    break
        if matched_cluster is not None:
            matched_cluster["items"].append(item_copy)
            matched_cluster["tokens"] |= toks
            matched_cluster["fams"] |= fams
            matched_cluster["topics_seen"].add(topic_label)
        else:
            clusters.append({
                "topic_key": topic_key,
                "topic_label": topic_label,
                "format_key": fmt_key,
                "fams": set(fams),
                "topics_seen": {topic_label},
                "tokens": set(toks),
                "items": [item_copy],
            })

    def _outlier_val(it: dict[str, Any]) -> float:
        return float(it.get("pivot_multiplier") or it.get("outlier") or it.get("views_per_sub") or 0.0)

    microniches: list[dict[str, Any]] = []
    for cl in clusters:
        topic_key = cl["topic_key"]
        fmt_key = cl["format_key"]
        items = cl["items"]
        # Deduplicate strictly by independent channel_id (1 best video per channel, HIGHEST OUTLIER FIRST: 90x > 4x!)
        by_cid: dict[str, dict[str, Any]] = {}
        for it in items:
            cid = str(it.get("channel_id") or "")
            if not cid:
                continue
            prev = by_cid.get(cid)
            rank = (
                _outlier_val(it),
                float(it.get("views_7d_velocity") or 0.0),
                int(it.get("view_count") or 0),
            )
            if prev is None or rank > prev["_rank"]:
                by_cid[cid] = {**it, "_rank": rank}

        unique_channels = sorted(by_cid.values(), key=lambda x: x["_rank"], reverse=True)
        if not unique_channels:
            continue

        primary = {k: v for k, v in unique_channels[0].items() if k not in ("_rank", "_topic_label")}
        supporting = [
            {
                "channel_id": x["channel_id"],
                "channel_name": x.get("channel_name") or "",
                "language": x.get("language") or "Unknown",
                "video_id": x.get("video_id") or "",
                "title": x.get("title") or "",
                "url": x.get("url") or "",
                "source": x.get("source") or "",
                "views_7d_velocity": x.get("views_7d_velocity") or 0,
                "views_per_sub": x.get("views_per_sub") or 0,
                "faceless_status": x.get("faceless_status") or faceless_filter.STATUS_UNVERIFIED,
            }
            for x in unique_channels[1:6]
        ]

        ch_count = len(unique_channels)
        fmt_src = primary.get("format_source") or "title_inferred"
        is_unknown_fmt = fmt_key == "unclassified_longform"
        # Count ONLY independent channels that EACH have:
        #   1) faceless_status == CONFIRMED (never UNVERIFIED/REJECTED)
        #   2) real verified_visual format evidence (never title_inferred/unclassified)
        #   3) real breakout momentum
        qualified_breakout_channels = [
            x for x in unique_channels
            if str(x.get("faceless_status") or "").upper() == faceless_filter.STATUS_CONFIRMED
            and x.get("faceless_unverified") is not True
            and x.get("format_source") == "verified_visual"
            and str(x.get("format_key") or "unclassified_longform") != "unclassified_longform"
            and _int(x.get("view_count"), 0) >= STRONG_SIGNAL_MIN_VIEWS
            and (
                float(x.get("views_7d_velocity") or 0.0) >= STRONG_SIGNAL_MIN_VPD
                or float(x.get("views_per_sub") or 0.0) >= STRONG_SIGNAL_MIN_VPS
            )
        ]
        qualified_count = len(qualified_breakout_channels)
        # If >=2 qualified CONFIRMED channels exist, ensure primary is a CONFIRMED qualified channel
        if qualified_count >= 2 and str(primary.get("faceless_status") or "").upper() != faceless_filter.STATUS_CONFIRMED:
            primary = {k: v for k, v in qualified_breakout_channels[0].items() if k not in ("_rank", "_topic_label")}
            fmt_src = primary.get("format_source") or "title_inferred"

        primary_confirmed = (
            str(primary.get("faceless_status") or "").upper() == faceless_filter.STATUS_CONFIRMED
            and primary.get("faceless_unverified") is not True
        )
        signal_tier = (
            "STRONG_SIGNAL"
            if (qualified_count >= 2 and fmt_src == "verified_visual" and not is_unknown_fmt and primary_confirmed)
            else "EARLY"
        )
        # NEVER call an existing, unknown, or title-inferred format "new"!
        if is_unknown_fmt:
            fmt_novelty = "FORMAT_UNVERIFIED"
            is_existing_fmt = True
        elif fmt_src != "verified_visual" or fmt_key.lower() in old_fmts or _normalize_format_key(fmt_key) in old_fmts:
            fmt_novelty = "EXISTING_FORMAT"
            is_existing_fmt = True
        else:
            fmt_novelty = "UNSEEN_FORMAT_CANDIDATE"
            is_existing_fmt = False
        faceless_st = primary.get("faceless_status") or faceless_filter.STATUS_UNVERIFIED

        microniches.append({
            "micro_niche_id": f"{topic_key}__{fmt_key}",
            "topic_key": topic_key,
            "topic_label": unique_channels[0]["_topic_label"],
            "topics_seen": sorted(cl.get("topics_seen") or {unique_channels[0]["_topic_label"]}),
            "format_key": fmt_key,
            "format_label": primary.get("format_label") or fmt_key,
            "format_source": fmt_src,
            "format_confirmed": (fmt_src == "verified_visual" and not is_unknown_fmt),
            "format_novelty_status": fmt_novelty,
            "is_new_format": not is_existing_fmt,
            "signal_tier": signal_tier,
            "independent_channel_count": ch_count,
            "qualified_breakout_count": qualified_count,
            "languages_seen": sorted({str(x.get("language") or "Unknown") for x in unique_channels}),
            "sources_seen": sorted({str(x.get("source") or "") for x in unique_channels if x.get("source")}),
            "faceless_status": faceless_st,
            "faceless_unverified": faceless_st != faceless_filter.STATUS_CONFIRMED,
            "primary_video": primary,
            "supporting_channels": supporting,
        })

    microniches.sort(
        key=lambda m: (
            0 if m["signal_tier"] == "STRONG_SIGNAL" else 1,
            -_outlier_val(m["primary_video"]),
            -int(m["independent_channel_count"]),
            -float(m["primary_video"].get("views_7d_velocity") or 0.0),
        )
    )
    strong_count = sum(1 for m in microniches if m["signal_tier"] == "STRONG_SIGNAL")
    early_count = sum(1 for m in microniches if m["signal_tier"] == "EARLY")
    unverified_count = sum(1 for m in microniches if m["faceless_unverified"])
    return {
        "total_microniches": len(microniches),
        "strong_signal_count": strong_count,
        "early_candidate_count": early_count,
        "faceless_unverified_count": unverified_count,
        "legacy_excluded_count": legacy_excluded_count,
        "merged_from_count": len(combined),
        "microniches": microniches,
    }
