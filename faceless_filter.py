"""Unified Faceless Filter — single source of truth across all Trend Radar tracks & Telegram.

Evidence precedence (strictly separates CONFIRMED / REJECTED / UNVERIFIED):
  1. Explicit REJECTED flag (faceless=False / is_faceless=False / faceless_ok=False / faceless_status='REJECTED') -> REJECTED.
     Note: faceless_verified=False means "not yet visually verified" (UNVERIFIED), NOT REJECTED.
  2. Real visual audit CONFIRMED (cached vision audit, faceless_status='CONFIRMED',
     faceless_verified=True, faceless_ok=True, or format_scan model + host=='none') -> CONFIRMED.
     NOTE: A topic word like 'timeline' or a face in a thumbnail NEVER overrides a real CONFIRMED audit.
  3. Multilingual NON_FACELESS_RE (podcasts, talk clubs, interviews, vlogs, reactions, corporate TV/news) -> REJECTED.
  4. Otherwise (no real visual audit evidence yet) -> UNVERIFIED.

Zero external API calls. Never deletes videos or channels from the underlying database.
"""
from __future__ import annotations

import re
from typing import Any

STATUS_CONFIRMED = "CONFIRMED"
STATUS_REJECTED = "REJECTED"
STATUS_UNVERIFIED = "UNVERIFIED"

LEGACY_CATEGORIES = {"Bodycam", "AI Drama"}
# Content-based police/bodycam footage signals ONLY — NO hardcoded channel names!
LEGACY_POLICE_BODYCAM_RE = re.compile(
    r"\b(?:"
    r"body\s*cam|body-worn\s+camera|dash\s*cam|police\s+stop|traffic\s+stop|"
    r"arrest\s+footage|officer\s+camera|footage\s+of\s+police|law\s+enforcement(?:\s+footage)?|"
    r"police\s+interactions|cops\s+tell|pulled\s+over\s+in\s+his|"
    r"shoplift(?:er|ing)?|caught\s+stealing|scam\s+walmart|goes\s+ballistic\s+on\s+cops|"
    r"cop\s+shoots|interrogation\s+footage|police\s+had\s+video|leads?\s+cops|cops?\s+realize|"
    r"fool\s+detectives|declassified\s+cam|hidden\s+cam|officers?\s+traumatized|"
    r"police\s+chase|police\s+footage|predator\s+arrested|arrested\s+in\s+front\s+of|"
    r"going\s+to\s+jail\s+for|tracked\s+down\s+a\s+fatal\s+hit-and-run|"
    r"live\s+tv\s+after\s+secretly\s+killing|mugshot"
    r")\b",
    re.IGNORECASE,
)

# Video content + visual-audit evidence fields ONLY (intentionally excludes channel name
# so we never block channels by name — we detect from videos & visual evidence!).
_LEGACY_TEXT_KEYS = (
    "title",
    "top_video_title",
    "description",
    "format_label",
    "format_key",
    "format_name",
    "visual_style",
    "storytelling_mechanic",
    "mechanic",
    "opening",
    "middle",
)


def screen_legacy_police_channels(
    videos: list[dict[str, Any]],
    min_hits: int = 2,
    min_ratio: float = 0.25,
) -> set[str]:
    """Identify legacy police/bodycam channels strictly from their video content & visual evidence."""
    from collections import Counter
    totals: Counter[str] = Counter()
    hits: Counter[str] = Counter()
    for v in videos or []:
        cid = str(v.get("channel_id") or v.get("cid") or "")
        if not cid:
            continue
        totals[cid] += 1
        if legacy_filter_reason(v):
            hits[cid] += 1
    return {
        cid
        for cid, n in hits.items()
        if n >= min_hits and (n / max(1, totals[cid])) >= min_ratio
    }


def legacy_filter_reason(
    item: dict[str, Any],
    legacy_channel_ids: set[str] | None = None,
) -> str:
    """Single source of truth for legacy Bodycam/police-footage/AI-Drama exclusion.

    Detects from category, video content, and existing visual evidence (never hardcoded names).
    Never deletes items from the underlying Full DB.
    """
    if not isinstance(item, dict):
        return ""
    cid = str(item.get("channel_id") or item.get("cid") or "")
    if legacy_channel_ids and cid in legacy_channel_ids:
        return "legacy_channel_content_evidence"
    cat = str(item.get("category") or item.get("field") or "").strip()
    if cat in LEGACY_CATEGORIES:
        return f"legacy_category:{cat}"
    blob = " ".join(str(item.get(k) or "") for k in _LEGACY_TEXT_KEYS)
    m = LEGACY_POLICE_BODYCAM_RE.search(blob)
    if m:
        return f"legacy_police_bodycam:{m.group(0).lower()}"
    return ""


