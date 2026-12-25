"""Stage 3: Distinct purpose & evidence gates for the 4 Trend Radar tracks.

Tracks:
- early_baby:       Brand-new young channels breaking out early (<=35d Baby or <=7d/<=5k sub/>=3k vpd).
- growing_topics:   Confirmed rising demand across 2+ independent channels in the same window.
- emerging_formats: Repeatable novel mechanics confirmed vs a genuinely matched 90+d archive.
- ideas:            Testable pilot concepts backed by viewer questions & live demand (never stale).

Hard rules:
- Same format/topic/signal re-surfaces ONLY when NEW evidence arrives (new peer/video ID or status upgrade).
- When no fresh verified item passes, status is 'no_new_signals' with message 'No new signals'.
- Unverified, legacy (Bodycam/AI Drama), or stale items NEVER appear in active lists.
- Zero external API calls.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path
from typing import Any

NO_NEW_SIGNALS_MSG = "No new signals"
EXCLUDED_CATEGORIES = {"Bodycam", "AI Drama"}
MAX_AGE_RECENT_DAYS = 14


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _load_seen(path: Path) -> dict[str, dict[str, str]]:
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("tracks"), dict):
            return {
                k: v for k, v in raw["tracks"].items() if isinstance(v, dict)
            }
    except Exception:
        pass
    return {}


def _sig(*parts: Any) -> str:
    payload = "|".join(str(p) for p in parts)
    return hashlib.sha1(payload.encode("utf-8", errors="ignore")).hexdigest()[:16]


def _parse_date(val: Any) -> date | None:
    if not val:
        return None
    try:
        return date.fromisoformat(str(val)[:10])
    except Exception:
        return None


def _apply_evidence_gate(
    track_name: str,
    candidates: list[tuple[str, str, dict[str, Any]]],
    seen_tracks: dict[str, dict[str, str]],
) -> dict[str, Any]:
    """Filter candidates so unchanged previously-seen signals do NOT re-surface.

    Each tuple is (item_key, evidence_signature, item_dict).
    """
    track_seen = seen_tracks.setdefault(track_name, {})
    active: list[dict[str, Any]] = []
    suppressed = 0

    for key, ev_sig, item in candidates:
        prev_sig = track_seen.get(key)
        if prev_sig == ev_sig:
            suppressed += 1
            continue
        is_updated = prev_sig is not None
        out_item = {
            **item,
            "evidence_state": "updated_evidence" if is_updated else "new",
            "evidence_signature": ev_sig,
        }
        track_seen[key] = ev_sig
        active.append(out_item)

    if not active:
        return {
            "status": "no_new_signals",
            "message": NO_NEW_SIGNALS_MSG,
            "active_count": 0,
            "suppressed_unchanged": suppressed,
            "active": [],
        }
    return {
        "status": "active",
        "message": f"{len(active)} verified signal(s)",
        "active_count": len(active),
        "suppressed_unchanged": suppressed,
        "active": active,
    }


def evaluate_tracks(
    early: dict[str, Any] | None,
    baby: dict[str, Any] | None,
    predicted: dict[str, Any] | None,
    seen_path: str | Path,
    today: date | None = None,
    persist: bool = True,
) -> dict[str, Any]:
    """Evaluate all 4 Stage 3 tracks with separate purpose & evidence criteria."""
    now = today or date.today()
    spath = Path(seen_path)
    seen_tracks = _load_seen(spath)

    # 1. Early / Baby track
    early_cands: list[tuple[str, str, dict[str, Any]]] = []
    for e in (early or {}).get("early_signals") or []:
        if e.get("category") in EXCLUDED_CATEGORIES:
            continue
        age = e.get("age_days")
        subs = e.get("subs")
        vpd = e.get("views_per_day") or 0
        if age is None or age > 7 or subs is None or subs > 5000 or vpd < 3000:
            continue
        if (e.get("duration_min") or 0) < 8:
            continue
        vid = str(e.get("video_id") or "")
        if not vid:
            continue
        # Only re-surface if views grew into a new 25K bucket
        ev_sig = _sig("early", vid, int((e.get("views") or 0) // 25000))
        early_cands.append((f"early:{vid}", ev_sig, {"kind": "early_video", **e}))

    for b in (baby or {}).get("channels") or []:
        if b.get("category") in EXCLUDED_CATEGORIES:
            continue
        age = b.get("age_days")
        if age is None or age > 35:
            continue
        cid = str(b.get("channel_id") or "")
        if not cid:
            continue
        ev_sig = _sig("baby", cid, b.get("top_video_id") or b.get("top_video_title") or "", int((b.get("top_video_views") or 0) // 50000))
        early_cands.append((f"baby:{cid}", ev_sig, {"kind": "baby_channel", **b}))

    early_res = _apply_evidence_gate("early_baby", early_cands, seen_tracks)
    early_res["purpose"] = "Spot brand-new young channels breaking out early"
    early_res["evidence_gate"] = "Baby <=35d OR Early <=7d, <=5K subs, >=3K views/day, 8+ min, non-legacy"

    # 2. Growing topics track
    em = (predicted or {}).get("emerging") or {}
    grow_cands: list[tuple[str, str, dict[str, Any]]] = []
    for row in em.get("rows") or []:
        status = str(row.get("status") or "").lower()
        growth_ev = row.get("growthEvidence") or []
        strong_cids = sorted(
            {
                str(v.get("channelId"))
                for v in growth_ev
                if v.get("exactTopic") is True
                and v.get("sameFormat") is True
                and v.get("channelId")
                and float(v.get("sameAgeMultiple") or 0) >= 3
            }
        )
        confirmed = status == "confirmed" or len(strong_cids) >= 2
        if not confirmed:
            continue
        topic_key = str(row.get("search") or row.get("query") or "").lower().strip()
        if not topic_key:
            continue
        ev_sig = _sig("grow", topic_key, status, ",".join(strong_cids), int(row.get("current") or 0))
        grow_cands.append((f"topic:{topic_key}", ev_sig, row))

    grow_res = _apply_evidence_gate("growing_topics", grow_cands, seen_tracks)
    grow_res["purpose"] = "Confirm rising demand across 2+ independent channels in the same window"
    grow_res["evidence_gate"] = "status=='confirmed' OR 2+ independent channels >=3x same-age baseline"

    # 3. Emerging formats track (re-surface same format ONLY on new evidence!)
    fmt = em.get("formats") or {}
    fmt_cands: list[tuple[str, str, dict[str, Any]]] = []
    for r in fmt.get("rows") or []:
        st = str(r.get("status") or "")
        if st not in ("EMERGING CANDIDATE", "EARLY LEAD"):
            continue
        if r.get("field") in EXCLUDED_CATEGORIES:
            continue
        pub = _parse_date(r.get("published"))
        if pub is not None and (now - pub).days > MAX_AGE_RECENT_DAYS:
            continue
        fkey = str(r.get("format_key") or r.get("id") or "").strip()
        if not fkey:
            continue
        peer_ids = sorted(r.get("peer_ids") or [])
        ev_sig = _sig("fmt", fkey, st, ",".join(peer_ids), r.get("reference") or "")
        fmt_cands.append((f"fmt:{fkey}", ev_sig, r))

    fmt_res = _apply_evidence_gate("emerging_formats", fmt_cands, seen_tracks)
    fmt_res["purpose"] = "Detect repeatable novel visual/mechanic formats vs matched 90+d archive"
    fmt_res["evidence_gate"] = "EMERGING CANDIDATE (2+ strong channels + archive diff) or EARLY LEAD (1 strong + archive diff); re-surfaces only on new evidence"

    # 4. Ideas track (never surface stale/unavailable ideas!)
    lab = em.get("concepts") or {}
    idea_cands: list[tuple[str, str, dict[str, Any]]] = []
    if not lab.get("stale") and str(lab.get("status") or "").lower() != "unavailable":
        for idea in lab.get("ideas") or []:
            decision = str(idea.get("decision") or "")
            if decision not in ("Pilot candidate", "Test"):
                continue
            name = str(idea.get("name") or "").strip()
            if not name or not idea.get("marketEvidence"):
                continue
            ikey = f"idea:{name.lower()}"
            me = idea.get("marketEvidence") or {}
            ev_sig = _sig("idea", name.lower(), decision, me.get("count"), me.get("median"))
            idea_cands.append((ikey, ev_sig, idea))

    idea_res = _apply_evidence_gate("ideas", idea_cands, seen_tracks)
    if lab.get("stale") or str(lab.get("status") or "").lower() == "unavailable":
        idea_res["status"] = "no_new_signals"
        idea_res["upstream_status"] = "unavailable"
        idea_res["message"] = NO_NEW_SIGNALS_MSG
    idea_res["purpose"] = "Testable pilot concepts backed by viewer questions & live demand"
    idea_res["evidence_gate"] = "Fresh (non-stale), decision in ('Pilot candidate','Test'), marketEvidence present"

    if persist:
        _atomic_write_json(spath, {"version": 1, "updated_at": str(now), "tracks": seen_tracks})

    return {
        "date": str(now),
        "api_calls": 0,
        "tracks": {
            "early_baby": early_res,
            "growing_topics": grow_res,
            "emerging_formats": fmt_res,
            "ideas": idea_res,
        },
    }


def main(base_dir: str | Path | None = None) -> int:
    base = Path(base_dir) if base_dir is not None else Path(__file__).resolve().parent
    load = lambda name: json.loads((base / name).read_text(encoding="utf-8")) if (base / name).exists() else None
    out = evaluate_tracks(
        early=load("early_radar.json"),
        baby=load("baby_breakouts.json"),
        predicted=load("predicted_niches.json"),
        seen_path=base / "logs" / "stage3_seen.json",
        persist=True,
    )
    _atomic_write_json(base / "stage3_signals.json", out)
    summary = " | ".join(f"{k}={v['active_count']} ({v['status']})" for k, v in out["tracks"].items())
    print(f"Stage 3 signals saved: {summary}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
