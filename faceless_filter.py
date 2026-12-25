"""Unified Faceless Filter — single source of truth across all Trend Radar tracks & Telegram.

Explicit evidence states (never confuses regex-clean with visually confirmed!):
  - CONFIRMED:  Real visual audit evidence (Gemini Vision / format_scan host=='none') OR explicit
                faceless_status=='CONFIRMED' / faceless_verified=True.
  - REJECTED:   Explicit rejection flag OR matches unified NON_FACELESS_RE (podcasts, talk shows,
                interviews, vlogs, reactions, corporate TV/news networks, face-on-camera hosts).
  - UNVERIFIED: No rejection match, but NO real visual audit evidence exists yet.

Zero external API calls. Never deletes videos or channels from the underlying database.
"""
from __future__ import annotations

import re
from typing import Any

STATUS_CONFIRMED = "CONFIRMED"
STATUS_REJECTED = "REJECTED"
STATUS_UNVERIFIED = "UNVERIFIED"

NON_FACELESS_RE = re.compile(
    r"\b("
    # Podcasts, interviews, talk shows, vlogs, reactions, live streams
    r"podcast|diary of a ceo|talk show|street interview|studio panel|panel discussion|"
    r"interview|q&a|fireside chat|vlog|day in my life|grwm|get ready with me|"
    r"face reveal|face cam|facecam|talking head|reaction|reacts to|live stream|livestream|"
    r"stand-up|standup|late night|tonight show|reality tv|full episode|"
    # Corporate TV, news networks, broadcasters, aggregators
    r"pbs|bbc|dw documentary|dw news|arte|nat ?geo|national geographic|fox news|cnn|msnbc|"
    r"cna insider|cna|history channel|discovery|disney|watchmojo|rmc story|terra x|"
    r"ebs|kbs|abema|bsyoshimoto|kro-ncrv|cinenet|movie vault|artflix|bigmood films|cinema|"
    r"cnbc|bloomberg|wall street journal|wsj|financial times|forbes|business insider|insider|"
    r"vox|vice|abc news|nbc news|cbs news|nbc|sky news|al jazeera|euronews|yahoo finance|"
    r"motley fool|valuetainment|le figaro|real stories|timeline deutschland|timeline|"
    # Known face-on-camera creators / non-faceless channels
    r"huberman|lex fridman|joe rogan|dave ramsey|graham stephan|andrei jikh|tedx|ted-ed|"
    r"joe navarro|bsmt|geopop|world view - documentary|forgotten empires|geopolitical - amp|"
    r"super fund|brighter super|moris_dieckonomics|morisdieck|expat|apartment tours|"
    r"gta 6|k-1|macron|musik-album|rachid wolf|gunner goes global|wick gta|fluxryt|"
    r"black & best|mj en español|michael jackson|киношки|history max|la cara oculta del mundo|"
    r"mozizzvelünk|películas cristianas|cărți pentru copii|scolarul istet|adriano santos|"
    r"illán torres|isaac lopez|bruce chancellor|teljes film|película dramática|"
    r"personas sin hogar|homeless crisis|a true story|교양 voyage"
    r")\b| - amp\b",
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


def classify_faceless(
    item: dict[str, Any],
    verified_cache: dict[str, dict[str, Any]] | None = None,
) -> dict[str, str]:
    """Return {'status': CONFIRMED|REJECTED|UNVERIFIED, 'reason': ..., 'source': ...}."""
    if not isinstance(item, dict):
        return {"status": STATUS_UNVERIFIED, "reason": "invalid_item", "source": "none"}

    # 1. Explicit rejection always wins
    if (
        item.get("faceless") is False
        or item.get("is_faceless") is False
        or item.get("faceless_verified") is False
        or str(item.get("faceless_status") or "").upper() == STATUS_REJECTED
    ):
        return {"status": STATUS_REJECTED, "reason": "explicit_non_faceless_flag", "source": "explicit_flag"}

    # 2. Check unified NON_FACELESS_RE across all descriptive fields
    blob = " ".join(str(item.get(k) or "") for k in _TEXT_KEYS)
    m = NON_FACELESS_RE.search(blob)
    if m:
        return {"status": STATUS_REJECTED, "reason": f"matched_non_faceless:{m.group(0).lower()}", "source": "regex"}

    # 3. Real visual audit evidence from cache (by video_id / id / channel_id)
    if isinstance(verified_cache, dict):
        for k in (item.get("video_id"), item.get("id"), item.get("channel_id"), item.get("cid")):
            if not k:
                continue
            cached = verified_cache.get(str(k))
            if isinstance(cached, dict):
                cst = str(cached.get("status") or "").upper()
                if cst == STATUS_REJECTED:
                    return {"status": STATUS_REJECTED, "reason": "cached_vision_rejected", "source": "vision_audit"}
                if cst == STATUS_CONFIRMED:
                    return {"status": STATUS_CONFIRMED, "reason": "cached_vision_confirmed", "source": "vision_audit"}

    # 4. Real visual audit evidence directly on the item
    if (
        str(item.get("faceless_status") or "").upper() == STATUS_CONFIRMED
        or item.get("faceless_verified") is True
        or item.get("faceless_ok") is True
        or (item.get("model") and str(item.get("host") or "").lower() == "none")
    ):
        return {"status": STATUS_CONFIRMED, "reason": "visual_audit_confirmed", "source": "vision_audit"}

    # 5. Regex-clean does NOT mean CONFIRMED — honestly tag UNVERIFIED!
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