def is_legacy_police_or_bodycam(
    item: dict[str, Any],
    legacy_channel_ids: set[str] | None = None,
) -> bool:
    return bool(legacy_filter_reason(item, legacy_channel_ids=legacy_channel_ids))

NON_FACELESS_RE = re.compile(
    r"(?:"
    # English word-boundary patterns (podcasts, talk shows, interviews, vlogs, reactions, live streams)
    r"\b(?:"
    r"podcast|diary of a ceo|talk show|talk club|global talk club|street interview|"
    r"studio panel|panel discussion|roundtable|sit-down|hosted by|with host|"
    r"interview|q&a|fireside chat|vlog|day in my life|grwm|get ready with me|"
    r"face reveal|face cam|facecam|talking head|reaction|reacts to|live stream|livestream|"
    r"stand-up|standup|late night|tonight show|reality tv|full episode|"
    # Corporate TV, news networks, broadcasters, aggregators (NOTE: bare 'timeline' removed!)
    r"pbs|bbc|dw documentary|dw news|arte|nat ?geo|national geographic|fox news|cnn|msnbc|"
    r"cna insider|cna|history channel|discovery|disney|watchmojo|rmc story|terra x|"
    r"ebs|kbs|abema|bsyoshimoto|kro-ncrv|cinenet|movie vault|artflix|bigmood films|cinema|"
    r"cnbc|bloomberg|wall street journal|wsj|financial times|forbes|business insider|insider|"
    r"vox|vice|abc news|nbc news|cbs news|nbc|sky news|al jazeera|euronews|yahoo finance|"
    r"motley fool|valuetainment|le figaro|real stories|timeline deutschland|"
    # Known face-on-camera creators / non-faceless channels
    r"huberman|lex fridman|joe rogan|dave ramsey|graham stephan|andrei jikh|tedx|ted-ed|"
    r"joe navarro|bsmt|geopop|world view - documentary|forgotten empires|geopolitical - amp|"
    r"super fund|brighter super|moris_dieckonomics|morisdieck|expat|apartment tours|"
    r"gta 6|k-1|macron|musik-album|rachid wolf|gunner goes global|wick gta|fluxryt|"
    r"black & best|mj en español|michael jackson|киношки|history max|la cara oculta del mundo|"
    r"mozizzvelünk|películas cristianas|cărți pentru copii|scolarul istet|adriano santos|"
    r"illán torres|isaac lopez|bruce chancellor|teljes film|película dramática|"
    r"personas sin hogar|homeless crisis|a true story|"
    # Multilingual European/Russian/Spanish/French/German talk/podcast/vlog/interview markers
    r"entrevista|charla|reacción|talkrunde|gespräch|unterhaltungsshow|"
    r"подкаст|интервью|влог|реакция|ток-шоу|стрим|підкаст|інтерв'ю"
    r")\b"
    r"| - amp\b"
    # CJK (Korean/Japanese) non-word-boundary patterns
    r"|글로벌\s*토크\s*클럽|토크\s*클럽|토크쇼|팟캐스트|브이로그|인터뷰|리액션|라이브\s*토크|교양 voyage"
    r"|ポッドキャスト|トーク番組|対談|インタビュー|ラジオ|生配信|リアクション|ブイログ"
    r")",
    re.IGNORECASE,
)

_TEXT_KEYS = (
    "name",
    "channel_name",
    "channel",
    "title",
    "top_video_title",
    "description",
    "format_signal",
    "visual_format",
    "format",
    "format_description",
    "topic",
    "format_name",
    "visual_style",
    "storytelling_mechanic",
    "mechanic",
    "phrase",
    "search",
    "query",
)


# Narrow source labels, not ordinary science topics or names in prose.
_BROADCAST_PROGRAM_RE = re.compile(r"\|\s*(?:Brian Cox Documentary|Jim Al-Khalili Documentary|Naked Science|BBC(?: Documentary)?|National Geographic|Discovery Channel)\s*$", re.I)
_NAKED_SOURCE_RE = re.compile(r"#NakedScience\b", re.I)
KNOWN_BROADCAST_CHANNELS = {
    "UC3fOzMSxcmCXZLmAM9vy1IQ": "verified_corporate_publisher:Little Dot Studios",
    "UCbtmDYz9-FRwz68ONtc2sAw": "observed_broadcast_style:repeated_named_TV_documentaries_and_NakedScience",
}

def broadcast_program_marker(item: dict[str, Any]) -> str:
    m = _BROADCAST_PROGRAM_RE.search(str(item.get("title") or ""))
    if m:
        return m.group(0).strip()
    if _NAKED_SOURCE_RE.search(str(item.get("description") or "")):
        return "#NakedScience"
    return str(item.get("source_program_marker") or "")

def screen_broadcast_channels(videos: list[dict[str, Any]]) -> dict[str, str]:
    from collections import Counter
    totals, hits = Counter(), Counter()
    for v in videos:
        cid = str(v.get("channel_id") or "")
        if not cid:
            continue
        totals[cid] += 1
        if broadcast_program_marker(v):
            hits[cid] += 1
    return {**KNOWN_BROADCAST_CHANNELS, **{
        cid: "repeated_broadcast_program_labels" for cid,n in hits.items()
        if n >= 2 and n / totals[cid] >= 0.20
    }}

def classify_faceless(
    item: dict[str, Any],
    verified_cache: dict[str, dict[str, Any]] | None = None,
) -> dict[str, str]:
    """Return {'status': CONFIRMED|REJECTED|UNVERIFIED, 'reason': ..., 'source': ...}."""
    if not isinstance(item, dict):
        return {"status": STATUS_UNVERIFIED, "reason": "invalid_item", "source": "none"}

    # Verified corporate media network identity, not a generic title keyword.
    cid = str(item.get("channel_id") or item.get("cid") or item.get("id") or "")
    reason = KNOWN_BROADCAST_CHANNELS.get(cid) or item.get("broadcast_screen_reason")
    if reason:
        return {"status": STATUS_REJECTED, "reason": str(reason), "source": "publisher_or_program_evidence"}
    marker = broadcast_program_marker(item)
    if marker:
        return {"status": STATUS_REJECTED, "reason": "broadcast_program_label:" + marker, "source": "program_metadata"}
    # 1. Explicit rejection always wins (faceless_verified=False alone means unverified, NOT rejected)
    if (
        item.get("faceless") is False
        or item.get("is_faceless") is False
        or item.get("faceless_ok") is False
        or str(item.get("faceless_status") or "").upper() == STATUS_REJECTED
    ):
        return {"status": STATUS_REJECTED, "reason": "explicit_non_faceless_flag", "source": "explicit_flag"}

    # 2. Real visual audit evidence (checked BEFORE regex so topic words like 'timeline'
    #    or a face in a thumbnail NEVER falsely reject a visually-confirmed faceless video!)
    if isinstance(verified_cache, dict):
        video_id = item.get("video_id") or (item.get("id") if item.get("channel_id") else None)
        keys = (video_id,) if video_id else (item.get("id"), item.get("channel_id"), item.get("cid"))
        for k in keys:
            if not k:
                continue
            cached = verified_cache.get(str(k))
            if isinstance(cached, dict):
                cst = str(cached.get("status") or "").upper()
                if cst == STATUS_REJECTED:
                    return {"status": STATUS_REJECTED, "reason": "cached_vision_rejected", "source": "vision_audit"}
                if cst == STATUS_CONFIRMED:
                    return {"status": STATUS_CONFIRMED, "reason": "cached_vision_confirmed", "source": "vision_audit"}

    if item.get("model") and str(item.get("host") or "").strip().lower() in ("intro", "persistent", "intermittent"):
        return {"status": STATUS_REJECTED, "reason": "visual_audit_host_present", "source": "vision_audit"}

    if (
        str(item.get("faceless_status") or "").upper() == STATUS_CONFIRMED
        or item.get("faceless_verified") is True
        or item.get("faceless_ok") is True
        or (item.get("model") and str(item.get("host") or "").lower() == "none")
    ):
        return {"status": STATUS_CONFIRMED, "reason": "visual_audit_confirmed", "source": "vision_audit"}

    # 3. Multilingual NON_FACELESS_RE across normalized descriptive fields
    blob = re.sub(r"\s+", " ", " ".join(str(item.get(k) or "") for k in _TEXT_KEYS)).strip()
    m = NON_FACELESS_RE.search(blob)
    if m:
        return {"status": STATUS_REJECTED, "reason": f"matched_non_faceless:{m.group(0).lower()}", "source": "regex"}

    # 4. Regex-clean does NOT mean CONFIRMED — honestly tag UNVERIFIED!
    return {"status": STATUS_UNVERIFIED, "reason": "no_visual_audit_evidence", "source": "none"}


def is_allowed(
    item: dict[str, Any],
    verified_cache: dict[str, dict[str, Any]] | None = None,
    require_confirmed: bool = False,
) -> bool:
    st = classify_faceless(item, verified_cache=verified_cache)["status"]
    if st == STATUS_REJECTED:
        return False
    if require_confirmed:
        return st == STATUS_CONFIRMED
    return True


def summarize_dataset(
    items: list[dict[str, Any]],
    verified_cache: dict[str, dict[str, Any]] | None = None,
) -> dict[str, int]:
    """Read-only audit counter across any list of videos/channels."""
    counts = {STATUS_CONFIRMED: 0, STATUS_REJECTED: 0, STATUS_UNVERIFIED: 0, "total": 0}
    for item in items:
        counts["total"] += 1
        st = classify_faceless(item, verified_cache=verified_cache)["status"]
        counts[st] += 1
    return counts
